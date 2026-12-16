"""Answer keys and solutions: reading them, matching them to questions by printed number, and leaving every doubt blank."""
import io
import zipfile

from PIL import Image

from paper_reader import answers
from paper_reader.assemble import assemble
from paper_reader.blocks import Block
from tests.test_assemble import FakePages
from tests.test_word import docx, para, run


def question(number, kind="MCQ"):
    options = [{"label": x, "text": x, "image": None} for x in "ABCD"] if kind != "NAT" else []
    return {"data": {"type": kind, "options": options, "printed_number": number, "solution": None}, "flags": []}


def test_a_key_with_many_answers_on_a_line():
    got, clashes = answers.parse_key_text("ANSWER KEY 06.12.2026\n1. C 2. B 3. (a) 4) D\nSection 2\n21. 1 22. -2.5 23. A, C\n")
    assert got == {1: "C", 2: "B", 3: "A", 4: "D", 21: "1", 22: "-2.5", 23: "A,C"} and not clashes


def test_a_key_printed_as_a_table_and_a_number_given_two_answers():
    got, clashes = answers.parse_key_text("1  B\n2  C\n2. D")
    assert got == {1: "B"} and clashes == {2}


def test_spreadsheet_rows_with_and_without_a_header():
    for rows in ([["Question", "Solution", "Answer"], ["1", "Because.", "b"], ["Q2", "", "A,C"]], [["1", "b", "Because."], ["2", "AC"]]):
        found = answers.Found()
        answers.parse_table(rows, found, found.key)
        assert found.key == {1: "B", 2: "A,C"} and found.texts == {1: "Because."}


def test_answers_go_to_the_printed_number_and_doubts_stay_blank():
    found = answers.Found(key={5: "B", 6: "A", 7: "9.5", 8: "E", 40: "A"}, solved={5: "B", 6: "C"})
    questions = [question(5), question(6), question(7, "NAT"), question(8), question(9)]
    notes = " ".join(answers.apply(questions, {}, found))
    assert [q["data"].get("answer") for q in questions] == ["B", None, {"value": "9.5", "tolerance": {"kind": "EXACT"}}, None, None]
    assert "key says A" in questions[1]["flags"][0] and "does not fit" in questions[3]["flags"][0]
    assert "no matching question: 40" in notes and "No answer was found for question 9" in notes


def test_a_number_used_twice_gets_no_answer():
    found = answers.Found(key={1: "B"})
    questions = [question(1), question(1)]
    assert "used twice" in " ".join(answers.apply(questions, {}, found))
    assert [q["data"].get("answer") for q in questions] == [None, None]


def test_the_solution_printed_under_a_question_is_split_off():
    stem = Block(0, 0, "text", (0, 0, 400, 40), "1. Solution of dy/dx = y is")
    options = Block(0, 1, "text", (0, 40, 400, 80), "(A) a (B) b\nCorrect Answer: B")
    working = Block(0, 2, "text", (0, 80, 400, 200), "Integrate both sides.")
    asked, solved = answers.split_solution([stem, options, working])
    assert [b.text for b in asked] == [stem.text, "(A) a (B) b\n"]
    text = answers.solution_text(solved)
    assert answers.answer_in(text) == "B" and answers.without_answer_line(text) == "Integrate both sides."


class Pages:
    """A two-column typed page: "Q.1" top left, "Q.2" lower left, Q.2 carries on at the top of the right column."""

    lines = [(20, 100, "Q.1 Add."), (20, 140, "Correct Answer: A"), (20, 300, "Q.2 Think."), (320, 100, "Correct Answer: C")]

    def __len__(self):
        return 1

    def pdf_characters(self, page):
        return [((x + 8 * i, y, x + 8 * i + 7, y + 12), c) for x, y, line in self.lines for i, c in enumerate(line + "\n")]

    def page_width(self, page):
        return 600.0

    def page_height(self, page):
        return 900.0

    def shapes(self, page):
        return []

    def picture_boxes(self, page):
        return []

    def crop_png(self, block):
        out = io.BytesIO()
        Image.new("RGB", (round(block.box[2] - block.box[0]), round(block.box[3] - block.box[1])), "white").save(out, "PNG")
        return out.getvalue()


def test_solutions_are_cut_from_one_number_to_the_next_across_columns():
    found = answers.Found()
    answers.cut_solutions(Pages(), found)
    assert found.solved == {1: "A", 2: "C"} and set(found.pictures) == {1, 2} and found.where == {1: [1], 2: [1]}
    with Image.open(io.BytesIO(found.pictures[2])) as picture:
        assert picture.height > 30                       # both halves of Q.2, stacked


def xlsx(tmp_path, rows: list[list[str]]) -> str:
    cell = lambda r, c, v: f'<c r="{"ABC"[c]}{r}" t="inlineStr"><is><t>{v}</t></is></c>'          # noqa: E731
    sheet = "".join(f'<row r="{r}">{"".join(cell(r, c, v) for c, v in enumerate(row))}</row>' for r, row in enumerate(rows, 1))
    main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    path = str(tmp_path / "key.xlsx")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {main} xmlns:r="{rel}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {main}><sheetData>{sheet}</sheetData></worksheet>")
    return path


def test_excel_csv_and_word_answer_files_are_read(tmp_path):
    csv_file = tmp_path / "sol.csv"
    csv_file.write_text("question,answer,solution\n1,B,Because.\n", encoding="utf-8-sig")
    found = answers.read_files({"key": (xlsx(tmp_path, [["Q No", "Answer"], ["1", "B"], ["2", "c"]]), "XLSX"),
                                "solutions": (str(csv_file), "CSV")}, read_scan=None)
    assert (found.key, found.solved, found.texts, found.notes) == ({1: "B", 2: "C"}, {1: "B"}, {1: "Because."}, [])
    word_key = answers.read_files({"key": (docx(tmp_path, [para(run("1. A 2. D"))]), "DOCX")}, read_scan=None)
    assert word_key.key == {1: "A", 2: "D"}


def test_an_unreadable_extra_file_is_noted_and_the_paper_goes_on(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    found = answers.read_files({"key": (str(tmp_path / "bad.pdf"), "PDF")}, read_scan=None)
    assert found.key == {} and "answer key could not be read" in found.notes[0]


def test_a_one_file_paper_keeps_the_solution_out_of_the_question():
    blocks = [Block(0, 0, "text", (0, 0, 400, 30), "Q.1 [MCQ] What is 2+2?"), Block(0, 1, "text", (0, 30, 400, 60), "(A) 3 (B) 4 (C) 5 (D) 6"),
              Block(0, 2, "text", (0, 60, 400, 90), "Correct Answer: B"), Block(0, 3, "text", (0, 90, 400, 120), "Add them."),
              Block(0, 4, "text", (0, 130, 400, 160), "Q.2 [MCQ] What is 3+3?"), Block(0, 5, "text", (0, 160, 400, 190), "(A) 3 (B) 4 (C) 5 (D) 6")]
    result = assemble(blocks, FakePages(), with_solutions=True)
    assert [q["data"]["printed_number"] for q in result.questions] == [1, 2]
    first = result.questions[0]["data"]
    assert "Add them" not in str(first["stem"]) + str(first["options"])
    assert result.solutions.solved == {1: "B"} and result.solutions.texts == {1: "Add them."}


def test_a_word_file_that_is_a_q_answer_solution_table(tmp_path):
    cell = lambda t: f"<w:tc>{para(run(t))}</w:tc>"                                           # noqa: E731
    row = lambda *c: "<w:tr>" + "".join(map(cell, c)) + "</w:tr>"                              # noqa: E731
    table = "<w:tbl>" + row("Q", "Answer", "Solution") + row("1", "4/3 ≈ 1.33", "Area.") + row("2", "(B) 1.7", "Sum.") + row("3", "(A), (B)", "x") + "</w:tbl>"
    found = answers.read_files({"solutions": (docx(tmp_path, [para(run("KEY")), table]), "DOCX")}, read_scan=None)
    assert (found.solved, found.texts, found.notes) == ({1: "1.33", 2: "B", 3: "A,B"}, {1: "Area.", 2: "Sum.", 3: "x"}, [])
