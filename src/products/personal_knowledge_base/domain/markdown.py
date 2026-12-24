"""Reads Markdown notes: title, date, tags, links and passages.

Notes are hostile input. Every pattern here is bounded, so that no text can make it run for long."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import regex

PASSAGE_WORDS = 160
PASSAGE_CHARS = 4000
MAX_HEADING = 500
MAX_TITLE = 300
MAX_TAGS, MAX_ALIASES, MAX_LINKS = 50, 20, 500
CODE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]+`", re.S)
WIKI = re.compile(r"!?\[\[([^\[\]|#\n]{1,300})(?:#[^\[\]|\n]{0,300})?(?:\|([^\[\]\n]{1,300}))?\]\]")
MDLINK = re.compile(r"(?<!!)\[([^\[\]\n]{1,300})\]\((?!\w+:)([^()\s#]{1,300}\.md)(?:#[^()\s]{0,300})?\)")
ANY_LINK = re.compile(r"!?\[([^\[\]\n]{0,300})\]\([^()\n]{0,500}\)")
EMPHASIS = re.compile(r"\*\*|__|\*(?=\S)|(?<=\S)\*|`")
TAG = regex.compile(r"(?:^|\s)#([^\W\d_][\w/-]{0,60})")
FENCE = re.compile(r"\s{0,20}(```|~~~)")
HEADING = re.compile(r"(#{1,6})\s+(\S.*)$")
BULLET = re.compile(r"\s{0,40}(?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Passage:
    heading: str
    text: str
    line: int


@dataclass(frozen=True)
class ParsedNote:
    title: str
    front_matter: str
    body: str
    noted_on: date | None
    tags: list[str]
    aliases: list[str]
    links: list[str]
    passages: list[Passage]


def parse_note(path: str, raw: str) -> ParsedNote:
    lines = raw.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    meta, used = _front_matter(lines)
    front_matter, lines = "\n".join(lines[:used]), lines[used:] or [""]
    body = "\n".join(lines)
    visible = blank_code(body)
    stem = path.rsplit("/", 1)[-1].removesuffix(".md")
    title = " ".join((meta.get("title") or [_first_heading(lines, visible) or _spaced(stem)])[0].split()) or stem
    tags = [t for value in meta.get("tags", []) for t in value.split(",")] + TAG.findall(visible)
    links = [m[1].strip() for m in WIKI.finditer(visible)] + [m[2] for m in MDLINK.finditer(visible)]
    return ParsedNote(
        title=title[:MAX_TITLE], front_matter=front_matter, body=body, noted_on=_noted_on(meta, stem),
        tags=sorted({c for t in tags if (c := t.strip().lstrip("#").lower()[:60])})[:MAX_TAGS],
        aliases=[a[:MAX_TITLE] for a in meta.get("aliases", []) + meta.get("alias", [])][:MAX_ALIASES],
        links=[link for link in dict.fromkeys(links) if link][:MAX_LINKS],
        # A note without text can still be found by its title.
        passages=list(_passages(lines, used)) or [Passage("", title[:MAX_TITLE], 1)],
    )


def blank_code(text: str) -> str:
    """Replace code with spaces, so offsets and line numbers stay the same."""
    return CODE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)


def plain(text: str) -> str:
    """Readable text without link and emphasis marks."""
    text = WIKI.sub(lambda m: m[2] or m[1], text)
    return EMPHASIS.sub("", ANY_LINK.sub(r"\1", text))


def sentences(text: str) -> Iterator[str]:
    """Prose and list items; code, headings, tables and quotations are skipped."""
    for line in blank_code(text).split("\n"):
        if not line.lstrip().startswith(("#", "|", ">")):
            clean = plain(BULLET.sub("", line, count=1) if BULLET.match(line) else line).strip()
            yield from (s for part in SENTENCE_END.split(clean) if (s := part.strip()))


def _front_matter(lines: list[str]) -> tuple[dict[str, list[str]], int]:
    """The simple `key: value` and list forms used in notes, and how many lines they took."""
    if lines[0].strip() != "---":
        return {}, 0
    end = next((i for i in range(1, min(len(lines), 200)) if lines[i].strip() == "---"), 0)
    fields: dict[str, list[str]] = {}
    key = ""
    for line in lines[1:end]:
        name, colon, value = line.partition(":")
        if key and line.lstrip().startswith("- "):
            fields[key].append(_unquoted(line.lstrip()[2:]))
        elif colon and re.fullmatch(r"[A-Za-z_][\w -]{0,60}", name):
            key, value = name.strip().lower(), value.strip()
            listed = value[1:-1].split(",") if value.startswith("[") and value.endswith("]") else [value]
            fields[key] = [_unquoted(v) for v in listed if v.strip()]
    return {k: [v for v in values if v] for k, values in fields.items()}, end + 1 if end else 0


def _unquoted(value: str) -> str:
    return value.strip().strip("\"'")


def _spaced(stem: str) -> str:
    return stem.replace("-", " ").replace("_", " ")


def _heading(line: str) -> tuple[int, str] | None:
    if len(line) > MAX_HEADING or not (match := HEADING.match(line)):
        return None
    text = match[2].rstrip()
    without_marks = text.rstrip("#")
    closed = without_marks != text and without_marks[-1:].isspace()
    return len(match[1]), plain(without_marks.rstrip() if closed else text)


def _first_heading(lines: list[str], visible: str) -> str:
    for line, shown in zip(lines, visible.split("\n"), strict=True):
        if shown.startswith("# ") and (heading := _heading(line)):
            return heading[1]
    return ""


def _noted_on(meta: dict[str, list[str]], stem: str) -> date | None:
    for value in [*meta.get("updated", [])[-1:], *meta.get("date", [])[-1:], *DAY.findall(stem)[:1]]:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            continue
    return None


def _passages(lines: list[str], skipped: int) -> Iterator[Passage]:
    """One passage per section. Long sections split at blank lines outside code, very long ones anywhere."""
    trail: list[tuple[int, str]] = []
    current: list[str] = []
    start = words = size = 0
    fenced = False

    def finish() -> Iterator[Passage]:
        nonlocal words, size
        text = "\n".join(current).strip()
        heading = " > ".join(t for _, t in trail)[:MAX_HEADING]
        for at in range(0, len(text), PASSAGE_CHARS):
            yield Passage(heading, text[at : at + PASSAGE_CHARS], skipped + start + 1)
        current.clear()
        words = size = 0

    for number, line in enumerate(lines):
        if FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else _heading(line)
        blank = not line.strip()
        if heading or (blank and not fenced and words >= PASSAGE_WORDS) or size + len(line) > PASSAGE_CHARS:
            yield from finish()
        if heading:
            trail = [*(t for t in trail if t[0] < heading[0]), heading]
        elif current or not blank:
            if not current:
                start = number
            current.append(line)
            words += len(line.split())
            size += len(line) + 1
    yield from finish()
