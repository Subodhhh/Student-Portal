"""Cutting a page into blocks (paragraphs, formulas, pictures, tables) with the PP-DocLayoutV4 layout model, in reading order.

Settings are the ones tested in Phase 0: confidence threshold 0.3 (the model's own recommended value) and overlapping-box removal on.
The model looks at the page rendered at 144 dpi; the reading model later gets crops from a 200 dpi render, so boxes are scaled by
200/144 when they are handed on (see reader.py).
"""
import numpy as np

from paper_reader.blocks import PICTURE_LABELS, share_inside, area

MODEL_NAME = "PP-DocLayoutV4"
THRESHOLD = 0.3
LAYOUT_DPI = 144
IGNORED_LABELS = {"header", "footer", "number"}          # running headers, footers and page numbers are not part of any question
INSIDE_ANOTHER = 0.9                                      # a box this much inside a bigger text box is read as part of that one


class PageLayout:
    def __init__(self, device: str = "gpu"):
        from paddleocr import LayoutDetection           # imported here: only the worker image has the OCR libraries
        self.model = LayoutDetection(model_name=MODEL_NAME, device=device, threshold=THRESHOLD, layout_nms=True)

    def boxes(self, page_image) -> list[dict]:
        """[{"label", "box": (x0, y0, x1, y1)}] of one page (a PIL picture rendered at LAYOUT_DPI), in reading order."""
        result = next(iter(self.model.predict(np.array(page_image)[:, :, ::-1])))         # PIL is RGB, the model wants BGR
        found = [b for b in result["boxes"] if b["label"] not in IGNORED_LABELS]
        return in_reading_order(found)


def in_reading_order(found: list[dict]) -> list[dict]:
    """Boxes sorted by the model's reading order. Boxes without an order (tables) go before the first box that starts lower on the page.
    A box lying inside a bigger text box (an inline formula in a sentence) is dropped, so nothing is read twice."""
    ordered = sorted((b for b in found if b.get("order") is not None), key=lambda b: b["order"])
    for b in (b for b in found if b.get("order") is None):
        spot = next((i for i, o in enumerate(ordered) if o["coordinate"][1] > b["coordinate"][1]), len(ordered))
        ordered.insert(spot, b)
    kept = [b for b in ordered if not any(
        o is not b and o["label"] not in PICTURE_LABELS and area(o["coordinate"]) > area(b["coordinate"])
        and share_inside(b["coordinate"], o["coordinate"]) > INSIDE_ANOTHER for o in ordered)]
    return [{"label": b["label"], "box": tuple(b["coordinate"])} for b in kept]
