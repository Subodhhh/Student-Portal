"""The sample-paper checker's rules, tried on tiny made-up questions (the real papers need the GPU-read blocks)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "benchmark"))
from check_papers import KEY_ENTRY, key_type, problems_of


def question(number, options="ABCD", text="What is x?", qtype="MCQ", flags=()):
    data = {"type": qtype, "stem": [{"type": "text", "value": text}],
            "options": [{"label": c, "text": "1", "image": None} for c in options]}
    return {"number": number, "data": data, "flags": list(flags)}


def test_key_entries_are_read_with_letters_and_numbers():
    found = dict(KEY_ENTRY.findall("1. C 2. B 21. 9 22. 14.5 23. AC"))
    assert found == {"1": "C", "2": "B", "21": "9", "22": "14.5", "23": "AC"}


def test_key_type():
    assert [key_type(a) for a in ("C", "AC", "12")] == ["MCQ", "MSQ", "NAT"]


def test_a_correct_paper_has_no_problems():
    assert problems_of([question(1), question(2)], {1: "A", 2: "D"}) == []


def test_each_broken_rule_is_named():
    questions = [
        question(1, options="AABBCD"),                       # options out of order
        question(2, text="Find x\n(A) the value"),             # an option label inside the question
        question(4, flags=["A drawing was found here but its picture came out black"]),
    ]
    found = " | ".join(problems_of(questions, {1: "A", 2: "B", 3: "C", 4: "D"}))
    assert "Q1: options are AABBCD" in found
    assert "Q2: an option label is inside the question text" in found
    assert "Missing [3]" in found
    assert "Q4: a picture came out black" in found
