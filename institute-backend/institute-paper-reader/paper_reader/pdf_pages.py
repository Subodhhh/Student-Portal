"""A PDF as a page source: renders pages to pictures (for the OCR and for cutting out diagrams) and reads the PDF's own text.

Pages are rendered at 200 dpi, the size the layout and reading models were tested with. A page is rendered once and kept while the
paper is processed (a 100-page paper at 200 dpi is a few hundred MB at most; pages are released with close()).
"""
import io

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from paper_reader.blocks import CROP_MARGIN, Block

DPI = 200
PIXELS_TO_POINTS = 72 / DPI          # a PDF measures in points (1/72 inch)
TEXT_MARGIN = 2                      # pixels: a letter whose middle is this close outside a block still belongs to it


PREVIEW_WIDTH = 1654           # pixels: the full page at 200 dpi, so staff can cut crisp pictures out of it with the crop tool (the screen shrinks it)


RULE_THICKNESS = 12            # points: a line this thin or thinner is a rule, not a filled shape
RULE_LENGTH = 0.6              # a rule is longer than this share of the page's height (column divider) or width (header/footer rule)
RULE_EDGE = 0.1                # a header/footer rule lies in the top or bottom tenth of the page


def _is_page_rule(left, bottom, right, top, width, height) -> bool:
    """True for a thin line that belongs to the page layout: a vertical divider between two columns, or a long horizontal rule near the
    top or bottom edge. Drawings built from other lines would otherwise swallow such a divider and cover half the page."""
    if right - left <= RULE_THICKNESS and top - bottom >= RULE_LENGTH * height:
        return True
    near_edge = top <= RULE_EDGE * height or bottom >= (1 - RULE_EDGE) * height or (height - top) <= RULE_EDGE * height or (height - bottom) >= (1 - RULE_EDGE) * height
    return top - bottom <= RULE_THICKNESS and right - left >= RULE_LENGTH * width and near_edge


class PdfPages:
    def __init__(self, path: str):
        self.pdf = pdfium.PdfDocument(path)
        self._rendered = {}
        self._characters = {}              # page -> the PDF's own characters (read once: every block asks for them)

    def __len__(self) -> int:
        return len(self.pdf)

    def close(self) -> None:
        self.pdf.close()
        self._rendered.clear()
        self._characters.clear()

    def image(self, page: int):
        """The page as an RGB picture (PIL)."""
        if page not in self._rendered:
            self._rendered[page] = self.pdf[page].render(scale=DPI / 72).to_pil().convert("RGB")
        return self._rendered[page]

    def page_jpeg(self, page: int) -> bytes:
        """A smaller copy of the page for the review screen (staff compare it with the question)."""
        picture = self.image(page)
        picture = picture.resize((PREVIEW_WIDTH, round(picture.height * PREVIEW_WIDTH / picture.width)))
        out = io.BytesIO()
        picture.save(out, format="JPEG", quality=85)
        return out.getvalue()

    def ink(self, block: Block) -> float:
        area = self.image(block.page).crop(tuple(int(v) for v in block.box)).convert("L")
        pixels = list(area.getdata())
        return sum(1 for v in pixels if v < 140) / (len(pixels) or 1)

    def crop_png(self, block: Block) -> bytes:
        x0, y0, x1, y1 = block.box
        cut = self.image(block.page).crop((max(0, int(x0) - CROP_MARGIN), max(0, int(y0) - CROP_MARGIN),
                                           int(x1) + CROP_MARGIN, int(y1) + CROP_MARGIN))
        out = io.BytesIO()
        cut.save(out, format="PNG")
        return out.getvalue()

    def text_under(self, block: Block) -> str:
        """The text the PDF itself stores in the block's area (every letter whose middle lies inside it); empty for a scan (no text layer).
        Going letter by letter, not by the area, means a letter cut by the block's edge counts for the block that holds most of it."""
        x0, y0, x1, y1 = block.box
        return "".join(c for (left, top, right, bottom), c in self.pdf_characters(block.page)
                       if x0 - TEXT_MARGIN <= (left + right) / 2 <= x1 + TEXT_MARGIN and y0 - TEXT_MARGIN <= (top + bottom) / 2 <= y1 + TEXT_MARGIN)

    def shapes(self, page: int) -> list[tuple]:
        """Every line and shape the PDF itself draws on the page, each as a rectangle in pixels (x0, y0, x1, y1).
        A scanned paper draws nothing (it is one picture), so the list is empty and the layout model alone is used."""
        pdf_page = self.pdf[page]
        height = pdf_page.get_height()
        width = pdf_page.get_width()
        boxes = []
        for shape in pdf_page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_PATH]):
            left, bottom, right, top = shape.get_bounds()                   # PDF units: points, y grows upwards
            if right <= 0 or left >= width or top <= 0 or bottom >= height:      # lies wholly off the page: not printed, and a crop of it would be black
                continue
            if _is_page_rule(left, bottom, right, top, width, height):      # a column divider or the header/footer rule: part of the page, not of a drawing
                continue
            boxes.append((left / PIXELS_TO_POINTS, (height - top) / PIXELS_TO_POINTS, right / PIXELS_TO_POINTS, (height - bottom) / PIXELS_TO_POINTS))
        return boxes

    def picture_boxes(self, page: int) -> list[tuple]:
        """Every picture (an image object) the PDF holds on the page, each as a rectangle in pixels (x0, y0, x1, y1)."""
        pdf_page = self.pdf[page]
        height = pdf_page.get_height()
        boxes = []
        for item in pdf_page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
            left, bottom, right, top = item.get_bounds()
            boxes.append((left / PIXELS_TO_POINTS, (height - top) / PIXELS_TO_POINTS, right / PIXELS_TO_POINTS, (height - bottom) / PIXELS_TO_POINTS))
        return boxes

    def page_width(self, page: int) -> float:
        """The width of the page in pixels."""
        return self.pdf[page].get_width() / PIXELS_TO_POINTS

    def pdf_characters(self, page: int) -> list[tuple]:
        """The PDF's own characters on the page, each as (rectangle in pixels, character), for finding text the layout model missed
        and for checking the reading against the PDF. A scan has none."""
        if page not in self._characters:
            self._characters[page] = self._read_characters(page)
        return self._characters[page]

    def _read_characters(self, page: int) -> list[tuple]:
        pdf_page = self.pdf[page]
        height = pdf_page.get_height()
        try:
            text_page = pdf_page.get_textpage()
            found = []
            for i in range(text_page.count_chars()):
                left, bottom, right, top = text_page.get_charbox(i)       # PDF units: points, y grows upwards
                found.append(((left / PIXELS_TO_POINTS, (height - top) / PIXELS_TO_POINTS, right / PIXELS_TO_POINTS, (height - bottom) / PIXELS_TO_POINTS),
                              text_page.get_text_range(i, 1)))
            return found
        except Exception:                       # noqa: BLE001  (a page without a usable text layer)
            return []

    def page_height(self, page: int) -> float:
        """The height of the page in pixels."""
        return self.pdf[page].get_height() / PIXELS_TO_POINTS
