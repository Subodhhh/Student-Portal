"""Cutting the block list into questions, and learning the question type from the headings and instructions around them.

A paper says what type its questions are in different places: a tag on the question ("[NAT]"), a section heading ("Section 2: Numerical
value type"), or general instructions at the top. This file collects those hints; question.py decides which one wins.
"""
import re
from collections import Counter
from dataclasses import dataclass, field

from paper_reader.blocks import Block

# Checked in this order, so "more than one correct" is MSQ even though the sentence also says "correct".
TYPE_HINTS = [
    ("MSQ", r"\bMSQ\b|more than one correct|one or more (?:options? )?(?:is|are)? ?correct|multiple[- ]select|multiple correct"),
    ("NAT", r"\bNAT\b|numerical value|numerical answer|integer type|integer answer|\bNumerical\b|numeric keypad|nearest integer"),
    ("MCQ", r"\bMCQ\b|only one (?:of these )?(?:four )?options? is correct|single correct|exactly one"),
]
END_OF_QUESTIONS = re.compile(r"^\s*[\*#\s]*(end of|\-+ ?end)", re.I)
QUESTION_RANGE_LINE = re.compile(r"^\s*Questions?\b", re.I)


def type_hint(text: str) -> str | None:
    for question_type, pattern in TYPE_HINTS:
        if re.search(pattern, text, re.I):
            return question_type
    return None


def type_mentions(text: str) -> list[str]:
    """EVERY question type the text talks about (a mixed paper's instructions name several: "some have one correct option, some need a number")."""
    return [question_type for question_type, pattern in TYPE_HINTS if re.search(pattern, text, re.I)]


@dataclass
class Segment:
    """The blocks of one question (number set), or of a heading's own instructions (number None, dropped later)."""
    number: int | None
    section: str | None
    type_hint: str | None
    blocks: list[Block] = field(default_factory=list)
    answer_box: bool = False        # an empty "Answer:" box was printed in this question: it is numerical


@dataclass
class Layout:
    segments: list[Segment]
    preface: list[Block]            # everything before the first question: title, instructions
    paper_hints: Counter            # type hints found in the preface


def _is_heading(b: Block) -> bool:
    text = b.text.strip()
    if b.ignore or b.is_picture or b.is_formula:
        return False
    if END_OF_QUESTIONS.match(text):
        return True
    short = len(text) < 90
    return short and (b.label in ("paragraph_title", "doc_title") or bool(re.search(r"\b(section|part)\b", text, re.I)))


def split(blocks: list[Block], starts: dict[int, int]) -> Layout:
    segments, preface, hints = [], [], Counter()
    current: Segment | None = None
    section, section_hint = None, None
    for i, b in enumerate(blocks):
        if i in starts:
            current = Segment(starts[i], section, section_hint, [b])
            segments.append(current)
        elif b.ignore:
            if b.answer_box and current is not None and current.number is not None:
                current.answer_box = True
            if b.notes and current is not None and current.number is not None:
                current.blocks.append(b)         # an ignored block can still carry a doubt for staff (it is shown as a flag, nothing else uses it)
            continue
        elif current is None:
            preface.append(b)
            for hint in type_mentions(b.text):          # a mixed paper's instructions can name more than one type
                hints[hint] += 1
        elif _is_heading(b):
            section, section_hint = b.text.strip(), type_hint(b.text)
            current = Segment(None, section, section_hint)       # absorbs the instructions printed under the heading
        elif current.number is None:
            if QUESTION_RANGE_LINE.match(b.text) and len(b.text) < 40:
                continue                                         # "Questions 14-25": says nothing about the type
            if (hint := type_hint(b.text)) and not current.type_hint:
                current.type_hint = section_hint = hint
        else:
            current.blocks.append(b)
    return Layout([s for s in segments if s.number is not None], preface, hints)
