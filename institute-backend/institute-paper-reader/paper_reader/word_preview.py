"""Page pictures for a Word paper, so staff can compare each question with a page while reviewing (as they do for a PDF).

A Word file has no pages of its own: they only exist once Word (or LibreOffice) lays the text out. So LibreOffice makes a PDF copy of the
.docx and we only LOOK at that copy: the questions are still read straight from the .docx (word.py), never from the PDF.

Three steps:  1. LibreOffice turns the .docx into a PDF (make_pdf)      2. each page becomes a small picture
              3. each question is given the page(s) its text is found on (assign_pages)
The pictures are a preview: page breaks may differ a little from what Word shows. If any step fails the paper is still read; it just has
no page pictures (page_pictures returns None).

Safety: the .docx is a file from an unknown person. LibreOffice runs without a shell, in its own empty profile folder, with a time limit,
and its whole process group is killed on timeout. Macros do not run in a headless conversion.
"""
import hashlib
import os
import re
import signal
import subprocess
import tempfile

CONVERT_SECONDS = 180            # a long paper takes well under a minute; more than this means LibreOffice is stuck
KEY_CHARACTERS = 25              # how much of a question's text is searched for on the pages
MIN_KEY_CHARACTERS = 12          # a shorter piece of text could match anywhere
MAX_QUESTION_PAGES = 3           # a question never needs more pages than this; a wrong far-away match is cut off


def make_pdf(docx_path: str, folder: str) -> str | None:
    """The PDF copy of the Word file (made inside `folder`), or None when LibreOffice is missing, fails or takes too long."""
    command = ["soffice", f"-env:UserInstallation=file://{os.path.join(folder, 'profile')}", "--headless", "--norestore",
               "--convert-to", "pdf", "--outdir", folder, docx_path]
    try:
        process = subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env={"PATH": os.environ.get("PATH", ""), "HOME": folder})
    except OSError:
        return None
    try:
        process.wait(timeout=CONVERT_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)               # soffice starts a child (soffice.bin): kill the whole group
        process.wait()
        return None
    pdf = os.path.join(folder, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    return pdf if process.returncode == 0 and os.path.exists(pdf) else None


def _plain(text: str) -> str:
    """Only lower-case letters and digits: the same text compares equal whatever the spacing, line breaks or punctuation."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _without_equations(text: str) -> str:
    """Equations are written as \\( ... \\) in the draft but are drawn as symbols on the page, so they cannot be searched for."""
    return re.sub(r"\\\(.*?\\\)|\\\[.*?\\\]", " ", text, flags=re.S)


def _find(page_texts: list[str], key: str, start: int, from_index: int = 0) -> tuple[int, int] | None:
    """(page, position in the page's text) of the first place, from page `start` on, that holds the key; None for a key that is too short
    to trust, or not found. `from_index` only applies to the first page searched."""
    if len(key) < MIN_KEY_CHARACTERS:
        return None
    for n in range(start, len(page_texts)):
        at = page_texts[n].find(key, from_index if n == start else 0)
        if at >= 0:
            return n, at
    return None


def assign_pages(questions: list[dict], page_texts: list[str]) -> list[tuple | None]:
    """Sets data["pages"] (page numbers from 1) of every question from the text of the pages (one string per page).
    Questions come in page order, so each search starts where the previous question ended. A question that cannot be found gets no page.
    Returns, per question, where it lies in the text: (first page, position of its start, last page, position of its end), or None."""
    at, spans = (0, 0), []
    for q in questions:
        data = q["data"]
        texts = [_plain(_without_equations(p["value"])) for p in data["stem"] if p["type"] == "text"]
        texts = [t for t in texts if t]
        first = _find(page_texts, texts[0][:KEY_CHARACTERS], *at) if texts else None
        if first is None:
            data["pages"] = []
            spans.append(None)
            continue
        last_text = _plain(_without_equations(data["options"][-1]["text"])) if data["options"] else texts[-1]
        key = last_text[-KEY_CHARACTERS:]
        last = _find(page_texts, key, *first)
        if last is None or last[0] > first[0] + MAX_QUESTION_PAGES - 1:
            last = (first[0], first[1] + len(texts[0][:KEY_CHARACTERS]))           # the end was not found: the question is taken to end where it begins
        else:
            last = (last[0], last[1] + len(key))
        data["pages"] = list(range(first[0] + 1, last[0] + 2))
        at = last
        spans.append((first[0], first[1], last[0], last[1]))
    return spans


FOOTER_ZONE = 0.06               # the top and bottom 6% of a page hold a header or a page number, never a question


def _picture_of(pages, streams, first: int, top: float, last: int, bottom: float) -> bytes | None:
    """One PNG of the content printed from height `top` on page `first` down to height `bottom` on page `last` (the pages between in full).
    Each page piece is cut to its own content, without the header and footer zones."""
    from paper_reader.assemble import stack_pictures
    from paper_reader.blocks import Block
    pieces = []
    for n in range(first, last + 1):
        height = pages.page_height(n)
        y0, y1 = (top if n == first else 0), (bottom if n == last else height)
        content = [box for box, _ in pages.pdf_characters(n)] + pages.picture_boxes(n)
        content = [b for b in content if b[1] >= y0 - 1 and b[3] <= y1 + 1 and b[1] > FOOTER_ZONE * height and b[3] < (1 - FOOTER_ZONE) * height]
        if content:
            box = (min(b[0] for b in content), min(b[1] for b in content), max(b[2] for b in content), max(b[3] for b in content))
            pieces.append(pages.crop_png(Block(n, 0, "image", box)))
    return stack_pictures(pieces) if pieces else None


def whole_question_pictures(pages, streams: list[list[tuple]], spans: list[tuple | None], questions: list[dict], images: dict[str, bytes]) -> None:
    """Gives every question found on the pages its picture version: a picture of the question (everything printed from where it starts to
    where its first option starts) and its options as they are (Word's text is exact, so options stay text). When the first option cannot
    be found, one picture of the whole question is used and the options are only their letters.
    `streams[n]` = the (box, character) pairs of page n that were searched (letters and digits only). Sets data["picture_version"] and,
    when the reader had a reason to prefer pictures, data["use_picture"]."""
    texts = ["".join(c for _, c in stream) for stream in streams]
    for i, (q, span) in enumerate(zip(questions, spans)):
        data = q["data"]
        data["picture_version"], data["use_picture"] = None, False
        if span is None:
            continue
        first, start, last, _ = span
        following = next((s for s in spans[i + 1:] if s is not None), None)         # where the next question starts
        top = streams[first][start][0][1]
        end = streams[following[0]][following[1]][0][1] if following and following[0] == last else pages.page_height(last)
        key = _plain(_without_equations(data["options"][0]["text"]))[:KEY_CHARACTERS] if data["options"] else ""
        at = _find(texts, key, first, start)
        question = None
        if at is not None and at[0] <= last and (at[0], streams[at[0]][max(at[1] - 1, 0)][0][1]) > (first, top):       # the first option lies below the start
            option_top = streams[at[0]][max(at[1] - 1, 0)][0][1]                   # the letter before the option's text
            question = _picture_of(pages, streams, first, top, at[0], option_top - 2)
        if question is not None:
            version = {"stem": [{"type": "image", "value": _save(images, question)}], "options": [dict(o) for o in data["options"]]}
        else:
            whole = _picture_of(pages, streams, first, top, last, end)
            letters = [o["label"] for o in data["options"]] or (list("ABCD") if data["type"] in ("MCQ", "MSQ") else [])
            version = whole and {"stem": [{"type": "image", "value": _save(images, whole)}], "options": [{"label": x, "text": x, "image": None} for x in letters]}
        if version:
            data["picture_version"], data["use_picture"] = version, bool(data.get("picture_reason"))


def _save(images: dict[str, bytes], png: bytes) -> str:
    picture_id = hashlib.sha256(png).hexdigest()
    images[picture_id] = png
    return picture_id


def page_pictures(docx_path: str, questions: list[dict], images: dict[str, bytes]) -> dict[int, bytes] | None:
    """The pages of the Word paper as small JPEGs (page number from 1). As a side effect every question gets its `pages` and its picture of
    the whole question (stored in `images`). None (every question left without pages) when no PDF copy could be made."""
    with tempfile.TemporaryDirectory(prefix="word-preview-") as folder:
        pdf = make_pdf(docx_path, folder)
        if pdf is None:
            return None
        from paper_reader.pdf_pages import PdfPages          # late: pypdfium2 is only needed once there is a PDF
        pages = PdfPages(pdf)
        try:
            streams = [[(box, c.lower()) for box, c in pages.pdf_characters(n) if c.isascii() and c.isalnum()] for n in range(len(pages))]
            texts = ["".join(c for _, c in stream) for stream in streams]
            spans = assign_pages(questions, texts)
            whole_question_pictures(pages, streams, spans, questions, images)
            return {n + 1: pages.page_jpeg(n) for n in range(len(pages))}
        finally:
            pages.close()
