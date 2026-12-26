"""The guides staff and the pilot use say what the app does: pictures and files exist, the times and names in the text are
the ones in the code, and the licence notices name everything that ships."""

import os, re, time
import pytest
from app import auth, mctrade_export as mx, phone, ui

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
STAFF = ("DATA-TEAM-GUIDE.md", "QUICKSTART.md", "app/static/ui/help.html", "app/static/ui/help-admin.html")
GUIDES = STAFF + (
    "app/static/ui/privacy.html",
    "docs/GO-LIVE-CHECKLIST.md",
    "docs/PHONE-MODE.md",
    "docs/SIGNING.md",
    "THIRD-PARTY-NOTICES.md",
    "HANDOFF.md",
    "mctrade-dryrun/README.md",
    "mctrade-dryrun/DAY-ONE-CHECKLIST.md",
    "mctrade-dryrun/DOCS-NOTES.md",
    "mctrade-dryrun/COLUMNS.md",
)


def read(p):
    with open(os.path.join(ROOT, *p.split("/")), encoding="utf-8") as fh:
        return fh.read()


def flat(p):  # one line, without bold marks and tags, so a sentence is found however it is wrapped
    return " ".join(re.sub(r"<[^>]+>|\*\*|`", "", read(p)).split())


@pytest.mark.parametrize("p", [g for g in GUIDES if g.endswith(".md")])
def test_pictures_and_linked_files_exist(p):
    here = os.path.dirname(os.path.join(ROOT, *p.split("/")))
    for target in re.findall(r"\]\(([^)\s]+)\)", read(p)):
        if not re.match(r"https?:|mailto:|#", target):
            # SIGNING.md holds text for the README, whose links start at the top folder
            assert any(os.path.exists(os.path.join(d, *target.split("#")[0].split("/"))) for d in (here, ROOT)), target


@pytest.mark.parametrize("p", GUIDES)
def test_no_pointers_to_files_outside_the_repository(p):
    text = read(p)
    assert "/workspace/" not in text
    for gone in ("docs-snapshots/", "qa/mctrade-r1.md", "qa/reset_demo.sh", "qa/e2e_", "qa/unit_tests.py"):
        assert gone not in text, gone


def test_the_demo_commands_use_a_folder_of_their_own():
    """The demo wipes its data folder at start. The command to copy named none, so it wiped the normal one."""
    commands = [l for l in read("docs/DEVELOPING.md").splitlines() if "GAC_DEMO=1" in l and "uvicorn" in l]
    assert len(commands) == 2 and all("GAC_DATA_DIR=" in l for l in commands), commands


def test_undo_time():
    assert ui.UNDO_WINDOW == 2 * 3600 or "GAC_UNDO_MINUTES" in os.environ
    for p in ("DATA-TEAM-GUIDE.md", *STAFF[2:], "docs/GO-LIVE-CHECKLIST.md"):
        assert re.search(r"(up to|for) 2 hours", flat(p)), p
    assert "undo your own changes for up to 2 hours" in flat("app/static/ui/privacy.html")
    for p in GUIDES:
        assert not re.search(r"undo[^.]{0,60}24 ?h", flat(p), re.I), p


def test_undo_copies_go_whatever_the_switch_for_automatic_deletion_says(env):
    def copies_left(switch):
        with ui.db() as c:
            i = c.execute(
                "INSERT INTO actions(ts,username,label,snapshot) VALUES(?,?,?,?)",
                (time.time() - 3 * 86400, "GU", "t", "[1]"),
            ).lastrowid
        auth.set_setting("retention_enabled", switch)
        ui.purge()
        return ui.db().execute("SELECT snapshot FROM actions WHERE id=?", (i,)).fetchone()[0]

    try:
        assert copies_left("0") == "[]" and copies_left("1") == "[]"
    finally:
        auth.set_setting("retention_enabled", auth.DEFAULTS["retention_enabled"])
    text = flat("app/static/ui/privacy.html")
    assert "switch automatic deletion off; then the photos and the copies of exported files stay" in text


def test_the_privacy_texts_say_what_backups_photos_and_reviewers_do(env):
    from app import backup, privacy

    assert backup.KEEP_S == privacy.DRAFT_KEEP_S == 30 * 86400
    for p in ("PRIVACY-NOTE.md", "app/static/ui/privacy.html"):
        text = flat(p)
        assert "Nothing else" not in text and "every card in the review queue" not in text, p
        assert "only the cards in their own batches" in text, p
        assert re.search(r"[Pp]hoto of a card that is still pending (is kept|stays)", text), p
        assert "one full backup every night" in text.lower() and "newest one with cards" in text, p
        for kept in ("text the scanner read", "notes", "unsaved", "network address", "file name"):
            assert kept in text, (p, kept)
    assert "older backups" in flat("app/static/ui/help-admin.html")


def test_the_privacy_texts_name_everything_that_goes_online():
    """The page in the app said that nothing leaves the computer, and named neither the update check, which is on unless an
    admin turns it off, nor the download of the AI helper."""
    from app import ai_helper

    assert auth.DEFAULTS["update_check_enabled"] == "1"
    assert "https://github.com/" in ai_helper._GH and "https://huggingface.co/" in ai_helper._HF
    assert "Check for new versions once a day" in read("app/static/ui/index.html")
    for p in ("PRIVACY-NOTE.md", "app/static/ui/privacy.html"):
        text = flat(p)
        assert "When it starts and once a day, the scanner asks GitHub whether there is a newer version" in text, p
        assert "Admin → Settings → Advanced → Check for new versions once a day" in text, p
        assert re.search(r"Download AI helper.{0,60}GitHub and Hugging Face", text), p
        assert "sends any card data" in text, p


def test_the_privacy_note_does_not_call_phone_scanning_https():
    """The phone page is plain http on the office Wi-Fi (app/phone.py); the note called it 'the phone-access (HTTPS) mode'."""
    text = flat("PRIVACY-NOTE.md")
    assert "HTTPS" not in text and "Scan with phone" in text and "not encrypted" in text


def test_the_ai_model_may_be_used_by_the_chamber():
    """start-ai-checker.command still offered Qwen2.5-VL-3B, whose licence forbids commercial use, and three texts named it.
    The two start files use the model the app downloads (Apache-2.0)."""
    from app import ai_helper

    for p in ("start-ai-checker.command", "start-ai-checker.bat", "HANDOFF.md"):
        assert ai_helper.MODEL[0] in read(p) and ai_helper.MMPROJ[0] in read(p), p
    for p in ("start-ai-checker.command", "start-ai-checker.bat", "HANDOFF.md", "THIRD-PARTY-NOTICES.md"):
        assert not re.search(r"qwen ?2\.?5|GAC_VLM", read(p), re.I), p


def test_sign_out_phone_and_ai_times():
    guide = flat("DATA-TEAM-GUIDE.md")
    assert auth.idle_minutes() == 30 and "30 minutes" in guide and "12 hours" not in guide
    assert phone.TTL == 15 * 60 and "15 minutes" in guide and "15 minutes" in flat("docs/PHONE-MODE.md")
    assert ui.AI_MAX_WAIT == 4 * 3600 and "4 hours" in guide


def test_export_file_names_in_the_guides():
    new = ui._fname("MCTrade", "approved", "xlsx")
    upd = ui.comp_name(new, "-UPDATES.xlsx")
    assert new.startswith("IMPORT-ME_") and upd.startswith("IMPORT-ME-UPDATES_")
    for p in ("DATA-TEAM-GUIDE.md", "app/static/ui/help-admin.html", "mctrade-dryrun/DAY-ONE-CHECKLIST.md"):
        text = read(p)
        assert "IMPORT-ME_" in text and "IMPORT-ME-UPDATES_" in text, p
        assert not re.search(r"(?<![-_A-Za-z])GAC-MCTrade-", text), (
            f"{p}: old file name"
        )  # it starts with IMPORT-ME_ now


def test_the_group_code_is_created_before_the_first_import():
    """MC Trade refuses a file with a code it doesn't know, and the scanner puts this one on every row."""
    for p in ("docs/GO-LIVE-CHECKLIST.md", "mctrade-dryrun/DAY-ONE-CHECKLIST.md"):
        text = read(p)
        assert auth.DEFAULTS["mctrade_affcode"] in text and "Manage Codes" in text, p
    text = read("docs/GO-LIVE-CHECKLIST.md")
    assert text.index("Manage Codes") < text.index("2-row test import")


def _decision(action, updates_on, look):
    return mx.classify({}, action, {}, True, updates_on, lambda c: look)[0]


def test_updates_are_switched_on_only_to_make_the_test_file():
    """With the switch off no update row exists, so 'off until an update was tested' can't be done as it stands."""
    member = {"email": ["70001"], "strong": ["70001"], "sure": "70001", "seen": ["70001"]}
    assert auth.DEFAULTS["mctrade_updates_enabled"] == "0"
    assert _decision("update_existing", False, member) == mx.REVIEW
    assert _decision("update_existing", True, member) == mx.UPDATE
    for p in ("docs/GO-LIVE-CHECKLIST.md", "mctrade-dryrun/DAY-ONE-CHECKLIST.md", "app/static/ui/help-admin.html"):
        assert re.search(r"switch (it )?on\b.{0,220}\boff again\b.{0,20}\bleave it off until\b", flat(p), re.I), p


def test_the_import_test_never_deletes_a_member():
    """One of the two test rows updates a real member: only the new profile may be deleted afterwards."""
    text = flat("mctrade-dryrun/DAY-ONE-CHECKLIST.md")
    assert "delete those 2 test profiles" not in text and "never the member's" in text


def test_a_match_with_mc_trade_is_left_out_of_the_import_file():
    """Also when it was approved as new, and also when it is another person with the same name or a shared email, until a
    person who saw the contact says so."""
    for look in ({"email": ["70001"], "strong": ["70001"]}, {"name": ["70001"]}):
        assert _decision("create_new", False, look) == _decision("create_new", True, look) == mx.REVIEW
        assert _decision("create_new", False, look | {"seen": ["70001"]}) == mx.NEW
    assert "left out of the import file" in flat("DATA-TEAM-GUIDE.md") and "to decide" in flat("DATA-TEAM-GUIDE.md")


def test_the_archive_guides_cover_recovery_and_older_builds():
    """test_archive_undo covers immediate multi-batch Undo and later recovery by batch."""
    for p in ("DATA-TEAM-GUIDE.md", "docs/GO-LIVE-CHECKLIST.md"):
        text = flat(p)
        assert "Show archived → Bring back" in text and "two-batch" in text, p
        assert re.search(r"Archive all test data….{0,180}Undo.{0,100}older builds", text, re.I), p


def test_guides_tell_staff_to_skip_empty_workbooks():
    for p in STAFF:
        text = flat(p)
        assert "IMPORT-ME-UPDATES_" in text and "Skip" in text, p
        assert "names the ONE file" not in text and "Ready to import:" not in text, p


@pytest.mark.parametrize(
    "name, source, guide",
    [
        ("Move back to pending", "app/static/ui/views/review.js", "DATA-TEAM-GUIDE.md"),
        ("Somebody else: add as new", "app/static/ui/views/review.js", "DATA-TEAM-GUIDE.md"),
        ("Same person: update their MC Trade contact", "app/static/ui/views/review.js", "DATA-TEAM-GUIDE.md"),
        ("Same person: update their MC Trade contact", "app/static/ui/views/review.js", "docs/GO-LIVE-CHECKLIST.md"),
        ("Allow updating existing contacts", "app/static/ui/index.html", "docs/GO-LIVE-CHECKLIST.md"),
        ("Listening on this computer only", "start.bat", "docs/GO-LIVE-CHECKLIST.md"),
        ("Listening on this computer only", "start.command", "docs/GO-LIVE-CHECKLIST.md"),
        ("Start AI helper", "app/static/ui/index.html", "app/static/ui/help-admin.html"),
        ("Backups and passwords", "packaging/launcher.py", "app/static/ui/help-admin.html"),
        ("Put back…", "packaging/recovery.html", "app/static/ui/help-admin.html"),
        ("Reset password…", "packaging/recovery.html", "app/static/ui/help-admin.html"),
        ("Reset password…", "packaging/recovery.html", "DATA-TEAM-GUIDE.md"),
        ("Check for new versions once a day", "app/static/ui/index.html", "docs/GO-LIVE-CHECKLIST.md"),
        ("Upload template", "app/static/ui/index.html", "app/static/ui/help-admin.html"),
        ("Upload contacts file", "app/static/ui/index.html", "app/static/ui/help-admin.html"),
    ],
)
def test_the_guides_use_the_names_on_the_screen(name, source, guide):
    assert name in read(source) and name in flat(guide)


def test_phone_photos_get_their_own_batch():
    assert 'batch = "phone-" + secrets.token_hex(4)' in read("app/phone.py")  # a new one for every code
    assert "batch of their own" in flat("DATA-TEAM-GUIDE.md") and "batch of their own" in flat("docs/PHONE-MODE.md")
    assert ">Stop</button>" in read("app/static/ui/index.html") and "Stop phone scanning" not in read(
        "docs/PHONE-MODE.md"
    )


def test_a_field_without_a_mark_can_be_wrong():
    for p in STAFF[:3]:
        assert "about one field in six without a mark was wrong" in flat(p), p


@pytest.mark.parametrize(
    "page, pdf, said, gone",
    [
        (
            "help.html",
            "GAC-Card-Scanner-Reviewer-Guide.pdf",
            ("about one field in six without a mark was wrong", "for up to 2 hours", "Compare every field"),
            ("undoes your last change,", "Check each field"),
        ),
        (
            "help-admin.html",
            "GAC-Card-Scanner-Admin-Guide.pdf",
            (
                "Admin → Settings → AI check → Start AI helper",
                "MC Trade files → Upload template",
                "MC Trade files → Upload contacts file",
                "Create new organizations in MC Trade first",
                "Leave it off until that update has been checked in MC Trade",
                "Undo brings it back for up to 2 hours",
                "Put a backup back (Windows or Mac app)",
                "choose File → Backups and passwords, then Reset password…",
            ),
            ("AI helper → Start", "Turn on after one tested update import", "AI double-check"),
        ),
    ],
)
def test_the_printable_guides_say_what_the_help_pages_say(page, pdf, said, gone):
    """If this fails after a change to a help page: python scripts/build_help_pdf.py"""
    import pypdfium2

    with pypdfium2.PdfDocument(os.path.join(ROOT, "app", "static", "ui", pdf)) as d:
        printed = "".join("".join(p.get_textpage().get_text_range() for p in d).split())
    shown = "".join(flat("app/static/ui/" + page).split())
    for text in said:  # compared without spaces: the PDF breaks its lines elsewhere
        assert "".join(text.split()) in shown and "".join(text.split()) in printed, text
    for text in gone:
        assert "".join(text.split()) not in shown and "".join(text.split()) not in printed, text


def test_what_a_reason_can_not_override():
    """The guide: no email and no phone can be approved with a reason; a blank name or a broken value can't."""
    f = dict(first_name="Rae", last_name="Tester", company="Example Tools", title="", address="", website="", emails=[])
    f["phones"] = []
    assert ui.validate(f) and not ui.hard_errors(f)
    assert ui.hard_errors(f | {"first_name": ""})
    assert ui.hard_errors(f | {"emails": ["rae@example"]})
    assert ui.garbled_errors(f | {"website": "wvw.c0m.xq", "emails": ["rae@example.com"]})


def test_first_start_on_a_mac():
    """macOS 15 took away right-click > Open for apps Apple hasn't checked; Open Anyway works on every supported version."""
    for p in ("QUICKSTART.md", "packaging/macos/make_dmg.sh", ".github/workflows/release.yml"):
        text = read(p)
        assert "Open Anyway" in text and not re.search(r"right-click", text, re.I), p
    # the Intel app is made on macOS 15 and needs it (CHANGELOG, 0.4.14)
    assert "macos-15-intel" in read(".github/workflows/release.yml") and "Intel Macs need macOS 15" in read(
        "QUICKSTART.md"
    )


# ---- licence notices


def _norm(s):
    return re.sub(r"[-_.]+", "-", s).lower()


def test_the_notices_name_every_locked_package():
    locked = {_norm(m) for m in re.findall(r"^([A-Za-z0-9_.\-]+)==", read("requirements.lock.txt"), re.M)}
    assert len(locked) > 30
    cells = " ".join(
        _norm(ln.split("|")[1]) for ln in read("THIRD-PARTY-NOTICES.md").splitlines() if ln.startswith("|")
    )
    assert not {n for n in locked if not re.search(rf"(?<![a-z0-9-]){re.escape(n)}(?![a-z0-9-])", cells)}


def test_the_notices_name_the_gpl_and_gfdl_parts():
    text = read("THIRD-PARTY-NOTICES.md")
    for part in ("nam_dict.txt", "GFDL-1.2-or-later", "FFmpeg", "x264", "x265", "Rubber Band", "vid.stab"):
        assert part in text, part
    assert "Version 1.2, November 2002" in read("app/static/licenses/GFDL-1.2.txt")


def test_the_build_collects_the_licence_texts():
    import importlib.util

    assert "datas += licence_files()" in read("packaging/gac.spec")
    spec = importlib.util.spec_from_file_location("licence_files", os.path.join(ROOT, "packaging", "licence_files.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    got = m.licence_files()
    names = {(_norm(dest.replace("\\", "/").split("/")[1]), os.path.basename(src)) for src, dest in got}
    # OpenCV and ONNX Runtime keep their notices next to the code, not in the package's metadata
    assert ("opencv-python", "LICENSE-3RD-PARTY.txt") in names and ("onnxruntime", "ThirdPartyNotices.txt") in names
    assert any(n == "fastapi" for n, _ in names) and any(n == "numpy" for n, _ in names)
    for src, dest in got:
        assert os.path.isfile(src) and dest.replace("\\", "/").startswith("licenses/") and ".." not in dest
