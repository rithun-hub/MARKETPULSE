"""Application settings and logging configuration for MARKETPULSE."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _resolve_path(raw_path: str, default_rel: str) -> Path:
    val = (raw_path or default_rel).strip()
    path = Path(val)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "MARKETPULSE")
    app_env: str = os.getenv("APP_ENV", "development")
    base_dir: Path = BASE_DIR
    database_path: Path = _resolve_path(os.getenv("DATABASE_PATH", ""), "database/marketpulse.db")
    exports_dir: Path = _resolve_path(os.getenv("EXPORTS_DIR", ""), "exports")
    logs_dir: Path = _resolve_path(os.getenv("LOGS_DIR", ""), "logs")
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()

    quote_cache_ttl_seconds: int = int(os.getenv("QUOTE_CACHE_TTL_SECONDS", "300"))
    history_cache_ttl_seconds: int = int(os.getenv("HISTORY_CACHE_TTL_SECONDS", "3600"))
    macro_cache_ttl_seconds: int = int(os.getenv("MACRO_CACHE_TTL_SECONDS", "43200"))
    news_cache_ttl_seconds: int = int(os.getenv("NEWS_CACHE_TTL_SECONDS", "1800"))
    request_timeout_seconds: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "12"))

    alpha_vantage_api_key: str = os.getenv("ALPHA_VANTAGE_API_KEY", "").strip()
    coingecko_api_key: str = os.getenv("COINGECKO_API_KEY", "").strip()


settings = Settings()


def configure_logging() -> logging.Logger:
    """Configure application-wide file and stream logging cleanly."""
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    settings.exports_dir.mkdir(parents=True, exist_ok=True)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("marketpulse")
    if logger.handlers:
        return logger

    level = getattr(logging, settings.log_level, logging.INFO)
    logger.setLevel(level)

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(settings.logs_dir / "marketpulse.log", encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(level)
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False
    return logger
