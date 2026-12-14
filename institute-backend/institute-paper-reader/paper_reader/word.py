"""Reading a Word (.docx) question paper directly, without OCR.

A .docx file already knows its own text, its equations and its pictures, so nothing needs to be "recognised": we walk through the
paragraphs in order and turn each piece into the same kind of *block* the OCR produces. After that the very same assembler (assemble.py)
builds the questions, so a Word paper and a scanned paper end up in the same draft.

Word has no page coordinates, so blocks are given made-up positions that only keep the *order* and the *line*: a paragraph is a row, and
the pieces on that row (text, picture, text, picture ...) sit left to right. That is all the assembler needs to tie an option picture to
the letter beside it.

Safety: a .docx is a zip file from an unknown person. We read only the parts we need, refuse oversized parts and use defusedxml.
"""
import io
import re
import zipfile
from typing import Callable

from defusedxml.ElementTree import parse as parse_xml
from PIL import Image

from paper_reader import answers, omml, word_preview
from paper_reader.assemble import assemble
from paper_reader.blocks import Block

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
M = omml.M

MAX_DOCUMENT_BYTES = 200 * 1024 ** 2        # the text part of the file
MAX_PICTURE_BYTES = 20 * 1024 ** 2
MAX_PICTURE_PIXELS = 40_000_000
EMU_PER_PIXEL = 9525                        # Word measures pictures in EMU (1/914400 inch); 9525 EMU = 1 pixel at 96 dpi
ROW_HEIGHT = 40                             # made-up page geometry: every paragraph row is this tall, 20 apart
ROW_GAP = 20
TEXT_PIXELS_PER_CHARACTER = 9
CHARACTERS_PER_PAGE = 3000                  # used only to estimate pages when the file has no page breaks stored


class WordPaper:
    """The parsed file: blocks in reading order plus the picture bytes (also serves as the assembler's page source)."""

    def __init__(self, path: str):
        self.blocks: list[Block] = []
        self.pictures: dict[int, bytes] = {}          # id(block) -> PNG/JPEG bytes
        self.page_breaks = 0
        self.characters = 0
        self._read(path)

    # ---- the assembler's page source: no scan, so no ink, no own text
    def ink(self, block: Block) -> float:
        return 1.0

    def crop_png(self, block: Block) -> bytes:
        return self.pictures.get(id(block)) or _placeholder()      # an unreadable picture is flagged (block notes); a grey square stands in

    def text_under(self, block: Block) -> str:
        return ""

    @property
    def pages(self) -> int:
        return max(1 + self.page_breaks, -(-self.characters // CHARACTERS_PER_PAGE))

    # ---- reading
    def _read(self, path: str) -> None:
        with zipfile.ZipFile(path) as package:
            if package.getinfo("word/document.xml").file_size > MAX_DOCUMENT_BYTES:
                raise ValueError("The Word file is too large to read.")
            with package.open("word/document.xml") as f:
                body = parse_xml(f).getroot().find(W + "body")
            relationships = self._relationships(package)
            row = 0
            for paragraph in body.iter(W + "p"):
                row = self._paragraph(paragraph, package, relationships, row)

    @staticmethod
    def _relationships(package: zipfile.ZipFile) -> dict[str, str]:
        """{relationship id: file name inside word/} for the pictures."""
        try:
            with package.open("word/_rels/document.xml.rels") as f:
                root = parse_xml(f).getroot()
        except KeyError:
            return {}
        return {rel.get("Id"): rel.get("Target") for rel in root if rel.get("Type", "").endswith("/image")}

    def _paragraph(self, paragraph, package, relationships, row: int) -> int:
        """Turn one Word paragraph into blocks on one made-up row. Returns the next free row."""
        pieces: list[tuple[str, str | bytes, list[str]]] = []      # ("text", string, notes) or ("picture", bytes, notes)
        text, notes = "", []
        for node in paragraph.iter():
            if node.tag == W + "t":
                text += node.text or ""
            elif node.tag == W + "tab":
                text += " "
            elif (node.tag == W + "br" and node.get(W + "type") == "page") or node.tag == W + "lastRenderedPageBreak":
                self.page_breaks += 1
            elif node.tag == M + "oMath":
                latex, unknown = omml.convert(node)
                text += f"\\({latex}\\)"
                if unknown:
                    notes.append("An equation could not be fully converted (" + ", ".join(sorted(set(unknown))) + "); check it")
            elif node.tag == A + "blip":
                if text.strip():
                    pieces.append(("text", text, notes))
                    text, notes = "", []
                data = self._picture(package, relationships.get(node.get(R + "embed")))
                pieces.append(("picture", data, [] if data else ["A picture could not be read from the Word file"]))
        if text.strip():
            pieces.append(("text", text, notes))
        if not pieces:
            return row
        top, x = row * (ROW_HEIGHT + ROW_GAP), 100
        for kind, value, piece_notes in pieces:
            if kind == "text":
                width = max(40, len(value) * TEXT_PIXELS_PER_CHARACTER)
                block = Block(0, len(self.blocks), "text", (x, top, x + width, top + ROW_HEIGHT), re.sub(r"\s+", " ", value).strip())
                self.characters += len(value)
            else:
                width = 200
                block = Block(0, len(self.blocks), "image", (x, top, x + width, top + ROW_HEIGHT * 3))
                if value:
                    self.pictures[id(block)] = value
            block.notes = piece_notes
            self.blocks.append(block)
            x += width + 20
        return row + (3 if any(k == "picture" for k, _, _ in pieces) else 1)

    @staticmethod
    def _picture(package: zipfile.ZipFile, target: str | None) -> bytes | None:
        if not target:
            return None
        name = "word/" + target.lstrip("/").removeprefix("word/")
        try:
            if package.getinfo(name).file_size > MAX_PICTURE_BYTES:
                return None
            raw = package.read(name)
        except KeyError:
            return None
        return _as_png(raw)


def _placeholder() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 40), "#cccccc").save(out, format="PNG")
    return out.getvalue()


def _as_png(raw: bytes) -> bytes | None:
    """The picture as a PNG (Word keeps JPEG, GIF, ... too), or None when it is not a real, reasonably sized image."""
    try:
        with Image.open(io.BytesIO(raw)) as picture:
            if picture.width * picture.height > MAX_PICTURE_PIXELS:
                return None
            out = io.BytesIO()
            picture.convert("RGBA" if picture.mode in ("RGBA", "LA", "P") else "RGB").save(out, format="PNG")
            return out.getvalue()
    except Exception:                       # noqa: BLE001  (anything Pillow cannot open is not a usable picture)
        return None


def page_count(path: str) -> int:
    return WordPaper(path).pages


def read(path: str, on_progress: Callable[[int], None], with_solutions: bool = False):
    """The paper service's ReadResult for a Word file. `with_solutions`: the answer and solution are printed under each question."""
    from inst_paper.services.paper_read import ReadResult
    paper = WordPaper(path)
    from paper_reader import equations
    assembled = assemble(paper.blocks, paper, equations.check if equations.available() else None, with_solutions)
    on_progress(paper.pages)
    questions = [{"data": q["data"], "flags": q["flags"]} for q in assembled.questions]
    paper_flags = list(assembled.paper_flags)
    images = dict(assembled.images)
    pictures = word_preview.page_pictures(path, questions, images)       # a PDF copy, only for the pages staff see (sets each question's pages and whole picture)
    if pictures is None:
        for q in questions:
            q["data"]["pages"] = []                              # the made-up page of a Word block means nothing
        paper_flags.append("Page pictures could not be made for this Word file, so the review page shows no pages. The questions were read normally.")
    if with_solutions:          # a picture cut from a page of this paper would show the solution too: a Word paper's text is exact anyway
        for q in questions:
            q["data"]["picture_version"], q["data"]["use_picture"] = None, False
    if assembled.solutions is not None:
        paper_flags += answers.apply(questions, images, assembled.solutions)
    return ReadResult(questions=questions, paper_flags=paper_flags, images=images, pages=pictures or {})
