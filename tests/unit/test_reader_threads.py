"""Check the native thread settings at the point the capped reader actually starts."""

import os, types

import pytest

from app import reader


INTRA = "ORT_INTRA_OP_NUM_THREADS"
INTER = "ORT_INTER_OP_NUM_THREADS"


@pytest.mark.parametrize(
    "mode, settings, expected",
    [
        ("ocr", {}, ("2", "1")),
        ("ocr", {"OCR_THREADS": "1"}, ("1", "1")),
        ("ocr", {"OCR_THREADS": "0"}, ("0", "1")),  # native automatic sizing
        ("ocr", {"OCR_THREADS": "3", INTRA: "4", INTER: "2"}, ("4", "2")),
        ("photo", {"OCR_THREADS": "1"}, (None, None)),
    ],
)
def test_thread_limits_are_local_to_each_ocr_worker(monkeypatch, mode, settings, expected):
    for name in ("OCR_THREADS", INTRA, INTER):
        monkeypatch.delenv(name, raising=False)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)

    def capture(argv, **kwargs):
        env = kwargs["env"]
        assert (env.get(INTRA), env.get(INTER)) == expected
        assert env["OPENBLAS_NUM_THREADS"] == env["OMP_NUM_THREADS"] == "1"
        raise reader.ReaderError("recorded")

    monkeypatch.setattr(reader, "subprocess", types.SimpleNamespace(**vars(reader.subprocess) | {"Popen": capture}))
    with pytest.raises(reader.ReaderError, match="recorded"):
        reader._call([mode, ""], b"")
    assert os.getenv(INTRA) == settings.get(INTRA)
    assert os.getenv(INTER) == settings.get(INTER)
