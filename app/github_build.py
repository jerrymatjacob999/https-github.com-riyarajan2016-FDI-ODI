"""Scan and build the static dashboard for GitHub Pages.

Used by the GitHub Action (.github/workflows/scan.yml). Results are stored as
JSON files in data/ (committed back to the repository) so each daily run only
adds new deals:

    data/deals.json      every deal found (kept for KEEP_DAYS)
    data/seen_urls.json  articles already checked, so they are not fetched again
    data/status.json     last scan result and each source's status

The site is written to --site-dir: the dashboard files plus a copy of
deals.json and status.json, read by the page in "static" mode.

Run locally with:  python -m app.github_build --site-dir _site
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

from . import db, pipeline, rm
from .config import BASE_DIR, settings
from .fetcher import FetchError, fetch_article
from .geo import geotag
from .pipeline import run_scan
from .sources import InvalidSourceURL, validate_url

log = logging.getLogger("github_build")

KEEP_DAYS = int(os.getenv("KEEP_DAYS", "365"))
SEEN_KEEP_DAYS = int(os.getenv("SEEN_KEEP_DAYS", "120"))
STATIC_DIR = Path(__file__).parent / "static"


def _read_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load_sources(sources_file: Path) -> tuple[list[dict], list[str]]:
    """Read sources.json. Returns (valid sources, problems)."""
    config = _read_json(sources_file, {"sources": []})
    valid, problems, seen_urls = [], [], set()
    for entry in config.get("sources", []):
        name = str(entry.get("name") or "").strip()
        try:
            url = validate_url(str(entry.get("url") or ""))
        except InvalidSourceURL as exc:
            problems.append(f"{name or entry.get('url')}: {exc}")
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        valid.append({
            "name": name or url,
            "url": url,
            "category": str(entry.get("category") or "custom"),
            "enabled": entry.get("enabled", True) is not False,
        })
    return valid, problems


def sources_branch() -> str:
    """Branch whose sources.json the dashboard links to."""
    if os.getenv("GITHUB_BASE_REF"):  # pull request runs: GITHUB_REF_NAME is "<n>/merge"
        return os.environ["GITHUB_BASE_REF"]
    ref = os.getenv("GITHUB_REF_NAME", "")
    return ref if ref and os.getenv("GITHUB_REF_TYPE", "branch") == "branch" else "main"


def backfill_locations(deals: list[dict]) -> None:
    """Geo-tag deals saved before geo-tagging existed (no "state" key), once.

    The article is read again for its full text; if that fails, the headline and
    summary are used. Deals already tagged (even as unknown) are left alone.
    """
    todo = [d for d in deals if "state" not in d]
    if not todo:
        return

    def tag(deal: dict) -> None:
        text = ""
        try:
            text = fetch_article(client, deal["url"]).text
        except FetchError as exc:
            log.info("Backfill fetch failed for %s: %s", deal["url"], exc)
        deal["state"], deal["city"] = geotag(deal.get("title") or "", deal.get("summary") or "", text)

    with pipeline.make_client() as client:
        with ThreadPoolExecutor(max_workers=settings.fetch_workers) as pool:
            list(pool.map(tag, todo))
    log.info("Geo-tagged %d saved deals", len(todo))


def rm_summary(deals: list[dict]) -> dict:
    counts: dict[str, dict[str, int]] = {}
    for d in deals:
        for label in d["rm_labels"]:
            c = counts.setdefault(label, {"total": 0, "FDI": 0, "ODI": 0})
            c["total"] += 1
            if d["direction"] in ("FDI", "ODI"):
                c[d["direction"]] += 1
    return {"states": rm.load_mapping(), "rms": rm.all_rms(), "counts": counts}


def _cutoff(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()


def build(data_dir: Path, site_dir: Path | None, sources_file: Path, scan: bool = True) -> dict:
    tmp = Path(tempfile.mkdtemp())
    object.__setattr__(settings, "database_path", tmp / "build.db")
    object.__setattr__(settings, "snapshot_dir", tmp / "snapshots")
    db.init_db()

    # Sources come from sources.json, not the built-in list.
    for source in db.list_sources():
        db.delete_source(source["id"])
    sources, problems = load_sources(sources_file)
    for s in sources:
        created = db.add_source(s["name"], s["url"], s["category"])
        db.update_source(created["id"], enabled=int(s["enabled"]))
    ids_by_name = {s["name"]: s["id"] for s in db.list_sources()}

    # Restore earlier results.
    previous = _read_json(data_dir / "deals.json", [])
    derived = ("id", "indian_entities", "foreign_entities", "other_entities", "rms", "rm_labels")
    previous = [{k: v for k, v in d.items() if k not in derived} for d in previous]
    if scan:
        backfill_locations(previous)
    for deal in previous:
        deal["source_id"] = ids_by_name.get(deal.get("source_name"))
        db.insert_deal(deal)
    seen = _read_json(data_dir / "seen_urls.json", {})
    with db.connect() as conn:
        conn.executemany("INSERT OR IGNORE INTO seen_urls (url, seen_at) VALUES (?, ?)", seen.items())

    errors: list[str] = list(problems)
    result = None
    if scan:
        trigger = {"schedule": "scheduled", "workflow_dispatch": "manual",
                   "push": "sources changed"}.get(os.getenv("GITHUB_EVENT_NAME", ""), "manual")
        result = run_scan(trigger=trigger)
        if result:
            errors += result.errors

    # Export.
    deals = [d for d in db.query_deals(limit=100000)
             if (d["published_at"] or d["fetched_at"]) >= _cutoff(KEEP_DAYS)]
    for d in deals:
        d.pop("snapshot_path", None)
    _write_json(data_dir / "deals.json", deals)

    seen_cutoff = _cutoff(SEEN_KEEP_DAYS)
    with db.connect() as conn:
        rows = conn.execute("SELECT url, seen_at FROM seen_urls WHERE seen_at >= ? ORDER BY url",
                            (seen_cutoff,)).fetchall()
    _write_json(data_dir / "seen_urls.json", {r["url"]: r["seen_at"] for r in rows})

    repo = os.getenv("GITHUB_REPOSITORY", "")
    server = os.getenv("GITHUB_SERVER_URL", "https://github.com")
    branch = sources_branch()
    status = {
        "generated_at": db.now_iso(),
        "last_run": db.last_run(finished_only=True),
        "new_deals": result.new_deals if result else 0,
        "errors": errors,
        "source_problems": problems,
        "sources": [
            {k: s[k] for k in ("name", "url", "category", "enabled", "last_scanned_at", "last_status")}
            for s in db.list_sources()
        ],
        "schedule": os.getenv("SCHEDULE_TEXT", "every day"),
        "extractor": settings.extractor,
        "usd_inr_rate": settings.usd_inr_rate,
        "repo_url": f"{server}/{repo}" if repo else "",
        "workflow_url": f"{server}/{repo}/actions/workflows/scan.yml" if repo else "",
        "edit_sources_url": f"{server}/{repo}/edit/{branch}/sources.json" if repo else "",
        "edit_rm_mapping_url": f"{server}/{repo}/edit/{branch}/rm_mapping.json" if repo else "",
        "rm_mapping": rm_summary(deals),
    }
    _write_json(data_dir / "status.json", status)

    if site_dir:
        build_site(data_dir, site_dir)
    shutil.rmtree(tmp, ignore_errors=True)
    return status


def build_site(data_dir: Path, site_dir: Path) -> None:
    if site_dir.exists():
        shutil.rmtree(site_dir)
    shutil.copytree(STATIC_DIR, site_dir)
    index = site_dir / "index.html"
    html = index.read_text(encoding="utf-8")
    # Static mode: the page reads data/*.json instead of the API, with relative paths.
    html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n  <meta name="app-mode" content="static">', 1)
    html = html.replace('href="/static/', 'href="./').replace('src="/static/', 'src="./')
    index.write_text(html, encoding="utf-8")
    (site_dir / "data").mkdir(exist_ok=True)
    for name in ("deals.json", "status.json"):
        shutil.copy(data_dir / name, site_dir / "data" / name)
    (site_dir / ".nojekyll").write_text("")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=BASE_DIR / "data")
    parser.add_argument("--site-dir", type=Path, default=None)
    parser.add_argument("--sources", type=Path, default=BASE_DIR / "sources.json")
    parser.add_argument("--no-scan", action="store_true", help="Only rebuild the site from saved data")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    status = build(args.data_dir, args.site_dir, args.sources, scan=not args.no_scan)
    run = status["last_run"] or {}
    print(f"Scan {run.get('status', 'skipped')}: {status['new_deals']} new deals; "
          f"{len(status['errors'])} problems")
    for err in status["errors"]:
        print(f"  - {err}")


if __name__ == "__main__":
    main()
