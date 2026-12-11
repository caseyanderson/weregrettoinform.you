"""Command-line runner for the email rendering pipeline."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from pathlib import Path

from weregrettoinform.analyzer import Analyzer
from weregrettoinform.approval import RenderSettings, run_approval
from weregrettoinform.email import EmailRecord, load_eml_files, load_source_registry
from weregrettoinform.generator import Generator
from weregrettoinform.identity import load_guest_name_forms, load_name_forms
from weregrettoinform.image import export_images
from weregrettoinform.pipeline import render_variant
from weregrettoinform.transformations.context import build_context
from weregrettoinform.transformations.overlays import (
    OVERLAY_GROUPS,
    build_overlays,
    candidate_counts,
    inject_css,
    output_label,
    overlay_css,
    session_grays,
    swatch_color,
)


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
        "--include",
        action="append",
        choices=OVERLAY_GROUPS,
        default=[],
        help="Overlay category to include; repeatable",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available source emails",
    )

    args = parser.parse_args()

    repo_root = find_repo_root(Path.cwd())
    raw_dir = repo_root / "data/raw"
    sources = load_source_registry(raw_dir / "sources.json")
    records = load_eml_files(raw_dir / "emails", sources=sources)

    if args.list:
        for record in records:
            print(record["source_file"])
        return

    if not args.email:
        parser.error("--email is required unless --list is used")

    category_proportions = {name: 50 for name in args.include}

    record = select_record(records, args.email)
    settings = sources.get(record["source_file"], {})
    if "guest_id" in settings:
        name_forms = load_guest_name_forms(
            raw_dir / "guests.json", settings["guest_id"]
        )
    else:
        name_forms = load_name_forms(
            raw_dir / settings.get("identity_file", "identity.json")
        )
    internal_label = args.transform
    grays = session_grays()
    swatches = {
        name: swatch_color(name, grays)
        for name in args.include
    }
    analyzed = Analyzer(record["body"]).analyze()
    context = build_context(
        record["body"],
        analyzed,
        Generator(record["body"], analyzed).build_text_segments(),
        name_forms,
        record=record,
    )
    counts = candidate_counts(context, category_proportions)

    def render(settings: RenderSettings) -> str:
        overlays = build_overlays(settings.categories)

        html = render_variant(
            record["body"],
            name_forms,
            internal_label,
            record,
            proportion=settings.proportion,
            overlays=overlays,
        )

        return inject_css(html, overlay_css(settings.categories, grays))

    approval_count = 0

    def export_approval(html: str, settings: RenderSettings) -> str:
        nonlocal approval_count

        label = output_label(settings.proportion, settings.categories)
        rendered = {label: html}
        export_result = asyncio.run(
            export_images(
                rendered,
                record,
                repo_root / "output",
                repo_root / "data/processed/image-manifest.json",
                proportion=settings.proportion,
                overlays=settings.categories,
            )
        )

        for entry in export_result.created:
            print(
                "created",
                entry["transformation"],
                entry["format"],
                entry["output_file"],
                f"html={entry['html_file']}",
            )

        for entry in export_result.skipped:
            print(
                "skipped",
                entry["transformation"],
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

    run_approval(
        render,
        initial_categories=category_proportions,
        category_colors=swatches,
        candidate_counts=counts,
        approve_callback=export_approval,
    )

    print(f"done; {approval_count} approval(s)")


if __name__ == "__main__":
    main()
