"""Visibility rules shared by all text transformations."""

from __future__ import annotations

from weregrettoinform.generator import TextSegment
from weregrettoinform.structure import name_spans
from weregrettoinform.transformations.context import TransformContext


def is_salutation_segment(
    context: TransformContext,
    start: int,
    end: int,
) -> bool:
    if not context.salutation:
        return False

    spans = name_spans(context.salutation, context.name_forms)
    offset = context.salutation_start

    return (
        offset <= start
        and end <= offset + len(context.salutation)
        and not any(
            offset + span_start <= start and end <= offset + span_end
            for span_start, span_end in spans
        )
    )


def is_negative_segment(
    segment: TextSegment,
    context: TransformContext,
) -> bool:
    return (
        segment.token is not None
        and segment.token.start in context.vader_lexicon_negative_starts
    )


def should_preserve(
    segment: TextSegment,
    start: int,
    end: int,
    context: TransformContext,
) -> bool:
    return is_salutation_segment(context, start, end) or is_negative_segment(
        segment, context
    )
