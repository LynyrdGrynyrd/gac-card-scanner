"""The "Check" mark: a field that is probably wrong is marked, one that is probably right is not. Every line is read by two
text readers, on up to two passes, and optionally by the AI; a difference between them is the evidence. No rule here may
change a value. All people and companies are made up; the misreadings are ones the readers really made on generated cards."""

import copy
import json
import re

import pytest
from app import consistency, merge, ocr, parser, pipeline, qr, readcheck, ui
from test_app import mk

CARD = [
    "Courtney Joseph",
    "Plant Manager",
    "Northfield Polymers Inc.",
    "120 Market St., Akron, OH 44308",
    "(330) 555-0142",
    "cjoseph@northfield.example.com",
    "www.northfield.example.com",
]


def lines(first=(), second=()):
    """The lines of one pass. first / second: {printed line: what that reader saw instead}."""
    first, second = dict(first), dict(second)
    out = []
    for i, printed in enumerate(CARD):
        text = first.get(printed, printed)
        line = {"text": text, "box": [0.1, 0.1 * (i + 1), 0.6, 0.05], "second": [second.get(printed, printed)]}
        if "@" in printed:
            line["readings"] = [text, second.get(printed, printed)]
        out.append(line)
    return out


@pytest.fixture
def scan(monkeypatch):
    """Runs the whole pipeline on two passes of prepared lines."""

    def run(full, crop=None, vlm=None, codes=(), **env):
        page = lambda ls: {"text": "\n".join(l["text"] for l in ls), "engine": "ppocr+tesseract", "lines": ls}
        monkeypatch.setattr(ocr, "run_ocr", lambda data, engine=None: page(copy.deepcopy(full)))
        monkeypatch.setattr(ocr, "hybrid_ocr", lambda data, crop=False: page(copy.deepcopy(crop_)) if crop_ else None)
        monkeypatch.setattr(qr, "decode", lambda data: list(codes))
        for k in ("CONSISTENCY", "REALCARD_POSTFIX", "SURE_CHECK", "READ_CHECK", "CARD_CROP"):
            monkeypatch.setenv(k, env.get(k, "1"))
        return pipeline.scan(b"photo", use_vlm=False, vlm_result=vlm)["fields"]

    crop_ = None

    def go(full, crop=None, **kw):
        nonlocal crop_
        crop_ = crop
        return run(full, crop, **kw)

    return go


VALUES = "first_name last_name credentials title company department emails phones website address other_address social".split()
values = lambda f: {k: f.get(k) for k in VALUES}


# ---- two readers, two passes (app/readcheck.py)
def test_readers_that_agree_mark_nothing(scan):
    assert ui.low_fields(scan(lines(), lines())) == []
    assert ui.low_fields(scan(lines())) == []


@pytest.mark.parametrize(
    ("field", "full", "crop"),
    [
        # one reader has another letter: the name used to be shown at 0.97
        ("name", lines({"Courtney Joseph": "Cowrtney Joseph"}), lines({"Courtney Joseph": "Cowrtney Joseph"})),
        # the second reader saw nothing on the name line at all
        ("name", lines({"Courtney Joseph": "Courtney Ph"}, {"Courtney Joseph": ""}), None),
        ("website", lines({"www.northfield.example.com": "www.north.example.com"}), None),
        ("company", lines({"Northfield Polymers Inc.": "Northfeld Polymers Inc."}), None),
        # a word that lost its first letter is not "on the line"
        ("company", lines({"Northfield Polymers Inc.": "orthfield Polymers Inc."}), None),
        ("address", lines({"120 Market St., Akron, OH 44308": "120 Marhet St., Akron, OH 44308"}), None),
        ("address", lines({"120 Market St., Akron, OH 44308": "120 Market St., Akron, OH 44303"}), None),
        # PP-OCR has the number right more often than Tesseract, so a phone needs two different reads by PP-OCR
        (
            "phones",
            lines({"(330) 555-0142": "(330) 555-0112"}),
            lines({}, {"(330) 555-0142": "(330) 555-0142"}),
        ),
    ],
)
def test_a_disputed_value_is_marked_and_kept(scan, field, full, crop):
    off, on = scan(full, crop, READ_CHECK="0"), scan(full, crop)
    assert field not in ui.low_fields(off), "without the reading check nothing was marked"
    assert field in ui.low_fields(on) and field in on["needs_review"]
    assert on["confidence"][field] < 0.6 and on["overall_confidence"] <= off["overall_confidence"]
    assert values(on) == values(off)
    assert set(ui.low_fields(on)) == {field}, "only the field in doubt"


@pytest.mark.parametrize(
    ("full", "crop"),
    [
        # one clean pass is enough
        (lines({}, {"Courtney Joseph": "Gourtney Joseph"}), lines()),
        # Tesseract alone misreads the digits
        (lines({}, {"(330) 555-0142": "(330) 555-0112"}), None),
        # it reads a small capital I or a zero differently: says nothing about the value
        (lines({}, {"120 Market St., Akron, OH 44308": "l20 Market St., Akron, OH 44308"}), None),
        # PP-OCR drops a space, Tesseract the state's
        (lines({}, {"120 Market St., Akron, OH 44308": "120 Market St., Akron, 0H44308"}), None),
        # the second reader missed the company line (not a different reading)
        (lines({}, {"Northfield Polymers Inc.": ""}), None),
    ],
)
def test_harmless_differences_are_not_marked(scan, full, crop):
    assert ui.low_fields(scan(full, crop)) == []


@pytest.mark.parametrize(
    ("first", "last", "line", "backed"),
    [
        ("Courtney", "Joseph", "Courtney Ann Marie Joseph, PhD", True),
        ("Courtney", "Joseph", "JOSEPH, COURTNEY", True),
        ("Jürgen", "Müller", "Jurgen Muller", True),
        ("Courtney", "Esq", "Courtney Joseph, Esq.", False),
        ("Courtney", "Joseph", "Courtney Josephson", False),
    ],
)
def test_name_on_the_line(first, last, line, backed):
    f = {"first_name": first, "last_name": last}
    assert ("name" not in readcheck.doubts(f, [[{"text": line, "second": [line]}]])) == backed


def test_name_with_one_reader_is_backed_by_an_email_with_the_same_full_name():
    f = {"first_name": "Courtney", "last_name": "Joseph", "emails": ["courtney.joseph@northfield.example.com"]}
    one = [{"text": "Courtney Joseph", "second": []}, {"text": "Plant Manager", "second": ["Plant Manager"]}]
    assert readcheck.doubts(f, [one]) == []
    assert readcheck.doubts(dict(f, emails=["cj@northfield.example.com"]), [one]) == ["name"]


def test_company_on_two_lines_and_two_websites():
    two = [{"text": t, "second": [t]} for t in ("Northfield", "Polymers", "www.northfield.example.com")]
    f = {"company": "Northfield Polymers", "website": "www.northfield.example.com"}
    assert readcheck.doubts(f, [two]) == []
    assert readcheck.doubts(f, [two, two], {"website": "northfield.example.com"}) == []
    assert readcheck.doubts(f, [two, two], {"website": "field.example.org"}) == ["website"]


def test_no_second_reader_marks_nothing(scan):
    bare = [{"text": "Cowrtney Joseph"}, {"text": "Plant Manager"}]
    failed = [dict(l, second=[]) for l in bare]
    f = {"first_name": "Courtney", "last_name": "Joseph", "title": "Plant Manger"}
    for passes in ([bare], [failed], [None, None], [[], []]):
        assert readcheck.doubts(f, passes) == []


def test_qr_card_values_are_exact(scan):
    full = lines({"Courtney Joseph": "Cowrtney Joseph"})
    f = scan(full, codes=["BEGIN:VCARD\nFN:Courtney Joseph\nEND:VCARD"])
    assert f["first_name"] == "Courtney" and f["confidence"]["name"] >= 0.97 and "name" not in ui.low_fields(f)
    # a plain web address in the QR code, on a card that prints none
    for url in ("https://northfield.example.com/people/courtney", "https://linktr.ee/cjoseph"):
        f = scan([l for l in lines() if "www" not in l["text"]], codes=[url])
        assert f["website"] == url and ui.low_fields(f) == []


def test_hybrid_reader_reports_the_second_reading():
    from PIL import Image

    line = {"conf": 90, "h": 10, "y": 5, "x": 5, "col": 0}
    raw = [line | {"text": "Courtney", "alt": "Courtney", "tess": "Gourtney"}, line | {"text": "Plant", "tess": ""}]
    out = ocr._finish(Image.new("L", (100, 50)), raw, "ppocr+tesseract")["lines"]
    assert [l["second"] for l in out] == [["Gourtney"], []]
    assert "second" not in ocr._finish(Image.new("L", (100, 50)), [line | {"text": "Plant"}], "tesseract")["lines"][0]


# ---- a field only the cropped pass found
def test_cropped_pass_brings_its_confidence(scan, monkeypatch):
    full = [l for l in lines() if "@" not in l["text"]]
    f = scan(full, lines())
    assert f["emails"] == ["cjoseph@northfield.example.com"]
    assert f["confidence"]["emails"] >= 0.9 and ui.low_fields(f) == []
    real = parser.parse

    def guessed(text, meta=None):  # the '@' was read as a letter: the parser guesses the address, at 0.5
        out = real(text, meta)
        if out["emails"]:
            out["confidence"]["emails"] = 0.5
        return out

    monkeypatch.setattr(parser, "parse", guessed)
    f = scan(full, lines())
    assert f["emails"] == ["cjoseph@northfield.example.com"]
    assert f["confidence"]["emails"] is not None and "emails" in ui.low_fields(f)


# ---- the name and the email are spelled differently (app/consistency.py)
def _named(first, last, email):
    f = {
        "first_name": first,
        "last_name": last,
        "emails": [email + "@northfield.example.com"],
        "confidence": {"name": 0.87, "emails": 0.92},
    }
    return f, *consistency.check(f)


@pytest.mark.parametrize(
    ("first", "last", "login"),
    [
        ("Michelle", "Cunstrong", "michelle.armstrong"),
        ("Oraig", "Rown", "cbrown"),
        ("Robert", "Burk", "robert.burke"),
        ("Andrea", "Earussell", "andrea.russell"),
        ("Ashley", "Ohnson", "ashley.johnson"),
    ],
)
def test_misread_name_is_not_confirmed_by_half_an_email(first, last, login):
    f, notes, flags = _named(first, last, login)
    assert f["confidence"]["name"] <= 0.5 and notes["email_name"] == "clash"  # was raised to 0.97
    flag = next(x for x in flags if x["code"] == "name_email_spelling")
    assert flag["fields"] == ["name"] and login in flag["text"] and last in flag["text"]
    assert (f["first_name"], f["last_name"]) == (first, last)


@pytest.mark.parametrize(
    ("first", "last", "login"),
    [
        ("Bill", "Brown", "wbrown"),  # a nickname
        ("Steve", "Smith", "stephen.smith"),
        ("Kathy", "Jones", "cathy.jones"),
        ("Jane", "Smith", "jane.doe"),  # a maiden name
        ("Maria", "de la Cruz", "maria.cruz"),
        ("Ann", "Smith-Jones", "ann.jones"),
        ("Jan", "Müller", "jan.mueller"),
        ("Christopher", "Johnson", "cjohnso"),  # cut short
        ("John", "Smith", "jqsmith"),
        ("Dana", "Whitlock", "info"),
        ("Dana", "Whitlock", "dana.whitlock"),
    ],
)
def test_ordinary_logins_say_nothing_against_the_name(first, last, login):
    f, notes, flags = _named(first, last, login)
    assert f["confidence"]["name"] >= 0.87 and not any(x["code"] == "name_email_spelling" for x in flags)


def test_half_a_name_in_the_email_is_no_proof():
    f, notes, flags = _named("Steve", "Smith", "stephen.smith")
    assert f["confidence"]["name"] == 0.87 and not flags  # not lowered, and not raised to 0.97 either
    assert _named("Steve", "Smith", "steve.smith")[0]["confidence"]["name"] == 0.97


# ---- the AI read something else (app/merge.py)
AI = {
    "first_name": "Courtney",
    "last_name": "Joseph",
    "title": "Plant Manager",
    "company": "Northfield Polymers Inc.",
    "emails": ["cjoseph@northfield.example.com"],
    "phones": [{"type": "work", "number": "330.555.0142"}],
    "website": "northfield.example.com",
    "address": "120 Market St., Akron, OH 44308",
}
DIFFERENT = [
    ("emails", ["c.joseph@northfield.example.com"]),  # a letter or a dot
    ("emails", ["cjoseph@northfeld.example.com"]),  # the domain
    ("emails", ["cjoseph@northfield.example.com", "info@northfield.example.com"]),  # one more on the card
    ("phones", [{"type": "work", "number": "(330) 555-0147"}]),  # one digit
    ("phones", [{"type": "work", "number": "(234) 555-0142"}]),  # the area code
    ("phones", AI["phones"] + [{"type": "fax", "number": "(216) 555-0188"}]),  # one more on the card
    ("website", "www.northfeld.example.com"),
    ("address", "126 Market St., Akron, OH 44308"),
    ("address", "120 Market St., Suite 564, Akron, OH 44308"),  # a number the scan missed
]


@pytest.mark.parametrize(("field", "read"), DIFFERENT)
def test_ai_disagreement_is_marked_and_the_value_kept(scan, field, read):
    same = scan(lines(), vlm=AI)
    assert ui.low_fields(same) == []
    f = scan(lines(), vlm=AI | {field: read})
    assert ui.low_fields(f) == [field] and values(f) == values(same)


@pytest.mark.parametrize("read", ["120 Market Street, Akron, OH", "120 Market St, Akron, Ohio 44308-1234"])
def test_ai_address_that_only_leaves_out_or_adds_digits(scan, read):
    f = scan(lines(), vlm=AI | {"address": read})
    assert f["address"] == AI["address"] and ui.low_fields(f) == []


def test_ai_disagreement_never_lowers_a_qr_value(scan):
    """Only what the QR code supplied is exact; the rest of the card was read from the print like any other."""
    card = "BEGIN:VCARD\nFN:Courtney Joseph\nURL:https://www.northfield.example.com\nEND:VCARD"
    other = {"website": "www.northfeld.example.com", "emails": ["cjoseph@northfeld.example.com"]}
    f = scan(lines(), codes=[card], vlm=AI | other)
    assert f["emails"] == AI["emails"] and ui.low_fields(f) == ["emails"]


def test_ai_disagreement_survives_the_clean_up(scan):
    """The website is misread. The clean-up after the merge compares it with the email's domain; whatever it makes of the two,
    the AI read the website differently, so it stays marked."""
    swap = {
        "cjoseph@northfield.example.com": "cjoseph@northfield.com",
        "www.northfield.example.com": "www.northfeld.com",
    }
    ai = AI | {"emails": ["cjoseph@northfield.com"], "website": "www.northfield.com"}
    f = scan(lines(swap, swap), vlm=ai)
    assert (f["emails"], f["website"]) == (["cjoseph@northfield.com"], "www.northfeld.com")
    assert f["confidence"]["emails"] <= 0.5 and f["confidence"]["website"] <= 0.5
    assert set(ui.low_fields(f)) == {"emails", "website"} <= set(f["needs_review"])


def test_other_readings():
    f = {k: v for k, v in AI.items() if k != "phones"} | {"phones": [{"type": "work", "number": "(330) 555-0142 x12"}]}
    assert not any(merge.other_readings(f, AI).values()) and set(merge.other_readings(f, AI)) == {
        "name",
        "title",
        "company",
        "emails",
        "phones",
        "website",
        "address",
    }
    assert merge.other_readings(f, {}) == {} and merge.other_readings(f, None) == {}
    assert merge.other_readings(f, {"emails": ["not an address"], "phones": ["x", {"number": "12"}], "title": 3}) == {}
    two = dict(f, emails=AI["emails"] + ["info@northfield.example.com"])
    assert "emails" not in merge.other_readings(two, AI), "the AI left one out: it does not confirm the field"
    assert merge.other_readings(f, {"phones": [{"number": "+1 330 555 0142"}]}) == {"phones": []}
    assert merge.other_readings(dict(f, website=""), AI).get("website") is None  # often made up from the email


# ---- what the reviewer sees after an AI check (app/ui.py)
def checked(ui_, cid, read, **det):
    ui_.set_meta(
        cid,
        ai_status="checked",
        ai_detail=json.dumps({"diff": {}, "finished": 1, "applied": False, "read": ui_._ai_read(read)} | det),
    )


def card_for(env, low=("emails", "phones", "address")):
    fields = {k: copy.deepcopy(v) for k, v in AI.items()}
    fields["phones"] = [{"type": "work", "number": "(330) 555-0142", "valid": True}]
    fields["confidence"] = {k: 0.5 if k in low else 0.95 for k in ("name", "company", "emails", "phones", "website")}
    return mk(env["ui"], env["store"], **fields, needs_review=list(low))


def test_second_ai_check_clears_only_what_it_read_the_same(env):
    cid = card_for(env)
    get = lambda: env["rev"].get(f"/api/cards/{cid}").json()
    assert {"emails", "phones"} <= set(get()["low"])
    checked(env["ui"], cid, AI)
    assert get()["low"] == []
    # it read another email and no phone: both stay marked, and the other reading is shown at the field
    checked(env["ui"], cid, AI | {"emails": ["c.joseph@northfield.example.com"], "phones": []})
    d = get()
    assert {"emails", "phones"} <= set(d["low"])
    hint = [a for a in d["attention"] if a["code"] == "hint"]
    assert [a["field"] for a in hint] == ["emails"] and "c.joseph@northfield.example.com" in hint[0]["text"]
    assert "read" not in d["ai_detail"]
    # a person decided the field: neither the mark nor the hint comes back
    env["ui"].set_meta(cid, field_sources=json.dumps({"emails": "confirmed:RR"}))
    d = get()
    assert "emails" not in d["low"] and not [a for a in d["attention"] if a["code"] == "hint"]


def test_ai_check_on_a_card_with_a_qr_code(env):
    """The QR code held the website, not the email. The AI's other email is shown, its other website is not, and the history
    and the page agree."""
    ui_, cid = env["ui"], card_for(env, low=("phones",))
    ui_.set_meta(cid, field_sources=json.dumps({"website": "qr", "emails": "ocr"}))
    other = AI | {"website": "www.northfeld.example.com", "emails": ["cjoseph@northfeld.example.com"]}
    checked(ui_, cid, other)
    d = env["rev"].get(f"/api/cards/{cid}").json()
    assert d["low"] == ["emails"]  # the phone was read the same: its Check is gone
    assert [a["field"] for a in d["attention"] if a["code"] == "hint"] == ["emails"]
    f, src = env["store"].get(cid)["fields"], ui_.sources(cid)
    assert ui_._ai_differs(f, src, ui_._ai_read(other)) == {"differs": ["emails"]}
    assert ui_._ai_differs(f, src, AI | {"address": "120 Market St., Akron, OH 44303"}) == {"differs": ["address"]}


def test_unusable_ai_answer_clears_nothing(env):
    cid = card_for(env)
    checked(env["ui"], cid, {"_error": "no answer"})
    assert {"emails", "phones"} <= set(env["rev"].get(f"/api/cards/{cid}").json()["low"])
    # checked by an earlier version: what the AI read was not kept, so nothing changes for that card
    env["ui"].set_meta(cid, ai_detail=json.dumps({"diff": {}, "finished": 1}))
    assert env["rev"].get(f"/api/cards/{cid}").json()["low"] == []


def test_ai_reading_that_was_not_taken_is_stored_and_shown(env, monkeypatch):
    """The whole check, with a stand-in model: first on an untouched card (applied), then on a saved one (suggestions)."""
    from app import vlm

    ui_, st, rev = env["ui"], env["store"], env["rev"]
    cid = card_for(env, low=())
    photo = "tests_check_marks.jpg"
    path = ui_.os.path.join(ui_.UP, photo)
    with open(path, "wb") as fh:
        fh.write(b"photo")
    with ui_.db() as x:
        x.execute("UPDATE cards SET image=? WHERE id=?", (photo, cid))
    other = AI | {"emails": ["cjoseph@northfeld.example.com"], "phones": [{"type": "work", "number": "3305550147"}]}
    monkeypatch.setattr(vlm, "extract", lambda data, text="", **kw: other)
    monkeypatch.setattr(
        ui_,
        "scan_limited",
        lambda data, engine=None, vlm_result=None: {
            "fields": merge.merge(st.get(cid)["fields"], vlm_result, "\n".join(CARD))
        },
    )
    before = values(st.get(cid)["fields"])

    def look(applied):
        d = rev.get(f"/api/cards/{cid}").json()
        assert d["ai_status"] == "checked" and d["ai_detail"]["applied"] is applied
        assert values(st.get(cid)["fields"]) == before
        assert {"emails", "phones"} <= set(d["low"])
        text = " ".join(a["text"] for a in d["attention"] if a["code"] == "hint")
        assert "cjoseph@northfeld.example.com" in text and "3305550147" in text
        assert re.search(r"no changes, but it read Email, Phone differently", json.dumps(d["history"]))

    ui_._ai_run(cid, ["read"])
    look(True)
    st.update(cid, fields=dict(st.get(cid)["fields"], confidence={"emails": 0.97, "phones": 0.95}, needs_review=[]))
    ui_._ai_run(cid, ["requested"])
    look(False)
    monkeypatch.setattr(vlm, "extract", lambda data, text="", **kw: {})  # no answer at all
    ui_._ai_run(cid, ["requested"])
    d = rev.get(f"/api/cards/{cid}").json()
    assert d["ai_status"] == "checked" and d["ai_detail"]["not_applied"] == "bad_answer"
    assert "the AI gave no usable answer" in json.dumps(d["history"]) and "no changes needed" not in json.dumps(
        d["history"]
    )


# ---- a second email (app/surecheck.py)
@pytest.mark.parametrize(
    ("second", "marked"),
    [
        ("sales@oakhill.example.org", True),  # another company, from a sticker or small print
        ("info@northfield.example.com", False),
        ("cj@mail.northfield.example.com", False),
    ],
)
def test_two_emails_of_different_companies_are_marked(scan, second, marked):
    f = scan(lines() + [{"text": second, "box": [0.1, 0.9, 0.6, 0.05], "second": [second], "readings": [second] * 2}])
    assert f["emails"] == ["cjoseph@northfield.example.com", second], "nothing is dropped"
    assert ("emails" in ui.low_fields(f)) is marked and ("emails" in f["needs_review"]) is marked


def test_two_emails_from_a_qr_code_are_exact(scan):
    card = "BEGIN:VCARD\nFN:Courtney Joseph\nEMAIL:cjoseph@northfield.example.com\nEMAIL:courtney@joseph.example.org\nEND:VCARD"
    f = scan(lines(), codes=[card])
    assert len(f["emails"]) == 2 and "emails" not in ui.low_fields(f)


def test_different_complete_phone_labels_and_extensions_need_review():
    common = {"number": "216-555-0135", "type": "work"}
    lines = [{"text": "T 216-555-0135", "second": ["T 216-555-0135"]}]
    f = {"phones": [common]}
    for alt in [dict(common, type="fax"), dict(common, number="216-555-0135 ext 449")]:
        assert "phones" in readcheck.doubts(f, [lines, lines], dict(phones=[alt]))
    for alt in [[], [dict(common, number="+1 216 555 0135")]]:
        assert not readcheck.doubts(f, [lines, lines], dict(phones=alt))


def test_domain_shortened_at_either_end_still_disagrees():
    lines = [{"text": "river.co", "second": ["river.co"]}]
    f = {"website": "river.co"}
    assert "website" in readcheck.doubts(f, [lines, lines], {"website": "river.com"})
    assert not readcheck.doubts(f, [lines, lines], {"website": "https://www.river.co/"})


def test_the_crop_adding_a_whole_word_to_the_role_is_a_real_disagreement():
    lines = [{"text": "Account Manager", "second": ["Account Manager"]}]
    f = {"title": "Account Manager"}
    assert "title" in readcheck.doubts(f, [lines, lines], {"title": "Senior Account Manager"})
    assert not readcheck.doubts(f, [lines, lines], {"title": "ACCOUNT MANAGER."})
