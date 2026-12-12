"""Page pictures for a Word paper: which page holds each question, and what happens when LibreOffice is not there."""
import subprocess

from paper_reader import word_preview
from paper_reader.word_preview import _plain, assign_pages, make_pdf


def question(stem: str, last_option: str = "") -> dict:
    options = [{"label": "A", "text": last_option, "image": None}] if last_option else []
    return {"data": {"stem": [{"type": "text", "value": stem}], "options": options, "pages": [1]}, "flags": []}


PAGES = [_plain("Q1 A body moves along a straight line with constant speed. Option text of the first question is here"),
         _plain("which of the following statements is correct about the energy stored. Q2 Which element has the highest electronegativity? Fluorine"),
         _plain("Q3 The derivative of sin x with respect to x is cos x")]


def test_each_question_gets_the_page_its_text_is_on():
    questions = [question("A body moves along a straight line with constant speed.", "Option text of the first question is here"),
                 question("Which element has the highest electronegativity?", "Fluorine and so on"),
                 question("The derivative of sin x with respect to x is")]
    assign_pages(questions, PAGES)
    assert [q["data"]["pages"] for q in questions] == [[1], [2], [3]]


def test_a_question_that_runs_over_two_pages_gets_both():
    questions = [question("A body moves along a straight line with constant speed.", "which of the following statements is correct")]
    assign_pages(questions, PAGES)
    assert questions[0]["data"]["pages"] == [1, 2]


def test_a_question_that_cannot_be_found_gets_no_page_and_the_next_is_still_found():
    questions = [question("Text that is printed nowhere in the paper at all"), question("The derivative of sin x with respect to x is")]
    assign_pages(questions, PAGES)
    assert [q["data"]["pages"] for q in questions] == [[], [3]]


def test_equations_in_the_stem_are_not_searched_for():
    questions = [question(r"\(x^2+y^2=1\) A body moves along a straight line with constant speed.")]
    assign_pages(questions, PAGES)
    assert questions[0]["data"]["pages"] == [1]


def test_without_libreoffice_there_are_no_pictures(tmp_path, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("soffice")
    monkeypatch.setattr(subprocess, "Popen", missing)
    assert make_pdf(str(tmp_path / "paper.docx"), str(tmp_path)) is None
    questions = [question("A body moves")]
    assert word_preview.page_pictures(str(tmp_path / "paper.docx"), questions, {}) is None


def _paper(tmp_path):
    from tests.test_word import docx, para, run
    return docx(tmp_path, [para(run("Q.1 [NAT] Find x.")), para(run("Answer:"))])


def test_a_word_paper_without_page_pictures_is_still_read_and_says_so(tmp_path, monkeypatch):
    from paper_reader import word
    monkeypatch.setattr(word_preview, "page_pictures", lambda path, questions, images: None)
    result = word.read(_paper(tmp_path), lambda pages: None)
    assert result.questions[0]["data"]["pages"] == [] and result.pages == {}
    assert any("Page pictures could not be made" in f for f in result.paper_flags)


def test_a_word_paper_keeps_the_page_pictures_it_is_given(tmp_path, monkeypatch):
    from paper_reader import word
    monkeypatch.setattr(word_preview, "page_pictures", lambda path, questions, images: {1: b"jpeg", 2: b"jpeg"})
    result = word.read(_paper(tmp_path), lambda pages: None)
    assert set(result.pages) == {1, 2} and not any("Page pictures" in f for f in result.paper_flags)


def test_assign_pages_also_says_where_each_question_starts_and_ends():
    questions = [question("A body moves along a straight line with constant speed.", "Option text of the first question is here"),
                 question("Which element has the highest electronegativity?", "Fluorine and so on")]
    first_start = PAGES[0].index(_plain("A body moves along a straight line with constant speed.")[:25])
    spans = assign_pages(questions, PAGES)
    assert spans[0][:2] == (0, first_start) and spans[0][2] == 0               # the first question starts and ends on page 1
    assert spans[1][0] == 1 and spans[1][2] == 1


class FakePdfPages:
    """One page 1000 px high with two questions printed one below the other; remembers what was cropped."""

    def __init__(self):
        self.cropped = []
        self.letters = [((100, 100 + 20 * i, 110, 115 + 20 * i), c) for i, c in enumerate("firstquestionhere")]           # y 100..435
        self.letters += [((100, 500 + 20 * i, 110, 515 + 20 * i), c) for i, c in enumerate("secondquestionhere")]         # y 500..855

    def page_height(self, n):
        return 1000

    def pdf_characters(self, n):
        return self.letters

    def picture_boxes(self, n):
        return [(100, 440, 400, 480)]                       # a drawing at the end of the first question, below its last letter

    def crop_png(self, block):
        import io
        from PIL import Image
        self.cropped.append(block.box)
        out = io.BytesIO()
        Image.new("RGB", (10, 10), (len(self.cropped), 0, 0)).save(out, format="PNG")
        return out.getvalue()


def _word_questions():
    questions = [question("x"), question("y")]
    for q in questions:
        q["data"].update({"picture_reason": None, "type": "MCQ"})
    questions[1]["data"]["picture_reason"] = "it has more than one picture"
    return questions


def test_the_picture_of_a_word_question_runs_from_its_start_to_where_the_next_question_starts():
    pages = FakePdfPages()
    streams = [[(box, c) for box, c in pages.letters]]
    questions = _word_questions()
    spans = [(0, 0, 0, 5), (0, 17, 0, 30)]                 # the second question starts at the 18th letter (y 500)
    images = {}
    word_preview.whole_question_pictures(pages, streams, spans, questions, images)
    assert pages.cropped[0] == (100, 100, 400, 480)        # the first question: its letters and the drawing, nothing of the second
    first, second = (q["data"] for q in questions)
    assert first["picture_version"]["stem"][0]["value"] in images and first["use_picture"] is False
    assert [o["text"] for o in first["picture_version"]["options"]] == ["A", "B", "C", "D"]        # no option found: letters under one picture
    assert second["use_picture"] is True                    # it had a reason, and now it has a picture to show


def test_a_word_question_keeps_its_option_text_and_gets_a_picture_of_the_question_above_them():
    pages = FakePdfPages()
    streams = [[(box, c) for box, c in pages.letters]]
    questions = _word_questions()
    questions[0]["data"]["options"] = [{"label": "A", "text": "questionhere", "image": None}]       # the option text is found at the 9th letter ("question")
    questions[0]["data"]["options"][0]["text"] = "firstquestionhere"[5:]                              # "questionhere": starts at y 200 + the label before it
    spans = [(0, 0, 0, 17), (0, 17, 0, 30)]
    word_preview.whole_question_pictures(pages, streams, spans, questions, {})
    version = questions[0]["data"]["picture_version"]
    assert version["options"] == [{"label": "A", "text": "questionhere", "image": None}]
    assert pages.cropped[0][3] <= 5 * 20 + 100 + 15        # the picture of the question ends where the options begin
