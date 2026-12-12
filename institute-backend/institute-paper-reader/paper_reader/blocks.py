"""The pieces a page is read into, and the small geometry the other modules share.

The page reader (OCR) cuts a page into *blocks*: a paragraph of text, a formula, a picture. Each block has a rectangle on the page
(x0, y0, x1, y1 in pixels, y grows downwards) and, for text and formulas, the text the model read. Everything after this file works on
a list of blocks in reading order and never needs to know which model produced them.
"""
from dataclasses import dataclass, field

PICTURE_LABELS = {"image", "chart"}                      # blocks that are drawings, not text
FORMULA_LABELS = {"display_formula", "inline_formula"}
CROP_MARGIN = 4                                          # pixels of white kept around a picture cut out of a page (PdfPages.crop_png)


@dataclass
class Block:
    page: int                  # 0-based page number
    order: int                 # reading order inside the page
    label: str                 # what the layout model called it: text, image, display_formula, table, ...
    box: tuple[float, float, float, float]
    text: str = ""
    tokens: int = 0            # how long the model's answer was; a very long one may have been cut off
    ignore: str | None = None  # why the assembler ignores this block (set while cleaning), or None
    answer_box: bool = False   # this block is (part of) the empty "Answer:" box of a numerical question
    unverified: bool = False   # the PDF stores only part of what was read here as text: the rest is a picture, so it cannot be checked
    notes: list[str] = field(default_factory=list)   # doubts the reader itself has about this block; they become flags on its question

    @property
    def is_picture(self) -> bool:
        return self.label in PICTURE_LABELS

    @property
    def is_formula(self) -> bool:
        return self.label in FORMULA_LABELS


def area(box) -> float:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def overlap_area(a, b) -> float:
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def share_inside(small, big) -> float:
    """How much of `small` lies inside `big`: 0.0 (none) to 1.0 (all of it)."""
    return overlap_area(small, big) / (area(small) or 1)


def line_overlap(a, b) -> float:
    """How much two boxes share vertically (are on the same text line): 0.0 to 1.0, relative to the shorter box."""
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared / (min(a[3] - a[1], b[3] - b[1]) or 1)
