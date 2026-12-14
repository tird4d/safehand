"""The eval's scoring rules (no screen, no Tesseract needed)."""

from agent.locators.base import Match, ReadResult
from eval.run_ocr_eval import score, suggest_threshold


class FakeLocator:
    def __init__(self, match=None, read=None):
        self.match, self.result = match, read

    def find(self, target):
        return self.match

    def read(self, target):
        return self.result


FIND = {"task": "find", "kind": "label", "value": "Referenz", "field": "right", "rect": [10, 10, 50, 30]}
READ = {"task": "read", "kind": "label", "value": "Name", "field": "right", "expected": "Anna Müller"}


def test_find_must_land_inside_the_control():
    assert score(FakeLocator(match=Match(20, 20, 0.9)), FIND) == ("ok", 0.9)
    assert score(FakeLocator(match=Match(60, 20, 0.9)), FIND) == ("wrong", 0.9)
    assert score(FakeLocator(), FIND) == ("none", 0.0)


def test_read_is_exact_except_the_letter():
    assert score(FakeLocator(read=ReadResult("Anna  Müller", 0.9)), READ)[0] == "ok"  # whitespace only
    assert score(FakeLocator(read=ReadResult("Anna Muller", 0.96)), READ)[0] == "wrong"  # lost umlaut
    letter = {**READ, "value": "Entlassbrief", "expected": "Diagnose: Pneumonie, Therapie: Ampicillin"}
    assert score(FakeLocator(read=ReadResult("Diagnose: Pneumonie, Therapie: Ampicilin", 0.9)), letter)[0] == "ok"


def test_threshold_is_just_above_the_most_confident_wrong_answer():
    rows = [{"outcome": "ok", "conf": 0.9}, {"outcome": "wrong", "conf": 0.72}, {"outcome": "none", "conf": 0.0}]
    assert suggest_threshold(rows) == 0.75
    assert suggest_threshold([{"outcome": "wrong", "conf": 0.96}]) == 1.0  # nothing separates them
    assert suggest_threshold([{"outcome": "ok", "conf": 0.9}]) == 0.05
