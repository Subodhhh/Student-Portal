"""Checking what the reader made against the PDF's own contents (only a typed PDF has any: a scan or a Word file does not).

Two checks, both ending in a flag in plain words that names the exact part:

  1. Text: for every text block, the letters and digits the reader wrote are counted and compared with the letters and digits the PDF
     itself stores under that block. Spaces, capitals, punctuation and maths symbols are ignored (a formula's symbols are written
     differently in LaTeX and in a PDF), so only a real difference in a letter or a digit is reported.
  2. Pictures: a picture is a plain copy of a page area, so what can go wrong is the cut. A drawn line or a letter of the PDF that runs
     past the picture's edge means part of the drawing was cut off.

Everything here works on plain text and rectangles (x0, y0, x1, y1 in pixels), so it needs no PDF library and is easy to test.
"""
import re
import unicodedata
from collections import Counter
from typing import Callable

from paper_reader import options
from paper_reader.blocks import CROP_MARGIN, Block, area, overlap_area
from paper_reader.numbering import question_number

Box = tuple[float, float, float, float]

# --- text ---
# LaTeX commands that are printed as plain letters in a PDF: "\cos" is the letters c, o, s there, so they must be counted.
FUNCTION_NAMES = {"sin", "cos", "tan", "cot", "sec", "csc", "cosec", "sinh", "cosh", "tanh", "log", "ln", "lim", "exp", "det", "min", "max", "arg", "gcd", "deg", "dim"}
LATEX_COMMAND = re.compile(r"\\([a-zA-Z]+)")
LATEX_STRUCTURE = re.compile(r"\\(?:begin|end)\{[^}]*\}(?:\{[^}]*\})?")    # \begin{array}{|c|c|}, \end{array}: no printed letters
DOUBLE_STRUCK = re.compile(r"\\mathbb\{([^}]*)\}")                                              # \mathbb{R} prints the letter R (the PDF stores it as R)
TABLE_TOKEN = re.compile(r"<(?:fcel|ecel|lcel|ucel|xcel|nl)>")                               # the model's table markup
MAX_LISTED = 8                                                                               # characters named in one flag

# --- pictures ---
CUT_TOLERANCE = 3                 # a line or letter may run this far past the picture's edge without it counting as cut
MIN_INSIDE = 0.3                  # something is "cut" only when at least this share of it is inside the picture (the rest is outside)


# ------------------------------------------------------------------ text

def characters_read(text: str) -> Counter:
    """How often each letter and digit occurs in what the reader wrote. LaTeX is reduced to what a PDF would print."""
    text = unicodedata.normalize("NFKC", TABLE_TOKEN.sub(" ", text))
    text = LATEX_STRUCTURE.sub(" ", DOUBLE_STRUCK.sub(r" \1 ", text))
    text = LATEX_COMMAND.sub(lambda m: m.group(1) if m.group(1) in FUNCTION_NAMES else " ", text)    # other commands (\frac, \sqrt ...) print no letters
    return _letters_and_digits(text)


def characters_in_pdf(text: str) -> Counter:
    """How often each letter and digit occurs in the text the PDF itself stores."""
    return _letters_and_digits(unicodedata.normalize("NFKC", text))


def _letters_and_digits(text: str) -> Counter:
    """Only A-Z and 0-9, capitals as small letters. Greek letters and symbols are not compared (LaTeX and PDFs write them differently)."""
    return Counter(c for c in text.lower() if c.isascii() and c.isalnum())


def _listed(counter: Counter) -> str:
    """The characters of a counter as plain text, e.g. "5, 6, a". A long list ends with "..."."""
    items = sorted(counter.elements())
    shown = ", ".join(items[:MAX_LISTED])
    return shown + (", ..." if len(items) > MAX_LISTED else "")


def difference(reading: str, own_text: str) -> str | None:
    """None when the letters and digits match exactly; otherwise one sentence saying what differs."""
    read, pdf = characters_read(reading), characters_in_pdf(own_text)
    if sum(pdf.values()) * 2 < sum(read.values()):
        return None     # shortcut: the PDF stores under half of it as text (the rest is drawn as pictures), so it cannot be compared
    missing, extra = pdf - read, read - pdf                 # in the PDF but not read / read but not in the PDF
    if not missing and not extra:
        return None
    sentences = ["does not match the PDF."]
    if missing:
        sentences.append(f"The PDF has {_listed(missing)} that the reading lacks.")
    if extra:
        sentences.append(f"The reading has {_listed(extra)} that the PDF lacks.")
    return " ".join(sentences)


def part_name(b: Block, text: str) -> str:
    """What the block became, in words staff know: "Question text", "Option B", "Options A, B", "Table", "Equation"."""
    math = options.is_math(b, text)
    readable, found = options.find_labels(text, math)
    if found:
        labels = [label for _, _, label in found]
        names = f"option {labels[0]}" if len(labels) == 1 else "options " + ", ".join(labels)
        if readable[:found[0][0]].strip():                  # question text printed before the first letter, in the same block
            return "Question text and " + names
        return names[0].upper() + names[1:]
    if text.lstrip().startswith(options.TABLE_MARK):
        return "Table"
    return "Equation" if b.is_formula else "Question text"


def text_flags(blocks: list[Block], text_under: Callable[[Block], str]) -> list[str]:
    """One flag for every text block whose letters and digits differ from the PDF's own text under it.
    A block with no PDF text under it (a scan, or text inside a picture) is skipped: there is nothing to compare with."""
    flags = []
    for b in blocks:
        if b.ignore or b.is_picture or not b.text.strip():
            continue
        own = text_under(b)
        if not own.strip():
            continue
        problem = difference(b.text, own)
        if problem:
            flags.append(f"{part_name(b, b.text)} {problem}")
    return list(dict.fromkeys(flags))                      # the same sentence once


MIN_READ_CHARACTERS = 6           # a tiny piece of text ("A", "(1)") is not worth judging
TYPED_MIN_CHARACTERS = 20          # a title or a heading may be typed on a page whose questions are pictures: only longer text proves a typed page
NO_TEXT_SHARE = 0.2               # the PDF holds under this share of what was read: the area is a picture (a chemical structure, a table image)


REACTION_ARROW = re.compile(r"\\x(?:right|left)arrow|\\rightleftharpoons|\\longrightarrow")      # a reaction scheme: its atoms are drawn above and below the line


def keep_unreadable_text_as_pictures(blocks: list[Block], text_under: Callable[[Block], str], has_text: Callable[[int], bool]) -> None:
    """Text or a formula the model read from an area where the PDF stores (almost) no text is a picture inside the PDF: a chemical
    structure, a reaction scheme, a table pasted as an image. A line of LaTeX cannot hold such a drawing (atoms printed above or below the
    chain are lost), so the block becomes a picture. When the PDF holds some text there, but under half of what was read, the block is
    only marked `unverified` and the whole question will be shown as a picture (question.py).
    This is judged only on a page that is mostly typed (at least two blocks match the PDF's own text): on a scanned or pasted-picture
    page nothing can be checked, which the scan note already says. There a block is a picture only if it is a reaction scheme."""
    seen = []                                                           # (block, characters read, characters in the PDF) of every readable text block
    for b in blocks:
        if b.ignore or b.is_picture or not has_text(b.page):
            continue
        read = sum(characters_read(b.text).values())
        if read >= MIN_READ_CHARACTERS:
            seen.append((b, read, sum(characters_in_pdf(text_under(b)).values())))
    typed_pages = {page for page in {b.page for b, _, _ in seen} if sum(1 for b, r, p in seen if b.page == page and r >= TYPED_MIN_CHARACTERS and p * 2 >= r) >= 2}
    for b, read, pdf in seen:
        names_something = question_number(b.text) is not None or options.find_labels(b.text, options.is_math(b, b.text))[1]
        if pdf >= NO_TEXT_SHARE * read and pdf * 2 >= read:
            continue                                                    # the PDF confirms most of it
        scheme = REACTION_ARROW.search(b.text) is not None and pdf < NO_TEXT_SHARE * read
        if (scheme or (b.page in typed_pages and pdf < NO_TEXT_SHARE * read)) and not names_something:
            b.label, b.text, b.tokens = "image", "", 0                    # no note: a picture of it is exact, so there is nothing to doubt
        elif b.page in typed_pages:
            b.unverified = True


# ------------------------------------------------------------------ pictures

def cut_off_edges(picture: Box, pdf_objects: list[Box]) -> list[str]:
    """The edges ("left", "right", "top", "bottom") that a drawn line, shape or letter of the PDF runs past while mostly lying inside.
    `pdf_objects` are the rectangles of the page's lines, shapes and letters. Objects bigger than the picture (page rules, borders of a
    table) are not part of this drawing and are skipped."""
    x0, y0, x1, y1 = picture[0] - CROP_MARGIN, picture[1] - CROP_MARGIN, picture[2] + CROP_MARGIN, picture[3] + CROP_MARGIN
    edges = set()
    for obj in pdf_objects:
        if obj[2] - obj[0] > x1 - x0 or obj[3] - obj[1] > y1 - y0:
            continue
        inside = overlap_area(obj, (x0, y0, x1, y1)) / (area(obj) or 1)
        if not MIN_INSIDE <= inside < 1:
            continue                                        # fully inside, fully outside, or only touching
        if obj[0] < x0 - CUT_TOLERANCE:
            edges.add("left")
        if obj[2] > x1 + CUT_TOLERANCE:
            edges.add("right")
        if obj[1] < y0 - CUT_TOLERANCE:
            edges.add("top")
        if obj[3] > y1 + CUT_TOLERANCE:
            edges.add("bottom")
    return [e for e in ("left", "right", "top", "bottom") if e in edges]


def add_picture_notes(blocks: list[Block], objects_of_page: Callable[[int], list[Box]]) -> None:
    """Adds a note (it becomes a flag on the question) to every picture that may be cut off."""
    for b in blocks:
        if not b.is_picture or b.ignore:
            continue
        edges = cut_off_edges(b.box, objects_of_page(b.page))
        if edges:
            b.notes.append(f"The picture may be cut off: a line or letter of the drawing in the PDF runs past its {' and '.join(edges)} edge.")
