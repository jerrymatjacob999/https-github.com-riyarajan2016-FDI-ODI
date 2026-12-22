"""FastAPI app: JSON API plus the dashboard page."""

from __future__ import annotations

import csv
import io
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, scheduler
from .config import settings
from .pipeline import is_running, run_scan_in_background
from .sources import InvalidSourceURL, default_name_for, validate_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    db.mark_interrupted_runs()
    if settings.enable_scheduler:
        scheduler.start()
    yield
    scheduler.shutdown()


app = FastAPI(title="India FDI / ODI Deal Tracker", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
Path(settings.snapshot_dir).mkdir(parents=True, exist_ok=True)
app.mount("/snapshots", StaticFiles(directory=settings.snapshot_dir), name="snapshots")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# ---------------------------------------------------------------- deals

@app.get("/api/deals")
def list_deals(
    direction: Optional[str] = Query(None, description="Comma separated: FDI,ODI,Domestic,Unclear"),
    q: Optional[str] = None,
    source_id: Optional[int] = None,
    days: Optional[int] = None,
    limit: int = Query(200, le=1000),
):
    return db.query_deals(direction=direction, search=q, source_id=source_id, days=days, limit=limit)


@app.get("/api/deals.csv")
def export_deals(direction: Optional[str] = None, q: Optional[str] = None,
                 source_id: Optional[int] = None, days: Optional[int] = None):
    deals = db.query_deals(direction=direction, search=q, source_id=source_id, days=days, limit=5000)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "Published", "Direction", "Deal type", "Title", "Indian entities", "Foreign entities",
        "Other entities", "Amount (as reported)", "Amount USD mn", "Amount INR crore",
        "Summary", "Source", "URL",
    ])

    def names(entities):
        return "; ".join(
            f"{e['name']} ({e['role']}{', ' + e['country'] if e.get('country') else ''})" for e in entities
        )

    for d in deals:
        writer.writerow([
            d["published_at"] or d["fetched_at"], d["direction"], d["deal_type"], d["title"],
            names(d["indian_entities"]), names(d["foreign_entities"]), names(d["other_entities"]),
            d["amount_text"], d["amount_usd_m"], d["amount_inr_cr"], d["summary"], d["source_name"], d["url"],
        ])
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=fdi-odi-deals.csv"},
    )


@app.get("/api/stats")
def stats(days: Optional[int] = None):
    return db.deal_stats(days=days)


# ---------------------------------------------------------------- refresh

class RefreshRequest(BaseModel):
    source_id: Optional[int] = None


@app.post("/api/refresh", status_code=202)
def refresh(body: RefreshRequest | None = None):
    source_ids = [body.source_id] if body and body.source_id else None
    if source_ids and not db.get_source(source_ids[0]):
        raise HTTPException(404, "Source not found")
    started = run_scan_in_background(trigger="manual", source_ids=source_ids)
    return {"started": started, "message": "Scan started" if started else "A scan is already running"}


@app.get("/api/status")
def status():
    return {
        "running": is_running(),
        "last_run": db.last_run(),
        "last_finished_run": db.last_run(finished_only=True),
        "next_scheduled_run": scheduler.next_run_time(),
        "daily_refresh_time": settings.daily_refresh_time,
        "timezone": settings.timezone,
        "extractor": settings.extractor,
        "usd_inr_rate": settings.usd_inr_rate,
    }


# ---------------------------------------------------------------- sources

class SourceIn(BaseModel):
    url: str
    name: Optional[str] = None


class SourceUpdate(BaseModel):
    enabled: Optional[bool] = None
    name: Optional[str] = None


@app.get("/api/sources")
def list_sources():
    return db.list_sources()


@app.post("/api/sources", status_code=201)
def add_source(body: SourceIn):
    try:
        url = validate_url(body.url)
    except InvalidSourceURL as exc:
        raise HTTPException(400, str(exc)) from exc
    if any(s["url"] == url for s in db.list_sources()):
        raise HTTPException(409, "This URL is already a source")
    name = (body.name or "").strip() or default_name_for(url)
    source = db.add_source(name=name, url=url)
    run_scan_in_background(trigger="new-source", source_ids=[source["id"]])
    return source


@app.patch("/api/sources/{source_id}")
def update_source(source_id: int, body: SourceUpdate):
    if not db.get_source(source_id):
        raise HTTPException(404, "Source not found")
    fields = {}
    if body.enabled is not None:
        fields["enabled"] = int(body.enabled)
    if body.name:
        fields["name"] = body.name.strip()
    return db.update_source(source_id, **fields)


@app.delete("/api/sources/{source_id}", status_code=204)
def delete_source(source_id: int):
    if not db.delete_source(source_id):
        raise HTTPException(404, "Source not found")
