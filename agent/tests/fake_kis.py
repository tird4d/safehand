"""A tiny in-memory KIS for engine tests: it is both the Locator and the Driver.

It behaves like Mini-KIS without chaos: Öffnen opens a patient at once,
Speichern saves at once. Each control gets a fake x coordinate, so a click
at (x, 0) means "click that control".
"""

from __future__ import annotations

from agent.locators.base import Match, ReadResult, Target

PATIENTS = {
    "P-1042": "Anna Müller",
    "P-1043": "Anna Möller",
}

CONTROLS = ["Patient-ID", "Öffnen", "Name", "Entlassbrief", "Referenz", "Speichern",
            "Gespeicherte Briefe", "OK"]
FIELDS = {"Patient-ID", "Entlassbrief", "Referenz"}


class FakeClock:
    """Time that only moves when someone sleeps: timeouts cost no real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def time(self) -> float:
        return self.now


class FakeKis:
    name = "fake"

    def __init__(self) -> None:
        self.values = {"Patient-ID": "", "Name": "", "Entlassbrief": "", "Referenz": ""}
        self.status = "Bereit"
        self.saved: list[tuple[str, str, str]] = []  # (patient_id, text, ref)
        self.popup: str | None = None  # text of an open popup, if any
        self.save_fails = False
        self.clicks: list[str] = []  # every control clicked, in order
        self.read_confidence = 1.0
        self._focus: str | None = None

    # ---------- Locator ----------

    def find(self, target: Target) -> Match | None:
        if target.kind == "text" and target.value == self.status:
            return Match(-1, 0, 1.0)  # the status bar shows this text
        if target.value == "OK" and self.popup is None:
            return None
        if target.value in CONTROLS:
            return Match(CONTROLS.index(target.value), 0, 1.0)
        return None

    def read(self, target: Target) -> ReadResult | None:
        if target.kind == "list":
            rows = [f"11.12.2026 10:00 · {ref or '–'} · {text.splitlines()[0]}"
                    for pid, text, ref in self.saved if pid == self.values["Patient-ID"]]
            return ReadResult("\n".join(rows), self.read_confidence)
        if target.value in self.values:
            return ReadResult(self.values[target.value], self.read_confidence)
        return None

    def popup_texts(self) -> list[str] | None:
        return [self.popup, "OK"] if self.popup else None

    # ---------- Driver ----------

    def click(self, x: int, y: int) -> None:
        name = CONTROLS[x]
        self.clicks.append(name)
        if name == "OK":
            self.popup = None
        elif name == "Öffnen":
            pid = self.values["Patient-ID"]
            self.values["Name"] = PATIENTS.get(pid, "")
            self.status = f"Patient {pid} geöffnet" if pid in PATIENTS else "nicht gefunden"
        elif name == "Speichern":
            if self.save_fails:
                self.status = "Speichern fehlgeschlagen."
            else:
                self.saved.append((self.values["Patient-ID"], self.values["Entlassbrief"],
                                   self.values["Referenz"]))
                self.status = "Gespeichert"
        elif name in FIELDS:
            self._focus = name

    def replace_text(self, text: str) -> None:
        self.values[self._focus] = text
        self.status = "Ungespeicherte Änderungen"
