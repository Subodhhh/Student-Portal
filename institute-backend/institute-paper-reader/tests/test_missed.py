"""Answer boxes and diagrams found from the PDF's own drawn lines (no PDF, no model: plain rectangles in pixels)."""
from paper_reader import missed as drawings
from paper_reader.assemble import assemble
from paper_reader.blocks import Block
from tests.test_assemble import FakePages, data_of, picture, run, text


def box_lines(x, y, w=218, h=47, t=2):
    """The four thin lines of a drawn box: top, bottom, left, right."""
    return [(x, y, x + w, y + t), (x, y + h, x + w, y + h + t), (x, y, x + t, y + h + t), (x + w, y, x + w + t, y + h + t)]


def test_four_thin_lines_make_an_answer_box():
    found = drawings.find_answer_boxes(box_lines(1300, 1040))
    assert len(found) == 1 and found[0][0] == 1300 and found[0][2] == 1300 + 218


def test_two_parallel_lines_without_sides_are_not_a_box():
    top_and_bottom = box_lines(100, 100)[:2]                  # e.g. the two lines of a table row
    assert drawings.find_answer_boxes(top_and_bottom) == []


def test_a_long_page_rule_is_not_an_answer_box_or_a_drawing():
    rule = (140, 86, 2500, 88)
    assert drawings.find_answer_boxes([rule]) == []
    assert drawings.find_missed_drawings([rule], [], [], page_width=1654) == []


def test_lines_forming_a_diagram_the_layout_model_missed_become_one_drawing():
    pedigree = [(440, 840, 560, 906), (440, 900, 444, 990), (600, 900, 604, 990), (440, 940, 700, 944), (700, 900, 704, 990)]
    found = drawings.find_missed_drawings(pedigree, seen_pictures=[], answer_boxes=[], page_width=1654)
    assert len(found) == 1 and found[0][0] == 440 and found[0][2] == 704


def test_a_drawing_the_layout_model_already_found_is_not_added_again():
    lines = [(440, 840, 560, 906), (440, 900, 444, 990), (600, 900, 604, 990), (700, 900, 704, 990)]
    assert drawings.find_missed_drawings(lines, seen_pictures=[(430, 830, 720, 1000)], answer_boxes=[], page_width=1654) == []


def test_a_tiny_shape_such_as_an_underline_or_a_bullet_is_not_a_drawing():
    assert drawings.find_missed_drawings([(100, 100, 160, 104), (300, 300, 312, 312)], [], [], page_width=1654) == []


class PagesWithShapes(FakePages):
    """A fake page source that also reports the shapes drawn on its page."""

    def __init__(self, shapes):
        super().__init__(ink=0.5)
        self._shapes = shapes

    def shapes(self, page):
        return self._shapes

    def page_width(self, page):
        return 1654


def test_an_answer_box_found_in_the_drawing_makes_its_question_numerical_even_when_the_layout_model_missed_it():
    blocks = [text(0, 100, "Q.1 The frequency of heterozygous individuals is", w=1300), text(1, 300, "Q.2 Next question", w=600)]
    result = assemble(blocks, PagesWithShapes(box_lines(1350, 105)))      # the box sits on the first question's line
    q1 = data_of(result, 1)
    assert (q1["type"], q1["type_source"], q1["answer_box"]) == ("NAT", "answer box", True)
    assert q1["stem"] == [{"type": "text", "value": "The frequency of heterozygous individuals is"}]      # the box is not a picture
    assert data_of(result, 2)["answer_box"] is False


def test_a_missed_diagram_is_added_to_its_question_with_a_note_for_staff():
    blocks = [text(0, 100, "Q.1 Study the pedigree. The mode of inheritance is", w=800), text(1, 600, "Q.2 [NAT] Next.", w=400)]
    diagram = [(440, 200, 560, 266), (440, 260, 444, 350), (600, 260, 604, 350), (440, 300, 700, 304), (700, 260, 704, 350)]
    result = assemble(blocks, PagesWithShapes(diagram))
    q1 = data_of(result, 1)
    assert [p["type"] for p in q1["stem"]] == ["text", "image"]
    assert any("had missed" in f for f in next(q for q in result.questions if q["number"] == 1)["flags"])


def test_text_inside_a_missed_diagram_is_dropped_with_it():
    blocks = [text(0, 100, "Q.1 [NAT] Study the pedigree.", w=800), text(1, 230, "II", x=380, w=40, h=40), text(2, 600, "Q.2 [NAT] Next.", w=400)]
    diagram = [(360, 200, 560, 266), (440, 260, 444, 350), (600, 260, 604, 350), (440, 300, 700, 304), (700, 260, 704, 350)]
    q1 = data_of(assemble(blocks, PagesWithShapes(diagram)), 1)
    assert all(p.get("value") != "II" for p in q1["stem"])


def test_a_scan_or_word_page_source_without_shapes_changes_nothing():
    blocks = [text(0, 100, "Q.1 [NAT] Find x.", w=800)]
    assert len(assemble(blocks, FakePages()).questions) == 1       # FakePages has no `shapes`: the step is simply skipped


def test_boxes_are_placed_in_reading_order_of_their_page():
    blocks = [Block(0, 0, "text", (100, 100, 700, 140), "A"), Block(0, 1, "text", (100, 300, 700, 340), "B")]
    drawings._insert(blocks, Block(0, 0, "image", (100, 200, 300, 240)))
    assert [b.text for b in blocks] == ["A", "", "B"]


# ---------- text the layout model missed ----------

def chars(text, x, y, step=14, h=30):
    """The characters of `text` laid out left to right from (x, y), one rectangle each."""
    return [((x + i * step, y, x + (i + 1) * step - 2, y + h), c) for i, c in enumerate(text)]


def test_text_the_layout_model_did_not_cover_is_found_as_lines():
    missed_chars = chars("(A) P", 939, 1700) + chars("(B) Q", 939, 1750)
    found = drawings.find_missed_text(missed_chars, covered=[], page_height=2339)
    assert [t for _, t in found] == ["(A) P", "(B) Q"]


def test_text_inside_a_block_the_layout_model_found_is_not_missed():
    row = chars("(A)", 290, 1317)
    assert drawings.find_missed_text(row, covered=[(280, 1310, 345, 1355)], page_height=2339) == []


def test_a_wide_row_stored_as_one_piece_is_judged_letter_by_letter():
    """"(A)   (B)" is stored by the PDF as one wide piece; the model found each label as its own small block."""
    row = chars("(A)", 290, 1317) + chars("(B)", 612, 1317)
    blocks = [(280, 1310, 345, 1355), (600, 1310, 665, 1355)]
    assert drawings.find_missed_text(row, covered=blocks, page_height=2339) == []


def test_a_running_header_or_footer_is_never_missed_text():
    header, footer = chars("Biology", 90, 40), chars("Page 1 of 4", 800, 2300)
    assert drawings.find_missed_text(header + footer, covered=[], page_height=2339) == []


def test_a_big_gap_starts_a_new_line_of_text():
    two_columns = chars("(A) one", 100, 800) + chars("(B) two", 900, 800)
    assert [t for _, t in drawings.find_missed_text(two_columns, covered=[], page_height=2339)] == ["(A) one", "(B) two"]


class PagesWithText(FakePages):
    """A fake page source that holds PDF text the layout model did not read."""

    def __init__(self, characters):
        super().__init__(ink=0.5)
        self._characters = characters

    def pdf_characters(self, page):
        return self._characters

    def page_height(self, page):
        return 2339


def test_options_the_layout_model_missed_are_added_to_their_question_with_a_note():
    stem = text(0, 100, "Q.1 In the neuron shown, the region labelled", w=1300)
    options = chars("(A) P", 939, 160) + chars("(B) Q", 939, 210) + chars("(C) R", 939, 260) + chars("(D) S", 939, 310)
    result = assemble([stem, text(1, 500, "Q.2 [NAT] Next.", w=600)], PagesWithText(options))
    q1 = next(q for q in result.questions if q["number"] == 1)
    assert [(o["label"], o["text"]) for o in q1["data"]["options"]] == [("A", "P"), ("B", "Q"), ("C", "R"), ("D", "S")]
    assert any("had missed" in f for f in q1["flags"])


def test_a_pedigrees_row_labels_are_cut_out_of_a_text_block_drawn_around_the_whole_figure():
    """The layout model returned ONE text block holding the figure and the options: "I" and "II" are in its text."""
    block = Block(0, 1, "text", (100, 200, 900, 500), "I (A) Autosomal dominant\n(B) X-linked recessive\n(C) Autosomal recessive\nII\n(D) Y-linked")
    result = assemble([text(0, 100, "Q.1 [MCQ] Study the pedigree.", w=800), block, picture(2, 150, 220, w=200, h=200), text(3, 600, "Q.2 [MCQ] Next.", w=400)],
                      FakePages(ink=0.5))
    q1 = data_of(result, 1)
    assert [o["text"] for o in q1["options"]] == ["Autosomal dominant", "X-linked recessive", "Autosomal recessive", "Y-linked"]
    assert all(p.get("value") not in ("I", "II") for p in q1["stem"])


# ---------- the five fixes made after Manish sir's maths paper ----------

def table_lines(x, y, columns=3, w=300, h=60):
    """A drawn table: the outer rectangle and a vertical line between every two columns."""
    inner = [(x + i * w // columns, y, x + i * w // columns + 2, y + h) for i in range(1, columns)]
    return box_lines(x, y, w=w, h=h) + inner


def test_a_table_is_not_an_answer_box():
    """A table has lines inside it; an answer box is empty."""
    assert drawings.find_answer_boxes(table_lines(300, 800)) == []
    assert len(drawings.find_answer_boxes(box_lines(300, 800))) == 1


def test_a_box_in_the_left_column_belongs_to_the_left_question_not_the_right_columns_one():
    """Blocks run down the left column, then the right one: a box printed low in the left column must not land behind the right column."""
    left_first = text(0, 100, "Q.1 [NAT] Find the value.", x=100, w=700)
    left_second = text(1, 500, "Q.2 The distribution is below", x=100, w=700)
    right = text(2, 300, "Q.3 Which is correct?", x=1000, w=600)
    blocks = [left_first, left_second, right]
    drawings.add_missing_blocks(blocks, lambda page: box_lines(300, 600), 1, lambda page: 1654)
    assert [b.answer_box for b in blocks] == [False, False, True, False]            # right after the left column's last block
    assert blocks[2].box[0] == 300


def test_a_table_read_as_text_is_not_added_again_as_a_drawing():
    """Q27: the layout model read the table as text of about its own size. A drawing around a text block bigger than itself still counts."""
    table = (300, 600, 800, 700)
    same_size_text = [(310, 605, 790, 695)]
    much_bigger_text = [(100, 400, 1500, 900)]
    assert drawings.find_missed_drawings(table_lines(300, 600, w=500, h=100), [], [], 1654, same_size_text) == []
    assert len(drawings.find_missed_drawings(table_lines(300, 600, w=500, h=100), [], [], 1654, much_bigger_text)) == 1
    assert table[0] == 300


class BlackPages(PagesWithShapes):
    def ink(self, block):
        return 0.99


def test_a_drawing_that_is_cut_out_as_a_black_block_is_left_out_with_a_note():
    blocks = [text(0, 100, "Q.1 Study the figure.", w=800), text(1, 600, "Q.2 Next.", w=400)]
    diagram = [(440, 200, 560, 266), (440, 260, 444, 350), (600, 260, 604, 350), (440, 300, 700, 304), (700, 260, 704, 350)]
    result = assemble(blocks, BlackPages(diagram))
    q1 = result.questions[0]
    assert all(p["type"] == "text" for p in q1["data"]["stem"])
    assert any("came out black" in f for f in q1["flags"])


def test_the_cells_of_a_drawn_table_are_not_answer_boxes():
    """Each table cell is a box of four thin lines. Cells touch each other; an answer box stands alone."""
    cells = box_lines(181, 1119, w=173, h=44) + box_lines(181, 1163, w=173, h=44)         # two rows of one column
    assert drawings.find_answer_boxes(cells) == []
    assert len(drawings.find_table_cells(cells)) == 2
    assert len(drawings.find_answer_boxes(cells + box_lines(900, 300))) == 1               # a lone box elsewhere is still an answer box


def test_a_question_number_found_in_the_pdf_text_goes_into_its_own_columns_run_of_blocks():
    """Q.9's number sits beside, not under, Q.8's text block: it must still land in the right column, after Q.8's options."""
    left = text(0, 100, "Q.1 Left column question", x=100, w=600)
    q8 = text(1, 160, "Q.8 Right column question", x=853, w=700)
    options = text(2, 281, "A) one", x=944, w=300)
    blocks = [left, q8, options]
    drawings.add_missed_text(blocks, lambda page: [((859 + i * 14, 1554, 859 + i * 14 + 12, 1579), c) for i, c in enumerate("Q.9")], 1, lambda page: 2339)
    assert [b.text for b in blocks][-1] == "Q.9"                                           # after the right column's blocks, not after the first


def test_a_question_number_read_twice_is_one_question_start():
    """The model gave "Q.2" as a block of its own AND again at the start of the question's block: only the second one is a start."""
    blocks = [text(0, 100, "Q.1 [NAT] Before"), text(1, 300, "Q.2", x=85, w=68), text(2, 304, "Q.2\nIf A is a matrix", x=99, w=645, h=265), text(3, 700, "Q.3 [NAT] After")]
    result = run(blocks)
    assert [q["number"] for q in result.questions] == [1, 2, 3]
    assert not any("repeat" in f for f in result.paper_flags)
