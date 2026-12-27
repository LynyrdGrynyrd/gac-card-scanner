"""Extra views may offer choices, but only the usual versioned Save may change a card."""

import io
from pathlib import Path
import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw

from app import comparison, reader


def photo(i):
    out = io.BytesIO()
    with Image.new("RGB", (540, 320), "white") as im:
        ImageDraw.Draw(im).rectangle((50 + i * 30, 80, 180 + i * 30, 200), fill="navy")
        im.save(out, "PNG")
    return out.getvalue()


def fields(**extra):
    return (
        dict(
            first_name="Cora",
            last_name="Mills",
            company="Pine Books",
            emails=["cora@pine.example"],
            phones=[{"type": "work", "number": "330-555-0131 x007"}],
        )
        | extra
    )


def test_votes_keep_sources_extensions_and_disagreements():
    scans = [
        fields(title="Reviewer", emails=["other@pine.example"], phones=[{"type": "work", "number": "3305550131 x008"}]),
        fields(title="Director", emails=["OTHER@pine.example"], phones=[{"type": "work", "number": "3305550131 x007"}]),
    ]
    res = comparison.compare(fields(), scans, set())
    assert {"field": "emails", "value": "other@pine.example", "photos": [2, 3]} in res["suggestions"]
    assert [o["value"] for o in res["suggestions"] if o["field"] == "title"] == ["Reviewer", "Director"]
    assert [o["photos"] for o in res["suggestions"] if o["field"] == "phones"] == [[2]]
    assert {"first_name", "last_name", "phones"} <= set(res["agreed"])


def test_protect_existing_lists_and_qr_and_never_use_empty_vote():
    old = fields(emails=["a@pine.example", "b@pine.example"], title="Director")
    other = fields(emails=["new@pine.example"], company="Other", title="")
    assert not comparison.compare(old, [other, other], {"company"})["suggestions"]


@pytest.mark.parametrize(
    "other",
    [
        fields(first_name="Colin"),
        fields(last_name="Lane"),
        fields(first_name="", last_name=""),
        fields(first_name="", emails=[]),
        fields(last_name="", emails=["wrong@pine.example"]),
    ],
)
def test_same_business_not_enough(other):
    with pytest.raises(HTTPException) as err:
        comparison.compare(fields(), [fields(), other], set())
    assert err.value.status_code == 409


@pytest.fixture
def pending(env):
    ui = env["ui"]
    store = env["store"]
    cid = store.add("test", "", fields(), "")
    name = f"review-front-{cid}.png"
    path = Path(ui.UP) / name
    path.write_bytes(photo(0))
    with ui.db() as db:
        db.execute("UPDATE cards SET image=? WHERE id=?", (name, cid))
    ui.set_meta(cid, batch=f"compare-{cid}")
    v = ui.card_version(store.get(cid))

    def submit(*photos, mode="photos", version=v, client="adm"):
        return env[client].post(
            f"/api/cards/{cid}/compare",
            data=dict(mode=mode, version=version),
            files=[("images", ("view.png", img, "image/png")) for img in photos],
        )

    return cid, submit, path


def test_compare_is_read_only_and_checks_scope_and_version(env, monkeypatch, pending):
    cid, submit, path = pending
    before = env["store"].get(cid)
    files = set(path.parent.iterdir())

    def scan(data, engine, use_vlm):
        assert not use_vlm
        return {"fields": fields(title="Director")}

    monkeypatch.setattr(env["ui"], "scan_limited", scan)
    assert submit(photo(1), client="rev2").status_code == 404
    assert submit(photo(1), version="outdated").status_code == 409
    r = submit(photo(1), photo(2))
    assert r.status_code == 200, r.text
    assert r.json()["suggestions"] == [{"field": "title", "value": "Director", "photos": [2, 3]}]
    assert "no-store" in r.headers["cache-control"]
    assert env["store"].get(cid) == before and set(path.parent.iterdir()) == files


@pytest.mark.parametrize(
    "photos", [[], [photo(0)], [photo(1), photo(1)], [b"not a card"], [photo(1), photo(2), photo(3)]]
)
def test_invalid_or_repeated_view(env, monkeypatch, pending, photos):
    _, submit, _ = pending
    monkeypatch.setattr(env["ui"], "scan_limited", lambda *a: {"fields": fields()})
    assert submit(*photos).status_code == 422


def test_card_changes_while_reading(env, monkeypatch, pending):
    cid, submit, _ = pending

    def scan(*args):
        env["store"].update(cid, fields=fields(company="Newer Business"))
        return {"fields": fields(title="Director")}

    monkeypatch.setattr(env["ui"], "scan_limited", scan)
    assert submit(photo(1)).status_code == 409


def test_retention_and_archived_cards(env, monkeypatch, pending):
    cid, submit, path = pending
    monkeypatch.setattr(reader, "run_review", lambda *a: pytest.fail("OCR should not run"))
    env["ui"].set_meta(cid, archived=1)
    assert submit(mode="alternatives").status_code == 409
    env["ui"].set_meta(cid, archived=0, image_deleted=12345)
    assert submit(mode="alternatives").status_code == 409


def test_reread_is_explicit_and_cannot_replace_qr(env, monkeypatch, pending):
    cid, submit, _ = pending
    env["ui"].set_meta(cid, field_sources='{"emails":"qr"}')

    def reread(data, mode):
        assert data == photo(0) and mode == "alternatives"
        return {
            "suggestions": [dict(field="company", value="Fir Books"), dict(field="emails", value="bad@example.com")]
        }

    monkeypatch.setattr(reader, "run_review", reread)
    r = submit(mode="alternatives")
    assert r.json()["suggestions"] == [dict(field="company", value="Fir Books")]
    assert env["store"].get(cid)["fields"]["company"] == "Pine Books"


def test_review_read_uses_limits(tmp_path, monkeypatch):
    from app import pipeline

    calls = []
    monkeypatch.setattr(reader, "_call", lambda args, data, **kw: calls.append((args, kw)))
    reader.run_review(b"raw", "alternatives")
    assert calls == [(["review", "alternatives"], {"mem_mb": reader.OCR_MEM_MB, "timeout": reader.OCR_TIMEOUT})]
    f = tmp_path / "front.png"
    f.write_bytes(photo(0))
    monkeypatch.setattr(pipeline, "scan", lambda *a, **kw: kw)
    assert reader._main(["review", str(f), "alternatives"]) == dict(use_vlm=False, review=True)


def test_crops_reference_the_correct_view_and_exclude_rotated_images():
    box = [0.05, 0.1, 0.8, 0.12]
    second = fields(emails=["other@pine.example"], boxes={"emails.0": box}, photo={"turn": 90})
    third = fields(emails=["other@pine.example"], boxes={"emails.0": box})
    (item,) = comparison.compare(fields(), [second, third], set())["suggestions"]
    assert item["photos"] == [2, 3] and item["crops"] == [{"photo": 3, "box": box}]


def test_optional_pack_mode_uses_installed_languages_only(env, monkeypatch, pending):
    from app import multilingual

    _, submit, _ = pending
    monkeypatch.setattr(multilingual, "languages", lambda: ["jpn"])
    assert env["adm"].get("/api/reading-languages").json() == {"languages": ["jpn"]}

    def reread(data, mode):
        assert mode == "jpn"
        return {"suggestions": [dict(field="company", value="株式会社青葉")]}

    monkeypatch.setattr(reader, "run_review", reread)
    assert submit(mode="jpn").json()["suggestions"][0]["value"] == "株式会社青葉"
    assert submit(mode="kor").status_code == 422
    assert submit(mode="other").status_code == 422
