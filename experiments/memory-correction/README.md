# Memory correction decision experiment

This repository-only experiment uses the [frozen fixtures](../../datasets/memory-correction/README.md) on ZeroClaw 21873db6e. The [Rust worker](../../crates/zeroclaw-kernel/examples/memory_eval/main.rs) is an example target. The production CLI, tool set and database schema stay unchanged.

## Offline verification

Use Python 3.10+ with jsonschema 4.18+ and the repository Rust toolchain. Build from the repository root. The offline Cargo command requires the dependencies in the local cache.

```sh
cargo build --locked --offline --no-default-features -p zeroclaw-kernel --example memory_eval
python -B experiments/memory-correction/test_offline.py
python -B experiments/memory-correction/run.py --suite all --rounds 1 --out ../offline-check
python -B experiments/memory-correction/controls.py --binary target/debug/examples/memory_eval
```

On Windows the binary ends in `.exe`. For a custom build directory use the same `CARGO_TARGET_DIR` when running Python, or pass `--binary`. Results require a new directory outside the dataset. A focused three-round check uses `--suite evaluation --case P02-001 --case N05-001`. The default suite is calibration. Available selectors include `--suite variants`, `--arms CD`, `--rounds 3`, `--seed 12607`, `--timeout 120` and `--temperature 0`.

Every job has a fresh process, temporary database, random loopback credential and isolated memory grants. All setup writes occur before the first snapshot. The worker checks physical record identity, owner, content, privacy, category, pinning, session, namespace, tenant, replacement links and vector presence against a second snapshot. Only the fixture uses a synthetic private principal. The agent sees authorized results through normal retrieval.

Offline responses are derived from fixture labels to exercise both branches of the grader. They include fixed token counts. Hybrid uses deterministic 32-dimensional character counts to exercise the embedding service and SQLite vector path. Neither the scores, the counts nor the timing estimates real model behavior. The control suite deliberately requests incorrect operations and checks for the expected rejection or grading failure.

## Execution and grading

| Arm | Experiment |
| --- | --- |
| A | Original store schema and description with simulated execution |
| B | Same schema with an instruction to recall and reuse the old key |
| C | Optional paired correction fields on store |
| D | Ordinary store plus a separate correction tool requiring both fields |
| E | Runtime consolidation using a fixed reply and atomic fact extraction |
| F | Same input plus the saved-fact list and local exact-match suppression |

A to D use the real agent tool loop, native dispatcher, scoped registration, noninteractive approval for the experimental allowlist and a recording observer. The simulated tool applies proposals to an in-memory projection. Explicit retrieval continues reading the initial snapshot. A later recall cannot verify an uncommitted proposal. The user-visible simulated results are never delivered to an actual chat channel.

E and F use the channel trigger and real consolidation extraction, candidate search and deduplication. A recording memory adapter intercepts writes including Daily rows. F adds the saved facts to the extraction request only. Local filtering marks exact matches at the proposed write boundary. Empty receipts leave the prompt unchanged. The fixed receipt is a controlled input, independent of the main agent's success. No production write or reopening semantics are tested here.

[Grading](grading.py) separates retrieval, tool dispatch, target and body selection, simulated outcome and independent facts. For the formal split use the [annotation guide](../../datasets/memory-correction/annotation-guide.md). E can emit duplicate facts and A/B can overwrite history even on a passing scripted check. These outcomes are reported separately. Undispatched requests, failed tools, empty replies and missing targets are failures. Live cases with valid structure remain pending semantic review. Never interpret a pending review as a pass.

## Output

- `session.json` records settings, workload, binary and source digests, fixture version, planned and completed counts, and external request usage.
- `results.jsonl` contains detailed local traces, including synthetic fixture data, prompts, raw tool requests, model replies and projected outcomes. Keep it local. Do not publish credentials or private transcripts.
- `summary.md` reports counts, applicable denominators, latency and failures. `summary.json` includes per-metric totals, paired deltas and descriptive intervals. E/F latency excludes turns that did not trigger. Missing usage is excluded from means.
- Tasks are shuffled per round, with cyclic arm order and pairing by task and round, adapted from [zeroclaw-ab](https://github.com/zeroclaw-labs/zeroclaw-ab/blob/749523db/zcab/run.py#L591-L605). Repetitions and variant controls share base cases. Intervals describe the recorded jobs only.

An incomplete run or execution error exits with status 2. An offline grading failure exits with status 1. Live runs require review of recorded results even after a clean process exit.

## Future live mode

Offline is the default. Live mode requires explicit `--live`, `--model`, a positive `--max-requests`, and separate `ZEROCLAW_TEST_BASE_URL` and `ZEROCLAW_TEST_API_KEY` variables. The base URL must be HTTPS and include any API prefix. The adapter supports OpenAI-compatible Chat Completions with native tools. `--background-model` defaults to the main model. Hybrid runs additionally require `--embedding-model`, `--dimensions`, `ZEROCLAW_TEST_EMBED_BASE_URL` and `ZEROCLAW_TEST_EMBED_API_KEY`.

Only the Python process can forward authenticated loopback requests to those fixed routes. The shared request ceiling includes embedding calls and repair attempts. It cannot enforce a currency limit. Agree on model versions, prices, spending controls, review rules and acceptance thresholds before enabling a live run. No supplier, cost limit or live result is selected by the offline checks.
