"""Install the optional local OCR packs. Run manually, never from a scan or a build."""

import argparse
import hashlib
import os
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/"
SHA256 = {
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "jpn": "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d",
    "kor": "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2",
}


def install(folder, language):
    expected = SHA256[language]
    target = folder / f"{language}.traineddata"
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            raise ValueError(f"{target} already exists with different contents. Choose a separate folder.")
        return
    for attempt in range(4):
        try:
            with urlopen(URL + target.name, timeout=45) as response:
                data = response.read(5_000_000)
            break
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{target.name} failed its SHA-256 check. No model installed from this download.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(data)
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(os.getenv("GAC_LANGUAGE_DIR") or Path.home() / ".gac-card-scanner" / "languages"),
    )
    parser.add_argument("--language", choices=("jpn", "kor", "both"), default="both")
    args = parser.parse_args()
    # The Korean reader uses a separate English model for mixed Latin brands.
    packs = {"jpn": ("jpn",), "kor": ("eng", "kor"), "both": ("eng", "kor", "jpn")}
    for code in packs[args.language]:
        try:
            install(args.directory, code)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"Could not install {code}. {exc}\n")
        print(f"{code}.traineddata verified")
    print(f"Installed in {args.directory}. Restart the scanner to activate the packs.")


if __name__ == "__main__":
    main()
