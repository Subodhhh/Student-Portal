"""Building one question from its blocks, and flagging everything that looks doubtful.

The rule of this file: a doubt is never hidden. Whenever something could be wrong (options out of order, a picture that could not be
tied to an option, a guessed question type, text that differs from the PDF's own text) the question gets a flag in plain words, and
staff must look at it before the paper can be used.
"""
import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from paper_reader import compare
from paper_reader import options as opt
from paper_reader import option_pictures
from paper_reader.blocks import Block
from paper_reader.numbering import strip_number
from paper_reader.sections import TYPE_HINTS, Segment

TAG = re.compile(r"^\s*\\?\[\s*(MCQ|MSQ|NAT)[^\]\\]*\\?\]\s*", re.I)      # "[NAT]" printed at the start of a question
LETTERS = "ABCDE"
MIN_PICTURES_TO_TRUST_MATCH = 2          # one lone picture "matched" to an option is more likely a stem diagram
NUMERIC_WORDS = re.compile(r"numerical|round off|to two decimal|integer", re.I)
MSQ_WORDS = re.compile(TYPE_HINTS[0][1] + r"|is/are", re.I)
# "Which of the following are ...", "Which of the following hormones are ...", "... statements ... are correct": the question asks for several answers
PLURAL_WORDING = re.compile(r"which of the following(?:\s+\w+){0,4}?\s+are\b|\bstatements?\b.*\bare\b.*\bcorrect", re.I)
MAX_MCQ_OPTIONS = 4                      # a single-answer question has exactly four options (the server's rule), so more means several answers
LOOSE_TEXT_MAX = 40                      # characters: a text-only option ("None of these") is short
CUT_OFF_TOKENS = 699                     # the model stops at 700 tokens: an answer this long was probably cut off


@dataclass
class Tools:
    """What the question builder needs from outside (a page source in real use, small fakes in tests)."""
    save_picture: Callable[[Block], str]            # block -> picture id; crops the block from its page and stores it
    text_under: Callable[[Block], str]              # the PDF's own text under a block ("" for a scan or a Word file)
    picture_version: Callable | None = None         # builds the question as pictures (assemble.py); None: a Word file has no page areas


def _stem_picture_position(parts: list[opt.Part], picture: Block) -> int:
    """Where a stem picture goes among the text parts: before the first part that comes after it on the page."""
    for index, part in enumerate(parts):
        if part.page is not None and (part.page, part.box[1]) > (picture.page, picture.box[1]):
            return index
    return len(parts)


def _check_option_letters(options: list[opt.Option], flags: list[str]) -> None:
    options.sort(key=lambda o: o.label)
    found = [o.label for o in options]
    expected = list(LETTERS[:len(found)])
    if found and found != expected:
        flags.append(f"Options are {''.join(found)} (expected {''.join(expected)} in order)")
    if len(set(found)) != len(found):
        flags.append("An option label appears twice")
    if len(found) == 1:
        flags.append("Only one option found")


def _tie_pictures_to_options(options: list[opt.Option], pictures: list[Block], tools: Tools) -> set[int]:
    """Give option pictures to their letters. Returns the indexes of the pictures used."""
    pairs = option_pictures.match([o.box and Block(o.page, 0, "text", o.box) for o in options], pictures) if options else {}
    used = set(pairs.values())
    some_option_is_empty = any(not options[oi].text for oi in pairs)
    if len(used) < MIN_PICTURES_TO_TRUST_MATCH and not some_option_is_empty:
        return set()
    for oi, pi in pairs.items():
        options[oi].image = tools.save_picture(pictures[pi])
    return used


# For each way of learning a type that is only a GUESS worth a second look: the doubt staff are shown.
# Ways that are certain (a tag, a heading, the instructions, an answer box) and the plain default (MCQ) are not listed: they get no flag.
TYPE_DOUBTS = {
    "no options": "No options and no answer box were found, so this was taken as NAT (a number). Check that it is right.",
    "many options": "It has more than 4 options, which a single-answer question cannot have, so it was taken as MSQ. Check which options are correct.",
    "wording": "The wording asks for several answers, so it was taken as MSQ. Check how many options are correct.",
    "plural wording": "The wording may ask for several answers, but it has the usual four options, so it was kept as MCQ. Check how many options are correct.",
    "unknown": "The type could not be told: no options and no answer box were found.",
}


def _decide_type(tag: str | None, segment: Segment, paper_hints: Counter, option_count: int, stem_text: str) -> tuple[str, str]:
    """(type, how we learned it). The first source that knows wins; `TYPE_DOUBTS` says which sources deserve a flag."""
    if tag:
        return tag.upper(), "tag"
    if segment.type_hint:
        return segment.type_hint, "section heading"
    if len(paper_hints) == 1 and option_count and next(iter(paper_hints)) in ("MCQ", "MSQ"):
        return next(iter(paper_hints)), "paper instructions"
    if option_count == 0:
        if segment.answer_box:
            return "NAT", "answer box"
        if NUMERIC_WORDS.search(stem_text):
            return "NAT", "numerical words"
        if "NAT" in paper_hints:                      # the paper says some questions need a number, and this one has no options
            return "NAT", "no options"
        return "?", "unknown"
    if option_count > MAX_MCQ_OPTIONS:
        return "MSQ", "many options"
    if MSQ_WORDS.search(stem_text):
        return "MSQ", "wording"
    if PLURAL_WORDING.search(stem_text):        # "Which of the following are ...": many single-answer papers word it this way, so only a doubt, not MSQ
        return "MCQ", "plural wording"
    return "MCQ", "default"


def _move_loose_text_into_options(options: list[opt.Option], stem: list[opt.Part]) -> None:
    """A text-only option among picture options ("None of these") is printed where a picture would be, so it was read as question text.
    Give it to the empty option whose letter is right beside or under it."""
    empty = [o for o in options if not o.text and not o.image and o.box]
    short = [p for p in stem[1:] if p.kind == "text" and p.box and len(p.value.strip()) <= LOOSE_TEXT_MAX]     # stem[0] is the question itself
    if not empty or not short:
        return
    letters = [Block(o.page, 0, "text", o.box) for o in empty]
    candidates = [Block(p.page, 0, "text", p.box) for p in short]
    for letter_index, text_index in option_pictures.match(letters, candidates).items():
        empty[letter_index].text = short[text_index].value.strip()
        stem.remove(short[text_index])


def build(segment: Segment, style: str, paper_hints: Counter, tools: Tools) -> dict:
    """The question as the draft stores it: {"data": {...}, "flags": [...]} (the number is its position, the caller numbers them)."""
    flags: list[str] = []
    first = segment.blocks[0]
    first_text = strip_number(first.text, style)
    tag = TAG.match(first_text)
    if tag:
        first_text = first_text[tag.end():]
    pictures = [b for b in segment.blocks if b.is_picture and not b.ignore]
    stem, options = opt.read_text(segment.blocks, first_text)

    _check_option_letters(options, flags)
    used = _tie_pictures_to_options(options, pictures, tools)
    _move_loose_text_into_options(options, stem)
    for o in options:
        if not o.text and not o.image:
            flags.append(f"Option {o.label} has no text and no picture")

    stem = [p for p in stem if p.value.strip()]               # the question number alone in its block leaves an empty first part
    parts = list(stem)                                        # stem pictures go where they were printed
    for picture in (p for i, p in enumerate(pictures) if i not in used):
        position = _stem_picture_position(parts, picture)
        parts.insert(position, opt.Part("image", tools.save_picture(picture), picture.page, picture.box))
    if options and _picture_among_options(parts, options):
        flags.append("A picture sits among the options but is not tied to one")

    stem_text = " ".join(p.value for p in parts if p.kind == "text").strip()
    if not stem_text and not any(p.kind == "image" for p in parts):
        flags.append("No question text")
    question_type, source = _decide_type(tag.group(1) if tag else None, segment, paper_hints, len(options), stem_text)
    if source in TYPE_DOUBTS:
        flags.append(TYPE_DOUBTS[source])
    if question_type in ("MCQ", "MSQ") and not options:
        flags.append(f"{question_type} question with no options")
    if question_type == "NAT" and options:
        flags.append("NAT question that has options")

    mismatch = compare.text_flags(segment.blocks, tools.text_under)       # letters and digits against the PDF's own text
    flags += mismatch
    flags += dict.fromkeys(note for b in segment.blocks for note in b.notes)      # the reader's own doubts, once each
    if any(b.tokens >= CUT_OFF_TOKENS for b in segment.blocks if not b.ignore and not b.is_picture):
        flags.append("Reading was cut off (too long)")
    cut_off = any(b.tokens >= CUT_OFF_TOKENS for b in segment.blocks if not b.ignore and not b.is_picture)
    reason = _picture_reason(parts, bool(mismatch), any(b.unverified for b in segment.blocks), cut_off)
    version = None
    if tools.picture_version:
        letters = [o.label for o in options] or (list("ABCD") if question_type in ("MCQ", "MSQ") else [])
        option_blocks, mixed = _option_blocks(segment.blocks)
        version = tools.picture_version(segment.blocks, option_blocks, [pictures[i] for i in used], options,
                                        [_confirmed(b, tools.text_under) for b, _ in option_blocks], mixed or any(o.box for o in options), letters)
    data = {"type": question_type, "type_source": source, "section": segment.section, "answer_box": segment.answer_box,
            "stem": [{"type": p.kind, "value": p.value} for p in parts],
            "options": [{"label": o.label, "text": o.text, "image": o.image} for o in options],
            "pages": sorted({b.page + 1 for b in segment.blocks}),
            # the question as pictures (staff may switch to it); used from the start when the text reading cannot be trusted
            "picture_version": version, "picture_reason": reason, "use_picture": bool(version and reason)}
    return {"number": segment.number, "data": data, "flags": flags}


def _option_blocks(blocks: list[Block]) -> tuple[list[tuple[Block, list[str]]], bool]:
    """([(block, its option letters)] for every block that holds only options, True when a block holds question text AND options).
    The second answer means the options cannot be cut away from the question text."""
    found_in, mixed = [], False
    for b in blocks:
        if b.ignore or b.is_picture:
            continue
        readable, found = opt.find_labels(b.text, opt.is_math(b, b.text))
        if not found:
            continue
        if readable[:found[0][0]].strip():
            mixed = True
        else:
            found_in.append((b, [label for _, _, label in found]))
    return found_in, mixed


def _confirmed(block: Block, text_under: Callable[[Block], str]) -> bool:
    """True when the PDF's own text under the block matches the reading 100% (a scan, or a picture inside the PDF, can never be confirmed)."""
    own = text_under(block)
    read = sum(compare.characters_read(block.text).values())
    return bool(own.strip()) and sum(compare.characters_in_pdf(own).values()) * 2 >= read and compare.difference(block.text, own) is None


def _picture_reason(parts: list[opt.Part], mismatch: bool, unverified: bool, cut_off: bool) -> str | None:
    """Why the question should be shown as a picture of the whole question instead of text (None: the text reading is fine).
    The Question Bank keeps the question text first and at most ONE picture after it, so a drawing printed in the middle of the text, or
    two drawings, cannot be stored in the order they were printed: only a picture of the whole question keeps the flow exactly."""
    kinds = [p.kind for p in parts]
    if mismatch:
        return "the reading does not match the text stored in the PDF"
    if unverified:
        return "part of it is drawn as a picture in the PDF, so the reading could not be checked"
    if cut_off:
        return "the reading was cut off"
    if kinds.count("image") > 1:
        return "it has more than one picture"
    if "image" in kinds[:-1]:
        return "a picture is printed in the middle of the question text"
    return None


def _picture_among_options(parts: list[opt.Part], options: list[opt.Option]) -> bool:
    """True when a stem picture is printed below the first option letter: it may belong to an option that was not matched."""
    placed = [(o.page, o.box[1]) for o in options if o.box]
    if not placed:
        return False
    first_option = min(placed)
    below = any(p.kind == "image" and (p.page, p.box[1]) > first_option for p in parts)
    return below
