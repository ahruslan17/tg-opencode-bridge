from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw else default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw else default


@dataclass(frozen=True)
class Config:
    bot_token: str
    allowed_user_ids: frozenset[int]
    allow_all_users: bool
    telegram_api_base: str | None

    opencode_url: str
    opencode_password: str
    opencode_managed: bool
    opencode_port: int
    opencode_cmd: str
    opencode_model: str
    opencode_variant: str
    opencode_agent: str
    agents_md_path: Path | None
    caveman_level: str

    workspace_dir: Path
    db_path: Path

    stream_interval: float
    auto_approve_permissions: bool
    telegram_proxy: str | None

    voice_enabled: bool
    voice_lang: str
    voicium_cmd: str
    voicium_lib: str
    ffmpeg_cmd: str
    voice_timeout: float

    log_level: str
    log_file: Path


def load_config() -> Config:
    load_dotenv(PROJECT_ROOT / ".env")

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is required (see .env.example)")

    raw_ids = os.getenv("ALLOWED_USER_IDS", "").strip()
    allow_all = raw_ids == "*"
    ids = frozenset(
        int(part) for part in raw_ids.replace(" ", "").split(",") if part and part != "*"
    )
    if not allow_all and not ids:
        raise SystemExit("ALLOWED_USER_IDS is empty: set your numeric id or '*' for local tests")

    password = os.getenv("OPENCODE_PASSWORD", "").strip()
    managed_default = not password
    workspace = Path(os.getenv("WORKSPACE_DIR", str(Path.home()))).expanduser().resolve()
    db_path = Path(
        os.getenv("DB_PATH", str(PROJECT_ROOT / "data" / "bridge.sqlite3"))
    ).expanduser()
    if not db_path.is_absolute():
        db_path = (PROJECT_ROOT / db_path).resolve()

    log_file = Path(os.getenv("LOG_FILE", str(PROJECT_ROOT / "data" / "bridge.log"))).expanduser()
    if not log_file.is_absolute():
        log_file = (PROJECT_ROOT / log_file).resolve()

    voicium_lib = os.getenv("VOICIUM_LIB")
    if voicium_lib is None:
        candidate = Path.home() / ".local" / "lib" / "voicium"
        voicium_lib = str(candidate) if candidate.exists() else ""
    voicium_lib = voicium_lib.strip()
    if voicium_lib:
        voicium_lib = str(Path(voicium_lib).expanduser())

    agents_md_raw = os.getenv(
        "AGENTS_MD_PATH", "~/.config/opencode/AGENTS.md"
    ).strip()
    agents_md_path = Path(agents_md_raw).expanduser() if agents_md_raw else None

    return Config(
        bot_token=token,
        allowed_user_ids=ids,
        allow_all_users=allow_all,
        telegram_api_base=(os.getenv("TELEGRAM_API_BASE") or "").strip() or None,
        opencode_url=os.getenv("OPENCODE_URL", "http://127.0.0.1:4097").rstrip("/"),
        opencode_password=password,
        opencode_managed=_bool("OPENCODE_MANAGED", managed_default),
        opencode_port=_int("OPENCODE_PORT", 4097),
        opencode_cmd=os.path.expanduser(os.getenv("OPENCODE_CMD", "opencode")),
        opencode_model=os.getenv(
            "OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash"
        ).strip(),
        opencode_variant=os.getenv("OPENCODE_VARIANT", "max").strip(),
        opencode_agent=os.getenv("OPENCODE_AGENT", "build").strip() or "build",
        agents_md_path=agents_md_path,
        caveman_level=os.getenv("CAVEMAN_LEVEL", "ultra").strip().lower(),
        workspace_dir=workspace,
        db_path=db_path,
        stream_interval=_float("STREAM_INTERVAL", 1.2),
        auto_approve_permissions=_bool("AUTO_APPROVE_PERMISSIONS", False),
        telegram_proxy=(os.getenv("TELEGRAM_PROXY") or "").strip() or None,
        voice_enabled=_bool("VOICE_ENABLED", True),
        voice_lang=os.getenv("VOICE_LANG", "ru").strip() or "ru",
        voicium_cmd=os.getenv("VOICIUM_CMD", "voicium"),
        voicium_lib=voicium_lib,
        ffmpeg_cmd=os.getenv("FFMPEG_CMD", "ffmpeg"),
        voice_timeout=_float("VOICE_TIMEOUT", 180.0),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
        log_file=log_file,
    )
