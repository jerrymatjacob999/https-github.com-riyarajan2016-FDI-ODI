"""Default news sources and validation of user-supplied source URLs."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from .config import settings

# Each source may be an RSS/Atom feed or an ordinary web page. Web pages are
# handled automatically: the scanner looks for the site's feed first and falls
# back to reading article links from the page.
DEFAULT_SOURCES: list[dict[str, str]] = [
    {"name": "VCCircle", "url": "https://www.vccircle.com/", "category": "news"},
    {"name": "Inc42", "url": "https://inc42.com/feed/", "category": "news"},
    {"name": "Entrackr", "url": "https://entrackr.com/", "category": "news"},
    {
        "name": "PIB (Press Information Bureau)",
        "url": "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
        "category": "government",
    },
    {
        "name": "RBI Press Releases",
        "url": "https://www.rbi.org.in/pressreleases_rss.xml",
        "category": "government",
    },
]


class InvalidSourceURL(ValueError):
    pass


def validate_url(url: str) -> str:
    """Return a cleaned URL or raise InvalidSourceURL.

    The server fetches these URLs itself, so only public http(s) addresses are
    accepted unless ALLOW_PRIVATE_URLS is set.
    """
    url = (url or "").strip()
    if not url:
        raise InvalidSourceURL("URL is required")
    if "://" not in url:
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidSourceURL("Only http and https URLs are supported")
    host = parsed.hostname
    if not host:
        raise InvalidSourceURL("URL has no host name")
    if not settings.allow_private_urls:
        _reject_private_host(host)
    return url


def _reject_private_host(host: str) -> None:
    if host.lower() in {"localhost", "localhost.localdomain"}:
        raise InvalidSourceURL("Local addresses are not allowed")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        # Unresolvable now (e.g. offline); allow it, fetching will report the error.
        return
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise InvalidSourceURL("Private or local network addresses are not allowed")


def default_name_for(url: str) -> str:
    host = urlparse(url).hostname or url
    return host.removeprefix("www.")
