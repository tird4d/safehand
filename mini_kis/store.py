"""Local storage for saved discharge letters (a single JSON file).

JSON instead of SQLite: it is enough for a handful of test letters, and you can
open the file and see exactly what the KIS "saved".
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "data" / "letters.json"


@dataclass(frozen=True)
class Letter:
    patient_id: str
    text: str
    saved_at: str  # ISO 8601, local time
    external_ref: str | None = None  # job ID, if the user/agent typed one

    def first_line(self) -> str:
        return self.text.strip().splitlines()[0] if self.text.strip() else ""


class LetterStore:
    def __init__(self, path: Path = DEFAULT_PATH) -> None:
        self.path = Path(path)
        self._letters: list[Letter] = self._load()

    def add(self, patient_id: str, text: str, external_ref: str | None = None) -> Letter:
        letter = Letter(
            patient_id=patient_id,
            text=text,
            saved_at=datetime.now().isoformat(timespec="seconds"),
            external_ref=external_ref or None,
        )
        self._letters.append(letter)
        self._write()
        return letter

    def for_patient(self, patient_id: str) -> list[Letter]:
        """Letters of one patient, newest first."""
        # Letters are appended in save order, so reversing gives newest first.
        return [l for l in reversed(self._letters) if l.patient_id == patient_id]

    def _load(self) -> list[Letter]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return [Letter(**item) for item in data]

    def _write(self) -> None:
        # Write to a temp file, then rename: a crash mid-write never leaves a
        # half-written letters.json behind (os.replace is atomic).
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps([asdict(l) for l in self._letters], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)
