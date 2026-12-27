"""Spot cut-off contact details and keep a reviewer's corrections through export."""

import pytest

from app import ocr, readcheck, ui


def near_edge(text, y=0.25):
    return dict(text=text, box=[0.58, y, 0.4, 0.05])


def test_multiple_cut_lines_need_a_retake():
    lines = [near_edge(s, y / 10) for y, s in enumerate(("Dana Fo", "Direct 330-55", "Mobile 216-", "dana@"), 1)]
    assert ocr._clipped(lines)
    assert "four corners" in ui.PHOTO_NOTES["clipped"]


def test_one_address_lost_its_last_letter_at_the_edge():
    lines = [dict(text="alex@river.co", box=[0.56, 0.3, 0.438, 0.05]), dict(text="www.river.com")]
    assert ocr._clipped(lines)
    lines[0]["box"][0] = 0.4
    assert not ocr._clipped(lines)


@pytest.mark.parametrize("last", ["alex@river.co", "www.river.com", "Direct 216 555 0134", "@studio"])
def test_alignment_alone_is_not_clipping(last):
    assert not ocr._clipped([near_edge("Dana Fox", 0.05), near_edge("Manager", 0.15), near_edge(last)])


def test_several_incomplete_contacts_just_inside_the_edge_need_a_wider_photo():
    lines = [
        {"text": text, "second": [text], "box": [0.65, i / 10, 0.30, 0.07]}
        for i, text in enumerate(("Director of Sal", "Division of Acc", "Cell (216)", "dfox@ri", "www.ri"), 1)
    ]
    assert ocr._clipped(lines)
    assert not ocr._clipped(lines[:3])
    assert not ocr._clipped([dict(l, box=[0.25, 0.2, 0.30, 0.07]) for l in lines])
    f = {"title": "Director of Sal", "department": "Division of Acc", "company": "River Group"}
    readcheck.apply(f, [lines], clipped=True)
    assert set(f["needs_review"]) == {"title", "department"}
    clean = {"title": "Director of Sal"}
    readcheck.apply(clean, [lines], clipped=True, skip={"title"})
    assert not clean.get("needs_review")


def test_an_extension_label_without_its_digits_is_not_a_confirmed_number():
    for suffix in (" ext.", " ext:", " x", " ex", " Extension"):
        text = "Direct 216-555-0131" + suffix
        f = {"phones": [{"type": "work", "number": "216-555-0131"}]}
        readcheck.apply(f, [[{"text": text, "second": [text]}]])
        assert "phones" in f["needs_review"] and f["phone_note"] == "extension"
        assert f["phones"][0]["number"] == "216-555-0131"
    for text in ("216-555-0131", "216-555-0131 Executive", "216-555-0131 x 31", "Other 330-555-0182 ext"):
        f = {"phones": [{"type": "work", "number": "216-555-0131"}]}
        readcheck.apply(f, [[{"text": text, "second": [text]}]])
        assert not f.get("phone_note")


def test_extra_number_in_crop_needs_a_check_but_must_not_be_added():
    phone = {"type": "work", "number": "330-555-0172", "valid": True}
    extra = {"type": "mobile", "number": "216-555-0198", "valid": True}
    lines = [{"text": phone["number"], "second": [phone["number"]]}]
    crop = [*lines, {"text": extra["number"], "second": [extra["number"]]}]
    f = {"phones": [phone]}
    readcheck.apply(f, [lines, crop], {"phones": [phone, extra]})
    assert f["phone_note"] == "number" and "phones" in f["needs_review"]
    assert f["phones"] == [phone]
    for alt in (dict(extra, valid=False), dict(phone, number="+1 330 555 0172")):
        clean = {"phones": [phone]}
        readcheck.apply(clean, [lines, crop], {"phones": [phone, alt]})
        assert not clean.get("phone_note") and not clean.get("needs_review")
    clean = {"phones": [phone]}
    readcheck.apply(clean, [lines, crop], {"phones": [phone, extra]}, skip={"phones"})
    assert not clean.get("phone_note") and not clean.get("needs_review")


def _review_card(env, batch, **fields):
    from test_app import mk

    cid = mk(env["ui"], env["store"], **fields)
    env["ui"].set_meta(cid, batch=batch, batch_label=batch)
    return cid


def test_phone_explanation_clears_on_confirmation(env):
    cid = _review_card(
        env,
        "review-confirmed-extension",
        phones=[{"type": "work", "number": "216-555-0128"}],
        phone_note="extension",
        needs_review=["phones"],
    )

    def notes():
        detail = env["rev"].get(f"/api/cards/{cid}").json()
        return [item["text"] for item in detail["attention"] if item.get("field") == "phones"]

    assert ui.PHONE_NOTES["extension"] in notes()
    env["ui"].set_meta(cid, field_sources='{"phones":"confirmed:rev"}')
    assert ui.PHONE_NOTES["extension"] not in notes()


def test_missing_contact_is_listed_only_once_and_points_to_the_right_field(env):
    for fields, target in [({"phones": []}, "phones"), ({"emails": [], "needs_review": ["emails"]}, "emails")]:
        cid = _review_card(env, "review-missing-" + target, **fields)
        detail = env["rev"].get(f"/api/cards/{cid}").json()
        item = next(i for i in detail["attention"] if i["code"] in ("low", "missing"))
        assert item["field"] == target
        assert item["text"] == f"Missing: {ui.LABEL[target]}. Check the photo."
        if target == "emails":
            assert "emails" in detail["low"]  # keep the Check on the field


def test_corrected_extension_and_mailbox_reach_all_three_export_previews(env):
    import csv, io
    from openpyxl import load_workbook

    batch = "review-clipped-contact"
    cid = _review_card(
        env,
        batch,
        first_name="Tessa",
        last_name="Fielding",
        company="Brook Glass",
        website="brookglass.example.com",
        emails=["tessafielding@brookglass.example.com"],
        phones=[{"type": "work", "number": "216-555-0162"}],
        needs_review=["phones", "emails"],
        phone_note="extension",
    )
    email = "tessa.fielding@brookglass.example.com"
    number = "216-555-0162 x864"
    updated = {"phones": [{"type": "work", "number": "216-555-0162 ext. 864"}], "emails": [email]}
    assert env["rev"].post(f"/api/cards/{cid}", json={"fields": updated}).status_code == 200
    d = env["rev"].get(f"/api/cards/{cid}").json()
    assert not set(d["low"]) & {"phones", "emails"}
    assert all(i["text"] != ui.PHONE_NOTES["extension"] for i in d["attention"])
    approval = env["rev"].post(f"/api/cards/{cid}", json={"status": "approved", "crm_action": "create_new"})
    assert approval.status_code == 200, approval.text

    def preview(kind):
        q = {"status": "approved_new", "batch": batch, "preview": 1}
        r = env["adm"].get(f"/api/export/{kind}", params=q)
        assert r.status_code == 200 and r.headers["X-Preview"] == "1"
        return r.content

    row = next(csv.DictReader(io.StringIO(preview("csv").decode("utf-8-sig"))))
    assert (row["work_phone"], row["email"]) == (number, email)
    lines = preview("vcf").decode().splitlines()
    assert f"TEL;TYPE=WORK,VOICE:{number}" in lines and f"EMAIL;TYPE=INTERNET:{email}" in lines
    wb = load_workbook(io.BytesIO(preview("xlsx")), read_only=True)
    try:
        header, values = wb.active.values
        assert (values[header.index("IndWorkPhone")], values[header.index("IndEmail")]) == (number, email)
    finally:
        wb.close()


def test_crop_edges_do_not_trigger_a_warning_on_the_whole_photo(monkeypatch):
    from PIL import Image
    from io import BytesIO

    buf = BytesIO()
    Image.new("RGB", (400, 240), "white").save(buf, format="PNG")
    monkeypatch.setattr(ocr, "crop_card", lambda im: (im, True))
    monkeypatch.setattr(ocr, "hybrid_segments", lambda im: [])
    monkeypatch.setattr(ocr, "arrange", lambda *a, **kw: [])
    monkeypatch.setattr(ocr, "_photo_note", lambda *a: None)
    monkeypatch.setattr(
        ocr,
        "_finish",
        lambda *a: {"lines": [near_edge(s, y / 10) for y, s in enumerate(("Dana Fo", "Tel 216", "dana@"), 1)]},
    )
    assert ocr.hybrid_ocr(buf.getvalue())["photo"]["note"] == "clipped"
    assert not ocr.hybrid_ocr(buf.getvalue(), crop=True)["photo"].get("note")
