"""Checking the reading against the PDF's own contents: exact flags for text, pictures and scans. No PDF, no model."""
from paper_reader import compare
from paper_reader.assemble import assemble
from tests.test_assemble import FakePages, flags_of, mcq, picture, text


def own_text_of(blocks, **changes):
    """What a typed PDF would store under each block: the same text, with some pieces changed."""
    own = {}
    for b in blocks:
        own[id(b)] = b.text
        for old, new in changes.items():
            own[id(b)] = own[id(b)].replace(old, new)
    return own


# ---------- text ----------

def test_a_reading_that_matches_the_pdf_has_no_flag_even_when_it_is_written_as_latex():
    assert compare.difference(r"\(\frac{\cos 2A + 2\cos 4A}{\sin A}=\)", "cos2A + 2cos4A sin A =") is None
    assert compare.difference(r"\(x^{2} \geq \sqrt{3}\)", "x² ≥ √3") is None                # superscript digits and symbols are not compared
    assert compare.difference("Pure TEXT, with punctuation!", "pure text with punctuation") is None


def test_a_different_digit_or_letter_is_named_exactly():
    assert compare.difference("0.16", "0.15") == "does not match the PDF. The PDF has 5 that the reading lacks. The reading has 6 that the PDF lacks."
    assert compare.difference("velocity", "velocitu") == "does not match the PDF. The PDF has u that the reading lacks. The reading has y that the PDF lacks."
    assert compare.difference("abc", "abcd") == "does not match the PDF. The PDF has d that the reading lacks."


def test_a_table_is_compared_by_its_cells_and_not_by_the_model_s_markup():
    assert compare.difference("<fcel>x<fcel>P(X)<nl><fcel>1<fcel>0.15<nl>", "x P(X) 1 0.15") is None
    assert compare.difference(r"\(\begin{array}{|c|c|}\hline x & 1 \\ \hline \end{array}\)", "x 1") is None


def test_the_flag_names_the_exact_part():
    blocks = mcq(1, 0, 100, "[MCQ] ", options=("0.15", "0.23", "0.12", "0.20"))
    own = {id(b): b.text for b in blocks}
    own[id(blocks[2])] = "(B) 0.25"                                 # the PDF says 0.25, the reader wrote 0.23
    assert flags_of(assemble(blocks, FakePages(own_text=own)), 1) == [
        "Option B does not match the PDF. The PDF has 5 that the reading lacks. The reading has 3 that the PDF lacks."]


def test_text_with_nothing_of_its_own_in_the_pdf_is_not_flagged():
    blocks = mcq(1, 0, 100, "[MCQ] ")
    assert flags_of(assemble(blocks, FakePages()), 1) == []


# ---------- pictures ----------

def test_a_line_running_past_the_pictures_edge_means_it_is_cut_off():
    picture_box = (100, 100, 300, 250)
    assert compare.cut_off_edges(picture_box, [(250, 150, 360, 154)]) == ["right"]          # a line that continues beyond the right edge
    assert compare.cut_off_edges(picture_box, [(150, 120, 250, 124)]) == []                  # a line fully inside
    assert compare.cut_off_edges(picture_box, [(400, 120, 500, 124)]) == []                  # something elsewhere on the page
    assert compare.cut_off_edges(picture_box, [(60, 90, 1500, 93)]) == []                    # a page rule is bigger than the picture
    assert compare.cut_off_edges(picture_box, [(290, 240, 310, 260)]) == ["right", "bottom"]  # a letter cut at the corner


class PagesWithPdfObjects(FakePages):
    """A page source that reports the PDF's own lines and letters."""

    def __init__(self, shapes=(), characters=()):
        super().__init__(ink=0.5)
        self._shapes, self._characters = list(shapes), list(characters)

    def shapes(self, page):
        return self._shapes

    def page_width(self, page):
        return 1654

    def pdf_characters(self, page):
        return self._characters

    def page_height(self, page):
        return 2339


def test_a_question_whose_picture_is_cut_off_gets_a_flag():
    blocks = [text(0, 100, "Q.1 [MCQ] Study the figure."), picture(1, 100, 200, w=200, h=150), text(2, 600, "Q.2 [NAT] Next.")]
    cut_line = [(250, 250, 360, 254)]                                    # runs from inside the picture to beyond its right edge
    flags = flags_of(assemble(blocks, PagesWithPdfObjects(shapes=cut_line)), 1)
    assert any("may be cut off" in f and "right edge" in f for f in flags)
    assert not any("cut off" in f for f in flags_of(assemble(
        [text(0, 100, "Q.1 [MCQ] Study the figure."), picture(1, 100, 200, w=200, h=150), text(2, 600, "Q.2 [NAT] Next.")],
        PagesWithPdfObjects(shapes=[(150, 250, 250, 254)])), 1))


def test_a_label_printed_beside_the_picture_but_outside_it_is_included_in_the_picture():
    pic = picture(1, 300, 200, w=200, h=150)
    blocks = [text(0, 100, "Q.1 [MCQ] Study the figure."), pic, text(2, 260, "R", x=520, w=20, h=30), text(3, 600, "Q.2 [NAT] Next.")]
    flags = flags_of(assemble(blocks, FakePages()), 1)
    assert pic.box[2] >= 540                                              # the cut-out now reaches the end of the label
    assert any("widened to include a label" in f for f in flags)          # staff are told once to look
    assert not any("is printed next to this picture" in f for f in flags)


def test_a_sentence_beside_the_picture_is_not_pulled_into_it():
    pic = picture(1, 300, 200, w=200, h=150)
    blocks = [text(0, 100, "Q.1 [MCQ] Study the figure."), pic, text(2, 260, "This is a whole sentence about it.", x=520, w=400, h=30)]
    assemble(blocks, FakePages())
    assert pic.box[2] < 540


# ---------- scans ----------

def test_a_scanned_pdf_gets_one_paper_note_and_a_word_file_none():
    scan = assemble([text(0, 100, "Q.1 [NAT] First."), text(1, 300, "Q.2 [NAT] Second.")], PagesWithPdfObjects())
    assert any("This PDF is a scan" in f for f in scan.paper_flags)
    typed = assemble([text(0, 100, "Q.1 [NAT] First."), text(1, 300, "Q.2 [NAT] Second.")],
                     PagesWithPdfObjects(characters=[((100, 100, 112, 130), "Q")]))
    assert not any("scan" in f for f in typed.paper_flags)
    word = assemble([text(0, 100, "Q.1 [NAT] First."), text(1, 300, "Q.2 [NAT] Second.")], FakePages())      # no pdf_characters: not a PDF
    assert not any("scan" in f for f in word.paper_flags)


def test_a_double_struck_letter_right_after_a_command_still_counts():
    # "\to\mathbb{R}" must give the letter R (the PDF stores ℝ as R), not be glued into one unknown command "\toR"
    assert compare.difference(r"\(f:[1,\infty)\to\mathbb{R}\)", "f :[1,∞) →ℝ") is None
