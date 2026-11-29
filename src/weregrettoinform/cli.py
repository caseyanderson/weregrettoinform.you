"""Command-line runner for the email rendering pipeline."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from pathlib import Path

from weregrettoinform.approval import run_approval
from weregrettoinform.email import EmailRecord, load_eml_files
from weregrettoinform.identity import load_name_forms
from weregrettoinform.image import export_images
from weregrettoinform.pipeline import render_variant


def find_repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    raise RuntimeError("pyproject.toml not found")


def select_record(records: Sequence[EmailRecord], query: str) -> EmailRecord:
    matches = [
        record
        for record in records
        if query.casefold() in record["source_file"].casefold()
    ]

    if not matches:
        available = "\n".join(f"  {record['source_file']}" for record in records)
        raise SystemExit(f"No email matches {query!r}.\nAvailable emails:\n{available}")

    if len(matches) > 1:
        ambiguous = "\n".join(f"  {record['source_file']}" for record in matches)
        raise SystemExit(
            f"More than one email matches {query!r}. "
            f"Use more of the filename:\n{ambiguous}"
        )

    return matches[0]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render one rejection email as art with a blocked/whitespace background.",
    )
    parser.add_argument(
        "--email",
        help="Full or partial source .eml filename",
    )
    parser.add_argument(
        "--transform",
        choices=("background",),
        default="background",
        help="Transformation to render (default: background)",
    )
    parser.add_argument(
        "--proportion",
        type=int,
        default=50,
        help="Percent of body runs blocked (0-100, default: 50)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available source emails",
    )

    args = parser.parse_args()

    repo_root = find_repo_root(Path.cwd())
    records = load_eml_files(repo_root / "data/raw/emails")

    if args.list:
        for record in records:
            print(record["source_file"])
        return

    if not args.email:
        parser.error("--email is required unless --list is used")

    if not 0 <= args.proportion <= 100:
        parser.error("--proportion must be between 0 and 100")

    record = select_record(records, args.email)
    name_forms = load_name_forms(repo_root / "data/raw/identity.json")
    internal_label = args.transform

    def render(proportion: int) -> str:
        return render_variant(
            record["body"],
            name_forms,
            internal_label,
            record,
            proportion=proportion,
        )

    approval_count = 0

    def export_approval(html: str, proportion: int) -> str:
        nonlocal approval_count

        rendered = {internal_label: html}
        export_result = asyncio.run(
            export_images(
                rendered,
                record,
                repo_root / "output",
                repo_root / "data/processed/image-manifest.json",
                proportion=proportion,
            )
        )

        for entry in export_result.created:
            print(
                "created",
                args.transform,
                entry["format"],
                entry["output_file"],
                f"html={entry['html_file']}",
            )

        for entry in export_result.skipped:
            print(
                "skipped",
                args.transform,
                entry["format"],
                entry["existing_output_file"],
                f"html={entry['html_file']}",
            )

        print(f"index: {repo_root / 'output' / 'INDEX.md'}")

        approval_count += 1
        created_count = len(export_result.created)
        skipped_count = len(export_result.skipped)

        if created_count and skipped_count:
            return (
                f"Approved. {created_count} new file(s), "
                f"{skipped_count} already exported."
            )

        if created_count:
            return f"Approved. {created_count} new file(s)."

        return "Already exported this render; no new files."

    session = run_approval(
        render,
        args.proportion,
        approve_callback=export_approval,
    )

    if session.ended_with == "cancel":
        print(
            f"cancelled; {approval_count} approval(s) kept, current render not exported"
        )
    else:
        print(f"done; {approval_count} approval(s)")


if __name__ == "__main__":
    main()
