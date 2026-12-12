"""Checking that every formula can be shown on screen, with KaTeX (the same library the portals use to display equations).

KaTeX is a small JavaScript program, so this runs `node` once per paper with all formulas. If node or KaTeX is not installed the
check is skipped (the caller then flags the paper as "equations not checked") and never blocks reading.
"""
import json
import os
import shutil
import subprocess
import tempfile

KATEX_DIR = os.environ.get("KATEX_DIR", "/opt/katex")
SCRIPT = os.path.join(os.path.dirname(__file__), "katex_check.cjs")
TIMEOUT_SECONDS = 120


def available() -> bool:
    return shutil.which("node") is not None and os.path.isdir(KATEX_DIR)


def check(formulas: list[tuple[int, str, bool]]) -> list[tuple[int, str]]:
    """[(question number, error)] for each formula KaTeX cannot render."""
    if not formulas:
        return []
    with tempfile.TemporaryDirectory(prefix="katex-") as workdir:
        path = os.path.join(workdir, "formulas.json")
        with open(path, "w") as f:
            json.dump([{"q": q, "tex": tex, "display": display} for q, tex, display in formulas], f)
        done = subprocess.run(["node", SCRIPT, KATEX_DIR, path], capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=True)
    return [(item["q"], item["err"]) for item in json.loads(done.stdout or "[]")]
