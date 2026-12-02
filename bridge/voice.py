from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path


class VoiceError(RuntimeError):
    pass


@dataclass(frozen=True)
class VoiceConfig:
    ffmpeg_cmd: str = "ffmpeg"
    voicium_cmd: str = "voicium"
    voicium_lib: str = ""
    language: str = "ru"
    timeout: float = 180.0


def _environment(lib_path: str) -> dict[str, str]:
    env = os.environ.copy()
    if lib_path:
        existing = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{lib_path}:{existing}" if existing else lib_path
    return env


async def _run(command: list[str], env: dict[str, str], timeout: float) -> str:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    try:
        raw, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise VoiceError(f"команда не уложилась в {timeout:.0f} с")
    output = raw.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        tail = output.splitlines()[-1] if output else f"код {process.returncode}"
        raise VoiceError(tail)
    return output


async def transcribe_voice(audio_path: Path, config: VoiceConfig) -> str:
    """Convert a Telegram voice file to WAV and run local Voicium transcription."""
    wav_path = audio_path.with_suffix(".wav")
    env = _environment(config.voicium_lib)
    try:
        await _run(
            [
                config.ffmpeg_cmd,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(audio_path),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(wav_path),
            ],
            env,
            config.timeout,
        )
        text = await _run(
            [
                config.voicium_cmd,
                "transcribe",
                str(wav_path),
                "--lang",
                config.language,
                "--backend",
                "auto",
            ],
            env,
            config.timeout,
        )
    finally:
        wav_path.unlink(missing_ok=True)

    if not text or text.lower().startswith("error:"):
        raise VoiceError(text or "пустая расшифровка")
    return text
