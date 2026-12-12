"""Check the reader against real sample papers and their answer keys.

How it works (one step per function below):
  1. The model's raw blocks of each paper were saved once (bench_read.py), so no GPU is needed here.
  2. The blocks are turned into questions with the reader's normal `assemble`.
  3. The questions are compared with the paper's answer key and with a few rules that
     every paper must obey (numbers 1..N, options A-D in order, ...).
  4. Every broken rule is printed. A paper with no problems prints "OK".

Run (inside the reader container, where the PDF library is installed):
  python check_papers.py /tmp/bench
"""
import re
import sys
from collections import Counter

# Which answer key belongs to which paper (names without ".pdf").
PAPERS = {
    "12th_CET_FLT-11_QP_06.12.2026": "12th_CET_FLT-11_Ans_Key_06.12.2026",
    "12th_JEE_FLT-13_QP_03.12.2026": "12th_JEE_FLT-13_Ans_key_03.12.2026",
    "Chem_CET_Sample-01": "Chem_CET_Sample-01_Ans_Key",
    "Bio_CET_Sample-01": "Bio_CET_Sample-01_Ans_Key",
    "Phy_JEE_Sample-02": "Phy_JEE_Sample-02_Ans_Key",
}

# "12. C", "7. 1.5" ... one answer after its number. A letter group (A, BD) is an option answer, digits are a number.
KEY_ENTRY = re.compile(r"(?<![\w.])(\d{1,3})\.\s*([A-D]{1,4}|-?\d+(?:\.\d+)?)(?![\w])")
OPTION_AT_LINE_START = re.compile(r"(?m)^\s*\(?([A-D])\)\s")       # "(A) ..." or "B) ..." at the start of a line ("A. ..." is a statement, not an option)
QUESTION_NUMBER = re.compile(r"(?m)^\s*Q\.?\s*\d{1,3}\b")       # "Q.12" at the start of a line


def read_key(path: str) -> dict[int, str]:
    """{question number: answer text} from an answer-key PDF."""
    import pypdfium2 as pdfium  # imported here so the rules can be tested without the PDF library
    pdf = pdfium.PdfDocument(path)
    text = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
    return {int(number): answer for number, answer in KEY_ENTRY.findall(text)}


def key_type(answer: str) -> str:
    """The question type an answer implies: a number is NAT, one letter MCQ, several letters MSQ."""
    if not answer.isalpha():
        return "NAT"
    return "MCQ" if len(answer) == 1 else "MSQ"


def stem_text(data: dict) -> str:
    return "\n".join(p["value"] for p in data["stem"] if p["type"] == "text")


def problems_of(questions: list[dict], key: dict[int, str]) -> list[str]:
    """Every rule a correctly read paper must obey, and how this reading breaks it."""
    problems = []
    numbers = [q["number"] for q in questions]

    # --- the whole paper ---
    if sorted(numbers) != sorted(key):
        missing = sorted(set(key) - set(numbers))
        extra = sorted(set(numbers) - set(key))
        problems.append(f"PAPER: question numbers differ from the key. Missing {missing}, not in the key {extra}")
    if len(numbers) != len(set(numbers)):
        problems.append("PAPER: a question number appears twice")

    # --- one question at a time ---
    for q in questions:
        n, data = q["number"], q["data"]
        labels = [o["label"] for o in data["options"]]
        answer = key.get(n)
        if answer is not None and key_type(answer) != data["type"]:
            problems.append(f"Q{n}: the key says {key_type(answer)} but it was read as {data['type']}")
        if data["type"] in ("MCQ", "MSQ") and labels != list("ABCD"):
            problems.append(f"Q{n}: options are {''.join(labels) or 'none'}, expected ABCD")
        if answer is not None and answer.isalpha() and not set(answer) <= set(labels):
            problems.append(f"Q{n}: the key answer {answer} is not among the options {''.join(labels)}")
        text = stem_text(data)
        if not text.strip() and not any(p["type"] == "image" for p in data["stem"]):
            problems.append(f"Q{n}: the question text is empty")
        letters = "".join(OPTION_AT_LINE_START.findall(text))
        if letters and letters not in ("AB", "ABC", "ABCD"):       # lettered statements A) B) C) ... in a row are part of the question; anything else is a lost option
            problems.append(f"Q{n}: an option label is inside the question text ({letters})")
        if QUESTION_NUMBER.search(text) or any(QUESTION_NUMBER.search(o["text"]) for o in data["options"]):
            problems.append(f"Q{n}: another question's number is inside this question")
        for o in data["options"]:
            if not o["text"].strip() and not o["image"]:
                problems.append(f"Q{n}: option {o['label']} is empty")
        if any("came out black" in flag for flag in q["flags"]):
            problems.append(f"Q{n}: a picture came out black")
    return problems


def main(folder: str) -> None:
    from paper_reader.assemble import (
        assemble,  # needs the PDF library, so only imported when really running
    )
    from paper_reader.pdf_pages import PdfPages
    from paper_reader.reader import load_blocks

    total = 0
    for paper, key_name in PAPERS.items():
        try:
            blocks = load_blocks(f"{folder}/{paper}.json")
        except FileNotFoundError:
            print(f"{paper}: not read yet")
            continue
        key = read_key(f"{folder}/{key_name}.pdf")
        result = assemble(blocks, PdfPages(f"{folder}/{paper}.pdf"))
        problems = problems_of(result.questions, key)
        total += len(problems)
        print(f"{paper}: {len(result.questions)} questions, key has {len(key)}, {len(problems) or 'no'} problems")
        for line in problems:
            print("   ", line)
        # The flags the reader raised are not errors, but too many of them waste the reviewer's time: show how many of each kind.
        kinds = Counter(re.sub(r"\d+", "#", flag)[:70] for q in result.questions for flag in q["flags"])
        for kind, count in kinds.most_common():
            print(f"    flag x{count}: {kind}")
    print("TOTAL PROBLEMS", total)


if __name__ == "__main__":
    main(sys.argv[1])
