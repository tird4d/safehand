"""Vision locator: stub only (future work).

The idea: when OCR and the UI tree both fail (unusual layout, icons
without text), send the screenshot to a vision model and ask "where is the
Speichern button?". Not built here, because screenshots contain PHI: it
needs an EU-hosted or on-device model, masking, and a review of what the
model may see. It would be the *last* fallback, and its answers would still
pass through the same engine guardrails.
"""

from __future__ import annotations

from agent.locators.base import Match, ReadResult, Target


class VisionLocator:
    name = "vision"

    def focus(self) -> None:
        raise NotImplementedError("vision locator is future work")

    def find(self, target: Target) -> Match | None:
        raise NotImplementedError("vision locator is future work")

    def read(self, target: Target) -> ReadResult | None:
        raise NotImplementedError("vision locator is future work")

    def popup_texts(self) -> list[str] | None:
        raise NotImplementedError("vision locator is future work")
