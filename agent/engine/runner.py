"""Runner: executes a flow for one job, step by step.

Outcome of a job:
  done          every step succeeded
  needs_review  the engine was unsure or something looked unsafe: a human decides
  failed        the flow or job itself is broken (a config bug)
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from agent.engine import guardrails
from agent.engine.checkpoints import CheckpointStore
from agent.engine.errors import FlowError, NeedsReview, TransientError
from agent.engine.flow import Flow, Step, render
from agent.engine.primitives import Primitives

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BACKOFF_S = 1.0  # wait 1 s, then 2 s between attempts
POPUP_GRACE_S = 1.0  # a popup can appear just after the KIS finished an action


@dataclass(frozen=True)
class JobResult:
    status: str  # done | needs_review | failed
    reason: str = ""
    step_id: str | None = None


class Runner:
    def __init__(
        self,
        prims: Primitives,
        checkpoints: CheckpointStore,
        sleep: Callable[[float], None] = time.sleep,
        may_continue: Callable[[], bool] = lambda: True,
    ) -> None:
        self.prims = prims
        self.checkpoints = checkpoints
        self._sleep = sleep
        # Asked before every step. False when the gateway took the job back
        # (lease lost): another agent may run it, so we must not go on,
        # least of all to the save step.
        self._may_continue = may_continue

    def run(self, flow: Flow, job: dict) -> JobResult:
        job_id = job["id"]
        all_steps = [s.id for s in flow.steps]

        previous = self.checkpoints.load(job_id)
        if previous == all_steps:
            # Crashed after the last step but before reporting: the work is done.
            # Do not touch the KIS again.
            log.info("job=%s all steps done in an earlier run", job_id)
            self.checkpoints.delete(job_id)
            return JobResult("done", "completed in an earlier run")
        if previous is not None:
            # After a crash the screen state is unknown, so we never jump into
            # the middle of a flow. We start again from step 1: opening the
            # patient and the checks are safe to repeat, and
            # check_not_already_saved looks at the *real* KIS before any write.
            log.info("job=%s resuming after crash, earlier run completed %s", job_id, previous)

        result = self._run_steps(flow, job)
        log.info("job=%s result=%s step=%s reason=%s", job_id, result.status, result.step_id, result.reason)
        self.checkpoints.delete(job_id)
        return result

    def _run_steps(self, flow: Flow, job: dict) -> JobResult:
        succeeded: list[str] = []
        for step in flow.steps:
            if not self._may_continue():
                return JobResult("needs_review", "lease lost: stopped before this step", step.id)
            try:
                guardrails.check_requires(step, set(succeeded))
                self._run_with_retry(flow, step, job)
            except NeedsReview as e:
                return JobResult("needs_review", str(e), step.id)
            except TransientError as e:
                if step.writes:
                    reason = f"write not confirmed, not retried (could save twice): {e}"
                else:
                    reason = f"gave up after {MAX_ATTEMPTS} attempts: {e}"
                return JobResult("needs_review", reason, step.id)
            except FlowError as e:
                return JobResult("failed", str(e), step.id)
            except Exception as e:
                # Unknown error = unknown state: stop safely. Report only the
                # type: the message could contain screen text (PHI).
                return JobResult("needs_review", f"unexpected error: {type(e).__name__}", step.id)
            succeeded.append(step.id)
            self.checkpoints.save(job["id"], succeeded)
        return JobResult("done")

    def _run_with_retry(self, flow: Flow, step: Step, job: dict) -> None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                self.prims.handle_popup(flow.known_popups)
                started = time.monotonic()
                self._run_step(flow, step, job)
                ms = int((time.monotonic() - started) * 1000)
                log.info("job=%s step=%s result=ok attempt=%d duration_ms=%d", job["id"], step.id, attempt, ms)
                return
            except TransientError as e:
                # A step that writes is never repeated blindly: if the first
                # click did save, a second one would save the letter twice.
                if step.writes or attempt == MAX_ATTEMPTS:
                    raise
                log.warning("job=%s step=%s attempt=%d transient: %s", job["id"], step.id, attempt, e)
                self._sleep(BACKOFF_S * attempt)

    def _run_step(self, flow: Flow, step: Step, job: dict) -> None:
        p = self.prims
        if step.action == "type":
            p.type(step.target, render(step.value, job))
        elif step.action == "click":
            p.click(step.target)
        elif step.action == "verify":
            p.verify(step.id, step.target, render(step.expected, job), step.mode, step.min_similarity)
        elif step.action == "verify_absent":
            p.verify_absent(step.id, step.target, render(step.expected, job))
        if step.wait_after:
            p.wait_for_text(render(step.wait_after.text, job), step.wait_after.timeout_s)
            p.handle_popup(flow.known_popups, grace_s=POPUP_GRACE_S)
