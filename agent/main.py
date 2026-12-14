"""The desktop agent.

Two ways to run it:

  One job from a file (for testing):
    python -m agent.main --job agent/examples/job_ok.json --new-id

  Pull loop against the gateway (the real setup):
    $env:AGENT_TOKEN = "agent-dev"
    python -m agent.main --gateway http://localhost:8080 --device pc-1

The pull loop: claim a job -> run its flow (with heartbeats) -> report.
"""

from __future__ import annotations

import ctypes

# Make this process DPI-aware BEFORE pywinauto touches the screen, so UIA
# rectangles and mouse coordinates are both physical pixels.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
except (AttributeError, OSError):
    pass

import argparse  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from dataclasses import asdict  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Callable  # noqa: E402

import requests  # noqa: E402

from agent.engine.checkpoints import CheckpointStore  # noqa: E402
from agent.engine.errors import FlowError  # noqa: E402
from agent.engine.flow import flow_path, load_flow  # noqa: E402
from agent.engine.input_driver import InputDriver  # noqa: E402
from agent.engine.primitives import Primitives  # noqa: E402
from agent.engine.runner import JobResult, Runner  # noqa: E402
from agent.gateway_client import GatewayClient, Heartbeat, LeaseLost  # noqa: E402
from agent.locators.chain import LocatorChain  # noqa: E402
from agent.locators.ocr import OcrLocator  # noqa: E402
from agent.locators.uia import UiaLocator  # noqa: E402

STATE_DIR = Path(__file__).resolve().parent / "state" / "checkpoints"
log = logging.getLogger("agent")


def make_locator(kind: str, window: str, jpeg_quality: int | None) -> LocatorChain:
    """--locator ocr | uia | chain (= OCR first, UI tree as fallback)."""
    if kind == "ocr":
        locators = [OcrLocator(window, jpeg_quality)]
    elif kind == "uia":
        locators = [UiaLocator(window)]
    else:
        locators = [OcrLocator(window, jpeg_quality), UiaLocator(window)]
    return LocatorChain(locators)


def run_job(job: dict, args: argparse.Namespace, may_continue: Callable[[], bool] = lambda: True) -> JobResult:
    """Load the flow for this job and run it against the KIS on this PC."""
    try:
        flow = load_flow(flow_path(job["target_kis"], job["job_type"], args.flow_version))
    except (FlowError, KeyError) as e:
        return JobResult("failed", f"no valid flow: {e}")
    if job.get("resume_needs_state_check"):
        # Nothing special to do: the runner always starts at step 1 and
        # checks the real KIS state before any write. Logged for the audit.
        log.info("job=%s earlier run may have stopped half-way: state check first", job["id"])
    locator = make_locator(args.locator, args.window, args.jpeg_quality)
    prims = Primitives(locator, InputDriver(focus_window=locator.focus))
    result = Runner(prims, CheckpointStore(STATE_DIR), may_continue=may_continue).run(flow, job)
    log.info("job=%s locator answers: %s", job["id"], dict(locator.used))
    return result


# ---------- mode 1: one job from a file ----------


def run_file(args: argparse.Namespace) -> int:
    job = json.loads(args.job.read_text(encoding="utf-8"))
    if args.job_id:
        job["id"] = args.job_id
    if args.new_id:
        # Random, not sequential: JOB-1001 and JOB-1002 differ by one
        # character, which the OCR near-match check treats as "maybe the same".
        # Digits only: OCR confuses letters with digits (S/5, B/8, O/0).
        job["id"] = f"JOB-{secrets.randbelow(10**8):08d}"
    result = run_job(job, args)
    print(json.dumps({**asdict(result), "job_id": job["id"]}))
    return 0 if result.status == "done" else 1


# ---------- mode 2: pull loop against the gateway ----------


def run_gateway(args: argparse.Namespace) -> int:
    token = os.environ.get("AGENT_TOKEN", "")
    if not token:
        log.error("set AGENT_TOKEN to this device's gateway token")
        return 2
    client = GatewayClient(args.gateway, token, args.device)
    log.info("agent for device %s, pulling from %s", args.device, args.gateway)
    while True:
        try:
            job = client.claim()
        except requests.RequestException as e:
            log.warning("gateway unreachable (%s), trying again in %ss", type(e).__name__, args.poll_s)
            time.sleep(args.poll_s)
            continue
        if job is None:
            if args.once:
                log.info("no work")
                return 0
            time.sleep(args.poll_s)
            continue

        log.info("job=%s claimed, attempt %s", job["id"], job.get("attempts"))
        with Heartbeat(client, job["id"], args.heartbeat_s) as hb:
            result = run_job(job, args, may_continue=lambda: not hb.lost)
        report(client, job["id"], result)
        if args.once:
            return 0 if result.status == "done" else 1


def report(client: GatewayClient, job_id: str, result: JobResult) -> None:
    reason = f"{result.step_id}: {result.reason}" if result.step_id else result.reason
    for attempt in range(1, 4):
        try:
            client.report(job_id, result.status, reason)
            log.info("job=%s reported %s", job_id, result.status)
            return
        except LeaseLost:
            # The gateway gave the job to someone else. Our result is not
            # accepted; the next run starts with a state check.
            log.warning("job=%s result not accepted: lease lost", job_id)
            return
        except requests.RequestException as e:
            log.warning("job=%s report failed (%s), attempt %d", job_id, type(e).__name__, attempt)
            time.sleep(2 * attempt)
    # Could not report: the lease will expire and the job goes back to
    # pending with a state check, so nothing is done twice.
    log.error("job=%s result could not be reported", job_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desktop agent: enter letters into the KIS")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--job", type=Path, help="run one job from a JSON file")
    source.add_argument("--gateway", help="gateway URL, e.g. http://localhost:8080 (pull loop)")
    parser.add_argument("--device", default="pc-1", help="this PC's device ID (gateway mode)")
    parser.add_argument("--once", action="store_true", help="gateway mode: handle one job, then exit")
    parser.add_argument("--poll-s", type=float, default=5, help="gateway mode: wait between claims")
    parser.add_argument("--heartbeat-s", type=float, default=60, help="gateway mode: heartbeat interval")
    parser.add_argument("--job-id", help="file mode: override the job ID")
    parser.add_argument("--new-id", action="store_true", help="file mode: use a new random job ID")
    parser.add_argument("--flow-version", type=int, default=1)
    parser.add_argument("--window", default="Mini-KIS", help="title of the KIS window")
    parser.add_argument("--locator", choices=["chain", "ocr", "uia"], default="chain")
    parser.add_argument("--jpeg-quality", type=int, help="simulate Citrix: JPEG-compress screenshots (e.g. 50)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return run_file(args) if args.job else run_gateway(args)


if __name__ == "__main__":
    sys.exit(main())
