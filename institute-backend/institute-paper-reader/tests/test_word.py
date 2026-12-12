"""Word papers are read directly (no OCR): text, equations and pictures come straight out of the .docx."""
import io
import zipfile

import pytest

from paper_reader import word

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ' \
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


def png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (30, 20), "red").save(out, format="PNG")
    return out.getvalue()


def para(*parts: str) -> str:
    return "<w:p>" + "".join(parts) + "</w:p>"


def run(text: str) -> str:
    return f"<w:r><w:t>{text}</w:t></w:r>"


def picture(rid: str) -> str:
    return f'<w:r><w:drawing><a:blip r:embed="{rid}"/></w:drawing></w:r>'


def fraction(top: str, bottom: str) -> str:
    return f"<m:oMath><m:f><m:num><m:r><m:t>{top}</m:t></m:r></m:num><m:den><m:r><m:t>{bottom}</m:t></m:r></m:den></m:f></m:oMath>"


def docx(tmp_path, paragraphs: list[str], pictures: dict[str, bytes] | None = None) -> str:
    path = str(tmp_path / "paper.docx")
    rels = "".join(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{rid}.png"/>'
                   for rid in (pictures or {}))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f"<w:document {W}><w:body>{''.join(paragraphs)}</w:body></w:document>")
        z.writestr("word/_rels/document.xml.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        for rid, data in (pictures or {}).items():
            z.writestr(f"word/media/{rid}.png", data)
    return path


def read(path):
    return word.read(path, lambda pages: None)


def test_a_word_paper_becomes_questions_with_options(tmp_path):
    path = docx(tmp_path, [para(run("Q.1 [MCQ] What is 2+2?")), para(run("(A) 3")), para(run("(B) 4")), para(run("(C) 5")), para(run("(D) 6")),
                           para(run("Q.2 [NAT] Find x.")), para(run("Answer:"))])
    result = read(path)
    assert [q["data"]["type"] for q in result.questions] == ["MCQ", "NAT"]
    assert [(o["label"], o["text"]) for o in result.questions[0]["data"]["options"]] == [("A", "3"), ("B", "4"), ("C", "5"), ("D", "6")]
    assert result.questions[1]["data"]["answer_box"] is True and all(q["flags"] == [] for q in result.questions)


def test_equations_are_converted_to_latex(tmp_path):
    path = docx(tmp_path, [para(run("Q.1 [MCQ] Evaluate "), fraction("1", "2"), run(".")), para(run("(A) one")), para(run("(B) two"))])
    stem = read(path).questions[0]["data"]["stem"]
    assert stem == [{"type": "text", "value": "Evaluate \\(\\frac{1}{2}\\) ."}] or stem[0]["value"].startswith("Evaluate \\(\\frac{1}{2}\\)")


def test_an_equation_that_cannot_be_converted_flags_its_question(tmp_path):
    matrix = "<m:oMath><m:m><m:mr><m:e><m:r><m:t>1</m:t></m:r></m:e></m:mr></m:m></m:oMath>"
    path = docx(tmp_path, [para(run("Q.1 [NAT] Find the determinant "), matrix)])
    assert any("could not be fully converted" in f for f in read(path).questions[0]["flags"])


def test_option_pictures_beside_their_letters_are_tied_to_them(tmp_path):
    pics = {f"rId{i}": png() for i in range(1, 5)}
    # four letters, each followed by its own picture, all in one paragraph row
    row = para(*[x for i, label in enumerate("ABCD", start=1) for x in (run(f"({label}) "), picture(f"rId{i}"))])
    result = read(docx(tmp_path, [para(run("Q.1 [MCQ] Which graph?")), row], pics))
    options = result.questions[0]["data"]["options"]
    assert [o["label"] for o in options] == list("ABCD") and all(o["image"] for o in options)
    assert set(result.images) == {o["image"] for o in options}


def test_a_stem_picture_is_kept_in_the_question_text(tmp_path):
    result = read(docx(tmp_path, [para(run("Q.1 [NAT] See the figure."), picture("rId1")), para(run("Find the area."))], {"rId1": png()}))
    assert [p["type"] for p in result.questions[0]["data"]["stem"]] == ["text", "image", "text"]


def test_a_broken_picture_is_flagged_not_dropped_silently(tmp_path):
    result = read(docx(tmp_path, [para(run("Q.1 [NAT] See the figure."), picture("rId1"))], {"rId1": b"not an image"}))
    assert any("picture could not be read" in f for f in result.questions[0]["flags"])


def test_pages_are_counted_from_page_breaks(tmp_path):
    page_break = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    assert word.page_count(docx(tmp_path, [para(run("a")), page_break, para(run("b")), page_break, para(run("c"))])) == 3


def test_a_file_that_is_not_a_word_file_is_rejected(tmp_path):
    path = tmp_path / "bad.docx"
    path.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(Exception):
        word.page_count(str(path))
