"""Answers and solutions that come with a question paper: an answer key file, a solutions file, or solutions printed under each question.

The only link between an answer and its question is the question number PRINTED on the paper. Nothing here matches by position, and a
doubtful match is left blank and flagged: a wrong answer is worse than no answer.

Formats of the extra files:
  * answer key:  PDF, Word, Excel or CSV. A typed PDF / Word key is read from its own text; a scanned one is read by the OCR model.
  * solutions:   typed PDF: each solution is cut out of the page as a picture, from its "Q.n" to the next one (no OCR needed);
                 Word: text straight from the file, pictures from a PDF copy;  Excel / CSV: text;  scanned PDF: read by the OCR model.
"""
import bisect
import csv
import hashlib
import io
import re
import tempfile
from dataclasses import dataclass, field, replace

from paper_reader.blocks import Block

LETTERS = "ABCDEFGH"
VALUE = r"(?:[A-H](?:[ \t]*,[ \t]*[A-H])*(?![A-Za-z])|-?\d+(?:\.\d+)?)"         # "B", "A, C" or "12.5"
KEY_VALUE = VALUE.replace("A-H", "A-Ha-h")                                     # a key may print its letters small: "3. (a)"
# "7. B", "7) (B)", "Q7: B", "21. 1" - many on one line. Not inside another word or number: in the date "06.12.2026" nothing matches,
# because a number after "N." needs a space.
KEY_ENTRY = re.compile(rf"(?<![\w.\-/])(?:Q[ \t]*\.?[ \t]*)?(\d{{1,3}})[ \t]*(?:\.(?=[ \t(]|[A-Ha-h](?![a-z]))|[):]|[ \t][-–])[ \t]*"
                       rf"\(?({KEY_VALUE})\)?(?!\w|\.\d)")
KEY_LINE = re.compile(rf"(?m)^[ \t]*(\d{{1,3}})[ \t]+({KEY_VALUE})[ \t]*$")         # a table row: "7  B"
ANSWER_LINE = re.compile(rf"(?i)\b(?:correct[ \t]*answer|final[ \t]*answer|answer|ans)[ \t]*[:.\-]?[ \t]*"
                         rf"(\([a-h]\)|\(?(?-i:{VALUE})\)?)(?!\w)")
ANSWER_WHOLE_LINE = re.compile(rf"(?im)^[ \t]*(?:correct[ \t]*answer|final[ \t]*answer|answer|ans)[ \t]*[:.\-][ \t]*\(?(?:{VALUE})\)?[ \t]*\.?[ \t]*$")
QUESTION_START = re.compile(r"(?<![A-Za-z])Q[ \t]*\.[ \t]*(\d{1,3})")
# A line that ends the question and starts its solution (one-file layout). "Solution of the equation ..." is a question, not a marker:
# the word must be followed by ":" / "-" / the end of the line. "Answer:" counts only with something written after it (not an empty box).
SOLUTION_MARKER = re.compile(r"(?im)^[ \t]*(?:correct[ \t]+answer\b|final[ \t]+answer\b|(?:solution|explanation|sol\.?)[ \t]*(?=[:\-]|$)|"
                             r"(?:answer|ans)[ \t]*[:.\-][ \t]*(?=\S))")

MAX_PICTURE_BYTES = 5 * 1024 * 1024        # the question bank's limit for one picture
HEADER_ZONE = 0.065        # the top and bottom of a page (running title, page number) belong to no solution
LINE_SLACK = 25            # pixels: a fraction or power on the "Q.n" line may sit a little above the "Q"
TYPED_MIN_CHARACTERS = 50  # fewer characters per page than this on average: the PDF is a scan

NUMBER_HEADS = {"question", "question_no", "question_number", "q_no", "qno", "no", "no.", "number", "q", "#", "sr", "sr_no"}
ANSWER_HEADS = {"answer", "correct", "correct_answer", "correct_option", "ans", "key"}
SOLUTION_HEADS = {"solution", "explanation", "explain"}


@dataclass
class Found:
    """What the extra files (or the solution parts of the paper) say, all keyed by PRINTED question number."""
    key: dict = field(default_factory=dict)          # number -> answer, from the answer key
    solved: dict = field(default_factory=dict)       # number -> answer, from the solution ("Correct Answer: B")
    texts: dict = field(default_factory=dict)        # number -> solution text
    pictures: dict = field(default_factory=dict)     # number -> solution picture (PNG bytes)
    where: dict = field(default_factory=dict)        # number -> pages (1-based, of the solutions file) the solution is on
    pages: list = field(default_factory=list)        # the solutions file's pages as JPEG, for the review screen and the crop tool
    notes: list = field(default_factory=list)        # things staff should know about the files


def clean_answer(value: str) -> str:
    """"(b)" -> "B", "a , c" -> "A,C", " 12.50 " -> "12.50"."""
    value = re.sub(r"[()\s]", "", str(value)).upper().rstrip(".")
    if re.fullmatch(r"[A-H]{2,8}", value):                # "AC" written without a comma
        value = ",".join(value)
    return value


def _add(answers: dict, number: int, value: str, clashes: set) -> None:
    value = clean_answer(value)
    if number in answers and answers[number] != value:
        clashes.add(number)
    answers[number] = value


def parse_key_text(text: str) -> tuple[dict, set]:
    """({number: answer}, numbers given two different answers - those are dropped) from the text of an answer key."""
    answers, clashes = {}, set()
    for pattern in (KEY_ENTRY, KEY_LINE):
        for number, value in pattern.findall(text):
            _add(answers, int(number), value, clashes)
    return {n: a for n, a in answers.items() if n not in clashes}, clashes


def answer_in(text: str) -> str | None:
    """The answer a solution states ("Correct Answer: B"); the last one when it says so more than once."""
    values = ANSWER_LINE.findall(text)
    return clean_answer(values[-1]) if values else None


def without_answer_line(text: str) -> str:
    """The solution text without its "Correct Answer: B" line (the answer is filled in separately)."""
    return ANSWER_WHOLE_LINE.sub("", text).strip()


# ------------------------------------------------------------------ Excel and CSV

def table_rows(path: str, file_format: str) -> list[list[str]]:
    if file_format == "CSV":
        with open(path, encoding="utf-8-sig", newline="") as f:
            return [[c.strip() for c in row] for row in csv.reader(f)]
    # Excel: the hardened Office reader of the bulk import (size limits, no macros or external links, safe XML)
    from inst_paper.services import bulk_reader as office_reader
    office = office_reader.OfficeFile(path, "XLSX")
    try:
        with tempfile.TemporaryDirectory() as workdir:
            strings = office_reader._SharedStrings(office, workdir)
            book = office.small_xml("xl/workbook.xml")
            sheet = next(s for s in book.iter(f"{office_reader.NS}sheet") if s.get("state", "visible") == "visible")
            target = office.rels("xl/workbook.xml")[sheet.get(f"{office_reader.REL}id")]
            rows = []
            for _event, el in office.iterparse(target):
                if el.tag != f"{office_reader.NS}row":
                    continue
                cells = {office_reader._col_index(c.get("r", "")): office_reader._cell_value(c, strings)[0] for c in el.iter(f"{office_reader.NS}c")}
                rows.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
                el.clear()
            strings.close()
            return rows
    finally:
        office.close()


def parse_table(rows: list[list[str]], found: Found, answers: dict) -> None:
    """Rows of "question, answer[, solution]" (with or without that header row) into `answers` and `found.texts`."""
    rows = [r for r in rows if any(r)]
    if not rows:
        return
    head = [c.lower().strip().replace(" ", "_") for c in rows[0]]
    number_at = next((i for i, c in enumerate(head) if c in NUMBER_HEADS), None)
    answer_at = next((i for i, c in enumerate(head) if c in ANSWER_HEADS), None)
    solution_at = next((i for i, c in enumerate(head) if c in SOLUTION_HEADS), None)
    if number_at is None:                                        # no header row: the columns are in this order
        number_at, answer_at, solution_at = 0, 1, 2
    else:
        rows = rows[1:]
    cell = lambda row, at: row[at].strip() if at is not None and at < len(row) else ""          # noqa: E731
    clashes: set = set()
    for row in rows:
        number = re.fullmatch(r"(?:Q\.?\s*)?(\d{1,3})(?:\.0)?\.?", cell(row, number_at), re.I)
        if not number:
            continue
        n = int(number.group(1))
        if cell(row, answer_at):
            _add(answers, n, cell(row, answer_at), clashes)
        if cell(row, solution_at):
            found.texts[n] = cell(row, solution_at)
    for n in clashes:
        del answers[n]
    _note_clashes(found, clashes)


def _note_clashes(found: Found, clashes: set) -> None:
    if clashes:
        found.notes.append("Two different answers are given for question " + ", ".join(map(str, sorted(clashes))) + ": left blank.")


# ------------------------------------------------------------------ typed PDF solutions: cut by position

def is_typed(pages) -> bool:
    return sum(len(pages.pdf_characters(p)) for p in range(len(pages))) >= TYPED_MIN_CHARACTERS * len(pages)


def pdf_text(pages) -> str:
    return "\n".join(pages.pdf[p].get_textpage().get_text_bounded() for p in range(len(pages)))


def _starts(pages) -> list[tuple]:
    """Every "Q.n" printed in the file, as (page, box of its "Q", number)."""
    found = []
    for page in range(len(pages)):
        characters = pages.pdf_characters(page)
        text = "".join((c or " ")[0] for _, c in characters)          # one letter per box, so a match position is a box index
        found += [(page, characters[m.start()][0], int(m.group(1))) for m in QUESTION_START.finditer(text)]
    return found


def _has_gutter(pages, widths: list) -> bool:
    """Two columns even when no "Q.n" sits in the right one: text on the right half, and (almost) none printed over the middle."""
    middle = right = total = 0
    for page, width in enumerate(widths):
        height = pages.page_height(page)
        for box, character in pages.pdf_characters(page):
            if not character.strip() or box[3] < HEADER_ZONE * height or box[1] > (1 - HEADER_ZONE) * height:
                continue
            total += 1
            right += box[0] > 0.52 * width
            middle += 0.47 * width < (box[0] + box[2]) / 2 < 0.53 * width
    return right > 0 and middle < 0.01 * total


def cut_solutions(pages, found: Found) -> None:
    """For each "Q.n": everything printed from it to the next one - down the column, then on to the next column or page - as one
    picture. Sets found.pictures, found.where and found.solved."""
    from paper_reader.assemble import stack_pictures
    starts = _starts(pages)
    if not starts:
        found.notes.append("No “Q.n” question numbers were found in the solutions file, so no solutions were cut out of it.")
        return
    widths = [pages.page_width(p) for p in range(len(pages))]            # asked once: each call opens the page
    two_columns = any(box[0] > 0.45 * widths[page] for page, box, _ in starts) or _has_gutter(pages, widths)
    column = lambda page, box: int(two_columns and (box[0] + box[2]) / 2 >= widths[page] / 2)          # noqa: E731
    starts.sort(key=lambda s: (s[0], column(s[0], s[1]), s[1][1]))
    places = [(page, column(page, box), box[1]) for page, box, _ in starts]        # reading order, for the lookup below
    first_page, first_top = starts[0][0], starts[0][1][1] - LINE_SLACK
    boxes: dict = {}            # number -> {(page, column): [x0, y0, x1, y1]}
    texts: dict = {}            # number -> its characters, in the file's own order
    for page in range(len(pages)):
        width, height = widths[page], pages.page_height(page)
        characters = pages.pdf_characters(page)
        drawings = [b for b in pages.shapes(page) if b[2] - b[0] < 0.6 * width and b[3] - b[1] < 0.5 * height]       # not the page rules
        items = [(box, c) for box, c in characters] + [(box, "") for box in pages.picture_boxes(page) + drawings]
        for box, character in items:
            if box[3] < HEADER_ZONE * height or box[1] > (1 - HEADER_ZONE) * height or (page == first_page and box[3] < first_top):
                continue
            if not character and box[3] - box[1] < 4 and box[2] - box[0] > 0.4 * width:
                continue                                      # a long thin line ruled across the page
            place = (page, column(page, box), (box[1] + box[3]) / 2 + LINE_SLACK)
            before = bisect.bisect_right(places, place)          # the last "Q.n" at or above this item in reading order
            if not before:
                continue
            owner = starts[before - 1][2]
            texts.setdefault(owner, []).append(character)
            if character and not character.strip():
                continue                                      # a space has no ink: it must not widen the picture
            region = boxes.setdefault(owner, {}).setdefault((page, column(page, box)), list(box))
            region[:] = [min(region[0], box[0]), min(region[1], box[1]), max(region[2], box[2]), max(region[3], box[3])]
    repeated = {n for n in boxes if sum(1 for s in starts if s[2] == n) > 1}
    if repeated:
        found.notes.append("The solutions file numbers these questions more than once, so they were left out: " + ", ".join(map(str, sorted(repeated))))
    for n, regions in boxes.items():
        if n in repeated:
            continue
        crops = [pages.crop_png(Block(page, 0, "image", (b[0] - 6, b[1] - 6, b[2] + 6, b[3] + 6))) for (page, _), b in sorted(regions.items())]
        found.pictures[n] = stack_pictures(crops)
        found.where[n] = sorted({page + 1 for page, _ in regions})
        answer = answer_in("".join(texts[n]))
        if answer:
            found.solved[n] = answer


def docx_rows(path: str) -> list[list[str]]:
    """The rows of the first table of a Word file that has a "Q / Answer / Solution" style header, else []. A cell is its paragraphs' text."""
    import zipfile
    from defusedxml.ElementTree import parse
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as package:
        if package.getinfo("word/document.xml").file_size > 20 * 1024 * 1024:
            return []
        with package.open("word/document.xml") as f:
            body = parse(f).getroot().find(w + "body")
    for table in body.iter(w + "tbl"):
        rows = [[" ".join("".join(t.text or "" for t in p.iter(w + "t")) for p in cell.iter(w + "p")).strip() for cell in row.findall(w + "tc")]
                for row in table.findall(w + "tr")]
        head = [c.lower().strip().replace(" ", "_") for c in rows[0]] if rows else []
        if any(c in NUMBER_HEADS for c in head) and any(c in ANSWER_HEADS | SOLUTION_HEADS for c in head):
            at = next(i for i, c in enumerate(head) if c in ANSWER_HEADS) if any(c in ANSWER_HEADS for c in head) else None
            for row in rows[1:]:
                if at is not None and at < len(row):
                    row[at] = _answer_of(row[at])
            return rows
    return []


def _answer_of(cell: str) -> str:
    """"(B) 1.7" -> "B", "(A), (B)" -> "A,B", "4/3 ≈ 1.33" -> "1.33", "140 m" -> "140"; anything else is kept (and then left blank if it fits no question)."""
    letters = re.match(rf"\s*\(?([A-Ha-h](?:\s*\)?\s*,\s*\(?[A-Ha-h])*)\)?(?![A-Za-z])", cell)
    if letters:
        return re.sub(r"[\s)(]", "", letters.group(1))
    number = re.match(r"\s*(-?\d+(?:\.\d+)?)(?:\s*[^\d\s≈=/]{0,6})?\s*$", cell.split("≈")[-1])
    return number.group(1) if number else cell


# ------------------------------------------------------------------ solutions from blocks (scanned PDF, Word) and inside the paper

def split_solution(blocks: list[Block]) -> tuple[list[Block], list[Block]]:
    """(the blocks of the question, the blocks of its solution): the solution starts at the first line that says so."""
    for i, b in enumerate(blocks):
        if b.ignore or b.is_picture:
            continue
        marker = SOLUTION_MARKER.search(b.text)
        if not marker or (i == 0 and marker.start() == 0):        # the first block holds the question number: it cannot be a solution
            continue
        before, after = b.text[:marker.start()], b.text[marker.start():]
        if not before.strip():
            return blocks[:i], blocks[i:]
        # question and solution were read as one block: split its text, and its box in proportion to the lines
        share = before.count("\n") / max(1, b.text.count("\n") + 1)
        middle = b.box[1] + (b.box[3] - b.box[1]) * share
        head = replace(b, text=before, box=(b.box[0], b.box[1], b.box[2], middle))
        tail = replace(b, text=after, box=(b.box[0], middle, b.box[2], b.box[3]))
        return blocks[:i] + [head], [tail] + blocks[i + 1:]
    return blocks, []


def solution_text(blocks: list[Block]) -> str:
    return "\n".join(b.text.strip() for b in blocks if not b.ignore and not b.is_picture and b.text.strip())


def from_blocks(blocks: list[Block], found: Found, pages=None) -> None:
    """A scanned or Word solutions file, already read into blocks: one solution from each question number to the next."""
    from paper_reader.assemble import stack_pictures
    from paper_reader.numbering import find_starts, strip_number
    numbering = find_starts(blocks)
    if not numbering.starts:
        found.notes.append("No question numbers were found in the solutions file.")
        return
    ends = sorted(numbering.starts)[1:] + [len(blocks)]
    for start, end in zip(sorted(numbering.starts), ends):
        n, segment = numbering.starts[start], blocks[start:end]
        segment = [replace(segment[0], text=strip_number(segment[0].text, numbering.style))] + segment[1:]
        text = solution_text(segment)
        if answer_in(text):
            found.solved[n] = answer_in(text)
        if without_answer_line(text):
            found.texts[n] = without_answer_line(text)
        if pages is None:
            continue
        regions: dict = {}
        for b in segment:
            side = int((b.box[0] + b.box[2]) / 2 >= pages.page_width(b.page) / 2)
            box = regions.setdefault((b.page, side), list(b.box))
            box[:] = [min(box[0], b.box[0]), min(box[1], b.box[1]), max(box[2], b.box[2]), max(box[3], b.box[3])]
        found.pictures[n] = stack_pictures([pages.crop_png(Block(page, 0, "image", tuple(box))) for (page, _), box in sorted(regions.items())])
        found.where[n] = sorted({page + 1 for page, _ in regions})


# ------------------------------------------------------------------ the extra files

def read_files(files: dict, read_scan) -> Found:
    """`files` = {"key": (path, format), "solutions": (path, format)}, either may be missing. `read_scan(pages) -> blocks` runs the OCR
    model; it is only called for a scanned PDF. A file that cannot be read leaves a note; the paper itself is still used."""
    found = Found()
    for role, (path, file_format) in files.items():
        name = "answer key" if role == "key" else "solutions file"
        try:
            (_read_key if role == "key" else _read_solutions)(path, file_format, found, read_scan)
        except Exception as error:                       # noqa: BLE001  (a bad extra file must not lose the whole paper)
            found.notes.append(f"The {name} could not be read ({type(error).__name__}).")
    return found


def _read_key(path: str, file_format: str, found: Found, read_scan) -> None:
    if file_format in ("CSV", "XLSX"):
        parse_table(table_rows(path, file_format), found, found.key)
        return
    if file_format == "DOCX":
        from paper_reader.word import WordPaper
        if docx_rows(path):
            parse_table(docx_rows(path), found, found.key)
            return
        text = "\n".join(b.text for b in WordPaper(path).blocks)
    else:
        from paper_reader.pdf_pages import PdfPages
        pages = PdfPages(path)
        try:
            text = pdf_text(pages) if is_typed(pages) else "\n".join(b.text for b in read_scan(pages))
        finally:
            pages.close()
    found.key, clashes = parse_key_text(text.replace("\r", ""))
    _note_clashes(found, clashes)


def _read_solutions(path: str, file_format: str, found: Found, read_scan) -> None:
    if file_format in ("CSV", "XLSX"):
        parse_table(table_rows(path, file_format), found, found.solved)
        return
    from paper_reader.pdf_pages import PdfPages
    if file_format == "DOCX":
        from paper_reader import word, word_preview
        rows = docx_rows(path)
        if rows:                                                             # a "Q | Answer | Solution" table
            parse_table(rows, found, found.solved)
            return
        from_blocks(word.WordPaper(path).blocks, found)                      # exact text (and equations) from the file itself
        with tempfile.TemporaryDirectory() as workdir:
            copy = word_preview.make_pdf(path, workdir)                      # the pictures come from a PDF copy, when one can be made
            if copy:
                pages = PdfPages(copy)
                try:
                    cut_solutions(pages, found)
                    found.pages = [pages.page_jpeg(p) for p in range(len(pages))]
                finally:
                    pages.close()
        return
    pages = PdfPages(path)
    try:
        if is_typed(pages):
            cut_solutions(pages, found)
        else:
            from_blocks(read_scan(pages), found, pages)
        found.pages = [pages.page_jpeg(p) for p in range(len(pages))]
    finally:
        pages.close()


# ------------------------------------------------------------------ putting it on the questions

def _fits(answer: str, data: dict):
    """The draft's form of `answer` for this question, or None when it does not fit the question's type."""
    letters = [o["label"] for o in data.get("options") or []]
    wanted = answer.split(",")
    if data.get("type") == "MCQ":
        return answer if answer in letters else None
    if data.get("type") == "MSQ":
        return wanted if all(x in letters for x in wanted) else None
    if data.get("type") == "NAT":
        return {"value": answer, "tolerance": {"kind": "EXACT"}} if re.fullmatch(r"-?\d+(\.\d+)?", answer) else None
    return None


def apply(questions: list[dict], images: dict, found: Found, page_offset: int = 0) -> list[str]:
    """Fills the answer and the solution of each draft question from `found`, matching by printed number. Adds the solution pictures to
    `images`. `page_offset`: how many pages come before the solutions file's pages on the review screen. Returns notes for the paper."""
    numbers = [q["data"].get("printed_number") for q in questions]
    repeated = {n for n in numbers if n is not None and numbers.count(n) > 1}
    everything = set(found.key) | set(found.solved) | set(found.texts) | set(found.pictures)
    notes = list(found.notes)
    unanswered = []
    for q in questions:
        data, n = q["data"], q["data"].get("printed_number")
        if n is None or n in repeated:
            continue
        key, solved = found.key.get(n), found.solved.get(n)
        if key and solved and key != solved:
            q["flags"].append(f"The answer key says {key} but the solution says {solved}: the answer was left blank.")
        elif key or solved:
            answer = _fits(key or solved, data)
            if answer is None:
                q["flags"].append(f"The given answer “{key or solved}” does not fit this {data.get('type')} question: the answer was left blank.")
            else:
                data["answer"] = answer
        elif everything:
            unanswered.append(n)
        if n in found.texts:
            data["solution"] = found.texts[n][:5000]
        if n in found.pictures and len(found.pictures[n]) > MAX_PICTURE_BYTES:
            q["flags"].append("The solution picture is too large to keep: cut it again from the pages.")
        elif n in found.pictures:
            picture_id = hashlib.sha256(found.pictures[n]).hexdigest()
            images[picture_id] = found.pictures[n]
            data["solution_image"], data["use_solution_picture"] = picture_id, True
            data["solution_pages"] = [page_offset + p for p in found.where.get(n, [])]
    if repeated and everything:
        notes.append("Question numbers used twice got no answer or solution: " + ", ".join(map(str, sorted(repeated))))
    extra = everything - set(numbers)
    if extra:
        notes.append("Answers or solutions with no matching question: " + ", ".join(map(str, sorted(extra))))
    if unanswered:
        notes.append("No answer was found for question " + ", ".join(map(str, unanswered)))
    return notes
