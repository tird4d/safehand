"""UI tree locator: finds controls through Windows UI Automation (pywinauto).

Secondary locator in the final design (M3): it needs a real UI tree, which a
Citrix/RDP session does not give us. Here it is also the first locator we
build, because it is exact and lets us test the engine end to end.

The calling process must be DPI-aware (see agent/main.py), so the
rectangles here are physical pixels, the same as mouse coordinates.
"""

from __future__ import annotations

from pywinauto import Desktop

from agent.locators.base import Match, ReadResult, Target


class UiaLocator:
    name = "uia"

    def __init__(self, window_title: str = "Mini-KIS", timeout_s: float = 20) -> None:
        self.window = Desktop(backend="uia").window(title=window_title)
        self.window.wait("visible", timeout=timeout_s)

    def focus(self) -> None:
        """Bring the KIS window to the front, so clicks land on it."""
        self.window.set_focus()

    # ---------- Locator interface ----------

    def find(self, target: Target) -> Match | None:
        ctrl = self._control_for(target)
        if ctrl is None:
            return None
        x, y = ctrl.rectangle().mid_point()
        return Match(x=x, y=y, confidence=1.0)

    def read(self, target: Target) -> ReadResult | None:
        ctrl = self._by_name(target.value)
        if ctrl is None:
            return None
        if target.kind == "list":
            # One line per list row; a ListItem's UIA Name is its text.
            text = "\n".join(item.element_info.name for item in ctrl.children())
        else:
            text = ctrl.get_value()
        return ReadResult(text=text, confidence=1.0)

    def popup_texts(self) -> list[str] | None:
        # Qt shows a QMessageBox as a "Window" *inside* the main window.
        for ctrl in self._controls():
            if ctrl.element_info.control_type == "Window":
                return [c.element_info.name for c in ctrl.descendants() if c.element_info.name]
        return None

    # ---------- helpers ----------

    def _controls(self) -> list:
        try:
            return self.window.descendants()
        except Exception:
            # The UI changed while we walked the tree (e.g. a dialog closed).
            # Treat it as "not found yet"; the caller polls again.
            return []

    def _by_name(self, name: str):
        """Match the UIA Name (= Qt accessible name), not the control's text.

        See mini_kis/check_common.py: child_window(title=...) would match an
        Edit's *value*, so an empty field could never be found.
        """
        for ctrl in self._controls():
            if ctrl.element_info.name == name:
                return ctrl
        return None

    def _control_for(self, target: Target):
        if target.kind in ("label", "list"):
            return self._by_name(target.value)
        # kind "text": a control that *shows* this text. For a button that is
        # its name; for a value field (like the status bar) it is its value.
        for ctrl in self._controls():
            info = ctrl.element_info
            if info.name == target.value:
                return ctrl
            if info.control_type == "Edit" and _value(ctrl) == target.value:
                return ctrl
        return None


def _value(ctrl) -> str | None:
    try:
        return ctrl.get_value()
    except Exception:
        return None
