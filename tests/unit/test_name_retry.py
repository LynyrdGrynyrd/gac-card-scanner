"""Fictional examples of difficult type. A mailbox by itself must never supply a name."""

import io

import pytest
from PIL import Image

from app import name_retry, ocr, pipeline, qr


def line(text, alternative):
    return {"text": text, "second": [alternative], "box": [0.1, 0.2, 0.7, 0.1]}


def page(name, other, login="nora.roberts"):
    mail = f"{login}@river.example"
    lines = [line(name, other), line(mail, mail)]
    return {"engine": "ppocr+tesseract", "text": "River LLC\n" + name + "\nPresident\n" + mail, "lines": lines}


def card(name, login="nora.roberts"):
    first, last = name.split()
    return {"first_name": first, "last_name": last, "emails": [login + "@river.example"], "confidence": {"name": 0.9}}


def test_a_second_render_needs_independent_support(monkeypatch):
    f = card("Nora RoLerts")
    lines = page("Nora RoLerts", "Nora Roborts")["lines"]
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["Nora Roberts", "Nora Robert", "Noah Roberts"])
    name_retry.apply(f, lines, [], b"image")
    assert (f["first_name"], f["last_name"]) == ("Nora", "Roberts")
    assert f["confidence"]["name"] < 0.6 and "name" in f["needs_review"]
    f = card("Nora RoLerts")
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["Nora Robert", "Nora Roleris"])
    name_retry.apply(f, lines, [], b"image")
    assert f["last_name"] == "RoLerts"


def test_two_readers_on_the_crop_resolve_one_missing_character_without_rereading(monkeypatch):
    f = card("Nora Ayes", "nhayes")
    full = page("Nora Ayes", "Nora Oayes", "nhayes")
    crop = page("Nora Hayes", "Nora Hayes", "nhayes")
    monkeypatch.setattr(name_retry, "_reread", lambda *a: pytest.fail("Already enough evidence"))
    name_retry.apply(f, full["lines"], crop["lines"], b"image")
    assert f["last_name"] == "Hayes" and "name" in f["needs_review"]


def test_an_initial_cannot_choose_a_first_name_alone(monkeypatch):
    f = card("Xora Roberts", "nroberts")
    lines = page("Xora Roberts", "Xara Robarts", "nroberts")["lines"]
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["Nora Roberts", "Nola Roberts"])
    name_retry.apply(f, lines, [], b"image")
    assert f["first_name"] == "Xora"
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["Nora Roberts, MBA", "Nora Roberts"])
    name_retry.apply(f, lines, [], b"image")
    assert f["first_name"] == "Nora" and "name" in f["needs_review"]


@pytest.mark.parametrize(
    "name,other,login",
    [
        ("Nora Roberts", "Nora RoBerts", "nora.roberts"),
        ("Nora Roberts", "Nora Roberts", "nora.robert"),
        ("Nora Roberts", "Nora Robetts", "office"),
        ("Nora Roberts", "Nora Robetts", "june.smith"),
        ("Noëlla Roberts", "Noella Roberts", "noella.roberts"),
        ("Nora Jones-Roberts", "Nora Roberts", "nora.roberts"),
    ],
)
def test_clean_and_unrelated_cards_need_no_more_work(monkeypatch, name, other, login):
    f = card(name, login)
    lines = page(name, other, login)["lines"]
    monkeypatch.setattr(name_retry, "_reread", lambda *a: pytest.fail("unnecessary retry"))
    name_retry.apply(f, lines, [], b"image")
    assert f == card(name, login)


def test_retry_is_bounded_and_uses_the_correct_image(monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (500, 350), "black").save(buf, format="PNG")
    seen = []

    def recognize(images):
        assert len(images) <= 6 and all(im.width <= 2048 and im.height <= 96 for im in images)
        seen.append(len(images))
        return ["Nora Roberts"] * len(images)

    monkeypatch.setattr(ocr, "_read_batch", recognize)
    assert name_retry._reread(buf.getvalue(), [0.01, 0.55, 0.95, 0.02], False)
    assert len(seen) == 1
    monkeypatch.setattr(ocr, "crop_card", lambda _: (None, False))
    assert not name_retry._reread(buf.getvalue(), [0.1, 0.4, 0.8, 0.06], True)
    assert len(seen) == 1


def test_pipeline_preserves_the_original_reading_and_respects_qr(monkeypatch):
    monkeypatch.setattr(ocr, "run_ocr", lambda *_: page("Xora Roberts", "Xara Robarts"))
    monkeypatch.setattr(ocr, "hybrid_ocr", lambda *a, **k: None)
    monkeypatch.setattr(qr, "decode", lambda _: [])
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["Nora Roberts", "Nora Roberts"])
    f = pipeline.scan(b"photo", use_vlm=False)["fields"]
    assert f["first_name"] == "Nora" and f["auto_fixed"]["first_name"] == "Xora Roberts"
    assert "name" in f["needs_review"]
    monkeypatch.setattr(qr, "decode", lambda _: ["BEGIN:VCARD\nVERSION:3.0\nN:Fox;Emma;;;\nFN:Emma Fox\nEND:VCARD"])
    monkeypatch.setattr(name_retry, "_reread", lambda *a: pytest.fail("authority is the QR code"))
    f = pipeline.scan(b"photo", use_vlm=False)["fields"]
    assert f["first_name"] == "Emma" and f["last_name"] == "Fox"
    assert "first_name" not in f["auto_fixed"]


@pytest.mark.parametrize(
    ("name", "printed", "conflict", "login"),
    [
        ("Leah Ng", "Leah Ng", "Leah Ong", "leah.ong"),
        ("Nora Roberts", "Dr. Nora Roberts", "Nora Robarts", "nora.robarts"),
        ("Nora Roberts", "Nora A. Roberts", "Nora Robarts", "nora.robarts"),
        ("Nora Roberts", "Nora Roberts", "Nora Robarts", "nora.robarts"),
    ],
)
def test_a_clear_name_anywhere_on_the_card_wins_over_another_mailbox(monkeypatch, name, printed, conflict, login):
    f = card(name, login)
    lines = [line(conflict, conflict), *page(printed, printed, login)["lines"]]
    monkeypatch.setattr(name_retry, "_reread", lambda *args: pytest.fail("no second pass needed"))
    name_retry.apply(f, lines, [], b"image")
    assert f == card(name, login)


def test_a_suggested_login_from_cleanup_does_not_corroborate_a_name(monkeypatch):
    f = card("Nora RoLerts")
    monkeypatch.setattr(name_retry, "_reread", lambda *a: pytest.fail("missing independent login"))
    name_retry.apply(f, [line("Nora RoLerts", "Nora Roberts")], [], b"image")
    assert f == card("Nora RoLerts")


def test_the_name_must_be_a_word_and_only_a_qr_name_is_exempt():
    f = card("Ann Burns", "ann.burns")
    f["sources"] = {"qr": "vcard"}
    pipeline.mark_read_changes(f, "Planning Office\nXnn Burns\nann.burns@river.example", qr_fields={"company"})
    assert f["auto_fixed"]["first_name"] == "Xnn Burns"


def test_an_initial_cannot_rewrite_unrelated_letters(monkeypatch):
    f = card("Davic Willis", "dwills")
    lines = page("Davic Willis", "Daric Willis", "dwills")["lines"]
    monkeypatch.setattr(name_retry, "_reread", lambda *a: ["David Wills", "David Wills"])
    name_retry.apply(f, lines, [], b"image")
    assert f == card("Davic Willis", "dwills")
