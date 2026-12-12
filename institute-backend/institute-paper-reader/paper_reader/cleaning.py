"""Cleaning the blocks before questions are built: marking what must be ignored.

Four things are ignored, each for a reason the model cannot know (and one kind of label is cut out of a text block):
  * an empty "Answer:" box of a numerical question (kept as a hint that the question is numerical, but it is not a picture of the question);
  * text the model also read from INSIDE a drawing (axis labels, circuit values): it belongs to the drawing, not to the question text;
  * a short label printed just outside a drawing ("R", "t(ms)", "Membrane potential (mV)"): also part of the drawing, so the drawing's
    box is widened to include it (the layout model draws such labels as separate text boxes);
  * formula numbers like "(1)" printed beside an equation.
Nothing is deleted: a block only gets `ignore` set, so the reason can be shown or counted.
"""
import re
from typing import Callable

from paper_reader.blocks import CROP_MARGIN, Block, share_inside
from paper_reader.missed import DRAWING_NOTE
from paper_reader.numbering import STYLES as NUMBER_STYLES, question_number

FULL_WIDTH_BRACKETS = str.maketrans({"（": "(", "）": ")", "［": "[", "］": "]"})
ANSWER_LABEL = re.compile(r"^\s*Answer\s*[:\.]?\s*$", re.I)
OPTION_LABEL_START = re.compile(r"^\s*\(?\s*[A-Ea-e]\s*\)?[\.\)]?(?:\s|$)")    # "(A)", "A)", "A." : never dropped, it names an option

EMPTY_BOX_MAX_HEIGHT, EMPTY_BOX_MIN_WIDTH = 130, 120      # pixels: an answer box is a low, wide rectangle ...
MOSTLY_BLACK = 0.9                                        # a picture cut out as a solid dark block is a bad crop, not a drawing
EMPTY_BOX_MAX_INK = 0.03                                  # ... that is almost all white
LABEL_BOX_MAX_HEIGHT = 200                                # a picture holding the "Answer:" label is an answer box if it is this low
INSIDE_DRAWING = 0.8                                      # a text block this much inside a drawing belongs to the drawing
ROMAN_LABEL_LINE = re.compile(r"^\s*(?:I{1,3}|IV|V)\s*$")                         # a line holding only "I", "II" ... (the rows of a pedigree)
ROMAN_LABEL_PREFIX = re.compile(r"^\s*(?:I{1,3}|IV|V)\s+(?=\(\s*[A-Ea-e]\s*\))")   # "II (A) Autosomal ...": the label before an option
LABEL_MAX_CHARS = 30                                      # a drawing's label is short: "R", "t(ms)", "Membrane potential (mV)"
LABEL_MARGIN = 40                                         # pixels: a label may sit this far outside the edge of its drawing


def clean(blocks: list[Block], ink: Callable[[Block], float]) -> None:
    """`ink(block)` = the share (0..1) of dark pixels in the block's picture of the page; used to tell an empty box from a drawing."""
    for b in blocks:
        b.text = (b.text or "").translate(FULL_WIDTH_BRACKETS)       # Chinese-style brackets some models write
    for b in blocks:
        _mark_answer_boxes(b, ink)
    for b in blocks:       # a drawing the reader added itself that came out as a black block would only mislead staff
        if b.is_picture and DRAWING_NOTE in b.notes and not b.ignore and ink(b) > MOSTLY_BLACK:
            b.ignore = "picture is mostly black"
            b.notes = ["A drawing was found here but its picture came out black, so it was left out. Add the picture by hand."]
    for b in blocks:       # the model read a question number twice: once alone ("Q.10") and once at the start of the question's own block
        if not (b.is_picture or b.ignore) and question_number(b.text) and not _after_number(b.text) and any(
                c is not b and c.page == b.page and not c.is_picture and question_number(c.text) == question_number(b.text)
                and _after_number(c.text) and share_inside(b.box, c.box) >= 0.5 for c in blocks):
            b.ignore = "duplicate question number"
    labels = [b for b in blocks if b.ignore == "Answer label"]
    for b in blocks:       # a low picture box around an "Answer:" label is the empty answer box
        if b.is_picture and not b.ignore and b.box[3] - b.box[1] < LABEL_BOX_MAX_HEIGHT and any(
                c.page == b.page and share_inside(c.box, b.box) >= 0.8 for c in labels):
            b.ignore, b.answer_box = "empty answer box", True
    drawings = [b for b in blocks if b.is_picture and not b.ignore]
    for b in blocks:
        if not (b.is_picture or b.ignore or b.is_formula) and any(d.page == b.page and share_inside(d.box, b.box) >= 0.9 for d in drawings):
            b.text = _without_figure_labels(b.text)          # the text block was drawn around a whole drawing: its row labels are in the text
    grown: dict[int, tuple] = {}         # drawing -> its box grown to hold its labels; applied after the loop so labels cannot chain outwards
    for b in blocks:
        if b.is_picture or b.ignore:
            continue
        if b.label == "formula_number" and not OPTION_LABEL_START.match(b.text):
            b.ignore = "formula number"
        elif not OPTION_LABEL_START.match(b.text) and any(d.page == b.page and share_inside(b.box, d.box) >= INSIDE_DRAWING for d in drawings):
            b.ignore = "text inside diagram"
        elif (drawing := _drawing_named_by(b, drawings)) is not None:
            b.ignore = "label of a diagram"
            if share_inside(b.box, _with_margin(drawing.box)) < INSIDE_DRAWING:       # printed outside the picture: widen the cut-out to hold it
                box = grown.get(id(drawing), drawing.box)
                grown[id(drawing)] = (min(box[0], b.box[0]), min(box[1], b.box[1]), max(box[2], b.box[2]), max(box[3], b.box[3]))
    for d in drawings:
        if id(d) in grown:
            d.box = grown[id(d)]
            d.notes.append("The picture was widened to include a label printed just outside it. Check that nothing else was included.")


def _after_number(text: str) -> str:
    """What follows the question number in the text ("" for a number standing alone)."""
    for style in NUMBER_STYLES.values():
        if found := style.match(text):
            return text[found.end():].strip()
    return text.strip()


def _mark_answer_boxes(b: Block, ink: Callable[[Block], float]) -> None:
    if b.is_picture:
        width, height = b.box[2] - b.box[0], b.box[3] - b.box[1]
        if height < EMPTY_BOX_MAX_HEIGHT and width > EMPTY_BOX_MIN_WIDTH and ink(b) < EMPTY_BOX_MAX_INK:
            b.ignore, b.answer_box = "empty answer box", True
    elif ANSWER_LABEL.match(b.text):
        b.ignore, b.answer_box = "Answer label", True


def _with_margin(box: tuple) -> tuple:
    """The box as the picture is cut out of the page: with a few pixels of white around it (see PdfPages.crop_png)."""
    return (box[0] - CROP_MARGIN, box[1] - CROP_MARGIN, box[2] + CROP_MARGIN, box[3] + CROP_MARGIN)


def _drawing_named_by(b: Block, drawings: list[Block]) -> Block | None:
    """The drawing a short piece of text names, when the text is printed just outside the drawing's edge: it is a label of a part of the
    drawing (an axis, a point), not the question. It is never the start of a question, an option letter, or a sentence. None otherwise."""
    text = b.text.strip()
    if not text or len(text) > LABEL_MAX_CHARS or text.endswith(("?", ".", ":")):
        return None
    if OPTION_LABEL_START.match(text) or any(style.match(text) for style in NUMBER_STYLES.values()):
        return None
    x0, y0, x1, y1 = b.box
    for d in drawings:
        near = (d.page == b.page and x0 - LABEL_MARGIN <= d.box[2] and d.box[0] - LABEL_MARGIN <= x1
                and y0 - LABEL_MARGIN <= d.box[3] and d.box[1] - LABEL_MARGIN <= y1)
        if near and (x1 - x0) <= (d.box[2] - d.box[0]):          # a label is narrower than the drawing it names
            return d
    return None


def _without_figure_labels(text: str) -> str:
    """Cuts the Roman-numeral row labels of a drawing ("I", "II") out of a text block that was drawn around the whole drawing."""
    lines = [ROMAN_LABEL_PREFIX.sub("", line) for line in text.split("\n") if not ROMAN_LABEL_LINE.match(line)]
    return "\n".join(lines)
