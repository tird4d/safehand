"""OCR locator logic without a screen: hand-made words and drawn images.

The last test runs real Tesseract on a rendered image (skipped if missing).
"""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from agent.locators import ocr
from agent.locators.ocr import Box, Word


def word(text: str, left: int, top: int, line: int, width: int = 60, conf: float = 0.95) -> Word:
    return Word(text, Box(left, top, left + width, top + 13), conf, (1, 1, line))


SCREEN = [
    word("Patient-ID:", 20, 30, 1), word("P-1042", 120, 30, 1),
    word("Öffnen", 360, 30, 2),
    word("Name:", 30, 105, 3), word("Anna", 160, 105, 4, width=40), word("Müller", 205, 105, 4),
    word("Gespeicherte", 20, 530, 5), word("Briefe:", 120, 530, 5),
    word("Gespeichert", 0, 735, 6),
]


def test_find_text_needs_the_whole_phrase():
    assert ocr.text_of(ocr.find_text(SCREEN, "Gespeichert")) == "Gespeichert"
    assert ocr.find_text(SCREEN, "Gespeicherte") is None  # only part of a phrase


def test_ui_text_tolerates_small_ocr_errors_but_not_in_numbers():
    assert ocr.same_word("gedffnet", "geöffnet")  # seen in a JPEG-90 screenshot
    assert ocr.same_word("Offnen", "Öffnen")
    assert not ocr.same_word("P-1043", "P-1042")  # digits: exact only
    assert not ocr.same_word("OX", "OK")  # short words: no tolerance
    assert not ocr.same_word("Ungespeichert", "Gespeichert")  # an added letter can flip the meaning
    assert not ocr.same_word("gedffnef", "geöffnet")  # two errors: too many
    status = [word("Patient", 0, 836, 1), word("P-1042", 70, 836, 1), word("gedffnet", 140, 836, 1)]
    assert ocr.find_text(status, "Patient P-1042 geöffnet") is not None
    assert ocr.find_text(status, "Patient P-1043 geöffnet") is None


def test_find_text_ambiguous_is_not_found():
    assert ocr.find_text(SCREEN + [word("Öffnen", 500, 400, 9)], "Öffnen") is None


def test_find_label_with_or_without_colon():
    assert ocr.text_of(ocr.find_label(SCREEN, "Gespeicherte Briefe")) == "Gespeicherte Briefe:"
    assert ocr.find_label([word("Patient-ID", 20, 30, 1)], "Patient-ID") is not None  # OCR lost ":"


def test_find_label_prefers_the_colon_when_ambiguous():
    label = word("Entlassbrief:", 20, 215, 7)
    letter_line = word("Entlassbrief", 25, 250, 8)  # first line of the letter
    assert ocr.find_label([label, letter_line], "Entlassbrief") == [label]
    no_colon = word("Entlassbrief", 20, 215, 7)
    assert ocr.find_label([no_colon, letter_line], "Entlassbrief") is None  # ambiguous


def test_value_right_of_label():
    name = ocr.find_label(SCREEN, "Name")
    assert ocr.text_of(ocr.value_right_of(SCREEN, name)) == "Anna Müller"
    pid = ocr.find_label(SCREEN, "Patient-ID")
    assert ocr.text_of(ocr.value_right_of(SCREEN, pid)) == "P-1042"  # same phrase, not "Öffnen"


def test_confidence_ignores_lone_punctuation():
    row = [word("JOB-1", 25, 105, 1, conf=0.92), word("-", 90, 105, 1, conf=0.5)]
    assert ocr.confidence(row) == 0.92
    assert ocr.confidence(row + [word("Müller", 120, 105, 1, conf=0.6)]) == 0.6


def test_list_rows_down_to_the_bottom_may_continue():
    box = Box(20, 100, 900, 250)
    assert not ocr._may_continue_below([word("JOB-1", 25, 105, 1)], box)
    assert ocr._may_continue_below([word("JOB-1", 25, 105, 1), word("JOB-2", 25, 230, 2)], box)


def test_join_lines_orders_words():
    words = [word("zwei", 80, 50, 2), word("Zeile", 10, 50, 2), word("eins", 10, 20, 1)]
    assert ocr.join_lines(words) == "eins\nZeile zwei"


def grey_window_with_field(position: str) -> tuple[Image.Image, Box]:
    """Grey background (240), a label box, and a framed white field."""
    img = Image.new("L", (400, 300), 240)
    d = ImageDraw.Draw(img)
    label = Box(20, 20, 100, 33)
    d.rectangle((label.left, label.top, label.right, label.bottom), fill=0)  # "text"
    field = (120, 15, 380, 40) if position == "right" else (20, 50, 380, 250)
    d.rectangle(field, fill=255, outline=170)
    d.rectangle((field[0] + 10, field[1] + 8, field[0] + 60, field[1] + 18), fill=0)  # text inside
    return img, label


@pytest.mark.parametrize("position, expected", [
    ("right", Box(121, 16, 379, 39)),
    ("below", Box(21, 51, 379, 249)),
])
def test_field_box_finds_the_white_box(position, expected):
    img, label = grey_window_with_field(position)
    assert ocr.field_box(img, label, position) == expected


def test_no_white_box_means_no_field():
    img = Image.new("L", (400, 100), 240)  # read-only value: no white box
    assert ocr.field_box(img, Box(20, 20, 100, 33), "right") is None


def test_has_ink():
    img = Image.new("L", (100, 100), 255)
    box = Box(0, 0, 99, 99)
    assert not ocr.has_ink(img, box)
    ImageDraw.Draw(img).line((50, 20, 50, 80), fill=0)
    assert ocr.has_ink(img, box)


def test_jpeg_keeps_size():
    img = Image.new("RGB", (50, 40), (240, 240, 240))
    assert ocr.jpeg(img, 20).size == (50, 40)


FONT = Path(r"C:\Windows\Fonts\segoeui.ttf")


@pytest.mark.skipif(not (Path(ocr.TESSERACT_CMD).exists() and FONT.exists()), reason="needs Tesseract + Segoe UI")
def test_real_tesseract_reads_a_rendered_label():
    img = Image.new("RGB", (500, 60), (240, 240, 240))
    d = ImageDraw.Draw(img)
    d.text((20, 18), "Patient-ID:", font=ImageFont.truetype(str(FONT), 17), fill=(0, 0, 0))
    d.text((300, 18), "Öffnen", font=ImageFont.truetype(str(FONT), 17), fill=(0, 0, 0))
    words = ocr.ocr_words(img)
    label = ocr.find_label(words, "Patient-ID")
    assert label is not None
    assert ocr.find_text(words, "Öffnen") is not None
    assert 15 <= label[0].box.left <= 25  # boxes are scaled back to screenshot pixels
