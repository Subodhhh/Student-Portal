"""Cutting the printed options of a question into one picture each, by looking at the white gaps between them.

The layout model gives all the options of a question as ONE box ("A) ... B) ... C) ... D) ..."), so a picture of each option has to be
found in the page picture itself:
  * options stacked one per line, or wrapping onto several lines:  rows of ink separated by white lines,
  * options in a row or in a grid (A B / C D):                       columns of ink separated by a white vertical gap, then rows in each column.
It works only when the options are laid out evenly (every option the same number of lines); otherwise it says so (returns None) and the
caller shows one picture of the whole question instead. Nothing here is guessed: a cut that does not divide evenly is refused.
"""
from PIL import Image

INK = 160              # a grey level below this is ink
LINE_GAP = 3           # rows: this many blank pixel rows end a line of text
COLUMN_GAP = 24        # columns: this many blank pixel columns end a column of options (wider than the gap between two words)
MARGIN = 4             # pixels of white kept around a cut option


def _runs(mask: Image.Image, down: bool, gap: int) -> list[tuple[int, int]]:
    """The stretches (start, end) of rows (down=True) or columns that hold ink, with blank stretches shorter than `gap` skipped over."""
    size = mask.height if down else mask.width
    runs: list[tuple[int, int]] = []
    start = last = None
    for i in range(size):
        line = mask.crop((0, i, mask.width, i + 1) if down else (i, 0, i + 1, mask.height))
        if line.getbbox() is None:
            continue
        if start is not None and i - last - 1 >= gap:        # enough blank lines since the last ink: the previous stretch has ended
            runs.append((start, last + 1))
            start = None
        start = i if start is None else start
        last = i
    if start is not None:
        runs.append((start, last + 1))
    return runs


def split(page: Image.Image, box: tuple, count: int) -> list[tuple] | None:
    """The boxes (x0, y0, x1, y1 on the page, in reading order A, B, C ...) of `count` options printed inside `box`; None when the
    region does not divide evenly into that many options."""
    x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
    mask = page.crop((x0, y0, int(box[2]), int(box[3]))).convert("L").point(lambda v: 255 if v < INK else 0)
    columns = _runs(mask, False, COLUMN_GAP)
    if not columns or count < 1 or count % len(columns):
        return None
    rows = count // len(columns)                                  # options one below the other in each column
    cells: list[list[tuple]] = []
    for left, right in columns:
        lines = _runs(mask.crop((left, 0, right, mask.height)), True, LINE_GAP)
        if not lines or len(lines) % rows:
            return None
        lines_each = len(lines) // rows                           # an option may wrap onto several lines, but every option the same number
        cells.append([(left, lines[r * lines_each][0], right, lines[(r + 1) * lines_each - 1][1]) for r in range(rows)])
    return [(x0 + a - MARGIN, y0 + b - MARGIN, x0 + c + MARGIN, y0 + d + MARGIN)
            for a, b, c, d in (cells[c][r] for r in range(rows) for c in range(len(columns)))]
