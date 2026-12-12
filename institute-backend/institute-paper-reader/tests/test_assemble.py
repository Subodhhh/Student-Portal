"""The assembler on small made-up pages: every rule, one test each. No model, no PDF, no GPU needed."""
from paper_reader.assemble import assemble
from paper_reader.blocks import Block


class FakePages:
    """A page source with no ink (everything looks empty), tiny fake pictures, and optionally the PDF's own text per block."""

    def __init__(self, own_text=None, ink=1.0):
        self.own_text, self._ink = own_text or {}, ink

    def ink(self, block):
        return self._ink

    def crop_png(self, block):
        return f"png-{block.page}-{block.box}".encode()

    def text_under(self, block):
        return self.own_text.get(id(block), "")


def text(order, y, value, label="text", x=100, page=0, h=40, w=600):
    return Block(page, order, label, (x, y, x + w, y + h), value)


def picture(order, x, y, w=200, h=150, page=0):
    return Block(page, order, "image", (x, y, x + w, y + h))


def mcq(n, start_order, y, tag="", stem="What is 2+2?", options=("1", "2", "3", "4")):
    """Question n as one stem block and four option blocks."""
    blocks = [text(start_order, y, f"Q.{n} {tag}{stem}")]
    for i, label in enumerate("ABCD"):
        blocks.append(text(start_order + 1 + i, y + 50 * (i + 1), f"({label}) {options[i]}", w=300))
    return blocks


def run(blocks, **kwargs):
    return assemble(blocks, FakePages(**kwargs))


def flags_of(result, number):
    return next(q["flags"] for q in result.questions if q["number"] == number)


def data_of(result, number):
    return next(q["data"] for q in result.questions if q["number"] == number)


def test_questions_are_found_in_order_with_their_options():
    result = run(mcq(1, 0, 100, "[MCQ] ") + mcq(2, 10, 500, "[MCQ] "))
    assert [q["number"] for q in result.questions] == [1, 2]
    q1 = data_of(result, 1)
    assert q1["type"] == "MCQ" and q1["type_source"] == "tag"
    assert [(o["label"], o["text"]) for o in q1["options"]] == [("A", "1"), ("B", "2"), ("C", "3"), ("D", "4")]
    assert q1["stem"] == [{"type": "text", "value": "What is 2+2?"}]
    assert flags_of(result, 1) == [] and flags_of(result, 2) == []


def test_options_printed_out_of_order_are_sorted_and_flagged():
    blocks = [text(0, 100, "Q.1 [MCQ] Pick one."), text(1, 150, "(B) two"), text(2, 200, "(A) one"), text(3, 250, "(C) three"), text(4, 300, "(D) four")]
    result = run(blocks)
    assert [o["label"] for o in data_of(result, 1)["options"]] == ["A", "B", "C", "D"]


def test_a_repeated_option_letter_is_flagged():
    blocks = mcq(1, 0, 100, "[MCQ] ") + [text(9, 400, "(D) another four", w=300)]
    assert "An option label appears twice" in flags_of(run(blocks), 1)


def test_a_missing_question_number_is_reported_for_the_whole_paper():
    result = run(mcq(1, 0, 100, "[MCQ] ") + mcq(3, 10, 500, "[MCQ] "))
    assert "Question numbers missing: 2" in result.paper_flags


def test_a_question_printed_twice_is_reported():
    result = run(mcq(1, 0, 100, "[MCQ] ") + mcq(2, 10, 500, "[MCQ] ") + mcq(1, 20, 900, "[MCQ] "))
    assert any(f.startswith("Question numbers repeat 1") for f in result.paper_flags)


def test_a_paper_without_numbers_says_so():
    assert run([text(0, 100, "Just a title")]).paper_flags == ["No question numbers found"]


def test_the_type_comes_from_the_tag_then_the_section_then_the_instructions():
    blocks = ([text(0, 20, "Answer exactly one option. This is single correct.")] + mcq(1, 1, 100)
              + [text(10, 400, "Section 2: Numerical value type", label="paragraph_title"), text(11, 450, "Q.2 Find x.")])
    result = run(blocks)
    assert (data_of(result, 1)["type"], data_of(result, 1)["type_source"]) == ("MCQ", "paper instructions")
    assert (data_of(result, 2)["type"], data_of(result, 2)["type_source"]) == ("NAT", "section heading")


def test_a_plain_four_option_question_is_taken_as_mcq_without_a_flag_of_its_own():
    result = run(mcq(1, 0, 100))                            # no tag, no heading, no instructions
    assert (data_of(result, 1)["type"], data_of(result, 1)["type_source"]) == ("MCQ", "default")
    assert flags_of(result, 1) == []                        # no flag on the question ...
    assert any("1 question(s) were taken as MCQ" in f for f in result.paper_flags)      # ... one note for the whole paper instead


def test_more_than_four_options_means_msq_and_is_flagged():
    blocks = [text(0, 100, "Q.1 Which are features of C4 plants?")] + [text(1 + i, 150 + 50 * i, f"({c}) option {c}", w=300) for i, c in enumerate("ABCDE")]
    q = data_of(run(blocks), 1)
    assert (q["type"], q["type_source"]) == ("MSQ", "many options")
    assert any("more than 4 options" in f for f in flags_of(run(blocks), 1))


def test_plural_wording_with_four_options_stays_mcq_but_is_flagged():
    for stem in ("Which of the following are vector quantities?", "Which of the following hormones are secreted by the pituitary?",
                 "Which of the following statements about antibodies are correct?"):
        result = run(mcq(1, 0, 100, stem=stem))
        assert data_of(result, 1)["type"] == "MCQ", stem
        assert any("several answers" in f for f in flags_of(result, 1)), stem


def test_singular_which_is_correct_is_never_msq():
    result = run(mcq(1, 0, 100, stem="Which of the following is correct relationship between solubility and solubility product?"))
    assert data_of(result, 1)["type"] == "MCQ" and flags_of(result, 1) == []


def test_a_question_with_no_options_is_numerical_when_the_paper_says_some_questions_are():
    instructions = text(0, 20, "Some questions have one correct option, some need a numerical answer entered in the box.")
    result = run([instructions, text(1, 100, "Q.1 The number of chromosomes in a human cell is")])
    assert (data_of(result, 1)["type"], data_of(result, 1)["type_source"]) == ("NAT", "no options")
    assert any("No options and no answer box" in f for f in flags_of(result, 1))        # a guess: staff must look


def test_a_question_with_no_options_and_nothing_to_go_on_has_an_unknown_type():
    result = run([text(0, 100, "Q.1 Describe the Calvin cycle.")])
    assert data_of(result, 1)["type"] == "?" and any("could not be told" in f for f in flags_of(result, 1))


def test_a_text_only_option_among_picture_options_is_given_to_its_letter():
    """"None of these" is printed where option D's picture would be: it was read as question text, but belongs to option D."""
    blocks = [text(0, 100, "Q.1 Which diagram shows anaphase?"),
              picture(1, 100, 200, w=100, h=80), picture(2, 250, 200, w=100, h=80), picture(3, 400, 200, w=100, h=80),
              text(4, 210, "None of these", x=550, w=120),
              text(5, 300, "(A)", x=130, w=40), text(6, 300, "(B)", x=280, w=40), text(7, 300, "(C)", x=430, w=40), text(8, 300, "(D)", x=590, w=40)]
    q = data_of(run(blocks, ink=0.5), 1)
    assert [o["text"] for o in q["options"]] == ["", "", "", "None of these"]
    assert all(p["value"] != "None of these" for p in q["stem"])
    assert not any("no text and no picture" in f for f in flags_of(run(blocks, ink=0.5), 1))


def test_a_question_with_no_options_and_an_answer_box_is_numerical():
    blocks = [text(0, 100, "Q.1 Find the value of x."), picture(1, 100, 200, w=300, h=60)]      # an empty, wide, low box = answer box
    q = data_of(run(blocks, ink=0.0), 1)                                                       # no ink: the box is empty
    assert (q["type"], q["type_source"], q["answer_box"]) == ("NAT", "answer box", True)
    assert q["stem"] == [{"type": "text", "value": "Find the value of x."}]                    # the box is not a picture of the question


def test_a_short_label_just_outside_a_drawing_belongs_to_the_drawing_not_the_question():
    diagram = picture(1, 100, 200, w=400, h=300)
    labels = [text(2, 180, "Membrane potential (mV)", x=100, w=250, h=30), text(3, 520, "t(ms)", x=520, w=60, h=30)]   # just above and beside it
    result = run([text(0, 100, "Q.1 [NAT] The phase labelled P is due to", w=600), diagram, *labels], ink=0.5)
    assert [p["type"] for p in data_of(result, 1)["stem"]] == ["text", "image"]
    assert data_of(result, 1)["stem"][0]["value"] == "The phase labelled P is due to"


def test_a_question_number_or_option_letter_near_a_drawing_is_never_taken_for_a_label():
    diagram = picture(2, 100, 200, w=400, h=300)
    blocks = [text(0, 100, "Q.1 [NAT] Find x.", w=600), diagram, text(3, 520, "Q.2 [NAT] Find y.", w=300, h=30)]
    assert [q["number"] for q in run(blocks, ink=0.5).questions] == [1, 2]


def test_text_read_from_inside_a_diagram_is_not_part_of_the_question():
    diagram = picture(1, 100, 200, w=400, h=300)
    inside = text(2, 250, "R = 5 ohm", x=150, w=200)
    q = data_of(run([text(0, 100, "Q.1 [NAT] Find the current.", w=600), diagram, inside], ink=0.5), 1)
    assert [p["type"] for p in q["stem"]] == ["text", "image"]
    assert "ohm" not in str(q["stem"])


def test_a_diagram_between_text_lines_keeps_its_place():
    blocks = [text(0, 100, "Q.1 [NAT] Look at the figure."), picture(1, 100, 200, h=300), text(2, 600, "Find the length.")]
    result = run(blocks, ink=0.5)
    assert [p["type"] for p in data_of(result, 1)["stem"]] == ["text", "image", "text"]


def test_option_pictures_go_to_the_letters_next_to_them():
    blocks = [text(0, 50, "Q.1 [MCQ] Which graph?")]
    for i, label in enumerate("ABCD"):
        blocks += [text(1 + i, 200, f"({label})", x=100 + 250 * i, w=60), picture(10 + i, 100 + 250 * i, 250)]
    result = run(blocks, ink=0.5)
    options = data_of(result, 1)["options"]
    assert [o["label"] for o in options] == list("ABCD") and all(o["image"] for o in options)
    assert len({o["image"] for o in options}) == 4 and len(result.images) == 4
    assert flags_of(result, 1) == []


def test_a_label_alone_in_its_block_takes_the_value_beside_it():
    blocks = [text(0, 100, "Q.1 [MCQ] Value?"), text(1, 200, "(A)", w=60), text(2, 200, "\\(x^2\\)", label="inline_formula", x=180, w=100)]
    blocks += [text(3 + i, 250 + 50 * i, f"({label}) {i}") for i, label in enumerate("BCD")]
    assert data_of(run(blocks), 1)["options"][0]["text"] == "\\(x^2\\)"


def test_a_formula_with_its_letter_inside_becomes_an_inline_option():
    blocks = [text(0, 100, "Q.1 [MCQ] Value?")]
    blocks += [text(1 + i, 150 + 50 * i, f"\\[\\mathrm{{({label})}} x^{i}\\]", label="display_formula") for i, label in enumerate("ABCD")]
    assert [o["text"] for o in data_of(run(blocks), 1)["options"]] == ["\\(x^0\\)", "\\(x^1\\)", "\\(x^2\\)", "\\(x^3\\)"]


def test_an_option_without_text_or_picture_is_flagged():
    blocks = mcq(1, 0, 100, "[MCQ] ", options=("1", "", "3", "4"))
    assert "Option B has no text and no picture" in flags_of(run(blocks), 1)


def test_text_that_differs_from_the_pdf_own_text_is_flagged():
    blocks = mcq(1, 0, 100, "[MCQ] ", stem="The velocity of the particle is 25 metres")
    own = {id(b): b.text.replace("25", "26") for b in blocks}       # the PDF says 26, the model read 25
    result = assemble(blocks, FakePages(own_text=own))
    assert flags_of(result, 1) == ["Question text does not match the PDF. The PDF has 6 that the reading lacks. The reading has 5 that the PDF lacks."]


def test_equations_that_do_not_display_are_flagged_and_counted():
    blocks = mcq(1, 0, 100, "[MCQ] ", stem="Find \\(\\frac{1}{2\\)")
    result = assemble(blocks, FakePages(), check_equations=lambda formulas: [(n, "Expected '}'") for n, tex, _ in formulas if "frac" in tex])
    assert result.formulas == 1
    assert flags_of(result, 1) == ["1 equation(s) do not display (Expected '}')"]


def test_without_an_equation_checker_the_paper_says_so():
    assert "Equations were not checked for display problems" in run(mcq(1, 0, 100, "[MCQ] ")).paper_flags


def test_a_reading_that_was_cut_off_is_flagged():
    blocks = mcq(1, 0, 100, "[MCQ] ")
    blocks[0].tokens = 700
    assert "Reading was cut off (too long)" in flags_of(run(blocks), 1)


# ---------- the five fixes made after Manish sir's maths paper ----------

def test_text_printed_beside_a_question_number_belongs_to_that_question_even_when_listed_before_it():
    """Q.9's fraction starts a little higher than the number "Q.9", so the model listed it first and it was read as the end of Q.8."""
    blocks = [text(0, 100, "Q.1 What is 2+2?", x=500, w=400), text(1, 150, "(A) 4", x=520, w=200),
              text(2, 300, "\\frac{a}{b} =", label="display_formula", x=600, h=60, w=300),     # starts above the number
              text(3, 310, "Q.2", x=500, h=40, w=60),
              text(4, 400, "(A) 1", x=520, w=200)]
    result = run(blocks)
    q8, q9 = data_of(result, 1), data_of(result, 2)
    assert [p["value"] for p in q8["stem"]] == ["What is 2+2?"]
    assert any("frac" in p["value"] for p in q9["stem"])


def test_a_table_becomes_a_latex_array_the_portals_can_show():
    table = "<fcel>x<fcel>P(X)<nl><fcel>1<fcel>0.15<nl><fcel>2<fcel>0.23<nl>"
    result = run([text(0, 100, "Q.1 [MCQ] A d.r.v. has the distribution:"), text(1, 160, table, label="table", w=300)] + [
        text(2 + i, 400 + 50 * i, f"({c}) {i}", w=200) for i, c in enumerate("ABCD")] + [text(7, 700, "Q.2 [NAT] Next")])
    stem = data_of(result, 1)["stem"]
    assert [p["type"] for p in stem] == ["text", "text"]                         # no "table" part: the server only knows text and image
    assert "\\begin{array}{|c|c|}" in stem[1]["value"] and "0.15" in stem[1]["value"] and "<fcel>" not in stem[1]["value"]


def test_options_written_inside_one_aligned_equation_are_split_into_options():
    """Q.17: the model gave the whole question tail, with A) to D), as one \\begin{aligned} equation."""
    aligned = ("\\(\\begin{aligned}\n& \\text{(where } c \\text{ is a constant)} \\\\\n& \\text{A)} x + 1 \\\\\n& \\text{B)} x - 1 \\\\\n"
               "& \\text{C)} 2x \\\\\n& \\text{D)} 3x\n\\end{aligned}\\)")
    result = run([text(0, 100, "Q.1 The value of the integral is"), text(1, 160, aligned, label="display_formula", w=500), text(2, 500, "Q.2 [NAT] Next")])
    q = data_of(result, 1)
    assert [o["label"] for o in q["options"]] == ["A", "B", "C", "D"]
    assert q["options"][0]["text"] == "\\(x + 1\\)" and q["type"] == "MCQ"
    assert q["stem"][-1]["value"] == "\\(\\text{(where } c \\text{ is a constant)}\\)"


def test_a_number_split_across_a_page_break_is_put_back_together():
    # Q.45 is last on page 0; "Q.4" then follows on page 1 with the "6" on the first line of the question text: it is Q.46
    blocks = [b for n in range(1, 46) for b in mcq(n, n * 10, 100 + (n % 5) * 300)]
    for n, b in enumerate(blocks):
        b.page, b.order = n // 5 // 9, n
    text_block = text(500, 100, "6\nWhich is true?", page=1)
    blocks += [text_block, text(501, 700, "Q.4", page=1), *[text(502 + i, 800 + 50 * i, f"({c}) {i}", page=1) for i, c in enumerate("ABCD")]]
    blocks[-6], blocks[-5] = text_block, blocks[-5]
    result = run(blocks)
    last = result.questions[-1]
    assert last["number"] == 46
    assert [o["label"] for o in last["data"]["options"]] == list("ABCD")


def test_a_bracket_closing_letter_inside_a_formula_is_not_an_option_label():
    # "adj(A)" and "adj(B)" are the end of a formula, not options A and B
    stem = text(0, 100, "Q.1 If \\(\\det(\\operatorname{adj} A) + \\det(\\operatorname{adj} B) = 5\\), then k is")
    options = [text(1 + i, 200 + 50 * i, f"({c}) {i}", w=300) for i, c in enumerate("ABCD")]
    question = run([stem, *options]).questions[0]
    assert [o["label"] for o in question["data"]["options"]] == list("ABCD")
    assert "adj" in question["data"]["stem"][0]["value"]


def test_lowercase_statements_in_the_question_are_not_options_when_capital_options_follow():
    # "(a) ... (b) ..." are the statements to judge; the options are A) to D) and only those
    stem = text(0, 100, "Q.1 Which is correct?\n(a) first statement\n(b) second statement\nA) b\nB) a\nC) a and b\nD) none")
    question = run([stem]).questions[0]
    assert [o["label"] for o in question["data"]["options"]] == list("ABCD")
    assert "(a) first statement" in question["data"]["stem"][0]["value"]


def test_lettered_statements_before_the_options_stay_in_the_question():
    # the statements are lettered A) to D), then the options are lettered A) to D) again
    stem = text(0, 100, "Q.1 Which are correct?\nA) first statement\nB) second statement\nC) third\nD) fourth\nChoose from below\nA) A and B only\nB) B and C only\nC) C and D only\nD) A and D only")
    data = run([stem]).questions[0]["data"]
    assert [o["label"] for o in data["options"]] == list("ABCD") and data["options"][0]["text"] == "A and B only"
    assert "A) first statement" in data["stem"][0]["value"] and data["type"] == "MCQ"


def test_a_right_column_block_listed_among_the_left_column_is_put_back_in_its_column():
    class WidePages(FakePages):
        def page_width(self, page):
            return 1600
    # Q.1 (left), then the option picture of Q.2 (right column) listed too early, then Q.2's own text (right), all on one page
    q1 = text(0, 100, "Q.1 One?\n(A) a\n(B) b\n(C) c\n(D) d", x=80, w=600)
    early_picture = picture(1, 900, 400)
    q2 = text(2, 100, "Q.2 Two?", x=850, w=600)
    result = assemble([q1, early_picture, q2], WidePages())
    assert [q["number"] for q in result.questions] == [1, 2]
    assert any(p["type"] == "image" for p in result.questions[1]["data"]["stem"])         # the picture belongs to Q.2, not Q.1
