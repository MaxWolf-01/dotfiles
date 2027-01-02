"""Whether two names of a hardware part mean the same part, for prices found by name.

A price of the wrong variant misleads more than none, so a word that only one of the names has keeps them apart, unless it
is known to say nothing."""

from __future__ import annotations

import re

from deal_scout.parsers import card_model

_SPELLINGS = [
    (r"western digital(?: wd)?\b", "wd"),
    (r"\bg\.? ?skill\b", "gskill"),
    (r"\bso-?dimm\b", "sodimm"),
    (r"\bmax-q\b", "maxq"),
    (r"\bm\.2(?: 2280)?\b|\bpcie? ?(?:gen ?)?\d(?:\.\d)?(?: ?x ?\d+)?\b|\bsata ?\d?\b|\b\d+ ?gb(?:it)?/s", " "),
    (r"\b(rtx|gtx|rx)[ -]?(?=\d)", r"\1 "),
    (r"(?<=\d{4})(?=(?:ti|super|xtx|xt|gre)\b)", " "),
    (r"\b(\d+) ?(?:mhz|mt/s)", r"\1"),
]
_PIECES_RE = re.compile(r"\b(\d+) ?x ?(\d+) ?(gb?|tb)\b")
_SIZE_RE = re.compile(r"\b(\d+) ?(gb?|tb)\b")
_IS_SIZE_RE = re.compile(r"\d+[gt]b")
_SAYS_NOTHING = frozenset(
    "nvidia geforce amd radeon intel graphics card grafikkarte gpu edition generation ssd hdd nas nvme internal external interne "
    "externe festplatte dimm ram memory arbeitsspeicher".split()
)
_OTHER_CARD = frozenset("ada sff blackwell maxq laptop mobile".split())
"""Words that make another card of one with the same number."""
_OTHER_THING = _OTHER_CARD | frozenset(
    "pro plus evo qvo elite ultra ti super xt xtx gre server rgb kit sodimm heatsink kühlkörper bundle recertified refurbished "
    "renewed komplettsystem pc notebook core ryzen".split()
)
"""Words in a product's name that the words it was searched by would have had too, were it what they meant."""


def found_what_was_meant(query: str, product: str) -> bool:
    """Whether the product a search found is the one its words name, and no PC around it or sibling of it."""
    asked, found = _words(query), _words(product)
    return asked <= found and not (found - asked) & _OTHER_THING and card_model(query) == card_model(product)


def same_part(part: str, query: str, product: str) -> bool:
    """Whether a part is the product that `query` names and `product` describes in full.

    A graphics card may leave out its maker's words, such as ROG Strix or OC, but not its memory where the query has it."""
    asked, kept = _words(part), _words(query)
    if not asked or not asked - kept <= _words(product):
        return False
    left_out = kept - asked
    if card_model(part) and card_model(part) == card_model(query):
        return not left_out & _OTHER_CARD and not any(_IS_SIZE_RE.fullmatch(word) for word in left_out)
    return not left_out


def _words(name: str) -> frozenset[str]:
    """The words that tell a part from others, sizes as 32gb, and 2x16GB as a kit of 32gb."""
    text = name.lower().replace("_", " ")
    for spelling, usual in _SPELLINGS:
        text = re.sub(spelling, usual, text)
    text = _PIECES_RE.sub(_pieces, text)
    text = _SIZE_RE.sub(lambda m: f"{m[1]}{m[2][0]}b", text)
    return frozenset(re.findall(r"[a-zäöüß0-9]+", text)) - _SAYS_NOTHING


def _pieces(m: re.Match[str]) -> str:
    count, size, unit = int(m[1]), int(m[2]), f"{m[3][0]}b"
    kit = {1: "", 2: "kit "}.get(count, f"kit {count}pieces ")
    return f"{kit}{count * size}{unit}"
