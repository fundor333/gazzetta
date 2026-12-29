from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

from gazzetta.embeddings import HashingEmbedder
from gazzetta.topics import content_tags, load_topics


class FakeEmbedder:
    """Every text gets the vector of the first known word it contains."""

    model_name = "fake"

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self._vectors = vectors

    def embed(self, texts: Sequence[str]) -> NDArray[np.float32]:
        rows = [next((v for word, v in self._vectors.items() if word in text), [0.0, 0.0, 1.0]) for text in texts]
        return np.array(rows, dtype=np.float32)


def test_vocabulary() -> None:
    topics = load_topics()
    for language in ("it", "en"):
        names = [topic.names[language] for topic in topics]
        assert all(names)
        assert len(set(names)) == len(names)


def test_acronyms_keep_their_case() -> None:
    ai = next(topic for topic in load_topics() if topic.names["en"] == "artificial intelligence")
    assert ai.pattern.search("sviluppare con l'AI")
    assert ai.pattern.search("chatgpt")
    assert not ai.pattern.search("vicino ai giocatori")
    assert not ai.pattern.search("RAID")


def test_tags_by_meaning_and_by_name(make_item) -> None:
    embedder = FakeEmbedder(
        {"Giappone": [1, 0, 0], "Japan": [1, 0, 0], "Yurindo": [0.9, 0, 0.436], "Zig": [0.3, 0.954, 0]}
    )
    by_meaning = make_item("Yurindo", "A bookshop")
    named = make_item("Yurindo with Zig", "A bookshop")
    in_passing = make_item("Yurindo", "Zig once")
    nothing = make_item("46", "")

    def tags(locale: str, limit: int = 5) -> list[tuple[str, ...]]:
        items = [by_meaning, named, in_passing, nothing]
        found = content_tags(items, embedder, locale=locale, max_chars=500, limit=limit)
        return [found[item.id] for item in items]

    # Every other subject shares the third axis with the texts: close, but too far behind the closest one.
    assert tags("it")[:3] == [("Giappone",), ("Giappone", "Zig"), ("Giappone",)]
    assert tags("en")[:3] == [("Japan",), ("Japan", "Zig"), ("Japan",)]
    assert tags("it", limit=1)[1] == ("Giappone",)
    by_meaning.tags = ("japan",)  # already declared by the page, in the other language
    assert tags("it")[0] == ()


def test_no_items() -> None:
    assert content_tags([], HashingEmbedder(), locale="it", max_chars=500, limit=5) == {}
