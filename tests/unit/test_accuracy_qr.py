"""Audit 2026-10: QR vCard parsing (values get 0.99 confidence and skip the AI check, so they have to be right)."""

from app import qr


def _v(*lines, nl="\r\n"):
    return qr.parse_vcard(nl.join(("BEGIN:VCARD", "VERSION:3.0") + lines + ("END:VCARD",)))


def test_unescapes_commas_semicolons_and_backslashes():
    f = _v(
        "N:Smith;John;;;", "ORG:Smith\\, Jones & Co\\;Legal;Litigation", "TITLE:Partner\\, Trial Group", "NOTE:x\\\\y"
    )
    assert (f["first_name"], f["last_name"]) == ("John", "Smith")
    assert f["company"] == "Smith, Jones & Co;Legal" and f["department"] == "Litigation"
    assert f["title"] == "Partner, Trial Group"


def test_adr_components_by_position_us():
    f = _v("N:Smith;John", "ADR;TYPE=WORK:;;200 S Main St;Akron;OH;44308;USA")
    assert f["address"] == "200 S Main St, Akron, OH 44308"


def test_adr_po_box_and_extended():
    f = _v("N:Smith;John", "ADR:PO Box 12;Suite 400;200 S Main St;Akron;OH;44308;United States")
    assert f["address"] == "200 S Main St, Suite 400, PO Box 12, Akron, OH 44308"


def test_adr_non_us_keeps_country_and_escaped_newline():
    f = _v("N:Weber;Anna", "ADR:;;Hauptstr. 5\\nHinterhaus;Berlin;;10115;Germany")
    assert f["address"] == "Hauptstr. 5, Hinterhaus, Berlin, 10115, Germany"


def test_folded_lines_are_joined():
    f = _v(
        "N:Smith;John",
        "ADR;TYPE=WORK:;;200 S Main St;Akr",
        " on;OH;44308;USA",
        "EMAIL:john.smith@acme",
        "\texample.com",
    )
    assert f["address"] == "200 S Main St, Akron, OH 44308"
    assert f["emails"] == ["john.smith@acmeexample.com"]
    f = _v("N:Smith;John", "TITLE:Vice", "  President", nl="\n")
    assert f["title"] == "Vice President"


def test_quoted_printable_and_charset():
    f = _v(
        "N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:M=C3=BCller;J=C3=BCrgen",
        "ORG;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:B=C3=A4ckerei =",
        "M=C3=BCller GmbH",
    )
    assert (f["first_name"], f["last_name"]) == ("Jürgen", "Müller")
    assert f["company"] == "Bäckerei Müller GmbH"
    f = _v("N;CHARSET=ISO-8859-1;ENCODING=QUOTED-PRINTABLE:M=FCller;Anna", "TITLE;CHARSET=BOGUS:Chef")
    assert f["last_name"] == "Müller" and f["title"] == "Chef"


def test_phone_types_uri_values_groups_and_urls():
    f = _v(
        "N:Smith;John",
        "TEL;TYPE=CELL:330-555-0103",
        "TEL;type=fax:330-555-0102",
        "TEL;VALUE=uri;TYPE=work:tel:+1-330-555-0101",
        "item1.EMAIL;type=INTERNET:John@Acme.com",
        "URL:http\\://acme.com",
    )
    assert [(p["type"], p["number"]) for p in f["phones"]] == [
        ("mobile", "330-555-0103"),
        ("fax", "330-555-0102"),
        ("work", "+1-330-555-0101"),
    ]
    assert f["emails"] == ["john@acme.com"] and f["website"] == "http://acme.com"


def test_fn_fallback_keeps_compound_surname():
    f = _v("FN:Pieter van der Meer", "EMAIL:p@x.nl")
    assert (f["first_name"], f["last_name"]) == ("Pieter", "van der Meer")


def test_mecard_unescape():
    f = qr.parse_vcard("MECARD:N:Smith,John;ORG:Smith\\; Sons;TEL:3305550101;EMAIL:j@s.com;;")
    assert (f["first_name"], f["last_name"]) == ("John", "Smith") and f["company"] == "Smith; Sons"


def _qr_photo(text):
    import io, qrcode

    b = io.BytesIO()
    qrcode.make(text).save(b, "PNG")
    return b.getvalue()


def test_decode_reads_a_qr_code_from_a_photo():
    text = "BEGIN:VCARD\r\nVERSION:3.0\r\nN:Doe;Jane\r\nEMAIL:jane@example.com\r\nEND:VCARD"
    assert qr.decode(_qr_photo(text)) == [text]


def test_decode_searches_for_qr_codes_only(monkeypatch):
    """2026-11: with every barcode type on, the search took longer than the OCR on a phone photo that has no code."""
    import zxingcpp

    seen, real = [], zxingcpp.read_barcodes
    monkeypatch.setattr(zxingcpp, "read_barcodes", lambda im, **kw: seen.append(kw.get("formats")) or real(im, **kw))
    assert qr.decode(_qr_photo("https://example.com")) == ["https://example.com"]
    assert seen and all(f == zxingcpp.barcode_formats_from_str("QRCode,MicroQRCode,RMQRCode") for f in seen)


def test_small_soft_code_on_a_photographed_card():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    name = "s2_27_logo-band_light_photo.jpg"
    expected = json.loads((root / "synth2_gt.json").read_text(encoding="utf-8"))[name]
    (text,) = qr.decode((root / "synth2" / name).read_bytes())
    found = qr.parse_vcard(text)
    for field in ("first_name", "last_name", "emails", "phones"):
        assert found[field] == expected[field]


def test_retry_does_not_allocate_a_crop_for_large_or_blank_images():
    from PIL import Image

    assert qr._code_crop(Image.new("L", (1000, 800), 255)) is None
    assert qr._code_crop(Image.new("L", (2001, 2000))) is None


def test_readable_codes_skip_enlargement(monkeypatch):
    import pytest
    from PIL import Image

    data = _qr_photo("https://example.com")
    monkeypatch.setattr(Image.Image, "resize", lambda *a, **kw: pytest.fail("unnecessary enlargement"))
    assert qr.decode(data) == ["https://example.com"]
