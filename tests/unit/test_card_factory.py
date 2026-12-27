"""Ground truth must match the print, even where the simulated readers disagree."""

import json
from itertools import combinations

import pytest
from PIL import Image, ImageFont

from bench import card_factory as factory
from bench import eval_views


def test_replay_does_not_depend_on_count_or_previous_generation():
    first = list(factory.iter_cards(count=3, seed=8))
    assert first != list(factory.iter_cards(count=3, seed=9))
    assert first == list(factory.iter_cards(count=6, seed=8))[:3]


def test_template_and_contact_identifiers_never_cross_splits():
    sets = []
    for split in factory.SPLITS:
        cards = list(factory.iter_cards(64, split=split))
        labels = [c["expected"] for c in cards]
        sets.append(
            [
                {c["id"] for c in cards},
                {c["family"] for c in cards},
                {e.rsplit("@", 1)[1] for d in labels for e in d["emails"]},
                *({v.casefold() for d in labels for v in d[field]} for field in ("name", "company", "phones")),
            ]
        )
    for a, b in combinations(sets, 2):
        for left, right in zip(a, b, strict=True):
            assert left and right and left.isdisjoint(right)
    assert set.union(*(s[1] for s in sets)) == set(factory.LAYOUTS)


@pytest.mark.parametrize("language", factory.LANGUAGES)
def test_printed_values_in_all_families_have_non_overlapping_slots(language):
    for split, (families, *_) in factory.SPLITS.items():
        for card in factory.iter_cards(count=2 * len(families), language=language, split=split):
            expected = card["expected"]
            assert set(expected) == eval_views.FIELDS
            assert all(address.endswith(".example.com") for address in expected["emails"])
            assert all("555-01" in number for number in expected["phones"])
            for k, v in expected.items():
                visible = [p["text"] for p in card["printed"] if p["field"] == k]
                if k == "company" and visible:
                    visible = [" ".join(visible)]
                assert sorted(v) == sorted(visible)
            boxes = [p["box"] for p in card["printed"]]
            for x, y, w, h in boxes:
                assert 0 < x < x + w < 1 and 0 < y < y + h < 1
            for (x, y, w, h), (a, b, c, d) in combinations(boxes, 2):
                assert x + w <= a or a + c <= x or y + h <= b or b + d <= y
            if language in factory.NATIVE:
                assert expected["name"][0].split()[0] in factory.SURNAMES[language]


def test_alternate_readings_can_be_missing_wrong_or_in_any_position():
    positions = set()
    cases = set()
    for card in factory.iter_cards(150):
        truth = card["expected"]
        if not truth["company"]:
            cases.add("no company")
        if sum(line["field"] == "company" for line in card["printed"]) > 1:
            cases.add("split")
        if not truth["emails"]:
            cases.add("no email")
        if len(truth["emails"]) > 1:
            cases.add("multiple")
        for p, line in zip(card["printed"], card["lines"], strict=True):
            assert "field" not in line
            if p["field"] == "emails":
                assert line["readings"] == [line["text"], *line["second"]]
                matches = [i for i, v in enumerate(line["readings"]) if v == p["text"]]
                if len(matches) == 1:
                    positions.add(matches[0])
                if not matches:
                    cases.add("all wrong")
    assert cases == {"split", "no company", "multiple", "no email", "all wrong"}
    assert positions == {0, 1, 2}


def test_output_works_with_paired_benchmark_and_all_photos_keep_card_in_frame(tmp_path):
    dest = tmp_path / "sample"
    factory.generate(dest, count=1, seed=2027, split="test", language="en")
    expected, files = eval_views.cases(dest / "views.json")[0]
    assert expected["name"] and len(files) == 4
    card = json.loads((dest / "records.jsonl").read_text(encoding="utf-8"))
    assert {r["profile"] for r in card["photos"]} == {"ambient", "glare", "shadow"}
    with Image.open(files[0]) as reference:
        assert reference.format == "PNG"
        for i, (p, meta) in enumerate(zip(files[1:], card["photos"], strict=True)):
            assert p.name == meta["file"]
            with Image.open(p) as photo:
                assert photo.format == "JPEG"
                assert (meta["width"], meta["height"]) == photo.size
                assert all(0 < x < photo.width and 0 < y < photo.height for x, y in meta["corners"])
            if i == 0:
                assert factory.capture(reference, card["id"], i)[0] == p.read_bytes()
    with pytest.raises(FileExistsError):
        factory.generate(dest, count=1, seed=2027, split="test", language="en")


def test_missing_script_font_never_creates_a_labeled_image_of_boxes(tmp_path, monkeypatch):
    def absent(*a, **kw):
        raise OSError("missing")

    monkeypatch.setattr(ImageFont, "truetype", absent)
    factory._font.cache_clear()
    folder = tmp_path / "japanese"
    args = {"out": folder, "count": 3, "seed": 43, "split": "validation", "language": "ja"}
    with pytest.raises(ValueError, match="Noto Sans CJK"):
        factory.generate(**args)
    assert not folder.exists()
    factory.generate(**args, transcripts_only=True)
    assert not (folder / "views.json").exists()
    assert len((folder / "records.jsonl").read_text(encoding="utf-8").splitlines()) == 3


@pytest.mark.parametrize("count,views", [(0, 1), (1, -1)])
def test_refuse_an_empty_benchmark(tmp_path, count, views):
    with pytest.raises(ValueError):
        factory.generate(tmp_path / "bad", count, 2027, "train", "en", views)


def test_latin_card_can_use_pillows_embedded_font(monkeypatch):
    truetype = ImageFont.truetype

    def embedded_only(font, *args, **kwargs):
        if isinstance(font, str):
            raise OSError("no installed fonts")
        return truetype(font, *args, **kwargs)

    monkeypatch.setattr(ImageFont, "truetype", embedded_only)
    factory._font.cache_clear()
    try:
        for language in ("en", "es", "fr"):
            card = next(factory.iter_cards(language=language))
            with factory.render(card) as ref:
                assert ref.size == factory.LAYOUTS[card["family"]][0]
    finally:
        factory._font.cache_clear()
