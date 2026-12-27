"""Single entry point: image bytes -> fields. Used by web app (/scan, /api/scan) and benchmarks.
Stages: QR/vCard decode -> hybrid OCR (PP-OCR det + Tesseract rec) -> rule parser -> optional local VLM merge."""

import difflib, json, os, re
from . import email_evidence, formats, name_retry, ocr, parser, qr, surecheck

FIX_KEYS = ("title", "company", "emails", "phones", "website", "address")


def postfix_marked(f):
    """Run the real-card clean-ups and (v0.4 #9, display only) remember what they changed, so the review screen can mark
    the field "changed". The values and the rules are exactly postfix.apply's; nothing is undone or blocked here."""
    from . import postfix

    k_ = lambda v: json.dumps(v, sort_keys=True, default=str)
    raw = {k: json.loads(k_(f.get(k))) for k in FIX_KEYS}
    f = postfix.apply(f)
    f["auto_fixed"] = {k: raw[k] for k in FIX_KEYS if k_(f.get(k)) != k_(raw[k])}
    return f


def _sq(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _closest(val, lines):
    """The OCR line (or run of text) that a value was most likely read from."""
    best, bs = "", 0.0
    for ln in lines:
        r = difflib.SequenceMatcher(None, val.lower(), ln.lower()).ratio()
        if r > bs:
            best, bs = ln, r
    return best if bs >= 0.5 else ""


def mark_read_changes(f, text, *, qr_fields=()):
    """v0.4.1 #3 (datamanager H2): EVERY automatic change is marked, not only the post-fix ones. A value that is not
    printed as-is in the OCR text was changed by the clean-up (spacing, a fixed letter in a phone number, a joined word):
    auto_fixed gets what was read. Phones changed this way get a low confidence, so the field shows 'Check'."""
    raw = text or ""
    lines = [_sq(l) for l in raw.splitlines() if l.strip()]
    flat = " \n ".join(lines).lower()
    af = f.setdefault("auto_fixed", {})

    def present(v):
        return _sq(v).lower() in flat

    for k in ("title", "company", "website"):
        v = f.get(k)
        if v and k not in af and not present(v) and not all(present(p) for p in re.split(r",\s*", v) if p.strip()):
            af[k] = _closest(_sq(v), lines) or None
    # A different spelling from a second reading should be visible, even if the email contains it too.
    if "name" not in qr_fields:
        prose = re.sub(r"\S*@\S*|\b(?:https?:|www)\S*", " ", flat)
        for k in ("first_name", "last_name"):
            part = _sq(f.get(k)).lower()
            if part and k not in af and not re.search(rf"(?<!\w){re.escape(part)}(?!\w)", prose):
                name = _sq(f"{f.get('first_name') or ''} {f.get('last_name') or ''}")
                af[k] = _closest(name, lines) or None
    addr = f.get("address")
    if addr and "address" not in af and not all(present(p) for p in re.split(r",\s*", addr) if p.strip()):
        af["address"] = _closest(_sq(addr), lines) or None
    ems = f.get("emails") or []
    if ems and "emails" not in af and not all(present(e) for e in ems):
        af["emails"] = [_closest(e, lines) or e for e in ems]
    ph = f.get("phones") or []
    # phones: the digits must be printed in that order (the format may change)
    rawd = [re.sub(r"\D", "", l) for l in lines]
    changed = [
        p
        for p in ph
        if isinstance(p, dict)
        and p.get("number")
        # 2026-12: a QR code's '+1' in front of the printed number is no change
        and not any(re.sub(r"^\+1(?=\d{10})", "", re.sub(r"[^\d+]", "", p["number"])).strip("+") in d for d in rawd)
    ]
    if changed and "phones" not in af:
        af["phones"] = [
            dict(p, number=(_closest(p["number"], lines) or p["number"])) if p in changed else p for p in ph
        ]
    if changed or any(isinstance(p, dict) and p.get("valid") is False for p in ph):
        c = f.setdefault("confidence", {})
        c["phones"] = min(c.get("phones", 1.0) or 1.0, 0.5)
    return f


def read_enough(f):
    """A name and a way to reach the person, or a QR code: a card with a logo on this side, or only two lines on it, is read
    completely although "hardly any text" was found (app/ocr.py, note "empty"), and a new photo would say the same."""
    return "qr" in (f.get("sources") or {}) or bool(f.get("first_name") and (f.get("emails") or f.get("phones")))


def scan(data: bytes, engine=None, use_vlm=None, vlm_result=None, *, review=False):
    r = ocr.run_ocr(data, engine)
    photo = r.get("photo") or {}  # how the photo was taken: turned (degrees clockwise to upright), blurred, small
    if photo.get("turn"):  # the crop, the QR code and the AI get the upright photo, as it is stored (ui.ingest)
        data = formats.turned(data, photo["turn"])
    lines0 = r.get("lines")  # v0.4: full-frame lines (the crop pass has other coordinates)
    f = parser.from_vlm(r["structured"]) if "structured" in r else parser.parse(r["text"], r.get("lines"))
    crop_lines, cropped, filled = [], None, {}
    qr_email = None
    qr_fields = set()
    # second pass on the perspective-cropped card (phone photos): fill fields the full-frame pass missed
    if r["engine"].startswith("ppocr") and os.getenv("CARD_CROP", "1") == "1":
        r2 = ocr.hybrid_ocr(data, crop=True)
        if r2:
            cropped = f2 = parser.parse(r2["text"], r2.get("lines"))
            crop_lines = r2.get("lines") or []
            names = ("first_name", "last_name")
            if all(not f.get(k) or _sq(f[k]).casefold() == _sq(f2.get(k)).casefold() for k in names):
                for k in names:
                    if not f.get(k) and f2.get(k):
                        f[k] = f2[k]
                        f.setdefault("confidence", {})["name"] = (f2.get("confidence") or {}).get("name")
            for k in (
                "title",
                "company",
                "department",
                "emails",
                "phones",
                "website",
                "address",
                "other_address",
                "social",
            ):
                if not f.get(k) and f2.get(k):
                    f[k] = f2[k]
                    filled[k] = (f2.get("confidence") or {}).get(k)
            from . import address_evidence

            address_evidence.restore_street(f, cropped, lines0 or [], crop_lines)
            seen = {ln.strip().lower() for ln in r["text"].splitlines()}
            # don't show the front twice
            extra = [ln for ln in r2["text"].splitlines() if ln.strip() and ln.strip().lower() not in seen]
            r = dict(r, text=r["text"] + ("\n\n" + "\n".join(extra) if extra else ""))
    f["ocr_conf"] = r.get("ocr_conf")
    f["fallback_reason"] = r.get("fallback_reason")
    f["sources"] = {"ocr": r["engine"]}
    # QR vCard: authoritative for the fields it carries
    for t in qr.decode(data):
        v = qr.parse_vcard(t)
        if v:
            qr.merge(f, v)
            qr_fields |= {"name" if k in ("first_name", "last_name") else k for k in v if qr.carries(v, f, k)}
            qr_email = v.get("emails") and (f["emails"], f["confidence"].get("emails"))
            f["sources"]["qr"] = "vcard"
            break
        elif not f["website"] and t.lower().startswith(("http", "www")) and len(t) <= qr.TEXT_MAX:
            f["website"] = t
            qr_fields.add("website")
    if photo.get("note") == "empty" and read_enough(f):  # asked before the AI, which can make up what it can't see
        del photo["note"]
    if not qr_email:
        email_evidence.apply(f, lines0, crop_lines, r["text"])
    if "website" not in qr_fields:
        email_evidence.restore_website(f, lines0, crop_lines)
    if "name" not in qr_fields and "structured" not in r:
        name_retry.apply(f, lines0, crop_lines, data)
    cons = os.getenv("CONSISTENCY", "1") == "1"
    if cons:  # first pass: the AI merge below reads these confidences
        from . import consistency, plausibility

        pre = dict(f.get("confidence") or {})
        consistency.apply(f)
        post = dict(f["confidence"])
        plausibility.apply(f)  # suggestions only (f['suggestions']); values untouched
    if use_vlm is None:
        use_vlm = os.getenv("USE_VLM", "0") == "1"
    if use_vlm or vlm_result is not None:
        from . import vlm, merge

        try:
            v = vlm_result if vlm_result is not None else vlm.extract(data, r["text"])
            f = merge.merge(f, v, r["text"])
            f["sources"]["vlm"] = os.getenv("VLM_NAME", "qwen3-vl-4b")
        except Exception as e:
            f["sources"]["vlm_error"] = str(e)[:200]
    if os.getenv("REALCARD_POSTFIX", "1") == "1":
        # the clean-up asks how sure the reading of the name was, not whether it fits the email: that is what it repairs
        if cons and "name" in pre and (f.get("confidence") or {}).get("name") == post.get("name"):
            f["confidence"]["name"] = pre["name"]
        f = postfix_marked(f)
    # A field only the cropped pass found keeps that pass's confidence: without one it was never marked "Check", so an email
    # the parser had guessed (0.5) looked sure. Set after the AI merge, which chooses values by these numbers.
    for k, x in filled.items():
        if x is not None and f.get(k) and f["confidence"].get(k) is None:
            f["confidence"][k] = x
    if qr_email:
        f["emails"], f["confidence"]["emails"] = qr_email
    if cons:  # audit 2026-10: flags and suggestions describe the final (merged + post-fixed) values; the first pass's untouched adjustments are undone so they don't stack
        conf = f.setdefault("confidence", {})
        for k, x in post.items():
            if k in pre and conf.get(k) == x:
                conf[k] = pre[k]
        consistency.apply(f)
        plausibility.apply(f)
    mark_read_changes(f, r["text"], qr_fields=qr_fields)
    # v0.4.15: fields the card does not back up are not "sure" (values untouched)
    if os.getenv("SURE_CHECK", "1") == "1":
        surecheck.apply(f, r["text"], skip=qr_fields)
    if os.getenv("READ_CHECK", "1") == "1":  # the two readers (or the two passes) do not agree (values untouched)
        from . import readcheck

        readcheck.apply(
            f,
            (lines0, crop_lines),
            cropped,
            skip=qr_fields | set(f.get("vlm_fields") or {}),
            clipped=photo.get("note") == "clipped",
        )
    # Fields where the AI read something else. Compared last: the clean-up can rewrite a value after the merge, and the checks
    # above raise a field again when the rewritten values fit each other. A QR code's values are exact.
    if f["sources"].get("vlm"):
        merge.mark_disputed(f, v, skip=qr_fields)
    if f.get("email_evidence"):
        email_evidence.mark_for_review(f)
    try:
        from . import boxes

        f["boxes"] = boxes.locate(f, lines0)  # v0.4 tap-to-zoom (display only)
    except Exception:
        f["boxes"] = {}
    if photo:
        f["photo"] = photo
    if review:
        # Only requested from Review. Keep proposals out of stored fields, exports and the original scan.
        from . import review_suggestions

        options = review_suggestions.suggest(f, lines0 or [], skip=qr_fields)
        if photo.get("turn"):
            # The original shown on screen hasn't been turned a second time.
            for option in options:
                option["box"] = None
        return {"suggestions": options}
    return {"engine": r["engine"], "text": r["text"], "fields": f}
