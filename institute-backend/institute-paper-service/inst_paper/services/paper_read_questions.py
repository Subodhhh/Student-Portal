"""The questions of a paper draft: what a good question looks like, and how staff change the list.

A draft question (PaperReadQuestion.data) looks like this - the reader fills it in, staff correct it:

    {"type": "MCQ" | "MSQ" | "NAT" | None,
     "stem": [{"type": "text", "value": "..."}, {"type": "image", "value": "<picture id>"}],
     "options": [{"label": "A", "text": "...", "image": "<picture id>" | None}, ...],
     "answer": MCQ: "B"   MSQ: ["A", "C"]   NAT: {"value": "9.8", "tolerance": {"kind": "ABS", "amount": "0.05"}},
     "nat": {"format": "DECIMAL", "decimals": 2, "unit": "m/s"}      (NAT only, optional)
     "solution": "..." | None,
     "solution_image": "<picture id>", "use_solution_picture": bool, "solution_pages": [n]   (when a solution came with the paper)
     "solution_read": "waiting" | "done" | "failed", "solution_reading": "..."   (staff asked the reader for the picture's text)
     "printed_number": n        (the number printed on the paper: what answers and solutions are matched by)
     "picture_version": {"stem": [...], "options": [...]} | None, "use_picture": bool, "picture_reason": "..." | None}
        (the same question as pictures: a picture of the question and a picture for each option the PDF could not confirm; see shown_parts)

`convert` is the one gate: it either returns the question in the shape the Question Bank stores, or says in plain words what is
wrong. It uses the same rulebook as every other way of creating a question (core/question_types.py), so a paper made from a draft
can never hold a question the rest of the system would refuse.
"""
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from institute_common.core import question_types as qtypes
from institute_common.models.paper_read import PaperReadQuestion

TYPE_OF = {"MCQ": qtypes.MCQ, "MSQ": qtypes.MSQ, "NAT": qtypes.NAT}
MAX_QUESTIONS = 500


class Problem(Exception):
    """The question cannot be used as it is. The message tells staff what to fix."""


def _text(value, what: str) -> str:
    text = (value or "").strip() if isinstance(value, str) else ""
    if len(text) > qtypes.TEXT_MAX:
        raise Problem(f"{what} is longer than {qtypes.TEXT_MAX} characters.")
    return text


def convert(data: dict) -> dict:
    """The question as the bank stores it: {question_type, stem, stem_picture, options: [{id, text, image}], answer, content, explanation}.
    Pictures stay as picture ids here; the caller swaps them for stored assets. Raises Problem."""
    question_type = TYPE_OF.get(data.get("type"))
    if question_type is None:
        raise Problem("Choose the question type: MCQ, MSQ or NAT.")
    texts, pictures = [], []
    shown = shown_parts(data)                                   # the text reading, or the question as pictures when staff chose that
    for part in shown["stem"] or []:
        if part.get("type") == "image":
            pictures.append(part["value"])
        else:
            texts.append(_text(part.get("value"), "The question"))
    texts = [t for t in texts if t]
    if len(pictures) > 1:
        raise Problem("A question can show one picture. Delete or merge the others.")
    stem = "\n\n".join(texts)
    if len(stem) < 3 and not pictures:
        raise Problem("The question needs its text (3 characters or more) or its picture.")
    if len(stem) > qtypes.TEXT_MAX:
        raise Problem(f"The question is longer than {qtypes.TEXT_MAX} characters.")
    options = [{"id": (o.get("label") or "").strip().upper(), "text": _text(o.get("text"), "An option"), "image": o.get("image") or None}
               for o in shown["options"] or []]
    answer = data.get("answer")
    try:
        if question_type == qtypes.NAT:
            if options:
                raise Problem("A NAT question has no options. Delete them, or change the type.")
            content, key = qtypes.validate(qtypes.NAT, data.get("nat") or {}, answer)
        elif question_type == qtypes.MSQ:
            content, key = qtypes.validate(qtypes.MSQ, {"options": options}, {"correct": answer})
        else:
            if [o["id"] for o in options] != list("ABCD"):
                raise Problem("An MCQ needs exactly four options, A to D, in order.")
            for o in options:
                if not o["text"] and not o["image"]:
                    raise Problem(f"Option {o['id']} needs its text or its picture.")
            content, key = qtypes.validate(qtypes.MCQ, None, answer)
    except qtypes.QuestionTypeError as e:
        raise Problem(e.message)
    solution_picture = data.get("solution_image") if data.get("use_solution_picture") else None
    # students see one version of the solution: the picture when chosen, else the text
    solution = None if solution_picture else _text(data.get("solution"), "The solution") or None
    return {"question_type": question_type, "stem": stem, "stem_picture": pictures[0] if pictures else None, "options": options,
            "answer": key, "content": content, "explanation": solution, "solution_picture": solution_picture}


def problem_of(data: dict) -> str | None:
    """None when the question is fine, else what is wrong (for the screen)."""
    try:
        convert(data)
    except Problem as e:
        return str(e)
    return None


def shown_parts(data: dict) -> dict:
    """The stem and options the question is made from: the picture version when staff (or the reader) chose it, else the text reading."""
    return data["picture_version"] if data.get("use_picture") and data.get("picture_version") else data


def pictures_used(data: dict) -> set[str]:
    shown = shown_parts(data)
    used = {p["value"] for p in shown.get("stem") or [] if p.get("type") == "image"} | {o["image"] for o in shown.get("options") or [] if o.get("image")}
    if data.get("use_solution_picture") and data.get("solution_image"):
        used.add(data["solution_image"])
    return used


# ------------------------------------------------------------------ the list: add, delete, move
# A question's number is part of its key, so any change of order rewrites the whole (short) list in one transaction.

def read_all(db: Session, job_id: UUID) -> list[PaperReadQuestion]:
    return list(db.scalars(select(PaperReadQuestion).where(PaperReadQuestion.job_id == job_id).order_by(PaperReadQuestion.number)))


def rewrite(db: Session, job_id: UUID, items: list[dict]) -> None:
    """Replace the list by `items` ({"data", "flags", "confirmed"}), numbered 1..n in this order."""
    db.execute(delete(PaperReadQuestion).where(PaperReadQuestion.job_id == job_id))
    db.flush()
    for number, item in enumerate(items, start=1):
        db.add(PaperReadQuestion(job_id=job_id, number=number, data=item["data"], flags=item["flags"], confirmed=item["confirmed"]))


def as_items(rows: list[PaperReadQuestion]) -> list[dict]:
    return [{"data": r.data, "flags": r.flags, "confirmed": r.confirmed} for r in rows]


BLANK = {"type": None, "stem": [{"type": "text", "value": ""}], "options": [], "answer": None, "solution": None}


# ------------------------------------------------------------------ finished questions (bank or another paper) -> draft

class CannotCopy(Exception):
    """A finished question that cannot be copied into the draft; the message is the reason shown to staff."""


NAME_OF = {value: name for name, value in TYPE_OF.items()}          # "MCQ_SINGLE" -> "MCQ", ...


def draft_from_version(v, picture) -> dict:
    """The draft form of a stored question version `v` (a QuestionVersion), as if the reader had found it. `picture(asset_id)` stores one
    picture for this draft and returns its picture id. Marks and classification tags are not copied: the draft has no place for them.
    Raises CannotCopy."""
    kind = NAME_OF.get(v.question_type)
    if kind is None:
        raise CannotCopy("This question type cannot be added.")
    stem = []
    if v.stem.strip():
        stem.append({"type": "text", "value": v.stem})
    if v.stem_image_id:
        stem.append({"type": "image", "value": picture(v.stem_image_id)})
    if not stem:
        stem.append({"type": "text", "value": ""})
    data = {"type": kind, "stem": stem, "options": [], "answer": None, "solution": v.explanation, "nat": None, "pages": []}
    if kind == "MCQ":
        for letter in "ABCD":
            image = getattr(v, f"option_{letter.lower()}_image_id")
            data["options"].append({"label": letter, "text": getattr(v, f"option_{letter.lower()}"), "image": picture(image) if image else None})
        data["answer"] = v.correct_option
    elif kind == "MSQ":
        for o in (v.content or {}).get("options", []):
            data["options"].append({"label": o["id"], "text": o.get("text") or "", "image": picture(o["image"]) if o.get("image") else None})
        data["answer"] = list((v.answer_key or {}).get("correct", []))
    else:
        data["nat"], data["answer"] = v.content, v.answer_key
    if v.explanation_image_id:
        data["solution_image"], data["use_solution_picture"] = picture(v.explanation_image_id), True
    return data
