"""The paper reader the worker uses (PAPER_READER="paper_reader.reader:PaddleVLReader").

    PDF  -> pages rendered -> layout model cuts blocks -> reading model reads each block -> assemble -> questions
    Word -> read directly from the file, no OCR (word.py)

It implements the PaperReader interface of the paper service (inst_paper/services/paper_read.py), so the job code never knows which
model or file type is behind it.
"""
import json
import os
from typing import Callable

import pypdfium2 as pdfium

from paper_reader import answers, equations
from paper_reader.assemble import assemble
from paper_reader.blocks import Block
from paper_reader.layout import LAYOUT_DPI, PageLayout
from paper_reader.pdf_pages import DPI, PdfPages

SCALE_TO_READING_DPI = DPI / LAYOUT_DPI


class PaddleVLReader:
    def __init__(self):
        self.layout = self.model = None            # loaded on first use: the models take a minute to start and need the GPU

    def page_count(self, path: str, file_format: str) -> int:
        if file_format == "DOCX":
            from paper_reader import word
            return word.page_count(path)
        document = pdfium.PdfDocument(path)
        try:
            return len(document)
        finally:
            document.close()

    def read(self, path: str, file_format: str, on_progress: Callable[[int], None], answer_files: dict | None = None,
             with_solutions: bool = False):
        """Read the whole paper. `on_progress(pages_finished)` is called after every block, so a slow page never looks like a dead worker.
        `answer_files` = {"key" / "solutions": (path, format)} uploaded with the paper. `with_solutions`: the paper itself prints the
        answer and solution under each question."""
        if file_format == "DOCX":
            from paper_reader import word
            result = word.read(path, on_progress, with_solutions)
        else:
            pages = PdfPages(path)
            try:
                blocks = self._read_blocks(pages, on_progress)
                assembled = assemble(blocks, pages, equations.check if equations.available() else None, with_solutions)
                result = _as_result(assembled)
                result.pages = {n + 1: pages.page_jpeg(n) for n in range(len(pages))}
                if assembled.solutions is not None:          # solutions printed in the paper itself
                    result.paper_flags += answers.apply(result.questions, result.images, assembled.solutions)
            finally:
                pages.close()
        if answer_files:
            # a scanned file needs the model; the paper's progress count stays where it is while it runs
            found = answers.read_files(answer_files, lambda pages: self._read_blocks(pages, lambda _n: on_progress(len(result.pages))))
            offset = max(result.pages, default=0)           # the solutions file's pages are shown after the paper's pages
            result.paper_flags += answers.apply(result.questions, result.images, found, offset)
            result.pages.update({offset + n: jpeg for n, jpeg in enumerate(found.pages, start=1)})
        return result

    def read_picture(self, png: bytes) -> str:
        """The text of one picture (a solution), block by block like a page. Used when staff ask for a solution's text."""
        import io

        from PIL import Image
        with Image.open(io.BytesIO(png)) as opened:
            image = opened.convert("RGB")
        self._load()
        small = image.resize((max(1, round(image.width / SCALE_TO_READING_DPI)), max(1, round(image.height / SCALE_TO_READING_DPI))))
        texts = []
        for found in self.layout.boxes(small):
            box = tuple(round(v * SCALE_TO_READING_DPI) for v in found["box"])
            if not Block(0, 0, found["label"], box).is_picture:
                texts.append(self.model.read(image, box, found["label"])[0])
        if not texts:                                   # the layout model saw no block: read the whole picture as text
            texts.append(self.model.read(image, (0, 0, image.width, image.height), "text")[0])
        return "\n".join(t.strip() for t in texts if t.strip())

    def _load(self) -> None:
        if self.layout is None:
            from paper_reader.vl_model import PaddleVL
            self.model = PaddleVL()        # torch first: paddle and torch bring their own copies of the CUDA libraries, and torch must win
            self.layout = PageLayout()

    def _read_blocks(self, pages: PdfPages, on_progress: Callable[[int], None]) -> list[Block]:
        self._load()
        blocks = []
        for page in range(len(pages)):
            image = pages.image(page)
            layout_image = image.resize((round(image.width / SCALE_TO_READING_DPI), round(image.height / SCALE_TO_READING_DPI)))
            for order, found in enumerate(self.layout.boxes(layout_image)):
                box = tuple(round(v * SCALE_TO_READING_DPI) for v in found["box"])
                block = Block(page, order, found["label"], box)
                if not block.is_picture:
                    block.text, block.tokens = self.model.read(image, box, found["label"])
                blocks.append(block)
                on_progress(page)
        on_progress(len(pages))
        return blocks


def _as_result(assembled):
    """The paper service's ReadResult (imported late: this package also runs on its own, without the service installed)."""
    from inst_paper.services.paper_read import ReadResult
    return ReadResult(questions=[{"data": q["data"], "flags": q["flags"]} for q in assembled.questions],
                      paper_flags=assembled.paper_flags, images=assembled.images)


def dump_blocks(blocks: list[Block], path: str) -> None:
    """Save the blocks a model read (for tests and for re-running the assembler without the GPU)."""
    with open(path, "w") as f:
        json.dump([{"page": b.page, "order": b.order, "label": b.label, "box": b.box, "text": b.text, "tokens": b.tokens} for b in blocks], f)


def load_blocks(path: str) -> list[Block]:
    with open(path) as f:
        return [Block(d["page"], d["order"], d["label"], tuple(d["box"]), d["text"], d["tokens"]) for d in json.load(f)]
