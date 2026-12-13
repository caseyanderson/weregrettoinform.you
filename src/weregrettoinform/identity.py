"""Load local identity data used only for structural detection."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast


def _name_forms(name: Mapping[str, str]) -> set[str]:
    first = name.get("first", "")
    middle = name.get("middle", "")
    last = name.get("last", "")
    variant = name.get("variant", "")

    forms = {
        " ".join(part for part in (first, middle, last) if part),
        " ".join(part for part in (first, last) if part),
        first,
        last,
    }

    if variant:
        forms.add(" ".join(part for part in (variant, last) if part))
        forms.add(variant)

    return forms - {""}


def load_name_forms(path: Path) -> set[str]:
    identity = json.loads(path.read_text(encoding="utf-8"))
    return _name_forms(identity["name"])


def load_guest_name_forms(path: Path, guest_id: str) -> set[str]:
    registry = json.loads(path.read_text(encoding="utf-8"))
    guests = registry.get("guests") if isinstance(registry, dict) else None
    if not isinstance(guests, dict):
        raise TypeError("Guest registry must contain a guests object")

    profile = guests.get(guest_id)
    if not isinstance(profile, dict):
        raise TypeError(f"Guest {guest_id!r} must be an object")

    name = profile.get("name")
    if not isinstance(name, dict):
        raise TypeError(f"Guest {guest_id!r} requires a name object")

    typed_name = cast(dict[str, str], name)
    if not typed_name.get("first") or not typed_name.get("last"):
        raise ValueError(f"Guest {guest_id!r} requires name.first and name.last")

    return _name_forms(typed_name)
