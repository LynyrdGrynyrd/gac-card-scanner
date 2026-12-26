"""Build the portable pilot zip next to the project folder: ../gac-card-scanner-pilot.zip
It holds the files of the last commit and nothing else. Audit 2026-12: the script used to pack the whole folder minus a list
of exceptions, and a data folder moved aside by a restore (with real card photos) was not on that list."""

import os, subprocess, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "gac-card-scanner-pilot"
OUT = os.path.join(os.path.dirname(ROOT), NAME + ".zip")
EMPTY_DIRS = ["data/uploads", "data/exports"]


def git(*a):
    # no CRLF on Windows: the shell scripts in the zip must also run on a Mac
    r = subprocess.run(["git", "-C", ROOT, "-c", "core.autocrlf=false", *a], capture_output=True, text=True, check=True)
    return r.stdout.strip()


def main():
    try:
        top = git("rev-parse", "--show-toplevel")
    except (OSError, subprocess.CalledProcessError):
        top = None
    if not top or not os.path.samefile(top, ROOT):  # never fall back to packing whatever is in the folder
        return "Not built: this needs a git checkout of the scanner (only committed files go into the zip)."
    git("archive", "--format=zip", f"--prefix={NAME}/", "-o", OUT, "HEAD")
    with zipfile.ZipFile(OUT, "a", zipfile.ZIP_DEFLATED) as z:
        # round 11: the install knows which commit it was built from (shown in the footer and /health)
        z.writestr(f"{NAME}/COMMIT", git("rev-parse", "--short", "HEAD") + "\n")
        for e in EMPTY_DIRS:
            zd = zipfile.ZipInfo(f"{NAME}/{e}/")
            zd.external_attr = ((0o40755 & 0xFFFF) << 16) | 0x10
            z.writestr(zd, "")
        n = len(z.namelist())
    if git("status", "--porcelain", "--untracked-files=no"):
        print("Note: there are changes that are not committed; they are not in the zip.")
    print(f"Built {OUT}: {n} files, {os.path.getsize(OUT) / 1e6:.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
