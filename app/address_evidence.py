"""Recover a damaged address or phone only from a second reading of the same box.

All recoveries stay marked for review. A QR code can still supersede them.
"""

import re

from rapidfuzz.distance import Levenshtein

from . import parser as P

_STREET = re.compile(rf"\b(?:{P.STREET_WORDS})\b", re.I)
_SUFFIX = re.compile(r"(\d{1,6} .+ )([a-z]{4,12})\.?(?=,|$)", re.I)
_LOOK = str.maketrans("oil|g", "01119")
_PHONE = str.maketrans("oil|s)]", "0111511")
_LABELED = re.compile(r"([a-zA-Z]{3,12})[\s:.-]*([+¢(]?\d[\d() .\-/OoIlSs]+)")


def _compact(text):
    return re.sub(r"[\s,.]", "", text.casefold())


def _street(line, other):
    # PO Box must be spelled out by at least one reader, with the same number.
    a, b = _compact(line), _compact(other)
    box = re.fullmatch(r"pob[a-z]x(\d{1,8})", a)
    if box and a != b and b == "pobox" + box[1]:
        return other
    # A lost street needs agreement on every character except digit lookalikes in the house number.
    match = re.match(r"(\d{1,6})\s+(.+)", other)
    if not P.STREET.search(line) and match and _STREET.search(match[2]):
        head, tail = a[: len(match[1])], a[len(match[1]) :]
        if any(c.isdigit() for c in head) and head.translate(_LOOK) == match[1] and tail == _compact(match[2]):
            return other
    # A suffix must be a real street word when I/l are read alike. Change only that word.
    x, y = _SUFFIX.match(line), _SUFFIX.match(other)
    if x and y and not _STREET.fullmatch(x[2]) and _compact(x[1]) == _compact(y[1]):
        word = y[2].lower()
        if not _STREET.fullmatch(word):
            word = word.replace("i", "l")
        if _STREET.fullmatch(word) and Levenshtein.distance(x[2].lower(), word) == 1:
            return line[: x.start(2)] + word.title() + line[x.end(2) :]


def _city(line, other):
    # A state glued to the city or a clipped last ZIP digit. Never replace an existing digit.
    if P.US_ZIP.search(line) or not (P.US_ZIP.search(other) and P.CITY_ST_ZIP.fullmatch(other)):
        return
    a, b = _compact(line), _compact(other)
    if a == b or (re.search(r"\D\d{4}$", a) and a == b[:-1]):
        return other


def _phone(line, other):
    # Rescue a misread label only when the same complete number has an explicit label on the other reading.
    x, y = _LABELED.fullmatch(line), _LABELED.fullmatch(other)
    if (
        x
        and y
        and x[1].lower() != "call"  # "Call" is a verb, not a damaged "Cell".
        and not P._ptype(x[1].lower())
        and P.PHONE_LABEL.fullmatch(y[1])
        and Levenshtein.distance(x[1].lower(), y[1].lower()) == 1
        and P.phone_digits_ok(x[2])
        and re.sub(r"\D", "", x[2]) == re.sub(r"\D", "", y[2].lower().replace(")", "").translate(_PHONE))
    ):
        return y[1] + " " + x[2]
    # Keep the primary extension digits. Require the other reader to see the label on the same number.
    suffix = re.search(r"(?<=\d)\s+(?:et|ex|xt)\.?\s*(\d{1,6})$", line, re.I)
    if suffix and P.phone_digits_ok(base := line[: suffix.start()]):
        label = re.search(r"\bext(?:ension|n)?\b", other, re.I)
        if label and re.sub(r"\D", "", base) == re.sub(r"\D", "", other[: label.start()]):
            return base + " ext. " + suffix[1]
    # A damaged final glyph needs a literal digit on the other reading and the same first nine digits.
    tail = re.search(r"(?<!\d)(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{3}[)Oo|IlSs\]]$", line)
    if tail and other[-1:].isdigit():
        a, b = (_compact(x).translate(_PHONE) for x in (line, other))
        if a == b and P.phone_digits_ok(line[:-1] + other[-1]):
            return line[:-1] + other[-1]


def repair(lines, info, used):
    """Repair in place before parsing. Return the changed lines to mark their respective fields."""
    addresses, phone = set(), False
    for i, line in enumerate(lines):
        second = info[i].get("second")
        if i in used or not second or len(second) != 1 or not second[0] or not re.search(r"\d", line):
            continue
        other = second[0].strip()
        if line == other:
            continue
        number = _phone(line, other)
        if number:
            lines[i], phone = number, True
            continue
        replacement = None
        if i and P.STREET.search(lines[i - 1]):
            replacement = _city(line, other)
        if not replacement and i + 1 < len(lines) and P.US_ZIP.search(lines[i + 1]):
            replacement = _street(line, other)
        if replacement:
            lines[i] = replacement
            addresses.add(replacement)
    return addresses, phone


def _street_box(fields, lines):
    """One street at the start of this address, with a separate reading of its own."""
    address = fields.get("address") or ""
    if not address or fields.get("other_address"):
        return
    box = None
    for line in lines or ():
        text = P._norm_line(line.get("text") or "").strip(" ,;")
        if re.match(r"\d{1,6} ", text) and _STREET.search(text) and not P.US_ZIP.search(text):
            second = line.get("second") or []
            if box or len(second) != 1 or not (address == text or address.startswith(text + ", ")):
                return
            box = text, _compact(second[0]), address[len(text) :]
    return box


def _separated_street(f, cropped, full_lines, crop_lines):
    """The original can interleave a website between a street and its city. Require a single
    street with identical digits and a single locality in each pass before putting them together."""
    city = f.get("address") or ""
    if (
        f.get("other_address")
        or cropped.get("other_address")
        or not P.CITY_ST_ZIP.fullmatch(city)
        or not P.US_ZIP.search(city)
    ):
        return
    end = ", " + city
    address = cropped.get("address") or ""
    if not address.endswith(end):
        return
    street = address[: -len(end)]
    if not re.match(r"\d{1,6} ", street) or not _STREET.search(street):
        return
    for original, lines in ((True, full_lines), (False, crop_lines)):
        streets = [l for l in lines if P.STREET.search(l["text"])]
        cities = [l for l in lines if P.US_ZIP.search(l["text"])]
        if len(streets) != 1 or len(cities) != 1:
            return
        road, town = streets[0], cities[0]
        if road.get("col") is None or road["col"] != town.get("col"):
            return
        if _compact(road["text"]) != _compact(street) or _compact(town["text"]) != _compact(city):
            return
        if original and not any(_compact(t) == _compact(street) for t in road.get("second", ())):
            return
    return address


def restore_street(f, cropped, full_lines, crop_lines):
    """Recover a separated street or a disputed letter using both passes."""
    if not cropped or f.get("address") == cropped.get("address"):
        return
    separated = _separated_street(f, cropped, full_lines, crop_lines)
    if separated:
        f["address"] = separated
        confidence = f.setdefault("confidence", {})
        confidence["address"] = min(0.4, confidence.get("address") or 0)
        return
    full = _street_box(f, full_lines)
    crop = _street_box(cropped, crop_lines)
    if not full or not crop:
        return
    current, original_reading, tail = full
    street, crop_reading, locality = crop
    if locality and _compact(locality) != _compact(tail):
        return
    old, new = _compact(current), _compact(street)
    if (
        new == original_reading == crop_reading
        and re.findall(r"\d+", current) == re.findall(r"\d+", street)
        and re.sub(r"[a-z]", "", old) == re.sub(r"[a-z]", "", new)
        and Levenshtein.distance(old, new) == 1
    ):
        f["address"] = street + tail
        confidence = f.setdefault("confidence", {})
        confidence["address"] = min(0.4, confidence.get("address") or 0)
