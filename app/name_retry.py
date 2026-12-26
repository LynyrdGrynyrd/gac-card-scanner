"""Reread one disputed name on the card. A mailbox can corroborate a reading, never supply it."""

import io
import re
import subprocess
from collections import Counter

from PIL import Image, ImageOps
from rapidfuzz.distance import Levenshtein

from . import consistency, ocr, parser, surecheck


def _letters(text):
    return re.sub("[^a-z]", "", text.lower())


def _reread(data, box, cropped):
    """Try two letter sizes with a white border. Thickening thin strokes can reconnect broken script."""
    import cv2
    import numpy as np

    try:
        with Image.open(io.BytesIO(data)) as src:
            im = ImageOps.exif_transpose(src).convert("RGB")
        if cropped:
            im, found = ocr.crop_card(im)
            if not found:
                return []
        x, y, w, h = box
        pad = h * im.height * 0.12
        area = (
            max(0, round(x * im.width - pad)),
            round(y * im.height),
            min(im.width, round((x + w) * im.width + pad)),
            round((y + h) * im.height),
        )
        region = im.crop(area).convert("L")
        if min(region.size) < 4:
            return []
        if np.mean(np.asarray(region)) < 128:
            region = ImageOps.invert(region)
        region = ImageOps.autocontrast(region)
        images = []
        for height in (36, 64):
            width = min(2028, int(region.width * height / region.height))
            if width < height:
                return []
            gray = np.asarray(region.resize((width, height), Image.Resampling.LANCZOS))
            binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            thick = cv2.erode(binary, np.ones((2, 2), np.uint8))
            for variant in (gray, binary, thick):
                images.append(ImageOps.expand(Image.fromarray(variant), 10, 255))
        return ocr._read_batch(images)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, cv2.error):
        # This is an optional retry. Keep the main scan when the photo or the reader is unavailable.
        return []


def _pair(raw):
    # Deliberately limited to simple names. Do not split double first names, initials or surnames.
    m = re.fullmatch(r"([a-zA-Z]{3,})\s+([a-zA-Z]{3,})\.?(?:,\s*[a-zA-Z.]{2,8})?", raw.strip())
    return tuple(part.lower() for part in m.groups()) if m else None


def _near(a, b):
    return Levenshtein.distance(a, b, score_cutoff=2) <= (2 if len(b) >= 6 else 1)


def _supports(login, first, last):
    return login in (first + last, first[0] + last)


def apply(f, full, crop, data):
    """Require an actual, nearby printed alternative that resolves the disagreement."""
    first, last = (f.get(k) or "" for k in ("first_name", "last_name"))
    if not (first.isascii() and last.isascii() and first.isalpha() and last.isalpha()):
        return
    first, last = first.lower(), last.lower()
    if min(len(first), len(last)) < 3:
        return
    logins = {_letters(v.split("@")[0]) for v in f.get("emails") or [] if re.fullmatch(r"[a-zA-Z._-]+@[^@]+", v)}
    logins -= consistency.SHARED
    if len(logins) != 1:
        return
    login = logins.pop()
    if len(login) < 5 or _supports(login, first, last):
        return
    if not (_near(login, first + last) or _near(login, first[0] + last)):
        return

    def agreed(raw):
        words = set(re.findall("[a-z]+", raw.lower()))
        return "@" not in raw and first in words and last in words

    # The email may itself have been reconstructed from the name. Avoid circular confirmation.
    printed = False
    for lines in (full, crop):
        for line in lines or []:
            text = line["text"]
            other = line.get("second") or []
            if agreed(text) and any(map(agreed, other)):
                return
            if any("@" in s and _letters(s.split("@")[0]) == login for s in (text, *other)):
                printed = True
    if not printed:
        return
    # Restrict the search to a line bearing the original name. Ignore contact lines and other people.
    candidates = Counter()
    targets = []
    for cropped, lines in enumerate((full, crop)):
        for line in lines or []:
            text, other = line["text"], line.get("second") or []
            if not other or "@" in text or not _near(_letters(text.split(",")[0]), first + last):
                continue
            candidates.update(filter(None, map(_pair, (text, *other))))
            if line.get("box"):
                targets.append((cropped, line["box"]))
            break

    def supported():
        choices = set()
        for (a, b), count in candidates.items():
            if not _supports(login, a, b) or not (_near(a, first) and _near(b, last)):
                continue
            if a != first and (parser._first_name(first) or not parser._first_name(a)):
                continue
            if login == a[0] + b and a[1:] != first[1:]:
                continue  # a mailbox initial says nothing about the remaining letters
            if count >= 2 or login == a + b:
                choices.add((a, b))
        return choices

    choices = supported()
    for cropped, box in targets:
        if choices:
            break
        candidates.update(filter(None, map(_pair, _reread(data, box, cropped))))
        choices = supported()
    if len(choices) == 1:
        a, b = choices.pop()
        if a != first:
            f["first_name"] = a.capitalize()
        if b != last:
            f["last_name"] = b.capitalize()
        surecheck.lower(f, ["name"])
