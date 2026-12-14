"""Load and validate YAML flows.

A flow is data, not code: a list of steps for one job type on one KIS
version. Supporting a new KIS means writing a new YAML file, not new Python.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from agent.engine.errors import FlowError
from agent.locators.base import FIELD_POSITIONS, TARGET_KINDS, Target

FLOWS_DIR = Path(__file__).resolve().parent.parent / "flows"


@dataclass(frozen=True)
class Wait:
    text: str  # wait until this text is visible (may contain {{job.*}})
    timeout_s: float


@dataclass(frozen=True)
class Step:
    id: str
    action: str  # type | click | verify | verify_absent
    target: Target
    value: str | None = None  # for "type"
    expected: str | None = None  # for "verify" / "verify_absent"
    mode: str = "exact"  # for "verify": exact | fuzzy
    min_similarity: float = 1.0  # for mode "fuzzy"
    requires: tuple[str, ...] = ()
    writes: bool = False  # changes data in the KIS: never retried automatically
    on_fail: str = "needs_review"
    wait_after: Wait | None = None


@dataclass(frozen=True)
class KnownPopup:
    text: str
    button: str


@dataclass(frozen=True)
class Flow:
    name: str
    kis: str
    version: int
    steps: tuple[Step, ...]
    known_popups: tuple[KnownPopup, ...] = ()


def flow_path(kis: str, job_type: str, version: int, root: Path = FLOWS_DIR) -> Path:
    """Flow selection: (kis, job_type, version) -> file, e.g.
    flows/mini_kis/v1/discharge_letter.yaml"""
    return root / kis.replace("-", "_") / f"v{version}" / f"{job_type}.yaml"


def load_flow(path: Path) -> Flow:
    # Imported here to avoid a cycle: guardrails needs the Flow classes.
    from agent.engine.guardrails import validate_flow

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        flow = Flow(
            name=data["flow"],
            kis=data["kis"],
            version=int(data["version"]),
            steps=tuple(_parse_step(s) for s in data["steps"]),
            known_popups=tuple(KnownPopup(**p) for p in data.get("known_popups", [])),
        )
    except FlowError:
        raise
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as e:
        raise FlowError(f"cannot load flow {path.name}: {type(e).__name__}: {e}") from e
    validate_flow(flow)
    return flow


def _parse_step(data: dict) -> Step:
    wait = data.get("wait_after")
    return Step(
        id=data["id"],
        action=data["action"],
        target=_parse_target(data["target"], data["id"]),
        value=data.get("value"),
        expected=data.get("expected"),
        mode=data.get("mode", "exact"),
        min_similarity=float(data.get("min_similarity", 1.0)),
        requires=tuple(data.get("requires", [])),
        writes=bool(data.get("writes", False)),
        on_fail=data.get("on_fail", "needs_review"),
        wait_after=Wait(wait["until_text_visible"], float(wait["timeout_s"])) if wait else None,
    )


def _parse_target(data: dict, step_id: str) -> Target:
    # One kind key, e.g. { label: "Patient-ID" }, plus optionally
    # { field: below } (a list's rows are always below its label).
    data = dict(data)
    field = data.pop("field", None)
    if len(data) != 1:
        raise FlowError(f"step {step_id}: target needs exactly one of {TARGET_KINDS}")
    (kind, value), = data.items()
    if kind not in TARGET_KINDS:
        raise FlowError(f"step {step_id}: unknown target kind {kind!r}")
    if field is None:
        field = "below" if kind == "list" else "right"
    if field not in FIELD_POSITIONS:
        raise FlowError(f"step {step_id}: field must be one of {FIELD_POSITIONS}")
    return Target(kind=kind, value=str(value), field=field)


_TEMPLATE = re.compile(r"\{\{\s*job\.(\w+)\s*\}\}")


def render(template: str, job: dict) -> str:
    """Replace {{job.field}} with the job's value. A missing field is an error,
    never an empty string: typing "" into a KIS field would be a silent bug."""

    def value(m: re.Match) -> str:
        field = m.group(1)
        if field not in job:
            raise FlowError(f"job has no field {field!r}")
        return str(job[field])

    return _TEMPLATE.sub(value, template)


def job_fields(template: str | None) -> set[str]:
    """Which job fields a template uses, e.g. {"patient_name"}."""
    return set(_TEMPLATE.findall(template or ""))
