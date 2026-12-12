"""Finding where each question starts.

Papers number questions in different styles: "Q.1", "1." or "(1)". We try every style and keep the one that gives the longest run
1, 2, 3 ... in reading order. A number that does not continue the run is not a question start (it is part of some text), unless it
is a repeat of a number already seen, which is reported: the page, or a question, may be printed twice.
"""
import re
from dataclasses import dataclass, field

from paper_reader.blocks import Block, line_overlap

STYLES = {
    "Q.n": re.compile(r"^\s*[\*#\s]*Q\s*\.?\s*(\d{1,3})\s*[\.\):]?(?=[\s\[\\*]|$)", re.I),
    "n.": re.compile(r"^\s*[\*#\s]*(\d{1,3})\s*[\.\)]\s*(?=\S)"),
    "(n)": re.compile(r"^\s*\((\d{1,3})\)\s+(?=\S)"),
}
MAX_SKIP = 3                 # a missing number or two is allowed (and reported); a jump of more than 3 is not a question start


@dataclass
class Numbering:
    style: str = ""
    starts: dict[int, int] = field(default_factory=dict)     # index in the block list -> question number
    missing: list[int] = field(default_factory=list)
    repeats: int = 0
    rejected: int = 0

    @property
    def score(self) -> float:
        return len(self.starts) - 0.5 * self.rejected - len(self.missing)


def _try(blocks: list[Block], style: str) -> Numbering:
    pattern, result = STYLES[style], Numbering(style=style)
    expected = 1
    for i, b in enumerate(blocks):
        if b.ignore or b.is_picture or b.is_formula:
            continue
        found = pattern.match(b.text)
        if not found:
            continue
        number = int(found.group(1))
        # the very first start may be 2 or 3 (a paper that begins on a later page); after that the run must continue
        if number == expected or (expected < number <= expected + MAX_SKIP and (result.starts or number <= 3)):
            result.missing += range(expected, number)
            result.starts[i] = number
            expected = number + 1
        elif result.starts and number < expected and number in result.starts.values():
            result.repeats += 1
        else:
            result.rejected += 1
    return result


def find_starts(blocks: list[Block]) -> Numbering:
    """The best numbering style for these blocks."""
    return max((_try(blocks, style) for style in STYLES), key=lambda n: n.score)


def question_number(text: str) -> int | None:
    """The question number the text starts with ("Q.9 ...", "9. ...", "(9) ..."), or None."""
    for style in STYLES.values():
        if found := style.match(text):
            return int(found.group(1))
    return None


def strip_number(text: str, style: str) -> str:
    """The text without its leading question number."""
    found = STYLES[style].match(text)
    return text[found.end():] if found else text


BARE_LABEL = re.compile(r"^\s*Q\s*\.?\s*(\d{1,3})\s*$", re.I)      # a block that holds only "Q.4"
LEADING_DIGITS = re.compile(r"^\s*(\d{1,2})\s*\n")                  # a block that begins with a lone "6" on its own line


def join_split_numbers(blocks: list[Block]) -> None:
    """Some papers print a number across a page break: "Q.4" in one place and "6" at the top of the question text (it is Q.46).
    When joining the two gives exactly the next question number, the number is put back together and the stray digit is removed.
    The digit may sit in the block after the "Q.4" block or in the block before it; the question then starts at the digit's block."""
    last = 0                                              # the number of the latest question start seen
    for i, b in enumerate(blocks):
        if b.ignore or b.is_picture or b.is_formula:
            continue
        label = BARE_LABEL.match(b.text)
        if label and int(label.group(1)) != last + 1:
            for j in (i + 1, i - 1):                      # the block after the label, then the block before it
                digits = LEADING_DIGITS.match(blocks[j].text) if 0 <= j < len(blocks) else None
                if digits and int(label.group(1) + digits.group(1)) == last + 1:
                    joined = label.group(1) + digits.group(1)
                    b.text = f"Q.{joined}"
                    blocks[j].text = blocks[j].text[digits.end():]
                    b.notes.append(f"The question number was printed split in two ('Q.{label.group(1)}' and '{digits.group(1)}'). It was read as {joined}.")
                    if j < i:                             # the text comes first in reading order: put the number in front of it
                        blocks.insert(j, blocks.pop(i))
                    last += 1
                    break
        elif (number := question_number(b.text)) is not None:
            last = number


LABEL_SIDE_GAP = 250         # pixels: the text printed beside a question number starts at most this far to its right
LABEL_LINE_SHARE = 0.3       # ... and shares at least this much of the number's line


def move_beside_labels(blocks: list[Block]) -> None:
    """A question number printed as a block of its own ("Q.9") is followed in reading order by the text beside it. The layout model
    sometimes lists that text first (when it starts a little higher than the number), and it would then be read as the END of the
    previous question. Such a block is moved to just after its number."""
    for index in range(len(blocks)):
        label = blocks[index]
        alone = (not label.ignore and not label.is_picture and not label.is_formula
                 and any((m := style.match(label.text)) and not label.text[m.end():].strip() for style in STYLES.values()))
        if not alone:
            continue
        beside = [i for i in range(index) if _is_beside(blocks[i], label)]
        for i in reversed(beside):                      # move the last one first, so the earlier indexes stay valid
            blocks.insert(index, blocks.pop(i))         # (after the pop the label sits one place earlier, so this is "just after" it)
            index -= 1


def _is_beside(b: Block, label: Block) -> bool:
    """True when `b` is printed on the number's line, to its right and close to it."""
    return (b.page == label.page and not b.ignore and b.box[0] >= label.box[0] and 0 <= b.box[0] - label.box[2] <= LABEL_SIDE_GAP
            and line_overlap(b.box, label.box) >= LABEL_LINE_SHARE)
