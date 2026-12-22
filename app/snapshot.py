"""Optional page screenshots (SNAPSHOT_MODE=screenshot), using Playwright if installed."""

from __future__ import annotations

import logging
from pathlib import Path

from .config import settings

log = logging.getLogger(__name__)


def capture_screenshots(jobs: list[tuple[int, str]]) -> dict[int, str]:
    """Take a screenshot of each (deal_id, url). Returns {deal_id: file name}."""
    if settings.snapshot_mode != "screenshot" or not jobs:
        return {}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.warning("SNAPSHOT_MODE=screenshot but Playwright is not installed; skipping screenshots")
        return {}

    out_dir = Path(settings.snapshot_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[int, str] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, user_agent=settings.user_agent)
        for deal_id, url in jobs:
            name = f"deal-{deal_id}.png"
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=int(settings.request_timeout * 1000))
                page.wait_for_timeout(1500)
                page.screenshot(path=str(out_dir / name), clip={"x": 0, "y": 0, "width": 1280, "height": 900})
                saved[deal_id] = name
            except Exception as exc:  # noqa: BLE001 - one failed page must not stop the rest
                log.warning("Screenshot failed for %s: %s", url, exc)
        browser.close()
    return saved
