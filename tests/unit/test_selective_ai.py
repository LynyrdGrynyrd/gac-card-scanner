"""An OCR-only plan and paired replay must select the same cards, without using the answers."""

import json
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import uuid

import pytest
from test_reading_score import _approve, mine  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench"))
import eval_bench as bench
import score_my_cards as score


GOOD = {
    "first_name": "Nina",
    "last_name": "Winslow",
    "company": "Roseglass LLC",
    "title": "Director",
    "phones": [{"type": "work", "number": "216-555-0152 ext. 71"}],
    "emails": ["nina@roseglass.example"],
    "website": "roseglass.example",
}
SHORT = [{"type": "work", "number": "216-555-0152"}]


def test_home_phone_read_as_work_is_a_contact_error():
    expected = GOOD | {"phones": [GOOD["phones"][0] | {"type": "home"}]}
    result, stats = score._result(GOOD, expected, set())
    assert not result["phones"] and not result["Contact"] and not result["Whole"]
    assert stats["unmarked"] == 1
    assert bench.judge(expected, expected)["phones"] == "right"


@pytest.fixture
def batch(monkeypatch, tmp_path):
    from app import pipeline, vlm

    # Each pair holds changes from the correct contact for the OCR and assisted readings.
    changes = [
        ({"last_name": "Winslowe", "needs_review": ["name"]}, {}),  # fix kept
        ({"phones": SHORT}, {}),  # no warning about the absent extension, fix missed
        ({}, {"emails": ["wrong@roseglass.example"], "vlm_fields": {"emails": "changed"}}),  # break avoided
        ({"photo": {"note": "clipped"}}, {"phones": SHORT, "vlm_fields": {"phones": "changed"}}),  # break kept
        ({"title": "Editor", "needs_review": ["title"]}, {}),  # contact correct, whole card wrong
        ({"phones": []}, {}),  # missing number, fix kept
        ({"sources": {"qr": "vcard"}}, {}),
    ]
    folder = tmp_path / "uploads"
    folder.mkdir()
    records, calls = [], []
    for i in range(len(changes)):
        path = folder / f"private-{i}.png"
        path.write_bytes(bytes([i]))
        records.append({"image": path.name, "gt": GOOD})
    (tmp_path / "gt.json").write_text(json.dumps({r["image"]: GOOD for r in records}), encoding="utf-8")

    def read(data, *, use_vlm, vlm_result=None):
        assert not use_vlm
        fields = changes[data[0]][int(vlm_result is not None)]
        return {"fields": GOOD | fields, "text": "private text"}

    def extract(data, text):
        calls.append(data[0])
        return GOOD

    monkeypatch.setattr(pipeline, "scan", read)
    monkeypatch.setattr(vlm, "extract", extract)
    return records, calls


def test_replay_reports_fixes_missed_and_breaks_avoided_even_when_the_net_is_zero(batch, tmp_path, capsys, monkeypatch):
    records, calls = batch
    times = iter(t for i in range(6) for t in (10 * i, 10 * i + i + 1))
    monkeypatch.setattr(score, "time", SimpleNamespace(perf_counter=lambda: next(times)))
    assert score.compare_ai(tmp_path, records) == 0
    text = capsys.readouterr().out
    assert calls == list(range(6))  # one call per non-QR front even for the policy replay
    assert "Comparable photos 6   QR skipped 1" in text
    assert "Would call AI 3   Would avoid 3 of 6" in text
    assert "Correct contacts 4   Whole cards right 3   Unmarked wrong or extra values 1" in text
    assert "AI contact fixes kept 2   Missed 1" in text
    assert "Correct OCR contacts broken 1   Breaks avoided 1" in text
    assert "would avoid 10.0s" in text  # 2 + 3 + 5 seconds on the three skipped calls
    assert not any(v in text for v in ("Nina", "Winslow", "roseglass", "private", str(tmp_path)))


def test_ocr_only_preflight_never_calls_the_model_and_reports_the_blind_spots(batch, tmp_path, capsys):
    _, calls = batch
    args = [str(tmp_path / "gt.json"), str(tmp_path / "uploads"), "--plan-ai", "--require-complete"]
    assert bench.main(args) == 0
    text = capsys.readouterr().out
    assert "Would call AI 3   Would avoid 3 of 6" in text
    assert "QR skipped 1" in text
    assert "Incorrect contacts 1   Unmarked wrong or extra values 1" in text
    assert not calls and "private" not in text and "Winslow" not in text
    assert bench.main([*args, "--only", "private-6.png"]) == 0
    assert "No eligible non-QR cards" in capsys.readouterr().out


def test_failed_pairs_do_not_count_as_avoided_calls(batch, tmp_path, monkeypatch, capsys):
    from app import vlm

    records, _ = batch
    monkeypatch.setattr(vlm, "extract", lambda data, text: {"_error": "private"} if data == b"\x01" else GOOD)
    assert score.compare_ai(tmp_path, records, missing=1) == 1
    text = capsys.readouterr().out
    assert "Would call AI 3   Would avoid 2 of 5" in text
    assert "AI contact fixes kept 2   Missed 0" in text
    assert "Missing photos 1" in text and "AI failures 1" in text and "private" not in text


@pytest.mark.parametrize("extra", [["--vlm"], ["--vlm-live"], []])
def test_preflight_refuses_model_inputs_before_opening_files(extra, monkeypatch, capsys):
    if not extra:
        monkeypatch.setenv("OCR_ENGINE", "ollama")
    with pytest.raises(SystemExit) as err:
        bench.main(["--plan-ai", *extra])
    assert err.value.code == 2 and "OCR only" in capsys.readouterr().err


def test_local_preflight_needs_no_model_and_creates_no_copies(env, mine, monkeypatch, tmp_path):  # noqa: F811
    from app import vlm

    copy, local_score, out = mine
    label = "planning " + uuid.uuid4().hex
    ids, names = _approve(env, 1, label)
    copy(label)
    monkeypatch.setattr(vlm, "available", lambda: pytest.fail("no helper required"))
    monkeypatch.setattr(vlm, "extract", lambda *args: pytest.fail("no helper calls"))
    rc, text = local_score(label, "--plan-ai")
    assert rc == 0 and "Would call AI 0   Would avoid 1 of 1" in text
    assert "Incorrect contacts 1" in text and "No AI calls made" in text
    assert names[0] not in text and not out.exists()
    rc, text = local_score(label, "--plan-ai", "--json")
    report = json.loads(text)
    assert rc == 0 and report["mode"] == "plan-ai" and report["scored"] == 1
    assert "selective" not in report and "ai" not in report
    assert names[0] not in text and not out.exists()
    (tmp_path / "data" / "uploads" / env["store"].get(ids[0])["image"]).unlink()
    rc, text = local_score(label, "--plan-ai")
    assert rc == 2 and "Missing photos 1" in text and not out.exists()
    rc, text = local_score(label, "--plan-ai", "--json")
    empty = json.loads(text)
    assert rc == 2 and empty["scored"] == 0 and empty["excluded"]["missing"] == 1
    assert all(v == 0 for v in empty["ocr"].values())


def test_json_contains_only_agreed_aggregates_for_comparable_cards(batch, tmp_path):
    records, _ = batch
    output = io.StringIO()
    assert score.compare_ai(tmp_path, records, missing=2, other=3, json_file=output) == 1
    assert json.loads(output.getvalue()) == {
        "schema": "gac-reading-v1",
        "mode": "compare-ai",
        "scored": 6,
        "printed": 42,
        "excluded": {"qr": 1, "missing": 2, "read_failed": 0, "ai_failed": 0, "other": 3},
        "ocr": {"right": 38, "whole": 2, "contact": 3, "unmarked": 1, "checked_right": 1},
        "ai": {"right": 40, "whole": 4, "contact": 4, "unmarked": 0, "checked_right": 0},
        "selective": {"right": 39, "whole": 3, "contact": 4, "unmarked": 1, "checked_right": 0},
        "plan": {"calls": 3, "avoided": 3, "incorrect_contacts_skipped": 1, "unmarked_skipped": 1},
    }


def test_paired_json_reserves_stdout_for_totals_even_for_reader_debug_prints(env, mine, monkeypatch):  # noqa: F811
    from app import pipeline, vlm

    copy, local_score, out = mine
    label = "paired JSON " + uuid.uuid4().hex
    _, names = _approve(env, 1, label)
    copy(label)

    def read(data, **kw):
        print("debug", names[0], "private")
        return {"text": "private", "fields": GOOD}

    monkeypatch.setattr(pipeline, "scan", read)
    monkeypatch.setattr(vlm, "available", lambda: True)
    monkeypatch.setattr(vlm, "_local", lambda: True)
    monkeypatch.setattr(vlm, "extract", lambda *args: GOOD)
    rc, text = local_score(label, "--compare-ai", "--json")
    report = json.loads(text)
    assert rc == 0 and report["scored"] == 1 and report["mode"] == "compare-ai"
    assert report["ocr"] == report["ai"] == report["selective"]
    assert not out.exists() and not any(value in text for value in ("private", names[0], label, "Winslow"))


def test_json_with_the_ordinary_copying_modes_is_rejected(monkeypatch, capsys):
    monkeypatch.setattr(score, "installed_data", lambda: pytest.fail("must stop before opening the scanner data"))
    with pytest.raises(SystemExit) as err:
        score.main(["--json"])
    assert err.value.code == 2 and "requires --plan-ai or --compare-ai" in capsys.readouterr().err
