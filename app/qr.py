"""QR / vCard / MECARD decoding (zxing-cpp). If a card carries a contact QR, its data is near-perfect."""

import base64, io, quopri, re
from difflib import SequenceMatcher
from PIL import Image, ImageOps
from . import parser as P
from .mctrade_export import EXT
from .textclean import clean

# A code holds up to ~4,000 characters; nothing on a card comes near these. TEXT_MAX and LIST_MAX are the limits a save has
# too (ui.FIELD_MAX, ui.LIST_MAX).
TEXT_MAX, PHONE_MAX, LIST_MAX = 1000, 60, 50


def _code_crop(gray):
    """One sharpened close-up of a small, dense square. The decoder still has to read the entire code."""
    if gray.width * gray.height > 4_000_000:
        return None  # bound extra full-frame work on phone originals
    import cv2
    import numpy as np

    img = np.asarray(gray)
    # A soft QR still has many adjacent light/dark transitions. Join nearby edges,
    # then ignore the long thin bands we usually get from lines of text.
    edges = cv2.absdiff(img, cv2.blur(img, (9, 9)))
    mask = cv2.dilate(cv2.threshold(edges, 52, 255, cv2.THRESH_BINARY)[1], np.ones((7, 7), np.uint8))
    best = None
    for shape in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(shape)
        if min(w, h) < 72 or max(w, h) > 480 or max(w, h) > 1.6 * min(w, h):
            continue
        area = cv2.contourArea(shape)
        if area >= 0.45 * w * h and (best is None or area > best[0]):
            best = area, x, y, w, h
    if not best:
        return None
    _, x, y, w, h = best
    pad = round(max(w, h) * 0.15)  # preserve the blank margin around the code
    region = img[max(0, y - pad) : y + h + pad, max(0, x - pad) : x + w + pad]
    sharp = cv2.addWeighted(region, 4, cv2.GaussianBlur(region, (0, 0), 1), -3, 0)
    return cv2.resize(sharp, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)


def decode(data: bytes):
    try:
        import zxingcpp
    except Exception:
        return []
    # Only QR formats. On 12 MP photos, checking other barcode types took longer than OCR.
    fmts = zxingcpp.barcode_formats_from_str("QRCode,MicroQRCode,RMQRCode")

    def read(image, **options):
        out = []
        for code in zxingcpp.read_barcodes(image, formats=fmts, **options):
            t = clean(code.text)
            if t and t not in out:
                out.append(t)
        return out

    # Keep the original order. Allocate each enlargement only after the previous read fails.
    with Image.open(io.BytesIO(data)) as src:
        img = ImageOps.exif_transpose(src).convert("RGB")
    if out := read(img):
        return out
    gray = ImageOps.autocontrast(ImageOps.grayscale(img))
    del img
    if out := read(gray):
        return out
    big = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
    if out := read(big):
        return out
    for cutoff in (140, 100):
        if out := read(big.point(lambda v: 255 if v > cutoff else 0)):
            return out
    del big
    crop = _code_crop(gray)
    return [] if crop is None else read(crop, try_rotate=False, try_downscale=False, try_invert=False)


US = {"us", "usa", "unitedstates", "unitedstatesofamerica"}


def _split(v, sep=";"):
    """audit 2026-10: split on separators that are not backslash-escaped"""
    out, cur, i = [], "", 0
    while i < len(v):
        if v[i] == "\\" and i + 1 < len(v):
            cur += v[i : i + 2]
            i += 2
            continue
        if v[i] == sep:
            out.append(cur)
            cur = ""
        else:
            cur += v[i]
        i += 1
    return out + [cur]


def _un(v):
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v).strip()


def _decode(v, params):
    """vCard 2.1 ENCODING=QUOTED-PRINTABLE/BASE64 with CHARSET; an unknown charset or bad data keeps the raw text."""
    cs = (re.search(r"CHARSET=([\w.:-]+)", params, re.I) or [None, "utf-8"])[1]
    enc = (re.search(r"ENCODING=([\w-]+)", params, re.I) or [None, ""])[1].upper()
    try:
        if enc in ("QUOTED-PRINTABLE", "QP"):
            raw = quopri.decodestring(v.encode())
        elif enc in ("B", "BASE64"):
            raw = base64.b64decode(v)
        else:
            return v
    except Exception:
        return v
    try:
        return raw.decode(cs)
    except (LookupError, UnicodeError):  # not only its Decode kind: CHARSET=undefined failed the whole scan
        return raw.decode("utf-8", "replace")


def _adr(p):
    """ADR by position: PO box; extended; street; locality; region; postal code; country -> 'street, ext, PO box, City, ST 12345[, Country]'"""
    p = [_un(x).replace("\n", ", ") for x in p] + [""] * 7
    box, ext, street, city, region, code, country = p[:7]
    if box and box.replace(" ", "").isdigit():
        box = "PO Box " + box
    rz = f"{region} {code}".strip()
    parts = [street, ext, box, city, rz] + ([country] if re.sub(r"[^a-z]", "", country.lower()) not in US else [])
    return ", ".join(x.strip(" ,") for x in parts if x.strip(" ,"))


def _tel_type(K):
    if "FAX" in K:
        return "fax"
    if "CELL" in K or "MOBILE" in K:
        return "mobile"
    if "HOME" in K:
        return "home"
    return "work"


def _tel(v):
    # RFC 6350 §6.4.1. Use the extension spelling understood by review and export.
    # Leave unsupported URI parameters intact instead of dropping part of the number.
    number = _un(v)
    if m := re.fullmatch(r"tel:(\+[0-9][0-9().-]*);ext=([0-9]{1,6})", number, re.I):
        return f"{m[1]} x{m[2]}"
    return re.sub(r"(?i)^tel:", "", number)


def _fit(v, n=TEXT_MAX):
    """One value from the code as card text: no control or broken characters (quoted-printable and CHARSET can hide them
    from decode()'s own clean), blanks collapsed, length capped."""
    return re.sub(r"[^\S\n]{2,}", " ", clean(v)).strip()[:n].strip()


def parse_vcard(t: str):
    f = _parse_vcard(t)
    if f is None:
        return None
    for k, v in f.items():
        if k == "phones":
            f[k] = [p | {"number": _fit(p["number"], PHONE_MAX)} for p in v[:LIST_MAX]]
        else:
            f[k] = [_fit(x) for x in v[:LIST_MAX]] if isinstance(v, list) else _fit(v)
    return f


def _parse_vcard(t: str):
    if "BEGIN:VCARD" not in t.upper() and not t.upper().startswith("MECARD:"):
        return None
    f = {
        "first_name": "",
        "last_name": "",
        "title": "",
        "company": "",
        "department": "",
        "emails": [],
        "phones": [],
        "website": "",
        "address": "",
        "social": [],
    }
    if t.upper().startswith("MECARD:"):
        for k, v in re.findall(r"([A-Z]+):((?:\\.|[^;\\])*);", t[7:]):
            if k == "N":
                parts = [_un(x) for x in _split(v, ",")]
                f["last_name"] = parts[0]
                f["first_name"] = parts[1] if len(parts) > 1 else ""
            elif k == "TEL":
                f["phones"].append({"type": "work", "number": _un(v)})
            elif k == "EMAIL":
                f["emails"].append(_un(v).lower())
            elif k == "URL":
                f["website"] = _un(v)
            elif k == "ORG":
                f["company"] = _un(v)
            elif k == "ADR":
                p = _split(v, ",")
                f["address"] = _adr(p) if len(p) == 7 else ", ".join(x for x in map(_un, p) if x)
        return f
    t = re.sub(r"\r?\n[ \t]", "", t)  # audit 2026-10: RFC 6350 line folding
    lines, adr_work = [], False
    for line in re.split(r"\r?\n", t):  # vCard 2.1 quoted-printable soft line breaks ('=' at the end)
        if (
            lines
            and re.search(r"ENCODING=(QUOTED-PRINTABLE|QP)", lines[-1].split(":", 1)[0], re.I)
            and lines[-1].endswith("=")
        ):
            lines[-1] = lines[-1][:-1] + line
        else:
            lines.append(line)
    for line in lines:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        K = k.upper()
        key = K.split(";")[0].split(".")[-1]  # 'item1.EMAIL' (Apple groups)
        v = _decode(v, k)
        if key == "N":
            p = [_un(x) for x in _split(v)]
            if p[1:2] and p[1] or not f["first_name"]:  # 'N:Jane Doe;;;;' after a good FN adds nothing
                f["last_name"] = p[0]
                f["first_name"] = p[1] if len(p) > 1 else ""
        elif key == "FN" and not f["first_name"]:
            # 2026-12: the same rules as for a printed name ('Dr. Mary Jo Keller, CPA')
            name = P.split_name_line(re.sub(r"(?i)^(mr|mrs|ms|dr|prof|rev)\.?\s+", "", _un(v)))[0]
            p = name.split()
            f["first_name"], f["last_name"] = P.split_person(p)[:2] if len(p) > 1 else (name, "")
        elif key == "ORG":
            p = [_un(x) for x in _split(v)]
            f["company"] = p[0]
            f["department"] = p[1] if len(p) > 1 else ""
        elif key == "TITLE":
            f["title"] = _un(v)
        elif key == "EMAIL":
            f["emails"].append(re.sub(r"(?i)^mailto:", "", _un(v)).lower())
        elif key == "URL":
            f["website"] = _un(v)
        elif key == "TEL":
            f["phones"].append({"type": _tel_type(K), "number": _tel(v)})
        elif key == "ADR" and (not f["address"] or ("WORK" in K and not adr_work)):
            f["address"] = _adr(_split(v))
            adr_work = "WORK" in K
    return f


def _digits(n):
    """The digits that tell two phone numbers apart: no extension, no +1, '+49 711' equal to '0711'."""
    return re.sub(r"\D", "", EXT.sub("", str(n or "")))[-10:]


def _key(k, x):
    if k != "phones":
        return str(x).lower()
    number = str(x.get("number") or "")
    digits = _digits(number)
    ext = EXT.search(number)
    return digits + "x" + ext[1] if digits and ext else digits


def carries(v, f, k):
    """Is the stored value k the one from the QR code? For a list: does the code hold every entry of it?"""
    if k not in ("emails", "phones"):
        return bool(v.get(k)) and v.get(k) == f.get(k)
    return bool(v.get(k)) and {_key(k, x) for x in f.get(k) or []} <= {_key(k, x) for x in v[k]}


def _is_company(f, v):
    """Does the code hold the company's own contact (one code for every staff card)? Then its name is no person's name."""
    norm = lambda *x: re.sub(r"[\W_]", "", "".join(y or "" for y in x).lower())
    full, printed = norm(v.get("first_name"), v.get("last_name")), norm(f.get("first_name"), f.get("last_name"))
    orgs = {norm(v.get("company")), norm(f.get("company"))} - {""}
    other = bool(printed) and printed != full and printed not in orgs
    if not full:
        return True
    # the printed name is this name with a letter or two misread: a person, also when the company has the same name
    last = norm(v.get("last_name")), norm(f.get("last_name"))
    near = P._first_name(v.get("first_name") or "") and (
        SequenceMatcher(None, printed, full).ratio() >= 0.75 and SequenceMatcher(None, *last).ratio() >= 0.6
    )
    if full in orgs:
        return not near and (other or printed != full and not P._first_name(v.get("first_name") or ""))
    # 'Mark Church' with another ORG, or printed 'Mark Churcb', is a person although a church is also an organisation
    person = near or P._first_name(v.get("first_name") or "") and v.get("company")
    return other and not person and bool(P.COMPANY.search(f"{v.get('first_name')} {v.get('last_name')}"))


def _misread(k, x, q):
    """Is the printed x the code's value q, read wrong? An email with a letter or two off on one side of the '@', or the one
    cell or fax number a digit off. Office numbers one digit apart are two lines, and jo@aol.com is not jo@acl.com."""
    from .postfix import _ed, _public_mail

    a, b = _key(k, x), _key(k, q)
    if k == "phones":
        return "x" not in a + b and x["type"] == q["type"] != "work" and _ed(a, b) <= 1
    (la, _, da), (lb, _, db) = a.partition("@"), b.partition("@")
    return la == lb and _ed(da, db) <= 2 and not _public_mail(da) or da == db and _ed(la, lb) <= min(len(lb) // 4, 2)


def _extension_match(printed, coded_keys, q, key):
    """Only fill a missing extension when both sources have one line on this number."""
    base, _, ext = key.partition("x")
    # Use the original lists. A previously matched line still makes this switchboard ambiguous.
    if any(other != key and other.partition("x")[0] == base for other in coded_keys):
        return None
    same = [x for x in printed if _digits(x["number"]) == base]
    if len(same) != 1:
        return None
    x = same[0]
    if x["type"] != q["type"] and "work" not in (x["type"], q["type"]):
        return None
    return x if bool(ext) != bool(EXT.search(x["number"])) else None


def _merge_list(k, printed, coded, company):
    """2026-12: the code's phones or emails together with the printed ones -> (list, every value of the code is printed too).
    The printed list used to be replaced: a code with only the cell made the printed office and fax numbers vanish."""
    have = {_key(k, x) for x in printed}
    coded_keys = {_key(k, q) for q in coded}
    keep, out, seen = list(printed), [], set()
    for q in coded:
        d = _key(k, q)
        if not d or d in seen:
            continue
        seen.add(d)
        hit = next((x for x in keep if _key(k, x) == d), None)
        if k == "phones" and not hit:
            candidate = _extension_match(printed, coded_keys, q, d)
            if candidate in keep:
                hit = candidate
        if hit and k == "phones":
            # printed the same: keep the printed label, and the printed form when the code has bare digits or no extension
            num = q["number"]
            bare = re.fullmatch(r"(\+?1)?\d{10}", num) or EXT.search(hit["number"]) and not EXT.search(num)
            q = {
                "type": hit["type"] if q["type"] == "work" else q["type"],
                "number": hit["number"] if bare else num,
            }
        elif d not in have:
            near = [x for x in keep if _misread(k, x, q)] if not (company and k == "phones") else []
            hit = near[0] if len(near) == 1 else None
        if hit is None:
            out.append(q)
        elif company:
            keep[keep.index(hit)] = q
        else:
            keep.remove(hit)
            out.append(q)
    return (keep + out if company else out + keep), coded_keys <= have


def merge(f, v):
    """Put the values of a contact code into the scanned fields. A person's code wins over the printed text, but every printed
    phone and email stays. A company's code only gives company, website and address; its phone and email come last."""
    conf = f.setdefault("confidence", {})
    company = _is_company(f, v)
    for k, val in v.items():
        if not val or company and k not in ("company", "website", "address", "emails", "phones"):
            continue
        ck = "name" if k in ("first_name", "last_name") else k
        if k in ("emails", "phones"):
            printed = f.get(k) or []
            f[k], known = _merge_list(k, printed, val, company)
            # A repeated TEL must not hide an extra printed extension from review.
            count = len({_key(k, x) for x in val} - {""}) if k == "phones" else len(val)
            if len(f[k]) == count:
                conf[k] = 0.99
            elif not known and not company:
                conf[k] = 0.5  # the card and the code do not say the same: a person has to look
        else:
            f[k] = val
            conf[ck] = 0.99
