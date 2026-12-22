"""Fetching feeds, listing pages and article pages."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urljoin, urlparse, urldefrag

import feedparser
import httpx
from bs4 import BeautifulSoup

from .config import settings
from .sources import validate_url

FEED_CONTENT_TYPES = ("rss", "atom", "xml")
COMMON_FEED_PATHS = ("/feed/", "/rss", "/feed", "/rss.xml", "/feeds/all.rss")
MAX_REDIRECTS = 5


@dataclass
class FeedItem:
    url: str
    title: str
    summary: str = ""
    published: Optional[str] = None


@dataclass
class Article:
    url: str
    title: str = ""
    description: str = ""
    text: str = ""
    image_url: Optional[str] = None
    published: Optional[str] = None
    paragraphs: list[str] = field(default_factory=list)


class FetchError(RuntimeError):
    pass


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=settings.request_timeout,
        headers={
            "User-Agent": settings.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/rss+xml,*/*;q=0.8",
            "Accept-Language": "en-IN,en;q=0.9",
        },
        follow_redirects=False,
        transport=transport,
    )


def get(client: httpx.Client, url: str) -> httpx.Response:
    """GET with redirects followed by hand, so that every hop is validated."""
    for _ in range(MAX_REDIRECTS + 1):
        validate_url(url)
        try:
            response = client.get(url)
        except httpx.HTTPError as exc:
            raise FetchError(f"{url}: {exc.__class__.__name__}: {exc}") from exc
        if response.is_redirect and "location" in response.headers:
            url = urljoin(url, response.headers["location"])
            continue
        if response.status_code >= 400:
            raise FetchError(f"{url}: HTTP {response.status_code}")
        return response
    raise FetchError(f"{url}: too many redirects")


# ---------------------------------------------------------------- listing

def _to_iso(value) -> Optional[str]:
    if not value:
        return None
    try:
        if isinstance(value, str):
            try:
                dt = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:  # time.struct_time from feedparser
            dt = datetime(*value[:6], tzinfo=timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    except (TypeError, ValueError):
        return None


def _clean_text(html_or_text: str) -> str:
    text = BeautifulSoup(html_or_text or "", "lxml").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(content: bytes, base_url: str) -> list[FeedItem]:
    parsed = feedparser.parse(content)
    items: list[FeedItem] = []
    for entry in parsed.entries:
        link = entry.get("link") or ""
        title = _clean_text(entry.get("title") or "")
        if not link or not title:
            continue
        items.append(
            FeedItem(
                url=urldefrag(urljoin(base_url, link.strip()))[0],
                title=title,
                summary=_clean_text(entry.get("summary") or entry.get("description") or ""),
                published=_to_iso(entry.get("published_parsed") or entry.get("updated_parsed")
                                  or entry.get("published")),
            )
        )
    return items


def looks_like_feed(response: httpx.Response) -> bool:
    content_type = response.headers.get("content-type", "").lower()
    if any(t in content_type for t in FEED_CONTENT_TYPES) and "html" not in content_type:
        return True
    head = response.content[:500].lstrip().lower()
    return head.startswith(b"<?xml") or head.startswith(b"<rss") or b"<feed" in head[:200]


def find_feed_links(html: str, base_url: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    links = []
    for tag in soup.find_all("link", rel=lambda r: r and "alternate" in r):
        type_ = (tag.get("type") or "").lower()
        href = tag.get("href")
        if href and ("rss" in type_ or "atom" in type_):
            href = urljoin(base_url, href)
            if "comments" not in href:
                links.append(href)
    return links


ARTICLE_PATH_HINT = re.compile(r"/(news|article|story|deals?|funding|startups?|20\d\d)/|[a-z0-9]+-[a-z0-9]+-[a-z0-9]+")


def extract_article_links(html: str, base_url: str) -> list[FeedItem]:
    """Pick likely article links (headline text, same site) from a listing page."""
    soup = BeautifulSoup(html, "lxml")
    base_host = (urlparse(base_url).hostname or "").removeprefix("www.")
    seen: set[str] = set()
    items: list[FeedItem] = []
    for a in soup.find_all("a", href=True):
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if len(text) < 25 or len(text) > 300:
            continue
        url = urldefrag(urljoin(base_url, a["href"]))[0]
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            continue
        host = (parsed.hostname or "").removeprefix("www.")
        if base_host and host != base_host and not host.endswith("." + base_host):
            continue
        if parsed.path in ("", "/") or not ARTICLE_PATH_HINT.search(parsed.path.lower()):
            continue
        if url in seen:
            continue
        seen.add(url)
        items.append(FeedItem(url=url, title=text))
    return items


def list_items(client: httpx.Client, source_url: str) -> tuple[list[FeedItem], str]:
    """Return items for a source and a short note of how they were found."""
    response = get(client, source_url)
    if looks_like_feed(response):
        return parse_feed(response.content, str(response.url)), "feed"

    html = response.text
    candidates = find_feed_links(html, source_url)
    root = f"{urlparse(source_url).scheme}://{urlparse(source_url).netloc}"
    candidates += [root + path for path in COMMON_FEED_PATHS]
    for feed_url in dict.fromkeys(candidates):
        try:
            feed_response = get(client, feed_url)
        except FetchError:
            continue
        if looks_like_feed(feed_response):
            items = parse_feed(feed_response.content, feed_url)
            if items:
                return items, f"feed ({feed_url})"

    return extract_article_links(html, source_url), "page links"


# ---------------------------------------------------------------- article

def _meta(soup: BeautifulSoup, *names: str) -> str:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return ""


def _ld_article_body(soup: BeautifulSoup) -> str:
    """The articleBody of a schema.org NewsArticle/Article in JSON-LD, if any."""
    def walk(node):
        if isinstance(node, list):
            for item in node:
                yield from walk(item)
        elif isinstance(node, dict):
            if isinstance(node.get("articleBody"), str):
                yield node["articleBody"]
            yield from walk(node.get("@graph", []))

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        for body in walk(data):
            body = BeautifulSoup(body, "lxml").get_text("\n") if "<" in body else body
            if body.strip():
                return body.strip()
    return ""


def parse_article(html: str, url: str) -> Article:
    soup = BeautifulSoup(html, "lxml")
    title = _meta(soup, "og:title", "twitter:title") or (soup.title.get_text(strip=True) if soup.title else "")
    description = _meta(soup, "og:description", "description", "twitter:description")
    image = _meta(soup, "og:image", "og:image:url", "twitter:image", "twitter:image:src")
    published = _to_iso(_meta(soup, "article:published_time", "og:published_time", "pubdate", "publish-date"))
    if not published:
        time_tag = soup.find("time", attrs={"datetime": True})
        published = _to_iso(time_tag["datetime"]) if time_tag else None

    ld_body = _ld_article_body(soup)
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    container = soup.find("article") or soup.find("main") or soup.body or soup
    # Drop page furniture inside the article, but never the article's own ancestors:
    # some sites (Inc42) render the whole page inside a <header>/<nav> element.
    for tag in container.find_all(["nav", "footer", "header", "aside", "form"]):
        tag.decompose()
    if container is soup.body or container is soup:
        for tag in soup(["nav", "footer", "header", "aside", "form"]):
            tag.decompose()
    paragraphs = []
    for p in container.find_all("p"):
        text = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        if len(text) >= 40:
            paragraphs.append(text)
    if ld_body and len(ld_body) > len(" ".join(paragraphs)):
        paragraphs = [t for t in (re.sub(r"\s+", " ", x).strip() for x in re.split(r"\n\s*\n|\s{3,}", ld_body))
                      if len(t) >= 40] or paragraphs
    text = "\n".join(paragraphs)[: settings.article_max_chars]

    return Article(
        url=url,
        title=_clean_text(title),
        description=_clean_text(description),
        text=text,
        image_url=urljoin(url, image) if image else None,
        published=published,
        paragraphs=paragraphs,
    )


def fetch_article(client: httpx.Client, url: str) -> Article:
    response = get(client, url)
    return parse_article(response.text, str(response.url))
