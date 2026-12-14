"""M5: make the OCR eval dataset: Mini-KIS screenshots with known ground truth.

Run:  python -m eval.make_dataset      (starts its own Mini-KIS, chaos off)

For each seed patient: open the patient, fill Referenz and the letter, take a
screenshot of the window's client area (like the OCR locator does). The ground
truth comes from places that are not OCR:
  - where things are: the controls' rectangles from the UI tree (UIA)
  - what they say: the seed data and the text we typed
Then every screenshot is turned into Citrix-like variants: JPEG quality
clean/90/50/20, each at 100% and 150% scale (a Citrix client scaling the
session picture). Scaling is simulated by resizing the image, so it is
blurrier than real Windows 150% (which renders bigger fonts).

Output: eval/data/*.png and eval/data/manifest.json. Only synthetic patients.
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ctypes.windll.shcore.SetProcessDpiAwareness(2)  # before pywinauto/Pillow touch the screen

from PIL import Image, ImageGrab  # noqa: E402
from pywinauto import Desktop  # noqa: E402

from agent.locators.ocr import jpeg  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).parent / "data"
PATIENTS = json.loads((ROOT / "mini_kis" / "seed_patients.json").read_text(encoding="utf-8"))
LETTER = json.loads((ROOT / "agent" / "examples" / "job_ok.json").read_text(encoding="utf-8"))["letter"]
QUALITIES = [None, 90, 50, 20]  # None = clean PNG
SCALES = [1.0, 1.5]


def find_by_name(window, name: str, timeout_s: float = 5):
    """A control by its UIA Name (pywinauto's title= would match an Edit's value)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for ctrl in window.descendants():
            if ctrl.element_info.name == name:
                return ctrl
        time.sleep(0.2)
    raise RuntimeError(f"control not found: {name}")


def tasks_for(patient: dict, ref: str) -> list[dict]:
    """What the eval asks the OCR locator on this screen, with the right answer.

    find: the click point must be inside the control (name in "control").
    read: the text must be exactly "expected" (the letter: similarity >= 0.95).
    """
    return [
        {"task": "find", "kind": "label", "value": "Patient-ID", "field": "right", "control": "Patient-ID"},
        {"task": "find", "kind": "label", "value": "Entlassbrief", "field": "below", "control": "Entlassbrief"},
        {"task": "find", "kind": "label", "value": "Referenz", "field": "right", "control": "Referenz"},
        {"task": "find", "kind": "text", "value": "Öffnen", "field": "right", "control": "Öffnen"},
        {"task": "find", "kind": "text", "value": "Speichern", "field": "right", "control": "Speichern"},
        {"task": "read", "kind": "label", "value": "Patient-ID", "field": "right", "expected": patient["id"]},
        {"task": "read", "kind": "label", "value": "Name", "field": "right", "expected": patient["name"]},
        {"task": "read", "kind": "label", "value": "Geburtsdatum", "field": "right", "expected": patient["birth_date"]},
        {"task": "read", "kind": "label", "value": "Station", "field": "right", "expected": patient["station"]},
        {"task": "read", "kind": "label", "value": "Referenz", "field": "right", "expected": ref},
        {"task": "read", "kind": "label", "value": "Entlassbrief", "field": "below", "expected": LETTER},
    ]


def capture(uia, win32, patient: dict, ref: str) -> tuple[Image.Image, list[dict]]:
    find_by_name(uia, "Patient-ID").set_edit_text(patient["id"])
    find_by_name(uia, "Öffnen").invoke()
    name = find_by_name(uia, "Name")
    deadline = time.monotonic() + 10
    while name.get_value() != patient["name"]:  # invoke() is async: wait for the new state
        if time.monotonic() > deadline:
            raise RuntimeError(f"patient {patient['id']} did not open")
        time.sleep(0.2)
    find_by_name(uia, "Referenz").set_edit_text(ref)
    find_by_name(uia, "Entlassbrief").set_edit_text(LETTER)
    win32.set_focus()
    time.sleep(0.5)  # let Qt repaint

    r = win32.client_area_rect()
    image = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
    tasks = tasks_for(patient, ref)
    for t in tasks:
        if "control" in t:
            c = find_by_name(uia, t["control"]).rectangle()
            t["rect"] = [c.left - r.left, c.top - r.top, c.right - r.left, c.bottom - r.top]
    return image, tasks


def variants(image: Image.Image, tasks: list[dict]):
    """JPEG first (Citrix compresses on the server), then scale (the client)."""
    for quality in QUALITIES:
        compressed = jpeg(image, quality) if quality else image.convert("RGB")
        for scale in SCALES:
            size = (round(image.width * scale), round(image.height * scale))
            img = compressed if scale == 1.0 else compressed.resize(size, Image.BILINEAR)
            scaled = [{**t, "rect": [round(v * scale) for v in t["rect"]]} if "rect" in t else t
                      for t in tasks]
            yield quality, scale, img, scaled


def main() -> int:
    OUT.mkdir(exist_ok=True)
    data = Path(tempfile.mkdtemp()) / "letters.json"
    proc = subprocess.Popen([sys.executable, "-m", "mini_kis.app", "--chaos", "off", "--data", str(data)])
    try:
        uia = Desktop(backend="uia").window(title="Mini-KIS")
        uia.wait("visible", timeout=20)
        win32 = Desktop(backend="win32").window(title="Mini-KIS").wrapper_object()
        manifest = []
        for i, patient in enumerate(PATIENTS):
            ref = f"JOB-{20261200 + i:08d}"
            image, tasks = capture(uia, win32, patient, ref)
            for quality, scale, img, scaled in variants(image, tasks):
                name = f"{patient['id']}_q{quality or 'clean'}_s{round(scale * 100)}.png"
                img.save(OUT / name)  # PNG: keeps the JPEG damage exactly as it is
                manifest.append({"image": name, "patient": patient["id"], "quality": quality,
                                 "scale": scale, "tasks": scaled})
            print(f"{patient['id']}: {len(QUALITIES) * len(SCALES)} images")
        (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{len(manifest)} images, manifest: {OUT / 'manifest.json'}")
        return 0
    finally:
        proc.terminate()


if __name__ == "__main__":
    sys.exit(main())
