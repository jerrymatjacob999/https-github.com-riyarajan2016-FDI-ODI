import os

import pytest

os.environ.setdefault("ENABLE_SCHEDULER", "false")
os.environ.setdefault("EXTRACTOR", "rules")

from app import db  # noqa: E402
from app.config import settings  # noqa: E402


@pytest.fixture(autouse=True)
def temp_db(tmp_path):
    object.__setattr__(settings, "database_path", tmp_path / "test.db")
    object.__setattr__(settings, "snapshot_dir", tmp_path / "snapshots")
    db.init_db()
    yield
