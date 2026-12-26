"""Downloads the language data of the bundled Tesseract (English, and the direction of the text) and checks it.
python packaging/fetch_tessdata.py <folder>

Both came from whatever the Tesseract installer or Homebrew offered on the day of the release. These are the same files as in
version 0.4.15. Other ones read cards differently, so change them only with the accuracy checks (bench/README.md)."""

import hashlib, os, subprocess, sys

URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/"
SHA256 = {
    "eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "osd.traineddata": "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff",
}


def download(url, sha256, path):
    # curl uses the certificates of the system; a freshly installed Python on a Mac may have none
    subprocess.run(["curl", "-fsSL", "--retry", "5", "-o", path, url], check=True)
    with open(path, "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    if got != sha256:
        os.remove(path)
        sys.exit(f"{os.path.basename(path)}: wrong checksum {got}, expected {sha256}")
    print(f"{os.path.basename(path)} OK", flush=True)


def main(folder):
    os.makedirs(folder, exist_ok=True)
    for name, sha256 in SHA256.items():
        download(URL + name, sha256, os.path.join(folder, name))


if __name__ == "__main__":
    main(sys.argv[1])
