"""Reading a question's text blocks into its stem (the question text) and its options.

Options are recognised by their letters: "(A)", "A)" (any case, A to E). A formula block often has the letter inside the formula
("\\mathrm{(A)} x^2"), and sometimes the letter is a block of its own with the value in the next block on the same line; both are handled.
"""
import re
from dataclasses import dataclass

from paper_reader.blocks import Block, line_overlap

LABEL = r"(?:(?<![\w\\])\(\s*([A-Ea-e])\s*\)|(?<![\w\\(])([A-Ea-e])\))"
LABEL_RE = re.compile(r"(?:^|(?<=[\s\]\}$]))" + LABEL)
WRAPPED_LABEL = re.compile(r"\\(?:math(?:rm|bf|it)|text)\{\(?([A-Ea-e])\)\}\s*(?:\\quad|\\qquad|~|\;|\\,|\s)*")     # \mathrm{(A)}  \text{A)}
ROWS_WRAPPER = re.compile(r"^\s*\\begin\{(?:aligned|array|gathered|align\*?)\}(?:\{[^}]*\})?(.*)\\end\{(?:aligned|array|gathered|align\*?)\}\s*$", re.S)
TABLE_CELL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl)>")                       # the model's table markup (OTSL)
MATH_DELIMITERS = re.compile(r"\\\[|\\\(|\$\$")
OUTER_MATH = re.compile(r"^\s*(?:\\\[|\\\(|\$\$)\s*|\s*(?:\\\]|\\\)|\$\$)\s*$")
TABLE_MARK = "<fcel>"                      # how the model writes a table


@dataclass
class Part:
    """One piece of the question text, in reading order: text (a table is text too) or (added later) a picture."""
    kind: str                   # "text" | "image" (a table is turned into a text part holding a LaTeX array, see table_to_latex)
    value: str
    page: int | None = None
    box: tuple | None = None


@dataclass
class Option:
    label: str                  # "A".."E"
    text: str
    page: int
    box: tuple | None = None    # the letter's own block, when it is alone in it (used to find its picture)
    image: str | None = None    # picture id, filled in later


def table_to_latex(markup: str) -> str:
    """The model writes a table as "<fcel>x<fcel>P(X)<nl><fcel>1<fcel>0.15<nl>". Both portals can show a LaTeX array, so the table becomes one:
    \\(\\begin{array}{|c|c|}\\hline x & P(X) \\\\ \\hline 1 & 0.15 \\\\ \\hline \\end{array}\\)"""
    rows: list[list[str]] = [[]]
    pieces = TABLE_CELL.split(markup)                       # [text before, token, text after it, token, text, ...]
    for token, content in zip(pieces[1::2], pieces[2::2]):
        if token == "nl":
            rows.append([])
        else:                                               # fcel = a cell with text; the others are empty or merged cells
            rows[-1].append(_table_cell(content.strip()) if token == "fcel" else "")
    rows = [r for r in rows if r]
    if not rows:
        return markup
    columns = max(len(r) for r in rows)
    body = "".join(" & ".join(r + [""] * (columns - len(r))) + " \\\\ \\hline " for r in rows)
    return "\\(\\begin{array}{|" + "c|" * columns + "}\\hline " + body + "\\end{array}\\)"


def _table_cell(text: str) -> str:
    """One table cell as LaTeX: maths stays maths; plain text is wrapped in \\text{} (its special characters made harmless)."""
    if re.search(r"\\\(|\$|\\[a-zA-Z]", text):          # already maths (\( .. \), $ .. $ or a command)
        return MATH_DELIMITERS.sub("", re.sub(r"\\\)|\$\$|\$", "", text)).strip()
    if re.fullmatch(r"[0-9.,+\-]*", text):                  # a number: plain
        return text
    return "\\text{" + re.sub(r"([\\{}&%#_^~$])", " ", text) + "}"


def _rows_of(text: str) -> str:
    """A block drawn as one aligned equation ("\\begin{aligned} & row1 \\\\ & row2 \\end{aligned}") becomes one line per row, so that rows
    holding an option letter ("\\text{A)} ...") can be read as options. Anything else is returned unchanged."""
    wrapped = ROWS_WRAPPER.match(text)
    if not wrapped:
        return text
    rows = [r.strip().lstrip("&").strip() for r in re.split(r"\\\\(?![a-zA-Z])", wrapped.group(1))]
    return "\n".join(r for r in rows if r)


def is_math(b: Block, text: str) -> bool:
    """True for a formula block, and for a block the model called "text" that is really one aligned equation (Q.17's options)."""
    return b.is_formula or bool(ROWS_WRAPPER.match(OUTER_MATH.sub("", text)))


def _inside_brackets(text: str, position: int) -> bool:
    """True when `position` is inside a bracket opened earlier on the same line: in "det(adj A) + det(adj B)", the "A)" and "B)" close
    a bracket, they are not option letters. Backslash brackets (\\( \\) of maths delimiters) are not counted."""
    line = text[text.rfind("\n", 0, position) + 1:position]
    return len(re.findall(r"(?<!\\)\(", line)) > len(re.findall(r"(?<!\\)\)", line))


def find_labels(text: str, is_formula: bool) -> tuple[str, list[tuple[int, int, str]]]:
    """(text to use, [(start, end, "A"), ...]) for every option letter in the text. Formula blocks lose their outer \\[ \\] first."""
    if is_formula:
        text = _rows_of(OUTER_MATH.sub("", text))
        text = WRAPPED_LABEL.sub(lambda m: "(" + m.group(1) + ") ", text)
    found = [m for m in LABEL_RE.finditer(text) if m.group(1) or not _inside_brackets(text, m.start())]     # "A)" inside a bracket is not a label
    if any((m.group(1) or m.group(2)).isupper() for m in found):          # capital option letters present: lowercase "(a) (b)" are statements, not options
        found = [m for m in found if (m.group(1) or m.group(2)).isupper()]
    labels = [(m.start(), m.end(), (m.group(1) or m.group(2)).upper()) for m in found]
    restarts = [i for i, label in enumerate(labels) if label[2] == labels[0][2]]     # where the lettering starts over at A
    if len(restarts) > 1 and len(labels) - restarts[-1] >= 2:        # "A) statement ... D) statement" then "A) A and B only ...": only the last run is the options
        labels = labels[restarts[-1]:]
    return text, labels


def with_math_delimiters(b: Block, text: str) -> str:
    """A formula block's text, wrapped in \\[ \\] (display) or \\( \\) (inline) when the model did not."""
    text = text.strip()
    if MATH_DELIMITERS.search(text):
        return text
    if b.label == "display_formula":
        return "\\[" + text + "\\]"
    if b.label == "inline_formula":
        return "\\(" + text + "\\)"
    return text


def _plain(text: str) -> str:
    """Only the letters and digits of a text, lower case: so that the same sentence in plain text and as a formula compares equal."""
    return "".join(c for c in re.sub(r"\\(?:text|mathrm|left|right|quad)\b", "", text).lower() if c.isalnum())


def _repeats(stem: list[Part], before: str) -> bool:
    """True when the question text already holds this text (the model read a sentence twice: once as text, once inside the equation)."""
    plain = _plain(before)
    return bool(plain) and any(plain in _plain(p.value) for p in stem if p.kind == "text")


def read_text(blocks: list[Block], first_text: str) -> tuple[list[Part], list[Option]]:
    """The question text parts and the options found in the text blocks. `first_text` is the first block without its question number."""
    stem: list[Part] = []
    options: list[Option] = []
    waiting: Option | None = None          # an option whose letter stood alone: its value is the next block on the same line
    for b in blocks:
        if b.ignore or b.is_picture:
            continue
        text = first_text if b is blocks[0] else b.text
        math = is_math(b, text)
        has_labels = bool(find_labels(text, math)[1])
        if waiting is not None:
            beside = line_overlap(b.box, waiting.box) >= 0.4 and b.box[0] >= waiting.box[0]
            if beside and not has_labels and not text.strip().startswith(TABLE_MARK):
                waiting.text = with_math_delimiters(b, text) if b.is_formula else text.strip()
                waiting = None
                continue
            waiting = None
        if text.strip().startswith(TABLE_MARK):
            stem.append(Part("text", table_to_latex(text.strip()), b.page, b.box))
            continue
        text, labels = find_labels(text, math)
        if not labels:
            stem.append(Part("text", with_math_delimiters(b, text), b.page, b.box))
            continue
        before = text[:labels[0][0]].strip()               # question text printed before the first letter
        if before and not _repeats(stem, before):
            stem.append(Part("text", "\\(" + before + "\\)" if math else with_math_delimiters(b, before), b.page, b.box))     # maths before the first letter stays maths
        for k, (_, end, label) in enumerate(labels):
            stop = labels[k + 1][0] if k + 1 < len(labels) else len(text)
            value = text[end:stop].strip()
            if math and value:
                value = "\\(" + value + "\\)"
            options.append(Option(label, value, b.page, b.box if len(labels) == 1 else None))
            waiting = options[-1] if (not value and len(labels) == 1) else None
    for o in options:                                      # an option is always inline maths, never display
        o.text = re.sub(r"^\\\[(.*)\\\]$", r"\\(\1\\)", o.text.strip(), flags=re.S)
    return stem, options
