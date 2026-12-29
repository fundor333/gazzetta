"""Tags generated from the content of an article.

A fixed vocabulary of subjects (``data/topics.txt``) is compared with the article by meaning, with the
same local embeddings as the ranking, so an English article gets Italian tags and the other way round.
Naming a subject outright counts too: an embedding of the whole text blurs details such as a language's name.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from importlib import resources

from gazzetta.embeddings import Embedder, l2_normalize
from gazzetta.models import Item
from gazzetta.profile import item_text

# Tuned by eye on real picks: a wrong tag is worse than a missing one.
_MIN_SCORE = 0.42
_TITLE_BONUS = 0.3
_BODY_BONUS = 0.2
# A subject that is not named must be nearly as close as the closest one.
_MAX_GAP = 0.12
_BODY_MENTIONS = 3


@dataclass(frozen=True, slots=True)
class Topic:
    """A subject, with its name in each language and the pattern of the words that name it."""

    names: Mapping[str, str]
    pattern: re.Pattern[str]


@cache
def load_topics() -> tuple[Topic, ...]:
    """The vocabulary shipped with the package."""
    topics: list[Topic] = []
    for line in resources.files("gazzetta").joinpath("data/topics.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        italian, english, *others = (part.strip() for part in line.split("|"))
        words = {italian, english, *(word.strip() for part in others for word in part.split(","))}
        # Acronyms keep their case: "ai" is a very common Italian word.
        alternatives = "|".join(
            re.escape(word) if word.isupper() else f"(?i:{re.escape(word)})"
            for word in sorted(words, key=len, reverse=True)
        )
        pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")
        topics.append(Topic(names={"it": italian, "en": english}, pattern=pattern))
    return tuple(topics)


def _naming_bonus(topic: Topic, item: Item) -> float:
    """What naming the topic adds to its score: in the title, or in the text more than in passing."""
    if topic.pattern.search(item.title):
        return _TITLE_BONUS
    return _BODY_BONUS if len(topic.pattern.findall(item.content_text)) >= _BODY_MENTIONS else 0.0


def content_tags(
    items: Sequence[Item], embedder: Embedder, *, locale: str, max_chars: int, limit: int
) -> dict[str, tuple[str, ...]]:
    """The subjects of each item by item id, closest first; empty when none is close enough.

    Subjects the page already declares as tags, in either language, are left out.
    """
    if not items:
        return {}
    topics = load_topics()
    names = embedder.embed([topic.names[language] for topic in topics for language in ("it", "en")])
    topic_vectors = l2_normalize(names[0::2] + names[1::2])
    similarity = embedder.embed([item_text(item, max_chars) for item in items]) @ topic_vectors.T
    result: dict[str, tuple[str, ...]] = {}
    for item, row in zip(items, similarity, strict=True):
        closest = float(row.max())
        scored: list[tuple[float, str]] = []
        for topic, value in zip(topics, row.tolist(), strict=True):
            if any(topic.pattern.fullmatch(tag) for tag in item.tags or ()):
                continue
            bonus = _naming_bonus(topic, item)
            score = value + bonus
            if score >= _MIN_SCORE and (bonus or value >= closest - _MAX_GAP):
                scored.append((score, topic.names[locale]))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        result[item.id] = tuple(name for _, name in scored[:limit])
    return result
