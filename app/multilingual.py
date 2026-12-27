"""Optional Japanese and Korean readings for human review. Keep the ordinary scan unchanged."""

import io
import os
import re
import subprocess
import unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import median

import pytesseract
from PIL import Image, ImageOps

from . import boxes, formats, textclean

_NAMES = {"jpn": "Japanese", "kor": "Korean"}
_SCRIPT = {"jpn": re.compile("[一-龯々ァ-ヶぁ-ゖ]"), "kor": re.compile("[가-힣]")}
_LABELS = {
    "jpn": {
        "氏名": "name",
        "名前": "name",
        "会社名": "company",
        "部署": "department",
        "所属": "department",
        "役職": "title",
        "住所": "address",
        "所在地": "address",
    },
    "kor": {
        "이름": "name",
        "성명": "name",
        "회사명": "company",
        "부서": "department",
        "직책": "title",
        "직급": "title",
        "주소": "address",
        "소재지": "address",
    },
}
_COMPANY = re.compile(
    r"株式会社|有限会社|合同会社|合資会社|合名会社|(?:一般|公益)(?:社団|財団)法人|(?:医療|学校|社会福祉|税理士)法人|"
    r"주식회사|유한회사|유한책임회사|(?:법무|재단|사단|의료|학교)법인|협동조합|\([株有주]\)"
)
_TITLE = re.compile(
    r"(?:取締役|代表|社長|会長|所長|店長|室長|部長|課長|係長|主任|次長|理事長|執行役員|教授|研究員|弁護士|税理士|"
    r"マネージャー|デザイナー|エンジニア|ディレクター|대표이사|이사|대표|회장|사장|상무|전무|부장|차장|과장|"
    r"팀장|실장|대리|주임|교수|매니저|담당자|연구원|디자이너|엔지니어|변호사)$"
)
_UNIT = re.compile(r"(?:部|課|室|本部|支店|チーム|팀|사업부|본부|부서|지점)$")
_ADDRESS = re.compile(r"〒?\d{3}[-‐−]\d{4}|(?:東京都|北海道|.{2,3}[県府])|[가-힣]+(?:시|도).*(?:로|길|동)\d")
_PERSON = {
    "jpn": re.compile(r"([一-龯々]{1,4}) ([一-龯々ぁ-ゖァ-ヶ]{1,4})"),
    "kor": re.compile(r"([가-힣]{1,2}) ([가-힣]{1,3})"),
}


def _run(options, *, data=None, timeout=5):
    return subprocess.run(
        [pytesseract.pytesseract.tesseract_cmd, *options],
        input=data,
        capture_output=True,
        timeout=timeout,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.decode("utf-8", errors="replace")


@lru_cache(maxsize=1)
def _installed():
    # Keep optional packs separate from the desktop app's signed bundle and English model.
    folder = Path(os.getenv("GAC_LANGUAGE_DIR") or Path.home() / ".gac-card-scanner" / "languages")
    options = ["--tessdata-dir", str(folder)] if folder.is_dir() else []
    try:
        available = _run(["--list-langs", *options]).splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    # The Hangul model reads mixed Latin brands more accurately with English
    # alongside it. The Japanese model reads Latin independently.
    return {k: [k + "+eng" if k == "kor" and "eng" in available else k, *options] for k in _NAMES if k in available}


def languages():
    return list(_installed())


def _lines(tsv, width, height):
    # Tesseract splits even a single Japanese word into separate glyphs. Restore
    # spaces from the visible gaps, without joining columns into a single field.
    groups = defaultdict(list)
    for row in tsv.splitlines():
        cells = row.split("\t", 11)
        if len(cells) != 12 or cells[0] != "5" or not cells[-1].strip():
            continue
        x, y, w, h = map(int, cells[6:10])
        if 0 <= x < x + w <= width and 0 <= y < y + h <= height:
            groups[tuple(cells[1:5])].append((x, y, x + w, y + h, cells[-1].strip()))
    for words in groups.values():
        size = median(b - y for _, y, _, b, _ in words)
        parts = []
        right = 0
        for x, y, r, b, t in sorted(words):
            gap = x - right
            if not parts or gap > max(2 * size, width * 0.055):
                parts.append([x, y, r, b, t])
            else:
                span = parts[-1]
                span[1] = min(span[1], y)
                span[2] = max(span[2], r)
                span[3] = max(span[3], b)
                span[4] += (" " if gap >= 0.35 * size else "") + t
            right = parts[-1][2]
        for x, y, r, b, t in parts:
            yield t, [x / width, y / height, (r - x) / width, (b - y) / height]


def _brand(lines, index):
    # Require a printed domain to corroborate a separate Latin brand directly
    # above a legal suffix. A suffix on its own is no company name.
    if not index:
        return None
    previous, box = lines[index - 1]
    x, y, w, h = box
    left, top, width, height = lines[index][1]
    if not (0 < top - y < h + 2 * height and left < x + w and x < left + width):
        return None
    if not re.fullmatch(r"[A-Za-z][A-Za-z-]{3,35}", previous):
        return None
    domain = re.compile(r"(?:^|www\.|@)" + re.escape(previous) + r"\.[a-z0-9]", re.I)
    if any(domain.search(t) for t, _ in lines):
        return previous, boxes._union([box, lines[index][1]])
    return None


def _suggest(lines, language):
    candidates = defaultdict(dict)
    labels = _LABELS[language]
    lines = list(lines)
    labelled_name = False
    for index, (raw, box) in enumerate(lines):
        value = " ".join(unicodedata.normalize("NFKC", textclean.tidy(raw)).split())
        if not value or len(value) > 200 or re.search(r"[@<>]|://|[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", value):
            continue
        tag, sep, tail = value.partition(":")
        field = labels.get(tag.strip()) if sep else None
        if field:
            value = tail.strip()
            labelled_name |= field == "name"
        if not _SCRIPT[language].search(value):
            continue
        compact = value.replace(" ", "")
        if not field:
            if _COMPANY.search(compact):
                if _COMPANY.fullmatch(compact):
                    brand = _brand(lines, index)
                    if not brand:
                        continue
                    value = brand[0] + " " + compact
                    box = brand[1]
                field = "company"
            elif _ADDRESS.search(compact) and re.search(r"\d", compact):
                field = "address"
            elif len(compact) <= 25 and _TITLE.search(compact):
                field = "title"
            elif 3 <= len(compact) <= 25 and _UNIT.search(compact):
                field = "department"
            elif _PERSON[language].fullmatch(value):
                field = "name"
        if field:
            if field in ("department", "title") and not re.search("[a-zA-Z]", value):
                value = compact
            if field == "company" and language == "jpn":
                value = re.sub(r"(?<=[一-龯ァ-ヶぁ-ゖ]) (?=[一-龯ァ-ヶぁ-ゖ])", "", value)
            candidates[field].setdefault(value, box)
    result = []
    for field, items in candidates.items():
        if len(items) != 1:
            continue
        value, box = next(iter(items.items()))
        if field == "name":
            # CJK family names may span multiple characters. Never split by length.
            match = _PERSON[language].fullmatch(value)
            if not match or not (labelled_name or {"company", "title", "department"} & candidates.keys()):
                continue
            values = [("last_name", match[1]), ("first_name", match[2])]
        else:
            values = [(field, value)]
        for key, reading in values:
            result.append(dict(field=key, value=reading, source=_NAMES[language], box=box))
    return result


def suggest(image_bytes, language):
    """Read a single stored portrait or landscape photo and return optional, unsaved field values."""
    if not isinstance(language, str) or language not in _NAMES or language not in _installed():
        raise ValueError("That language pack is not available.")
    try:
        with Image.open(io.BytesIO(image_bytes), formats=formats.RASTER) as original:
            if original.width * original.height > formats.DECODE_MAX_PIXELS:
                raise ValueError
            image = ImageOps.exif_transpose(original).convert("L")
            scale = min(2400 / max(image.size), max(1, 1500 / max(image.size)))
            if scale != 1:
                image = image.resize(tuple(max(1, round(s * scale)) for s in image.size), Image.Resampling.LANCZOS)
            with io.BytesIO() as encoded:
                image.save(encoded, format="PNG")
                data = encoded.getvalue()
    except (ValueError, OSError, KeyError, Image.DecompressionBombError):
        raise ValueError("Choose a readable card photo.") from None

    # A pipe avoids temporary card files. Explicit TSV output also works when
    # desktop Tesseract ships without the optional configs/tsv file.
    mode = "11" if language == "jpn" else "6"
    args = ["stdin", "stdout", "-l", *_installed()[language], "--psm", mode, "-c", "tessedit_create_tsv=1"]
    try:
        tsv = _run(args, data=data, timeout=25)
        return _suggest(_lines(tsv, *image.size), language)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError("The language reader could not finish. Check the installed pack and try again.") from None
