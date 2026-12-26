"""The back of a card: an optional second photo that fills gaps. Split out of app/ui.py (2026-12)."""

import os, re, json, time, uuid
from fastapi import HTTPException, UploadFile, File, Form, Request
from fastapi.responses import JSONResponse
from . import store, mctrade_sync
from . import ui as U


# ---------------------------------------------------------------- back of the card (optional second photo)
@U.router.post("/api/cards/{cid}/back")
async def add_back(
    cid: U.CardId, request: Request, image: UploadFile = File(...), confirm_other_person: str = Form("")
):
    from starlette.concurrency import run_in_threadpool
    from . import formats

    if not await run_in_threadpool(store.get, cid):
        raise HTTPException(404, "Card not found")
    if (await run_in_threadpool(U.meta, cid)).get("archived"):
        return U._archived_409(cid)
    data = await image.read()
    if not data or len(data) > U.MAX_BYTES:
        return JSONResponse({"error": "File is empty or larger than 25 MB."}, 422)

    try:
        data = await run_in_threadpool(formats.normalize_photo, data)
    except formats.FormatError as e:
        return JSONResponse({"error": str(e)}, 422)
    problem = await run_in_threadpool(U._check_image, data)
    if problem:
        return JSONResponse({"error": problem}, 422)
    r = await run_in_threadpool(
        U.attach_back,
        cid,
        data,
        (".jpg" if formats.is_jpeg(data) else os.path.splitext(image.filename or "")[1].lower()),
        request.state.user["initials"],
        bool(confirm_other_person),
        request.state.user,
    )
    if isinstance(r, tuple):
        return JSONResponse(*r)
    return r


def attach_back(cid, data, ext, initials, confirm_other_person=False, user=None):
    """Reads a back-of-card photo and fills gaps on card cid. Returns a dict, or (error_body, status) on refusal."""
    from . import formats

    c = store.get(cid)
    if not c:
        return U.BACK_GONE
    # round 15 (reviewer r14): pause the AI double-check queue while this OCR runs
    U.BACK_BUSY.set()
    try:
        r = U.scan_limited(data, None, False)
    finally:
        U.BACK_BUSY.clear()
    f0, b0 = c["fields"], r["fields"]
    if not confirm_other_person and U._other_person(f0, b0):
        who_b = f"{b0.get('first_name', '')} {b0.get('last_name', '')}".strip() or b0.get("company") or "someone else"
        return (
            {
                "error": f"This back photo looks like a different person's card ({who_b}), not "
                f"{(f0.get('first_name', '') + ' ' + f0.get('last_name', '')).strip() or 'this card'}. Nothing was added. "
                "Scan it as its own card, or confirm that it really is the back of this card.",
                "need": "confirm_other_person",
                "back_name": who_b,
            },
            409,
        )
    if not store.get(cid):  # deleted permanently while its back was being read: the photo isn't written at all
        return U.BACK_GONE
    if turn := (b0.get("photo") or {}).get("turn"):  # saved upright, like the front (ingest)
        data, ext = formats.turned(data, turn), ".jpg"
    name = uuid.uuid4().hex + "_back" + (ext if ext in (".jpg", ".jpeg", ".png", ".webp") else ".jpg")
    with open(os.path.join(U.UP, name), "wb") as fh:
        fh.write(data)
    # audit 2026-10: a replaced back photo is no longer deleted here (Undo restores the old one and needs the file); it is
    # unreferenced from now on, so the retention clean-up removes it with its thumbnails as an orphan
    try:
        with U.WRITE_LOCK, store.tx():
            if store.get(cid):
                return U._attach_back_write(cid, c, r, name, initials, user)
        U.remove_photo(name)  # deleted in the last moment
        return U.BACK_GONE
    except BaseException:
        U.remove_photo(name)
        raise


BACK_GONE = ({"error": "This card was deleted in the meantime. The photo was not kept."}, 404)


from . import parser as _P

SITE_TLDS = _P.KNOWN_TLDS | set(
    "com net org edu gov mil us io co info biz ca uk de fr it es nl be ch at au nz jp cn in br mx ie se no dk fi pl pt "
    "app dev ai tv me health law pro global group tech online site store shop church school example".split()
)  # audit 2026-10: one list with the parser


def plausible_site(w, emails=()):
    """Round 10 (skeptic R9-4): a website read from the back of a card is only filled in when its domain matches an email
    domain on the card, or it is a normal-looking domain with a known ending (OCR junk like 'wvw.c0m.xq' is dropped)."""
    d = U._site_domain(str(w or "").strip()).split(":")[0]
    if re.search(r"[^\x00-\x7f]", d):  # v0.4.7 #9: an IDN website ('www.müller.de') is checked as its punycode form
        try:
            d = d.encode("idna").decode("ascii")
        except (UnicodeError, ValueError):
            return False
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d):
        return False
    root = ".".join(d.split(".")[-2:])
    if U._mail_on(root, emails):
        return True
    parts = d.split(".")
    name = parts[-2]
    return (
        parts[-1] in U.SITE_TLDS
        and len(name) >= 2
        and not name.isdigit()
        and not name.startswith("-")
        and not name.endswith("-")
    )


def site_matches_email(w, emails):
    root = ".".join(U._site_domain(str(w or "").strip()).split(".")[-2:])
    return bool(root) and U._mail_on(root, emails)


def _mail_on(root, emails):
    """An email whose domain is root or one of its subdomains."""
    doms = (str(e).lower().rsplit("@", 1)[-1] for e in emails if "@" in str(e))
    return any(ed == root or ed.endswith("." + root) for ed in doms)


def _attach_back_write(cid, c0, r, name, initials, user):
    """Skeptic R8-2: the slow OCR runs outside the lock; the gap-fill is applied to the card AS IT IS NOW (a save made
    meanwhile is kept), unsafe OCR values are dropped, and an approved card is re-checked / flagged for re-export."""
    from . import pipeline

    c = store.get(cid)
    f = c["fields"]
    b = dict(r["fields"])
    filled = {}
    src = U.sources(cid)
    low_, back_ = U.low_fields(b), dict.fromkeys(U.QR_KEYS + ("credentials", "other_address"), "back")
    held = {}
    # round 11 (skeptic R10-1): only emails that are literally printed on the back are added (the parser can guess one
    # from a name + website line, e.g. st@strandline-analytics.net); a guessed one is reported, not saved
    txt_ = re.sub(r"\s+", "", (r.get("text") or "").lower())
    if b.get("emails"):
        lit = [e for e in b["emails"] if re.sub(r"\s+", "", str(e).lower()) in txt_]
        if len(lit) != len(b["emails"]):
            held["emails"] = [e for e in b["emails"] if e not in lit]
        b["emails"] = lit
    # round 11 (skeptic R10-4): a website from the back is filled only when it matches an email domain on the card; with
    # no email at all, a normal-looking domain printed on the back is used. Anything else is reported, not saved.
    if b.get("website") and not f.get("website"):
        em_ = list(f.get("emails") or []) + list(b.get("emails") or [])
        w_ = b["website"]
        has_mail = any("@" in str(e) for e in em_)
        dom_ok = U.plausible_site(w_, em_) and (not has_mail or U.site_matches_email(w_, em_))
        printed = re.sub(r"^(https?://)?(www\.)?", "", str(w_).lower()).split("/")[0] in txt_
        if not (dom_ok and printed):
            held["website"] = w_
            b.pop("website")
    for k in U.QR_KEYS + ("credentials", "other_address"):
        if (
            b.get(k)
            and not f.get(k)
            and not str(src.get(k, "")).startswith("edited")
            and not U.payload_problems({k: b[k]})
        ):
            if k == "website" and not U.plausible_site(b[k], list(f.get("emails") or []) + list(b.get("emails") or [])):
                continue  # skeptic R9-4
            f[k] = b[k]
            filled[k] = b[k]
            U._carry_check(f, src, b, back_, low_, k)
    for k in ("emails", "phones"):
        if f.get(k) and b.get(k):
            have = {json.dumps(x, sort_keys=True) for x in f[k]}
            add = [
                x
                for x in b[k]
                if json.dumps(x, sort_keys=True) not in have
                and (k != "phones" or U._digits(x["number"]) not in {U._digits(y["number"]) for y in f[k]})
            ]
            add = [x for x in add if not U.payload_problems({k: [x]})]
            if add:
                f[k] = f[k] + add
                filled[k] = add
                src[k] = src.get(k) or "back"
                U._carry_check(f, src, b, back_, low_, k, added=True)
    if filled and (f.get("photo") or {}).get("note") == "empty" and pipeline.read_enough(f):
        del f["photo"]["note"]  # only a logo on the front: the details are on the back, and they were read
    if user:
        U.snapshot([cid], user, f"Add back of card #{cid}")
    store.update(cid, fields=f)
    if filled and c["status"] == "approved":
        if cid in U.sent_ids():
            U.set_meta(cid, reexport=time.time())
            U.log(cid, initials, "reexport_needed", detail={"why": "back of card added after export"})
        U._recheck_approved(cid, f, initials, "back of card added after approval")
    with U.db() as x:
        x.execute(
            "UPDATE cards SET raw_text=? WHERE id=?",
            ((c.get("raw_text") or "") + "\n\n--- back of card ---\n" + r["text"], cid),
        )
    # the file names (random numbers): a photo that is replaced or undone belongs to no card any more, and a delete on
    # request has to find it all the same. `replaced`: it may be from before 2026-12, when no name was written down
    files = {k: v for k, v in (("file", name), ("replaced", U.meta(cid).get("back_image"))) if v}
    U.set_meta(cid, back_image=name, field_sources=json.dumps(src))
    U.log(cid, initials, "back_added", detail={"filled": list(filled)} | ({"not_added": held} if held else {}) | files)
    U._seal()
    return {"filled": list(filled), "not_added": held, "card": U.card(cid, user)}


def _other_person(f, b):
    """The back names a different person (both sides have a last name and they differ), or a different company with
    no name in common. A plain back (logo, services list) never counts as another person."""
    fl, bl = mctrade_sync.name_key(f.get("last_name")), mctrade_sync.name_key(b.get("last_name"))
    ff, bf = mctrade_sync.name_key(f.get("first_name")), mctrade_sync.name_key(b.get("first_name"))
    if bl and fl and bl != fl:
        return True
    if bf and ff and bl and bf != ff and bf[:1] != ff[:1]:
        return True
    return False
