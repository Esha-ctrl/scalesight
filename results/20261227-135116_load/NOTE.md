# Rerun of two sleep-affected tests

Copied from `results/20261226-211954_load`. The laptop slept on battery from 03:01 to 12:06 on 2026-12-27
(Windows System log, events 42 and 1), during two express_pg_js tests:

- `GET /health`, repeat 3: stopped as generator_limited at 12 rps (first two repeats reached 473 rps).
- `GET /todos`, repeat 1: broke at 1 rps with p95 2600 ms (the same endpoint measured ~500 ms at 1 rps after waking).

Both lines were left out of `express_pg_js/tests.jsonl` here and rerun with `--resume`. Every other test is
copied unchanged. The original folder is untouched.
