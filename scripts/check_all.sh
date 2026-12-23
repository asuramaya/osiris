#!/usr/bin/env bash
# Every check this project has, on this computer: ruff, mypy, and the whole test suite in three
# parts at once. Run it before a merge into main. Ends with one line: passed or FAILED.
set -u
cd "$(dirname "$0")/.."
out="$(mktemp -d)"
.venv/bin/ruff check src tests > "$out/ruff" 2>&1 & pids=($!); names=(ruff)
.venv/bin/mypy src > "$out/mypy" 2>&1 & pids+=($!); names+=(mypy)
for part in 0 1 2; do
    find tests -name 'test_*.py' | sort | awk -v p="$part" 'NR % 3 == p' \
        | xargs .venv/bin/python -m pytest -q -n 4 -p no:cacheprovider > "$out/tests-$part" 2>&1 &
    pids+=($!); names+=("tests-$part")
done
failed=0
for i in "${!pids[@]}"; do
    if wait "${pids[$i]}"; then state=passed; else state=FAILED; failed=1; fi
    echo "${names[$i]}: $state. $(tail -n 1 "$out/${names[$i]}")"
    [ "$state" = passed ] || grep -E '^(FAILED|ERROR)|error' "$out/${names[$i]}" | cut -c1-300
done
echo "full output: $out"
if [ "$failed" = 0 ]; then echo "all checks passed on $(git rev-parse --short HEAD)"; else echo "checks FAILED"; fi
exit "$failed"
