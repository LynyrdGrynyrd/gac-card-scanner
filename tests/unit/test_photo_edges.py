"""Prompt for a wider shot only with evidence that contact text runs off the original photo."""

import pytest

from app import ocr, ui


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
