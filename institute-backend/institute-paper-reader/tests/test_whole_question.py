"""The flow of a question and the picture of the whole question: columns with a wide title, drawings the PDF holds as pictures,
and when a question is shown as one picture."""
import io

from PIL import Image

from paper_reader import columns, compare
from paper_reader.assemble import assemble
from tests.test_assemble import FakePages, picture, text

PAGE_WIDTH = 1000


def png_of(box) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (max(1, int(box[2] - box[0])), max(1, int(box[3] - box[1]))), (int(box[0]) % 256, int(box[1]) % 256, 255)).save(out, format="PNG")      # a colour per place, so different crops differ
    return out.getvalue()


class PagesWithColumns(FakePages):
    """Real (blank) PNG crops and a page width, so the picture of a whole question can be made."""

    def page_width(self, page):
        return PAGE_WIDTH

    def crop_png(self, block):
        return png_of(block.box)


def test_a_title_across_both_columns_does_not_mix_the_columns():
    title = text(0, 20, "QUESTION PAPER", x=50, w=900)                         # reaches across the middle
    q1_text, q4_text = text(1, 300, "Q.1 first", w=400), text(2, 300, "Q.4 second", x=550, w=400)
    q1_picture, q4_table = picture(3, 100, 400), picture(4, 560, 400)
    end = text(5, 900, "END", x=50, w=900)
    blocks = [title, q1_text, q4_text, q1_picture, q4_table, end]
    columns.put_in_column_order(blocks, lambda page: PAGE_WIDTH)
    assert blocks == [title, q1_text, q1_picture, q4_text, q4_table, end]


def typed_neighbours(own, n=2):
    """Two blocks that the PDF confirms, so the page counts as typed."""
    blocks = [text(10 + i, 600 + 60 * i, f"A typed sentence number {i} of this whole page") for i in range(n)]
    own.update({id(b): b.text for b in blocks})
    return blocks


def test_text_read_where_the_pdf_has_no_text_becomes_a_picture_on_a_typed_page():
    reaction = text(1, 200, r"\(CH_3-CH-CH_3 \xrightarrow{HBr} B\)", label="display_formula")
    partly = text(2, 300, "Statement I: the condensation reaction between CH3CHO and H2N-NH2 gives", w=900)
    plain = text(3, 400, "Which of the following is correct about this reaction?")
    own = {id(reaction): "", id(partly): "Statement I: the condensation", id(plain): "Which of the following is correct about this reaction?"}
    blocks = [reaction, partly, plain, *typed_neighbours(own)]
    compare.keep_unreadable_text_as_pictures(blocks, lambda b: own[id(b)], lambda page: True)
    assert reaction.is_picture and reaction.text == ""                               # all of it is a drawing in the PDF
    assert partly.unverified and not partly.is_picture                               # some of it is a drawing: the question must be looked at as a whole
    assert not plain.unverified and not plain.is_picture


def test_a_short_typed_heading_does_not_make_a_page_typed_and_only_a_reaction_scheme_becomes_a_picture():
    scheme = text(1, 200, r"\(A \xrightarrow[\Delta]{alcoholic KOH} B\)", label="display_formula")
    sentence = text(2, 300, "A long sentence read from a page that is a picture in the PDF")
    heading = text(3, 100, "QUESTION PAPER")
    compare.keep_unreadable_text_as_pictures([scheme, sentence, heading, text(4, 120, "Total questions")], lambda b: "" if b is not heading else b.text, lambda page: True)
    assert scheme.is_picture
    assert not sentence.is_picture and not sentence.unverified                       # the scan note already tells staff to check such a page


def test_a_scan_or_a_question_number_is_never_turned_into_a_picture():
    scan = text(1, 200, "A long line of text read from a scanned page")
    numbered = text(2, 300, "Q.2 A long line of text that is a picture inside the PDF")
    compare.keep_unreadable_text_as_pictures([scan], lambda b: "", lambda page: False)
    own = {}
    blocks = [numbered, *typed_neighbours(own)]
    own[id(numbered)] = ""
    compare.keep_unreadable_text_as_pictures(blocks, lambda b: own[id(b)], lambda page: True)
    assert not scan.is_picture and not scan.unverified
    assert not numbered.is_picture and numbered.unverified                           # the number must stay: it marks where the question starts


def question_blocks(*middle):
    """Q.1 text, the given blocks, then four options and the start of Q.2 (all in the left column)."""
    options = [text(10 + i, 700 + 40 * i, f"({label}) option {label}", w=300) for i, label in enumerate("ABCD")]
    return [text(0, 100, "Q.1 [MCQ] Find the major product."), *middle, *options, text(20, 1000, "Q.2 [MCQ] Next question.")]


def first_question(blocks):
    return assemble(blocks, PagesWithColumns()).questions[0]["data"]


def test_a_drawing_printed_in_the_middle_of_the_text_makes_the_question_a_picture():
    data = first_question(question_blocks(picture(1, 100, 200), text(2, 400, "Choose the correct answer from the options.")))
    assert data["use_picture"] and "middle of the question text" in data["picture_reason"]
    assert data["picture_version"]


def test_two_drawings_make_the_question_a_picture():
    data = first_question(question_blocks(picture(1, 100, 200), picture(2, 100, 400)))
    assert data["use_picture"] and "more than one picture" in data["picture_reason"]


def test_text_then_one_drawing_stays_text_but_keeps_a_picture_of_the_whole_question_ready():
    data = first_question(question_blocks(picture(1, 100, 200)))
    assert not data["use_picture"] and data["picture_reason"] is None
    assert data["picture_version"]                                                    # staff can still switch to it


def test_when_the_options_cannot_be_cut_the_picture_covers_the_whole_question_and_the_options_are_letters():
    result = assemble(question_blocks(picture(1, 100, 200)), PagesWithColumns())
    version = result.questions[0]["data"]["picture_version"]
    assert [(o["label"], o["text"], o["image"]) for o in version["options"]] == [(x, x, None) for x in "ABCD"]
    png = result.images[version["stem"][0]["value"]]
    width, height = Image.open(io.BytesIO(png)).size
    assert height >= 700 + 3 * 40 + 40 - 100 - 8 and width >= 300                     # from the question text down to option D


def test_a_page_source_without_page_positions_has_no_whole_picture():
    result = assemble(question_blocks(picture(1, 100, 200), text(2, 400, "Choose.")), FakePages())      # a Word file
    data = result.questions[0]["data"]
    assert data["picture_version"] is None and data["use_picture"] is False and data["picture_reason"]


# ---------- cutting the options ----------

def page_with(*bars, size=(1000, 1200)):
    """A white page with black bars (x0, y0, x1, y1) standing for lines of printed text."""
    from PIL import ImageDraw
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for bar in bars:
        draw.rectangle(bar, fill="black")
    return image


def test_options_one_below_the_other_are_cut_one_by_one():
    from paper_reader import option_cut
    page = page_with(*[(100, 700 + 50 * i, 100 + 150 + 20 * i, 725 + 50 * i) for i in range(4)])        # four lines of different length
    cuts = option_cut.split(page, (90, 690, 600, 920), 4)
    assert [c[1] for c in cuts] == [696, 746, 796, 846] and all(c[3] - c[1] == 34 for c in cuts)


def test_options_in_a_grid_are_cut_in_reading_order_and_wrapped_options_are_grouped():
    from paper_reader import option_cut
    two_by_two = page_with((100, 700, 200, 725), (500, 700, 620, 725), (100, 760, 220, 785), (500, 760, 600, 785))
    cuts = option_cut.split(two_by_two, (90, 690, 700, 800), 4)
    assert [(c[0] < 300, c[1] < 740) for c in cuts] == [(True, True), (False, True), (True, False), (False, False)]      # A B / C D
    wrapped = page_with(*[(100, 700 + 40 * i, 300, 722 + 40 * i) for i in range(8)])                    # four options of two lines each
    cuts = option_cut.split(wrapped, (90, 690, 400, 1030), 4)
    assert len(cuts) == 4 and all(c[3] - c[1] > 50 for c in cuts)


def test_options_that_do_not_divide_evenly_are_refused():
    from paper_reader import option_cut
    assert option_cut.split(page_with(*[(100, 700 + 50 * i, 300, 725 + 50 * i) for i in range(3)]), (90, 690, 400, 900), 4) is None
    assert option_cut.split(page_with(), (90, 690, 400, 900), 4) is None                                  # nothing printed


class PagesWithImage(PagesWithColumns):
    """A page picture with a black bar for every option line, so the options can be cut."""

    def __init__(self, own_text=None):
        super().__init__(own_text)
        self._image = page_with(*[(100, 700 + 40 * i, 250, 725 + 40 * i) for i in range(4)])

    def image(self, page):
        return self._image


def one_options_block(own_text_of=None):
    """Q.1 and its text, one block holding all four options (as the layout model gives them), then Q.2."""
    stem = text(0, 100, "Q.1 [MCQ] Find the major product.")
    options = text(1, 700, "A) one\nB) two\nC) three\nD) four", w=300, h=160)
    return stem, options, [stem, options, text(2, 1000, "Q.2 [MCQ] Next question.")]


def test_options_the_pdf_cannot_confirm_become_pictures_and_the_question_becomes_its_own_picture():
    stem, options, blocks = one_options_block()
    data = assemble(blocks, PagesWithImage()).questions[0]["data"]
    version = data["picture_version"]
    assert [o["text"] for o in version["options"]] == ["", "", "", ""] and all(len(o["image"]) == 64 for o in version["options"])
    assert len({o["image"] for o in version["options"]}) == 4                          # four different cuts
    assert version["stem"][0]["value"] not in {o["image"] for o in version["options"]}


def test_options_the_pdf_confirms_keep_their_text():
    stem, options, blocks = one_options_block()
    pages = PagesWithImage({id(options): options.text, id(stem): stem.text})
    version = assemble(blocks, pages).questions[0]["data"]["picture_version"]
    assert [o["text"] for o in version["options"]] == ["one", "two", "three", "four"] and all(o["image"] is None for o in version["options"])
