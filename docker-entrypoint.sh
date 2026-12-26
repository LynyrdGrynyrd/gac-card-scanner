#!/bin/sh
# A command runs instead of the server: docker compose run --rm scanner python -m app.backup --list   (or --restore <file>)
if [ $# -gt 0 ]; then exec "$@"; fi
# Serve HTTPS when a certificate is mounted at /srv/gac/certs (see HANDOFF.md), otherwise plain HTTP.
# A certificate that is there but can't be read ends the start (2026-12): Python's own error did not say what to do, and plain
# http instead would send the sign-ins unencrypted without a word.
shut=""
for f in certs/cert.pem certs/key.pem; do if [ -e "$f" ] && [ ! -r "$f" ]; then shut="$f"; fi; done
if [ -d certs ] && [ ! -x certs ]; then shut=certs; fi
if [ -n "$shut" ]; then
  echo "HTTPS: the scanner did not start, because it may not read $shut. On the computer that runs Docker, in the folder with" >&2
  echo "docker-compose.yml, give it to the container's user, then start the scanner again:" >&2
  echo "   sudo chown 10001 $shut" >&2
  exit 1
fi
if [ -f certs/cert.pem ] && [ -f certs/key.pem ]; then
  exec python -m uvicorn app.main:app --host "${GAC_HOST:-0.0.0.0}" --port 8765 --ssl-certfile certs/cert.pem --ssl-keyfile certs/key.pem
fi
exec python -m uvicorn app.main:app --host "${GAC_HOST:-0.0.0.0}" --port 8765   # inside a container 0.0.0.0 is needed; publish the port on 127.0.0.1 only (docker-compose.yml)
