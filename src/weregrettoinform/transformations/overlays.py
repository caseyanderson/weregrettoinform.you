"""Proportional overlays layered on top of the background transform."""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import replace

from weregrettoinform.generator import TextSegment
from weregrettoinform.transformations.context import TransformContext
from weregrettoinform.transformations.selectors import should_preserve
from weregrettoinform.transformations.valediction import plan as valediction_plan

OVERLAY_GROUPS = ("symbol", "noun", "adjective", "verb", "adverb")
POS_GROUPS = tuple(group for group in OVERLAY_GROUPS if group != "symbol")


def eligible_indices(context: TransformContext, group: str) -> list[int]:
    valediction = valediction_plan(
        context,
        context.analyzed,
        context.text,
        context.record,
        context.name_forms,
    )

    body_start = context.salutation_start + len(context.salutation)
    body_end = (
        valediction.start if valediction.start is not None else len(context.text)
    )

    found: list[int] = []

    for index, (segment, (start, end)) in enumerate(
        zip(context.segments, context.offsets)
    ):
        token = segment.token

        if token is None or token.part_of_speech_group != group:
            continue
        if not (body_start <= start < body_end):
            continue
        if index in valediction.preserve_indices:
            continue
        if should_preserve(segment, start, end, context):
            continue

        found.append(index)

    return found


def make_overlay(group: str, proportion: int):
    proportion = max(0, min(100, int(proportion)))
    css_class = "symbol-visible" if group == "symbol" else f"pos-{group}"

    def overlay(
        segments: list[TextSegment],
        context: TransformContext,
    ) -> list[TextSegment]:
        indices = eligible_indices(context, group)

        if proportion <= 0:
            return segments
        if proportion >= 100:
            chosen = set(indices)
        else:
            count = round(len(indices) * proportion / 100)
            chosen = set(random.sample(indices, count))

        updated = list(segments)
        for index in chosen:
            updated[index] = replace(updated[index], css_class=css_class)

        return updated

    return overlay


def candidate_counts(
    context: TransformContext,
    categories: Mapping[str, int],
) -> dict[str, int]:
    """Count body negative occurrences and slider-eligible category tokens."""
    valediction = valediction_plan(
        context, context.analyzed, context.text, context.record, context.name_forms
    )
    body_start = context.salutation_start + len(context.salutation)
    body_end = (
        valediction.start if valediction.start is not None else len(context.text)
    )
    counts = {
        "negative words": sum(
            body_start <= start < body_end
            for start in context.vader_lexicon_negative_starts
        )
    }
    counts.update(
        (name, len(eligible_indices(context, name)))
        for name in categories
    )
    return counts


def build_overlays(category_proportions: Mapping[str, int]):
    unknown = set(category_proportions) - set(OVERLAY_GROUPS)
    if unknown:
        raise ValueError(f"unknown overlay categories: {sorted(unknown)}")

    return [
        make_overlay(group, category_proportions[group])
        for group in OVERLAY_GROUPS
        if group in category_proportions
    ]


def output_label(proportion: int, categories: Mapping[str, int]) -> str:
    """Build the output label from blocked and overlay proportions."""
    parts = [f"blocked{max(0, min(100, int(proportion)))}"]

    for name, raw_value in categories.items():
        if name not in OVERLAY_GROUPS:
            raise ValueError(f"unknown overlay category: {name}")
        parts.append(f"{name}{max(0, min(100, int(raw_value)))}")

    return "-".join(parts)


def session_grays() -> dict[str, int]:
    start = random.randint(64, 84)
    step = random.randint(34, 42)
    levels = [start + offset * step for offset in range(len(POS_GROUPS))]
    random.shuffle(levels)
    return dict(zip(POS_GROUPS, levels))


def gray_css(gray: int) -> str:
    return f"rgb({gray}, {gray}, {gray})"


def swatch_color(group: str, grays: Mapping[str, int]) -> str:
    if group == "symbol":
        return "#ffffff"
    return gray_css(grays[group])


def overlay_css(categories: Mapping[str, int], grays: Mapping[str, int]) -> str:
    if not categories:
        return ""

    rules = [
        """.symbol-visible {
    color: #000000 !important;
    background: #ffffff !important;
}"""
    ]

    for group in categories:
        if group == "symbol":
            continue
        rules.append(
            f""".pos-{group} {{
    color: transparent !important;
    background: {gray_css(grays[group])} !important;
}}"""
        )

    return "\n" + "\n\n".join(rules) + "\n"


def inject_css(html: str, css: str) -> str:
    if not css:
        return html

    marker = "</style>"
    position = html.rfind(marker)
    if position == -1:
        raise RuntimeError("stylesheet marker not found")

    return html[:position] + css + html[position:]
