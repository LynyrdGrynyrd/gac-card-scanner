"""Characters that can't be stored, shown or exported safely, removed in one place (2026-12).

Two kinds got in through a QR code, a paste or a hand-made API call and only failed much later:
- half of an emoji (a lone surrogate): it can't be written as UTF-8, so every answer holding that one card failed and the
  whole queue stayed empty;
- control characters: invisible on the review page, refused by the Excel writer, so the MC Trade file of the batch failed.
Text is cleaned where it comes in (requests, QR codes, the AI) and again in store.py, the one place cards are written and read
(cards saved by an older version are cleaned as they are read)."""

import re

_SURROGATE = re.compile("[\ud800-\udfff]")
# Together everything openpyxl refuses in a cell (its ILLEGAL_CHARACTERS_RE), plus DEL and the two code points XML has no
# place for: openpyxl writes those, and the file can then not be opened. Tab and line breaks stay.
_DROP = re.compile("[\x00-\x08\x0e-\x1b\x7f\ufffe\uffff]")
# these separate words (Word's soft line break is \x0b), so a space takes their place
_GAP = re.compile("[\x0b\x0c\x1c-\x1f]")
# the same characters as json.dumps writes them (\b and \f are its short forms); a cheap test before a clean of the whole card
_ESCAPED = re.compile(r"\\(?:[bf]|u(?:d[89a-f]|00[01]|007f|fff[ef]))")


def mend(s):
    """Two halves of an emoji are put together again; half of one becomes the replacement character."""
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace") if _SURROGATE.search(s) else s


def tidy(s):
    return _GAP.sub(" ", _DROP.sub("", mend(s)))


def clean(v, text=tidy):
    """v with text() applied to every string in it (dict keys too); numbers, booleans and None are untouched."""
    if isinstance(v, str):
        return text(v)
    if isinstance(v, dict):
        return {clean(k, text): clean(x, text) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x, text) for x in v]
    return v


def needs_clean(js):
    """js = JSON text as stored (ASCII, json.dumps' default)."""
    return bool(_ESCAPED.search(js))
