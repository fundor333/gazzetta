"""Static web output, laid out as a newspaper: front page, one page per day, archive and Atom feed.

The files are meant to be served as they are by any web server (nginx in the homelab), or opened from disk:
the links between pages are relative unless ``delivery.web.base_url`` is set.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta, tzinfo
from itertools import groupby
from pathlib import Path
from typing import Any

from markupsafe import Markup

from gazzetta import i18n
from gazzetta.config import WebDeliverySettings
from gazzetta.delivery.base import DeliveryError, Digest, write_atomic
from gazzetta.delivery.render import render
from gazzetta.models import Item, Pick, PickDay
from gazzetta.ranking.selection import own_feed_url
from gazzetta.sources.extractor import PagePreview
from gazzetta.storage import Storage
from gazzetta.text import clean_tags, domain_of
from gazzetta.timeutils import to_iso

# Past editions listed at the bottom of the front page.
_RECENT_LINKS = 6
# Used as the Atom feed id when no public URL is configured.
FALLBACK_FEED_ID = "urn:uuid:3f0c2a2e-6d5e-4c7b-9a51-6a7a5e7d0b11"


def entry_summary_html(pick: Pick, locale: str) -> Markup:
    """HTML summary of a pick for the Atom feed (the XML template escapes it once more with ``forceescape``)."""
    lines = i18n.explanation_lines(pick.explanation, pick.item.feed_title, locale)
    items = Markup("").join(Markup("<li>{}</li>").format(line) for line in lines)
    excerpt = pick.item.content_text[:400]
    body = Markup("<ul>{}</ul>").format(items)
    if excerpt:
        body += Markup("<p>{}…</p>").format(excerpt)
    return body


def entry_id(pick: Pick, site_url: str) -> str:
    """Stable Atom entry id (tag URI) for a pick."""
    authority = domain_of(site_url) or "gazzetta.invalid"
    digest = hashlib.sha256(pick.item.id.encode("utf-8")).hexdigest()[:20]
    return f"tag:{authority},{pick.day.isoformat()}:{digest}"


# Maps article URLs to their image and tags, or to None when the page cannot be read.
type PreviewFinder = Callable[[Sequence[str]], dict[str, PagePreview | None]]
# Tags generated from the content of the items, by item id.
type Tagger = Callable[[Sequence[Item]], dict[str, tuple[str, ...]]]


class WebDeliverer:
    """Write ``index.html``, ``archive/index.html``, ``archive/YYYY-MM-DD.html`` and ``feed.xml``."""

    name = "web"

    def __init__(
        self,
        output_dir: Path,
        storage: Storage,
        settings: WebDeliverySettings,
        zone: tzinfo,
        *,
        find_previews: PreviewFinder | None = None,
        tagger: Tagger | None = None,
    ) -> None:
        self._output_dir = output_dir
        self._storage = storage
        self._settings = settings
        self._zone = zone
        self._find_previews = find_previews
        self._tagger = tagger

    @property
    def index_path(self) -> Path:
        """The front page on disk."""
        return self._output_dir / "index.html"

    def _local_day(self, moment: datetime) -> date:
        return moment.astimezone(self._zone).date()

    def _day_path(self, day: date) -> Path:
        return self._output_dir / "archive" / f"{day.isoformat()}.html"

    def _root(self, relative: str) -> str:
        """Prefix of the links between pages: the public URL when configured, else a relative path."""
        base_url = self._settings.base_url.rstrip("/")
        return f"{base_url}/" if base_url else relative

    def _render(self, template: str, digest: Digest, *, relative_root: str, page_title: str, **context: Any) -> str:
        generated = digest.generated_at.astimezone(self._zone)
        return render(
            template,
            locale=digest.locale,
            site_title=self._settings.title,
            page_title=page_title,
            root=self._root(relative_root),
            generated_day=generated.date(),
            generated_time=generated.strftime("%H:%M"),
            **context,
        )

    def _edition(self, day: date, picks: list[Pick], digest: Digest, days: list[date], *, front: bool) -> str:
        """One day laid out as a newspaper page; ``days`` are all the days with picks, newest first."""
        position = days.index(day)
        return self._render(
            "day.html.j2",
            digest,
            relative_root="" if front else "../",
            page_title=i18n.t(
                digest.locale, "digest_title", title=self._settings.title, day=i18n.format_day(day, digest.locale)
            ),
            section="front" if front else "day",
            day=day,
            picks=picks,
            newer=days[position - 1] if position > 0 else None,
            older=days[position + 1] if position + 1 < len(days) else None,
            recent_days=[other for other in days if other != day][:_RECENT_LINKS] if front else [],
            local_day=self._local_day,
            show_images=self._settings.images,
            tags=self._tags(picks),
        )

    def _archive(self, editions: list[PickDay], digest: Digest) -> str:
        """The list of every day with picks, by month."""
        months = [
            (first_day, list(group))
            for first_day, group in groupby(editions, key=lambda edition: edition.day.replace(day=1))
        ]
        return self._render(
            "archive.html.j2",
            digest,
            relative_root="../",
            page_title=f"{i18n.t(digest.locale, 'archive')} · {self._settings.title}",
            section="archive",
            day=self._local_day(digest.generated_at),
            months=months,
            total=len(editions),
        )

    def deliver(self, digest: Digest) -> str:
        """Write the day, the pages that link to it and any day page still missing."""
        return self._write(digest, everything=False)

    def rebuild(self, digest: Digest) -> str:
        """Write every page again, e.g. after changing ``base_url`` or upgrading gazzetta."""
        return self._write(digest, everything=True)

    def _tags(self, picks: list[Pick]) -> dict[str, tuple[str, ...]]:
        """Tags of each pick by item id.

        Those its page declares, completed with the ones generated from its content. When there are
        none, the categories the owner gave to its feed.
        """
        limit = self._settings.max_tags
        if not limit:
            return {pick.item.id: () for pick in picks}
        feeds = self._storage.feeds()
        incomplete = [pick.item for pick in picks if len(pick.item.tags or ()) < limit]
        generated = self._tagger(incomplete) if self._tagger is not None else {}
        tags: dict[str, tuple[str, ...]] = {}
        for item in (pick.item for pick in picks):
            feed = feeds.get(item.feed_id)
            tags[item.id] = clean_tags((*(item.tags or ()), *generated.get(item.id, ())), limit) or clean_tags(
                feed.categories if feed else (), limit
            )
        return tags

    def _look_up_previews(self, picks: list[Pick]) -> None:
        """Find and store the images and tags not looked up yet; unreadable pages are tried again next time."""
        missing = [
            pick.item
            for pick in picks
            if (self._settings.images and pick.item.image_url is None)
            or (self._settings.max_tags and pick.item.tags is None)
        ]
        if not missing or self._find_previews is None:
            return
        previews = self._find_previews([item.url for item in missing])
        for item in missing:
            preview = previews.get(item.url)
            if preview is not None:
                item.image_url, item.tags = preview.image, preview.tags
                self._storage.set_item_preview(item.id, preview.image, preview.tags)

    def _write(self, digest: Digest, *, everything: bool) -> str:
        editions = {edition.day: edition for edition in self._storage.pick_overview()}
        if digest.picks and digest.day not in editions:
            first = digest.picks[0].item
            editions[digest.day] = PickDay(digest.day, len(digest.picks), first.title or first.url)
        if not editions:
            msg = "no picks stored: nothing to publish"
            raise DeliveryError(msg)
        days = sorted(editions, reverse=True)
        latest = days[0]

        def picks_of(day: date) -> list[Pick]:
            if day == digest.day and digest.picks:
                return list(digest.picks)
            return self._storage.picks_for_day(day)

        # The neighbours of the day link to it.
        position = days.index(digest.day) if digest.day in days else 0
        changed = set(days if everything else days[max(position - 1, 0) : position + 2])
        stale = [day for day in days if day in changed or not self._day_path(day).exists()]
        self._look_up_previews([pick for day in sorted({*stale, latest}) for pick in picks_of(day)])
        for day in stale:
            write_atomic(self._day_path(day), self._edition(day, picks_of(day), digest, days, front=False))

        archive = self._archive([editions[day] for day in days], digest)
        write_atomic(self._output_dir / "archive" / "index.html", archive)
        write_atomic(self.index_path, self._edition(latest, picks_of(latest), digest, days, front=True))

        first = latest - timedelta(days=self._settings.feed_days - 1)
        feed_picks = [pick for day in days if first <= day for pick in picks_of(day)]
        write_atomic(self._output_dir / "feed.xml", self._feed(feed_picks, digest))
        return f"{len(stale) + 3} files in {self._output_dir}"

    def _feed(self, picks: list[Pick], digest: Digest) -> str:
        site_url = self._settings.base_url.rstrip("/")
        entries = [
            {
                "title": pick.item.title or pick.item.url,
                "id": entry_id(pick, site_url),
                "url": pick.item.url,
                "published": to_iso(entry_timestamp(pick, self._zone)),
                "feed": pick.item.feed_title,
                "summary_html": entry_summary_html(pick, digest.locale),
            }
            for pick in picks
        ]
        return render(
            "feed.xml.j2",
            locale=digest.locale,
            site_title=self._settings.title,
            feed_id=f"{site_url}/" if site_url else FALLBACK_FEED_ID,
            updated=to_iso(digest.generated_at),
            site_url=f"{site_url}/" if site_url else "",
            self_url=own_feed_url(site_url),
            entries=entries,
        )


def entry_timestamp(pick: Pick, zone: tzinfo) -> datetime:
    """Stable publication time of a pick in the feed.

    It never changes when the feed is regenerated, is never in the future for a run made
    in the morning, and makes readers that sort by date show rank 1 first.
    """
    start = datetime(pick.day.year, pick.day.month, pick.day.day, 1, 0, tzinfo=zone)
    return start + timedelta(minutes=100 - min(pick.rank, 99))
