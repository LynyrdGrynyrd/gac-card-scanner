#!/bin/sh
# Restore a backup in the real container, with the commands from docker-compose.yml. The data folder is a volume there: it
# can't be renamed, and the scanner's user can't write next to it, so a restore that works on a PC can still fail here.
# Before that, one generated card is read with the text readers of the image.
# Needs Docker. Uses its own project name and deletes its volumes at the end; made-up data only.
#   docker compose build && tests/docker_restore.sh
set -eu
cd "$(dirname "$0")/.."
export COMPOSE_PROJECT_NAME=gac-restore-test
dc() { docker compose "$@"; }
trap 'dc down -v >/dev/null 2>&1 || true' EXIT
fail() { echo "FAILED: $1"; dc logs --tail 30; exit 1; }
healthy() {
  i=0
  until dc exec -T scanner curl -fsS http://localhost:8765/health >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 90 ] || fail "the scanner does not answer"; sleep 1
  done
}
data() { # one line: the notes on the cards, and the photos
  dc exec -T scanner python -c '
import os, sqlite3
c = sqlite3.connect("data/cards.db")
print([r[0] for r in c.execute("SELECT note FROM cards ORDER BY id")], sorted(os.listdir("data/uploads")))'
}
scan() {
  dc exec -T scanner python -c '
import sqlite3, sys, time
c = sqlite3.connect("data/cards.db", timeout=30)
c.execute("INSERT INTO cards(created, note, status) VALUES(?,?,?)", (time.time(), sys.argv[1], "needs_review"))
c.commit()
open(f"data/uploads/{sys.argv[1]}.jpg", "w").write(sys.argv[1])' "$1"
}

dc down -v >/dev/null 2>&1 # left by a run that was killed
dc up -d --no-build
healthy
# Asked from inside the container: without a sign-in, /api/scan answers only the computer it runs on.
read=$(dc exec -T scanner curl -fsS -F "image=@-;filename=card.jpg;type=image/jpeg" http://localhost:8765/api/scan <tests/cards/card1_left.jpg) ||
  fail "the card was not read"
for want in Delgado summitvalleybank '"engine":"ppocr+tesseract"'; do # the engine: both text readers took part
  case $read in *"$want"*) ;; *) echo "$read"; fail "the card was read without $want" ;; esac
done
echo "OK: a card was read in the container"
scan monday
want=$(data)
file=$(dc exec -T scanner python -m app.backup | tail -1)
scan tuesday
dc exec -T scanner rm data/uploads/monday.jpg
echo "backup:  $want"
echo "now:     $(data)"

if dc run --rm -T scanner python -m app.backup --restore "$(basename "$file")"; then fail "restored under a running scanner"; fi

dc stop scanner
dc run --rm -T scanner python -m app.backup --list | grep "2 cards " || fail "the backup is not in the list"
dc run --rm -T scanner python -m app.backup --restore "$(basename "$file")" || fail "not restored"
dc start scanner
healthy
got=$(data)
echo "after:   $got"
[ "$got" = "$want" ] || fail "the data is not what was backed up"
dc exec -T scanner sh -c 'ls data/before-restore-*/uploads/tuesday.jpg' || fail "the data from before the restore is gone"
echo "OK: restored in the container"
