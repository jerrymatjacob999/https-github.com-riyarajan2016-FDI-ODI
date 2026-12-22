import json

from app import fetcher, github_build, pipeline
from tests.test_pipeline import ROUTES, make_transport


def write_sources(path, sources):
    path.write_text(json.dumps({"help": "x", "sources": sources}))


def test_load_sources_validates_and_dedupes(tmp_path):
    f = tmp_path / "sources.json"
    write_sources(f, [
        {"name": "A", "url": "https://news.test/feed/"},
        {"name": "A again", "url": "https://news.test/feed/"},
        {"name": "Local", "url": "http://localhost/"},
        {"name": "Paused", "url": "news2.test", "enabled": False},
    ])
    sources, problems = github_build.load_sources(f)
    assert [s["name"] for s in sources] == ["A", "Paused"]
    assert sources[1]["url"] == "https://news2.test" and sources[1]["enabled"] is False
    assert len(problems) == 1 and problems[0].startswith("Local")


def test_build_scans_saves_and_keeps_results(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "make_client", lambda transport=None: fetcher.make_client(make_transport(ROUTES)))
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    sources = tmp_path / "sources.json"
    write_sources(sources, [{"name": "Test News", "url": "https://news.test/feed/", "category": "news"}])
    data, site = tmp_path / "data", tmp_path / "site"

    status = github_build.build(data, site, sources)
    deals = json.loads((data / "deals.json").read_text())
    assert status["new_deals"] == 2 and len(deals) == 2
    assert status["last_run"]["trigger"] == "scheduled"
    assert status["workflow_url"] == "https://github.com/owner/repo/actions/workflows/scan.yml"
    assert status["edit_sources_url"] == "https://github.com/owner/repo/edit/main/sources.json"
    assert status["sources"][0]["last_status"].startswith("ok via feed")
    seen = json.loads((data / "seen_urls.json").read_text())
    assert "https://news.test/2026/12/sleep-tips/" in seen  # irrelevant article remembered

    # Static site: dashboard in static mode with relative paths, plus the data.
    html = (site / "index.html").read_text()
    assert '<meta name="app-mode" content="static">' in html
    assert 'src="./app.js"' in html and 'href="./styles.css"' in html and "/static/" not in html
    assert json.loads((site / "data" / "deals.json").read_text()) == deals
    assert (site / ".nojekyll").exists()

    # Next day: saved deals are kept, seen articles are not fetched again.
    status = github_build.build(data, site, sources)
    assert status["new_deals"] == 0 and status["last_run"]["articles_checked"] == 0
    assert len(json.loads((data / "deals.json").read_text())) == 2


def test_sources_branch(monkeypatch):
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    assert github_build.sources_branch() == "main"
    monkeypatch.setenv("GITHUB_REF_NAME", "develop")
    assert github_build.sources_branch() == "develop"
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    assert github_build.sources_branch() == "main"
    # Pull request run on GitHub: GITHUB_REF_NAME is "2/merge".
    monkeypatch.setenv("GITHUB_REF_NAME", "2/merge")
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    assert github_build.sources_branch() == "main"


def test_build_geotags_old_deals_and_publishes_rm_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "make_client", lambda transport=None: fetcher.make_client(make_transport(ROUTES)))
    sources = tmp_path / "sources.json"
    write_sources(sources, [])
    data, site = tmp_path / "data", tmp_path / "site"
    data.mkdir()
    # A deal saved before geo-tagging: no "state" key; its article says "Mumbai-based PayKaro".
    old = {"url": "https://news.test/2026/12/paykaro-raises-25-mn/", "title": "PayKaro raises $25 Mn",
           "source_name": "Test News", "direction": "FDI", "extractor": "rules", "entities": [],
           "fetched_at": "2099-01-01T00:00:00+00:00", "summary": "Funding round."}
    (data / "deals.json").write_text(json.dumps([old]))

    status = github_build.build(data, site, sources)
    deal = json.loads((data / "deals.json").read_text())[0]
    assert (deal["state"], deal["city"]) == ("Maharashtra", "Mumbai")
    assert deal["rms"] == ["Sumit", "Raghwendra"]
    mapping = status["rm_mapping"]
    assert len(mapping["states"]) == 36 and "Kamal" in mapping["rms"]
    assert mapping["counts"]["Sumit"] == {"total": 1, "FDI": 1, "ODI": 0}

    # Already tagged deals are not fetched again.
    monkeypatch.setattr(pipeline, "make_client", lambda transport=None: (_ for _ in ()).throw(AssertionError))
    github_build.backfill_locations([deal])
