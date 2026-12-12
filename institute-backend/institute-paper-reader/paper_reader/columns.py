"""Putting the blocks of a two-column page in reading order.

The layout model sometimes lists a block of the right column between two blocks of the left column (a diagram and its option letters
printed in the right column, listed while the left column's text is still being read). That block then looks like part of the wrong question.
On a page with two clear columns we list the left column from top to bottom, then the right column from top to bottom.

A block that spans both columns (the title of the paper, a banner, a wide table) splits the page into bands: everything above it is
ordered first (left column, then right), then the wide block, then the band below it, and so on.
"""
from paper_reader.blocks import Block

COLUMN_MARGIN = 30           # pixels: a block may reach this far across the middle of the page and still belong to its column


def put_in_column_order(blocks: list[Block], page_width_of) -> None:
    """Reorders `blocks` in place, page by page. A page with only one column keeps the order the layout model gave it."""
    ordered: list[Block] = []
    for page in sorted({b.page for b in blocks}):
        on_page = [b for b in blocks if b.page == page]
        middle = page_width_of(page) / 2
        left = [b for b in on_page if b.box[2] <= middle + COLUMN_MARGIN]
        right = [b for b in on_page if b.box[0] >= middle - COLUMN_MARGIN]
        wide = [b for b in on_page if b not in left and b not in right]           # reaches across the middle: a title, a banner ...
        if left and right:                                                         # two columns: order by band, then column, then position
            wide.sort(key=lambda b: (b.box[1], b.box[0]))
            centre = lambda b: (b.box[1] + b.box[3]) / 2                           # noqa: E731
            band = lambda b: sum(1 for w in wide if w is not b and centre(w) < centre(b))   # noqa: E731  (how many wide blocks lie above)
            on_page = sorted(on_page, key=lambda b: (band(b), 2 if b in wide else (0 if b in left else 1), b.box[1], b.box[0]))
        ordered += on_page
    blocks[:] = ordered
