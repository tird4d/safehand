"""Run one job against the KIS on this PC.

Run:  python -m agent.main --job agent/examples/job_ok.json

For now the job comes from a JSON file. M4 adds the gateway: then this
becomes a pull loop (claim job -> run flow -> report result).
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
import sys  # noqa: E402
from dataclasses import asdict  # noqa: E402
from pathlib import Path  # noqa: E402

from agent.engine.checkpoints import CheckpointStore  # noqa: E402
from agent.engine.errors import FlowError  # noqa: E402
from agent.engine.flow import flow_path, load_flow  # noqa: E402
from agent.engine.input_driver import InputDriver  # noqa: E402
from agent.engine.primitives import Primitives  # noqa: E402
from agent.engine.runner import Runner  # noqa: E402
from agent.locators.uia import UiaLocator  # noqa: E402

STATE_DIR = Path(__file__).resolve().parent / "state" / "checkpoints"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one job with the desktop agent")
    parser.add_argument("--job", type=Path, required=True, help="job JSON file")
    parser.add_argument("--job-id", help="override the job ID (handy for repeated test runs)")
    parser.add_argument("--flow-version", type=int, default=1)
    parser.add_argument("--window", default="Mini-KIS", help="title of the KIS window")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    job = json.loads(args.job.read_text(encoding="utf-8"))
    if args.job_id:
        job["id"] = args.job_id

    try:
        flow = load_flow(flow_path(job["target_kis"], job["job_type"], args.flow_version))
    except FlowError as e:
        print(json.dumps({"status": "failed", "reason": str(e)}))
        return 1

    locator = UiaLocator(args.window)
    prims = Primitives(locator, InputDriver(focus_window=locator.focus))
    result = Runner(prims, CheckpointStore(STATE_DIR)).run(flow, job)

    print(json.dumps(asdict(result)))
    return 0 if result.status == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
