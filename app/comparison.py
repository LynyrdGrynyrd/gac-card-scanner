"""Review one front against other readings. Nothing here writes the card or keeps a photo."""

import hashlib
import io
import os

from fastapi import HTTPException
from PIL import Image, ImageOps

from . import formats, mctrade_sync, qr, reader, store

SINGLE = ("first_name", "last_name", "company", "title", "department", "website", "address")
FIELDS = (*SINGLE, "emails", "phones")


def _same_person(left, right):
    # Offices often share a switchboard, website and even a generic mailbox.
    # Never match on the employer or on two other photos agreeing with *each other*.
    parts = []
    for k in ("first_name", "last_name"):
        a, b = (mctrade_sync.name_key(f.get(k)) for f in (left, right))
        if a and b and a != b:
            return False
        parts.append(bool(a and a == b))
    if all(parts):
        return True
    emails = [{s.casefold() for s in f.get("emails") or [] if "@" in s} for f in (left, right)]
    return any(parts) and bool(emails[0] & emails[1])


def _key(k, value):
    if k == "phones":
        return value["type"], qr._key(k, value)
    if k == "website":
        # A path can be case-sensitive. Don't discard punctuation or the path.
        return value.strip()
    return " ".join(value.casefold().split())


def _values(fields, k):
    if k in SINGLE:
        return [fields[k]] if fields.get(k) else []
    return fields.get(k) or []


def compare(front, scans, skip):
    """Return the actual differing readings, with their origins. Empty readings never vote."""
    if any(not _same_person(front, f) for f in scans):
        raise HTTPException(409, "Could not match every photo to this person. Use another full view of the same front.")
    suggestions = []
    agreed = []
    for k in FIELDS:
        if k in skip:
            continue
        before, *others = [_values(f, k) for f in [front, *scans]]
        # A one-click choice must never discard another phone or address from a list.
        if any(len(v) > 1 for v in [before, *others]):
            continue
        variants = {}
        for i, values in enumerate(others, 2):
            if not values:
                continue
            v = values[0]
            key = _key(k, v)
            if before and _key(k, before[0]) == key:
                agreed.append(k)
                continue
            group = variants.setdefault(key, {"field": k, "value": v, "photos": []})
            group["photos"].append(i)
            scan = scans[i - 2]
            box_key = {"first_name": "name", "last_name": "name", "emails": "emails.0", "phones": "phones.0"}.get(k, k)
            # The browser has the original file, not the OCR reader's rotated copy.
            box = (scan.get("boxes") or {}).get(box_key)
            if box and not (scan.get("photo") or {}).get("turn"):
                group.setdefault("crops", []).append({"photo": i, "box": box})
        suggestions.extend(variants.values())
    return {"suggestions": suggestions, "agreed": sorted(set(agreed))}


def _pixels(data):
    # Metadata or an alternate filename does not make a second independent reading.
    with Image.open(io.BytesIO(data)) as im:
        im.thumbnail((256, 256))
        return hashlib.sha256(ImageOps.exif_transpose(im).convert("RGB").tobytes()).digest()


def _current(cid, version, user):
    from . import ui

    c = store.get(cid)
    if not c or not ui.can_see(user, cid):
        raise HTTPException(404, "Card not found")
    meta = ui.meta(cid)
    if meta.get("archived") or c["status"] != "pending" or ui.card_version(c) != version:
        raise HTTPException(409, "The card changed or is no longer pending. Reopen it before comparing.")
    if meta.get("image_deleted") or not c.get("image"):
        raise HTTPException(409, "The original photo is no longer available.")
    return c


def _photo(image):
    from . import ui

    data = image.file.read(ui.MAX_BYTES + 1)
    if not data or len(data) > ui.MAX_BYTES:
        raise HTTPException(422, "Choose a photo up to 25 MB.")
    try:
        data = formats.normalize_photo(data)
    except formats.FormatError as exc:
        raise HTTPException(422, str(exc)) from exc
    if problem := ui._check_image(data):
        raise HTTPException(422, problem)
    return data


def review(cid, version, user, mode, images):
    from . import ui

    c = _current(cid, version, user)
    if mode not in ("photos", "alternatives", "jpn", "kor"):
        raise HTTPException(422, "Choose a reading method.")
    if (mode == "photos" and not 1 <= len(images) <= 2) or (mode != "photos" and images):
        raise HTTPException(422, "Choose one or two more photos for a comparison.")
    if mode in ("jpn", "kor"):
        from . import multilingual

        if mode not in multilingual.languages():
            raise HTTPException(422, "This language pack is unavailable on this scanner.")
    path = os.path.join(ui.UP, os.path.basename(c["image"]))
    try:
        with open(path, "rb") as fh:
            original = fh.read()
    except OSError as exc:
        raise HTTPException(409, "The original photo is no longer available.") from exc
    skip = {k for k, source in ui.sources(cid).items() if source == "qr"}
    try:
        if mode == "photos":
            seen = {_pixels(original)}
            scans = []
            for image in images:
                with ui.SCAN_SEM:
                    data = _photo(image)
                    fingerprint = _pixels(data)
                if fingerprint in seen:
                    raise HTTPException(422, "Choose different photos. This view is already included.")
                seen.add(fingerprint)
                scans.append(ui.scan_limited(data, None, False)["fields"])
            result = compare(c["fields"], scans, skip)
        else:
            with ui.SCAN_SEM:
                result = reader.run_review(original, mode)
            result["suggestions"] = [
                s
                for s in result["suggestions"]
                if s["field"] not in skip and len(_values(c["fields"], s["field"])) <= 1
            ]
    except HTTPException:
        raise
    except (OSError, ValueError, RuntimeError, reader.ReaderError) as exc:
        raise HTTPException(422, "Could not read this photo. Try a sharper view of the entire front.") from exc
    # OCR runs outside the database lock. Retention, another reviewer or a batch
    # move may have made these readings invalid or inaccessible in the meantime.
    latest = _current(cid, version, user)
    if latest.get("image") != c["image"] or not os.path.isfile(path):
        raise HTTPException(409, "The original photo changed. Reopen the card.")
    return result | {"version": version}
