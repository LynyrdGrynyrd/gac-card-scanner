"""Contact codes carrying phone extensions must round-trip through review and export."""

import pytest

from app import mctrade_export, qr


def card(*numbers):
    rows = [f'TEL;VALUE=uri;TYPE="work,voice":{n}' for n in numbers]
    return qr.parse_vcard("\r\n".join(["BEGIN:VCARD", "VERSION:4.0", "N:Pike;Leo;;;", *rows, "END:VCARD"]))


BASE = "+1-202-555-0190"


def work(number):
    return {"number": number, "type": "work"}


@pytest.mark.parametrize("uri", ["tel:+1-202-555-0190;ext=024", "TEL:+1-202-555-0190;EXT=024"])
def test_rfc6350_tel_extension_is_preserved_through_merge_and_export(uri):
    v = card(uri)
    assert v["phones"] == [work(BASE + " x024")]
    f = {"phones": [work("202-555-0190 ext. 024")]}
    qr.merge(f, v)
    assert len(f["phones"]) == 1
    assert mctrade_export.phone(f["phones"][0]["number"]) == "202-555-0190 x024"
    assert qr.carries(v, f, "phones")


@pytest.mark.parametrize(
    "s", [";ext=", ";ext=12abc", ";ext=1234567", ";ext=12;ext=13", ";ext=12;phone-context=demo.example"]
)
def test_unknown_or_incomplete_parameters_remain_intact(s):
    assert card("tel:" + BASE + s)["phones"] == [work(BASE + s)]


def test_different_extensions_on_one_switchboard_are_distinct():
    v = card("tel:" + BASE + ";ext=310", "tel:" + BASE + ";ext=311")
    f = {"phones": [work(BASE + " x312")]}
    qr.merge(f, v)
    assert f["phones"] == [work(BASE + " x310"), work(BASE + " x311"), work(BASE + " x312")]
    assert f["confidence"]["phones"] == 0.5
    assert not qr.carries(v, f, "phones")


@pytest.mark.parametrize("printed,encoded", [(BASE, "tel:" + BASE + ";ext=310"), (BASE + " x310", "tel:+12025550190")])
def test_extension_on_one_source_is_retained(printed, encoded):
    f = {"phones": [work(printed)]}
    qr.merge(f, card(encoded))
    assert f["phones"] == [work(BASE + " x310")]


def test_repeated_plain_number_does_not_duplicate_the_printed_extension():
    f = {"phones": [work(BASE + " x310")]}
    qr.merge(f, card("tel:" + BASE, "tel:" + BASE))
    assert f["phones"] == [work(BASE + " x310")]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("plain", [BASE, "+12025550190"])
def test_plain_cell_and_fax_extension_keep_their_own_labels(reverse, plain):
    v = card("tel:" + plain, "tel:" + BASE + ";ext=310")
    v["phones"][0]["type"] = "mobile"
    v["phones"][1]["type"] = "fax"
    if reverse:
        v["phones"].reverse()
    f = {"phones": [{"type": "fax", "number": BASE + " x310"}]}
    qr.merge(f, v)
    assert f["phones"] == v["phones"]
    assert f["confidence"]["phones"] == 0.99


@pytest.mark.parametrize("reverse", [False, True])
def test_plain_code_entry_cannot_claim_an_extra_printed_extension(reverse):
    v = card("tel:" + BASE + ";ext=310", "tel:" + BASE)
    if reverse:
        v["phones"].reverse()
    fax = {"type": "fax", "number": BASE + " x310"}
    mobile = {"type": "mobile", "number": BASE + " x312"}
    f = {"phones": [fax, mobile]}
    qr.merge(f, v)
    assert f["phones"] == ([work(BASE), fax, mobile] if reverse else [fax, work(BASE), mobile])
    assert f["confidence"]["phones"] == 0.5
    assert not qr.carries(v, f, "phones")


@pytest.mark.parametrize("reverse", [False, True])
def test_printed_plain_number_matches_exact_code_entry_before_any_extension(reverse):
    v = card("tel:" + BASE + ";ext=310", "tel:+12025550190")
    if reverse:
        v["phones"].reverse()
    printed = {"type": "fax", "number": "202-555-0190"}
    f = {"phones": [printed]}
    qr.merge(f, v)
    extension = work(BASE + " x310")
    assert f["phones"] == ([printed, extension] if reverse else [extension, printed])
    assert f["confidence"]["phones"] == 0.99


def test_explicit_cell_and_fax_labels_cannot_fill_each_others_extension():
    v = card("tel:+12025550190")
    v["phones"][0]["type"] = "mobile"
    fax = {"type": "fax", "number": BASE + " x310"}
    f = {"phones": [fax]}
    qr.merge(f, v)
    assert f["phones"] == [v["phones"][0], fax]
    assert f["confidence"]["phones"] == 0.5


def test_duplicate_code_entry_does_not_mask_a_disagreement():
    f = {"phones": [work(BASE + " x310")]}
    uri = "tel:" + BASE + ";ext=311"
    qr.merge(f, card(uri, uri))
    assert f["phones"] == [work(BASE + " x311"), work(BASE + " x310")]
    assert f["confidence"]["phones"] == 0.5


def test_mobile_extensions_one_digit_apart_are_not_fuzzy_matches():
    v = card("tel:" + BASE + ";ext=200")
    v["phones"][0]["type"] = "mobile"
    f = {"phones": [{"type": "mobile", "number": BASE + " x201"}]}
    qr.merge(f, v)
    assert [p["number"] for p in f["phones"]] == [BASE + " x200", BASE + " x201"]
    assert not qr.carries(v, f, "phones")


def test_readable_contact_code_round_trip():
    import io

    import qrcode

    text = "\r\n".join(
        ["BEGIN:VCARD", "VERSION:4.0", "FN:Leo Pike", "TEL;VALUE=uri:tel:" + BASE + ";ext=031", "END:VCARD"]
    )
    out = io.BytesIO()
    qrcode.make(text).save(out, "PNG")
    (decoded,) = qr.decode(out.getvalue())
    assert qr.parse_vcard(decoded)["phones"] == [work(BASE + " x031")]
