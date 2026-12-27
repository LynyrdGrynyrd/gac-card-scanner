"""Paired ground truth must not silently count unknown fields, views or repeated cards."""

import json
import pytest
from bench import eval_views


def sample(tmp_path, **changes):
    for k in ("flat", "one", "two"):
        (tmp_path / k).write_bytes(k.encode())
    row = {
        "reference": "flat",
        "views": ["one", "two"],
        "expected": {
            "name": ["Sam Woods"],
            "phones": ["+1 (330) 555-0123 ext 7"],
            "title": [],
            "emails": ["sam@x.example", "s@x.example"],
            "website": ["x-y.example"],
        },
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps([dict(row, **changes)]))
    return path


def test_paired_counts_are_per_field_and_item(tmp_path):
    def scan(b, *, use_vlm):
        assert use_vlm is False
        f = {
            "first_name": "Sam",
            "last_name": "Woods",
            "phones": [{"number": "3305550123 x7"}],
            "emails": ["s@x.example", "SAM@x.example"],
            "company": "Label not supplied",
            "website": "https://www.x-y.example/",
        }
        if b == b"one":
            f.update(
                title="A slogan", phones=[{"number": "3305550123 x8"}], emails=["s@x.example"] * 2, website="xy.example"
            )
        if b == b"flat":
            f["last_name"] = "Wood"
        return {"fields": f}

    r = eval_views.score(eval_views.cases(sample(tmp_path)), scan)
    assert r["cards"] == 1 and r["photo_count"] == 2
    assert "company" not in r["photos"]
    assert r["reference"]["phones"]["exact"] == 1
    assert r["photos"]["name"]["gained"] == 2
    assert r["photos"]["phones"]["lost"] == r["photos"]["website"]["lost"] == 1
    assert r["photos"]["emails"]["recovered_items"] == 3
    assert r["photos"]["emails"]["expected_items"] == 4
    assert r["photos"]["title"] == {"absent": 2, "false_fill": 1}
    assert "example" not in json.dumps(r)


@pytest.mark.parametrize(
    "update",
    [
        {"views": []},
        {"views": ["one", "missing"]},
        {"views": ["../one"]},
        {"views": ["flat"]},
        {"expected": {}},
        {"expected": {"unknown": []}},
        {"expected": {"company": None}},
        {"expected": {"name": [""]}},
        {"expected": {"phones": ["oops"]}},
        {"expected": {"website": "a.example"}},
    ],
)
def test_bad_input_fails_before_scanning(tmp_path, update):
    with pytest.raises(ValueError):
        eval_views.cases(sample(tmp_path, **update))


def test_same_image_with_different_name_fails(tmp_path):
    path = sample(tmp_path)
    (tmp_path / "two").write_bytes(b"one")
    with pytest.raises(ValueError, match="Repeated image"):
        eval_views.cases(path)


def test_three_photos_score_whole_lists_and_count_harm(tmp_path):
    expected = {
        "title": [],
        "name": ["Sam Woods"],
        "emails": ["s@x.example", "sam@x.example"],
        "phones": ["3305550123 ext 7"],
    }
    (tmp_path / "three").write_bytes(b"three")
    path = sample(tmp_path, views=["one", "two", "three"], expected=expected)

    def scan(b, **kwargs):
        # The reference must have no vote. A second and third view point to an
        # incorrect phone extension, a correct email list and a spurious title.
        first = b in (b"flat", b"one")
        return {
            "fields": {
                "first_name": "Sam" if b != b"three" else "",
                "last_name": "Woods" if b != b"two" else "",
                "title": "" if first else "Slogan",
                "phones": [{"number": "3305550123 x7" if first else "3305550123 x8"}],
                "emails": [] if first else expected["emails"][::-1] if b == b"two" else expected["emails"],
            }
        }

    r = eval_views.score(eval_views.cases(path), scan)["three_photos"]
    assert r["cards"] == 1
    assert r["fields"]["name"]["changed"] == 0  # no consensus
    assert r["fields"]["emails"]["fixed"] == 1
    assert r["fields"]["phones"]["broken"] == 1
    assert r["fields"]["title"]["new_wrong"] == 1
    assert r["whole_first"] == r["whole_vote"] == 0
    assert "example" not in json.dumps(r)


def test_three_photos_exclude_short_groups_and_keep_first_over_two_blanks(tmp_path):
    rows = eval_views.cases(sample(tmp_path, expected={"title": ["Writer"]}))

    def scan(b, **kwargs):
        return {"fields": {"title": "Writer" if b == b"one" else ""}}

    assert eval_views.score(rows, scan)["three_photos"]["cards"] == 0
    (tmp_path / "three").write_bytes(b"three")
    rows[0][1].append(tmp_path / "three")
    result = eval_views.score(rows, scan)["three_photos"]
    assert result["whole_first"] == result["whole_vote"] == 1
