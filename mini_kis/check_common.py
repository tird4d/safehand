"""Shared helpers for the M1 check scripts (check_uia.py, check_ocr.py)."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Make this process DPI-aware BEFORE pywinauto/Pillow touch the screen.
# Otherwise, at 150% Windows scaling, window coordinates and screenshots
# would be in "virtual" pixels and not match the real screen.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
except (AttributeError, OSError):
    pass

from pywinauto import Desktop  # noqa: E402  (must come after the DPI call)

TEST_PATIENT_ID = "P-1042"


def launch_app() -> subprocess.Popen:
    """Start Mini-KIS without chaos, with a throwaway letters file."""
    data = Path(tempfile.mkdtemp()) / "letters.json"
    return subprocess.Popen(
        [sys.executable, "-m", "mini_kis.app", "--chaos", "off", "--data", str(data)]
    )


def connect(timeout_s: float = 20):
    """Find the Mini-KIS main window via UI Automation."""
    window = Desktop(backend="uia").window(title="Mini-KIS")
    window.wait("visible", timeout=timeout_s)
    return window


def find_by_name(window, name: str, timeout_s: float = 5):
    """Find a control by its UI Automation Name (= Qt accessible name).

    Why not window.child_window(title=name)? In pywinauto 0.6.9, "title"
    matches the control's *text*. For an Edit field that is its current value,
    not its Name, so an empty "Patient-ID" field can never be found that way.
    """
    deadline = time.monotonic() + timeout_s
    while True:
        for ctrl in window.descendants():
            if ctrl.element_info.name == name:
                return ctrl
        if time.monotonic() > deadline:
            return None
        time.sleep(0.2)


def open_test_patient(window) -> None:
    """Type a patient ID and press Öffnen, so the letter area becomes visible."""
    find_by_name(window, "Patient-ID").set_edit_text(TEST_PATIENT_ID)
    find_by_name(window, "Öffnen").invoke()
    if find_by_name(window, "Entlassbrief", timeout_s=10) is None:
        raise RuntimeError("letter area did not appear after Öffnen")
