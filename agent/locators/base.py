"""Locator interface: how the agent finds things on the screen.

A locator only answers "where is it?" and "what does it say?". It never
clicks or types, and it never decides whether an action is allowed:
that is the engine's job (see agent/engine/guardrails.py).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

TARGET_KINDS = ("label", "text", "list")
FIELD_POSITIONS = ("right", "below")


@dataclass(frozen=True)
class Target:
    """What to look for, as written in the flow YAML.

    kind "label": the input field that belongs to a label, e.g. "Patient-ID"
    kind "text":  visible text, e.g. a button "Öffnen" or a status "Gespeichert"
    kind "list":  a list, read as all its rows, e.g. "Gespeicherte Briefe"

    field: where the field is, seen from its label ("right" or "below").
    Only pixel-based locators need it; the UI tree knows which field is which.
    """

    kind: str
    value: str
    field: str = "right"


@dataclass(frozen=True)
class Match:
    x: int  # click point, in physical screen pixels
    y: int
    confidence: float  # 0..1; the UI tree is always sure (1.0), OCR is not


@dataclass(frozen=True)
class ReadResult:
    text: str
    confidence: float


class Locator(Protocol):
    name: str

    def focus(self) -> None:
        """Bring the KIS window to the front, so clicks land on it."""
        ...

    def find(self, target: Target) -> Match | None: ...

    def read(self, target: Target) -> ReadResult | None: ...

    def popup_texts(self) -> list[str] | None:
        """Texts of an open popup dialog, or None if no popup is open."""
        ...
