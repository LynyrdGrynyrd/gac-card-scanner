"""Several cards on one photo or page: nobody is dropped without a word, and people read as ONE card are flagged and kept
out of bulk approve. Invented people only (tests/r18/gen_r18.py)."""

import io, json, os, random, string, sys, time
import openpyxl
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "r18"))
import gen_r18 as G
from app import formats as F
from app.consistency import several_cards
from test_r6_features import phone, _pair, _up  # noqa: F401  (phone-mode fixtures)

WHITE = (252, 252, 250)


def _white(i, w=1050, h=600):
    """Print only, no outline and no colour: a white card on a white scanner bed."""
    name, title, company, mail, tel = G.PEOPLE[i]
    im = Image.new("RGB", (w, h), WHITE)
    d = ImageDraw.Draw(im)
    lines = ((60, company, 46), (190, name, 56), (270, title, 38), (400, "Tel " + tel, 38), (460, mail, 38))
    for y, t, size in lines:
        d.text((60, y), t, fill=(20, 20, 30), font=ImageFont.truetype(os.path.join(G.FONT, "OpenSans.ttf"), size))
    return im


def _page(cards, back=WHITE):
    pg = Image.new("RGB", (2550, 3300), back)
    for k, c in enumerate(cards):
        pg.paste(c, (150 + (k % 2) * 1200, 150 + (k // 2) * 760))
    return pg


def _jpg(im):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


def _names(data, fname):
    return [n for _, n in F.expand(data, fname)]


# ---------------------------------------------------------------- cutting a page up
def test_a_card_without_an_outline_is_kept_as_the_rest():
    pg = _page([G.card(0), G.card(1), _white(2), G.card(3)])
    assert _names(_jpg(pg), "sheet.jpg") == [
        "sheet (card 1 of 3).jpg",
        "sheet (card 2 of 3).jpg",
        "sheet (card 3 of 3).jpg",
        "sheet (rest of the photo).jpg",
    ]
    rest = F.split_sheet(pg)[1]
    assert rest.width < 1300 and rest.height < 900  # the lost card only, not the whole page
    b = io.BytesIO()
    pg.save(b, "PDF", resolution=300)
    names = _names(b.getvalue(), "s.pdf")
    assert names[0] == "s.pdf (page 1 of 1, card 1 of 3)" and names[-1] == "s.pdf (page 1 of 1, rest of the page)"


@pytest.mark.parametrize("back", [WHITE, (122, 88, 62), (38, 41, 54)])
def test_nothing_left_over_adds_nothing(back):
    parts, rest = F.split_sheet(_page([G.card(i) for i in range(4)], back))
    assert len(parts) == 4 and rest is None


def test_a_stray_mark_is_not_a_card():
    pg = _page([G.card(i) for i in range(4)])
    ImageDraw.Draw(pg).text((200, 2600), "Expo, page 3", fill=(20, 20, 20), font=G._font(40))
    assert F.split_sheet(pg)[1] is None


def test_one_card_with_picture_blocks_stays_one_card():
    """The two pictures were cut out as "2 cards", and the name, phone and email between them were lost."""
    im = Image.new("RGB", (1050, 600), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([40, 40, 480, 330], fill=(90, 120, 80))
    d.rectangle([570, 40, 1010, 330], fill=(150, 40, 40))
    d.text((40, 380), "Avery Testwell, Operations Manager", fill=(20, 20, 20), font=G._font(34))
    d.text((40, 450), "330-555-0101   avery@example.com", fill=(20, 20, 20), font=G._font(34))
    assert len(F.find_cards(im)[0]) == 2
    assert F.expand(_jpg(im), "c.jpg") is None


# ---------------------------------------------------------------- several people read as one card
ONE = [
    "ann.lee@acme.example\ninfo@acme.example",  # a shared mailbox is nobody
    "ann.lee@acme.example\ninfoe@acme.example",  # ... also misread
    "ann.lee@acme.example\naccounting@acme.example\ncustomerservice@acme.example",  # ... nor is a department
    "ann.lee@acme.example\ninfo@mail.acme.example\nann.lee@lee.example\nsales@acne.example",  # ... of the same firm
    "ann.testcard@gmail.com\ninfo@acme.example",  # a private address next to the firm's
    "alee@acme.example\nann.lee77@mail.example",  # one person, two addresses
    "alee@acme.example\nannlee99@mail.example",  # ... with logins that are not alike
    "ann.lee@acme.example\nann.1ee@acme.example",  # one address read twice
    "ann.lee@acme.example\nlee@acme.example",  # ... once without its start
    "ann.lee@acme.example\nleebakery@mail.example",  # the firm's own mailbox (Lee Bakery)
    "ann.lee@acme.example\n\n--- back of card ---\nbob@brick.example",  # the back is another photo
    "Akron, OH 44308\nStow, OH 44224\nwww.acme.com\nann@acme.com",  # two offices
    "Akron, OH 44308\nwww.acme.com\nwww.brick.org\nlinkedin.com/in/annlee",  # two websites
    "",
]


@pytest.mark.parametrize("text", ONE)
def test_one_person_is_not_flagged(text):
    assert several_cards({"first_name": "Ann", "last_name": "Lee", "company": "Lee Bakery"}, text) is None


def test_odd_values_are_not_flagged():
    assert several_cards({}, None) is None
    assert several_cards({"first_name": None, "company": None}, "a@b.example") is None


@pytest.mark.parametrize(
    "text,shown",
    [
        ("ann.lee@acme.example\nbob.stone@brick.example", "2 people's emails (ann.lee@acme.example, bob.stone@"),
        ("ann@acme.example\nbob@acme.example", "2 people's emails"),  # colleagues
        ("ann.lee@lee.example\nbob.lee@lee.example", "2 people's emails"),  # a family firm
        (
            "mark@acme.example\nmary@brick.example",
            "2 people's emails (mark@acme.example, mary@",
        ),  # logins that are alike
        ("john@acme.example\njoan@brick.example", "2 people's emails"),
        ("info@acme.example\nbob@brick.example\nAkron, OH 44308", "emails of 2 companies (info@acme.example, bob@"),
        ("ann@acme.example\ninfo@acme.example\nquotes@brick.example", "emails of 2 companies (quotes@brick.example, "),
        ("ann.lee@acme.example\nbob@brick.example\nCarla.Diaz @ foo .example", "3 people's emails"),
        ("www.acme.com\nAkron, OH 44308\nwww . brick.org\nStow, Ohio 44224", "2 websites (acme.com, brick.org)"),
    ],
)
def test_several_people_are_flagged(text, shown):
    found = several_cards({"first_name": "Ann", "last_name": "Lee"}, text)
    assert found and found[0].startswith(shown)


def _wait(rc, jid):
    for _ in range(600):
        st = rc.get("/api/jobs?ids=" + jid).json()["jobs"][0]
        if st["state"] in ("done", "error", "split", "cancelled"):
            return st
        time.sleep(0.2)
    return st


def _several(d):
    return [a["text"] for a in d["attention"] if a["code"] == "several"]


def _bulk(rc, *cards, **more):
    body = {
        "ids": [c["id"] for c in cards],
        "status": "approved",
        "versions": {str(c["id"]): c["version"] for c in cards},
    }
    return rc.post("/api/cards-bulk", json=body | more).json()


def test_a_mixed_page_does_not_reach_the_export_through_bulk_approve(env):
    """Two white cards on a white page, through the real reader: one card with both people's details."""
    rc, ui = env["rev"], env["ui"]
    pages = {"mixed.jpg": _page([_white(1), _white(3)]), "single.jpg": G.card(7)}
    got = {}
    for name, im in pages.items():
        r = rc.post(
            "/api/jobs",
            data={"batch": "mc-export", "batch_label": "MC Export"},
            files={"image": (name, _jpg(im), "image/jpeg")},
        ).json()
        assert "jobs" not in r, r
        got[name] = _wait(rc, r["job"])["card"]["id"]
    rows = {c["id"]: c for c in rc.get("/api/cards?batch=mc-export").json()}
    mixed, single = rows[got["mixed.jpg"]], rows[got["single.jpg"]]
    assert "jordan.sample@example.org" in _several(mixed)[0] and "cmockford@example.net" in _several(mixed)[0]
    assert mixed["needs_attention"] and mixed["conf"] < 0.6 and not _several(single)

    dry = _bulk(rc, mixed, single, dry_run=True)
    assert dry["would_approve"] == [single["id"]] and "more than one card" in dry["skipped"][0]["why"]
    r = _bulk(rc, mixed, single)
    assert r["updated"] == [single["id"]] and r["skipped"][0]["need"] == "several"
    r = rc.get("/api/export/xlsx?batch=mc-export")
    assert r.status_code == 200, r.text
    wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True)
    cells = [str(v).lower() for ws in wb for row in ws.iter_rows(values_only=True) for v in row if v]
    wb.close()
    assert any("drew@example.net" in v for v in cells)
    assert not [v for v in cells if "jordan.sample@" in v or "cmockford@" in v]
    assert ui.store.get(mixed["id"])["status"] == "pending"


def _mixed(env, batch, text, src="{}", **fields):
    ui, rc = env["ui"], env["rev"]
    f = dict(first_name="Ann", last_name="Lee", company="Acme Tooling", emails=["ann.lee@acme.example"], confidence={})
    f |= {"phones": [{"type": "work", "number": "330-555-0192"}], "website": "www.acme.example"} | fields
    cid = ui.store.add("t", text, f, "x.jpg")
    ui.set_meta(cid, batch=batch, batch_label=batch, field_sources=src)
    ui.claim_batch(batch, {"id": rc.get("/api/me").json()["id"]})
    return cid


TWO = "Ann Lee\nann.lee@acme.example\nBob Stone\nbob.stone@brick.example"


def test_the_message_stays_until_a_person_settled_the_email(env):
    """A QR code (or the AI) fills the fields with ONE person: they look clean, and the others are only in the text."""
    rc, ui = env["rev"], env["ui"]
    cid = _mixed(env, "mc-qr", TWO, '{"emails": "qr"}')
    for src, there in (("qr", True), ("ai", True), ("edited:RR", False), ("confirmed:RR", False), ("ocr", True)):
        ui.set_meta(cid, field_sources='{"emails": "%s"}' % src)
        row = rc.get("/api/cards?batch=mc-qr").json()[0]  # the list keeps answers between requests
        assert bool(_several(row)) == bool(_several(rc.get(f"/api/cards/{cid}").json())) == there, src
        assert bool(_bulk(rc, row, dry_run=True)["skipped"]) == there, src
    # the person looks at the photo, corrects the email and approves: allowed
    r = rc.post(f"/api/cards/{cid}", json={"fields": {"emails": ["ann@acme.example"]}, "status": "approved"})
    assert r.status_code == 200, r.text
    assert not _several(rc.get(f"/api/cards/{cid}").json())


def test_the_kept_answer_is_not_used_for_another_text(env):
    """Two cards with the same values: only the text read says that one of them holds two people."""
    rc = env["rev"]
    one = _mixed(env, "mc-same", "Ann Lee\nann.lee@acme.example")
    two = _mixed(env, "mc-same", TWO)
    rows = {c["id"]: c for c in rc.get("/api/cards?batch=mc-same").json()}
    assert not _several(rows[one]) and _several(rows[two])


def test_the_read_score_and_a_confirmed_email(env):
    rc = env["rev"]
    mail = ["odalys@acmetooling.example"]
    # a name and phone of its own: the look-alike notes on cards of other tests would count too
    more = dict(
        first_name="Odalys",
        last_name="Fennick",
        phones=[{"type": "work", "number": "330-555-0197"}],
        emails=mail,
        website="www.acmetooling.example",
        address="12 Main St, Akron, OH 44308",
        overall_confidence=0.95,
    )
    text = "Odalys Fennick\nodalys@acmetooling.example\ninfo@brick.example"
    cid = _mixed(env, "mc-conf", text, **more)
    card = rc.get(f"/api/cards/{cid}").json()
    assert [a["code"] for a in card["attention"]] == ["several"] and card["conf"] < 0.6
    assert "If it really is one card" in _several(card)[0]
    assert _bulk(rc, card, dry_run=True)["skipped"][0]["need"] == "several"
    # "This is correct" for exactly this email, as confirming it in the card records it
    said = {"user": "RR", "role": "admin", "reason": "checked", "value": json.dumps(mail)}
    ok = {"confirmed_ok": {"emails": json.dumps(mail)}, "confirmed_meta": {"emails": said}}
    cid = _mixed(env, "mc-conf2", text, **more, **ok)
    card = rc.get(f"/api/cards/{cid}").json()
    assert not _several(card) and card["conf"] == 0.95


def test_one_card_that_names_two_people_can_still_be_approved_on_its_own(env):
    rc = env["rev"]
    cid = _mixed(
        env,
        "mc-two",
        TWO.replace("Ann", "Una").replace("ann", "una"),
        first_name="Una",
        phones=[{"type": "work", "number": "330-555-0193"}],
    )
    r = rc.post(f"/api/cards/{cid}", json={"status": "approved"})
    assert r.status_code == 200, r.text


def test_cards_without_an_email_are_settled_by_the_website_or_the_address(env):
    rc, ui = env["rev"], env["ui"]
    text = "Ida Roe\nwww.acme.com\nAkron, OH 44308\nMax Poe\nwww.brick.org\nStow, OH 44224"
    cid = _mixed(env, "mc-web", text, first_name="Ida", last_name="Roe", emails=[], website="www.acme.com")
    assert (
        "2 websites (acme.com, brick.org) and more than one address" in _several(rc.get(f"/api/cards/{cid}").json())[0]
    )
    ui.set_meta(cid, field_sources='{"website": "edited:RR"}')
    assert not _several(rc.get(f"/api/cards/{cid}").json())


# ---------------------------------------------------------------- the phone
def test_the_phone_is_told_that_the_back_was_not_used(env, phone):  # noqa: F811
    _, tok, pc = _pair(env, phone)
    pc.get("/m?t=" + tok)
    back = _jpg(G.back_side(1))
    r = _up(pc, phone, tok, data=_jpg(_page([G.card(4), G.card(5)])), back=back).json()
    assert r["cards"] == 2 and r["back_skipped"] is True
    r = _up(pc, phone, tok, data=G.single_card_pdf(), back=back).json()
    assert r["pdf"] and r["back_skipped"] is True
    r = _up(pc, phone, tok, data=_jpg(G.card(6)), back=back).json()
    assert r["cards"] == 1 and "back_skipped" not in r
    # the photos are read to the end here: a later test puts a stand-in in place of the reader, and this back would get its text
    for _ in range(600):
        with env["ui"].JLOCK:
            if all(j["state"] in ("done", "error", "split", "cancelled") for j in env["ui"].JOBS.values()):
                break
        time.sleep(0.2)


def test_the_guides_name_the_message_and_the_leftover_card():
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    for p in ("DATA-TEAM-GUIDE.md", "app/static/ui/help.html"):
        with open(os.path.join(root, *p.split("/")), encoding="utf-8") as fh:
            text = fh.read()
        assert "This photo seems to hold more than one card" in text and "rest of the photo" in text, p
        assert "One card per photo is safest" in text, p


def test_a_text_full_of_addresses_does_not_keep_the_server_busy():
    rnd = random.Random(1)
    word = lambda n: "".join(rnd.choices(string.ascii_lowercase, k=n))
    text = "\n".join(f"{word(9)}@{word(9)}.example.com" for _ in range(1500))
    t = time.monotonic()
    assert several_cards({}, text)
    assert time.monotonic() - t < 3  # it took five times as long, for one card
