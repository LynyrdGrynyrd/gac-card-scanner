#!/bin/bash
# Score the reviewer corrections captured by the app (bench/corrections/gt.json + photos), then the full suite.
cd "$(dirname "$0")/.." || exit 1
if [ ! -s bench/corrections/gt.json ]; then echo "no reviewer corrections captured yet (bench/corrections/gt.json)"; fi
exec bash bench/run_all.sh
