"""End-to-end rendering pipeline."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from weregrettoinform.analyzer import Analyzer
from weregrettoinform.email import EmailRecord
from weregrettoinform.generator import Generator, TextSegment
from weregrettoinform.transformations import background
from weregrettoinform.transformations.context import (
    TransformContext,
    build_context,
)

Overlay = Callable[[list[TextSegment], TransformContext], list[TextSegment]]

TRANSFORMATIONS: dict[
    str,
    Callable[[TransformContext], list[TextSegment]],
] = {
    "background": background.apply,
}


def _prepare(
    text: str,
    name_forms: Iterable[str],
    record: EmailRecord | None,
    proportion: int,
) -> tuple[Generator, TransformContext]:
    analyzed = Analyzer(text).analyze()
    generator = Generator(text, analyzed)
    segments = generator.build_text_segments()
    context = build_context(
        text,
        analyzed,
        segments,
        name_forms,
        record=record,
        proportion=proportion,
    )
    return generator, context


def _apply_overlays(
    segments: list[TextSegment],
    context: TransformContext,
    overlays: Iterable[Overlay],
) -> list[TextSegment]:
    for overlay in overlays:
        segments = overlay(segments, context)
    return segments


def render_variant(
    text: str,
    name_forms: Iterable[str],
    label: str,
    record: EmailRecord | None = None,
    proportion: int = 50,
    overlays: Iterable[Overlay] = (),
) -> str:
    generator, context = _prepare(text, name_forms, record, proportion)
    segments = TRANSFORMATIONS[label](context)
    return generator.render_html(_apply_overlays(segments, context, overlays))


def render_variants(
    text: str,
    name_forms: Iterable[str],
    record: EmailRecord | None = None,
    proportion: int = 50,
    overlays: Iterable[Overlay] = (),
) -> dict[str, str]:
    generator, context = _prepare(text, name_forms, record, proportion)

    return {
        label: generator.render_html(
            _apply_overlays(transform(context), context, overlays)
        )
        for label, transform in TRANSFORMATIONS.items()
    }
