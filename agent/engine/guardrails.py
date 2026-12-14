"""Guardrails: rules the engine enforces, whatever the flow or locator says.

"The locators decide *how* to find things; the engine decides *whether*
an action is allowed."

Two kinds of rules:
- validate_flow(): checked when a flow is loaded, before anything runs.
  A flow that could write without its safety checks is rejected.
- the other functions: checked at run time, for every step.
"""

from __future__ import annotations

import re

from rapidfuzz.distance import Levenshtein

from agent.engine.errors import FlowError, NeedsReview
from agent.engine.flow import Flow, Step, job_fields
from agent.locators.base import ReadResult

# Below this, a read is "unsure" and the job goes to human review.
# The UI tree is always 1.0. M5 (OCR eval) will suggest a real value for OCR.
MIN_CONFIDENCE = 0.80

ACTIONS = {"type", "click", "verify", "verify_absent"}
CHECKS = {"verify", "verify_absent"}
# Identity data: only exact matching is allowed (Anna Müller != Anna Möller).
IDENTITY_FIELDS = {"patient_id", "patient_name"}


# ---------- load time ----------


def validate_flow(flow: Flow) -> None:
    seen: set[str] = set()
    checks_so_far: set[str] = set()
    for step in flow.steps:
        _validate_step(step, seen)
        if step.writes:
            # A writing step must depend on *every* check before it, so a new
            # check can never be forgotten in "requires".
            missing = checks_so_far - set(step.requires)
            if missing:
                raise FlowError(f"step {step.id} writes but does not require {sorted(missing)}")
        seen.add(step.id)
        if step.action in CHECKS:
            checks_so_far.add(step.id)


def _validate_step(step: Step, earlier: set[str]) -> None:
    def fail(msg: str) -> None:
        raise FlowError(f"step {step.id}: {msg}")

    if step.id in earlier:
        fail("duplicate step id")
    if step.action not in ACTIONS:
        fail(f"unknown action {step.action!r}")
    if step.action == "type" and step.value is None:
        fail("'type' needs a value")
    if step.action in CHECKS and step.expected is None:
        fail(f"'{step.action}' needs 'expected'")
    if step.action in CHECKS and step.writes:
        fail("a check cannot write")
    if step.on_fail != "needs_review":
        fail("on_fail must be 'needs_review' (the only safe choice)")
    for req in step.requires:
        if req not in earlier:
            fail(f"requires {req!r}, which is not an earlier step")
    if step.mode not in ("exact", "fuzzy"):
        fail(f"unknown mode {step.mode!r}")
    if step.mode == "fuzzy":
        if not 0 < step.min_similarity <= 1:
            fail("min_similarity must be in (0, 1]")
        if job_fields(step.expected) & IDENTITY_FIELDS:
            fail("patient identity must be checked with mode 'exact'")


# ---------- run time ----------


def check_requires(step: Step, succeeded: set[str]) -> None:
    missing = [r for r in step.requires if r not in succeeded]
    if missing:
        raise NeedsReview(f"step {step.id}: required steps did not succeed: {missing}")


def check_read(result: ReadResult | None, step_id: str) -> str:
    """A read we cannot trust is never used: no result or low confidence -> stop."""
    if result is None:
        raise NeedsReview(f"step {step_id}: could not read target")
    if result.confidence < MIN_CONFIDENCE:
        raise NeedsReview(f"step {step_id}: low confidence ({result.confidence:.2f})")
    return result.text


def normalize(text: str) -> str:
    """Whitespace is layout, not content: OCR loses empty lines and may read
    two spaces as one. Every run of whitespace becomes one space."""
    return " ".join(text.split())


def exact_match(actual: str, expected: str) -> bool:
    return normalize(actual) == normalize(expected)


def similarity(actual: str, expected: str) -> float:
    """Levenshtein similarity, 0..1. Tolerates small OCR errors (l/1, O/0)."""
    return Levenshtein.normalized_similarity(normalize(actual), normalize(expected))


def contains_token(text: str, token: str) -> bool:
    """True if token appears as a whole word: "JOB-1" must not match "JOB-12"."""
    return re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", text) is not None


def contains_near_token(text: str, token: str) -> bool:
    """True if a word differs from token by at most one character.

    For "must be absent" checks on OCR text: OCR may read JOB-1001 as
    JOB-100l. Missing an existing letter would mean saving it twice, so a
    near match counts as "maybe present" -> needs_review. Fail safe.
    """
    return any(Levenshtein.distance(word, token) <= 1 for word in re.split(r"[\s·]+", text))
