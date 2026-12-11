"""Check that pywinauto (backend "uia") finds the Mini-KIS controls by name.

Run:  python -m mini_kis.check_uia            (Mini-KIS already running)
      python -m mini_kis.check_uia --launch   (start it, check, close it)

Exit code 0 = all controls found.
"""

from __future__ import annotations

import argparse
import sys

from mini_kis.check_common import connect, find_by_name, launch_app, open_test_patient

REQUIRED = ["Patient-ID", "Öffnen", "Entlassbrief", "Speichern"]
# Not required by the spec, but the agent will use them later.
EXTRA = ["Name", "Geburtsdatum", "Station", "Referenz", "Gespeicherte Briefe", "Status"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch", action="store_true", help="start Mini-KIS first")
    args = parser.parse_args()

    proc = launch_app() if args.launch else None
    try:
        window = connect()
        open_test_patient(window)

        missing = []
        print(f"{'name':<22}{'control type':<14}{'automation id':<60}rectangle")
        for name in REQUIRED + EXTRA:
            ctrl = find_by_name(window, name, timeout_s=2)
            if ctrl is None:
                print(f"{name:<22}NOT FOUND")
                if name in REQUIRED:
                    missing.append(name)
                continue
            info = ctrl.element_info
            print(f"{name:<22}{info.control_type:<14}{info.automation_id:<60}{info.rectangle}")

        print()
        print("OK: all required controls found." if not missing else f"MISSING: {missing}")
        return 0 if not missing else 1
    finally:
        if proc:
            proc.terminate()


if __name__ == "__main__":
    sys.exit(main())
