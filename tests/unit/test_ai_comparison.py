"""Compare exactly the same scanned fronts with and without the optional local helper."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench"))
import score_my_cards as score


@pytest.fixture
def examples(tmp_path, monkeypatch):
    from app import pipeline, vlm

    folder = tmp_path / "uploads"
    folder.mkdir()
    original = {
        "first_name": "Adria",
        "last_name": "Meyer",
        "company": "Fictional Studio",
        "emails": ["am@studio.example"],
        "phones": [{"type": "work", "number": "216 555 0135 ext 4"}],
    }
    records = []
    for n in range(5):
        photo = folder / f"secret-{n}.png"
        photo.write_bytes(bytes([n]))
        records.append({"gt": original, "image": photo.name})

    def scan(data, *, use_vlm, vlm_result=None):
        assert use_vlm is False
        f = dict(original)
        if data == b"\0" and vlm_result is None:
            f["last_name"] = "Myer"
        if data == b"\1" and vlm_result is not None:
            f["phones"] = [{"type": "work", "number": "216 555 0135"}]
            f["vlm_fields"] = {"phones": "changed"}
        if data == b"\2":
            f["sources"] = {"qr": "vcard"}
        return {"fields": f, "text": "printed words"}

    def extract(data, text):
        assert data != b"\2" and text == "printed words"
        if data == b"\3":
            return {"_error": "private value"}
        if data == b"\4":
            raise TimeoutError("private value")
        return original

    monkeypatch.setattr(pipeline, "scan", scan)
    monkeypatch.setattr(vlm, "extract", extract)
    return tmp_path, records


def test_net_zero_still_reports_the_gain_and_the_loss(examples, capsys):
    folder, records = examples
    assert score.compare_ai(folder, records[:3]) == 0
    out = capsys.readouterr().out
    assert "Comparable photos 2" in out and "QR skipped 1" in out
    rows = {parts[0]: parts[1:] for parts in map(str.split, out.splitlines()) if parts}
    assert rows["last_name"] == ["1", "2", "1", "0"]
    assert rows["phones"] == ["2", "1", "0", "1"]
    assert rows["Contact"] == rows["Whole"] == ["1", "1", "1", "1"]
    assert "Unmarked wrong or extra values" in out
    assert all(word not in out for word in ["Adria", "Myer", "secret", "216", "studio.example", str(folder)])
    assert len(list(folder.rglob("*"))) == 6


def test_incomplete_pairs_do_not_inflate_the_result(examples, capsys):
    folder, records = examples
    (folder / "uploads" / records[1]["image"]).unlink()
    assert score.compare_ai(folder, records) == 1
    out = capsys.readouterr().out
    assert "Comparable photos 1" in out and "AI failures 2" in out and "Missing photos 1" in out
    assert "private value" not in out
    assert score.compare_ai(folder, records[2:3]) == 2


@pytest.mark.parametrize("assisted", [False, True])
def test_read_failure_does_not_lose_other_pairs(examples, capsys, monkeypatch, assisted):
    from app import pipeline

    folder, records = examples
    scan = pipeline.scan

    def read(data, *, use_vlm, vlm_result=None):
        if data == b"\0" and (vlm_result is not None) == assisted:
            raise ValueError("private photo")
        return scan(data, use_vlm=use_vlm, vlm_result=vlm_result)

    monkeypatch.setattr(pipeline, "scan", read)
    assert score.compare_ai(folder, records[:2]) == 1
    text = capsys.readouterr().out
    assert "Comparable photos 1" in text and "Read failures 1" in text and "private photo" not in text
    assert score.compare_ai(folder, records[:1]) == 2


def test_no_model_as_the_ocr_baseline(monkeypatch, capsys):
    monkeypatch.setenv("OCR_ENGINE", "ollama")
    monkeypatch.setattr(score, "installed_data", lambda: pytest.fail("must stop before touching scanner data"))
    with pytest.raises(SystemExit) as exc:
        score.main(["--compare-ai"])
    assert exc.value.code == 2 and "OCR_ENGINE" in capsys.readouterr().err
