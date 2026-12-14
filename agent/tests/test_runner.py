from pathlib import Path

import pytest

from agent.engine.checkpoints import CheckpointStore
from agent.engine.flow import flow_path, load_flow
from agent.engine.primitives import Primitives
from agent.engine.runner import Runner
from agent.tests.fake_kis import FakeClock, FakeKis

FLOW = load_flow(flow_path("mini-kis", "discharge_letter", 1))
LETTER = "Entlassbrief\nDiagnose: Pneumonie.\nMit freundlichen Grüßen"


def make_job(**changes) -> dict:
    job = {"id": "JOB-1", "patient_id": "P-1042", "patient_name": "Anna Müller", "letter": LETTER}
    job.update(changes)
    return job


@pytest.fixture
def kis() -> FakeKis:
    return FakeKis()


@pytest.fixture
def runner(kis: FakeKis, tmp_path: Path) -> Runner:
    clock = FakeClock()
    prims = Primitives(kis, kis, sleep=clock.sleep, clock=clock.time)
    return Runner(prims, CheckpointStore(tmp_path), sleep=clock.sleep)


def test_happy_path_saves_letter_with_job_id(kis, runner):
    result = runner.run(FLOW, make_job())
    assert result.status == "done"
    assert kis.saved == [("P-1042", LETTER, "JOB-1")]


def test_wrong_patient_name_writes_nothing(kis, runner):
    # P-1043 is Anna Möller; the job says Anna Müller.
    result = runner.run(FLOW, make_job(patient_id="P-1043"))
    assert result.status == "needs_review"
    assert result.step_id == "check_identity"
    assert kis.values["Entlassbrief"] == ""
    assert "Speichern" not in kis.clicks
    assert kis.saved == []


def test_letter_already_saved_is_not_saved_again(kis, runner):
    kis.saved.append(("P-1042", "old letter", "JOB-1"))
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert result.step_id == "check_not_already_saved"
    assert len(kis.saved) == 1


def test_other_job_id_with_same_prefix_does_not_block(kis, runner):
    kis.saved.append(("P-1042", "old letter", "JOB-12"))
    assert runner.run(FLOW, make_job()).status == "done"


def test_ocr_near_match_counts_as_maybe_saved(kis, runner):
    # OCR (confidence < 1) may have read JOB-1 as JOB-l: do not risk a duplicate.
    kis.read_confidence = 0.95
    kis.saved.append(("P-1042", "old letter", "JOB-l"))
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert result.step_id == "check_not_already_saved"
    assert len(kis.saved) == 1


def test_known_popup_is_dismissed(kis, runner):
    kis.popup = "Sitzung läuft in 5 Minuten ab."
    assert runner.run(FLOW, make_job()).status == "done"
    assert kis.popup is None


def test_unknown_popup_stops_before_anything(kis, runner):
    kis.popup = "Datenbank nicht erreichbar."
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert kis.clicks == []


def test_failed_save_is_not_retried(kis, runner):
    kis.save_fails = True
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert result.step_id == "save"
    assert kis.clicks.count("Speichern") == 1  # never clicked twice


def test_low_confidence_read_goes_to_review(kis, runner):
    kis.read_confidence = 0.5
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert result.step_id == "check_identity"
    assert kis.saved == []


def test_unknown_patient_id_retries_then_gives_up(kis, runner):
    result = runner.run(FLOW, make_job(patient_id="P-9999"))
    assert result.status == "needs_review"
    assert result.step_id == "click_open"
    assert kis.clicks.count("Öffnen") == 3  # opening is safe to repeat


def test_missing_job_field_fails(kis, runner):
    job = make_job()
    del job["letter"]
    result = runner.run(FLOW, job)
    assert result.status == "failed"
    assert kis.saved == []


def test_checkpoint_after_each_step_and_removed_at_end(kis, tmp_path):
    clock = FakeClock()
    store = CheckpointStore(tmp_path)
    seen = []
    original_save = store.save
    store.save = lambda job_id, done: (seen.append(list(done)), original_save(job_id, done))
    Runner(Primitives(kis, kis, sleep=clock.sleep, clock=clock.time), store, clock.sleep).run(FLOW, make_job())
    assert seen[-1] == [s.id for s in FLOW.steps]
    assert len(seen) == len(FLOW.steps)
    assert store.load("JOB-1") is None


def test_finished_checkpoint_does_not_touch_kis(kis, runner, tmp_path):
    CheckpointStore(tmp_path).save("JOB-1", [s.id for s in FLOW.steps])
    assert runner.run(FLOW, make_job()).status == "done"
    assert kis.clicks == []


def test_resume_after_crash_during_save_rechecks_kis(kis, runner, tmp_path):
    # Crash right after the save click: the letter is in the KIS, the
    # checkpoint only says the steps before "save" succeeded.
    CheckpointStore(tmp_path).save("JOB-1", ["open_patient", "click_open", "check_identity"])
    kis.saved.append(("P-1042", LETTER, "JOB-1"))
    result = runner.run(FLOW, make_job())
    assert result.status == "needs_review"
    assert result.step_id == "check_not_already_saved"
    assert len(kis.saved) == 1
