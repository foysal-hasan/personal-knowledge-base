"""Backlinks, broken links and mentions that are not links yet."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from urllib.parse import unquote
from uuid import UUID

from .markdown import MDLINK, WIKI, blank_code, plain
from .notes import FullNote, NoteLinks
from .ranking import STOP

MIN_NAME = 4
WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class BrokenLink:
    note_id: UUID
    title: str
    link: str


@dataclass(frozen=True)
class Mention:
    key: str
    note_id: UUID
    title: str
    target_id: UUID
    target_title: str
    quote: str
    insert: str


class LinkGraph:
    """Links between the given notes. A reader's own notes win over shared notes with the same name."""

    def __init__(self, notes: Sequence[NoteLinks]):
        self._names = _names(sorted(notes, key=lambda n: (not n.mine, n.id)))
        self.targets: dict[UUID, set[UUID]] = {}
        self.sources: defaultdict[UUID, set[UUID]] = defaultdict(set)
        self.broken: list[BrokenLink] = []
        for note in notes:
            found = {link: self.resolve(note.path, link) for link in note.links}
            self.broken += [BrokenLink(note.id, note.title, link) for link, target in found.items() if target is None]
            self.targets[note.id] = {t for t in found.values() if t and t != note.id}
            for target in self.targets[note.id]:
                self.sources[target].add(note.id)

    def resolve(self, source_path: str, link: str) -> UUID | None:
        if known := self._names.get(_name(link)):
            return known
        link = unquote(link).removeprefix("./")
        if known := self._names.get(_name(link)):
            return known
        parts = source_path.split("/")[:-1]
        for piece in link.split("/"):
            if piece == "..":
                if not parts:
                    return None
                parts.pop()
            elif piece != ".":
                parts.append(piece)
        if known := self._names.get(_name("/".join(parts))):
            return known
        # A link from the top of the notes folder, when the folder itself was uploaded inside another one.
        above = source_path.split("/")[:-1]
        inside = (_name("/".join([*above[:depth], link])) for depth in range(len(above) - 1, 0, -1))
        return next((self._names[path] for path in inside if path in self._names), None)

    def linked(self, note_id: UUID) -> set[UUID]:
        """Linked in either direction."""
        return self.targets.get(note_id, set()) | self.sources.get(note_id, set())


def _names(notes: Sequence[NoteLinks]) -> dict[str, UUID]:
    """Every name a link can use. Paths and titles win over aliases; the first note keeps a shared name."""
    kinds: list[Callable[[NoteLinks], list[str]]] = [
        lambda n: [n.path, n.path.removesuffix(".md")],
        lambda n: [n.title],
        lambda n: [n.path.rsplit("/", 1)[-1], n.path.rsplit("/", 1)[-1].removesuffix(".md")],
        lambda n: n.aliases,
    ]
    names: dict[str, UUID] = {}
    for kind in kinds:
        for note in notes:
            for name in kind(note):
                names.setdefault(_name(name), note.id)
    return names


def _name(text: str) -> str:
    """One spelling for a name: case and the two ways to store an accent do not matter."""
    return unicodedata.normalize("NFC", text).casefold()


def find_mentions(notes: Sequence[FullNote], graph: LinkGraph) -> Iterator[Mention]:
    """Places where a note names another note without linking to it."""
    titles = {n.id: n.title for n in notes}
    names = _MentionNames(sorted(notes, key=lambda n: (not n.mine, n.id)))
    for note in notes:
        text = blank_code(note.body)
        for pattern in (MDLINK, WIKI):
            text = pattern.sub(lambda m: " " * len(m[0]), text)
        done = {note.id} | graph.targets[note.id]
        for start, end, target in names.find(text):
            line_start = text.rfind("\n", 0, start) + 1
            line_end = note.body.find("\n", line_start)
            line = note.body[line_start : line_end if line_end >= 0 else len(note.body)]
            if target in done or line.startswith("#"):
                continue
            done.add(target)
            title, written = titles[target], text[start:end]
            yield Mention(
                key=f"{note.id}:{target}", note_id=note.id, title=note.title, target_id=target, target_title=title,
                quote=plain(line[:1000]).strip()[:300],
                insert=f"[[{title}]]" if written == title else f"[[{title}|{written}]]",
            )


class _MentionNames:
    """Finds names by their first word, so the time does not grow with the number of names."""

    def __init__(self, notes: Sequence[FullNote]):
        found: dict[str, UUID] = {}
        for note in notes:
            for name in (note.title, *note.aliases):
                key = _fold(name.strip())
                if len(key) >= MIN_NAME and key not in STOP and not key.isdigit():
                    found.setdefault(key, note.id)
        self._by_word: defaultdict[str, list[tuple[str, int, UUID]]] = defaultdict(list)
        for name in sorted(found, key=len, reverse=True):  # "Oak table finish" wins over "Oak table".
            if first := WORD.search(name):
                self._by_word[first[0]].append((name, first.start(), found[name]))

    def find(self, text: str) -> Iterator[tuple[int, int, UUID]]:
        folded, free_from = _fold(text), 0
        for word in WORD.finditer(folded):
            for name, offset, target in self._by_word.get(word[0], ()):
                start = word.start() - offset
                end = start + len(name)
                before, after = folded[max(0, start - 1) : max(0, start)], folded[end : end + 1]
                whole = not (before == "[" or _is_word(before) or _is_word(after))
                if start >= free_from and whole and folded.startswith(name, start):
                    yield start, end, target
                    free_from = end
                    break


def _is_word(character: str) -> bool:
    return bool(character) and WORD.match(character) is not None


def _fold(text: str) -> str:
    """Case folding that keeps every position."""
    folded = text.casefold()
    if len(folded) == len(text):
        return folded
    return "".join(f if len(f := c.casefold()) == 1 else c for c in text)
