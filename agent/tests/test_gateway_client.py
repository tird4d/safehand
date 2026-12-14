"""Gateway client and lease handling, without a real gateway or KIS."""

import time
from pathlib import Path

import pytest

from agent.engine.checkpoints import CheckpointStore
from agent.engine.flow import flow_path, load_flow
from agent.engine.primitives import Primitives
from agent.engine.runner import Runner
from agent.gateway_client import GatewayClient, Heartbeat, LeaseLost
from agent.tests.fake_kis import FakeClock, FakeKis


class FakeResponse:
    def __init__(self, status: int, body: dict | None = None) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> dict:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    """Records requests and answers by URL ending: {"/claim": response, ...}."""

    def __init__(self, answers: dict[str, FakeResponse]) -> None:
        self.headers: dict[str, str] = {}
        self.answers = answers
        self.calls: list[tuple[str, dict | None]] = []

    def post(self, url: str, json=None, timeout=None) -> FakeResponse:
        self.calls.append((url, json))
        return next(resp for suffix, resp in self.answers.items() if url.endswith(suffix))


def client(answers: dict[str, FakeResponse]) -> GatewayClient:
    return GatewayClient("http://gw/", "tok", "pc-1", session=FakeSession(answers))


def test_claim_sends_token_and_device():
    c = client({"/claim": FakeResponse(200, {"id": "JOB-1"})})
    assert c.claim() == {"id": "JOB-1"}
    assert c.session.headers["Authorization"] == "Bearer tok"
    assert c.session.calls == [("http://gw/agent/jobs/claim", {"device_id": "pc-1"})]


def test_claim_no_work():
    assert client({"/claim": FakeResponse(204)}).claim() is None


def test_conflict_means_lease_lost():
    c = client({"/heartbeat": FakeResponse(409), "/result": FakeResponse(409)})
    with pytest.raises(LeaseLost):
        c.heartbeat("JOB-1")
    with pytest.raises(LeaseLost):
        c.report("JOB-1", "done", "")


def test_heartbeat_thread_notices_lost_lease():
    c = client({"/heartbeat": FakeResponse(409)})
    with Heartbeat(c, "JOB-1", every_s=0.01) as hb:
        deadline = time.monotonic() + 2
        while not hb.lost and time.monotonic() < deadline:
            time.sleep(0.01)
    assert hb.lost


def test_runner_stops_before_saving_when_lease_is_lost(tmp_path: Path):
    kis, clock = FakeKis(), FakeClock()
    steps_allowed = iter([True] * 6 + [False])  # lease lost just before "save"
    runner = Runner(Primitives(kis, kis, sleep=clock.sleep, clock=clock.time), CheckpointStore(tmp_path),
                    clock.sleep, may_continue=lambda: next(steps_allowed))
    job = {"id": "JOB-1", "patient_id": "P-1042", "patient_name": "Anna Müller", "letter": "Brief"}
    result = runner.run(load_flow(flow_path("mini-kis", "discharge_letter", 1)), job)
    assert result.status == "needs_review"
    assert result.step_id == "save"
    assert "Speichern" not in kis.clicks
    assert kis.saved == []
