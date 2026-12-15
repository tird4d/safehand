"""A small control panel for the agent: settings, Start / Stop, live log.

Run:  python -m agent.ui

It runs the same pull loop as the command line (agent.main.run_gateway) in
a background thread, so the window never freezes. The panel opens at the
right edge of the screen and is never "always on top": the OCR locator takes
screenshots of the KIS window, and a panel over the KIS would be read too.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading

from agent import main as agent  # first: it makes the process DPI-aware

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from agent.observability import FIELDS, JsonFormatter, setup_logging  # noqa: E402


class Bridge(QObject):
    """Signals carry data from the agent thread to the UI thread safely."""

    line = Signal(str)
    status = Signal(str)
    finished = Signal(int)


class PanelLogHandler(logging.Handler):
    """Turns the agent's JSON log lines into short readable lines for the panel.

    Gets the same PHI filter as the console log, so the panel never shows PHI.
    """

    def __init__(self, bridge: Bridge) -> None:
        super().__init__()
        self.bridge = bridge
        self.json = JsonFormatter()

    def emit(self, record: logging.LogRecord) -> None:
        entry = json.loads(self.json.format(record))
        extras = " ".join(f"{k}={entry[k]}" for k in FIELDS if k in entry and k != "metrics")
        job = entry.get("job_id") or ""
        self.bridge.line.emit(f"{entry['time'][11:]} {entry['level']:<7} {job:<13} {entry['msg']}  {extras}")
        if job and entry.get("step_id"):
            self.bridge.status.emit(f"{job}: {entry['msg']} ({entry['step_id']})")
        elif job:
            self.bridge.status.emit(f"{job}: {entry['msg']}")


class Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Safehand Agent")
        self.bridge = Bridge()
        self.stop_event: threading.Event | None = None

        # Settings: the same options as the command line.
        self.gateway = QLineEdit("http://localhost:8080")
        self.device = QLineEdit("pc-1")
        self.token = QLineEdit(os.environ.get("AGENT_TOKEN", ""))
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("agent token (from the gateway's .env)")
        self.locator = QComboBox()
        self.locator.addItems(["chain", "ocr", "uia"])
        self.jpeg = QSpinBox()
        self.jpeg.setRange(0, 100)
        self.jpeg.setSpecialValueText("off")  # 0 = no JPEG simulation
        self.poll = QDoubleSpinBox()
        self.poll.setRange(1, 60)
        self.poll.setValue(5)
        self.poll.setSuffix(" s")
        self.window_title = QLineEdit("Mini-KIS")
        self.once = QCheckBox("handle one job, then stop")

        form = QFormLayout()
        form.addRow("Gateway URL", self.gateway)
        form.addRow("Device", self.device)
        form.addRow("Token", self.token)
        form.addRow("Locator", self.locator)
        form.addRow("JPEG quality", self.jpeg)
        form.addRow("Poll every", self.poll)
        form.addRow("KIS window", self.window_title)
        form.addRow("", self.once)

        self.start_button = QPushButton("Start")
        self.stop_button = QPushButton("Stop")
        self.stop_button.setEnabled(False)
        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.stop)
        buttons = QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)

        self.status = QLabel("idle")
        self.status.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)  # keep memory small on long runs

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.log, stretch=1)

        self.bridge.line.connect(self.log.appendPlainText)
        self.bridge.status.connect(self.status.setText)
        self.bridge.finished.connect(self.on_finished)

    def settings(self) -> argparse.Namespace:
        """The panel's fields as the same args the command line would give."""
        return argparse.Namespace(
            gateway=self.gateway.text().strip(), device=self.device.text().strip(),
            once=self.once.isChecked(), poll_s=self.poll.value(), heartbeat_s=60, flow_version=1,
            window=self.window_title.text().strip(), locator=self.locator.currentText(),
            jpeg_quality=self.jpeg.value() or None,
        )

    def start(self) -> None:
        args, token = self.settings(), self.token.text().strip()
        self.stop_event = threading.Event()
        self.set_running(True)
        self.status.setText("waiting for work …")

        def work() -> None:
            try:
                code = agent.run_gateway(args, self.stop_event, token)
            except Exception as e:  # e.g. KIS window not found: show it, keep the panel alive
                logging.getLogger("agent.ui").error("agent stopped", extra={"error": type(e).__name__})
                code = 1
            self.bridge.finished.emit(code)

        threading.Thread(target=work, daemon=True).start()

    def stop(self) -> None:
        if self.stop_event:
            self.stop_event.set()
        self.stop_button.setEnabled(False)
        self.status.setText("stopping after the current step …")

    def on_finished(self, code: int) -> None:
        self.set_running(False)
        self.status.setText("stopped" if code == 0 else f"stopped (exit code {code}, see log)")

    def set_running(self, running: bool) -> None:
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        for field in (self.gateway, self.device, self.token, self.locator, self.jpeg,
                      self.poll, self.window_title, self.once):
            field.setEnabled(not running)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt name)
        self.stop()  # a job in progress stops before its next step
        super().closeEvent(event)


def main() -> int:
    app = QApplication([])
    panel = Panel()
    # JSON on the console, as in the command line. Started with pythonw (run_agent_ui.bat)
    # there is no console (sys.stderr is None): then only the panel shows the log.
    agent.phi = setup_logging(sys.stderr or open(os.devnull, "w"))
    handler = PanelLogHandler(panel.bridge)
    handler.addFilter(agent.phi)  # the panel gets the same PHI guard
    logging.getLogger().addHandler(handler)

    panel.resize(560, 700)
    screen = app.primaryScreen().availableGeometry()
    panel.move(screen.right() - panel.width() - 20, screen.top() + 40)  # beside the KIS, not over it
    panel.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
