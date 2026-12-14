"""Paper read worker: reads uploaded question papers into drafts. It runs in its OWN container (never inside the API), because reading
a paper takes minutes and may need a GPU.

    python -m inst_paper.paper_read_worker run-once     claim and read at most one paper
    python -m inst_paper.paper_read_worker loop         keep doing that; sleeps a few seconds when there is nothing to do

The database is the queue (paper_read_jobs): a restarted worker simply claims again, and a paper whose worker died is resumed after
its lease runs out. Several workers may run side by side. Which reader does the reading is chosen by PAPER_READER (services/paper_read.py).
"""
import logging
import os
import socket
import sys
import time

from institute_common.context import service_context
from institute_common.database import new_session
from institute_common.objectstore import get_object_store
from inst_paper.services import paper_read

log = logging.getLogger("inst_paper.paper_read_worker")
IDLE_SECONDS = 5
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"


def run_once(reader=None) -> dict:
    """Claim and read one paper (if there is one). Returns what happened, for logs and tests."""
    with service_context("paper"), new_session() as db:
        store = get_object_store()
        job = paper_read.claim_next(db, WORKER_ID)
        out = {}
        if job is not None:
            paper_read.run_job(db, job, store, WORKER_ID, reader or paper_read.load_reader())
            db.refresh(job)
            out = {"job": str(job.job_id), "status": job.status}
        elif waiting := paper_read.waiting_solutions(db):              # no paper is waiting: read the solutions staff asked for
            try:
                paper_read.read_solutions(db, waiting, store, reader or paper_read.load_reader())
                out = {"job": str(waiting.job_id), "status": waiting.status}
            except Exception:                               # noqa: BLE001  (e.g. the model cannot start: retried after a pause)
                db.rollback()
                log.exception("reading solutions failed")
        try:
            out.update(paper_read.housekeeping(db, store))
        except Exception:                                   # noqa: BLE001  (housekeeping never stops the worker)
            db.rollback()
            log.exception("paper read housekeeping failed")
        return out


def loop() -> None:
    while True:
        if "job" not in run_once():
            time.sleep(IDLE_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if sys.argv[1:] == ["run-once"]:
        print(run_once())
    elif sys.argv[1:] == ["loop"]:
        loop()
    else:
        raise SystemExit(__doc__)
