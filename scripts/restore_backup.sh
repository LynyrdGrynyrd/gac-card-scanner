#!/bin/sh
# Restore a scanner backup.  Usage:  scripts/restore_backup.sh [backups/gac-backup-YYYYmmdd-HHMMSS.tgz]
# Without an argument it lists the backups.  STOP THE SCANNER FIRST (close its window / stop the service).
# The backup is unpacked and checked completely before anything changes. The current data is kept as
# <data folder>.before-restore-<time>: it holds contact details, so delete it once the cards are checked. The uploaded
# MC Trade contacts export (never in a backup) stays. In Docker: see docker-compose.yml.
set -e
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
if [ -z "$1" ]; then "$PY" -m app.backup --list; echo "Usage: $0 <backup file>"; exit 1; fi
[ -f "$1" ] || { echo "No such backup: $1"; exit 1; }
"$PY" -m app.backup --verify "$1" >/dev/null || { echo "The backup is damaged: not restored."; exit 1; }
if [ -z "$GAC_RESTORE_YES" ]; then
  printf "Restore %s over the data in %s? The current data is kept in a folder next to it. Type YES: " \
    "$1" "$("$PY" -c 'from app import backup; print(backup.data_dir())')"; read ans
  [ "$ans" = "YES" ] || { echo "Not restored."; exit 1; }
fi
exec "$PY" -m app.backup --restore "$1"
