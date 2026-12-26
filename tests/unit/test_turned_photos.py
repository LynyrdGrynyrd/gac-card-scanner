"""Turned, blurred, small and nearly empty photos: a card photographed sideways or upside down is read and saved upright,
and a photo that reads badly says so, on the review page and on the phone. Generated cards (invented people) only."""

import hashlib, io, json, os, sys, time
import numpy as np
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "r18"))
import gen_r18 as G
from app import formats, ocr, pipeline
from test_r6_features import phone, _pair, _up  # noqa: F401  (phone-mode fixtures)

CARDS = os.path.join(os.path.dirname(__file__), "..", "cards")
VALUES = ("first_name", "last_name", "title", "company", "emails", "phones", "website", "address")


def _open(name="card1_left.jpg"):
    with Image.open(os.path.join(CARDS, name)) as im:
        return im.convert("RGB")


def _jpg(im, **kw):
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92, **kw)
    return b.getvalue()


def _values(f):
    return {k: f.get(k) for k in VALUES}


def _same_picture(a, b):
    """Two pictures of the same card the same way up (a JPEG saved again differs a little)"""
    if a.size != b.size:
        return False
    a, b = (x.convert("L").resize((200, 200)) for x in (a, b))
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] < 4


@pytest.fixture(scope="module")
def upright():
    return pipeline.scan(_jpg(_open()), use_vlm=False)["fields"]


def _saved(ui, cid, key="image"):
    name = (ui.store.get(cid) if key == "image" else ui.meta(cid))[key]
    with Image.open(os.path.join(ui.UP, name)) as im:
        return im.convert("RGB")


# ---------------------------------------------------------------- turned
@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_turned_card_is_read_and_saved_upright(env, upright, turn):
    ui = env["ui"]
    im = _open()
    data = _jpg(im.rotate(turn, expand=True))  # counter-clockwise, so this is also how far it has to be turned back
    sha = hashlib.sha256(data).hexdigest()
    cid = ui.ingest(data, None, ".jpg", meta_kw={"batch": f"turned{turn}", "sha256": sha})[0]
    f = ui.store.get(cid)["fields"]
    assert _values(f) == _values(upright)
    assert f["photo"] == {"turn": turn}
    assert _same_picture(_saved(ui, cid), im)
    assert ui.meta(cid)["sha256"] == sha  # of the file that was sent, so sending it again is still noticed
    x, y, w, h = f["boxes"]["emails.0"]
    ex, ey, ew, eh = upright["boxes"]["emails.0"]
    assert abs(x - ex) < 0.03 and abs(y - ey) < 0.03 and abs(w - ew) < 0.05  # the zoom shows the right place


def test_the_second_reading_and_the_qr_code_get_the_upright_photo(monkeypatch):
    seen = []
    real, decode = ocr.hybrid_ocr, pipeline.qr.decode
    monkeypatch.setattr(ocr, "hybrid_ocr", lambda data, crop=False: seen.append((crop, data)) or real(data, crop))
    monkeypatch.setattr(pipeline.qr, "decode", lambda data: seen.append(("qr", data)) or decode(data))
    sent = _jpg(G.card(0).rotate(90, expand=True))
    pipeline.scan(sent, use_vlm=False)
    assert [k for k, _ in seen] == [False, True, "qr"] and seen[0][1] == sent
    for _, data in seen[1:]:
        assert _same_picture(Image.open(io.BytesIO(data)), G.card(0))


def test_the_direction_the_camera_stored_is_followed_first(env):
    """The phone says "turn me", but it lay flat on the table and guessed wrong: the card is still upside down. A PNG is
    saved as JPEG, under a name that says so."""
    ui, im = env["ui"], G.card(1)
    ex = Image.Exif()
    ex[0x0112] = 6  # turn 90 clockwise to see it
    wrong = im.rotate(180).rotate(90, expand=True)
    cid = ui.ingest(_jpg(wrong, exif=ex.tobytes()), None, ".jpg", meta_kw={"batch": "turned-exif"})[0]
    assert ui.store.get(cid)["fields"]["photo"] == {"turn": 180} and _same_picture(_saved(ui, cid), im)
    b = io.BytesIO()
    im.rotate(180).save(b, "PNG")
    cid = ui.ingest(b.getvalue(), None, ".png", meta_kw={"batch": "turned-png"})[0]
    name = ui.store.get(cid)["image"]
    assert name.endswith(".jpg") and _same_picture(_saved(ui, cid), im)
    with open(os.path.join(ui.UP, name), "rb") as fh:
        assert formats.is_jpeg(fh.read(8))


def _portrait():
    im = Image.new("RGB", (600, 1050), "white")
    d = ImageDraw.Draw(im)
    rows = ("Avery Testwell", "Operations Manager", "Example Widgets LLC", "avery@example.com", "330-555-0101")
    for k, t in enumerate(rows):
        d.text((50, 200 + 120 * k), t, fill=(20, 20, 30), font=G._font(44))
    return im


def test_a_sideways_card_that_is_also_tilted():
    """The corners of its text boxes come in another order, and both readers read most lines although it lies on its side"""
    im = Image.new("RGB", (1400, 1000), (122, 88, 62))
    im.paste(G.card(5), (175, 200))
    im = im.rotate(8, fillcolor=(122, 88, 62)).rotate(90, expand=True)
    f = pipeline.scan(_jpg(im), use_vlm=False)["fields"]
    assert f["photo"] == {"turn": 90} and f["emails"] == ["tfixture@example.com"]


@pytest.mark.parametrize("im", [G.card(0), _portrait()], ids=["landscape", "portrait"])
def test_an_upright_card_is_not_turned_and_not_read_twice(monkeypatch, im):
    reads = []
    real = ocr.hybrid_segments
    monkeypatch.setattr(ocr, "hybrid_segments", lambda i: reads.append(i.size) or real(i))
    monkeypatch.setattr(ocr, "_upside_down", lambda *a: pytest.fail("an upright card costs no extra reading"))
    assert ocr.hybrid_ocr(_jpg(im))["photo"] == {} and len(reads) == 1


@pytest.mark.parametrize("tall", [False, True])
@pytest.mark.parametrize("printed,seen", [("見本商事 info@example.jp", "|: RA ~ iy"), ("見本商事株式会社", "")])
def test_no_clear_winner_means_no_turn(monkeypatch, tall, printed, seen):
    """A Japanese card, also one written from top to bottom: Tesseract reads it neither way up."""
    im = Image.new("RGB", (400, 400), "white")
    w, h = (30, 300) if tall else (300, 30)
    quads = [[(x, 10), (x + w, 10), (x + w, 10 + h), (x, 10 + h)] for x in (10, 30, 50, 70)]
    lines = [s | {"sim": 0.1} for s, _ in ocr._line_crops(np.array(im), [(q, printed, 0.9) for q in quads])]
    monkeypatch.setattr(ocr, "_read_batch", lambda images: [seen] * len(images))
    monkeypatch.setattr(ocr, "hybrid_segments", lambda i: lines)
    assert ocr.find_turn(im, lines) == (0, im, lines)


def test_the_back_photo_is_saved_upright_too(env):
    ui, back = env["ui"], G.card(6)
    cid = ui.store.add("t", "Una Back", {"first_name": "Una", "last_name": "Back", "confidence": {}}, "x.jpg")
    ui.set_meta(cid, batch="turned-back")
    r = ui.attach_back(cid, _jpg(back.rotate(180)), ".png", "RR", confirm_other_person=True)
    assert "card" in r, r
    assert ui.meta(cid)["back_image"].endswith("_back.jpg") and _same_picture(_saved(ui, cid, "back_image"), back)


def test_a_turned_sheet_of_cards(env):
    """Cut up: every card is turned on its own. Not cut up (two white cards on white): still flagged as more than one."""
    pg = Image.new("RGB", (2550, 1700), (252, 252, 250))
    for k in range(4):
        pg.paste(G.card(k), (150 + (k % 2) * 1200, 100 + (k // 2) * 760))
    parts = formats.expand(_jpg(pg.rotate(180)), "sheet.jpg")
    assert len(parts) == 4
    names = set()
    for data, _ in parts:
        f = pipeline.scan(data, use_vlm=False)["fields"]
        assert f["photo"] == {"turn": 180}
        names.add(f["first_name"])
    assert names == {p[0].split()[0] for p in G.PEOPLE[:4]}

    from app.consistency import several_cards
    from test_multicard import _page, _white

    mixed = _page([_white(1), _white(3)]).crop((0, 0, 2550, 900)).rotate(180)
    r = pipeline.scan(_jpg(mixed), use_vlm=False)
    assert r["fields"]["photo"]["turn"] == 180 and several_cards(r["fields"], r["text"])


# ---------------------------------------------------------------- hard to read
def _blurred():
    """Out of focus, but every line is still found and half of them are read"""
    return G.card(2).filter(ImageFilter.GaussianBlur(5))


def _note(card):
    return [a["text"] for a in card["attention"] if a["code"] == "photo"]


@pytest.mark.parametrize(
    "im,note",
    [
        (G.card(2), None),
        (_blurred(), "blurred"),
        (G.card(2).resize((220, 126), Image.LANCZOS), "small"),
        (G.card(2).filter(ImageFilter.GaussianBlur(10)), "empty"),
    ],
    ids=["sharp", "blurred", "small", "empty"],
)
def test_a_photo_that_reads_badly_says_so(im, note):
    assert ocr.hybrid_ocr(_jpg(im))["photo"].get("note") == note


@pytest.mark.parametrize("name", sorted(os.listdir(CARDS)))
def test_the_ordinary_test_cards_get_no_note(name):
    with open(os.path.join(CARDS, name), "rb") as fh:
        assert ocr.hybrid_ocr(fh.read())["photo"] == {}


def test_a_logo_with_a_qr_code_is_not_called_empty(monkeypatch):
    monkeypatch.setattr(
        ocr, "run_ocr", lambda *a: {"engine": "x", "text": "ACME", "lines": [], "photo": {"note": "empty"}}
    )
    qr = "BEGIN:VCARD\nVERSION:3.0\nN:Testwell;Avery\nFN:Avery Testwell\nEMAIL:avery@example.com\nEND:VCARD"
    monkeypatch.setattr(pipeline.qr, "decode", lambda data: [qr])
    assert "photo" not in pipeline.scan(b"", use_vlm=False)["fields"]
    monkeypatch.setattr(pipeline.qr, "decode", lambda data: [])
    assert pipeline.scan(b"", use_vlm=False)["fields"]["photo"] == {"note": "empty"}


def _logo():
    im = Image.new("RGB", (1050, 600), "white")
    d = ImageDraw.Draw(im)
    d.ellipse([425, 80, 625, 280], fill=(30, 60, 120))
    d.text((290, 380), "Example Widgets", fill=(20, 20, 60), font=G._font(64))
    return im


def _job(pc, jid):
    for _ in range(600):
        job = next(x for x in pc.get("/m/api/jobs").json()["jobs"] if x["id"] == jid)
        if job["state"] in ("done", "failed"):
            return job
        time.sleep(0.2)
    pytest.fail("not read in time")


def test_a_logo_on_the_front_and_the_details_on_the_back(env, phone):  # noqa: F811
    """Both photos are good: a new one would give the same message again."""
    ui = env["ui"]
    j, tok, pc = _pair(env, phone)
    pc.get("/m?t=" + tok)
    job = _job(pc, _up(pc, phone, tok, data=_jpg(_logo()), back=_jpg(G.card(0))).json()["job"])
    assert job["state"] == "done" and job["note"] is None

    cid = ui.ingest(_jpg(_logo()), None, ".jpg", meta_kw={"batch": "logo-front"})[0]
    line = ["Hardly any text could be read on this photo. Take it again if you still have the card."]
    assert _note(ui.card(cid)) == line
    # a back that says little: whose card it is, nobody knows yet
    slogan = Image.new("RGB", (1050, 600), "white")
    ImageDraw.Draw(slogan).text((60, 250), "www.widgets.example", fill=(0, 0, 0), font=G._font(64))
    r = ui.attach_back(cid, _jpg(slogan), ".jpg", "RR")
    assert r["filled"] == ["website"] and _note(r["card"]) == line
    r = ui.attach_back(cid, _jpg(G.card(0)), ".jpg", "RR")
    assert {"first_name", "phones"} <= set(r["filled"]) and _note(r["card"]) == []


def test_two_sharp_lines_can_be_the_whole_card():
    im = Image.new("RGB", (1050, 600), "white")
    d = ImageDraw.Draw(im)
    d.text((60, 200), "Avery Testwell", fill=(0, 0, 0), font=G._font(64))
    d.text((60, 340), "Tel 330-555-0101", fill=(0, 0, 0), font=G._font(48))
    assert ocr.hybrid_ocr(_jpg(im))["photo"] == {"note": "empty"}
    f = pipeline.scan(_jpg(im), use_vlm=False)["fields"]
    assert f["first_name"] == "Avery" and f["phones"][0]["number"] == "330-555-0101" and "photo" not in f


def test_the_message_is_advice_only(env, phone):  # noqa: F811
    """On the phone while the card is still in the hand, in the queue and on the card; approving goes on as before."""
    rc = env["rev"]
    j, tok, pc = _pair(env, phone)
    pc.get("/m?t=" + tok)
    sent = {n: _up(pc, phone, tok, data=_jpg(im)).json()["job"] for n, im in (("bad", _blurred()), ("good", G.card(3)))}
    for _ in range(600):
        jobs = {x["id"]: x for x in pc.get("/m/api/jobs").json()["jobs"]}
        if all(jobs[i]["state"] == "done" for i in sent.values()):
            break
        time.sleep(0.2)
    line = "This photo looks blurred. Take it again if you still have the card."
    assert jobs[sent["bad"]]["note"] == line and jobs[sent["good"]]["note"] is None
    assert set(jobs[sent["bad"]]) == {"id", "state", "file", "note"}  # and nothing of the card itself

    ids = {n: rc.get("/api/jobs?ids=" + i).json()["jobs"][0]["card"]["id"] for n, i in sent.items()}
    bad = rc.get(f"/api/cards/{ids['bad']}").json()
    assert _note(bad) == [line] and bad["needs_attention"]
    assert not _note(rc.get(f"/api/cards/{ids['good']}").json())
    assert "photo" not in bad["low"] and "photo" not in bad["hard"]
    whole = {
        "first_name": "Riley",
        "last_name": "Blurwell",
        "company": "Demo Bakery Co",
        "emails": ["riley@blurwell.example"],
        "phones": [{"type": "work", "number": "234-555-0163"}],
        "website": "",
        "address": "",
        "photo": {},  # the server's own finding: a page can't set it
    }
    r = rc.post(f"/api/cards/{ids['bad']}", json={"fields": whole, "status": "approved"})
    assert r.status_code == 200, r.text
    assert env["ui"].store.get(ids["bad"])["fields"]["photo"] == {"note": "blurred"}
    assert not _note(rc.get(f"/api/cards/{ids['bad']}").json())  # decided: a new photo is no longer the question


def test_an_ai_reading_keeps_what_the_photo_was_like(env, monkeypatch):
    """The AI's answer replaces the whole set of fields, and the saved photo is upright by then."""
    from test_aifill import stub

    ui = env["ui"]
    cid = ui.ingest(_jpg(G.card(4).rotate(180)), None, ".jpg", meta_kw={"batch": "turned-ai"})[0]
    f = ui.store.get(cid)["fields"]
    assert f["photo"] == {"turn": 180}
    keys = ("first_name", "last_name", "company", "emails", "website", "address")
    answer = {k: f.get(k) or ([] if k == "emails" else "") for k in keys} | {"title": "Chief Financial Officer"}
    answer["phones"] = [{"type": p["type"], "number": p["number"]} for p in f["phones"]]
    stub(monkeypatch, ui, answer)
    ui._ai_run(cid, ["read"])
    assert json.loads(ui.meta(cid)["ai_detail"]).get("applied")
    g = ui.store.get(cid)["fields"]
    assert g["photo"] == {"turn": 180} and g["boxes"]
    hist = [
        json.loads(d)
        for (d,) in ui.db().execute("SELECT detail FROM card_history WHERE card_id=? AND action='ai_checked'", (cid,))
    ]
    assert "photo" not in hist[0]["changed"]

    # a card from before photos were saved upright: its photo stays as it is, so no box may point into it
    old = ui.ingest(_jpg(G.card(4)), None, ".jpg", meta_kw={"batch": "turned-ai"})[0]
    p = os.path.join(ui.UP, ui.store.get(old)["image"])
    with open(p, "wb") as fh:
        fh.write(_jpg(G.card(4).rotate(180)))
    ui._ai_run(old, ["read"])
    assert json.loads(ui.meta(old)["ai_detail"]).get("applied")
    g = ui.store.get(old)["fields"]
    assert g["boxes"] == {} and "photo" not in g
