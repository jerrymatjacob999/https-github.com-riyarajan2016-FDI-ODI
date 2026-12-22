"""One scan: read every enabled source, extract deals, store the new ones."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from . import db
from .config import settings
from .extractor import Extraction, extract, is_candidate
from .fetcher import Article, FeedItem, FetchError, fetch_article, list_items, make_client
from .snapshot import capture_screenshots

log = logging.getLogger(__name__)

_scan_lock = threading.Lock()


@dataclass
class ScanResult:
    run_id: int
    new_deals: int
    articles_checked: int
    errors: list[str]


def is_running() -> bool:
    return _scan_lock.locked()


def _extract(article: Article, item: FeedItem, source_name: str) -> Extraction:
    title = article.title or item.title
    description = article.description or item.summary
    if settings.extractor == "claude":
        from .llm_extractor import LLMExtractionError, extract_with_claude

        try:
            return extract_with_claude(title, description, article.text, source_name)
        except LLMExtractionError as exc:
            log.warning("Claude extraction failed for %s (%s); using rules", article.url, exc)
    return extract(title, description, article.text, article.paragraphs)


def _process_item(client: httpx.Client, source: dict, item: FeedItem) -> dict | None:
    try:
        article = fetch_article(client, item.url)
    except FetchError as exc:
        # Paywalled or blocked article: fall back to what the feed told us.
        log.info("Article fetch failed (%s); using feed text", exc)
        article = Article(url=item.url, title=item.title, description=item.summary)
    result = _extract(article, item, source["name"])
    db.mark_seen(item.url)
    if not result.relevant:
        return None
    return {
        "url": item.url,
        "title": article.title or item.title,
        "source_id": source["id"],
        "source_name": source["name"],
        "published_at": item.published or article.published,
        "direction": result.direction,
        "deal_type": result.deal_type,
        "entities": result.entities,
        "amount_text": result.amount_text,
        "amount_usd_m": result.amount_usd_m,
        "amount_inr_cr": result.amount_inr_cr,
        "summary": result.summary,
        "image_url": article.image_url,
        "state": result.state,
        "city": result.city,
        "extractor": result.extractor,
    }


def scan_source(client: httpx.Client, source: dict) -> tuple[list[dict], int, str]:
    """Returns (new deals, articles checked, status text)."""
    items, method = list_items(client, source["url"])
    fresh = [i for i in items[: settings.max_items_per_source] if not db.is_seen(i.url)]
    candidates = []
    for item in fresh:
        if is_candidate(item.title, item.summary):
            candidates.append(item)
        else:
            db.mark_seen(item.url)

    deals: list[dict] = []
    with ThreadPoolExecutor(max_workers=settings.fetch_workers) as pool:
        for deal in pool.map(lambda it: _process_item(client, source, it), candidates):
            if deal:
                deals.append(deal)
    status = f"ok via {method}: {len(items)} items, {len(candidates)} checked, {len(deals)} deals"
    return deals, len(candidates), status


def run_scan(trigger: str = "manual", source_ids: list[int] | None = None,
             transport: httpx.BaseTransport | None = None) -> ScanResult | None:
    """Run a scan now. Returns None if another scan is already running."""
    if not _scan_lock.acquire(blocking=False):
        return None
    try:
        return _run_locked(trigger, source_ids, transport)
    finally:
        _scan_lock.release()


def _run_locked(trigger: str, source_ids: list[int] | None,
                transport: httpx.BaseTransport | None = None) -> ScanResult:
    run_id = db.start_run(trigger)
    sources = db.list_sources(enabled_only=source_ids is None)
    if source_ids is not None:
        sources = [s for s in sources if s["id"] in source_ids]
    new_deals, checked, errors = 0, 0, []
    screenshot_jobs: list[tuple[int, str]] = []
    with make_client(transport) as client:
        for source in sources:
            try:
                deals, n_checked, status = scan_source(client, source)
            except Exception as exc:  # noqa: BLE001 - keep scanning the other sources
                status = f"error: {exc}"
                errors.append(f"{source['name']}: {exc}")
                deals, n_checked = [], 0
                log.warning("Source %s failed: %s", source["name"], exc)
            for deal in deals:
                deal_id = db.insert_deal(deal)
                if deal_id:
                    new_deals += 1
                    screenshot_jobs.append((deal_id, deal["url"]))
            checked += n_checked
            db.update_source(source["id"], last_scanned_at=db.now_iso(), last_status=status)

    for deal_id, name in capture_screenshots(screenshot_jobs).items():
        db.update_deal_snapshot(deal_id, name)

    status = "ok" if not errors else ("partial" if len(errors) < len(sources) else "failed")
    db.finish_run(run_id, status, new_deals, checked, errors)
    log.info("Scan %s finished: %s new deals, %s articles, %s errors", run_id, new_deals, checked, len(errors))
    return ScanResult(run_id, new_deals, checked, errors)


def run_scan_in_background(trigger: str = "manual", source_ids: list[int] | None = None) -> bool:
    """Start a scan in a background thread. False if one is already running."""
    if not _scan_lock.acquire(blocking=False):
        return False

    def worker() -> None:
        try:
            _run_locked(trigger, source_ids)
        except Exception:  # noqa: BLE001
            log.exception("Background scan failed")
        finally:
            _scan_lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return True
