"""Check that Tesseract can read the Mini-KIS labels from a screenshot.

Run:  python -m mini_kis.check_ocr            (Mini-KIS already running)
      python -m mini_kis.check_ocr --launch   (start it, check, close it)

This is a plain check without preprocessing. The real OCR locator (M3) adds
preprocessing, bounding boxes and confidence handling.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pytesseract

from mini_kis.check_common import connect, launch_app, open_test_patient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
TESSDATA_DIR = os.environ.get("TESSDATA_DIR", str(PROJECT_ROOT / "tessdata"))

EXPECTED_LABELS = ["Patient-ID:", "Öffnen", "Name:", "Geburtsdatum:", "Station:",
                   "Entlassbrief:", "Speichern"]


def ocr_words(image) -> set[str]:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    # Tesseract finds language files via TESSDATA_PREFIX. (Passing the folder
    # in "config" breaks: pytesseract keeps the quotes as part of the path.)
    os.environ["TESSDATA_PREFIX"] = TESSDATA_DIR
    text = pytesseract.image_to_string(image, lang="deu+eng")
    return set(text.split())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch", action="store_true", help="start Mini-KIS first")
    args = parser.parse_args()

    proc = launch_app() if args.launch else None
    try:
        window = connect()
        open_test_patient(window)
        window.set_focus()
        image = window.capture_as_image()

        out = PROJECT_ROOT / "mini_kis" / "data" / "check_ocr.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        image.save(out)
        print(f"screenshot: {out} ({image.width}x{image.height})")

        words = ocr_words(image)
        missing = [label for label in EXPECTED_LABELS if label not in words]
        for label in EXPECTED_LABELS:
            print(f"  {'ok     ' if label not in missing else 'MISSING'} {label}")
        print("OK: all labels recognised." if not missing else f"MISSING: {missing}")
        return 0 if not missing else 1
    finally:
        if proc:
            proc.terminate()


if __name__ == "__main__":
    sys.exit(main())
