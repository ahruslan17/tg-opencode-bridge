from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyParameters,
)

from .config import Config
from .db import Binding, BindingStore, now_ms
from .opencode import ManagedOpenCodeServer, OpenCodeClient
from .voice import VoiceConfig, transcribe_voice

log = logging.getLogger(__name__)

MAX_MESSAGE = 3800
PLAIN_TEXT_INSTRUCTION = (
    "Ты отвечаешь в Telegram. Формат ответа — обычный текст, без Markdown. "
    "Не используй **, __, одиночные * для выделения, #, |, обратные кавычки, "
    "``` и HTML. Списки оформляй через «•» или «1.». Ссылки давай текстом и URL."
)
CAVEMAN_ULTRA_INSTRUCTION = (
    "Всегда отвечай в caveman ultra. Обязательный формат: максимум 3 предложения "
    "или 60 слов, если пользователь не просит подробнее, список или пошаговый план. "
    "Без вступлений, извинений, повторов, таблиц, эмодзи и самоописания стиля. "
    "Один факт один раз. Рубленые фразы; союзы убирай, если смысл ясен. Технические "
    "термины, код, имена функций, API, команды и ошибки не менять. Списки только "
    "по прямой просьбе. Для безопасности, необратимых действий и порядка шагов "
    "дай ясную короткую последовательность, затем снова caveman ultra. "
    "Код, коммиты и PR пиши нормально."
)


def caveman_instruction(level: str) -> str | None:
    if level == "off":
        return None
    if level == "ultra":
        return CAVEMAN_ULTRA_INSTRUCTION
    return (
        f"Всегда отвечай в caveman {level}. Без филлеров, вежливости и хеджирования. "
        "Технические термины, код и ошибки не менять."
    )

_CODE_FENCE = re.compile(r"```[^\n]*\n?")
_HEADING = re.compile(r"(?m)^#{1,6}\s+", re.MULTILINE)
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_UNDERLINE = re.compile(r"__(.+?)__", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_BULLET = re.compile(r"(?m)^\s*[-*+]\s+")


def telegram_plain(text: str) -> str:
    """Strip the Markdown that Telegram cannot render in plain responses."""
    text = _CODE_FENCE.sub("", text)
    text = _HEADING.sub("", text)
    text = _BOLD.sub(r"\1", text)
    text = _UNDERLINE.sub(r"\1", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _LINK.sub(r"\1 (\2)", text)
    text = _BULLET.sub("• ", text)
    return text.strip()


@dataclass
class Run:
    chat_id: int
    thread_id: int
    reply_to: int | None
    status_message_id: int | None = None
    parts: dict[tuple[str, int], str] = field(default_factory=dict)
    order: list[tuple[str, int]] = field(default_factory=list)
    done: bool = False
    last_shown: str = ""
    last_edit_at: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Bridge:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.db = BindingStore(config.db_path)
        self.server: ManagedOpenCodeServer | None = None
        self.client = OpenCodeClient(
            config.opencode_url, config.opencode_password, timeout=60
        )
        api = TelegramAPIServer.from_base(
            config.telegram_api_base or "https://api.telegram.org"
        )
        self.bot = Bot(
            token=config.bot_token,
            session=AiohttpSession(api=api, proxy=config.telegram_proxy),
            default=DefaultBotProperties(parse_mode=None, link_preview_is_disabled=True),
        )
        self.dp = Dispatcher()
        provider, _, model_id = config.opencode_model.partition("/")
        if not provider or not model_id:
            raise SystemExit(
                "OPENCODE_MODEL must be provider/model, "
                "for example opencode-go/deepseek-v4.1-flash"
            )
        self.model_ref = {"providerID": provider, "id": model_id}
        if config.opencode_variant:
            self.model_ref["variant"] = config.opencode_variant
        self.agent = config.opencode_agent
        self.instructions = {"telegram-plain": PLAIN_TEXT_INSTRUCTION}
        caveman = caveman_instruction(config.caveman_level)
        if caveman:
            self.instructions["caveman-ultra"] = caveman
        if config.agents_md_path is not None:
            try:
                content = config.agents_md_path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                log.warning("cannot read AGENTS.md %s: %s", config.agents_md_path, exc)
            else:
                if content:
                    self.instructions["agents-md"] = content
        self.voice = VoiceConfig(
            ffmpeg_cmd=config.ffmpeg_cmd,
            voicium_cmd=config.voicium_cmd,
            voicium_lib=config.voicium_lib,
            language=config.voice_lang,
            timeout=config.voice_timeout,
        )
        self.runs: dict[str, Run] = {}
        self.permissions: dict[str, tuple[str, str]] = {}
        self.permission_messages: dict[str, tuple[int, int]] = {}
        self.albums: dict[tuple[int, int, str], list[Message]] = {}
        self.album_tasks: dict[tuple[int, int, str], asyncio.Task] = {}
        self._tasks: list[asyncio.Task] = []
        self._stopping = False
        self._register_handlers()

    # ------------------------------------------------------------------ setup

    def _register_handlers(self) -> None:
        self.dp.message.register(self._cmd_start, CommandStart())
        self.dp.message.register(self._cmd_help, Command("help"))
        self.dp.message.register(self._cmd_new, Command("new"))
        self.dp.message.register(self._cmd_sessions, Command("sessions"))
        self.dp.message.register(self._cmd_status, Command("status"))
        self.dp.message.register(self._cmd_stop, Command("stop"))
        self.dp.message.register(self._cmd_debug, Command("debug"))
        self.dp.message.register(self._on_voice, F.voice)
        self.dp.message.register(self._on_media, F.photo | F.document)
        self.dp.message.register(self._on_text, F.text)
        self.dp.callback_query.register(self._on_permission_callback, F.data.startswith("perm:"))

    async def run(self) -> None:
        try:
            if self.config.opencode_managed:
                self.server = ManagedOpenCodeServer(
                    self.config.opencode_cmd,
                    self.config.opencode_port,
                    str(self.config.workspace_dir),
                )
                url, password = await self.server.start()
                self.client = OpenCodeClient(url, password, timeout=60)
                log.info("started opencode server at %s", url)
            await self.client.start()
            await self._apply_session_setup()
            me = await self.bot.get_me()
            log.info("connected as @%s, model %s", me.username, self.config.opencode_model)
            await self.bot.delete_webhook(drop_pending_updates=False)
            self._tasks = [
                asyncio.create_task(self._pump_events(), name="opencode-events"),
                asyncio.create_task(self._flush_loop(), name="telegram-flusher"),
            ]
            await self.dp.start_polling(
                self.bot,
                allowed_updates=self.dp.resolve_used_update_types(),
                drop_pending_updates=False,
            )
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except BaseException:
                pass
        try:
            await self.client.close()
        except Exception:
            pass
        try:
            await self.bot.session.close()
        except Exception:
            pass
        if self.server is not None:
            try:
                await self.server.stop()
            except Exception as exc:
                log.warning("failed to stop opencode server: %s", exc)

    # ------------------------------------------------------------- opencode

    async def _create_session(self, title: str) -> dict:
        session = await self.client.create_session(
            title, str(self.config.workspace_dir), self.model_ref, self.agent
        )
        await self._apply_session_instruction(session["id"])
        return session

    async def _apply_session_instruction(self, session_id: str) -> None:
        for key, value in self.instructions.items():
            try:
                await self.client.set_instruction(session_id, key, value)
            except Exception as exc:
                log.warning("instruction %s failed for %s: %s", key, session_id, exc)

    async def _apply_session_setup(self) -> None:
        for binding in self.db.list_all():
            try:
                await self.client.set_session_agent(binding.session_id, self.agent)
            except Exception as exc:
                log.warning("agent switch failed for %s: %s", binding.session_id, exc)
            try:
                await self.client.set_session_model(binding.session_id, self.model_ref)
            except Exception as exc:
                log.warning("model switch failed for %s: %s", binding.session_id, exc)
            await self._apply_session_instruction(binding.session_id)

    async def _ensure_binding(self, message: Message, thread_id: int) -> Binding:
        binding = self.db.get(message.chat.id, thread_id)
        if binding is not None:
            return binding
        chat_title = message.chat.title or message.from_user.full_name
        title = f"{chat_title} / {thread_id}" if thread_id else chat_title
        session = await self._create_session(title[:120])
        binding = Binding(
            chat_id=message.chat.id,
            thread_id=thread_id,
            session_id=session["id"],
            directory=str(self.config.workspace_dir),
            title=title[:120],
            created_at=now_ms(),
        )
        self.db.upsert(binding)
        return binding

    async def _pump_events(self) -> None:
        while not self._stopping:
            try:
                async for event in self.client.events():
                    if not event.data:
                        continue
                    try:
                        payload = json.loads(event.data)
                    except json.JSONDecodeError:
                        log.warning("bad event payload: %s", event.data[:200])
                        continue
                    await self._dispatch(payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._stopping:
                    return
                log.warning("event stream failed: %s", exc)
                await asyncio.sleep(2)

    async def _dispatch(self, payload: dict) -> None:
        kind = payload.get("type")
        data = payload.get("data") or {}
        session_id = data.get("sessionID")
        log.debug("event %s session=%s", kind, session_id)
        if kind == "session.text.started":
            run = self.runs.get(session_id)
            if run:
                key = (data["assistantMessageID"], data["ordinal"])
                if key not in run.parts:
                    run.parts[key] = ""
                    run.order.append(key)
            return
        if kind == "session.text.delta":
            run = self.runs.get(session_id)
            if run:
                key = (data["assistantMessageID"], data["ordinal"])
                if key not in run.parts:
                    run.parts[key] = ""
                    run.order.append(key)
                run.parts[key] += data.get("delta", "")
            return
        if kind == "session.text.ended":
            run = self.runs.get(session_id)
            if run:
                key = (data["assistantMessageID"], data["ordinal"])
                if key not in run.parts:
                    run.order.append(key)
                run.parts[key] = data.get("text", "")
            return
        if kind == "session.execution.succeeded":
            asyncio.create_task(self._finalize_later(session_id))
            return
        if kind == "session.execution.failed":
            error = data.get("error") or {}
            message = error.get("message") or error.get("type") or "agent failed"
            log.warning("execution failed session=%s: %s", session_id, message)
            asyncio.create_task(self._finalize_later(session_id, str(message)))
            return
        if kind == "session.execution.interrupted":
            asyncio.create_task(self._finalize_later(session_id, "остановлено"))
            return
        if kind == "permission.asked":
            asyncio.create_task(self._ask_permission(data))
            return

    # -------------------------------------------------------------- streaming

    def _run_text(self, run: Run) -> str:
        keys = run.order or list(run.parts)
        chunks = [run.parts.get(key, "") for key in keys]
        return "\n\n".join(chunk.strip() for chunk in chunks if chunk.strip())

    async def _flush_loop(self) -> None:
        while not self._stopping:
            await asyncio.sleep(self.config.stream_interval)
            for session_id, run in list(self.runs.items()):
                if run.done:
                    continue
                await self._flush_run(session_id, run)

    async def _flush_run(self, session_id: str, run: Run) -> None:
        text = telegram_plain(self._run_text(run).strip()).strip()
        if not text or text == run.last_shown:
            return
        now = time.monotonic()
        if now - run.last_edit_at < self.config.stream_interval:
            return
        shown = text if len(text) <= MAX_MESSAGE else text[: MAX_MESSAGE - 1] + "…"
        async with run.lock:
            try:
                if run.status_message_id is None:
                    sent = await self.bot.send_message(
                        run.chat_id,
                        shown,
                        message_thread_id=run.thread_id or None,
                        reply_parameters=(
                            ReplyParameters(message_id=run.reply_to)
                            if run.reply_to
                            else None
                        ),
                    )
                    run.status_message_id = sent.message_id
                else:
                    await self.bot.edit_message_text(
                        text=shown,
                        chat_id=run.chat_id,
                        message_id=run.status_message_id,
                    )
                run.last_shown = text
                run.last_edit_at = now
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc):
                    log.warning("edit failed: %s", exc)
            except Exception as exc:
                log.warning("send failed: %s", exc)

    async def _finalize_later(self, session_id: str, error: str | None = None) -> None:
        # Give text.ended a moment to arrive after the execution event.
        await asyncio.sleep(0.25)
        await self._finalize(session_id, error)

    async def _finalize(self, session_id: str, error: str | None = None) -> None:
        if self._stopping:
            return
        run = self.runs.get(session_id)
        if run is None or run.done:
            return
        run.done = True
        text = telegram_plain(self._run_text(run).strip()).strip()
        if error:
            text = f"{text}\n\n⚠️ {error}".strip() if text else f"⚠️ {error}"
        if not text:
            text = "Готово."
        log.info(
            "run done session=%s outcome=%s chars=%d",
            session_id,
            "error" if error else "ok",
            len(text),
        )
        chunks = [text[i : i + MAX_MESSAGE] for i in range(0, len(text), MAX_MESSAGE)] or ["Готово."]
        async with run.lock:
            try:
                if run.status_message_id is None:
                    sent = await self.bot.send_message(
                        run.chat_id,
                        chunks[0],
                        message_thread_id=run.thread_id or None,
                        reply_parameters=(
                            ReplyParameters(message_id=run.reply_to)
                            if run.reply_to
                            else None
                        ),
                    )
                    run.status_message_id = sent.message_id
                else:
                    await self.bot.edit_message_text(
                        text=chunks[0],
                        chat_id=run.chat_id,
                        message_id=run.status_message_id,
                    )
                for chunk in chunks[1:]:
                    await self.bot.send_message(
                        run.chat_id,
                        chunk,
                        message_thread_id=run.thread_id or None,
                    )
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
                await self._finalize_retry(run, chunks)
            except TelegramBadRequest as exc:
                if "message is not modified" not in str(exc):
                    log.warning("final delivery failed: %s", exc)
            except Exception as exc:
                log.warning("final delivery failed: %s", exc)
        self.runs.pop(session_id, None)

    async def _finalize_retry(self, run: Run, chunks: list[str]) -> None:
        try:
            if run.status_message_id is not None:
                await self.bot.edit_message_text(
                    text=chunks[0], chat_id=run.chat_id, message_id=run.status_message_id
                )
            for chunk in chunks[1:]:
                await self.bot.send_message(
                    run.chat_id, chunk, message_thread_id=run.thread_id or None
                )
        except Exception as exc:
            log.warning("final retry failed: %s", exc)

    # ------------------------------------------------------------ permissions

    async def _ask_permission(self, data: dict) -> None:
        session_id = data["sessionID"]
        request_id = data["id"]
        if self.config.auto_approve_permissions:
            try:
                await self.client.reply_permission(session_id, request_id, "once")
                log.info("auto-approved permission %s (%s)", request_id, data.get("action"))
            except Exception as exc:
                log.warning("auto-approve failed: %s", exc)
            return
        binding = self.db.find_by_session(session_id)
        if binding is None:
            return
        log.info(
            "permission asked session=%s action=%s chat=%s",
            session_id,
            data.get("action"),
            binding.chat_id,
        )
        short = secrets.token_hex(4)
        self.permissions[short] = (session_id, request_id)
        action = data.get("action", "?")
        resources = data.get("resources") or []
        lines = [f"🔐 Нужно разрешение: {action}"]
        lines.extend(f"• {item}" for item in resources[:10])
        message = data.get("message")
        if message:
            lines.extend(["", message])
        text = "\n".join(lines)[:3500]
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Разрешить", callback_data=f"perm:{short}:o"),
                    InlineKeyboardButton(text="Всегда", callback_data=f"perm:{short}:a"),
                    InlineKeyboardButton(text="Отклонить", callback_data=f"perm:{short}:r"),
                ]
            ]
        )
        try:
            sent = await self.bot.send_message(
                binding.chat_id,
                text,
                message_thread_id=binding.thread_id or None,
                reply_markup=keyboard,
            )
            self.permission_messages[short] = (binding.chat_id, sent.message_id)
        except Exception as exc:
            log.warning("permission message failed: %s", exc)

    async def _on_permission_callback(self, callback: CallbackQuery) -> None:
        if not self._is_allowed(callback.from_user.id):
            await callback.answer("Нет доступа", show_alert=True)
            return
        try:
            _, short, flag = callback.data.split(":", 2)
        except ValueError:
            await callback.answer()
            return
        ref = self.permissions.pop(short, None)
        if ref is None:
            await callback.answer("Запрос устарел", show_alert=True)
            return
        session_id, request_id = ref
        decision = {"o": "once", "a": "always", "r": "reject"}.get(flag, "reject")
        try:
            await self.client.reply_permission(session_id, request_id, decision)
        except Exception as exc:
            await callback.answer(f"Ошибка: {exc}", show_alert=True)
            return
        await callback.answer("Принято")
        label = {"once": "✅ Разрешено", "always": "✅ Разрешено всегда", "reject": "⛔ Отклонено"}[decision]
        location = self.permission_messages.pop(short, None)
        if location:
            chat_id, message_id = location
            try:
                await self.bot.edit_message_text(
                    text=f"{callback.message.text}\n\n{label}",
                    chat_id=chat_id,
                    message_id=message_id,
                    reply_markup=None,
                )
            except Exception:
                pass

    # ---------------------------------------------------------------- helpers

    def _is_allowed(self, user_id: int | None) -> bool:
        if user_id is None:
            return False
        return self.config.allow_all_users or user_id in self.config.allowed_user_ids

    @staticmethod
    def _thread_id(message: Message) -> int:
        if message.is_topic_message and message.message_thread_id:
            return message.message_thread_id
        return 0

    @staticmethod
    def _topic_link(chat_id: int, thread_id: int) -> str | None:
        raw = str(chat_id)
        if thread_id and raw.startswith("-100"):
            return f"https://t.me/c/{raw[4:]}/{thread_id}"
        return None

    async def _say(
        self,
        message: Message,
        text: str,
        reply: bool = True,
        markup: InlineKeyboardMarkup | None = None,
    ) -> Message:
        thread_id = self._thread_id(message)
        return await self.bot.send_message(
            message.chat.id,
            text,
            message_thread_id=thread_id or None,
            reply_parameters=(
                ReplyParameters(message_id=message.message_id) if reply else None
            ),
            reply_markup=markup,
        )

    @staticmethod
    def _command_arg(message: Message) -> str:
        parts = (message.text or "").split(maxsplit=1)
        return parts[1].strip() if len(parts) > 1 else ""

    # --------------------------------------------------------------- commands

    async def _cmd_start(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        await self._say(
            message,
            "Привет. Пиши задачу, я прокину её в OpenCode на этой машине.\n\n"
            "В супергруппе с топиками каждая тема — отдельная сессия.\n"
            "Команды: /new, /sessions, /status, /stop, /help",
        )

    async def _cmd_help(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        await self._say(
            message,
            "Как пользоваться:\n"
            "• Сообщение в чате или теме создаёт сессию и уходит агенту.\n"
            "• /new [название] — новая сессия. В форуме из General создаёт новую тему.\n"
            "• /sessions — привязки чата.\n"
            "• /status — состояние текущей сессии.\n"
            "• /debug — JSON-дамп сессии и логов.\n"
            "• /stop — прервать выполнение.\n"
            "• Кнопки под запросом разрешения управляют инструментами.",
        )

    async def _cmd_new(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        name = self._command_arg(message) or f"session {datetime.now():%d.%m %H:%M}"
        try:
            if message.chat.is_forum and not message.is_topic_message:
                topic = await self.bot.create_forum_topic(
                    chat_id=message.chat.id, name=name[:128]
                )
                thread_id = topic.message_thread_id
                session = await self._create_session(name[:120])
                binding = Binding(
                    chat_id=message.chat.id,
                    thread_id=thread_id,
                    session_id=session["id"],
                    directory=str(self.config.workspace_dir),
                    title=name[:120],
                    created_at=now_ms(),
                )
                self.db.upsert(binding)
                link = self._topic_link(message.chat.id, thread_id)
                await self.bot.send_message(
                    message.chat.id,
                    f"Сессия создана. Пиши в этой теме.\n{link or ''}".strip(),
                    message_thread_id=thread_id,
                )
                await self._say(message, f"Создал тему «{name}».", reply=False)
                return

            thread_id = self._thread_id(message)
            session = await self._create_session(name[:120])
            binding = Binding(
                chat_id=message.chat.id,
                thread_id=thread_id,
                session_id=session["id"],
                directory=str(self.config.workspace_dir),
                title=name[:120],
                created_at=now_ms(),
            )
            self.db.upsert(binding)
            await self._say(
                message,
                f"Новая сессия: {session['id']}\n{name}",
                reply=False,
            )
        except Exception as exc:
            await self._say(message, f"Не смог создать сессию: {exc}", reply=False)

    async def _cmd_sessions(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        bindings = self.db.list_chat(message.chat.id)
        if not bindings:
            await self._say(message, "Привязок пока нет.")
            return
        lines = ["Сессии этого чата:"]
        for item in bindings:
            link = self._topic_link(item.chat_id, item.thread_id)
            thread = f"тема {item.thread_id}" if item.thread_id else "основной чат"
            lines.append(f"• {item.title} — {thread}, {item.session_id[:16]}… {link or ''}".rstrip())
        await self._say(message, "\n".join(lines)[:3900])

    async def _cmd_status(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        thread_id = self._thread_id(message)
        binding = self.db.get(message.chat.id, thread_id)
        if binding is None:
            await self._say(message, "В этом чате ещё нет сессии. Напиши сообщение или /new.")
            return
        try:
            info = await self.client.session_info(binding.session_id)
        except Exception as exc:
            await self._say(message, f"OpenCode недоступен: {exc}")
            return
        lines = [
            f"Сессия: {binding.session_id}",
            f"Папка: {binding.directory}",
            f"Название: {info.get('title') or binding.title}",
        ]
        model = info.get("model") or {}
        if model:
            variant = model.get("variant")
            suffix = f" ({variant})" if variant else ""
            lines.append(f"Модель: {model.get('providerID')}/{model.get('id')}{suffix}")
        if info.get("agent"):
            lines.append(f"Агент: {info['agent']}")
        if info.get("outcome"):
            lines.append(f"Итог: {info['outcome']}")
        cost = info.get("cost")
        if cost:
            lines.append(f"Стоимость: ${cost:.4f}")
        tokens = info.get("tokens") or {}
        if tokens:
            lines.append(
                f"Токены: in {tokens.get('input', 0)}, out {tokens.get('output', 0)}"
            )
        time_info = info.get("time") or {}
        if time_info.get("busy"):
            lines.append("Статус: работает")
        await self._say(message, "\n".join(lines))

    async def _cmd_debug(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        thread_id = self._thread_id(message)
        binding = self.db.get(message.chat.id, thread_id)
        if binding is None:
            await self._say(message, "В этом чате ещё нет сессии.")
            return
        try:
            info = await self.client.session_info(binding.session_id)
            export = await self.client.export_session(binding.session_id)
            instructions = await self.client.list_instructions(binding.session_id)
        except Exception as exc:
            await self._say(message, f"Не смог собрать дамп: {exc}")
            return
        payload = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "chat_id": message.chat.id,
            "thread_id": thread_id,
            "binding": asdict(binding),
            "session": info,
            "instructions": instructions,
            "export": export,
            "config": {
                "model": self.config.opencode_model,
                "workspace": str(self.config.workspace_dir),
                "voice_lang": self.config.voice_lang,
                "log_level": self.config.log_level,
            },
            "bridge_log_tail": self._log_tail(200),
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode(
            "utf-8"
        )
        document = BufferedInputFile(
            raw, filename=f"debug-{binding.session_id}.json"
        )
        try:
            await self.bot.send_document(
                message.chat.id,
                document,
                message_thread_id=thread_id or None,
                caption=f"Дамп сессии {binding.session_id}",
                reply_parameters=ReplyParameters(message_id=message.message_id),
            )
        except Exception as exc:
            await self._say(message, f"Не смог отправить дамп: {exc}")

    def _log_tail(self, lines: int = 200) -> str:
        try:
            with self.config.log_file.open("r", encoding="utf-8", errors="replace") as handle:
                return "".join(handle.readlines()[-lines:])
        except OSError:
            return ""

    async def _cmd_stop(self, message: Message) -> None:
        if not self._is_allowed(message.from_user.id):
            return
        thread_id = self._thread_id(message)
        binding = self.db.get(message.chat.id, thread_id)
        if binding is None:
            await self._say(message, "Нечего останавливать.")
            return
        try:
            result = await self.client.interrupt(binding.session_id)
            stopped = isinstance(result, dict) and result.get("interrupted")
            await self._say(message, "Остановил." if stopped else "Агент сейчас не работает.")
        except Exception as exc:
            await self._say(message, f"Не смог остановить: {exc}")

    # ------------------------------------------------------------------ text

    async def _on_text(self, message: Message) -> None:
        if message.from_user is None or message.from_user.is_bot:
            return
        if not self._is_allowed(message.from_user.id):
            return
        text = (message.text or "").strip()
        if not text or text.startswith("/"):
            return
        await self._start_run(message, text)

    async def _on_voice(self, message: Message) -> None:
        if message.from_user is None or message.from_user.is_bot:
            return
        if not self._is_allowed(message.from_user.id):
            return
        if not self.config.voice_enabled:
            await self._say(message, "Голосовые сообщения выключены.")
            return
        voice = message.voice
        if voice is None:
            return
        if voice.file_size and voice.file_size > 20 * 1024 * 1024:
            await self._say(message, "Голосовое больше 20 МБ.")
            return

        upload_dir = (
            self.config.workspace_dir / ".tg-uploads" / str(abs(message.chat.id))
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        path = upload_dir / f"{message.message_id}-{voice.file_unique_id[:10]}.oga"
        placeholder = await self._say(message, "🎙 Расшифровываю…")
        try:
            await self.bot.download(voice.file_id, destination=path)
            text = await transcribe_voice(path, self.voice)
        except Exception as exc:
            try:
                await self.bot.edit_message_text(
                    text=f"⚠️ Не смог расшифровать: {exc}",
                    chat_id=placeholder.chat.id,
                    message_id=placeholder.message_id,
                )
            except Exception:
                pass
            return
        finally:
            path.unlink(missing_ok=True)

        text = text.strip()
        if not text:
            try:
                await self.bot.edit_message_text(
                    text="Не расслышал.",
                    chat_id=placeholder.chat.id,
                    message_id=placeholder.message_id,
                )
            except Exception:
                pass
            return

        log.info(
            "voice transcribed chat=%s chars=%d duration=%s",
            message.chat.id,
            len(text),
            voice.duration,
        )

        try:
            await self.bot.edit_message_text(
                text=f"🎙 {text[:3500]}",
                chat_id=placeholder.chat.id,
                message_id=placeholder.message_id,
            )
        except Exception:
            pass
        await self._start_run(message, text)

    async def _on_media(self, message: Message) -> None:
        if message.from_user is None or message.from_user.is_bot:
            return
        if not self._is_allowed(message.from_user.id):
            return
        if message.document and not (message.document.mime_type or "").startswith(
            "image/"
        ):
            await self._say(message, "Пока принимаю только изображения.")
            return
        if message.media_group_id:
            key = (message.chat.id, self._thread_id(message), message.media_group_id)
            self.albums.setdefault(key, []).append(message)
            if key not in self.album_tasks:
                self.album_tasks[key] = asyncio.create_task(self._flush_album(key))
            return
        await self._process_media([message])

    async def _flush_album(self, key: tuple[int, int, str]) -> None:
        await asyncio.sleep(1.2)
        messages = self.albums.pop(key, [])
        self.album_tasks.pop(key, None)
        if messages and not self._stopping:
            await self._process_media(messages)

    async def _process_media(self, messages: list[Message]) -> None:
        first = messages[0]
        files: list[dict] = []
        for message in messages:
            try:
                files.append(await self._download_image(message))
            except Exception as exc:
                await self._say(first, f"Не смог принять изображение: {exc}")
                return
        caption = next(
            (message.caption.strip() for message in messages if message.caption), ""
        )
        text = caption or (
            "Посмотри изображение." if len(files) == 1 else "Посмотри изображения."
        )
        log.info(
            "media batch chat=%s thread=%s images=%d",
            first.chat.id,
            self._thread_id(first),
            len(files),
        )
        await self._start_run(first, text, files)

    async def _download_image(self, message: Message) -> dict:
        if message.photo:
            photo = message.photo[-1]
            file_id = photo.file_id
            unique = photo.file_unique_id
            size = photo.file_size or 0
            ext = "jpg"
        elif message.document:
            document = message.document
            file_id = document.file_id
            unique = document.file_unique_id
            size = document.file_size or 0
            mime = document.mime_type or "image/jpeg"
            ext = {
                "image/jpeg": "jpg",
                "image/png": "png",
                "image/webp": "webp",
                "image/gif": "gif",
            }.get(mime) or Path(document.file_name or "").suffix.lower().lstrip(".")
            if ext not in {"jpg", "jpeg", "png", "webp", "gif"}:
                ext = "img"
        else:
            raise ValueError("это не изображение")

        if size > 20 * 1024 * 1024:
            raise ValueError("файл больше 20 МБ")

        upload_dir = (
            self.config.workspace_dir / ".tg-uploads" / str(abs(message.chat.id))
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        path = upload_dir / f"{message.message_id}-{unique[:10]}.{ext}"
        await self.bot.download(file_id, destination=path)
        if not path.exists():
            raise ValueError("Telegram не отдал файл")
        with path.open("rb") as handle:
            head = handle.read(16)
        actual = None
        if head.startswith(b"\x89PNG"):
            actual = "png"
        elif head.startswith(b"\xff\xd8\xff"):
            actual = "jpg"
        elif head.startswith(b"GIF8"):
            actual = "gif"
        elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            actual = "webp"
        if actual and ext != actual and not (actual == "jpg" and ext == "jpeg"):
            corrected = path.with_suffix(f".{actual}")
            path.rename(corrected)
            path = corrected
        return {
            "uri": path.as_uri(),
            "name": path.name,
            "description": "Изображение из Telegram",
        }

    async def _start_run(
        self, message: Message, text: str, files: list[dict] | None = None
    ) -> None:
        if self._stopping:
            return
        thread_id = self._thread_id(message)
        try:
            binding = await self._ensure_binding(message, thread_id)
        except Exception as exc:
            await self._say(message, f"Не смог создать сессию: {exc}")
            return

        run = Run(
            chat_id=message.chat.id,
            thread_id=thread_id,
            reply_to=message.message_id,
        )
        existing = self.runs.get(binding.session_id)
        if existing is not None and not existing.done:
            await self._say(message, "Агент ещё работает. /stop чтобы прервать.")
            return

        try:
            status = await self.bot.send_message(
                message.chat.id,
                "⏳ Смотрю изображение…" if files else "⏳ Работаю…",
                message_thread_id=thread_id or None,
                reply_parameters=ReplyParameters(message_id=message.message_id),
            )
            run.status_message_id = status.message_id
            self.runs[binding.session_id] = run
            log.info(
                "run start session=%s chat=%s thread=%s chars=%d files=%d",
                binding.session_id,
                message.chat.id,
                thread_id,
                len(text),
                len(files or []),
            )
            await self.client.prompt(binding.session_id, text, files)
        except Exception as exc:
            self.runs.pop(binding.session_id, None)
            if run.status_message_id:
                try:
                    await self.bot.edit_message_text(
                        text=f"⚠️ {exc}",
                        chat_id=run.chat_id,
                        message_id=run.status_message_id,
                    )
                except Exception:
                    pass
            else:
                await self._say(message, f"⚠️ {exc}")
