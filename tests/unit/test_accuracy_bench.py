"""Audit 2026-10 (Codex F12): the benchmark comparator is honest, reports skipped photos and can gate on a minimum."""

import importlib.util, json, os
import pytest

_P = os.path.join(os.path.dirname(__file__), "..", "..", "bench", "eval_bench.py")


@pytest.fixture(scope="module")
def eb():
    spec = importlib.util.spec_from_file_location("eval_bench_t", _P)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_unicode_names_do_not_collapse(eb):
    assert eb.n("山田") != eb.n("佐藤") and eb.n("山田") != ""
    assert eb.n("Straße") == eb.n("STRASSE") and eb.n("ＡＢＣ") == eb.n("abc")
    assert eb.n("www.Acme.com") == eb.n("acme.com")


def test_phone_comparison_full_digits(eb):
    assert eb.ph_eq("330-555-0101", "+1 (330) 555-0101")
    assert not eb.ph_eq("+44 20 7946 0958", "+49 20 7946 0958")  # same 9-digit tail, different country
    assert not eb.ph_eq("330-555-0101", "331-555-0101")
    assert eb.ph_eq("330-555-0101 x12", "+1 330 555 0101 ext. 12") and not eb.ph_eq("330-555-0101 x12", "330-555-0101")


def test_emails_exact_and_lists_one_to_one(eb):
    g = {
        "emails": ["Jo.Smith@acme.com"],
        "phones": [{"type": "work", "number": "330-555-0101"}, {"type": "mobile", "number": "330-555-0101"}],
    }
    f = {
        "emails": ["jo.smith@acme.com"],
        "phones": [{"type": "work", "number": "330-555-0101"}, {"type": "work", "number": "330-555-0102"}],
    }
    r = eb.compare(f, g)
    assert r["emails"] and not r["phones"], "one found number must not satisfy two expected ones"
    assert not eb.compare({"emails": ["josmith@acme.com"], "phones": []}, {"emails": ["jo.smith@acme.com"]})["emails"]


def test_missing_photos_reported_and_thresholds(eb, tmp_path, monkeypatch, capsys):
    from app import pipeline

    (tmp_path / "a.jpg").write_bytes(b"x")
    gt = {
        "a.jpg": {"first_name": "Jo", "last_name": "Smith", "emails": ["jo@acme.com"], "phones": []},
        "gone.jpg": {"first_name": "X"},
    }
    p = tmp_path / "gt.json"
    p.write_text(json.dumps(gt))
    monkeypatch.setattr(
        pipeline,
        "scan",
        lambda data, use_vlm=None, vlm_result=None: {
            "fields": {
                "first_name": "Jo",
                "last_name": "Smyth",
                "emails": ["jo@acme.com"],
                "phones": [],
                "confidence": {},
            }
        },
    )
    assert eb.main([str(p), str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "SKIPPED 1 card(s): photo missing" in out and "gone.jpg" in out
    assert eb.main([str(p), str(tmp_path), "--min", "first_name=1", "--min", "last_name=1"]) == 1
    assert "BELOW THRESHOLD: last_name 0 < 1" in capsys.readouterr().out
    assert eb.main([str(p), str(tmp_path), "--min-overall", "95"]) == 1
    assert eb.main([str(p), str(tmp_path), "--min-overall", "80"]) == 0
    assert eb.main([str(p), str(tmp_path), "--only=gone.jpg"]) == 2


def test_contact_gate_counts_extensions_and_type_together(eb, tmp_path, monkeypatch, capsys):
    from app import pipeline

    golden = {"first_name": "Ian", "last_name": "Hale", "phones": [{"number": "330 555 0156 x42", "type": "work"}]}
    (tmp_path / "test.png").write_bytes(b"example")
    gt = tmp_path / "gt.json"
    gt.write_text(json.dumps({"test.png": golden}))
    got = dict(golden)
    monkeypatch.setattr(pipeline, "scan", lambda *a, **kw: {"fields": got})
    args = [str(gt), str(tmp_path), "--min-contacts", "1", "--totals"]
    assert eb.main(args) == 0
    got["needs_review"] = ["name"]
    assert eb.main([*args, "--max-checked-right", "1"]) == 1
    assert "correct with a Check 2 > 1" in capsys.readouterr().out
    assert eb.main([*args, "--max-checked-right", "2"]) == 0
    del got["needs_review"]
    for phone in ({"number": "330 555 0156", "type": "work"}, {"number": "330 555 0156 x42", "type": "fax"}):
        got["phones"] = [phone]
        assert eb.main(args) == 1
        out = capsys.readouterr().out
        assert "contact matches 0 < 1" in out and "test.png" not in out


def test_a_new_footer_renders_the_department_in_the_answer_key(monkeypatch):
    import random
    from PIL import ImageDraw

    path = os.path.join(os.path.dirname(_P), "..", "tests", "gen_synth2.py")
    spec = importlib.util.spec_from_file_location("synthetic_cards", path)
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    monkeypatch.setattr(generator, "random", random.Random(71))
    printed = []
    draw = ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kw):
        printed.append(text)
        return draw(self, xy, text, *args, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", capture)
    card = dict(
        first_name="Alva",
        last_name="Singh",
        cred="",
        company="Beacon Arts",
        title="Manager",
        department="Operations",
        emails=["alva@example.org"],
        phones=[],
        address="1 Main St, Kent, OH 44240",
        website="example.org",
    )
    for legacy in [True, False]:
        printed.clear()
        im, _ = generator.render(4, card, "footer-row", "light", legacy_footer=legacy)
        im.close()
        assert ("Operations" in printed) == (not legacy)
