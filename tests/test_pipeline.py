from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db, fetcher
from app.pipeline import run_scan
from app.sources import InvalidSourceURL, validate_url

FIXTURES = Path(__file__).parent / "fixtures"


def make_transport(routes):
    def handler(request: httpx.Request) -> httpx.Response:
        key = str(request.url)
        if key not in routes:
            return httpx.Response(404)
        body, content_type = routes[key]
        return httpx.Response(200, content=body, headers={"content-type": content_type})
    return httpx.MockTransport(handler)


ARTICLE = (FIXTURES / "article.html").read_bytes()
ROUTES = {
    "https://news.test/feed/": ((FIXTURES / "feed.xml").read_bytes(), "application/rss+xml"),
    "https://news.test/2026/12/paykaro-raises-25-mn/": (ARTICLE, "text/html"),
    # The second article is "paywalled" (404): the feed text is used instead.
}


def test_parse_article_extracts_meta_and_text():
    article = fetcher.parse_article(ARTICLE.decode(), "https://news.test/a/")
    assert article.image_url == "https://news.test/images/paykaro.jpg"
    assert article.published == "2026-12-21T01:00:00+00:00"
    assert "Blume Ventures" in article.text
    assert "ignore me" not in article.text


def test_feed_discovery_from_homepage():
    routes = {
        "https://gov.test/": ((FIXTURES / "homepage.html").read_bytes(), "text/html"),
        "https://gov.test/press/rss.xml": ((FIXTURES / "feed.xml").read_bytes(), "application/xml"),
    }
    with fetcher.make_client(make_transport(routes)) as client:
        items, method = fetcher.list_items(client, "https://gov.test/")
    assert method.startswith("feed")
    assert len(items) == 3


def test_page_links_fallback_when_no_feed():
    routes = {"https://gov.test/": (b'<html><body><a href="/press/2026/fdi-inflows-rise-in-q2">FDI inflows rise 12% in Q2, says DPIIT report</a></body></html>', "text/html")}
    with fetcher.make_client(make_transport(routes)) as client:
        items, method = fetcher.list_items(client, "https://gov.test/")
    assert method == "page links"
    assert items[0].url == "https://gov.test/press/2026/fdi-inflows-rise-in-q2"


def test_full_scan_stores_deals_and_skips_seen(monkeypatch):
    for s in db.list_sources():
        db.delete_source(s["id"])
    db.add_source("Test News", "https://news.test/feed/")

    result = run_scan(trigger="test", transport=make_transport(ROUTES))
    assert result.new_deals == 2
    assert result.errors == []

    deals = {d["title"]: d for d in db.query_deals()}
    paykaro = deals["Fintech startup PayKaro raises $25 Mn in Series B led by Tiger Global"]
    assert paykaro["direction"] == "FDI"
    assert {e["name"] for e in paykaro["indian_entities"]} == {"PayKaro"}
    assert {e["name"] for e in paykaro["foreign_entities"]} == {"Tiger Global"}
    assert paykaro["amount_usd_m"] == 25.0
    assert paykaro["image_url"] == "https://news.test/images/paykaro.jpg"
    assert paykaro["summary"].startswith("Mumbai-based PayKaro has raised $25 million")

    tata = deals["Tata Steel acquires UK-based Widget Corp for $120 million"]
    assert tata["direction"] == "ODI"

    again = run_scan(trigger="test", transport=make_transport(ROUTES))
    assert again.new_deals == 0 and again.articles_checked == 0


def test_validate_url_rejects_local_addresses():
    with pytest.raises(InvalidSourceURL):
        validate_url("http://localhost:8000/admin")
    with pytest.raises(InvalidSourceURL):
        validate_url("http://127.0.0.1/")
    with pytest.raises(InvalidSourceURL):
        validate_url("ftp://news.test/")
    assert validate_url("news.test/feed") == "https://news.test/feed"


def test_api_sources_and_deals(monkeypatch):
    from app import main

    monkeypatch.setattr(main, "run_scan_in_background", lambda **kwargs: True)
    with TestClient(main.app) as client:
        names = [s["name"] for s in client.get("/api/sources").json()]
        assert "Inc42" in names and "VCCircle" in names

        res = client.post("/api/sources", json={"url": "https://news.test/feed/"})
        assert res.status_code == 201 and res.json()["name"] == "news.test"
        assert client.post("/api/sources", json={"url": "https://news.test/feed/"}).status_code == 409
        assert client.post("/api/sources", json={"url": "http://localhost/"}).status_code == 400

        source_id = res.json()["id"]
        assert client.patch(f"/api/sources/{source_id}", json={"enabled": False}).json()["enabled"] == 0
        assert client.delete(f"/api/sources/{source_id}").status_code == 204

        assert client.post("/api/refresh", json={}).json()["started"] is True
        assert client.get("/api/deals").json() == []
        assert client.get("/api/stats").json()["total"] == 0
        assert client.get("/api/deals.csv").text.startswith("Published,Direction")
        assert client.get("/").status_code == 200


def test_parse_article_inside_header_and_json_ld():
    from app.fetcher import parse_article

    # The whole page sits inside <header><nav> (as on Inc42); a separate <header> inside the article is noise.
    html = """<html><body><nav class="navbar"><header>
      <ul><li><p>Menu promo text that is long enough to look like a paragraph here</p></li></ul>
      <article><header><p>Byline block that should be dropped from the article text</p></header>
        <p>New Delhi-based Kharesiya Brands has raised Rs 20 Cr in its first institutional round.</p>
      </article></header></nav></body></html>"""
    a = parse_article(html, "https://x.test/a")
    assert a.paragraphs == ["New Delhi-based Kharesiya Brands has raised Rs 20 Cr in its first institutional round."]

    ld = """<html><head><script type="application/ld+json">
      [{"@type": "NewsArticle", "articleBody": "Mumbai-based PayKaro has raised $25 million in a Series B round.\\n\\nThe round was led by Tiger Global and will fund expansion."}]
      </script></head><body><article><p>Short teaser that is just over forty chars long.</p></article></body></html>"""
    a = parse_article(ld, "https://x.test/b")
    assert a.paragraphs[0].startswith("Mumbai-based PayKaro")
    assert len(a.paragraphs) == 2
