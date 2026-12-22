"""Runtime settings, read from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader so the app has no extra dependency for it."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path(os.getenv("DATABASE_PATH", BASE_DIR / "data" / "tracker.db"))
    snapshot_dir: Path = Path(os.getenv("SNAPSHOT_DIR", BASE_DIR / "data" / "snapshots"))

    # Daily automatic refresh (24h clock) in the given timezone.
    daily_refresh_time: str = os.getenv("DAILY_REFRESH_TIME", "07:00")
    timezone: str = os.getenv("TIMEZONE", "Asia/Kolkata")
    # Run a scan at startup when the last successful scan is older than this.
    catch_up_hours: int = int(os.getenv("CATCH_UP_HOURS", "24"))
    enable_scheduler: bool = _bool("ENABLE_SCHEDULER", True)

    # Scanning limits.
    max_items_per_source: int = int(os.getenv("MAX_ITEMS_PER_SOURCE", "40"))
    request_timeout: float = float(os.getenv("REQUEST_TIMEOUT", "20"))
    article_max_chars: int = int(os.getenv("ARTICLE_MAX_CHARS", "20000"))
    fetch_workers: int = int(os.getenv("FETCH_WORKERS", "6"))
    user_agent: str = os.getenv(
        "USER_AGENT",
        "Mozilla/5.0 (compatible; FDI-ODI-Tracker/1.0; +https://github.com/)",
    )
    # Allow user-added URLs that resolve to private/loopback addresses (off by default).
    allow_private_urls: bool = _bool("ALLOW_PRIVATE_URLS", False)

    # Currency conversion used to show every amount in both USD and INR.
    usd_inr_rate: float = float(os.getenv("USD_INR_RATE", "85.0"))
    eur_inr_rate: float = float(os.getenv("EUR_INR_RATE", "92.0"))
    gbp_inr_rate: float = float(os.getenv("GBP_INR_RATE", "108.0"))

    # Extraction: "rules" (offline heuristics) or "claude" (Claude API, more accurate).
    extractor: str = os.getenv("EXTRACTOR", "rules").strip().lower()
    claude_model: str = os.getenv("CLAUDE_MODEL", "claude-opus-5-6")
    claude_effort: str = os.getenv("CLAUDE_EFFORT", "low")

    # Snapshot: "image" uses the article's preview image (og:image);
    # "screenshot" also captures a page screenshot with Playwright (must be installed).
    snapshot_mode: str = os.getenv("SNAPSHOT_MODE", "image").strip().lower()


settings = Settings()
