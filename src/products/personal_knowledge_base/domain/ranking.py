"""Keyword ranking (BM25), its fusion with ranking by meaning, and snippets."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from .markdown import plain

STOP = frozenset(
    """a about after all also am an and any are as at be been but by can could did do does for from get had has have how
i if in into is it its just me my of on or our should so some than that the their them then there these they this to up
was we were what when where which who why will with would you your""".split()
)
RRF = 60
POOL = 40
MAX_QUERY_WORDS = 40
K1, B = 1.2, 0.75
NOTE_WORDS = 180
EMBEDDED_CHARS = 4000  # More would not fit in the embedding model.
TITLE_WEIGHT, HEADING_WEIGHT = 4, 2
# Cosine floors for bge-small, chosen on the sample notes, where unrelated text reaches about 0.5.
MIN_SEARCH_SIMILARITY = 0.55
MIN_RELATED_SIMILARITY = 0.65
WORD = re.compile(r"\w+")
VOWEL = re.compile(r"[aeiouy]")


@dataclass(frozen=True)
class IndexedText:
    terms: list[str]
    weights: list[int]
    length: int


@dataclass(frozen=True)
class KeywordMatch:
    """A passage with at least one of the wanted words, and the weight of each word it has."""

    passage_id: UUID
    length: int
    weights: Mapping[str, float]


@dataclass(frozen=True)
class Corpus:
    """Counted over the notes the reader may see, so that scores reveal nothing about other notes."""

    passages: int
    average_length: float


def words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return WORD.findall("".join(c for c in decomposed if not unicodedata.combining(c)))


def stem(word: str) -> str:
    """Joins the common English forms of a word: meetings, meeting and meet; running and run; plates and plate."""
    if word.endswith("ies") and len(word) > 4:
        word = f"{word[:-3]}y"
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        word = word[:-1]
    for ending in ("ing", "ed"):
        root = word.removesuffix(ending)
        if root != word and len(root) >= 3 and VOWEL.search(root):
            word = root[:-1] if root[-1] == root[-2] and root[-1] not in "lsz" else root
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def index_text(title: str, heading: str, text: str) -> IndexedText:
    weights: Counter[str] = Counter()
    length = 0
    for part, weight in ((title, TITLE_WEIGHT), (heading, HEADING_WEIGHT), (text, 1)):
        found = [stem(w) for w in words(part) if len(w) <= 60]
        length += len(found)
        for term in found:
            weights[term] += weight
    return IndexedText(list(weights), list(weights.values()), length)


def query_terms(text: str) -> list[str]:
    found = words(text)
    useful = [w for w in found if w not in STOP] or found
    return list(dict.fromkeys(stem(w) for w in useful[:MAX_QUERY_WORDS] if len(w) <= 60))


def by_keywords(matches: Sequence[KeywordMatch], corpus: Corpus, limit: int = POOL) -> list[UUID]:
    frequency = Counter(term for m in matches for term in m.weights)
    scores = {}
    for match in matches:
        norm = K1 * (1 - B + B * match.length / (corpus.average_length or 1))
        scores[match.passage_id] = sum(
            math.log(1 + (corpus.passages - frequency[t] + 0.5) / (frequency[t] + 0.5)) * w * (K1 + 1) / (w + norm)
            for t, w in match.weights.items()
        )
    return sorted(scores, key=lambda key: (-scores[key], key))[:limit]


def fuse(rankings: Iterable[Sequence[UUID]]) -> list[tuple[UUID, float]]:
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for place, key in enumerate(ranking, 1):
            scores[key] = scores.get(key, 0.0) + 1 / (RRF + place)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def snippet(text: str, query: str, width: int = 240) -> str:
    text = " ".join(plain(text).split())
    wanted = [w[: max(4, len(w) - 2)] for w in words(query)[:MAX_QUERY_WORDS] if w not in STOP]
    places = [m.start() for w in wanted if (m := re.search(rf"\b{re.escape(w)}", text, re.I))]
    start = max(0, min(places) - 60) if places else 0
    if start:
        start = text.find(" ", start) + 1
    end = start + width
    return ("... " if start else "") + text[start:end] + (" ..." if end < len(text) else "")


def shared_words(text: str, other: Collection[str]) -> list[str]:
    return sorted({w for w in words(text) if len(w) > 3 and w in other}, key=lambda w: (-len(w), w))


def passage_text(title: str, heading: str, text: str) -> str:
    """What the embedding of a passage stands for."""
    return f"{title}. {heading}\n{plain(text)}"[:EMBEDDED_CHARS]


def note_text(title: str, tags: Sequence[str], body: str) -> str:
    """The start of a note, which stands for the whole note when notes are compared."""
    return " ".join(f"{title}. {' '.join(tags)} {plain(body[: 5 * EMBEDDED_CHARS])}".split()[:NOTE_WORDS])
