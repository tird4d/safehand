"""Real mouse and keyboard input, like a person at the desk.

Why not UIA's invoke() / set_edit_text()? Inside Citrix/RDP there is no UI
tree, only pixels: the agent can only move the mouse and press keys. Using
real input for every locator keeps the action path the same for OCR and UIA.
"""

from __future__ import annotations

from typing import Callable

from pywinauto import keyboard, mouse

# pywinauto's send_keys gives these characters a special meaning
# (e.g. "^" = Ctrl, "+" = Shift). Wrapping one in braces types it literally.
_SPECIAL = set("{}+^%~()")

# Select all text in a field with navigation keys only: go to the end
# (Ctrl+End for multi-line, End for one line), then select back to the start
# (Ctrl+Shift+Home, Shift+Home). Why not Ctrl+A? It is a letter shortcut, and
# with a non-Latin keyboard layout (here: Persian) Qt ignores it, so new text
# was *added* to the old text. Navigation keys work in every layout.
SELECT_ALL = "^{END}{END}^+{HOME}+{HOME}"


def escape_keys(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join("{%s}" % ch if ch in _SPECIAL else ch for ch in text)


class InputDriver:
    def __init__(self, focus_window: Callable[[], None]) -> None:
        # Called before every click: a click on a covered window would land
        # on whatever app is in front of it.
        self._focus_window = focus_window

    def click(self, x: int, y: int) -> None:
        self._focus_window()
        mouse.click(coords=(x, y))

    def replace_text(self, text: str) -> None:
        """Replace the text of the focused field: select all, then type."""
        keyboard.send_keys(SELECT_ALL)
        if text == "":
            keyboard.send_keys("{DEL}")
            return
        keyboard.send_keys(
            escape_keys(text), pause=0.005, with_spaces=True, with_tabs=True, with_newlines=True
        )
