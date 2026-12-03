"""Export rendered HTML variants to Instagram-sized PNGs."""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict, cast

from PIL import Image
from playwright.async_api import async_playwright

from weregrettoinform.email import EmailRecord, MessageHeaders

CANVAS_SIZES = {
    "post": (1080, 1350),
    "story": (1080, 1920),
}

PADDING = 48
VIEWPORT_WIDTH = 1080

LABEL_PATTERN = r"[a-z0-9]+(?:-[a-z0-9]+)*"

HTML_NAME_RE = re.compile(
    rf"^email-(?P<label>{LABEL_PATTERN})-(?P<stamp>\d{{8}}T\d{{6}})-"
    r"(?P<hash>[0-9a-f]{8})\.html$"
)
PNG_NAME_RE = re.compile(
    rf"^email-(?P<label>{LABEL_PATTERN})-(?P<format>post|story)-"
    r"(?P<stamp>\d{8}T\d{6})-(?P<hash>[0-9a-f]{8})\.png$"
)

EntryKey = tuple[str, str, str, str]


class CanvasDict(TypedDict):
    width: int
    height: int


_ManifestEntryRequired = TypedDict(
    "_ManifestEntryRequired",
    {
        "generated_at": str,
        "run_stamp": str,
        "source_file": str,
        "subject": str,
        "date": str,
        "from": str,
        "to": str,
        "transformation": str,
        "format": str,
        "canvas": CanvasDict,
        "html_file": str,
        "html_sha256": str,
        "content_sha256": str,
        "output_file": str,
        "png_sha256": str,
    },
)


class ManifestEntry(_ManifestEntryRequired, total=False):
    proportion: int | None
    both_proportion: int
    overlays: dict[str, int]
    selected: bool
    guest: bool
    forwarding: MessageHeaders


class SkippedEntry(TypedDict):
    transformation: str
    format: str
    content_sha256: str
    existing_output_file: str
    html_file: str


@dataclass(frozen=True)
class ExportResult:
    created: list[ManifestEntry]
    skipped: list[SkippedEntry]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _find_html(output_dir: Path, label: str, html_hash8: str) -> Path | None:
    matches = sorted(output_dir.glob(f"email-{label}-*-{html_hash8}.html"))

    for path in matches:
        match = HTML_NAME_RE.match(path.name)
        if match and match.group("hash") == html_hash8:
            return path

    return None


def _ensure_html(
    output_dir: Path,
    label: str,
    stamp: str,
    html_hash8: str,
    html: str,
) -> Path:
    existing = _find_html(output_dir, label, html_hash8)
    if existing is not None:
        return existing

    path = output_dir / f"email-{label}-{stamp}-{html_hash8}.html"
    path.write_text(html, encoding="utf-8", newline="\n")

    return path


async def _capture_page(browser, html: str) -> Image.Image:
    # Render at 2x so Pillow can downsample into the fixed canvas with more detail.
    async with await browser.new_page(
        viewport={"width": VIEWPORT_WIDTH, "height": 200},
        device_scale_factor=2,
    ) as page:
        await page.set_content(html, wait_until="load")
        await page.evaluate("() => document.fonts.ready.then(() => true)")
        data = await page.screenshot(full_page=True)

    return Image.open(io.BytesIO(data)).convert("RGB")


def _fit_to_canvas(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    canvas_w, canvas_h = size
    max_w = canvas_w - 2 * PADDING
    max_h = canvas_h - 2 * PADDING

    scale = min(max_w / image.width, max_h / image.height, 1.0)
    fitted_w = max(1, round(image.width * scale))
    fitted_h = max(1, round(image.height * scale))

    fitted = image.resize((fitted_w, fitted_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, "white")
    canvas.paste(
        fitted,
        ((canvas_w - fitted_w) // 2, (canvas_h - fitted_h) // 2),
    )

    return canvas


def _unique_path(output_dir: Path, stem: str) -> Path:
    path = output_dir / f"{stem}.png"
    suffix = 2

    while path.exists():
        path = output_dir / f"{stem}-{suffix}.png"
        suffix += 1

    return path


def _load_manifest(manifest_path: Path) -> list[ManifestEntry]:
    if not manifest_path.exists():
        return []

    return cast(
        list[ManifestEntry],
        json.loads(manifest_path.read_text(encoding="utf-8")),
    )


def _write_manifest(entries: list[ManifestEntry], manifest_path: Path) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(entries, indent=2, ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )


def _markdown_cell(value: object) -> str:
    return str(value).replace("|", r"\|")


def _source_label(entry: ManifestEntry) -> str:
    subject = entry.get("subject")
    if isinstance(subject, str) and subject.strip():
        return subject.strip()

    source_file = entry.get("source_file")
    if isinstance(source_file, str) and source_file.strip():
        return source_file.strip()

    return "unknown"


def _proportion_cell(entry: ManifestEntry) -> str:
    # Historical entries used "both_proportion"; newer ones use "proportion".
    proportion = entry.get("proportion")
    if not isinstance(proportion, int):
        proportion = entry.get("both_proportion")
    if isinstance(proportion, int):
        return f"{proportion}%"

    return "—"


def _overlays_cell(entry: ManifestEntry) -> str:
    overlays = entry.get("overlays")
    if not isinstance(overlays, dict) or not overlays:
        return "—"

    return ", ".join(
        f"{name} {value}%" for name, value in overlays.items()
    )


def _html_cell(entry: ManifestEntry, output_dir: Path) -> str:
    html_name = entry.get("html_file")
    if isinstance(html_name, str) and (output_dir / html_name).is_file():
        return f"`{_markdown_cell(html_name)}`"

    return "missing"


def _index_row(
    entry: ManifestEntry, output_dir: Path, *, include_generated: bool
) -> str:
    cells = [
        _markdown_cell(_source_label(entry)),
        "yes" if entry.get("guest") is True else "—",
        _markdown_cell(entry.get("transformation", "")),
        _markdown_cell(_proportion_cell(entry)),
        _markdown_cell(_overlays_cell(entry)),
        _markdown_cell(entry.get("format", "")),
    ]

    if include_generated:
        cells.append(_markdown_cell(entry.get("run_stamp", "")))

    output_name = entry.get("output_file", "")
    cells.append(f"`{_markdown_cell(output_name)}`")
    cells.append(_html_cell(entry, output_dir))

    if include_generated:
        cells.append("yes" if entry.get("selected") is True else "—")

    return "| " + " | ".join(cells) + " |"


def write_output_index(entries: list[ManifestEntry], output_dir: Path) -> Path:
    path = output_dir / "INDEX.md"

    available = [
        entry
        for entry in entries
        if isinstance(entry.get("output_file"), str)
        and (output_dir / entry["output_file"]).is_file()
    ]
    available.sort(
        key=lambda entry: (
            _source_label(entry).casefold(),
            str(entry.get("transformation", "")).casefold(),
            {"post": 0, "story": 1}.get(str(entry.get("format", "")), 2),
            str(entry.get("run_stamp", "")),
        )
    )

    lines = [
        "# Private output index",
        "",
        (
            "Do not publish this file or the HTML files. "
            "Only approved PNGs are safe to publish."
        ),
        "",
        "## Current final pick",
        "",
    ]

    selected = [entry for entry in available if entry.get("selected") is True]

    if selected:
        lines.extend(
            [
                "| Source | Guest | Transform | Proportion | Overlays | Format | PNG | Private HTML |",
                "|---|---|---|---|---|---|---|---|",
            ]
        )
        lines.extend(
            _index_row(entry, output_dir, include_generated=False) for entry in selected
        )
    else:
        lines.append("_No final pick marked._")

    lines.extend(
        [
            "",
            "## All outputs",
            "",
            (
                "| Source | Guest | Transform | Proportion | Overlays | Format | Generated | PNG | "
                "Private HTML | Selected |"
            ),
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    lines.extend(
        _index_row(entry, output_dir, include_generated=True) for entry in available
    )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def _entry_key(entry: ManifestEntry) -> EntryKey | None:
    try:
        return (
            entry["source_file"],
            entry["transformation"],
            entry["format"],
            entry["content_sha256"],
        )
    except KeyError:
        return None


def _entry_stamp(entry: ManifestEntry, fallback: str) -> str:
    stamp = entry.get("run_stamp")
    if isinstance(stamp, str):
        return stamp

    output_file = entry.get("output_file")
    if isinstance(output_file, str):
        match = PNG_NAME_RE.match(output_file)
        if match is not None:
            return match.group("stamp")

    return fallback


def _manifest_entry(
    record: EmailRecord,
    label: str,
    format_name: str,
    canvas: tuple[int, int],
    png_path: Path,
    html_path: Path,
    html_sha256: str,
    content_hash: str,
    stamp: str,
    generated_at: str,
    proportion: int | None = None,
    overlays: Mapping[str, int] | None = None,
    selected: bool = False,
) -> ManifestEntry:
    width, height = canvas

    entry: ManifestEntry = {
        "generated_at": generated_at,
        "run_stamp": stamp,
        "source_file": record["source_file"],
        "subject": record["subject"],
        "date": record["date"],
        "from": record["from"],
        "to": record["to"],
        "transformation": label,
        "proportion": proportion,
        "overlays": dict(overlays or {}),
        "selected": selected,
        "format": format_name,
        "canvas": {"width": width, "height": height},
        "html_file": html_path.name,
        "html_sha256": html_sha256,
        "content_sha256": content_hash,
        "output_file": png_path.name,
        "png_sha256": hashlib.sha256(png_path.read_bytes()).hexdigest(),
    }
    if record.get("guest") is True:
        entry["guest"] = True
    if "forwarding" in record:
        entry["forwarding"] = record["forwarding"].copy()
    return entry


async def export_images(
    rendered: dict[str, str],
    record: EmailRecord,
    output_dir: Path,
    manifest_path: Path,
    proportion: int | None = None,
    overlays: Mapping[str, int] | None = None,
) -> ExportResult:
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    generated_at = now.isoformat()

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_entries = _load_manifest(manifest_path)

    known: dict[EntryKey, ManifestEntry] = {}
    for entry in manifest_entries:
        key = _entry_key(entry)
        if key is not None:
            known[key] = entry

    candidates: list[
        tuple[str, str, str, tuple[int, int], str, str, str, EntryKey]
    ] = []
    created: list[ManifestEntry] = []
    skipped: list[SkippedEntry] = []
    new_entries: list[ManifestEntry] = []
    replaced_keys: set[EntryKey] = set()

    for label, html in rendered.items():
        html_sha256 = _sha256_text(html)
        html_hash8 = html_sha256[:8]

        for format_name, canvas in CANVAS_SIZES.items():
            width, height = canvas
            content_hash = _sha256_text(f"{html}|{width}x{height}")
            key = (
                record["source_file"],
                label,
                format_name,
                content_hash,
            )
            known_entry = known.get(key)

            if known_entry is not None:
                output_name = known_entry.get("output_file")
                html_name = known_entry.get("html_file")
                if (
                    isinstance(output_name, str)
                    and (output_dir / output_name).is_file()
                ):
                    if (
                        isinstance(html_name, str)
                        and (output_dir / html_name).is_file()
                    ):
                        html_path = output_dir / html_name
                    else:
                        entry_stamp = _entry_stamp(known_entry, stamp)
                        html_path = _ensure_html(
                            output_dir,
                            label,
                            entry_stamp,
                            html_hash8,
                            html,
                        )

                    skipped.append(
                        {
                            "transformation": label,
                            "format": format_name,
                            "content_sha256": content_hash,
                            "existing_output_file": output_name,
                            "html_file": html_path.name,
                        }
                    )
                    continue

                replaced_keys.add(key)

            candidates.append(
                (
                    label,
                    html,
                    format_name,
                    canvas,
                    content_hash,
                    html_sha256,
                    html_hash8,
                    key,
                )
            )

    if candidates:
        async with (
            async_playwright() as playwright,
            await playwright.chromium.launch() as browser,
        ):
            for (
                label,
                html,
                format_name,
                canvas,
                content_hash,
                html_sha256,
                html_hash8,
                key,
            ) in candidates:
                source_image = await _capture_page(browser, html)
                final_image = _fit_to_canvas(source_image, canvas)

                stem = f"email-{label}-{format_name}-{stamp}-{html_hash8}"
                png_path = _unique_path(output_dir, stem)
                final_image.save(png_path, format="PNG", optimize=True)

                html_path = _ensure_html(
                    output_dir,
                    label,
                    stamp,
                    html_hash8,
                    html,
                )
                entry = _manifest_entry(
                    record,
                    label,
                    format_name,
                    canvas,
                    png_path,
                    html_path,
                    html_sha256,
                    content_hash,
                    stamp,
                    generated_at,
                    proportion,
                    overlays,
                )
                new_entries.append(entry)
                created.append(entry)
                known[key] = entry

    kept_entries = [
        entry for entry in manifest_entries if _entry_key(entry) not in replaced_keys
    ]
    final_entries = kept_entries + new_entries
    _write_manifest(final_entries, manifest_path)
    write_output_index(final_entries, output_dir)

    return ExportResult(created=created, skipped=skipped)
