"""State -> Relationship Manager mapping, read from rm_mapping.json."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .config import BASE_DIR

UNASSIGNED = "Unassigned"   # state known, no RM for it
NO_LOCATION = "No location"  # deal could not be geo-tagged

_cache: dict = {"path": None, "mtime": None, "mapping": {}}


def mapping_path() -> Path:
    return Path(os.getenv("RM_MAPPING_PATH", BASE_DIR / "rm_mapping.json"))


def load_mapping(path: Path | None = None) -> dict[str, list[str]]:
    """{state: [RM names]}; re-read automatically when the file changes."""
    path = Path(path or mapping_path())
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return {}
    if _cache["path"] != path or _cache["mtime"] != mtime:
        data = json.loads(path.read_text(encoding="utf-8"))
        states = data.get("states", data)
        _cache.update(path=path, mtime=mtime, mapping={
            str(state): [str(n).strip() for n in (names or []) if str(n).strip()]
            for state, names in states.items() if state != "help"
        })
    return _cache["mapping"]


def rms_for(state: str | None) -> list[str]:
    if not state:
        return []
    return load_mapping().get(state, [])


def rm_labels(state: str | None) -> list[str]:
    """RM names for filtering, or the Unassigned / No location label."""
    if not state:
        return [NO_LOCATION]
    return rms_for(state) or [UNASSIGNED]


def all_rms() -> list[str]:
    return sorted({name for names in load_mapping().values() for name in names}, key=str.lower)
