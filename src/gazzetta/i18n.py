"""User-facing strings of the digests, in Italian and English.

Code, logs and comments stay in English; only what lands in the owner's reader is localised.
"""

from __future__ import annotations

from datetime import date

from gazzetta.models import ExampleSource, Explanation

_MONTHS = {
    "it": (
        "gennaio",
        "febbraio",
        "marzo",
        "aprile",
        "maggio",
        "giugno",
        "luglio",
        "agosto",
        "settembre",
        "ottobre",
        "novembre",
        "dicembre",
    ),
    "en": (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ),
}

_WEEKDAYS = {
    "it": ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}

MESSAGES: dict[str, dict[str, str]] = {
    "it": {
        "digest_title": "{title} del {day}",
        "intro": "{count} articoli scelti per te dalle letture di oggi.",
        "similar_saved": "Simile a «{title}», che hai salvato il {day}",
        "similar_starred": "Simile a «{title}», che hai messo tra i preferiti il {day}",
        "similar_liked": "Simile a «{title}», che ti è piaciuto il {day}",
        "similar_post": "Vicino al tuo post «{title}»",
        "source_track": "Da {feed}: hai già salvato {count} articoli di questa fonte",
        "source_track_one": "Da {feed}: hai già salvato un articolo di questa fonte",
        "source_plain": "Da {feed}",
        "exploration": "Esplorazione: qualcosa fuori dalle tue solite letture",
        "boosts": "Parole chiave: {keywords}",
        "empty": "Oggi nessun articolo ha superato la selezione.",
        "archive": "Archivio",
        "feed_link": "Feed Atom",
        "generated": "Generato il {day} alle {time}",
        "exploration_badge": "esplorazione",
        "front_page": "Prima pagina",
        "tagline": "Le letture del giorno, scelte per te",
        "why": "Perché leggerlo",
        "tags": "Tag",
        "older_edition": "Edizione precedente",
        "newer_edition": "Edizione successiva",
        "recent_editions": "Edizioni recenti",
        "full_archive": "Tutto l'archivio",
        "archive_intro": "Edizioni pubblicate: {count}",
        "article_count": "{count} articoli",
        "article_count_one": "1 articolo",
    },
    "en": {
        "digest_title": "{title} for {day}",
        "intro": "{count} articles picked for you from today's reading.",
        "similar_saved": "Similar to “{title}”, which you saved on {day}",
        "similar_starred": "Similar to “{title}”, which you starred on {day}",
        "similar_liked": "Similar to “{title}”, which you liked on {day}",
        "similar_post": "Close to your post “{title}”",
        "source_track": "From {feed}: you already saved {count} articles from this source",
        "source_track_one": "From {feed}: you already saved one article from this source",
        "source_plain": "From {feed}",
        "exploration": "Exploration: something outside your usual reading",
        "boosts": "Keywords: {keywords}",
        "empty": "No article made the cut today.",
        "archive": "Archive",
        "feed_link": "Atom feed",
        "generated": "Generated on {day} at {time}",
        "exploration_badge": "exploration",
        "front_page": "Front page",
        "tagline": "The day's reading, picked for you",
        "why": "Why read it",
        "tags": "Tags",
        "older_edition": "Previous edition",
        "newer_edition": "Next edition",
        "recent_editions": "Recent editions",
        "full_archive": "Full archive",
        "archive_intro": "Editions published: {count}",
        "article_count": "{count} articles",
        "article_count_one": "1 article",
    },
}


def t(locale: str, key: str, **values: object) -> str:
    """Translate ``key`` and fill in the placeholders (English when the locale is unknown)."""
    table = MESSAGES.get(locale, MESSAGES["en"])
    return table[key].format(**values)


def format_day(day: date, locale: str) -> str:
    """Human date: ``21 dicembre 2026`` or ``December 21, 2026``."""
    months = _MONTHS.get(locale, _MONTHS["en"])
    if locale == "it":
        return f"{day.day} {months[day.month - 1]} {day.year}"
    return f"{months[day.month - 1]} {day.day}, {day.year}"


def format_weekday(day: date, locale: str) -> str:
    """Human date with the weekday: ``lunedì 21 dicembre 2026`` or ``Monday, December 21, 2026``."""
    weekday = _WEEKDAYS.get(locale, _WEEKDAYS["en"])[day.weekday()]
    return f"{weekday}{' ' if locale == 'it' else ', '}{format_day(day, locale)}"


def format_month(day: date, locale: str) -> str:
    """Month and year: ``dicembre 2026`` or ``December 2026``."""
    return f"{_MONTHS.get(locale, _MONTHS['en'])[day.month - 1]} {day.year}"


_SIMILAR_KEYS = {
    ExampleSource.LINKSAVED: "similar_saved",
    ExampleSource.STARRED: "similar_starred",
    ExampleSource.LIKE: "similar_liked",
    ExampleSource.HUGO_BLOG: "similar_post",
    ExampleSource.GHOST_BLOG: "similar_post",
}


def explanation_lines(explanation: Explanation, feed_title: str, locale: str) -> list[str]:
    """Readable reasons for a pick, one per line."""
    lines: list[str] = []
    if explanation.exploration:
        lines.append(t(locale, "exploration"))
    key = _SIMILAR_KEYS.get(explanation.similar_source) if explanation.similar_source else None
    if key and explanation.similar_title:
        day = format_day(explanation.similar_date, locale) if explanation.similar_date else ""
        lines.append(t(locale, key, title=explanation.similar_title, day=day))
    feed = feed_title or "?"
    if explanation.feed_saved_count > 1:
        lines.append(t(locale, "source_track", feed=feed, count=explanation.feed_saved_count))
    elif explanation.feed_saved_count == 1:
        lines.append(t(locale, "source_track_one", feed=feed))
    else:
        lines.append(t(locale, "source_plain", feed=feed))
    if explanation.boosts:
        lines.append(t(locale, "boosts", keywords=", ".join(explanation.boosts)))
    return lines
