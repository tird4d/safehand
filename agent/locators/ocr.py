"""OCR locator (primary): finds things in a screenshot, like a person looking.

It uses only two things from Windows: the KIS window's position and its
pixels. No UI tree, so it also works inside Citrix/RDP, where the KIS is
just a picture.

Pipeline for every look at the screen:
  screenshot of the window
  -> (optional) JPEG compression, to simulate Citrix
  -> grayscale, upscale 3x, threshold (black text on white)
  -> Tesseract (deu+eng), words with bounding boxes and confidence
  -> boxes scaled back to screenshot pixels, + window position = screen pixels

How a field is found: find the label text ("Patient-ID:"), then the white
box next to it (right or below). Editable fields are white (255), the window
background is grey (240), so "the field is the white box next to the label".
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path

import pytesseract
from PIL import Image, ImageGrab, ImageStat
from pywinauto import Desktop

from agent.locators.base import Match, ReadResult, Target

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TESSERACT_CMD = os.environ.get("TESSERACT_CMD", r"C:\Program Files\Tesseract-OCR\tesseract.exe")
TESSDATA_DIR = os.environ.get("TESSDATA_DIR", str(PROJECT_ROOT / "tessdata"))

# Preprocessing found by trying variants on Mini-KIS screenshots: 3x / 130
# read every label, button and umlaut; 150 lost "Müller" next to a popup.
# M5 (eval) measures this properly.
SCALE = 3
THRESHOLD = 130

WHITE = 246  # a 3x3 area this bright (on average) is "inside a field"
FRAME = 200  # a pixel this dark is a frame line (or text)
MAX_GAP = 2  # non-white pixels in a row that still count as "inside the field"
MIN_TOLERANT_LENGTH = 4  # shorter UI words must match exactly, see same_word()
MAX_SCAN = 400  # how far (pixels) to look for a field next to its label
INK = 128  # a pixel this dark is "something is written here"


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom


@dataclass(frozen=True)
class Word:
    text: str
    box: Box  # in screenshot pixels
    conf: float  # 0..1
    line: tuple[int, int, int]  # Tesseract (block, paragraph, line): same = one phrase


# ---------- OCR ----------


def ocr_words(image: Image.Image, preprocess: bool = True) -> list[Word]:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
    os.environ["TESSDATA_PREFIX"] = TESSDATA_DIR
    scale = SCALE if preprocess else 1
    img = image.convert("L")
    if preprocess:
        # Tesseract is trained on print-size text: screen text (13 px high)
        # is too small, so make it bigger, then pure black on white.
        img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
        img = img.point(lambda p: 255 if p > THRESHOLD else 0)
    # psm 11 = "sparse text": a UI is not a page of prose. It splits text at
    # large gaps, so a button and the field next to it are separate phrases.
    data = pytesseract.image_to_data(
        img, lang="deu+eng", config="--psm 11", output_type=pytesseract.Output.DICT
    )
    words = []
    for i, text in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if not text.strip() or conf < 0:
            continue
        left, top = data["left"][i] // scale, data["top"][i] // scale
        box = Box(left, top, left + data["width"][i] // scale, top + data["height"][i] // scale)
        line = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        words.append(Word(text.strip(), box, conf / 100, line))
    return words


def phrases(words: list[Word]) -> list[list[Word]]:
    groups: dict[tuple, list[Word]] = {}
    for w in words:
        groups.setdefault(w.line, []).append(w)
    return list(groups.values())


def text_of(words: list[Word]) -> str:
    return " ".join(w.text for w in words)


def box_of(words: list[Word]) -> Box:
    return Box(min(w.box.left for w in words), min(w.box.top for w in words),
               max(w.box.right for w in words), max(w.box.bottom for w in words))


def confidence(words: list[Word]) -> float:
    """The weakest word decides: one misread word can change the meaning.

    Lone punctuation ("-", "·") is ignored: OCR is often unsure about it, and
    it can never be a name, an ID or a medical fact.
    """
    meaningful = [w for w in words if any(ch.isalnum() for ch in w.text)] or words
    return min(w.conf for w in meaningful)


# ---------- finding text ----------


def same_word(seen: str, wanted: str) -> bool:
    """Does an OCR word match a word of UI text (a label, button or status)?

    OCR mostly *swaps* a character ("gedffnet" for "geöffnet", "Offnen" for
    "Öffnen"); it rarely adds or drops one. So: same length, at most one
    different character. Adding a letter can change the meaning
    ("Ungespeichert" is not "Gespeichert"), so that never matches.
    Words with digits must match exactly: "P-1042" is never "P-1043".
    Short words get no tolerance ("OK" must be "OK").
    This is only for finding UI text, never for patient data: the identity
    check is always exact (see agent/engine/guardrails.py).
    """
    if seen == wanted:
        return True
    if any(ch.isdigit() for ch in wanted) or len(wanted) < MIN_TOLERANT_LENGTH:
        return False
    return len(seen) == len(wanted) and sum(a != b for a, b in zip(seen, wanted)) <= 1


def same_words(seen: list[Word], wanted: list[str]) -> bool:
    return len(seen) == len(wanted) and all(same_word(s.text, w) for s, w in zip(seen, wanted))


def find_text(words: list[Word], text: str) -> list[Word] | None:
    """A phrase that is this text, as a whole: "Gespeichert" must not match
    "Gespeicherte Briefe:". Two matches = ambiguous = not found."""
    hits = [p for p in phrases(words) if same_words(p, text.split())]
    return hits[0] if len(hits) == 1 else None


def find_label(words: list[Word], label: str) -> list[Word] | None:
    """The label's words, e.g. "Patient-ID" is shown as "Patient-ID:".

    OCR often drops or changes small punctuation, so the colon is not
    required. But if several phrases match (the letter itself may start with
    "Entlassbrief"), only the ones that end with ":" count.
    """
    wanted = label.split()
    hits = []
    for p in phrases(words):
        head = p[: len(wanted)]
        stripped = [Word(w.text.rstrip(":;.,"), w.box, w.conf, w.line) for w in head]
        if same_words(stripped, wanted):
            hits.append(head)
    if len(hits) > 1:
        hits = [h for h in hits if h[-1].text.endswith(":")]
    return hits[0] if len(hits) == 1 else None


# ---------- fields: pixels ----------


def _inside(gray: Image.Image, x: int, y: int) -> bool:
    return 0 <= x < gray.width and 0 <= y < gray.height


def _dark(gray: Image.Image, x: int, y: int) -> bool:
    return _inside(gray, x, y) and gray.getpixel((x, y)) <= FRAME


def _white_area(gray: Image.Image, x: int, y: int) -> bool:
    """Is the 3x3 area around (x, y) white on average? The average ignores
    single noisy pixels, which JPEG (Citrix) adds around text and lines."""
    if not (_inside(gray, x - 1, y - 1) and _inside(gray, x + 1, y + 1)):
        return False
    return ImageStat.Stat(gray.crop((x - 1, y - 1, x + 2, y + 2))).mean[0] >= WHITE


def _white(gray: Image.Image, x: int, y: int) -> bool:
    return _inside(gray, x, y) and gray.getpixel((x, y)) >= WHITE


def _run(gray: Image.Image, x: int, y: int, dx: int, dy: int) -> int:
    """How far the white area goes from (x, y) in direction (dx, dy).

    Up to MAX_GAP non-white pixels in a row are skipped (JPEG noise); more
    than that is the edge of the field.
    """
    last_white, i = 0, 1
    while i - last_white <= MAX_GAP and i < 4000:
        if _white(gray, x + dx * i, y + dy * i):
            last_white = i
        i += 1
    return last_white


def _frame_next_to(gray: Image.Image, x: int, y: int, dx: int, dy: int) -> bool:
    """Is there a dark frame line within 3 pixels beyond (x, y)?"""
    return any(_dark(gray, x + dx * i, y + dy * i) for i in range(1, 4))


def field_box(gray: Image.Image, label: Box, position: str) -> Box | None:
    """The white box next to a label, or None (e.g. a read-only value field)."""
    if position == "right":
        x, y = label.right, label.center[1]
        dx, dy = 1, 0
    else:  # below: look down from just inside the label's left edge
        x, y = label.left + label.height, label.bottom
        dx, dy = 0, 1
    # Walk away from the label until we cross a dark frame line with white
    # behind it. Dark text with grey behind it (a read-only value) is not a field.
    for _ in range(MAX_SCAN):
        x, y = x + dx, y + dy
        if _dark(gray, x, y) and _white_area(gray, x + 2 * dx, y + 2 * dy):
            x, y = x + 2 * dx, y + 2 * dy
            break
    else:
        return None
    # (x, y) is just inside the frame. Measure the box along its padding: the
    # white column/row right next to the frame, where there is never text.
    if position == "right":
        left = x - _run(gray, x, y, -1, 0)
        top, bottom = y - _run(gray, left, y, 0, -1), y + _run(gray, left, y, 0, 1)
        right = left + _run(gray, left, top, 1, 0)
    else:
        top = y - _run(gray, x, y, 0, -1)
        left, right = x - _run(gray, x, top, -1, 0), x + _run(gray, x, top, 1, 0)
        bottom = top + _run(gray, left, top, 0, 1)
    if right - left < 10 or bottom - top < 10:
        return None  # too small to be a field: probably noise
    # Trust the box only if all four sides end at a frame line. A box cut
    # short by noise could hide text (e.g. a saved letter in the list).
    # Checked in the middle of each side: the corners are rounded and lighter.
    mid_x, mid_y = (left + right) // 2, (top + bottom) // 2
    sides = [(left, mid_y, -1, 0), (right, mid_y, 1, 0), (mid_x, top, 0, -1), (mid_x, bottom, 0, 1)]
    if not all(_frame_next_to(gray, *side) for side in sides):
        return None
    return Box(left, top, right, bottom)


def has_ink(gray: Image.Image, box: Box) -> bool:
    """Is anything dark inside the box (ignoring a small border)?"""
    crop = gray.crop((box.left + 3, box.top + 3, box.right - 3, box.bottom - 3))
    return crop.getextrema()[0] < INK


# ---------- fields: words ----------


def words_in(words: list[Word], box: Box) -> list[Word]:
    return [w for w in words if box.contains(*w.box.center)]


def value_right_of(words: list[Word], label: list[Word]) -> list[Word]:
    """For read-only values without a white box (e.g. "Name: Anna Müller"):
    the words after the label in its phrase, else the nearest phrase to the
    right on the same row."""
    for p in phrases(words):
        if p[: len(label)] == label and len(p) > len(label):
            return p[len(label):]
    lb = box_of(label)
    row = [p for p in phrases(words)
           if box_of(p).left > lb.right and lb.top <= box_of(p).center[1] <= lb.bottom]
    return min(row, key=lambda p: box_of(p).left) if row else []


def _may_continue_below(words: list[Word], box: Box | None) -> bool:
    """Does the text reach the bottom of its box (less than two lines free)?"""
    if box is None or not words:
        return False
    lowest = max(words, key=lambda w: w.box.bottom)
    return box.bottom - lowest.box.bottom < 2 * lowest.box.height


def join_lines(words: list[Word]) -> str:
    """Words -> text: same height = same line, top to bottom, left to right."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.box.center[1]):
        if lines and abs(w.box.center[1] - lines[-1][0].box.center[1]) < w.box.height / 2:
            lines[-1].append(w)
        else:
            lines.append([w])
    return "\n".join(text_of(sorted(line, key=lambda w: w.box.left)) for line in lines)


# ---------- the locator ----------


def jpeg(image: Image.Image, quality: int) -> Image.Image:
    """Simulate Citrix: it sends the screen as compressed images."""
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=quality)
    return Image.open(io.BytesIO(buf.getvalue()))


class OcrLocator:
    name = "ocr"

    def __init__(
        self,
        window_title: str = "Mini-KIS",
        jpeg_quality: int | None = None,
        preprocess: bool = True,
        popup_title: str = "Hinweis",
        timeout_s: float = 20,
    ) -> None:
        # backend "win32" = only the top-level window (position, focus),
        # never the controls inside it.
        self.window = Desktop(backend="win32").window(title=window_title)
        self.window.wait("visible", timeout=timeout_s)
        self.jpeg_quality = jpeg_quality
        self.preprocess = preprocess
        self.popup_title = popup_title
        self._origin = (0, 0)

    def focus(self) -> None:
        self.window.set_focus()

    def screenshot(self) -> Image.Image:
        # The client area only: the window rectangle includes an invisible
        # ~8 px border, and the screenshot would contain whatever is behind
        # it (OCR read it as a stray "u" in front of "Gespeichert").
        r = self.window.wrapper_object().client_area_rect()
        self._origin = (r.left, r.top)
        image = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
        if self.jpeg_quality:
            image = jpeg(image, self.jpeg_quality)
        return image

    def _look(self) -> tuple[Image.Image, list[Word]]:
        image = self.screenshot()
        return image.convert("L"), ocr_words(image, self.preprocess)

    def _match(self, box: Box, conf: float) -> Match:
        x, y = box.center
        return Match(self._origin[0] + x, self._origin[1] + y, conf)

    # ---------- Locator interface ----------

    def find(self, target: Target) -> Match | None:
        gray, words = self._look()
        if target.kind == "text":
            hit = find_text(words, target.value)
            return self._match(box_of(hit), confidence(hit)) if hit else None
        label = find_label(words, target.value)
        if label is None:
            return None
        box = field_box(gray, box_of(label), target.field)
        # No white box = nothing we could click into.
        return self._match(box, confidence(label)) if box else None

    def read(self, target: Target) -> ReadResult | None:
        gray, words = self._look()
        label = find_label(words, target.value)
        if label is None:
            return None
        box = field_box(gray, box_of(label), target.field)
        if box is not None:
            inside = words_in(words, box)
            if not inside:
                # Empty only if the box really is blank. Ink but no words =
                # OCR failed to read something: unsure, not "empty".
                return ReadResult("", 0.0 if has_ink(gray, box) else 1.0)
        elif target.field == "right":
            inside = value_right_of(words, label)
            if not inside:
                return None
        else:
            return None
        conf = confidence(inside)
        if target.kind == "list" and _may_continue_below(inside, box):
            # Rows down to the bottom edge: the list may scroll, and rows we
            # cannot see could hold what we look for. Unsure, not "absent".
            conf = 0.0
        return ReadResult(join_lines(inside), conf)

    def popup_texts(self) -> list[str] | None:
        # A popup is recognised by its title. A popup with another title is
        # invisible here, but it still blocks the KIS: the next wait times out
        # and the job ends in needs_review. Safe, just not as fast.
        _, words = self._look()
        if not any(w.text == self.popup_title for w in words):
            return None
        return [text_of(p) for p in phrases(words)]
