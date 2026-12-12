"""Word equations (OMML, the <m:oMath> XML Word stores) to LaTeX.

Only the parts papers really use are converted: fractions, powers and indices, roots, brackets, sums and integrals, functions, accents and
Greek letters. Anything else is NOT guessed: convert() returns what it could and a list of the element names it did not understand, so
the question can be flagged and staff fix it.
"""
from xml.etree.ElementTree import Element

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

SYMBOLS = {  # unicode characters Word stores directly, and the LaTeX that shows them
    "α": "\\alpha ", "β": "\\beta ", "γ": "\\gamma ", "δ": "\\delta ", "ε": "\\epsilon ", "θ": "\\theta ", "λ": "\\lambda ", "μ": "\\mu ",
    "π": "\\pi ", "ρ": "\\rho ", "σ": "\\sigma ", "τ": "\\tau ", "φ": "\\phi ", "ω": "\\omega ", "Δ": "\\Delta ", "Σ": "\\Sigma ",
    "Ω": "\\Omega ", "Φ": "\\Phi ", "Θ": "\\Theta ", "×": "\\times ", "÷": "\\div ", "±": "\\pm ", "≤": "\\le ", "≥": "\\ge ", "≠": "\\ne ",
    "≈": "\\approx ", "∞": "\\infty ", "→": "\\to ", "°": "^{\\circ}", "·": "\\cdot ", "−": "-", "∈": "\\in ", "∑": "\\sum ", "∫": "\\int ",
    "∂": "\\partial ", "∇": "\\nabla ", "√": "\\sqrt{}",
}
FUNCTIONS = {"sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lim", "exp", "min", "max"}


def _tag(e: Element) -> str:
    return e.tag.replace(M, "")


def _child(e: Element, name: str) -> Element | None:
    return e.find(M + name)


def _convert_children(e: Element, unknown: list[str]) -> str:
    return "".join(_convert(c, unknown) for c in e)


def _arg(e: Element, name: str, unknown: list[str]) -> str:
    c = _child(e, name)
    return _convert_children(c, unknown) if c is not None else ""


def _text(e: Element) -> str:
    raw = "".join(t.text or "" for t in e.iter(M + "t"))
    return "".join(SYMBOLS.get(ch, ch) for ch in raw)


def _convert(e: Element, unknown: list[str]) -> str:
    tag = _tag(e)
    if tag == "r":
        text = _text(e)
        return f"\\mathrm{{{text}}}" if text in FUNCTIONS else text
    if tag in ("e", "num", "den", "sub", "sup", "deg", "lim", "fName"):
        return _convert_children(e, unknown)
    if tag == "f":
        return f"\\frac{{{_arg(e, 'num', unknown)}}}{{{_arg(e, 'den', unknown)}}}"
    if tag == "sSup":
        return f"{{{_arg(e, 'e', unknown)}}}^{{{_arg(e, 'sup', unknown)}}}"
    if tag == "sSub":
        return f"{{{_arg(e, 'e', unknown)}}}_{{{_arg(e, 'sub', unknown)}}}"
    if tag == "sSubSup":
        return f"{{{_arg(e, 'e', unknown)}}}_{{{_arg(e, 'sub', unknown)}}}^{{{_arg(e, 'sup', unknown)}}}"
    if tag == "rad":
        degree = _arg(e, "deg", unknown)
        return f"\\sqrt[{degree}]{{{_arg(e, 'e', unknown)}}}" if degree else f"\\sqrt{{{_arg(e, 'e', unknown)}}}"
    if tag == "d":                                  # brackets; the characters are in <m:dPr><m:begChr m:val="[">, default ( )
        props = _child(e, "dPr")
        open_ = close = None
        if props is not None:
            for name in ("begChr", "endChr"):
                c = _child(props, name)
                value = c.get(M + "val") if c is not None else None
                if name == "begChr":
                    open_ = value
                else:
                    close = value
        inner = ",".join(_convert_children(x, unknown) for x in e if _tag(x) == "e")
        return f"\\left{_delim(open_, '(')}{inner}\\right{_delim(close, ')')}"
    if tag == "nary":                               # sum / integral with limits
        props = _child(e, "naryPr")
        chr_ = _child(props, "chr") if props is not None else None
        sign = SYMBOLS.get(chr_.get(M + "val"), "\\int ") if chr_ is not None and chr_.get(M + "val") else "\\int "
        low, high = _arg(e, "sub", unknown), _arg(e, "sup", unknown)
        return sign + (f"_{{{low}}}" if low else "") + (f"^{{{high}}}" if high else "") + _arg(e, "e", unknown)
    if tag == "func":
        return f"{_arg(e, 'fName', unknown)}{_arg(e, 'e', unknown)}"
    if tag in ("oMath", "oMathPara", "box", "borderBox", "phant"):
        return _convert_children(e, unknown)
    if tag in ("rPr", "ctrlPr", "dPr", "naryPr", "fPr", "radPr", "sSupPr", "sSubPr", "sSubSupPr", "funcPr", "argPr"):
        return ""                                   # formatting only
    unknown.append(tag)                             # eqArr, matrices, limits, accents ... : not converted
    return _convert_children(e, unknown)


def _delim(value: str | None, default: str) -> str:
    return {None: default, "": ".", "{": "\\{", "}": "\\}", "|": "|", "[": "[", "]": "]", "(": "(", ")": ")", "⟨": "\\langle ", "⟩": "\\rangle "}.get(value, default)


def convert(math: Element) -> tuple[str, list[str]]:
    """(LaTeX, names of the Word elements that were not understood) for one <m:oMath> element."""
    unknown: list[str] = []
    return _convert(math, unknown).strip(), unknown
