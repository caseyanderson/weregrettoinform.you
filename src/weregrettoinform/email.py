"""Load exported .eml files into structured records."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from email import policy
from email.parser import BytesParser
from email.utils import formataddr, parseaddr
from pathlib import Path
from typing import TypedDict

from bs4 import BeautifulSoup

from weregrettoinform.structure import extract_message_body

MessageHeaders = TypedDict(
    "MessageHeaders",
    {
        "subject": str,
        "date": str,
        "from": str,
        "to": str,
    },
)


class _EmailRecordRequired(MessageHeaders):
    source_file: str
    body: str


class EmailRecord(_EmailRecordRequired, total=False):
    guest: bool
    forwarding: MessageHeaders


class SourceSettings(TypedDict, total=False):
    guest: bool
    identity_file: str
    guest_id: str
    inline_forward: bool


def load_source_registry(path: Path) -> dict[str, SourceSettings]:
    """Load optional private per-source settings; absent registry preserves defaults."""
    if not path.exists():
        return {}

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
        raise TypeError("Source registry must contain a sources object")

    sources: dict[str, SourceSettings] = {}
    for filename, raw in data["sources"].items():
        if (
            not isinstance(filename, str)
            or Path(filename).name != filename
            or not filename.endswith(".eml")
            or not isinstance(raw, dict)
        ):
            raise ValueError("Source entries must map exact .eml filenames to settings")
        if set(raw) - {"guest", "identity_file", "guest_id", "inline_forward"}:
            raise ValueError("Unknown source registry setting")

        settings: SourceSettings = {}
        for key in ("guest", "inline_forward"):
            if key in raw:
                if not isinstance(raw[key], bool):
                    raise ValueError(f"{key} must be a boolean")
                if key == "guest":
                    settings["guest"] = raw[key]
                else:
                    settings["inline_forward"] = raw[key]

        if "identity_file" in raw:
            identity_file = raw["identity_file"]
            if not isinstance(identity_file, str) or not identity_file.strip():
                raise ValueError("identity_file must be a nonempty relative path")
            identity_path = Path(identity_file)
            if (
                identity_path.is_absolute()
                or not (path.parent / identity_path).resolve().is_relative_to(
                    path.parent.resolve()
                )
            ):
                raise ValueError("identity_file must stay within the private raw directory")
            settings["identity_file"] = identity_file

        if "guest_id" in raw:
            guest_id = raw["guest_id"]
            if not isinstance(guest_id, str) or not guest_id.strip():
                raise ValueError("guest_id must be a nonempty string")
            settings["guest_id"] = guest_id

        if settings.get("guest") and not (
            settings.get("identity_file") or settings.get("guest_id")
        ):
            raise ValueError("Guest sources require an identity_file or guest_id")
        sources[filename] = settings

    return sources


def _extract_inline_forward(html: str) -> tuple[str, MessageHeaders]:
    """Apply the notebook-verified Gmail header removal, not a new body extractor."""
    soup = BeautifulSoup(html, "html.parser")
    headers = soup.select(".gmail_attr")
    if len(headers) != 1:
        raise ValueError("Inline forward requires exactly one Gmail header container")

    header_text = headers[0].get_text(" ", strip=True)
    matches = re.findall(
        r"\b(From|Date|Subject|To):\s*(.*?)(?=\s+(?:From|Date|Subject|To):|$)",
        header_text,
    )
    fields = dict(matches)
    if len(matches) != 4 or set(fields) != {"From", "Date", "Subject", "To"}:
        raise ValueError("Inline forward requires original From, Date, Subject, and To")
    if any(not value.strip() for value in fields.values()):
        raise ValueError("Original forwarding-header fields must not be empty")

    sender = parseaddr(fields["From"])
    recipient = parseaddr(fields["To"])
    if not sender[1] or not recipient[1]:
        raise ValueError("Original sender and recipient addresses could not be parsed")

    original: MessageHeaders = {
        "from": formataddr(sender),
        "to": formataddr(recipient),
        "subject": fields["Subject"],
        # This displayed date may lack a timezone; do not invent one.
        "date": fields["Date"],
    }
    headers[0].decompose()
    return str(soup), original


def load_eml_files(
    directory: Path,
    *,
    sources: Mapping[str, SourceSettings] | None = None,
) -> list[EmailRecord]:
    registry = (
        load_source_registry(directory.parent / "sources.json")
        if sources is None
        else sources
    )
    records: list[EmailRecord] = []

    for path in sorted(directory.glob("*.eml")):
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        settings = registry.get(path.name, {})
        inline_forward = settings.get("inline_forward", False)
        headers: MessageHeaders = {
            "subject": str(message.get("Subject", "")),
            "date": str(message.get("Date", "")),
            "from": str(message.get("From", "")),
            "to": str(message.get("To", "")),
        }
        forwarding: MessageHeaders | None = None

        body = ""
        body_part = message.get_body(preferencelist=("html", "plain"))

        if body_part is not None:
            try:
                content = body_part.get_content()
            except (LookupError, UnicodeError):
                if inline_forward:
                    raise ValueError("Could not decode registered inline forward") from None
                content = ""

            if isinstance(content, str):
                if inline_forward:
                    if body_part.get_content_type() != "text/html":
                        raise ValueError("Registered inline forward requires an HTML body")
                    content, original_headers = _extract_inline_forward(content)
                    forwarding = headers
                    headers = original_headers
                body = extract_message_body(content)

        if inline_forward and (forwarding is None or not body.strip()):
            raise ValueError("Registered inline forward did not produce a rejection body")

        record: EmailRecord = {
            "source_file": path.name,
            "subject": headers["subject"],
            "date": headers["date"],
            "from": headers["from"],
            "to": headers["to"],
            "body": body,
        }
        if settings.get("guest"):
            record["guest"] = True
        if forwarding is not None:
            record["forwarding"] = forwarding
        records.append(record)

    return records
