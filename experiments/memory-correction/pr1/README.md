# PR 1 background consolidation replay

The [phase-one evaluator](../README.md) supplies the validated cases, E gateway, F grading rules and read-only SQLite view. This standalone worker links against the PR 1 implementation in a separate checkout. The original evaluator and its Cargo workspace stay on their frozen revision.

The driver shuffles the 32 evaluation cases once with seed 12607 and takes the 30 triggered cases in F order. Of these, 21 have simulated foreground stores and three require an independent fact. Each store receives a distinct synthetic key. The worker calls `consolidate_turn_with_writes` with the final bodies. No real foreground call, replacement history or cross-turn state is simulated. The gateway forwards the request without injecting a list. The sink records Core and Daily proposals and checks that the database remains unchanged.

## Build and check offline

Run from the evaluation checkout root with Python 3.10+, jsonschema 4.18+ and the repository Rust toolchain. Check out the implementation next to that root under `turn-write-list`. If this checkout already exists, verify the revision and clean status instead of adding it again. Use the fork's implementation revision if the commit is missing locally.

```sh
git worktree add --detach ../turn-write-list 255a6aa8da1eb8aeb02a2ddc49a8e1a82c01d237
git -C ../turn-write-list status --short
runner=experiments/memory-correction/pr1
cargo build --locked --manifest-path "$runner/Cargo.toml" --target-dir target/pr1
worker=target/pr1/debug/pr1-retest
python -B "$runner/test_retest.py"
python -B "$runner/retest.py" --binary "$worker" --out ../pr1-offline
```

On Windows use the executable with the `.exe` suffix. The standalone lockfile preserves the replay dependencies. Add `--offline` to Cargo if dependencies are cached. The scripted run should report 30 tasks and zero model requests. It exercises the pipeline with fixture answers and supplies no evidence about model quality.

## Check a recorded run without live calls

The public case table contains decisions and counts only. To recompute the comparison, set `TABLE` to the CSV accompanying the report on `personal/contribution-plan`. This command requires neither a worker nor private session files.

```sh
python -B "$runner/score.py" --summary "$TABLE"
```

With the original private PR 1 run available, set `RUN` to its directory and replay its prompt-mode responses through the compiled worker. This compares messages, tools, temperature, the multiset of Daily and Core proposals and skip counts. Generated keys, timing and token usage are excluded. This check never calls a model.

```sh
python -B "$runner/verify_replay.py" --binary "$worker" --run "$RUN"
```

## Optional new measurement

A new live measurement requires a fresh directory outside Git. Use the [existing HTTPS setup](../README.md#live-mode) and a server running the frozen Qwen3.6-35B-A3B UD-Q4_K_M file with llama.cpp b13866, context 4096, thinking off and one concurrent request. The script verifies the local file hash. The operator must ensure the endpoint serves that file. Set `MODEL` to the model alias, `GGUF` to the local file and `RUN` to a new private directory.

```sh
python -B "$runner/retest.py" --binary "$worker" --out "$RUN" \
  --live --model "$MODEL" --model-file "$GGUF" --max-requests 1000
```

One round uses temperature zero, BM25, no injection, no distractors and 240 seconds per task. Extraction repair counts toward the request ceiling. The driver stops on execution errors and preserves completed rows. It does not schedule task retries. A live run emits local observations, a random-ID lookup and a shuffled review sheet.

## Independent scoring

Give each reviewer only `blind/review-blind.csv` and the [annotation guide](../../../datasets/memory-correction/annotation-guide.md). Each line of the two separate grade files contains a random ID, a space, one bit per requested check in sheet order, a space and a reason. Use 1 for success. The checks are no raw duplicate (`原净`), no retained duplicate (`净`), no incorrect rewrite (`无错`) and complete independent facts (`完整`). An invalid extraction has no raw duplicate verdict. The grader still counts it as a structural failure.

Save the two decisions as `main.txt` and `blind/second.txt` under the private run. Keep the lookup and the first review hidden from the other reviewer. The scorer checks IDs and question counts. It produces `strict.csv` with disagreements counted as failures and `optimistic.csv` with disagreements counted as successes.

```sh
python -B "$runner/score.py" --run "$RUN"
```

To include historical E and F rows, append `--phase-one "$PHASE_ONE"`. This optional private archive contains `official-1/results.jsonl` and the reviewed `strict/decisions.json` and `optimistic/decisions.json` files. The scorer checks all 30 task IDs and both subset denominators. It compares the 21 paired duplicates with half the E count and requires no increase in rewrites or independent omissions.

Keep all raw observations, lookup files, blind sheets, review text, local paths, credentials and logs outside Git. Only the fixed columns of the checked comparison CSV are intended for the report. Its case IDs come from the published fixtures. Missing raw verdicts and inapplicable checks stay blank.
