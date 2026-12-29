"""Download article pages and extract their main text (with trafilatura) or their preview: image and tags.

Used to enrich candidates whose feed only carries a short excerpt, and to fetch saved
links without stored text.
Requests are polite: one host at a time, with a pause between hits on the same host.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura
from bs4 import BeautifulSoup, Tag

from gazzetta.text import clean_tags, domain_of, normalize_whitespace

logger = logging.getLogger(__name__)

_MAX_BYTES = 5_000_000
_HTML_TYPES = ("text/html", "application/xhtml+xml")


# Where pages declare their preview image, best first.
_IMAGE_META = ("og:image:secure_url", "og:image:url", "og:image", "twitter:image", "twitter:image:src")
_MIN_IMAGE_WIDTH = 200
_DECORATION = re.compile(r"avatar|gravatar|logo|icon|emoji|badge|pixel|spacer", re.IGNORECASE)


def _web_url(base: str, href: object) -> str:
    """Absolute http(s) URL of ``href``, or an empty string (e.g. for ``data:`` images)."""
    try:
        url = urljoin(base, str(href or "").strip())
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if href and parts.scheme in {"http", "https"} and parts.netloc else ""


def _is_illustration(image: Tag) -> bool:
    """Leave out the images that are clearly icons, avatars or trackers."""
    width = str(image.get("width") or "").removesuffix("px")
    if width.isdigit() and int(width) < _MIN_IMAGE_WIDTH:
        return False
    return not _DECORATION.search(f"{image.get('src')} {image.get('class')}")


def page_image(soup: BeautifulSoup, url: str) -> str:
    """Representative image of a page: Open Graph, Twitter card, ``image_src``, else the first in the article.

    Returns an absolute URL, or an empty string when the page has none.
    """
    declared: dict[str, str] = {}
    for meta in soup.find_all("meta"):
        name = str(meta.get("property") or meta.get("name") or "").lower()
        if name in _IMAGE_META and (image := _web_url(url, meta.get("content"))):
            declared.setdefault(name, image)
    for name in _IMAGE_META:
        if name in declared:
            return declared[name]
    link = soup.select_one('link[rel~="image_src"][href]')
    if link is not None and (image := _web_url(url, link["href"])):
        return image
    for tag in soup.select("article img[src], main img[src]"):
        if _is_illustration(tag) and (image := _web_url(url, tag["src"])):
            return image
    return ""


def page_tags(soup: BeautifulSoup) -> tuple[str, ...]:
    """Tags the page declares for its article, from the first of these that has any.

    Open Graph, microformats (``p-category``), ``rel="tag"`` links, and last the ``keywords``,
    which some sites fill with the same words on every page.
    """

    def from_meta(name: str) -> list[str]:
        found = soup.select(f'meta[property="{name}"], meta[name="{name}"]')
        return [tag for meta in found for tag in str(meta.get("content") or "").split(",")]

    def from_text(selector: str) -> list[str]:
        return [element.get_text(" ") for element in soup.select(selector)]

    return (
        clean_tags(from_meta("article:tag"))
        or clean_tags(from_text(".p-category"))
        or clean_tags(from_text('a[rel~="tag"]'))
        or clean_tags(from_meta("keywords"))
    )


@dataclass(frozen=True, slots=True)
class PagePreview:
    """What the web pages show of an article besides its text."""

    image: str = ""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Extracted:
    """Readable content of a web page."""

    url: str
    title: str
    text: str


class ArticleExtractor:
    """Fetch pages in parallel across hosts and sequentially within a host."""

    def __init__(self, http: httpx.Client, *, per_host_interval: float = 1.0, workers: int = 6) -> None:
        self._http = http
        self._interval = per_host_interval
        self._workers = workers
        self._lock = threading.Lock()
        self._last_hit: dict[str, float] = {}

    def _wait_for(self, host: str) -> None:
        with self._lock:
            ready_at = self._last_hit.get(host, 0.0) + self._interval
            self._last_hit[host] = max(time.monotonic(), ready_at)
        delay = ready_at - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _download(self, url: str) -> httpx.Response | None:
        """The HTML page at ``url``, or ``None`` when it cannot be read."""
        self._wait_for(domain_of(url))
        try:
            response = self._http.get(url)
        except httpx.HTTPError as exc:
            logger.debug("Fetching %s failed: %s", url, exc)
            return None
        content_type = response.headers.get("content-type", "")
        if response.is_error or not content_type.startswith(_HTML_TYPES) or len(response.content) > _MAX_BYTES:
            logger.debug("Skipping %s (status %s, type %r)", url, response.status_code, content_type)
            return None
        return response

    def fetch(self, url: str) -> Extracted | None:
        """Download ``url`` and extract its main text. Returns ``None`` when that fails."""
        response = self._download(url)
        if response is None:
            return None
        page = response.text
        try:
            text = trafilatura.extract(
                page, url=url, include_comments=False, include_tables=False, favor_precision=True
            )
            metadata = trafilatura.extract_metadata(page) if text else None
        except Exception:  # one malformed page must never abort a run (logged with its traceback)
            logger.debug("Extracting %s failed", url, exc_info=True)
            return None
        if not text:
            return None
        title = normalize_whitespace(metadata.title) if metadata is not None and metadata.title else ""
        return Extracted(url=str(response.url), title=title, text=normalize_whitespace(text))

    def fetch_preview(self, url: str) -> PagePreview | None:
        """Image and tags of the page, or ``None`` when it cannot be read."""
        response = self._download(url)
        if response is None:
            return None
        soup = BeautifulSoup(response.text, "lxml")
        return PagePreview(image=page_image(soup, str(response.url)), tags=page_tags(soup))

    def fetch_many(self, urls: Sequence[str]) -> dict[str, Extracted | None]:
        """Fetch several URLs; the result maps every requested URL to its extraction (or ``None``)."""
        return self._map(self.fetch, urls)

    def fetch_previews(self, urls: Sequence[str]) -> dict[str, PagePreview | None]:
        """Like :meth:`fetch_many`, for :meth:`fetch_preview`."""
        return self._map(self.fetch_preview, urls)

    def _map[T](self, fetch: Callable[[str], T], urls: Sequence[str]) -> dict[str, T]:
        by_host: dict[str, list[str]] = defaultdict(list)
        for url in dict.fromkeys(urls):
            by_host[domain_of(url)].append(url)
        results: dict[str, T] = {}

        def run(host_urls: list[str]) -> None:
            for url in host_urls:
                results[url] = fetch(url)

        with ThreadPoolExecutor(max_workers=max(1, self._workers)) as pool:
            for future in [pool.submit(run, host_urls) for host_urls in by_host.values()]:
                future.result()
        return results
