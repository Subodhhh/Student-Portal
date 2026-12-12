"""Finding what the layout model missed, from the PDF's own contents (a typed PDF stores its lines, shapes and text itself).

Three things are found:
  * the empty answer box of a numerical question, drawn as four thin lines (the layout model often does not see it);
  * a diagram the layout model did not see (for example a pedigree or a circuit drawn with lines only);
  * a piece of text the layout model did not see (for example the options printed beside a diagram).

Everything here works on plain rectangles (x0, y0, x1, y1) in pixels, one per drawn line, shape or piece of text, so it needs no PDF library
and is easy to test. A scanned paper or a Word file has no vector shapes and no text layer: nothing is found there and nothing changes
(the layout model alone is used).
"""
from paper_reader.blocks import Block, area, overlap_area
from paper_reader.numbering import question_number

Box = tuple[float, float, float, float]

# --- answer boxes (all sizes in pixels at 200 dpi: 1 point = 2.78 pixels) ---
THIN = 6                          # a drawn line is at most this thick
BOX_MIN_WIDTH, BOX_MAX_WIDTH = 100, 600
BOX_MIN_HEIGHT, BOX_MAX_HEIGHT = 20, 110
SAME_EDGE = 8                     # two lines "line up" when their ends are this close

# --- missed diagrams ---
JOIN_GAP = 30                     # shapes this close are parts of one drawing
MIN_DRAWING_WIDTH, MIN_DRAWING_HEIGHT = 120, 60
PAGE_RULE_SHARE = 0.6             # a thin line this wide (as a share of the page) is a page rule, not part of a drawing
ALREADY_SEEN = 0.4                # a drawing this much covered by a picture the layout model found is not "missed"
TEXT_COVERS = 0.6                 # a drawing this much covered by ONE text block of about its own size was read as text (a table, a fraction)
TEXT_SIZE_LIMIT = 1.5             # ... but a text block much bigger than the drawing (the pedigree AND its options in one block) did not read it

# --- missed text ---
COVER_MARGIN = 6                  # a character whose centre is this close to a block the layout model found counts as read by it
PAGE_MARGIN = 0.07                # text in the top or bottom 7% of the page is a running header or footer ("Page 1 of 4"), never a question
SAME_LINE = 0.5                   # two characters share a line when they overlap this much vertically ...
LINE_GAP = 40                     # ... and are no further apart than this many pixels (a bigger gap is another column)
SPACE_GAP = 0.25                  # a gap wider than this share of the text height is a space between words


def _is_horizontal_line(b: Box) -> bool:
    return b[3] - b[1] <= THIN and b[2] - b[0] >= BOX_MIN_WIDTH


def _is_vertical_line(b: Box) -> bool:
    return b[2] - b[0] <= THIN and b[3] - b[1] >= BOX_MIN_HEIGHT


def find_answer_boxes(shapes: list[Box]) -> list[Box]:
    """Empty rectangles that stand alone (an answer box). The cells of a table are rectangles too, but they touch each other: see find_table_cells."""
    return _split_boxes(_all_boxes(shapes))[0]


def find_table_cells(shapes: list[Box]) -> list[Box]:
    """Rectangles that touch another rectangle: the cells of a drawn table."""
    return _split_boxes(_all_boxes(shapes))[1]


def _all_boxes(shapes: list[Box]) -> list[Box]:
    """Every rectangle drawn with four thin lines: two horizontal lines one above the other, joined by two vertical lines at their ends."""
    horizontals = [b for b in shapes if _is_horizontal_line(b) and b[2] - b[0] <= BOX_MAX_WIDTH]
    verticals = [b for b in shapes if _is_vertical_line(b)]
    found = []
    for top in horizontals:
        for bottom in horizontals:
            height = bottom[1] - top[3]
            same_width = abs(top[0] - bottom[0]) <= SAME_EDGE and abs(top[2] - bottom[2]) <= SAME_EDGE
            if not (same_width and BOX_MIN_HEIGHT <= height <= BOX_MAX_HEIGHT):
                continue
            has_left = any(abs(v[0] - top[0]) <= SAME_EDGE and v[1] <= top[3] + SAME_EDGE and v[3] >= bottom[1] - SAME_EDGE for v in verticals)
            has_right = any(abs(v[2] - top[2]) <= SAME_EDGE and v[1] <= top[3] + SAME_EDGE and v[3] >= bottom[1] - SAME_EDGE for v in verticals)
            # A real answer box is empty inside. A table has lines inside it (the borders between its columns), so it is not one.
            has_lines_inside = any(top[0] + SAME_EDGE < v[0] < top[2] - SAME_EDGE and v[1] <= bottom[1] and v[3] >= top[3] for v in verticals)
            if has_left and has_right and not has_lines_inside:
                found.append((min(top[0], bottom[0]), top[1], max(top[2], bottom[2]), bottom[3]))
    return found


def _touches(a: Box, b: Box) -> bool:
    """True when two different boxes share an edge or overlap by a few pixels (the cells of a table do; an answer box stands alone)."""
    return a[0] - SAME_EDGE <= b[2] and b[0] - SAME_EDGE <= a[2] and a[1] - SAME_EDGE <= b[3] and b[1] - SAME_EDGE <= a[3]


def _same(a: Box, b: Box) -> bool:
    return all(abs(x - y) <= SAME_EDGE for x, y in zip(a, b))


def _split_boxes(boxes: list[Box]) -> tuple[list[Box], list[Box]]:
    """(boxes that stand alone, boxes that touch another box)."""
    unique: list[Box] = []
    for b in boxes:                                       # the same box is often found twice (its lines are drawn twice)
        if not any(_same(b, u) for u in unique):
            unique.append(b)
    cells = [b for b in unique if any(c is not b and _touches(b, c) for c in unique)]
    return [b for b in unique if b not in cells], cells


def _joined(a: Box, b: Box) -> bool:
    """True when two shapes touch or are closer than JOIN_GAP."""
    return a[0] - JOIN_GAP <= b[2] and b[0] - JOIN_GAP <= a[2] and a[1] - JOIN_GAP <= b[3] and b[1] - JOIN_GAP <= a[3]


def _merge_close(shapes: list[Box]) -> list[Box]:
    """Joins shapes that touch into bigger ones, until nothing more joins. (A page has a few hundred shapes at most, so this is fast.)"""
    groups = list(shapes)
    changed = True
    while changed:
        changed = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if _joined(groups[i], groups[j]):
                    a, b = groups[i], groups[j]
                    groups[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del groups[j]
                    changed = True
                    break
            if changed:
                break
    return groups


def find_missed_drawings(shapes: list[Box], seen_pictures: list[Box], answer_boxes: list[Box], page_width: float,
                         text_blocks: list[Box] | None = None, table_cells: list[Box] | None = None) -> list[Box]:
    """Drawings made of line shapes that no picture block of the layout model covers. Answer boxes and page rules are not drawings.
    A group of lines that a text block of about the same size already covers (a table or a fraction read as text) is not added again."""
    candidates = []
    for s in shapes:
        is_page_rule = (s[3] - s[1] <= THIN) and (s[2] - s[0] >= PAGE_RULE_SHARE * page_width)
        inside_answer_box = any(overlap_area(s, box) >= 0.9 * (area(s) or 1) for box in answer_boxes)
        if not (is_page_rule or inside_answer_box):
            candidates.append(s)
    drawings = []
    for g in _merge_close(candidates):
        big_enough = g[2] - g[0] >= MIN_DRAWING_WIDTH and g[3] - g[1] >= MIN_DRAWING_HEIGHT
        already_found = any(overlap_area(g, p) >= ALREADY_SEEN * min(area(g), area(p)) for p in seen_pictures)
        read_as_text = any(overlap_area(g, t) >= TEXT_COVERS * area(g) and area(t) <= TEXT_SIZE_LIMIT * area(g) for t in text_blocks or [])
        is_table = any(overlap_area(g, cell) >= 0.5 * area(cell) for cell in table_cells or [])      # a drawn table is not a diagram
        if big_enough and not already_found and not read_as_text and not is_table:
            drawings.append(g)
    return drawings


def add_missing_blocks(blocks: list[Block], shapes_of_page, page_count: int, page_width_of) -> None:
    """Puts the answer boxes and missed drawings of every page into `blocks`, in reading order.

    `shapes_of_page(page)` gives the page's line shapes, `page_width_of(page)` its width in pixels.
    An answer box becomes an ignored block with answer_box=True (the question builder reads it as "this question is numerical").
    A missed drawing becomes a picture block with a note, so staff are told to check it."""
    for page in range(page_count):
        shapes = shapes_of_page(page)
        if not shapes:
            continue
        seen = [b.box for b in blocks if b.page == page and b.is_picture]
        read_text = [b.box for b in blocks if b.page == page and not b.is_picture]
        boxes = find_answer_boxes(shapes)
        # a box the layout model already found as a picture is not added twice
        new_boxes = [b for b in boxes if not any(overlap_area(b, s) >= 0.5 * area(b) for s in seen)]
        for box in new_boxes:
            _insert(blocks, Block(page, 0, "image", box, ignore="empty answer box", answer_box=True))
        for box in find_missed_drawings(shapes, seen, boxes, page_width_of(page), read_text, find_table_cells(shapes)):
            picture = Block(page, 0, "image", box, notes=[DRAWING_NOTE])
            _insert(blocks, picture)


DRAWING_NOTE = "A drawing was found that the reader had missed and added as a picture. Check it."
RUN_DROP = 150                    # the blocks run down one column, then jump back up to the top of the next: a jump this big starts a new run


def _runs(blocks: list[Block], page: int) -> list[list[int]]:
    """The positions of a page's blocks, split into runs: one run per column of the page (blocks are listed down a column, then the next)."""
    runs: list[list[int]] = []
    for i, b in enumerate(blocks):
        if b.page != page:
            continue
        if runs and b.box[1] >= blocks[runs[-1][-1]].box[1] - RUN_DROP:
            runs[-1].append(i)
        else:
            runs.append([i])
    return runs


def _insert(blocks: list[Block], new: Block) -> None:
    """Places `new` where it is printed: in the run (column) of its page that it sits in, after the last block there that starts above its middle.
    (On a two-column page the blocks run down the left column, then down the right one: looking at heights alone would put a box
    printed in the left column behind the right column's questions.)"""
    middle = (new.box[1] + new.box[3]) / 2
    runs = _runs(blocks, new.page)
    if not runs:
        blocks.insert(next((i for i, b in enumerate(blocks) if b.page >= new.page), len(blocks)), new)
        return

    def distance(run: list[int]) -> tuple[float, float]:        # how far sideways the run is from `new`, then how wide it is (a narrow run is a column)
        left, right = min(blocks[i].box[0] for i in run), max(blocks[i].box[2] for i in run)
        return max(0, new.box[0] - right, left - new.box[2]), right - left

    run = min(runs, key=distance)
    above = [i for i in run if blocks[i].box[1] <= middle]
    blocks.insert(above[-1] + 1 if above else run[0], new)


def _is_covered(box: Box, covered: list[Box]) -> bool:
    """True when the centre of `box` lies inside (or just beside) a block the layout model found."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(c[0] - COVER_MARGIN <= cx <= c[2] + COVER_MARGIN and c[1] - COVER_MARGIN <= cy <= c[3] + COVER_MARGIN for c in covered)


def find_missed_text(characters: list[tuple[Box, str]], covered: list[Box], page_height: float) -> list[tuple[Box, str]]:
    """Lines of text that the PDF holds but no block of the layout model covers (headers and footers are left out).
    `characters` are the PDF's own characters, one (rectangle, character) each; `covered` are the rectangles of all blocks the layout model
    found, pictures included (a label inside a drawing is covered by the drawing). Working character by character means a line the PDF
    stores as one wide piece ("(A) (B) (C) (D)") is judged correctly even when the model found its parts as separate small blocks."""
    left_over = []
    for box, character in characters:
        middle = (box[1] + box[3]) / 2
        in_margin = middle < PAGE_MARGIN * page_height or middle > (1 - PAGE_MARGIN) * page_height
        if character.strip() and not in_margin and not _is_covered(box, covered):
            left_over.append((box, character))
    # Step 1: put the characters into rows (a character joins the row it overlaps vertically).
    rows: list[list[tuple[Box, str]]] = []
    for item in sorted(left_over, key=lambda c: c[0][1]):
        for row in rows:
            top, bottom = min(c[0][1] for c in row), max(c[0][3] for c in row)
            height = min(item[0][3] - item[0][1], bottom - top) or 1
            if (min(item[0][3], bottom) - max(item[0][1], top)) / height >= SAME_LINE:
                row.append(item)
                break
        else:
            rows.append([item])
    # Step 2: inside a row, read left to right; a big gap (another column) starts a new line of text.
    lines: list[tuple[Box, str]] = []
    for row in rows:
        row.sort(key=lambda c: c[0][0])
        box, text = row[0]
        for next_box, character in row[1:]:
            gap, height = next_box[0] - box[2], (box[3] - box[1]) or 1
            if gap > LINE_GAP:
                lines.append((box, text))
                box, text = next_box, character
                continue
            text += (" " if gap > SPACE_GAP * height else "") + character
            box = (min(box[0], next_box[0]), min(box[1], next_box[1]), max(box[2], next_box[2]), max(box[3], next_box[3]))
        lines.append((box, text))
    return sorted(lines, key=lambda line: (line[0][1], line[0][0]))


def add_missed_text(blocks: list[Block], characters_of_page, page_count: int, page_height_of) -> None:
    """Puts the lines of text the layout model missed into `blocks`, in reading order, each with a note so staff check it.
    `characters_of_page(page)` gives the PDF's own characters on the page, `page_height_of(page)` its height in pixels."""
    for page in range(page_count):
        characters = characters_of_page(page)
        covered = [b.box for b in blocks if b.page == page]
        numbers_read = {question_number(b.text) for b in blocks if b.page == page and not b.is_picture}
        for box, text in find_missed_text(characters, covered, page_height_of(page)):
            if question_number(text) in numbers_read:        # "Q.10" is already the start of a block: its number just sits a little outside it
                continue
            _insert(blocks, Block(page, 0, "text", box, text, notes=["Text was found in the PDF that the reader had missed and added. Check it."]))
