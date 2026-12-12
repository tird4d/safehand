from pathlib import Path

import pytest

from agent.engine.errors import FlowError
from agent.engine.flow import flow_path, load_flow, render
from agent.engine.guardrails import contains_token, exact_match, similarity

GOOD_HEADER = "flow: f\nkis: k\nversion: 1\nsteps:\n"


def write_flow(tmp_path: Path, steps: str) -> Path:
    path = tmp_path / "flow.yaml"
    path.write_text(GOOD_HEADER + steps, encoding="utf-8")
    return path


def test_real_flow_loads():
    flow = load_flow(flow_path("mini-kis", "discharge_letter", 1))
    assert flow.steps[0].id == "open_patient"
    assert [s.id for s in flow.steps if s.writes] == ["save"]


def test_render_fills_job_fields():
    assert render("Patient {{job.patient_id}} geöffnet", {"patient_id": "P-1"}) == "Patient P-1 geöffnet"


def test_render_missing_field_is_an_error():
    with pytest.raises(FlowError):
        render("{{job.nope}}", {})


def test_fuzzy_identity_check_is_rejected(tmp_path):
    path = write_flow(tmp_path, """
  - id: check
    action: verify
    target: { label: Name }
    expected: "{{job.patient_name}}"
    mode: fuzzy
    min_similarity: 0.9
""")
    with pytest.raises(FlowError, match="exact"):
        load_flow(path)


def test_write_must_require_every_earlier_check(tmp_path):
    path = write_flow(tmp_path, """
  - id: check
    action: verify
    target: { label: Name }
    expected: x
  - id: save
    action: click
    target: { text: Speichern }
    writes: true
""")
    with pytest.raises(FlowError, match="does not require"):
        load_flow(path)


def test_requires_must_name_an_earlier_step(tmp_path):
    path = write_flow(tmp_path, """
  - id: a
    action: click
    target: { text: X }
    requires: [later]
""")
    with pytest.raises(FlowError, match="not an earlier step"):
        load_flow(path)


def test_on_fail_continue_is_rejected(tmp_path):
    path = write_flow(tmp_path, """
  - id: a
    action: verify
    target: { label: Name }
    expected: x
    on_fail: continue
""")
    with pytest.raises(FlowError, match="on_fail"):
        load_flow(path)


def test_exact_match_ignores_line_endings_only():
    assert exact_match("Anna Müller\r\n", "Anna Müller")
    assert not exact_match("Anna Möller", "Anna Müller")


def test_similarity_tolerates_small_ocr_errors():
    text = "Amoxicillin 1000 mg 1-0-1 für 3 weitere Tage."
    assert similarity(text.replace("l", "1", 1), text) > 0.95
    assert similarity("ganz anderer Text", text) < 0.5


def test_contains_token_matches_whole_ids_only():
    assert contains_token("11.12.2026 · JOB-1 · Text", "JOB-1")
    assert not contains_token("11.12.2026 · JOB-12 · Text", "JOB-1")
    assert not contains_token("11.12.2026 · XJOB-1 · Text", "JOB-1")
