"""Mini-KIS: a fake hospital information system (Krankenhausinformationssystem).

Run:  python -m mini_kis.app --chaos low --seed 42

PySide6 (Qt) instead of tkinter: Qt exposes its widgets to Windows UI Automation,
so pywinauto can find controls by name. tkinter does not.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mini_kis.chaos import SAVE_FAILED_MESSAGE, Chaos, Popup
from mini_kis.store import DEFAULT_PATH, Letter, LetterStore

SEED_FILE = Path(__file__).parent / "seed_patients.json"

STATUS_SAVED = "Gespeichert"
STATUS_BUSY = "Bitte warten…"
STATUS_UNSAVED = "Ungespeicherte Änderungen"


def load_patients(path: Path = SEED_FILE) -> dict[str, dict]:
    patients = json.loads(path.read_text(encoding="utf-8"))
    return {p["id"]: p for p in patients}


def name_widget(widget: QWidget, name: str) -> QWidget:
    """Give a control the same objectName and accessible name.

    The accessible name is what UI Automation (and so pywinauto) shows as the
    control's Name. Using the visible label text makes the UI tree locator and
    the OCR locator look for the same words.
    """
    widget.setObjectName(name)
    widget.setAccessibleName(name)
    return widget


def value_field(name: str) -> QLineEdit:
    """Read-only, frameless text field used to *display* a value.

    Why not a QLabel? For a QLabel, UI Automation reports the accessible name
    as its text, so we could not both name it "Name" and read "Anna Müller".
    A read-only line edit has a name ("Name") and a separate value.
    """
    field = QLineEdit()
    field.setReadOnly(True)
    field.setFrame(False)
    field.setStyleSheet("background: transparent;")
    return name_widget(field, name)


def format_letter_row(letter: Letter) -> str:
    """One row in the saved-letters list: date · reference · first line.

    The reference (job ID) is shown on screen on purpose: the agent reads the
    screen, so it can only detect "already saved" if the ID is visible.
    """
    saved = datetime.fromisoformat(letter.saved_at).strftime("%d.%m.%Y %H:%M")
    ref = letter.external_ref or "–"
    first = letter.first_line()
    if len(first) > 50:
        first = first[:50] + "…"
    return f"{saved} · {ref} · {first}"


class MainWindow(QMainWindow):
    def __init__(self, store: LetterStore, patients: dict[str, dict], chaos: Chaos) -> None:
        super().__init__()
        self.store = store
        self.patients = patients
        self.chaos = chaos
        self.current_patient: dict | None = None
        self._popup: QMessageBox | None = None  # keep a reference while it is open

        self.setWindowTitle("Mini-KIS")
        # Tall enough that a normal letter fits in the field without scrolling:
        # a pixel-based agent can only check the text it can see.
        self.resize(950, 860)
        self._build_ui()
        self._show_patient(None)
        self._set_status("Bereit")

    # ---------- UI construction ----------

    def _build_ui(self) -> None:
        self.form = QWidget()  # everything except the status bar; disabled while busy
        layout = QVBoxLayout(self.form)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 20, 20, 20)

        # Patient search
        search = QHBoxLayout()
        id_label = QLabel("Patient-ID:")
        self.patient_id_input = name_widget(QLineEdit(), "Patient-ID")
        self.patient_id_input.setMaximumWidth(220)
        id_label.setBuddy(self.patient_id_input)
        self.open_button = name_widget(QPushButton("Öffnen"), "Öffnen")
        self.open_button.clicked.connect(self._on_open)
        self.patient_id_input.returnPressed.connect(self._on_open)
        search.addWidget(id_label)
        search.addWidget(self.patient_id_input)
        search.addWidget(self.open_button)
        search.addStretch()
        layout.addLayout(search)

        # Patient header (hidden until a patient is open)
        self.header = QGroupBox("Patient")
        header_form = QFormLayout(self.header)
        header_form.setHorizontalSpacing(16)
        self.name_value = value_field("Name")
        self.birth_value = value_field("Geburtsdatum")
        self.station_value = value_field("Station")
        header_form.addRow("Name:", self.name_value)
        header_form.addRow("Geburtsdatum:", self.birth_value)
        header_form.addRow("Station:", self.station_value)
        layout.addWidget(self.header)

        # Letter area
        self.letter_area = QWidget()
        letter_layout = QVBoxLayout(self.letter_area)
        letter_layout.setContentsMargins(0, 0, 0, 0)
        letter_label = QLabel("Entlassbrief:")
        self.letter_input = name_widget(QPlainTextEdit(), "Entlassbrief")
        letter_label.setBuddy(self.letter_input)
        letter_layout.addWidget(letter_label)
        letter_layout.addWidget(self.letter_input, stretch=1)

        save_row = QHBoxLayout()
        ref_label = QLabel("Referenz:")
        self.ref_input = name_widget(QLineEdit(), "Referenz")
        self.ref_input.setMaximumWidth(260)
        self.ref_input.setPlaceholderText("optional")
        ref_label.setBuddy(self.ref_input)
        # Any edit invalidates an old "Gespeichert": the status must never claim
        # that text was saved when it was changed afterwards.
        self.letter_input.textChanged.connect(self._on_letter_edited)
        self.ref_input.textChanged.connect(self._on_letter_edited)
        self.save_button = name_widget(QPushButton("Speichern"), "Speichern")
        self.save_button.clicked.connect(self._on_save)
        save_row.addWidget(ref_label)
        save_row.addWidget(self.ref_input)
        save_row.addStretch()
        save_row.addWidget(self.save_button)
        letter_layout.addLayout(save_row)

        letter_layout.addWidget(QLabel("Gespeicherte Briefe:"))
        self.saved_list = name_widget(QListWidget(), "Gespeicherte Briefe")
        self.saved_list.setMaximumHeight(150)
        letter_layout.addWidget(self.saved_list)
        layout.addWidget(self.letter_area, stretch=1)
        # Takes the free space while the patient area is hidden, so the search
        # row stays at the top instead of floating in the middle.
        layout.addStretch(0)

        self.setCentralWidget(self.form)

        # Status bar: a value field (not a QLabel), so UIA reads Name="Status"
        # and the message as its value, just like the patient header fields.
        self.status_label = value_field("Status")
        self.status_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.statusBar().addWidget(self.status_label, 1)

    # ---------- state helpers ----------

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #b00020;" if error else "")

    def _set_busy(self, busy: bool) -> None:
        self.form.setEnabled(not busy)
        if busy:
            # Replacing the old message matters: a stale "Gespeichert" from a
            # previous save must never look like the result of this action.
            self._set_status(STATUS_BUSY)

    def _show_patient(self, patient: dict | None) -> None:
        # Clear first, while no patient is set, so it does not count as an edit.
        self.current_patient = None
        self.letter_input.clear()
        self.ref_input.clear()

        self.current_patient = patient
        self.header.setVisible(patient is not None)
        self.letter_area.setVisible(patient is not None)
        if patient is None:
            return
        self.name_value.setText(patient["name"])
        self.birth_value.setText(patient["birth_date"])
        self.station_value.setText(patient["station"])
        self._refresh_letters()

    def _refresh_letters(self) -> None:
        self.saved_list.clear()
        if self.current_patient is None:
            return
        for letter in self.store.for_patient(self.current_patient["id"]):
            self.saved_list.addItem(format_letter_row(letter))

    def _after_delay(self, callback) -> None:
        """Simulate a slow KIS: busy now, run callback after a chaos delay.

        QTimer keeps the window responsive (it repaints "Bitte warten…"),
        unlike time.sleep(), which would freeze it.
        """
        self._set_busy(True)
        QTimer.singleShot(int(self.chaos.delay_s() * 1000), callback)

    def _maybe_show_popup(self) -> None:
        popup = self.chaos.maybe_popup()
        if popup is not None:
            self._show_popup(popup)

    def _show_popup(self, popup: Popup) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Hinweis")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(popup.message)
        button = box.addButton(popup.button, QMessageBox.ButtonRole.AcceptRole)
        name_widget(button, popup.button)
        self._popup = box
        box.open()  # modal, but does not block this function

    # ---------- actions ----------

    def _on_letter_edited(self) -> None:
        # _show_patient() clears the fields, which also fires textChanged;
        # only real edits of an open patient's letter should change the status.
        if self.current_patient is not None and self.form.isEnabled():
            self._set_status(STATUS_UNSAVED)

    def _on_open(self) -> None:
        patient_id = self.patient_id_input.text().strip()
        self._show_patient(None)  # old patient disappears while loading
        self._after_delay(lambda: self._finish_open(patient_id))

    def _finish_open(self, patient_id: str) -> None:
        self._set_busy(False)
        patient = self.patients.get(patient_id)
        if patient is None:
            self._set_status(f"Patient {patient_id or '(leer)'} nicht gefunden.", error=True)
        else:
            self._show_patient(patient)
            self._set_status(f"Patient {patient_id} geöffnet")
        self._maybe_show_popup()

    def _on_save(self) -> None:
        if not self.letter_input.toPlainText().strip():
            self._set_status("Entlassbrief ist leer.", error=True)
            return
        self._after_delay(self._finish_save)

    def _finish_save(self) -> None:
        self._set_busy(False)
        if self.chaos.save_fails():
            self._set_status(SAVE_FAILED_MESSAGE, error=True)
        else:
            self.store.add(
                patient_id=self.current_patient["id"],
                text=self.letter_input.toPlainText(),
                external_ref=self.ref_input.text().strip() or None,
            )
            # The letter text stays in the field, so it can be checked after saving.
            self._refresh_letters()
            self._set_status(STATUS_SAVED)
        self._maybe_show_popup()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mini-KIS test application")
    parser.add_argument("--chaos", choices=["off", "low", "high"], default="low")
    parser.add_argument("--seed", type=int, default=None, help="for reproducible chaos")
    parser.add_argument("--data", type=Path, default=DEFAULT_PATH, help="letters JSON file")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    app = QApplication(sys.argv[:1])
    # Always light and always the same style, whatever the Windows theme is:
    # screenshots (and so OCR results and the eval) must be reproducible.
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    # Large, clear font: Tesseract is much more accurate on bigger text.
    app.setFont(QFont("Segoe UI", 13))

    window = MainWindow(
        store=LetterStore(args.data),
        patients=load_patients(),
        chaos=Chaos(args.chaos, args.seed),
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
