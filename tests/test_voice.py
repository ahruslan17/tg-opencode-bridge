from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path

from bridge.voice import VoiceConfig, transcribe_voice

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = Path(
    os.getenv("VOICE_TEST_SAMPLE", str(ROOT / "tests" / "fixtures" / "jfk.wav"))
)


async def main() -> None:
    assert SAMPLE.exists(), f"missing sample: {SAMPLE}"
    with tempfile.TemporaryDirectory(prefix="tg-voice-test-") as temp_dir:
        ogg = Path(temp_dir) / "voice.oga"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(SAMPLE),
                "-c:a",
                "libopus",
                "-b:a",
                "32k",
                str(ogg),
            ],
            check=True,
        )
        config = VoiceConfig(
            language="en",
            voicium_lib=str(Path.home() / ".local" / "lib" / "voicium"),
        )
        text = await transcribe_voice(ogg, config)
        print(text)
        lowered = text.lower()
        assert "country" in lowered or "american" in lowered, text
    print("voice ok")


if __name__ == "__main__":
    asyncio.run(main())
