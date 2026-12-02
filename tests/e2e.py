from __future__ import annotations

import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bridge.app import Bridge  # noqa: E402
from bridge.config import load_config  # noqa: E402
from tests.fake_bot_api import FakeBotAPI  # noqa: E402

USER = {"id": 42, "is_bot": False, "first_name": "Ruslan", "username": "ruslan"}
PRIVATE = {"id": 42, "type": "private", "first_name": "Ruslan", "username": "ruslan"}
GROUP = {"id": -1001234567890, "type": "supergroup", "title": "Agent test", "is_forum": True}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def wait_idle(bridge: Bridge, timeout: float = 180.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while bridge.runs and loop.time() < deadline:
        await asyncio.sleep(0.25)


async def main() -> None:
    fake = FakeBotAPI()
    base = await fake.start(port=0)
    workdir = Path(tempfile.mkdtemp(prefix="tg-opencode-e2e-"))
    db_path = workdir / "bridge.sqlite3"

    sample = ROOT / "tests" / "fixtures" / "jfk.wav"
    voice_path = workdir / "voice.oga"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(sample),
            "-c:a",
            "libopus",
            "-b:a",
            "32k",
            str(voice_path),
        ],
        check=True,
    )
    fake.voice_bytes = voice_path.read_bytes()

    os.environ.update(
        {
            "TELEGRAM_BOT_TOKEN": fake.token,
            "TELEGRAM_API_BASE": base,
            "ALLOWED_USER_IDS": "42",
            "WORKSPACE_DIR": str(workdir),
            "DB_PATH": str(db_path),
            "OPENCODE_MANAGED": "1",
            "OPENCODE_PORT": str(free_port()),
            "OPENCODE_PASSWORD": "",
            "OPENCODE_AGENT": "build",
            "AGENTS_MD_PATH": str(ROOT / "tests" / "fixtures" / "AGENTS.md"),
            "STREAM_INTERVAL": "0.8",
            "VOICE_LANG": "en",
        }
    )
    config = load_config()
    bridge = Bridge(config)
    task = asyncio.create_task(bridge.run(), name="bridge")
    try:
        probe = asyncio.create_task(fake.me_seen.wait())
        done, _ = await asyncio.wait(
            [probe, task], timeout=30, return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            task.result()
        if not fake.me_seen.is_set():
            raise TimeoutError("bot did not call getMe")
        print("bot connected to fake API")

        await fake.push(PRIVATE, USER, "Reply with exactly one word: pong")
        record = await fake.wait_for_text("pong", timeout=180)
        print(f"private ok: {record['method']} -> {record['message']['text']!r}")

        binding = bridge.db.get(PRIVATE["id"], 0)
        assert binding is not None
        info = await bridge.client.session_info(binding.session_id)
        model = info.get("model") or {}
        print(f"model: {model.get('providerID')}/{model.get('id')}")
        assert model.get("providerID") == "opencode-go", model
        assert model.get("id") == "deepseek-v4.1-flash", model
        assert model.get("variant") == "max", model
        assert info.get("agent") == "build", info

        entries = await bridge.client.list_instructions(binding.session_id)
        keys = [entry.get("key") for entry in entries]
        print("instructions:", keys)
        assert "telegram-plain" in keys
        assert "caveman-ultra" in keys
        assert "agents-md" in keys
        agents_md = next(
            entry.get("value") for entry in entries if entry.get("key") == "agents-md"
        )
        assert "Test agent instructions" in str(agents_md)

        await fake.push(PRIVATE, USER, "/debug")
        for _ in range(60):
            if any(call[0] == "sendDocument" for call in fake.calls):
                break
            await asyncio.sleep(0.5)
        else:
            raise TimeoutError("debug document was not sent")
        print("debug ok")

        await fake.push(GROUP, USER, "/new smoke topic")
        topic = None
        for _ in range(120):
            topic = next(
                (c for c in fake.calls if c[0] == "createForumTopic"), None
            )
            if topic:
                break
            await asyncio.sleep(0.5)
        if not topic:
            raise TimeoutError("createForumTopic was not called")
        greeting = None
        for _ in range(40):
            greeting = next(
                (
                    r
                    for r in fake.sent
                    if r["message"].get("message_thread_id")
                    and r["message"]["chat"]["id"] == GROUP["id"]
                ),
                None,
            )
            if greeting:
                break
            await asyncio.sleep(0.5)
        if not greeting:
            raise TimeoutError("bot did not post into the new topic")
        thread_id = greeting["message"]["message_thread_id"]
        print(f"topic created: {topic[1]} -> thread {thread_id}")

        await fake.push(GROUP, USER, "Reply with exactly one word: topic42", thread_id=thread_id)
        record = await fake.wait_for_text("topic42", timeout=180)
        assert record["message"].get("message_thread_id") == thread_id
        print(f"topic ok: {record['method']} -> {record['message']['text']!r}")

        await wait_idle(bridge)
        await fake.push_photo(
            GROUP, USER, "Reply with exactly one word: imageok", thread_id=thread_id
        )
        record = await fake.wait_for_text("imageok", timeout=180)
        assert record["message"].get("message_thread_id") == thread_id
        print(f"photo ok: {record['method']} -> {record['message']['text']!r}")

        await wait_idle(bridge)
        await fake.push_voice(GROUP, USER, thread_id=thread_id)
        record = await fake.wait_for_text("Americans", timeout=180)
        assert record["message"].get("message_thread_id") == thread_id
        print(f"voice ok: {record['method']} -> {record['message']['text']!r}")

        transcript = "\n".join(
            f"{r['method']}: {r['message'].get('text', '')[:120]!r}" for r in fake.sent
        )
        print("--- transcript ---")
        print(transcript)
    finally:
        try:
            await bridge.dp.stop_polling()
        except RuntimeError:
            pass
        try:
            await asyncio.wait_for(task, 30)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
        await fake.stop()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
