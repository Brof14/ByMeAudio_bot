"""Validated ByMeAudio settings."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_ids: frozenset[int]
    admin_username: str
    db_path: Path
    native_binary: Path
    model_dir: Path
    transcription_language: str
    beam_size: int
    max_file_size_mb: int
    max_duration_seconds: int
    max_pending_jobs: int
    user_cooldown_seconds: int
    log_path: Path

    @classmethod
    def from_env(cls) -> "Settings":
        token = os.getenv("BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("BOT_TOKEN is required. Set it in .env.")

        raw_admin_ids = os.getenv("ADMIN_IDS", "")
        try:
            admin_ids = frozenset(
                int(part.strip()) for part in raw_admin_ids.split(",") if part.strip()
            )
        except ValueError as exc:
            raise ValueError("ADMIN_IDS must contain comma-separated numeric IDs") from exc

        admin_username = os.getenv("ADMIN_USERNAME", "A7seniy").strip().lstrip("@").lower()
        if admin_username and not re.fullmatch(r"[a-z0-9_]{5,32}", admin_username):
            raise ValueError("ADMIN_USERNAME must be a Telegram username without @")

        def integer(name: str, default: int, low: int, high: int) -> int:
            try:
                value = int(os.getenv(name, str(default)).strip())
            except ValueError as exc:
                raise ValueError(f"{name} must be an integer") from exc
            if not low <= value <= high:
                raise ValueError(f"{name} must be between {low} and {high}")
            return value

        language = os.getenv("TRANSCRIPTION_LANGUAGE", "ru").strip().lower()
        if language not in {"ru", "en", "uk", "auto"}:
            raise ValueError("TRANSCRIPTION_LANGUAGE must be ru, en, uk or auto")

        return cls(
            bot_token=token,
            admin_ids=admin_ids,
            admin_username=admin_username,
            db_path=Path(os.getenv("DB_PATH", "data/audio_bot.db")),
            native_binary=Path(os.getenv("TINYASR_BINARY", "/usr/local/bin/bymeaudio-tinyasr")),
            model_dir=Path(os.getenv("MODEL_DIR", "/app/models")),
            transcription_language=language,
            beam_size=integer("TINYASR_BEAM_SIZE", 2, 1, 8),
            max_file_size_mb=integer("MAX_FILE_SIZE_MB", 20, 1, 20),
            max_duration_seconds=integer("MAX_DURATION_SECONDS", 900, 30, 3600),
            max_pending_jobs=integer("MAX_PENDING_JOBS", 4, 1, 30),
            user_cooldown_seconds=integer("USER_COOLDOWN_SECONDS", 3, 0, 600),
            log_path=Path(os.getenv("LOG_PATH", "bot.log")),
        )
