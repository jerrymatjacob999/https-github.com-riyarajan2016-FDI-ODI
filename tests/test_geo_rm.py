import json

import pytest

from app import db, rm
from app.extractor import extract
from app.geo import STATES, geotag


@pytest.mark.parametrize(
    "title, description, expected",
    [
        ("Bengaluru-based Zeta raises Rs 200 Cr from SoftBank", "", ("Karnataka", "Bengaluru")),
        ("Singapore-based Temasek invests $100 Mn in Noida-based MediCo", "", ("Uttar Pradesh", "Noida")),
        ("Japan's Suzuki to invest Rs 10,000 crore in Gujarat plant", "", ("Gujarat", None)),
        ("Navi Mumbai-based X raises funds", "", ("Maharashtra", "Navi Mumbai")),
        ("Acme raises $5 Mn", "The company, headquartered in Chennai, will expand.", ("Tamil Nadu", "Chennai")),
        ("Foxconn to set up plant in Hosur", "", ("Tamil Nadu", "Hosur")),
        ("Investment in Jammu and Kashmir rises", "", ("Jammu and Kashmir", None)),
        ("New Delhi-based firm bags funding", "", ("Delhi (NCT)", "New Delhi")),
        ("Gurgaon startup raises seed round", "", ("Haryana", "Gurgaon")),
        ("Orissa approves steel plant FDI", "", ("Odisha", None)),
    ],
)
def test_geotag(title, description, expected):
    assert geotag(title, description) == expected


def test_geotag_prefers_based_phrase_over_first_mention():
    title = "Mumbai investors back Pune-based EV maker"
    assert geotag(title) == ("Maharashtra", "Pune")
    assert geotag("Delhi fund invests in Kochi-based startup") == ("Kerala", "Kochi")


def test_geotag_ignores_words_and_foreign_places():
    assert geotag("Kotak Mahindra Bank backs startup") == (None, None)
    assert geotag("US-based fund invests in Singapore firm") == (None, None)


def test_extract_sets_location():
    e = extract("Fintech startup PayKaro raises $25 Mn led by Tiger Global",
                "Mumbai-based PayKaro has raised $25 million.")
    assert (e.state, e.city) == ("Maharashtra", "Mumbai")


def test_mapping_file_covers_every_state():
    mapping = rm.load_mapping()
    assert set(mapping) == set(STATES)
    assert mapping["Karnataka"] == ["Kamal"]
    assert mapping["Maharashtra"] == ["Sumit", "Raghwendra"]
    assert mapping["Goa"] == []
    assert rm.rm_labels("Goa") == [rm.UNASSIGNED]
    assert rm.rm_labels(None) == [rm.NO_LOCATION]
    assert "Subhamay" in rm.all_rms()


def test_mapping_reloads_when_file_changes(tmp_path, monkeypatch):
    path = tmp_path / "map.json"
    path.write_text(json.dumps({"states": {"Goa": []}}))
    monkeypatch.setenv("RM_MAPPING_PATH", str(path))
    assert rm.rms_for("Goa") == []
    path.write_text(json.dumps({"states": {"Goa": ["Asha"]}}))
    import os
    os.utime(path, (1, 1))  # make sure the modification time differs
    assert rm.rms_for("Goa") == ["Asha"]


def _deal(url, state, direction="FDI", city=None):
    return {"url": url, "title": url, "source_name": "Test", "direction": direction,
            "extractor": "rules", "state": state, "city": city, "entities": []}


def test_filter_deals_by_rm_and_state():
    db.insert_deal(_deal("https://a.test/1", "Karnataka", city="Bengaluru"))
    db.insert_deal(_deal("https://a.test/2", "Haryana"))
    db.insert_deal(_deal("https://a.test/3", "Goa"))
    db.insert_deal(_deal("https://a.test/4", None, direction="Unclear"))

    by_url = {d["url"]: d for d in db.query_deals()}
    assert by_url["https://a.test/1"]["rms"] == ["Kamal"]
    assert by_url["https://a.test/2"]["rms"] == ["Kuldeep", "Atul"]

    urls = lambda **kw: {d["url"] for d in db.query_deals(**kw)}  # noqa: E731
    assert urls(rm_name="Kamal") == {"https://a.test/1"}
    assert urls(rm_name="atul") == {"https://a.test/2"}
    assert urls(rm_name=rm.UNASSIGNED) == {"https://a.test/3"}
    assert urls(rm_name=rm.NO_LOCATION) == {"https://a.test/4"}
    assert urls(state="Haryana") == {"https://a.test/2"}
    assert urls(state=rm.NO_LOCATION) == {"https://a.test/4"}
    assert urls(rm_name="Kuldeep", direction="FDI") == {"https://a.test/2"}


def test_api_rm_filter_and_mapping():
    from fastapi.testclient import TestClient

    from app import main

    db.insert_deal(_deal("https://a.test/1", "Karnataka", city="Bengaluru"))
    db.insert_deal(_deal("https://a.test/2", "Tamil Nadu", direction="ODI"))
    with TestClient(main.app) as client:
        assert [d["url"] for d in client.get("/api/deals?rm=Gowtham").json()] == ["https://a.test/2"]
        assert [d["url"] for d in client.get("/api/deals?state=Karnataka").json()] == ["https://a.test/1"]
        data = client.get("/api/rm-mapping").json()
        assert data["counts"]["Kamal"] == {"total": 1, "FDI": 1, "ODI": 0}
        assert data["counts"]["Divahar"]["ODI"] == 1
        assert "Subhamay" in data["rms"] and len(data["states"]) == 36
        csv = client.get("/api/deals.csv?rm=Kamal").text
        assert "State / UT,City,RM" in csv and "Karnataka,Bengaluru,Kamal" in csv


def test_existing_database_gets_location_columns(tmp_path):
    import sqlite3

    from app.config import settings

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.SCHEMA.replace(",\n    state TEXT,\n    city TEXT", ""))
    conn.close()
    object.__setattr__(settings, "database_path", path)
    db.init_db()
    db.insert_deal(_deal("https://a.test/9", "Kerala"))
    assert db.query_deals()[0]["rms"] == ["Arjun", "Anugrah"]
