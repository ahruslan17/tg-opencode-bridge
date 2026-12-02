from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Any

from aiohttp import web

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAIAAABMXPacAAAA3ElEQVR42u3UUQkAIAxF0SmGWRjjGscwlhiIeG4AP95htp0Zulc3AQAAAgBAAAAIAAABACAAAAQAgAAAEAAAAgBAAACovlH10Iz123YrpgvwBQkAAAEAIAAABACAAAAQAAACAEAAAAgAAAEAIAAABACAAAAQAAACAEAAAAAQAAACAEAAAAgAAAEAIAAABACAAAAQAAACAEAAAAgAAAEAIAAABACAAAAQAAACAEAAAAgAAAEAIAAABOCF2s60ggsAIAAABACAAAAQAAACAEAAAAgAAAEAIAAABACAijui8gVZ21OieQAAAABJRU5ErkJggg=="
)

BOT_USER = {
    "id": 999,
    "is_bot": True,
    "first_name": "TestBot",
    "username": "test_bot",
    "can_join_groups": True,
    "can_read_all_group_messages": True,
    "supports_inline_queries": False,
    "can_connect_to_business": False,
    "has_main_web_app": False,
    "has_topics_enabled": False,
    "allows_users_to_create_topics": False,
    "has_topic_sidebar": False,
    "can_manage_bots": False,
    "supports_guest_queries": False,
    "needs_inline_query_location": False,
    "supports_join_request_queries": False,
}


class FakeBotAPI:
    """Minimal Telegram Bot API double: enough for long polling and messages."""

    def __init__(self, token: str = "1:test") -> None:
        self.token = token
        self.updates: list[dict] = []
        self.condition = asyncio.Condition()
        self.next_update_id = 1
        self.next_message_id = 1000
        self.messages: dict[int, dict] = {}
        self.sent: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict]] = []
        self.chats: dict[int, dict] = {}
        self.me_seen = asyncio.Event()
        self.voice_bytes = b""
        self.runner: web.AppRunner | None = None
        self.port = 0

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> str:
        app = web.Application()
        app.router.add_route("*", "/bot{token}/{method}", self._handle)
        app.router.add_get("/file/bot{token}/{path:.*}", self._handle_file)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, port)
        await site.start()
        sockets = site._server.sockets  # type: ignore[union-attr]
        self.port = sockets[0].getsockname()[1]
        return f"http://{host}:{self.port}"

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()

    async def _parse(self, request: web.Request) -> dict:
        if request.can_read_body:
            if request.content_type == "application/json":
                return dict(await request.json())
            form = await request.post()
            return dict(form)
        return {}

    async def _handle(self, request: web.Request) -> web.Response:
        if request.match_info["token"] != self.token:
            return web.json_response(
                {"ok": False, "error_code": 401, "description": "Unauthorized"}, status=401
            )
        method = request.match_info["method"]
        data = await self._parse(request)
        if method == "getMe":
            self.me_seen.set()
            return self._ok(BOT_USER)
        if method == "getUpdates":
            result = await self._get_updates(data)
            self.calls.append((method, data))
            return self._ok(result)
        self.calls.append((method, data))
        handler = getattr(self, f"_m_{method}", None)
        if handler is None:
            return self._ok(True)
        try:
            result = await handler(data)
        except Exception as exc:  # pragma: no cover - test helper
            return web.json_response(
                {"ok": False, "error_code": 400, "description": str(exc)}, status=400
            )
        return self._ok(result)

    @staticmethod
    def _ok(result: Any) -> web.Response:
        return web.json_response({"ok": True, "result": result})

    async def _handle_file(self, request: web.Request) -> web.Response:
        if request.match_info["token"] != self.token:
            return web.Response(status=401)
        if "voice" in request.match_info["path"]:
            return web.Response(body=self.voice_bytes, content_type="audio/ogg")
        return web.Response(body=PNG, content_type="image/png")

    async def _get_updates(self, data: dict) -> list[dict]:
        offset = int(data.get("offset") or 0)
        timeout = min(float(data.get("timeout") or 0), 5.0)
        async with self.condition:
            self.updates = [u for u in self.updates if u["update_id"] >= offset]
            if not self.updates and timeout:
                try:
                    await asyncio.wait_for(self.condition.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
                self.updates = [u for u in self.updates if u["update_id"] >= offset]
            batch, self.updates = self.updates[:100], self.updates[100:]
        return batch

    def _chat(self, chat_id: int) -> dict:
        return self.chats.get(
            chat_id,
            {"id": chat_id, "type": "private", "first_name": "Ruslan", "username": "ruslan"},
        )

    def _new_message(self, chat_id: int, text: str, thread_id: int | None, reply_to: int | None) -> dict:
        self.next_message_id += 1
        message: dict[str, Any] = {
            "message_id": self.next_message_id,
            "date": int(time.time()),
            "chat": self._chat(chat_id),
            "from": BOT_USER,
            "text": text,
        }
        if thread_id:
            message["message_thread_id"] = thread_id
            message["is_topic_message"] = True
        if reply_to:
            message["reply_to_message"] = {
                "message_id": reply_to,
                "date": int(time.time()),
                "chat": self._chat(chat_id),
                "from": BOT_USER,
                "text": "…",
            }
        self.messages[message["message_id"]] = message
        return message

    async def _m_sendMessage(self, data: dict) -> dict:
        message = self._new_message(
            int(data["chat_id"]),
            str(data.get("text", "")),
            self._as_int(data.get("message_thread_id")),
            self._reply_to(data),
        )
        if data.get("reply_markup"):
            message["reply_markup"] = data["reply_markup"]
        self.sent.append({"method": "sendMessage", "request": data, "message": message})
        return message

    async def _m_editMessageText(self, data: dict) -> dict:
        message_id = int(data["message_id"])
        message = self.messages.get(message_id)
        if message is None:
            message = self._new_message(int(data["chat_id"]), "", None, None)
            message["message_id"] = message_id
        message["text"] = str(data.get("text", ""))
        if "reply_markup" in data:
            message["reply_markup"] = data["reply_markup"]
        self.sent.append({"method": "editMessageText", "request": data, "message": message})
        return message

    async def _m_sendChatAction(self, data: dict) -> bool:
        return True

    async def _m_sendDocument(self, data: dict) -> dict:
        document = data.get("document")
        filename = getattr(document, "filename", "debug.json")
        message = self._new_message(
            int(data["chat_id"]),
            str(data.get("caption", "")),
            self._as_int(data.get("message_thread_id")),
            self._reply_to(data),
        )
        message["document"] = {
            "file_id": "debug-doc",
            "file_unique_id": "debug-doc-unique",
            "file_name": str(filename),
        }
        self.sent.append(
            {"method": "sendDocument", "request": {"filename": filename}, "message": message}
        )
        return message

    async def _m_createForumTopic(self, data: dict) -> dict:
        thread_id = self.next_message_id + 1
        self.next_message_id = thread_id
        return {
            "message_thread_id": thread_id,
            "name": str(data.get("name", "topic")),
            "icon_color": 7322096,
        }

    async def _m_answerCallbackQuery(self, data: dict) -> bool:
        return True

    async def _m_getChat(self, data: dict) -> dict:
        return self._chat(int(data["chat_id"]))

    async def _m_getFile(self, data: dict) -> dict:
        file_id = str(data.get("file_id", ""))
        is_voice = file_id.startswith("voice")
        return {
            "file_id": file_id,
            "file_unique_id": "unique-file",
            "file_size": len(self.voice_bytes) if is_voice else len(PNG),
            "file_path": "voice/test.oga" if is_voice else "photos/test.png",
        }

    async def _m_deleteWebhook(self, data: dict) -> bool:
        return True

    async def _m_setMyCommands(self, data: dict) -> bool:
        return True

    @staticmethod
    def _as_int(value: Any) -> int | None:
        return int(value) if value not in (None, "") else None

    @staticmethod
    def _reply_to(data: dict) -> int | None:
        reply = data.get("reply_parameters")
        if isinstance(reply, dict):
            return int(reply["message_id"]) if reply.get("message_id") else None
        if isinstance(reply, str):
            import json

            try:
                parsed = json.loads(reply)
                return int(parsed["message_id"]) if parsed.get("message_id") else None
            except Exception:
                return None
        return None

    async def push(
        self,
        chat: dict,
        user: dict,
        text: str,
        thread_id: int | None = None,
    ) -> int:
        async with self.condition:
            update_id = self.next_update_id
            self.next_update_id += 1
            message = self._new_message(int(chat["id"]), text, thread_id, None)
            message["chat"] = chat
            message["from"] = user
            self.chats[int(chat["id"])] = chat
            self.updates.append({"update_id": update_id, "message": message})
            self.condition.notify_all()
        return update_id

    async def push_photo(
        self,
        chat: dict,
        user: dict,
        caption: str,
        thread_id: int | None = None,
    ) -> int:
        async with self.condition:
            update_id = self.next_update_id
            self.next_update_id += 1
            message = self._new_message(int(chat["id"]), "", thread_id, None)
            message.pop("text", None)
            message["caption"] = caption
            message["photo"] = [
                {
                    "file_id": "photo-1",
                    "file_unique_id": "unique-photo-1",
                    "width": 1,
                    "height": 1,
                    "file_size": len(PNG),
                }
            ]
            message["chat"] = chat
            message["from"] = user
            self.chats[int(chat["id"])] = chat
            self.updates.append({"update_id": update_id, "message": message})
            self.condition.notify_all()
        return update_id

    async def push_voice(
        self,
        chat: dict,
        user: dict,
        thread_id: int | None = None,
    ) -> int:
        async with self.condition:
            update_id = self.next_update_id
            self.next_update_id += 1
            message = self._new_message(int(chat["id"]), "", thread_id, None)
            message.pop("text", None)
            message["voice"] = {
                "file_id": "voice-1",
                "file_unique_id": "unique-voice-1",
                "duration": 11,
                "mime_type": "audio/ogg",
                "file_size": len(self.voice_bytes),
            }
            message["chat"] = chat
            message["from"] = user
            self.chats[int(chat["id"])] = chat
            self.updates.append({"update_id": update_id, "message": message})
            self.condition.notify_all()
        return update_id

    async def wait_for_text(self, needle: str, timeout: float = 180.0) -> dict:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            for record in list(self.sent):
                text = record["message"].get("text") or ""
                if needle.lower() in text.lower():
                    return record
            await asyncio.sleep(0.5)
        texts = [r["message"].get("text", "") for r in self.sent]
        raise TimeoutError(f"no message containing {needle!r}; got: {texts}")
