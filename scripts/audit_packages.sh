#!/bin/bash
# Known security holes in the pinned packages:  scripts/audit_packages.sh requirements.lock.txt [more lists]
# Needs pip-audit (the version is in .github/workflows). Prints a table per list. Ends with 1 when there are any, and with
# 2 when a list could not be checked. CI, the release and the weekly check all call this file, so a hole that is accepted
# here is accepted in all three.
set -euo pipefail
# CVE-2026-137940 (Pillow ImageMath): no fixed Pillow exists yet and nothing here uses ImageMath (searched app and installed
# packages, 2026-12-25). Remove the exception once a fixed Pillow is out; look again by 2027-01-31.
accepted=(--ignore-vuln CVE-2026-137940)
names=$(mktemp)
trap 'rm -f "$names"' EXIT
found=0
for list in "$@"; do
  # Only name==version: pip-audit skips a package that this computer would not install ("; sys_platform == 'win32'"), but the
  # Windows and Mac apps carry it. The lists name every package, also the indirect ones, so --no-deps looks at all of them.
  grep -oE '^[A-Za-z0-9._-]+==[^ ;\]+' "$list" >"$names" || { echo "No packages in $list" >&2; exit 2; }
  if ! table=$(pip-audit -r "$names" --no-deps --disable-pip --progress-spinner off --format markdown "${accepted[@]}"); then
    [ -n "$table" ] || { echo "$list could not be checked" >&2; exit 2; } # pip-audit ends with 1 for that too
    printf '%s\n' "$table"
    found=1
  fi
done
exit "$found"
