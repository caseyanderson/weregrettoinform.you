"""Load exported .eml files into structured records."""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import TypedDict

from weregrettoinform.structure import extract_message_body

EmailRecord = TypedDict(
    "EmailRecord",
    {
        "source_file": str,
        "subject": str,
        "date": str,
        "from": str,
        "to": str,
        "body": str,
    },
)


def _body_score(body: str) -> tuple[int, int]:
    return len(body.split("\n\n")), len(body)


def load_eml_files(directory: Path) -> list[EmailRecord]:
    records: list[EmailRecord] = []

    for path in sorted(directory.glob("*.eml")):
        message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())

        bodies: list[str] = []
        for part in message.walk():
            if part.get_content_type() != "text/html":
                continue

            try:
                html = part.get_content()
            except (LookupError, UnicodeError):
                continue

            if isinstance(html, str):
                bodies.append(extract_message_body(html))

        body = max(bodies, key=_body_score) if bodies else ""

        records.append(
            {
                "source_file": path.name,
                "subject": str(message.get("Subject", "")),
                "date": str(message.get("Date", "")),
                "from": str(message.get("From", "")),
                "to": str(message.get("To", "")),
                "body": body,
            }
        )

    return records
