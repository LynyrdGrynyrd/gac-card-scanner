"""Round 7: ONE source of 'existing MC Trade contacts' for the review box, the Excel export (Profile IDs) and the in-app dry run.

A REAL list exists only when an admin uploaded GAC's MC Trade contacts export (Admin > Settings, .xlsx or .csv) into
data/mctrade_contacts.<ext>, or MCTRADE_CRM_EXPORT points at one. Without it the scanner falls back to SAMPLE data
(data/existing_contacts.csv, 5 fake rows from the test fixtures): it may show 'possible existing member' hints, labelled
SAMPLE, but it NEVER assigns a Profile ID from it (mctrade-r4 R4-2: sample IDs would overwrite real profiles)."""

import os, csv, io, time, zipfile, importlib.util, contextlib, threading

ROOT = os.path.join(os.path.dirname(__file__), "..")
from . import paths

DATA = paths.DATA  # user data (uploaded contacts export); GAC_DATA_DIR in desktop builds
SAMPLE = os.path.join(ROOT, "data", "existing_contacts.csv")  # bundled fake sample
DRYRUN = os.path.join(ROOT, "mctrade-dryrun", "dryrun.py")
_cache = {"key": None, "rows": None, "bad": None}
_lock = threading.Lock()


def uploaded_path():
    env = os.environ.get("MCTRADE_CRM_EXPORT")
    if env and os.path.isfile(env):
        return env
    for ext in ("xlsx", "csv"):
        p = os.path.join(DATA, f"mctrade_contacts.{ext}")
        if os.path.isfile(p):
            return p
    return None


def _dryrun():
    spec = importlib.util.spec_from_file_location("gac_dryrun_crm", DRYRUN)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def parse(path):
    """-> (rows in mctrade_sync.match format, is_sample, n_people). Raises ValueError with a plain-language reason."""
    dr = _dryrun()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            people, orgs, pick, is_sample = dr.read_crm(path)
    except SystemExit:  # manager-r8 L-r8-4: no temp path, no developer advice
        raise ValueError(HEADER_MSG) from None
    if not dr_has_first(path, dr):
        raise ValueError(HEADER_MSG)
    orgname = {g["profile_id"]: g["org_name"] or g["report_name"] for g in orgs}
    rows = []
    for g in people:
        if not g["profile_id"]:
            continue
        rows.append(
            ({"inactive": True} if dr.truthy(g["inactive"]) else {})
            | {
                "profile_id": str(g["profile_id"]).strip(),
                "first_name": g["first_name"],
                "last_name": g["last_name"],
                "organization": g["related_name"] or orgname.get(g["related_id"], "") or g["org_name"],
                "email": (g["email"] or "").strip(),
                "phone": g["work_phone"] or g["cell_phone"],
            }
        )
    return rows, is_sample, len(people)


HEADER_MSG = (
    "This doesn't look like an MC Trade contacts export: it needs Profile ID, First Name, Last Name and Email columns "
    "in the first row. Export the contacts again from MC Trade with those columns and upload that file."
)


def dr_has_first(path, dr):
    """Header plausibility (round 8): Profile ID, First Name, Last Name and Email columns must all be there."""
    try:
        if path.lower().endswith(".xlsx"):
            from openpyxl import load_workbook

            wb = load_workbook(path, read_only=True)
            try:
                hdr = [str(h or "") for h in next(wb.worksheets[-1].iter_rows(max_row=1, values_only=True), ())]
            finally:
                wb.close()  # audit 2026-10: else Windows can't delete or replace the file afterwards
        else:
            with open(path, newline="", encoding="utf-8-sig") as fh:
                hdr = next(csv.reader(fh), [])
    except Exception:
        return False
    low = {h.strip().lower() for h in hdr}
    return all(any(a.lower() in low for a in dr.ALIASES[k]) for k in ("profile_id", "first_name", "last_name", "email"))


# The five made-up people of the shipped data/existing_contacts.csv: email -> Profile ID. Written down here, not read from
# that file: the guides once said to replace it with the real export, and then every real contact counted as sample data,
# so the upload in Admin was refused or kept nobody (audit 2026-12).
SAMPLE_PEOPLE = {
    "mdelgado@summitvalleybank.com": "1001",
    "jokafor@cftire.com": "1002",
    "linda@akronriverfront.com": "1003",
    "rhughes@hugheslaw.com": "1004",
    "sarah.whitman@plcg.net": "1005",
}


def _email(r):
    return (r.get("email") or "").strip().lower()


def looks_like_sample(rows):
    """manager-r8 H-r8-1, round 9 (manager-r9 M-r9-1, mctrade-r6 F2): the app's own SAMPLE file (or a copy / re-save
    of it) must never count as GAC's real export, but one ID or one email in common must not refuse a real file.
    True when 3+ rows carry a sample (Profile ID, email) pair together."""
    return sum(SAMPLE_PEOPLE.get(_email(r)) == str(r.get("profile_id", "")).strip() for r in rows) >= 3


def skip_sample_rows(rows):
    """Round 9: rows that carry one of the SAMPLE people's emails are skipped one by one (never matched or given a
    Profile ID); the rest of the file is used. -> (kept_rows, skipped_count)."""
    kept = [r for r in rows if _email(r) not in SAMPLE_PEOPLE]
    return kept, len(rows) - len(kept)


def secure_delete(p):
    """Overwrite the file with zeros, flush it to disk, then delete it (manager-r8 M-r8-3: no .bak copy of member data).
    On SSDs/copy-on-write file systems an overwrite can't be guaranteed to reach the old blocks; full-disk encryption covers that."""
    if not os.path.isfile(p):
        return False
    try:
        left = os.path.getsize(p)
        with open(p, "r+b") as fh:
            while left > 0:
                k = min(left, 1 << 20)
                fh.write(b"\0" * k)
                left -= k
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        pass
    os.remove(p)
    return True


RETRY = 3  # seconds until a list that could not be read is tried again (the queue asks once per card)
UNREADABLE = (
    "The MC Trade contacts file can't be read right now, so the scanner can't see who is already in MC Trade. No MC Trade "
    "file is made until then. Close the file if it is open in another program and try again in a moment. If that doesn't "
    "help, an admin can upload it again (Admin > Settings)."
)


def _read():
    """-> (rows or None, a list is there but could not be read). A failed read is not kept as the answer: the file may only
    be open in Excel or in a virus scanner for a moment, and for the rest of the day everybody would count as new."""
    p = uploaded_path()
    if not p:
        return None, False
    try:
        key = (p, os.path.getmtime(p))
    except OSError:
        return None, True
    with _lock:
        if _cache["key"] != key:
            if _cache["bad"] and _cache["bad"][0] == key and time.monotonic() < _cache["bad"][1]:
                return None, True
            try:
                rows, is_sample, _ = parse(p)
            except Exception as e:
                print("the MC Trade contacts file can't be read:", type(e).__name__, flush=True)
                _cache.update(key=None, rows=None, bad=(key, time.monotonic() + RETRY))
                return None, True
            is_sample = is_sample or looks_like_sample(rows)
            _cache.update(key=key, bad=None, rows=None if is_sample else skip_sample_rows(rows)[0])
        return _cache["rows"], False


def real():
    """Rows of the REAL MC Trade export, or None when none was uploaded (or the uploaded file is the SAMPLE file), or when it
    can't be read right now: see real_checked()."""
    return _read()[0]


def real_checked():
    """-> (rows as real(), True when there is a list that can't be read): both from one read, so that a list that becomes free
    in between is not taken for no list."""
    r = real()
    return (r, False) if r is not None else _read()


_hints = {"key": None, "rows": []}


def sample_rows():
    """The practice contacts in data/existing_contacts.csv, read again only when the file changes. Whatever somebody put
    there instead stays a hint and never gives a Profile ID (info() says so); a file that can't be read gives no hints."""
    try:
        key = (SAMPLE, os.path.getmtime(SAMPLE))
    except OSError:
        return []  # round 10: a fresh install without the sample file still works
    with _lock:
        if _hints["key"] != key:
            try:
                rows = parse(SAMPLE)[0]
            except Exception:
                rows = []
            _hints.update(key=key, rows=rows)
        return _hints["rows"]


def rows_for_hints():
    """-> (rows, is_sample). The review box may hint from SAMPLE data (labelled so); IDs never come from it."""
    r, bad = real_checked()
    if bad:
        return [], False  # no hints: the practice contacts are nobody's
    return (r, False) if r is not None else (sample_rows(), True)


def loader_path():
    return os.path.join(DATA, "mctrade_contacts.loader.json")


def write_loader(user):
    import json

    with open(os.open(loader_path(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as fh:
        json.dump(
            {"by": f"{user.get('display') or user.get('username')} ({user.get('username')})", "at": time.time()}, fh
        )


def loader():
    import json

    try:
        d = json.load(open(loader_path(), encoding="utf-8"))
    except Exception:
        return ""
    at = d.get("at") or 0
    days = int(max(0, time.time() - at) // 86400)
    age = f"{days} day{'s' if days != 1 else ''} ago" if days else "today"
    return f"loaded by {d.get('by')} on {time.strftime('%b %d, %Y %H:%M', time.localtime(at))}, {age}"


def info():
    p = uploaded_path()
    r, bad = real_checked()
    ld = loader() if r is not None else ""
    if bad:
        source = UNREADABLE.rstrip(".")
    elif r is None and sample_rows() and not looks_like_sample(sample_rows()):
        source = (
            f"data/existing_contacts.csv ({len(sample_rows())} people): used for hints only, no Profile IDs. "
            "Upload the contacts export in Admin > Settings instead"
        )
    elif r is None:
        source = "Test data (5 fake contacts): no real MC Trade contacts file, so no Profile IDs"
    elif ld:
        source = f"GAC's MC Trade contacts export ({os.path.basename(p)}, {len(r)} people, {ld})"
    else:
        source = f"GAC's MC Trade contacts export ({os.path.basename(p)}, {len(r)} people)"
    return {
        "real": r is not None,
        "unreadable": bad,
        "file": os.path.basename(p) if p else "",
        "people": len(r) if r is not None else 0,
        "loaded": ld,
        "source": source,
    }


# ---------------------------------------------------------------- upload safety (template + contacts)
MAX_UPLOAD = 5 * 1024 * 1024
MAX_UNZIPPED = 40 * 1024 * 1024  # all xlsx parts together
MAX_PART = 15 * 1024 * 1024  # any one part (sharedStrings.xml, sheet1.xml ...)
MAX_RATIO = 100  # uncompressed / compressed per part (a zip bomb is ~1000x)


def check_xlsx(data):
    """Raise ValueError if the .xlsx is not a plain zip under the size/ratio caps (mctrade-r4 R4-3). Also refuses macros."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise ValueError("That isn't an Excel (.xlsx) file.")
    total = 0
    for i in z.infolist():
        total += i.file_size
        if i.file_size > MAX_PART or (
            i.compress_size and i.file_size > 1024 * 1024 and i.file_size / i.compress_size > MAX_RATIO
        ):
            raise ValueError("The file unpacks to far more data than a normal Excel file (possible zip bomb): refused.")
        if i.filename.lower().endswith("vbaproject.bin"):
            raise ValueError("The file contains macros (VBA): save it as a plain .xlsx first.")
    if total > MAX_UNZIPPED:
        raise ValueError(
            "The file unpacks to more than 40 MB: refused (a template or contacts export is much smaller)."
        )
    if "xl/workbook.xml" not in z.namelist():
        raise ValueError("That isn't an Excel (.xlsx) file.")
