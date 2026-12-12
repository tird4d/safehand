"""Checkpoints: which steps of a job succeeded, one small JSON file per job.

Contains only the job ID and step IDs, never PHI.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


class CheckpointStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _path(self, job_id: str) -> Path:
        # The job ID becomes a file name, so only allow safe characters.
        if not _SAFE_ID.match(job_id):
            raise ValueError(f"unsafe job id for a file name: {job_id!r}")
        return self.folder / f"{job_id}.json"

    def load(self, job_id: str) -> list[str] | None:
        path = self._path(job_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))["completed"]

    def save(self, job_id: str, completed: list[str]) -> None:
        path = self._path(job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file, then rename: a crash mid-write never leaves
        # a half-written checkpoint behind.
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"job_id": job_id, "completed": completed}), encoding="utf-8")
        tmp.replace(path)

    def delete(self, job_id: str) -> None:
        self._path(job_id).unlink(missing_ok=True)
