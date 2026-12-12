"""One REAL paper through the whole chain: upload API -> worker -> OCR models on the GPU -> draft questions -> API.

Opt-in (needs the GPU, the model files and about 10 minutes per page of questions):
    PAPER_E2E_PDF=/path/to/paper.pdf  python -m pytest tests/test_paper_reads_real.py -s
It never runs in the normal test suite."""
import json
import os

import pytest

from institute_common.config import settings
from inst_paper.services import paper_read
from tests.test_bulk_import import bi, store  # noqa: F401  (fixtures)
from tests.test_paper_reads import API, job_of, upload

PDF = os.environ.get("PAPER_E2E_PDF")
pytestmark = pytest.mark.skipif(not PDF, reason="PAPER_E2E_PDF is not set")


def test_a_real_paper_is_read_into_a_draft(client, world, bi, db_factory, store, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "paper_reader", "paper_reader.reader:PaddleVLReader")
    with open(PDF, "rb") as f:
        r = upload(client, world, bi, f.read(), name=os.path.basename(PDF))
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    reader = paper_read.load_reader()
    with db_factory() as db:
        job = paper_read.claim_next(db, "e2e-worker")
        paper_read.run_job(db, job, store, "e2e-worker", reader)
    job = job_of(client, bi, job_id).json()
    print("\nJOB:", {k: job[k] for k in ("status", "page_count", "pages_done", "question_count", "flagged_count", "paper_flags", "last_error")})
    assert job["status"] == "REVIEW", job
    items = client.get(f"{API}/paper-reads/{job_id}/questions?page_size=200", headers=bi["h"]()).json()["items"]
    json.dump(items, open(os.environ.get("PAPER_E2E_OUT", "/tmp/e2e_questions.json"), "w"), indent=1, ensure_ascii=False)
    assert items and all(q["data"]["type"] in ("MCQ", "MSQ", "NAT", "?") for q in items)
