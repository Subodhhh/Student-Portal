"""From the blocks of a read paper to its questions.

    blocks (reading order)  ->  clean  ->  find where questions start  ->  cut into questions  ->  build each one  ->  check equations

This is the whole "understanding" step and it is plain Python: no model, no GPU, no network. The page source (`PageSource`) gives it
what only the page can give: how dark a box is, a cropped picture, and the PDF's own text. A scan or Word file simply has no own text.
"""
import hashlib
import io
import re
from dataclasses import dataclass, field
from typing import Callable, Protocol

from paper_reader import answers, cleaning, columns, compare, missed, numbering, option_cut, sections
from paper_reader import question as question_builder
from paper_reader.blocks import Block

MATH = re.compile(r"\\\[(.+?)\\\]|\\\((.+?)\\\)|\$\$(.+?)\$\$", re.S)      # \[ ... \]   \( ... \)   $$ ... $$

# (question number, formula, is_display) -> [(question number, error message)] for every formula that cannot be shown
EquationChecker = Callable[[list[tuple[int, str, bool]]], list[tuple[int, str]]]


class PageSource(Protocol):
    def ink(self, block: Block) -> float: ...        # share (0..1) of dark pixels in the block's area
    def crop_png(self, block: Block) -> bytes: ...   # the block cut out of its page, as a PNG
    def text_under(self, block: Block) -> str: ...   # the PDF's own text under the block ("" if there is none)
    # Optional (a scan or a Word file has none of these): shapes(page) -> line rectangles, page_width(page) -> pixels,
    # pdf_characters(page) -> [(rectangle, character)], page_height(page) -> pixels.
    # They let the reader find answer boxes, diagrams and text the layout model missed (missed.py).


@dataclass
class Assembled:
    questions: list[dict] = field(default_factory=list)          # {"number", "data", "flags"}
    solutions: object = None                                # answers.Found: solutions printed in the paper itself (one-file layout)
    paper_flags: list[str] = field(default_factory=list)
    images: dict[str, bytes] = field(default_factory=dict)       # picture id (sha256 of the PNG) -> PNG bytes
    formulas: int = 0


def stack_pictures(pngs: list[bytes]) -> bytes:
    """The pictures one below the other on white, as one PNG (a question that runs over two columns or two pages)."""
    from PIL import Image
    images = [Image.open(io.BytesIO(png)).convert("RGB") for png in pngs]
    sheet = Image.new("RGB", (max(i.width for i in images), sum(i.height for i in images) + 10 * (len(images) - 1)), "white")
    top = 0
    for image in images:
        sheet.paste(image, (0, top))
        top += image.height + 10
    out = io.BytesIO()
    sheet.save(out, format="PNG")
    return out.getvalue()


def _formulas_of(q: dict) -> list[tuple[int, str, bool]]:
    texts = [p["value"] for p in q["data"]["stem"] if p["type"] == "text"] + [o["text"] for o in q["data"]["options"]]
    return [(q["number"], next(g for g in m.groups() if g), m.group(2) is None) for t in texts for m in MATH.finditer(t)]


def _scan_notes(blocks: list[Block], characters_of_page, page_count: int) -> list[str]:
    """One note when some or all pages of the PDF are pictures only: the reading of those pages could not be checked against the PDF."""
    read_pages = {b.page for b in blocks if not b.is_picture and b.text.strip()}
    scanned = [p + 1 for p in sorted(read_pages) if not characters_of_page(p)]
    if not scanned:
        return []
    if len(scanned) == page_count:
        return ["This PDF is a scan (it has no text of its own), so the reading could not be compared with the PDF. Check every question carefully."]
    return ["Page(s) " + ", ".join(map(str, scanned)) + " are scans (no text of their own), so their reading could not be compared with the PDF. Check those questions carefully."]


def assemble(blocks: list[Block], pages: PageSource, check_equations: EquationChecker | None = None, with_solutions: bool = False) -> Assembled:
    result = Assembled()

    def save_picture(block: Block) -> str:
        png = pages.crop_png(block)
        picture_id = hashlib.sha256(png).hexdigest()
        result.images[picture_id] = png
        return picture_id

    def save_png(png: bytes) -> str:
        picture_id = hashlib.sha256(png).hexdigest()
        result.images[picture_id] = png
        return picture_id

    def save_region(blocks: list[Block]) -> str | None:
        """One picture of everything the given blocks cover: the area on each page and column, one below the other."""
        regions: dict[tuple, list[float]] = {}
        for b in blocks:
            if b.ignore == "picture is mostly black":
                continue
            side = 0 if (b.box[0] + b.box[2]) / 2 < pages.page_width(b.page) / 2 else 1
            box = regions.setdefault((b.page, side), list(b.box))
            box[:] = [min(box[0], b.box[0]), min(box[1], b.box[1]), max(box[2], b.box[2]), max(box[3], b.box[3])]
        if not regions:
            return None
        try:
            return save_png(stack_pictures([pages.crop_png(Block(page, 0, "image", tuple(box))) for (page, _), box in sorted(regions.items())]))
        except OSError:                                    # a crop that cannot be opened as a picture: there is simply no picture
            return None

    def picture_version(blocks, option_blocks, tied, options, verified, cannot_cut, letters) -> dict | None:
        """The question as pictures: {"stem": [the picture of the question], "options": [...]}. The question picture holds everything printed
        for the question except its options. An option stays text when the PDF confirms its text 100% (`verified`); otherwise it is cut out
        of the page as its own picture (option_cut.py). When the options cannot be cut cleanly, ONE picture of the whole question is used
        and the options are only their letters."""
        def whole() -> dict | None:
            picture_id = save_region(blocks)
            return picture_id and {"stem": [{"type": "image", "value": picture_id}], "options": [{"label": x, "text": x, "image": None} for x in letters]}
        if cannot_cut or not options:
            return whole()
        skip = {id(b) for b, _ in option_blocks} | {id(p) for p in tied}
        question = save_region([b for b in blocks if id(b) not in skip])
        shown = {o.label: {"label": o.label, "text": o.text, "image": o.image} for o in options}
        for (block, labels), confirmed in zip(option_blocks, verified):
            if confirmed:
                continue
            cuts = option_cut.split(pages.image(block.page), block.box, len(labels)) if hasattr(pages, "image") else None
            if question is None or cuts is None or any(label not in shown for label in labels):
                return whole()
            for label, cut in zip(labels, cuts):
                shown[label] = {"label": label, "text": "", "image": save_png(pages.crop_png(Block(block.page, 0, "image", cut)))}
        if question is None:
            return whole()
        return {"stem": [{"type": "image", "value": question}], "options": [shown[o.label] for o in options]}

    page_count = max((b.page for b in blocks), default=-1) + 1
    if hasattr(pages, "page_width"):                           # a PDF: a block of the right column listed among the left one's is put in its place
        columns.put_in_column_order(blocks, pages.page_width)
    if hasattr(pages, "shapes"):                              # a typed PDF: add the answer boxes and diagrams the layout model missed
        missed.add_missing_blocks(blocks, pages.shapes, page_count, pages.page_width)
    if hasattr(pages, "pdf_characters"):                         # ... and the text it missed (for example options printed beside a diagram)
        missed.add_missed_text(blocks, pages.pdf_characters, page_count, pages.page_height)
    if hasattr(pages, "pdf_characters"):                         # ... then what the model read as text where the PDF holds none (a drawing): keep it as a picture
        compare.keep_unreadable_text_as_pictures(blocks, pages.text_under, lambda page: bool(pages.pdf_characters(page)))
    numbering.join_split_numbers(blocks)                      # "Q.4" at the foot of a page and "6" at the top of the next is Q.46
    numbering.move_beside_labels(blocks)                      # text printed beside a question number belongs after it, not to the question before
    cleaning.clean(blocks, pages.ink)
    if hasattr(pages, "shapes") and hasattr(pages, "pdf_characters"):      # a typed PDF: is any picture cut through a line or letter of the drawing?
        compare.add_picture_notes(blocks, lambda page: pages.shapes(page) + [box for box, _ in pages.pdf_characters(page)])
    found = numbering.find_starts(blocks)
    if not found.starts:
        result.paper_flags.append("No question numbers found")
        return result
    if found.missing:
        result.paper_flags.append("Question numbers missing: " + ", ".join(map(str, found.missing)))
    if found.repeats:
        result.paper_flags.append(f"Question numbers repeat {found.repeats} time(s): the page or a question may be printed twice")

    layout = sections.split(blocks, found.starts)
    tools = question_builder.Tools(save_picture, pages.text_under, picture_version if hasattr(pages, "page_width") else None)
    solutions = answers.Found() if with_solutions else None
    result.questions = []
    for segment in layout.segments:
        if solutions is not None:                              # the paper prints each solution under its question: cut it off first
            segment.blocks, solution = answers.split_solution(segment.blocks)
            if solution:
                text = answers.solution_text(solution)
                if answers.answer_in(text):
                    solutions.solved[segment.number] = answers.answer_in(text)
                if answers.without_answer_line(text):
                    solutions.texts[segment.number] = answers.without_answer_line(text)
                picture_id = save_region(solution) if hasattr(pages, "page_width") else None
                if picture_id:
                    solutions.pictures[segment.number] = result.images.pop(picture_id)
                    solutions.where[segment.number] = sorted({b.page + 1 for b in solution})
        question = question_builder.build(segment, found.style, layout.paper_hints, tools)
        question["data"]["printed_number"] = segment.number
        result.questions.append(question)
    result.solutions = solutions

    # One note for the whole paper instead of a flag on every question: where nothing said what a question's type is, MCQ was assumed.
    assumed = sum(1 for q in result.questions if q["data"]["type_source"] == "default")
    if assumed:
        result.paper_flags.append(f"The paper does not state each question's type. {assumed} question(s) were taken as MCQ (one correct option): check their types.")

    if hasattr(pages, "pdf_characters"):                   # a PDF: say so when it has pages without text of their own (scanned), as they could not be compared
        result.paper_flags += _scan_notes(blocks, pages.pdf_characters, page_count)

    formulas = [f for q in result.questions for f in _formulas_of(q)]
    result.formulas = len(formulas)
    if check_equations is None:
        result.paper_flags.append("Equations were not checked for display problems")
    else:
        broken: dict[int, list[str]] = {}
        for number, error in check_equations(formulas):
            broken.setdefault(number, []).append(error)
        for q in result.questions:
            if q["number"] in broken:
                q["flags"].append(f"{len(broken[q['number']])} equation(s) do not display ({broken[q['number']][0][:60]})")
    return result
