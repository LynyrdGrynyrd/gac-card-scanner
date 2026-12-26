#!/bin/bash
# make_dmg.sh <App.app> <out.dmg>: drag-to-Applications disk image via hdiutil (no extra tools needed).
set -euo pipefail
APP="$1"; OUT="$2"; STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
cat > "$STAGE/READ ME FIRST.txt" <<'TXT'
1. Drag "GAC Card Scanner" onto the Applications folder.
2. Open "GAC Card Scanner" in Applications. macOS stops it the first time, because Apple has not checked this app.
   Close that message (don't choose "Move to Trash"). Then open System Settings > Privacy & Security, scroll down to
   Security and click "Open Anyway". The button is there for about an hour. Confirm with Open; macOS may ask for your
   Mac password. This is needed only once.
3. The scanner opens in its own window. Your data stays on this Mac:
   ~/Library/Application Support/GAC Card Scanner
TXT
rm -f "$OUT"
hdiutil create -volname "GAC Card Scanner" -srcfolder "$STAGE" -ov -format UDZO "$OUT"
rm -rf "$STAGE"; ls -la "$OUT"
