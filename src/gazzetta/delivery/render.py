"""Jinja2 rendering shared by the Markdown, web and Telegram channels."""

from __future__ import annotations

import html
import re
from functools import cache
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from gazzetta import __version__, i18n
from gazzetta.models import Item, Pick

_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")
# FreshRSS replaces the markup characters of author names with their full-width forms.
_FULLWIDTH = str.maketrans({"\uff1c": "<", "\uff1e": ">", "\uff06": "&"})
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+!|<>])")


def markdown_escape(text: str) -> str:
    """Escape characters that would break Markdown link text or emphasis."""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def markdown_url(url: str) -> str:
    """Make a URL safe inside a Markdown link target."""
    return url.replace("(", "%28").replace(")", "%29").replace(" ", "%20")


def plain(value: str) -> str:
    """Drop the markup some feeds leave, even escaped, in fields that should be plain text."""
    return " ".join(_TAG.sub("", html.unescape(value.translate(_FULLWIDTH))).split())


def excerpt(item: Item, limit: int) -> str:
    """Opening of an article cut at a word, without the title that extracted pages often repeat first."""
    text = " ".join(item.content_text.split())
    title = " ".join(item.title.split())
    if title and text.startswith(f"{title} "):
        text = text[len(title) :].lstrip()
    if len(text) <= limit:
        return text
    return text[: limit + 1].rsplit(" ", 1)[0][:limit].rstrip(" .,;:") + "…"


@cache
def environment() -> Environment:
    """The template environment (HTML and XML templates are auto-escaped)."""
    env = Environment(
        loader=PackageLoader("gazzetta", "templates"),
        autoescape=select_autoescape(enabled_extensions=("html.j2", "xml.j2"), default_for_string=False),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["plain"] = plain
    env.filters["excerpt"] = excerpt
    env.filters["md"] = markdown_escape
    env.filters["md_url"] = markdown_url
    return env


def render(template: str, *, locale: str, **context: Any) -> str:
    """Render a template with the translation helpers bound to ``locale``."""

    def explain(pick: Pick) -> list[str]:
        return i18n.explanation_lines(pick.explanation, pick.item.feed_title, locale)

    return (
        environment()
        .get_template(template)
        .render(
            t=lambda key, **values: i18n.t(locale, key, **values),
            format_day=lambda day: i18n.format_day(day, locale),
            format_weekday=lambda day: i18n.format_weekday(day, locale),
            format_month=lambda day: i18n.format_month(day, locale),
            explain=explain,
            locale=locale,
            version=__version__,
            **context,
        )
    )
