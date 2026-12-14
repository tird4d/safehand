"""Observability for the agent: JSON logs, a PHI guard, and simple metrics.

Rule: never log PHI (patient names, IDs, letter text, screenshots). The code
is written to log only job IDs, step IDs and labels. The PhiFilter below is
the last line of defence: it catches the mistakes the code might still make.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from contextvars import ContextVar
from statistics import mean

# The job being worked on. Every log line carries it: it is the correlation
# ID that links agent logs to the gateway's logs for the same job.
current_job: ContextVar[str | None] = ContextVar("current_job", default=None)

# Structured fields a log call can pass with extra={...}.
FIELDS = ("step_id", "locator", "attempt", "duration_ms", "result", "reason", "error", "metrics")


class JsonFormatter(logging.Formatter):
    """One JSON object per log line."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "job_id": getattr(record, "job_id", None) or current_job.get(),
        }
        for field in FIELDS:
            if hasattr(record, field):
                entry[field] = getattr(record, field)
        if record.exc_info:
            # Only the exception type: its message could contain screen text.
            entry["error"] = record.exc_info[0].__name__
        return json.dumps(entry, ensure_ascii=False)


REDACTED = "[PHI REDACTED]"
MIN_LETTER_LINE = 15  # shorter letter lines ("Entlassbrief") are also UI labels


class PhiFilter(logging.Filter):
    """Removes the current job's patient data from every log line.

    protect(job) before a job runs, forget() afterwards.
    """

    def __init__(self) -> None:
        super().__init__()
        self._values: list[str] = []

    def protect(self, job: dict) -> None:
        values = {str(job.get("patient_id", "")), str(job.get("patient_name", "")), str(job.get("letter", ""))}
        values |= {part for part in str(job.get("patient_name", "")).split() if len(part) >= 3}
        values |= {line.strip() for line in str(job.get("letter", "")).splitlines()
                   if len(line.strip()) >= MIN_LETTER_LINE}
        # Longest first, so the whole letter is replaced before its lines.
        self._values = sorted((v for v in values if v), key=len, reverse=True)

    def forget(self) -> None:
        self._values = []

    def _clean(self, text: str) -> str:
        for value in self._values:
            text = text.replace(value, REDACTED)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._values:
            return True
        message = record.getMessage()
        cleaned = self._clean(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        for field in FIELDS:
            value = getattr(record, field, None)
            if isinstance(value, str):
                setattr(record, field, self._clean(value))
        return True  # never drop a line: a redacted line is still useful


def setup_logging(stream=None) -> PhiFilter:
    """JSON logs on stderr (or the given stream), guarded by the PHI filter."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    phi = PhiFilter()
    handler.addFilter(phi)  # on the handler: it sees lines from every logger
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    return phi


class Metrics:
    """Simple counters for the agent's run: printed as one JSON log line."""

    def __init__(self) -> None:
        self.jobs_by_status: Counter[str] = Counter()
        self.step_ms: dict[str, list[int]] = {}
        self.locator_answers: Counter[str] = Counter()
        self.fallbacks = 0

    def add_job(self, status: str, step_ms: dict[str, int], locator_answers: Counter, fallbacks: int) -> None:
        self.jobs_by_status[status] += 1
        for step, ms in step_ms.items():
            self.step_ms.setdefault(step, []).append(ms)
        self.locator_answers.update(locator_answers)
        self.fallbacks += fallbacks

    def summary(self) -> dict:
        total = sum(self.jobs_by_status.values())
        return {
            "jobs_by_status": dict(self.jobs_by_status),
            "success_rate": round(self.jobs_by_status["done"] / total, 3) if total else None,
            "mean_step_ms": {step: round(mean(ms)) for step, ms in self.step_ms.items()},
            "locator_answers": dict(self.locator_answers),
            "locator_fallbacks": self.fallbacks,
        }
