"""Primitives: the small actions a flow step is made of.

Each primitive asks a Locator *where* something is, then acts with the
input driver. It never knows how the element was found (UI tree or OCR).
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Protocol

from agent.engine import guardrails
from agent.engine.errors import NeedsReview, TransientError
from agent.engine.flow import KnownPopup
from agent.locators.base import Locator, Match, ReadResult, Target

log = logging.getLogger(__name__)


class Driver(Protocol):
    def click(self, x: int, y: int) -> None: ...
    def replace_text(self, text: str) -> None: ...


class Primitives:
    def __init__(
        self,
        locator: Locator,
        driver: Driver,
        find_timeout_s: float = 5.0,
        poll_s: float = 0.3,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.locator = locator
        self.driver = driver
        self.find_timeout_s = find_timeout_s
        self.poll_s = poll_s
        self._sleep = sleep  # injectable, so tests run without real waiting
        self._clock = clock

    # ---------- waiting ----------

    def wait_until(self, condition: Callable[[], object], timeout_s: float, what: str):
        """Poll until condition() returns something truthy, and return it.

        UIA and the KIS are asynchronous: right after a click the screen may
        still show the *old* state, so we look again until it changes.
        """
        deadline = self._clock() + timeout_s
        while True:
            result = condition()
            if result:
                return result
            if self._clock() >= deadline:
                raise TransientError(f"timeout after {timeout_s:g}s waiting for {what}")
            self._sleep(self.poll_s)

    def wait_for_text(self, text: str, timeout_s: float) -> None:
        # The message says "text", not the text itself: it may contain a patient ID.
        self.wait_until(lambda: self._sure_find(Target("text", text)), timeout_s, "text")

    # ---------- find / act ----------

    def _sure_find(self, target: Target) -> Match | None:
        # A low-confidence match counts as "not found yet": never click, or
        # believe a status text, that we are not sure about.
        m = self.locator.find(target)
        return m if m and m.confidence >= guardrails.MIN_CONFIDENCE else None

    def find(self, target: Target) -> Match:
        return self.wait_until(lambda: self._sure_find(target), self.find_timeout_s, self._describe(target))

    @staticmethod
    def _describe(target: Target) -> str:
        # A "text" target can contain a patient ID: name only its kind.
        return "text" if target.kind == "text" else f"{target.kind} {target.value!r}"

    def click(self, target: Target) -> None:
        m = self.find(target)
        self.driver.click(m.x, m.y)

    def type(self, target: Target, text: str) -> None:
        m = self.find(target)
        self.driver.click(m.x, m.y)  # focus the field
        self.driver.replace_text(text)

    def read(self, target: Target) -> ReadResult | None:
        try:
            return self.wait_until(lambda: self.locator.read(target), self.find_timeout_s, self._describe(target))
        except TransientError:
            return None  # guardrails.check_read() turns this into needs_review

    # ---------- checks: never retried, a failure always means needs_review ----------

    def verify(self, step_id: str, target: Target, expected: str, mode: str, min_similarity: float) -> None:
        actual = guardrails.check_read(self.read(target), step_id)
        if mode == "exact":
            if not guardrails.exact_match(actual, expected):
                raise NeedsReview(f"step {step_id}: exact verify failed")
        else:
            score = guardrails.similarity(actual, expected)
            if score < min_similarity:
                raise NeedsReview(f"step {step_id}: similarity {score:.3f} < {min_similarity}")

    def verify_absent(self, step_id: str, target: Target, token: str) -> None:
        result = self.read(target)
        text = guardrails.check_read(result, step_id)
        if guardrails.contains_token(text, token):
            raise NeedsReview(f"step {step_id}: found on screen, must be absent")
        # A read that is not 100% sure (OCR) may have changed one character.
        if result.confidence < 1.0 and guardrails.contains_near_token(text, token):
            raise NeedsReview(f"step {step_id}: near match on screen, maybe present")

    # ---------- popups ----------

    def handle_popup(self, known: tuple[KnownPopup, ...], grace_s: float = 0.0) -> None:
        """Dismiss a known popup; stop on an unknown one.

        grace_s: how long to watch for a popup that may still be appearing
        (right after the KIS finished an action).
        """
        texts = self.locator.popup_texts()
        deadline = self._clock() + grace_s
        while texts is None and self._clock() < deadline:
            self._sleep(self.poll_s)
            texts = self.locator.popup_texts()
        if texts is None:
            return
        # "in t", not "== t": OCR may add an icon glyph, e.g. "© Neue Laborwerte verfügbar."
        popup = next((p for p in known if any(p.text in t for t in texts)), None)
        if popup is None:
            # Do not log the popup text: it could contain patient data.
            raise NeedsReview("unknown popup on screen")
        log.info("known popup, clicking %r", popup.button)
        self.click(Target("text", popup.button))
        try:
            self.wait_until(lambda: self.locator.popup_texts() is None, 5.0, "popup to close")
        except TransientError:
            raise NeedsReview("known popup did not close") from None
