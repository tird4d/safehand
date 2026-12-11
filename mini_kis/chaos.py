"""Chaos mode: makes Mini-KIS behave like a slow, slightly annoying real KIS.

All randomness comes from one random.Random(seed). With the same --seed and the
same sequence of user actions, the same delays, popups and failures happen,
so a failing agent run can be reproduced exactly.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Popup:
    message: str
    button: str


# Popups a real KIS shows at unexpected moments. The agent will know these
# ("known popups") and dismiss them; anything else must go to human review.
POPUPS = [
    Popup("Sitzung läuft in 5 Minuten ab.", "OK"),
    Popup("Neue Laborwerte verfügbar.", "Schließen"),
]

SAVE_FAILED_MESSAGE = "Speichern fehlgeschlagen. Bitte erneut versuchen."


@dataclass(frozen=True)
class ChaosLevel:
    min_delay_s: float
    max_delay_s: float
    popup_chance: float  # per action (Öffnen / Speichern)
    save_fail_chance: float


LEVELS = {
    "off": ChaosLevel(0.0, 0.0, 0.0, 0.0),
    "low": ChaosLevel(0.3, 1.2, 0.2, 0.05),
    "high": ChaosLevel(0.8, 2.5, 0.6, 0.2),
}


class Chaos:
    def __init__(self, level: str = "low", seed: int | None = None) -> None:
        if level not in LEVELS:
            raise ValueError(f"unknown chaos level {level!r}, use one of {list(LEVELS)}")
        self.level_name = level
        self.level = LEVELS[level]
        self._rng = random.Random(seed)  # seed=None -> different every run

    def delay_s(self) -> float:
        """How long the KIS is 'busy' after Öffnen or Speichern."""
        return self._rng.uniform(self.level.min_delay_s, self.level.max_delay_s)

    def maybe_popup(self) -> Popup | None:
        if self._rng.random() < self.level.popup_chance:
            return self._rng.choice(POPUPS)
        return None

    def save_fails(self) -> bool:
        return self._rng.random() < self.level.save_fail_chance
