#!/bin/bash
# Run all benchmarks; prints totals only (card details stay out of the shared temp folder). To see which cards are wrong:
# bench/eval_bench.py <gt.json> <photo folder> --show
cd "$(dirname "$0")/.." || exit 1
P=.venv/bin/python
echo "== basic synthetic"; $P tests/eval.py | grep OVERALL
echo "== synth2"; $P bench/eval_bench.py tests/synth2_gt.json tests/synth2 --totals
echo "== unseen"; $P bench/eval_bench.py tests/unseen_gt.json tests/unseen --totals
if [ -s bench/real_gt.json ]; then echo "== real"; $P bench/eval_bench.py bench/real_gt.json bench/real --totals; fi
if [ -s bench/corrections/gt.json ]; then echo "== corrections"; $P bench/eval_bench.py bench/corrections/gt.json bench/corrections --totals; fi
