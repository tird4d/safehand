"""JSON logs, the PHI guard, and metrics."""

import io
import json
import logging
from pathlib import Path

import pytest

from agent.engine.checkpoints import CheckpointStore
from agent.engine.flow import flow_path, load_flow
from agent.engine.primitives import Primitives
from agent.engine.runner import Runner
from agent.observability import REDACTED, Metrics, setup_logging
from agent.tests.fake_kis import FakeClock, FakeKis

LETTER = "Entlassbrief\nDiagnose: Ambulant erworbene Pneumonie (J18.9).\nMit freundlichen Grüßen"
JOB = {"id": "JOB-12345678", "patient_id": "P-1042", "patient_name": "Anna Müller", "letter": LETTER}
PHI = ["Anna", "Müller", "P-1042", "Pneumonie"]


@pytest.fixture
def logs():
    """Capture the agent's real log setup in memory; restore logging afterwards."""
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    stream = io.StringIO()
    phi = setup_logging(stream)
    yield stream, phi
    root.handlers[:], _ = saved
    root.setLevel(saved[1])


def lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_every_line_is_json_with_fields(logs):
    stream, _ = logs
    logging.getLogger("x").info("step done", extra={"job_id": "JOB-1", "step_id": "save", "duration_ms": 12})
    (entry,) = lines(stream)
    assert entry["msg"] == "step done"
    assert entry["job_id"] == "JOB-1" and entry["step_id"] == "save" and entry["duration_ms"] == 12


def test_phi_filter_redacts_a_careless_log_line(logs):
    stream, phi = logs
    phi.protect(JOB)
    log = logging.getLogger("careless")
    log.info("opened %s for %s", "P-1042", "Anna Müller")  # a bug: PHI in a log call
    log.warning("read failed", extra={"error": "Diagnose: Ambulant erworbene Pneumonie (J18.9)."})
    log.info("Müller")  # even a part of the name
    out = stream.getvalue()
    for value in PHI:
        assert value not in out
    assert out.count(REDACTED) >= 3


def test_phi_filter_keeps_ui_labels(logs):
    stream, phi = logs
    phi.protect(JOB)  # the letter's first line is "Entlassbrief", which is also a label
    logging.getLogger("x").warning("timeout waiting for label 'Entlassbrief'")
    assert "'Entlassbrief'" in stream.getvalue()


def test_a_whole_job_run_logs_no_phi_and_always_the_job_id(logs, tmp_path: Path):
    stream, phi = logs
    phi.protect(JOB)
    kis, clock = FakeKis(), FakeClock()
    runner = Runner(Primitives(kis, kis, sleep=clock.sleep, clock=clock.time), CheckpointStore(tmp_path), clock.sleep)
    flow = load_flow(flow_path("mini-kis", "discharge_letter", 1))
    assert runner.run(flow, JOB).status == "done"
    assert runner.run(flow, {**JOB, "id": "JOB-87654321", "patient_id": "P-1043"}).status == "needs_review"

    entries = lines(stream)
    assert any(e.get("step_id") == "save" and e.get("result") == "ok" for e in entries)
    assert all(e["job_id"] in ("JOB-12345678", "JOB-87654321") for e in entries)
    for value in PHI:
        assert value not in stream.getvalue()
    assert REDACTED not in stream.getvalue()  # the code itself never tried to log PHI


def test_metrics_summary():
    m = Metrics()
    m.add_job("done", {"save": 100, "confirm": 50}, {"ocr": 10}, 0)
    m.add_job("needs_review", {"save": 300}, {"ocr": 4, "uia": 2}, 2)
    s = m.summary()
    assert s["jobs_by_status"] == {"done": 1, "needs_review": 1}
    assert s["success_rate"] == 0.5
    assert s["mean_step_ms"] == {"save": 200, "confirm": 50}
    assert s["locator_answers"] == {"ocr": 14, "uia": 2}
    assert s["locator_fallbacks"] == 2
