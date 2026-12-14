"""M5: run the OCR locator on the eval dataset and compare with ground truth.

Run:  python -m eval.make_dataset    (once)
      python -m eval.run_ocr_eval    (prints a Markdown table, writes eval/results.md)

Every task gets one of three outcomes:
  ok     - the right place / the right text
  wrong  - an answer, but a wrong one: dangerous, the agent could act on it
  none   - no answer: safe, the agent stops (or the chain asks the UI tree)
The engine only trusts answers with confidence >= a threshold. A good
threshold lets no wrong answer through and keeps most of the right ones.
"""

from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # Tesseract: 1 thread each, we run several

from PIL import Image  # noqa: E402

from agent.engine.guardrails import MIN_CONFIDENCE, normalize, similarity  # noqa: E402
from agent.locators.base import Target  # noqa: E402
from agent.locators.ocr import OcrLocator, Word, ocr_words  # noqa: E402

DATA = Path(__file__).parent / "data"
RESULTS = Path(__file__).parent / "results.md"
LETTER_SIMILARITY = 0.95  # same as the flow's confirm step


class ImageOcr(OcrLocator):
    """The real OCR locator, looking at a saved image instead of the screen."""

    def __init__(self, image: Image.Image, preprocess: bool) -> None:
        self.preprocess = preprocess
        self.jpeg_quality = None
        self.popup_title = "Hinweis"
        self._origin = (0, 0)  # matches are in image pixels
        self._seen = (image.convert("L"), ocr_words(image, preprocess))  # OCR once per image

    def _look(self) -> tuple[Image.Image, list[Word]]:
        return self._seen


def score(locator: OcrLocator, task: dict) -> tuple[str, float]:
    """(outcome, confidence) for one task."""
    target = Target(task["kind"], task["value"], task["field"])
    if task["task"] == "find":
        m = locator.find(target)
        if m is None:
            return "none", 0.0
        left, top, right, bottom = task["rect"]
        return ("ok" if left <= m.x <= right and top <= m.y <= bottom else "wrong"), m.confidence
    r = locator.read(target)
    if r is None:
        return "none", 0.0
    if task["value"] == "Entlassbrief":
        right = similarity(r.text, task["expected"]) >= LETTER_SIMILARITY
    else:
        right = normalize(r.text) == normalize(task["expected"])
    return ("ok" if right else "wrong"), r.confidence


def run_image(entry: dict, preprocess: bool) -> list[dict]:
    locator = ImageOcr(Image.open(DATA / entry["image"]), preprocess)
    rows = []
    for task in entry["tasks"]:
        outcome, conf = score(locator, task)
        rows.append({"quality": entry["quality"], "scale": entry["scale"], "preprocess": preprocess,
                     "task": f"{task['task']} {task['value']}", "outcome": outcome, "conf": conf})
    return rows


def suggest_threshold(rows: list[dict]) -> float:
    """The lowest threshold (in steps of 0.05) that lets no wrong answer through."""
    worst_wrong = max((r["conf"] for r in rows if r["outcome"] == "wrong"), default=0.0)
    steps = int(worst_wrong * 20) + 1  # strictly above the most confident wrong answer
    return min(round(steps / 20, 2), 1.0)


def threshold_advice(pre: list[dict], suggested: float, kept: int, wrong_at_current: int) -> str:
    current = f"The agent uses {MIN_CONFIDENCE:.2f}: {wrong_at_current} wrong answers would pass it."
    if suggested >= 1.0:
        worst = max(r["conf"] for r in pre if r["outcome"] == "wrong")
        return (f"No threshold separates right from wrong: a wrong answer had confidence {worst:.2f}. "
                f"Confidence catches unreadable text, not misread letters. {current}")
    return (f"Suggested threshold: **{suggested:.2f}** (lowest that lets no wrong answer through; "
            f"keeps {share(kept, len(pre))} of all answers as correct). {current}")


def share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f} %" if whole else "–"


def variant_name(quality, scale) -> str:
    return f"{'PNG' if quality is None else f'JPEG {quality}'}, {round(scale * 100)} %"


def table(rows: list[dict], threshold: float) -> list[str]:
    lines = [
        f"| Variant | Correct, preprocessed | Correct, raw | Wrong answers (pre) | "
        f"Mean confidence (pre) | Usable at {threshold:.2f} (pre) |",
        "|---|---|---|---|---|---|",
    ]
    variants = sorted({(r["quality"] or 101, r["scale"]) for r in rows}, key=lambda v: (-v[0], v[1]))
    for q, scale in variants:
        quality = None if q == 101 else q
        pre = [r for r in rows if r["quality"] == quality and r["scale"] == scale and r["preprocess"]]
        raw = [r for r in rows if r["quality"] == quality and r["scale"] == scale and not r["preprocess"]]
        ok_pre = sum(r["outcome"] == "ok" for r in pre)
        ok_raw = sum(r["outcome"] == "ok" for r in raw)
        wrong = sum(r["outcome"] == "wrong" for r in pre)
        answered = [r["conf"] for r in pre if r["outcome"] != "none"]
        mean_conf = f"{sum(answered) / len(answered):.2f}" if answered else "–"
        usable = sum(r["outcome"] == "ok" and r["conf"] >= threshold for r in pre)
        lines.append(f"| {variant_name(quality, scale)} | {share(ok_pre, len(pre))} | {share(ok_raw, len(raw))} "
                     f"| {wrong} | {mean_conf} | {share(usable, len(pre))} |")
    return lines


def per_task(rows: list[dict]) -> list[str]:
    """Where it fails: outcomes per task, preprocessed, all variants together."""
    lines = ["| Task | ok | wrong | none |", "|---|---|---|---|"]
    for task in dict.fromkeys(r["task"] for r in rows):
        mine = [r for r in rows if r["task"] == task and r["preprocess"]]
        counts = [sum(r["outcome"] == o for r in mine) for o in ("ok", "wrong", "none")]
        lines.append(f"| {task} | " + " | ".join(map(str, counts)) + " |")
    return lines


def main() -> int:
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    jobs = [(entry, pre) for entry in manifest for pre in (True, False)]
    with ThreadPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) // 2)) as pool:
        rows = [row for result in pool.map(lambda j: run_image(*j), jobs) for row in result]

    pre = [r for r in rows if r["preprocess"]]
    suggested = suggest_threshold(pre)
    wrong_at_current = sum(r["outcome"] == "wrong" and r["conf"] >= MIN_CONFIDENCE for r in pre)
    kept = sum(r["outcome"] == "ok" and r["conf"] >= suggested for r in pre)
    out = [
        f"{len(manifest)} images x {len(manifest[0]['tasks'])} tasks "
        f"(5 finds: the click point must be inside the control; 6 reads: exact text, letter >= 0.95).",
        "",
        *table(rows, MIN_CONFIDENCE),
        "",
        threshold_advice(pre, suggested, kept, wrong_at_current),
        "",
        *per_task(rows),
    ]
    text = "\n".join(out)
    print(text)
    RESULTS.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
