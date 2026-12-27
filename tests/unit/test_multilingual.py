"""Language-assisted review uses optional local Tesseract packs and fictional cards."""

import io
import subprocess

import pytest
from PIL import Image

from app import multilingual as ml


def photo():
    buf = io.BytesIO()
    Image.new("RGB", (800, 500), "white").save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def tesseract(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setenv("GAC_LANGUAGE_DIR", str(tmp_path))
    ml._installed.cache_clear()

    def run(args, **kw):
        calls.append((args, kw))
        return subprocess.CompletedProcess(args, 0, b"Languages (4):\neng\njpn\nkor\nfra\n", b"")

    monkeypatch.setattr(ml.subprocess, "run", run)
    yield calls
    ml._installed.cache_clear()


def test_only_supported_packs_and_no_user_arguments(tesseract):
    for invalid in ("eng", "en", "jpn+eng", "--help", "../kor", ""):
        with pytest.raises(ValueError):
            ml.suggest(b"", invalid)
    assert not tesseract
    assert ml.languages() == ["jpn", "kor"]
    assert ml.languages() == ["jpn", "kor"]
    assert len(tesseract) == 1
    assert "--list-langs" in tesseract[0][0]


def test_unavailable_tesseract(tesseract, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("private location")

    monkeypatch.setattr(ml.subprocess, "run", missing)
    assert ml.languages() == []
    with pytest.raises(ValueError):
        ml.suggest(photo(), "jpn")


def test_bad_photo_does_not_reach_reader(tesseract):
    with pytest.raises(ValueError):
        ml.suggest(b"not a photo", "kor")
    assert len(tesseract) == 1


def test_process_errors_are_generic(tesseract, monkeypatch):
    assert ml.languages()

    def stalled(*args, **kwargs):
        raise subprocess.TimeoutExpired("private location", 30)

    monkeypatch.setattr(ml.subprocess, "run", stalled)
    with pytest.raises(RuntimeError) as err:
        ml.suggest(photo(), "kor")
    assert "private" not in str(err.value)


def test_native_script_reader_keeps_boxes_and_never_writes_a_photo(tesseract, monkeypatch):
    assert ml.languages()

    def reader(args, **kw):
        assert kw["timeout"] and kw["input"].startswith(b"\x89PNG")
        assert args[1:5] == ["stdin", "stdout", "-l", "jpn"]
        assert "tessedit_create_tsv=1" in args
        return subprocess.CompletedProcess(
            args,
            0,
            (
                "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
                "5\t1\t1\t1\t1\t1\t80\t25\t120\t40\t91.0\t株式\n"
                "5\t1\t1\t1\t1\t2\t202\t25\t100\t40\t95.0\t会社\n"
                "5\t1\t1\t1\t1\t3\t305\t25\t120\t40\t90.0\t青空\n"
                "5\t1\t1\t1\t1\t4\t900\t25\t160\t40\t93.0\t営業部\n"
            ).encode(),
            b"",
        )

    monkeypatch.setattr(ml.subprocess, "run", reader)
    result = ml.suggest(photo(), "jpn")
    assert {p["field"]: p["value"] for p in result} == {"company": "株式会社青空", "department": "営業部"}
    assert all(r["source"] == "Japanese" for r in result)
    for p in result:
        x, y, w, h = p["box"]
        assert 0 < x < x + w <= 1 and 0 < y < y + h <= 1


def proposals(language, *lines):
    return {r["field"]: r["value"] for r in ml._suggest([(s, [0, 0, 0.5, 0.1]) for s in lines], language)}


def test_japanese_and_english():
    result = proposals(
        "jpn",
        "㈱青空研究所",
        "商品企画部",
        "代表取締役",
        "服部 みのり",
        "Minori Hattori",
        "東京都中央区架空町１−５",
        "info@example.org",
    )
    assert result == dict(
        first_name="みのり",
        last_name="服部",
        company="(株)青空研究所",
        department="商品企画部",
        title="代表取締役",
        address="東京都中央区架空町1−5",
    )


def test_hangul_and_embedded_labels():
    assert proposals(
        "kor",
        "회사명: 가상전자",
        "성명: 이 나래",
        "부서: 국내사업팀",
        "직책: 대표이사",
        "주소: 서울특별시 가상구 다온로 123",
    ) == dict(
        first_name="나래",
        last_name="이",
        company="가상전자",
        department="국내사업팀",
        title="대표이사",
        address="서울특별시 가상구 다온로 123",
    )


def test_no_inferred_name_order_or_mixed_identity():
    assert proposals("jpn", "坂井春香", "look@example.org", "www.example.com") == {}
    assert proposals("kor", "新会社", "John Smith", "Acme Bank") == {}
    result = proposals("jpn", "取締役", "佐藤 葵", "森 光", "株式会社青空", "株式会社宇宙")
    assert result == {"title": "取締役"}


def test_suggestions_are_whole_visible_fields():
    assert proposals("kor", "㈜가상기술", "기술개발팀", "영업부장", "서 나래") == dict(
        first_name="나래", last_name="서", company="(주)가상기술", department="기술개발팀", title="영업부장"
    )
    assert proposals(
        "jpn", "会社名: <b>架空</b>", "部署: https://例.jp", "役職: " + "秘" * 400, "営業部", "営業部"
    ) == {"department": "営業部"}


def test_brand_needs_support_and_shared_column():
    boxes = [
        ("Riverwell", [0.1, 0.1, 0.35, 0.10]),
        ("株 式 会 社", [0.1, 0.22, 0.32, 0.09]),
        ("www.riverwell.example", [0.1, 0.7, 0.5, 0.08]),
    ]
    proposal = ml._suggest(boxes, "jpn")
    assert len(proposal) == 1 and proposal[0]["value"] == "Riverwell 株式会社"
    assert proposal[0]["box"] == [0.1, 0.1, 0.35, 0.21]
    assert not ml._suggest(boxes[:2], "jpn")
    boxes[1] = ("株式会社", [0.65, 0.22, 0.3, 0.09])
    assert not ml._suggest(boxes, "jpn")


def test_labelled_family_name_preserves_the_printed_boundary():
    assert proposals("kor", "성명：남궁 윤") == {"last_name": "남궁", "first_name": "윤"}
    assert not proposals("kor", "성명：남궁윤")


def test_install_verified_data_only(tmp_path, monkeypatch):
    import hashlib
    import runpy
    from pathlib import Path

    installer = runpy.run_path(str(Path(__file__).resolve().parents[2] / "packaging" / "fetch_languages.py"))
    install = installer["install"]
    monkeypatch.setitem(install.__globals__, "urlopen", lambda url, timeout: io.BytesIO(b"sample"))
    with pytest.raises(ValueError, match="SHA-256"):
        install(tmp_path, "jpn")
    assert not list(tmp_path.iterdir())
    monkeypatch.setitem(installer["SHA256"], "jpn", hashlib.sha256(b"sample").hexdigest())
    install(tmp_path, "jpn")
    target = tmp_path / "jpn.traineddata"
    assert target.read_bytes() == b"sample"
    target.write_bytes(b"different")
    with pytest.raises(ValueError, match="different"):
        install(tmp_path, "jpn")
    assert target.read_bytes() == b"different"


def test_paired_suggestion_benchmark_preserves_family_name_order(tmp_path, monkeypatch):
    import json

    from bench import eval_languages, eval_views

    for name in ("ref", "camera"):
        (tmp_path / name).write_bytes(name.encode())
    path = tmp_path / "views.json"
    path.write_text(
        json.dumps(
            [
                {
                    "reference": "ref",
                    "views": ["camera"],
                    "expected": {"name": ["森 葵"], "company": [], "emails": ["m@example.org"]},
                }
            ]
        ),
        encoding="utf-8",
    )

    def suggest(image, language):
        assert language == "jpn"
        if image == b"ref":
            return [{"field": "first_name", "value": "葵"}, {"field": "last_name", "value": "森"}]
        return [{"field": "company", "value": "株式会社青空"}]

    monkeypatch.setattr(ml, "suggest", suggest)
    result = eval_languages.score(eval_views.cases(path), "jpn")
    assert result["reference"]["name"]["exact"] == 1
    assert result["photos"]["name"]["lost"] == 1
    assert result["photos"]["company"]["false_fill"] == 1
    assert "emails" not in result["photos"] and "青空" not in str(result)
