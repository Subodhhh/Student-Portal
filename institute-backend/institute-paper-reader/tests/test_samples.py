"""Accuracy check on real papers (the owner's sample papers; they are not kept in the repository).

Set PAPER_SAMPLES to a folder holding, for each paper NAME, `NAME.pdf` and `NAME.blocks.json` (what the page reader read from it, as
written by paper_reader.reader.dump_blocks). Skipped when the folder is not given.
The expectations are the results measured in Phase 0 (docs/institute-portal/PAPER_OCR_UPLOAD_PLAN.md): they may only get better."""
import json
import os

import pytest

pdfium = pytest.importorskip("pypdfium2")
SAMPLES = os.environ.get("PAPER_SAMPLES")
pytestmark = pytest.mark.skipif(not SAMPLES, reason="PAPER_SAMPLES is not set")

from paper_reader import equations  # noqa: E402
from paper_reader.assemble import assemble  # noqa: E402
from paper_reader.pdf_pages import PdfPages  # noqa: E402
from paper_reader.reader import load_blocks  # noqa: E402

# name -> (questions, at most this many flagged)
EXPECTED = {"paperA": (50, 5), "paperB": (50, 0), "flt14": (25, 0), "exambro": (5, 1)}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_measured_accuracy_does_not_get_worse(name):
    questions, max_flagged = EXPECTED[name]
    path = os.path.join(SAMPLES, name)
    if not os.path.exists(path + ".blocks.json"):
        pytest.skip(f"{name} was not provided")
    pages = PdfPages(path + ".pdf")
    result = assemble(load_blocks(path + ".blocks.json"), pages, equations.check if equations.available() else None)
    flagged = sum(1 for q in result.questions if q["flags"])
    assert len(result.questions) == questions
    assert flagged <= max_flagged, [(q["number"], q["flags"]) for q in result.questions if q["flags"]]
