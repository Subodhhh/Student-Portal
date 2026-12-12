"""Matching option pictures to option letters.

In a question like "(A) [picture] (B) [picture] ...", the reader finds the letters as text blocks and the pictures as separate blocks.
Each picture is given to the letter it belongs to, one picture per letter, judged by position: the letter lies inside the picture, or
the picture is just above, below or beside the letter.
"""
from paper_reader.blocks import Block

INSIDE_MARGIN = 25            # pixels: a letter this close to a picture's edge still counts as inside it
MAX_GAP_ABOVE_BELOW = 120     # pixels between a letter and a picture above or below it
MAX_GAP_BESIDE = 150          # pixels between a letter and a picture to its left or right


def _closeness(letter: Block, picture: Block) -> int | None:
    """How near the picture is to the letter (0 = the letter is inside it; bigger = further), or None if they do not belong together."""
    if letter.page != picture.page:
        return None
    lb, pb = letter.box, picture.box
    cx, cy = (lb[0] + lb[2]) / 2, (lb[1] + lb[3]) / 2
    if pb[0] - INSIDE_MARGIN <= cx <= pb[2] + INSIDE_MARGIN and pb[1] - INSIDE_MARGIN <= cy <= pb[3] + INSIDE_MARGIN:
        return 0
    across = (min(lb[2], pb[2]) - max(lb[0], pb[0])) / (min(lb[2] - lb[0], pb[2] - pb[0]) or 1)     # share of the width they overlap
    gap = max(pb[1] - lb[3], lb[1] - pb[3], 0)
    if across >= 0.3 and gap <= MAX_GAP_ABOVE_BELOW:
        return gap + 1
    down = (min(lb[3], pb[3]) - max(lb[1], pb[1])) / (min(lb[3] - lb[1], pb[3] - pb[1]) or 1)       # share of the height they overlap
    side_gap = max(pb[0] - lb[2], lb[0] - pb[2], 0)
    if down >= 0.4 and side_gap <= MAX_GAP_BESIDE:
        return side_gap + 1
    return None


def match(letters: list[Block | None], pictures: list[Block]) -> dict[int, int]:
    """{index of letter: index of picture}. The closest pairs are decided first; a letter or picture is used at most once."""
    candidates = []
    for li, letter in enumerate(letters):
        if letter is None:
            continue
        for pi, picture in enumerate(pictures):
            distance = _closeness(letter, picture)
            if distance is not None:
                candidates.append((distance, li, pi))
    pairs, used_pictures = {}, set()
    for _, li, pi in sorted(candidates):
        if li not in pairs and pi not in used_pictures:
            pairs[li] = pi
            used_pictures.add(pi)
    return pairs
