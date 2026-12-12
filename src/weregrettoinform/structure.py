"""Structural detection and body extraction for rejection emails."""

from __future__ import annotations

import re
from collections.abc import Iterable

from bs4 import BeautifulSoup
from bs4.element import (
    CData,
    Comment,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    Tag,
)

GREETING_WORDS = ("hello", "hi", "dear", "hey", "greetings")

SIGNOFF_WORDS = (
    "sincerely",
    "best",
    "regards",
    "kind regards",
    "thank you",
    "thanks",
    "warmly",
    "cheers",
    "yours truly",
    "with all good wishes",
    "with kind regards",
    "happy holidays and new year",
    "happy holidays",
    "happy new year",
)


def contains_name(text: str, name_forms: Iterable[str]) -> bool:
    return any(
        re.search(rf"\b{re.escape(form)}\b", text, re.IGNORECASE) for form in name_forms
    )


def starts_with_greeting(text: str) -> bool:
    stripped = text.strip()
    return any(
        re.match(rf"^{re.escape(word)}\b", stripped, re.IGNORECASE)
        for word in GREETING_WORDS
    )


def starts_with_signoff(text: str) -> bool:
    stripped = text.strip()
    return any(
        re.match(rf"^{re.escape(word)}\b", stripped, re.IGNORECASE)
        for word in SIGNOFF_WORDS
    )


def is_salutation(text: str, name_forms: Iterable[str] = ()) -> bool:
    return bool(text) and (
        starts_with_greeting(text) or contains_name(text, name_forms)
    )


def is_valediction(text: str) -> bool:
    return bool(text.strip()) and starts_with_signoff(text)


def name_spans(text: str, name_forms: Iterable[str]) -> list[tuple[int, int]]:
    spans = []

    for form in name_forms:
        for match in re.finditer(rf"\b{re.escape(form)}\b", text, re.IGNORECASE):
            spans.append((match.start(), match.end()))

    return sorted(set(spans))


IGNORED_STRING_TYPES = (
    Comment,
    Doctype,
    CData,
    ProcessingInstruction,
)

# Block-level elements used as lines or paragraphs by email clients.
# Table tags are intentionally excluded: layout tables (table/tr/td) are
# flow-neutral scaffolding, and explicit <br> tags still separate their lines.
PARAGRAPH_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "ul",
    }
)


# Punctuation that attaches to the preceding word rather than starting a new one.
INLINE_JOIN_PUNCTUATION = frozenset(",.;:!?)]}")


def _join_inline(parts: list[str]) -> str:
    """Join inline text fragments without inserting space before punctuation."""
    joined = ""
    for part in parts:
        if not joined or part[0] in INLINE_JOIN_PUNCTUATION:
            joined += part
        else:
            joined += f" {part}"
    return joined


def paragraph_text(element: Tag) -> str:
    paragraphs: list[str] = []
    current: list[str] = []

    def flush() -> None:
        paragraph = _join_inline(current).strip()
        if paragraph:
            paragraphs.append(paragraph)
        current.clear()

    def walk(node: Tag, split_blocks: bool) -> None:
        for child in node.children:
            if isinstance(child, Tag):
                if child.name == "br":
                    flush()
                elif child.name == "p" or (split_blocks and child.name in PARAGRAPH_TAGS):
                    flush()
                    walk(child, False)
                    flush()
                else:
                    walk(child, False)
            elif isinstance(child, NavigableString) and not isinstance(
                child,
                IGNORED_STRING_TYPES,
            ):
                text = str(child).strip()
                if text:
                    current.append(text)

    walk(element, True)
    flush()

    return "\n\n".join(paragraphs)


def _body_from_sibling_parts(parts: list[str]) -> str:
    cleaned = [part for part in parts if part]
    if not cleaned:
        return ""

    for index, part in enumerate(cleaned):
        if starts_with_greeting(part):
            return "\n\n".join(cleaned[index:])

    return max(cleaned, key=len)


def extract_message_body(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style"]):
        tag.decompose()

    body_tag = soup.body
    if body_tag is None:
        candidates = [
            child
            for child in soup.find_all(recursive=False)
            if getattr(child, "get_text", None)
        ]

        if not candidates:
            return soup.get_text(" ", strip=True)

        parts = [paragraph_text(child) for child in candidates]
        return _body_from_sibling_parts(parts)

    children = body_tag.find_all(recursive=False)
    if not children:
        return soup.get_text(" ", strip=True)

    paragraph_parts = [
        paragraph_text(paragraph)
        for paragraph in body_tag.find_all("p", recursive=False)
    ]
    paragraph_parts = [part for part in paragraph_parts if part]

    if len(paragraph_parts) > 1:
        return "\n\n".join(paragraph_parts)

    outer = max(
        children,
        key=lambda child: len(child.get_text(" ", strip=True)),
    )
    parts = [paragraph_text(child) for child in outer.find_all(recursive=False)]

    for part in parts:
        if starts_with_greeting(part):
            return part

    return max(parts, key=len) if parts else outer.get_text(" ", strip=True)
