"""Locator chain: ask locators in order, use the first one that answers.

Default order for this demo: OCR first (the target scenario is Citrix,
pixels only), then the UI tree as a fallback. Every fallback is counted, so
a run that "works" only thanks to the UI tree is visible in the logs.
"""

from __future__ import annotations

import logging
from collections import Counter

from agent.locators.base import Locator, Match, ReadResult, Target

log = logging.getLogger(__name__)


class LocatorChain:
    def __init__(self, locators: list[Locator]) -> None:
        self.locators = locators
        self.name = "+".join(loc.name for loc in locators)
        self.used: Counter[str] = Counter()  # which locator answered, how often
        self.fallbacks = 0  # answers that did not come from the first locator
        self.last_used: str | None = None

    def focus(self) -> None:
        self.locators[0].focus()

    def _ask(self, method: str, *args):
        for i, loc in enumerate(self.locators):
            answer = getattr(loc, method)(*args)
            if answer is not None:
                self.used[loc.name] += 1
                self.last_used = loc.name
                if i > 0:
                    self.fallbacks += 1
                    log.info("locator fallback: %s answered %s (%s)", loc.name, method, _describe(args))
                return answer
        return None

    def find(self, target: Target) -> Match | None:
        return self._ask("find", target)

    def read(self, target: Target) -> ReadResult | None:
        return self._ask("read", target)

    def popup_texts(self) -> list[str] | None:
        return self._ask("popup_texts")


def _describe(args: tuple) -> str:
    if not args:
        return "-"
    target: Target = args[0]
    # A "text" target can contain a patient ID: log only its kind.
    return target.kind if target.kind == "text" else f"{target.kind} {target.value!r}"
