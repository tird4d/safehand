"""Talks to the Go gateway: claim a job, send heartbeats, report the result.

The agent always calls out (pull). Hospital PCs sit behind firewalls: the
gateway could not reach them, but they can reach the gateway over HTTPS.
"""

from __future__ import annotations

import logging
import threading

import requests

log = logging.getLogger(__name__)


class LeaseLost(Exception):
    """The gateway no longer gives us this job (lease expired or taken over)."""


class GatewayClient:
    def __init__(self, base_url: str, token: str, device: str, timeout_s: float = 10,
                 session: requests.Session | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.device = device
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def _post(self, path: str, body: dict | None = None) -> requests.Response:
        return self.session.post(f"{self.base_url}{path}", json=body, timeout=self.timeout_s)

    def claim(self) -> dict | None:
        """The next job for this device, or None if there is no work."""
        resp = self._post("/agent/jobs/claim", {"device_id": self.device})
        if resp.status_code == 204:
            return None
        resp.raise_for_status()
        return resp.json()

    def heartbeat(self, job_id: str) -> None:
        resp = self._post(f"/agent/jobs/{job_id}/heartbeat")
        if resp.status_code == 409:
            raise LeaseLost(job_id)
        resp.raise_for_status()

    def report(self, job_id: str, status: str, reason: str) -> None:
        # The reason is built by the engine from step IDs only: no PHI.
        resp = self._post(f"/agent/jobs/{job_id}/result", {"status": status, "reason": reason})
        if resp.status_code == 409:
            raise LeaseLost(job_id)
        resp.raise_for_status()


class Heartbeat:
    """Sends heartbeats in a background thread while a job runs.

    Use as: with Heartbeat(client, job_id, every_s) as hb: ... hb.lost
    """

    def __init__(self, client: GatewayClient, job_id: str, every_s: float = 60) -> None:
        self.client = client
        self.job_id = job_id
        self.every_s = every_s
        self.lost = False  # read by the runner before every step
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        # This thread has its own log context, so job_id is passed explicitly.
        # Event.wait returns True when stopped, False after every_s seconds.
        while not self._stop.wait(self.every_s):
            try:
                self.client.heartbeat(self.job_id)
            except LeaseLost:
                log.warning("lease lost: stopping before the next step", extra={"job_id": self.job_id})
                self.lost = True
                return
            except requests.RequestException as e:
                # One missed heartbeat is fine: the lease is much longer.
                log.warning("heartbeat failed", extra={"job_id": self.job_id, "error": type(e).__name__})
