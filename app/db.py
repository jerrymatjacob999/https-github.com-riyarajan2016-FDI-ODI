"""SQLite storage for sources, deals and scan runs."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import rm
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT 'custom',
    enabled INTEGER NOT NULL DEFAULT 1,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_scanned_at TEXT,
    last_status TEXT
);

CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    source_id INTEGER,
    source_name TEXT NOT NULL,
    published_at TEXT,
    fetched_at TEXT NOT NULL,
    direction TEXT NOT NULL,
    deal_type TEXT,
    entities TEXT NOT NULL DEFAULT '[]',
    amount_text TEXT,
    amount_usd_m REAL,
    amount_inr_cr REAL,
    summary TEXT,
    image_url TEXT,
    snapshot_path TEXT,
    extractor TEXT NOT NULL,
    state TEXT,
    city TEXT
);

CREATE INDEX IF NOT EXISTS idx_deals_published ON deals(published_at);
CREATE INDEX IF NOT EXISTS idx_deals_direction ON deals(direction);

CREATE TABLE IF NOT EXISTS seen_urls (
    url TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    new_deals INTEGER NOT NULL DEFAULT 0,
    articles_checked INTEGER NOT NULL DEFAULT 0,
    errors TEXT NOT NULL DEFAULT '[]'
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _db_path() -> Path:
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(path or _db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    from .sources import DEFAULT_SOURCES

    with connect() as conn:
        conn.executescript(SCHEMA)
        # Databases created before geo-tagging lack these columns.
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(deals)")}
        for column in ("state", "city"):
            if column not in existing:
                conn.execute(f"ALTER TABLE deals ADD COLUMN {column} TEXT")
        for src in DEFAULT_SOURCES:
            conn.execute(
                "INSERT OR IGNORE INTO sources (name, url, category, enabled, is_default, created_at)"
                " VALUES (?, ?, ?, 1, 1, ?)",
                (src["name"], src["url"], src["category"], now_iso()),
            )


# ---------------------------------------------------------------- sources

def list_sources(enabled_only: bool = False) -> list[dict[str, Any]]:
    query = "SELECT * FROM sources"
    if enabled_only:
        query += " WHERE enabled = 1"
    query += " ORDER BY is_default DESC, id"
    with connect() as conn:
        return [dict(r) for r in conn.execute(query)]


def get_source(source_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row) if row else None


def add_source(name: str, url: str, category: str = "custom") -> dict[str, Any]:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO sources (name, url, category, enabled, is_default, created_at)"
            " VALUES (?, ?, ?, 1, 0, ?)",
            (name, url, category, now_iso()),
        )
        source_id = cur.lastrowid
    return get_source(source_id)  # type: ignore[arg-type]


def update_source(source_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {"name", "enabled", "last_scanned_at", "last_status"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if fields:
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with connect() as conn:
            conn.execute(
                f"UPDATE sources SET {assignments} WHERE id = ?",
                (*fields.values(), source_id),
            )
    return get_source(source_id)


def delete_source(source_id: int) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
        return cur.rowcount > 0


# ---------------------------------------------------------------- seen URLs

def is_seen(url: str) -> bool:
    with connect() as conn:
        return conn.execute("SELECT 1 FROM seen_urls WHERE url = ?", (url,)).fetchone() is not None


def mark_seen(url: str) -> None:
    with connect() as conn:
        conn.execute("INSERT OR IGNORE INTO seen_urls (url, seen_at) VALUES (?, ?)", (url, now_iso()))


# ---------------------------------------------------------------- deals

def insert_deal(deal: dict[str, Any]) -> int | None:
    columns = [
        "url", "title", "source_id", "source_name", "published_at", "fetched_at",
        "direction", "deal_type", "entities", "amount_text", "amount_usd_m",
        "amount_inr_cr", "summary", "image_url", "snapshot_path", "extractor", "state", "city",
    ]
    row = dict(deal)
    row.setdefault("fetched_at", now_iso())
    row["entities"] = json.dumps(row.get("entities") or [])
    values = [row.get(c) for c in columns]
    with connect() as conn:
        cur = conn.execute(
            f"INSERT OR IGNORE INTO deals ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            values,
        )
        return cur.lastrowid if cur.rowcount else None


def update_deal_snapshot(deal_id: int, snapshot_path: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE deals SET snapshot_path = ? WHERE id = ?", (snapshot_path, deal_id))


def _deal_row(row: sqlite3.Row) -> dict[str, Any]:
    deal = dict(row)
    entities = json.loads(deal.pop("entities") or "[]")
    deal["entities"] = entities
    deal["indian_entities"] = [e for e in entities if e.get("origin") == "India"]
    deal["foreign_entities"] = [e for e in entities if e.get("origin") == "Foreign"]
    deal["other_entities"] = [e for e in entities if e.get("origin") not in ("India", "Foreign")]
    deal["rms"] = rm.rms_for(deal.get("state"))
    deal["rm_labels"] = rm.rm_labels(deal.get("state"))
    return deal


def query_deals(
    direction: str | None = None,
    search: str | None = None,
    source_id: int | None = None,
    days: int | None = None,
    limit: int = 200,
    rm_name: str | None = None,
    state: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if direction:
        directions = [d.strip() for d in direction.split(",") if d.strip()]
        clauses.append(f"direction IN ({', '.join('?' * len(directions))})")
        params.extend(directions)
    if search:
        clauses.append("(title LIKE ? OR summary LIKE ? OR entities LIKE ?)")
        params.extend([f"%{search}%"] * 3)
    if source_id:
        clauses.append("source_id = ?")
        params.append(source_id)
    if state == rm.NO_LOCATION:
        clauses.append("state IS NULL")
    elif state:
        clauses.append("state = ?")
        params.append(state)
    if days:
        clauses.append("COALESCE(published_at, fetched_at) >= datetime('now', ?)")
        params.append(f"-{int(days)} days")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"SELECT * FROM deals {where} ORDER BY COALESCE(published_at, fetched_at) DESC, id DESC"
    with connect() as conn:
        deals = [_deal_row(r) for r in conn.execute(query, params)]
    if rm_name:  # RMs come from rm_mapping.json, so this filter runs after the query
        wanted = rm_name.lower()
        deals = [d for d in deals if wanted in (n.lower() for n in d["rm_labels"])]
    return deals[:limit]


def deal_stats(days: int | None = None) -> dict[str, Any]:
    where, params = "", []
    if days:
        where = "WHERE COALESCE(published_at, fetched_at) >= datetime('now', ?)"
        params.append(f"-{int(days)} days")
    with connect() as conn:
        rows = conn.execute(
            f"SELECT direction, COUNT(*) AS n, COALESCE(SUM(amount_usd_m), 0) AS usd "
            f"FROM deals {where} GROUP BY direction",
            params,
        ).fetchall()
    by_direction = {r["direction"]: {"count": r["n"], "usd_m": round(r["usd"], 2)} for r in rows}
    return {
        "total": sum(v["count"] for v in by_direction.values()),
        "total_usd_m": round(sum(v["usd_m"] for v in by_direction.values()), 2),
        "by_direction": by_direction,
    }


# ---------------------------------------------------------------- scan runs

def start_run(trigger: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO scan_runs (trigger, started_at, status) VALUES (?, ?, 'running')",
            (trigger, now_iso()),
        )
        return cur.lastrowid  # type: ignore[return-value]


def finish_run(run_id: int, status: str, new_deals: int, articles_checked: int, errors: list[str]) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE scan_runs SET finished_at = ?, status = ?, new_deals = ?, articles_checked = ?, errors = ?"
            " WHERE id = ?",
            (now_iso(), status, new_deals, articles_checked, json.dumps(errors[:50]), run_id),
        )


def last_run(finished_only: bool = False) -> dict[str, Any] | None:
    query = "SELECT * FROM scan_runs"
    if finished_only:
        query += " WHERE finished_at IS NOT NULL"
    query += " ORDER BY id DESC LIMIT 1"
    with connect() as conn:
        row = conn.execute(query).fetchone()
    if not row:
        return None
    run = dict(row)
    run["errors"] = json.loads(run["errors"] or "[]")
    return run


def mark_interrupted_runs() -> None:
    """Runs left 'running' by a crash or restart are closed as interrupted."""
    with connect() as conn:
        conn.execute(
            "UPDATE scan_runs SET status = 'interrupted', finished_at = ? WHERE finished_at IS NULL",
            (now_iso(),),
        )
