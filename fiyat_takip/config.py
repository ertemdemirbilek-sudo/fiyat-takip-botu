"""Bot yapılandırma ayarlarını .env dosyasından yükler."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "fiyat_takip.db"


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    check_interval_minutes: int
    db_path: Path
    allowed_user_ids: frozenset[int]
    request_timeout_seconds: float
    request_delay_seconds: float
    default_chat_id: int | None = None


def load_config(env_path: Path | None = None) -> Config:
    """Ortam değişkenlerinden bot ayarlarını okur."""
    load_dotenv(dotenv_path=env_path or (PROJECT_ROOT / ".env"))

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or token == "BURAYA_BOTFATHER_TOKEN_YAZIN":
        raise ValueError(
            "TELEGRAM_BOT_TOKEN ayarlanmamış! Lütfen .env dosyasına "
            "@BotFather'dan aldığınız token değerini yazın."
        )

    raw_interval = os.getenv("CHECK_INTERVAL_MINUTES", "10").strip()
    try:
        interval = max(1, int(raw_interval))
    except ValueError:
        interval = 10

    raw_db = os.getenv("DB_PATH", "").strip()
    db_path = Path(raw_db) if raw_db else DEFAULT_DB_PATH
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    raw_users = os.getenv("ALLOWED_USER_IDS", "").strip()
    allowed_ids: set[int] = set()
    if raw_users:
        for part in raw_users.split(","):
            part = part.strip()
            if part.isdigit():
                allowed_ids.add(int(part))

    raw_timeout = os.getenv("REQUEST_TIMEOUT_SECONDS", "20").strip()
    try:
        timeout = max(5.0, float(raw_timeout))
    except ValueError:
        timeout = 20.0

    raw_delay = os.getenv("REQUEST_DELAY_SECONDS", "1.5").strip()
    try:
        delay = max(0.0, float(raw_delay))
    except ValueError:
        delay = 1.5

    raw_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    default_chat_id: int | None = None
    if raw_chat_id and raw_chat_id.lstrip("-").isdigit():
        default_chat_id = int(raw_chat_id)

    return Config(
        telegram_bot_token=token,
        check_interval_minutes=interval,
        db_path=db_path,
        allowed_user_ids=frozenset(allowed_ids),
        request_timeout_seconds=timeout,
        request_delay_seconds=delay,
        default_chat_id=default_chat_id,
    )
