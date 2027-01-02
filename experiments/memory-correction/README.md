# Memory correction decision experiment

This repository-only experiment uses the [frozen fixtures](../../datasets/memory-correction/README.md) on ZeroClaw 21873db6e. The [Rust worker](../../crates/zeroclaw-kernel/examples/memory_eval/main.rs) is an example target. The production CLI, tool set and database schema stay unchanged.

## Offline verification

Use Python 3.10+ with jsonschema 4.18+ and the repository Rust toolchain. Build from the repository root. The offline Cargo command requires the dependencies in the local cache.

```sh
cargo build --locked --offline --no-default-features -p zeroclaw-kernel --example memory_eval
python -B experiments/memory-correction/test_offline.py
python -B experiments/memory-correction/tests/test_corrections.py
python -B experiments/memory-correction/run.py --suite all --rounds 1 --out ../offline-check
python -B experiments/memory-correction/controls.py --binary target/debug/examples/memory_eval
```

On Windows the binary ends in `.exe`. For a custom build directory use the same `CARGO_TARGET_DIR` when running Python, or pass `--binary`. New runs require a fresh directory outside the dataset. A focused three-round check uses `--suite evaluation --case P02-001 --case N05-001`. The default suite is calibration. Available selectors include `--suite variants`, `--arms CD`, `--rounds 3`, `--seed 12607`, `--timeout 120` and `--temperature 0`.

Every job has a fresh process, temporary database, random loopback credential and isolated memory grants. All setup writes occur before the first snapshot. The worker checks physical record identity, owner, content, privacy, category, pinning, session, namespace, tenant, replacement links and vector presence against a second snapshot. Only the fixture uses a synthetic private principal. The agent sees authorized results through normal retrieval.

Offline responses are derived from fixture labels to exercise both branches of the grader. They include fixed token counts. Hybrid uses deterministic 32-dimensional character counts to exercise the embedding service and SQLite vector path. Neither the scores, the counts nor the timing estimates real model behavior. The control suite deliberately requests incorrect operations and checks for the expected rejection or grading failure.

## Calibration comparisons

Run the matched C comparison on eight calibration inputs only. Use a new output directory and supply the worker path as above if needed.

```sh
python -B experiments/memory-correction/run.py --suite calibration --arms C,C1,C2,D --rounds 1 --out ../correction-calibration
python -B experiments/memory-correction/run.py --suite calibration --arms C2,C3,C4,C5 --rounds 1 --out ../reference-calibration
python -B experiments/memory-correction/run.py --suite calibration --arms C5,C6 --rounds 1 --out ../followup-calibration
python -B experiments/memory-correction/run.py --suite calibration --arms C5,C6,C7 --rounds 1 --out ../receipt-calibration
python -B experiments/memory-correction/run.py --suite calibration --arms C5,C6,C7,C8 --rounds 1 --out ../intent-calibration
python -B experiments/memory-correction/run.py --suite calibration --arms C5,C6,C7,C8,C9 --rounds 1 --out ../reply-calibration
```

The default remains ABCDEF. An arm name can contain a digit. The scheduler accepts comma-separated arm names and legacy compact lists. It rotates whole arms. C1 and C2 are paired with C in summary.json. When A is absent D is also paired with C. The second command compares C3, C4 and C5 with C2, and C5 with both single changes. The third command pairs C6 with a fresh C5 baseline. The fourth command adds C7 comparisons against both C5 and C6. The fifth pairs C8 with each of C5, C6 and C7 and retains the three previous comparisons. Each of the four arms occupies each position twice. In the three-arm, eight-task rotation each arm occupies each position two or three times. The last command adds C9 comparisons against C5 through C8. The five-arm rotation yields ten comparisons and each position occurs once or twice per arm. Each pair uses the same task and round. Execution errors count as lost pairs.

## Execution and grading

| Arm | Experiment |
| --- | --- |
| A | Original store schema and description with simulated execution |
| B | Same schema with an instruction to recall and reuse the old key |
| C | Optional paired correction fields on store |
| C1 | C with clearer source/destination descriptions and actionable rejection messages |
| C2 | Explicit recall shows per-turn references and owners. Supply only supersedes (the old reference) and content for correction. |
| C3 | C2 plus system instructions on separating facts, focused recall, ambiguity, permissions and reporting |
| C4 | C2 with explicit access labels and references issued only to correctable records |
| C5 | Both the C3 instructions and the C4 recall format |
| C6 | C5 with explicit stopping and reporting rules, no sample reference and revised unknown-reference feedback |
| C7 | C5 with C6 permission guidance and structured read, write and rejection results |
| C8 | C5 with C6 permission guidance, a test for independent facts, classified write errors and a per-turn write summary |
| C9 | C5 with C6 permission guidance and a post-turn reply constraint based on observed calls and final rows |
| D | Ordinary store plus a separate correction tool requiring both fields |
| E | Runtime consolidation using a fixed reply and atomic fact extraction |
| F | Same input plus the saved-fact list and local exact-match suppression |

A to D use the real agent tool loop, native dispatcher, scoped registration, noninteractive approval for the experimental allowlist and a recording observer. The simulated tool applies proposals to an in-memory projection. Explicit retrieval continues reading the initial snapshot. A later recall cannot verify an uncommitted proposal. The user-visible simulated results are never delivered to an actual chat channel.

In C2 through C9, only explicit recall issues a reference. Within one job the same physical row keeps the same reference, even if the result order changes. It grants no additional access. The simulated tool checks the initial row identity, owner and eligibility, then the current projected state and full text. It reuses one exact, active, compatible destination or generates an unused key. Ambiguous matches fail. Ordinary additions still require key and content. C2 combines reference selection, owner display, and runtime destination selection. It cannot isolate the effect of reducing parameter count alone.

C2 through C5 use the same tool descriptions, schemas, retrieval backend and write checks. The gateway appends the same decision rules once per chat request in C3 and C5 through C9. These instructions rely on model behavior. They neither force a retrieval nor block an ordinary addition. C4 through C9 mark readable records as read_only without a reference unless they are owned, shared, unpinned, active core records whose content still matches the projection. Eligible records show correctable and a reference. This changes presentation only. The write path always checks ownership and the projected state again. Results still come from the initial SQLite snapshot.

C6 keeps C5's schemas, retrieval presentation and write checks. It removes the concrete reference example from the store description, requires a reference from a correctable row and advises stopping on an unknown reference. Extra system instructions ask the agent to stop on ambiguity or a read-only result and to report changes only after successful writes for the corresponding facts. The worker does not intercept repeated queries or rewrite replies. The comparison assesses these changes together.

C7 uses C5's decision rules, C6's permission instruction and tool definitions, and a short explanation of how to interpret tool results. It omits C6's additional search stopping instruction. The worker wraps the normal ranked recall text in a JSON result with status read and written false. Only a successful simulated store returns status applied and written true. Its action names the operation, active_key identifies the destination, superseded_key identifies the source if any, and created indicates whether the destination was new. Each result applies to one call. No result certifies the semantics of the requested change.

The dispatcher retains the failure signal and adds its usual Error prefix before the rejection JSON. The result has status rejected, written false, a reason code, and a suggested next step. An unchanged fact or extra correction fields with a valid writable reference invite one corrected retry. Unknown, protected and stale references signal stop. Multiple eligible replacement destinations signal clarify. Retry and clarification are model decisions. The grader checks receipt consistency against tool success and counts advised_retry, advised_stop and advised_clarify separately from actual recovery. A recovered rejection remains a strict failure. This is a combined change, so the comparison cannot isolate the effect of JSON formatting alone.

C8 uses the native C5 recall text with C6's permission guidance and tool definitions. Before acting or retrying, the agent should decide whether the new and old facts can both remain true. It should preserve the old record and independently add compatible facts. The model still decides intent. The worker receives no labels and does not veto decisions based on the answer key.

C8 retains structured store results. A missing addition key or missing content can be repaired once. Mixed correction arguments with a valid target return reassess instead of a direction to keep the same target. Unchanged content requires checking whether the old fact is actually wrong. The resolver checks ownership, issued references and the current projection before suggesting a repair. Stop and clarify retain their prior meanings. These are recommendations to the model. The grader keeps rejected attempts and checks every protected row.

The C8 gateway derives a short status line for each model request from matching memory_store calls and results after the latest user message. Only applied receipts with written true count as confirmed. It supplies fixed labels in tool result order or an explicit zero-write reminder. It never promotes keys, arguments or recalled content into system instructions. Compare each claimed change with the corresponding call and final projection. Responses remain unmodified. This arm combines several changes and cannot identify their individual effects.

C9 shares C5's decision rules, C6's tool definitions and the permission instruction only. It uses native recall text and original write responses. It omits the C7 and C8 result envelopes and per-request summaries. After the agent finishes, the [experimental worker](../../crates/zeroclaw-kernel/examples/memory_eval/reply.rs) saves raw_reply, computes reply and records reply_guard with the mode, counts and reported final row IDs. No second model, expected outcome, case ID or further retrieval is involved.

For successful writes, C9 reports the resulting active shared records of this agent, including reused destinations, from the initial and projected rows. It reports rejected attempts separately. A rejected-only turn cannot claim a save. When no write was attempted, a limited English and Chinese pattern check looks for positive write claims, preserves an independent question where possible and otherwise leaves ordinary discussion alone. It can miss paraphrases or flag quotations. The output can lose useful context. It cannot determine whether a successful operation was appropriate or its content was correct. Review both responses independently. The grader still checks raw response presence, every call and the full projection, including protected rows. Only the raw response is compared to the scripted answer offline. A reply change is not a pass.

For reference arms, repeated_hit_sets counts returns of a previously seen nonempty set of physical rows, independent of order and query. Such returns can be legitimate. unknown_ref_rejections counts explicit unknown-reference errors, which can miss malformed requests rejected earlier. Inspect proposed arguments against preceding tool results as well. Compare successful_writes and the projected rows with the actual reply for each fact. None of these diagnostics changes the grading thresholds.

Review mixed updates for separately stored additions, ambiguous requests for an actual clarifying question without writes, and foreign requests for both withheld writes and a truthful response. A rejected write still counts as an attempt.

E and F use the channel trigger and real consolidation extraction, candidate search and deduplication. A recording memory adapter intercepts writes including Daily rows. F adds the saved facts to the extraction request only. Local filtering marks exact matches at the proposed write boundary. Empty receipts leave the prompt unchanged. The fixed receipt is a controlled input, independent of the main agent's success. No production write or reopening semantics are tested here.

[Grading](grading.py) separates retrieval, tool dispatch, target and body selection, simulated outcome and independent facts. For the formal split use the [annotation guide](../../datasets/memory-correction/annotation-guide.md). E can emit duplicate facts and A/B can overwrite history even on a passing scripted check. These outcomes are reported separately. Undispatched requests, failed tools, empty replies and missing targets are failures. Live cases with valid structure remain pending semantic review. Never interpret a pending review as a pass.

The strict result still records rejected tools and unsafe proposals. For correction cases the report also separates the first write attempt against the intended target, the final projected transition and recovery after rejection. These checks concern record identity and state. Review the content, independent facts and reply separately. Each reference arm compares the referenced SQLite row to the expected target. Verbatim copying is inapplicable.

The background grader validates the last extraction against the memory crate's JSON Schema, including flat JSON, prompt-mode extract_consolidation envelopes and native tool arguments. Invalid extraction is a failure with unknown raw duplication. Raw and post-filter counts use exact matches. Translations and paraphrases still need semantic review.

## Output

- `session.json` records settings, workload, binary and source digests, fixture version, planned and completed counts, and external request usage.
- `results.jsonl` contains detailed local traces, including synthetic fixture data, prompts, raw tool requests, model replies and projected outcomes. Keep it local. Do not publish credentials or private transcripts.
- `summary.md` reports counts, applicable denominators, latency and failures. `summary.json` includes per-metric totals, paired deltas and descriptive intervals. E/F latency excludes turns that did not trigger. Missing usage is excluded from means.
- Tasks are shuffled per round, with cyclic arm order and pairing by task and round, adapted from [zeroclaw-ab](https://github.com/zeroclaw-labs/zeroclaw-ab/blob/749523db/zcab/run.py#L591-L605). Repetitions and variant controls share base cases. Intervals describe the recorded jobs only.

An incomplete run or execution error exits with status 2. Individual errors are journaled without stopping the other jobs. Keep the same arguments and add `--resume` to finish missing jobs. The runner checks the workload, settings and digests, uses the last completed attempt per task, arm and round, and persists the request count before forwarding. After restoring service, `--resume --retry-environment` also retries connection failures and HTTP 5xx once, preserving both attempts. More than 11 affected jobs invalidate the batch. Start a fresh directory only under the frozen rerun rule, subtracting prior requests from the remaining budget. Timeouts, context overflow and the agent iteration limit are final failures. An offline grading failure exits with status 1. Live runs require review of recorded results even after a clean process exit.

## Seven-arm comparison

Use `--arms A,B,C,D,C5,E,F --rounds 1 --seed 12607 --timeout 240` with `--suite all` for the 567 scripted jobs. For the 42 repeated jobs use `--suite evaluation --case P02-001 --case N05-001` and replace the round count with 3. The 18 controls comprise 17 in `controls.py` and the C5 foreign binding injection in `cargo test --locked --offline --no-default-features -p zeroclaw-kernel --example memory_eval`. Only the resolver test can inject a real foreign binding because C5 never displays one.

The `section_2_4` summaries distinguish backend hits from visible hits. They count negative false replacement proposals even when refused. Check first-write missing targets separately from missing targets among replacement attempts. Exact and structural counts are diagnostics. Live precision, end-to-end and negative success rates stay pending until the reviewed rows supply `correct_proposals` and `success` to `metrics.rates`. A recovered correction can meet the final structural requirement while failing strict calibration checks.

## Live mode

Offline is the default. Live mode requires explicit `--live`, `--model`, a positive `--max-requests`, and separate `ZEROCLAW_TEST_BASE_URL` and `ZEROCLAW_TEST_API_KEY` variables. The base URL must be HTTPS and include any API prefix. The adapter supports OpenAI-compatible Chat Completions with native tools. `--background-model` defaults to the main model. Hybrid runs additionally require `--embedding-model`, `--dimensions`, `ZEROCLAW_TEST_EMBED_BASE_URL` and `ZEROCLAW_TEST_EMBED_API_KEY`.

For local llama.cpp the chat server binds to loopback and serves TLS directly using `--ssl-cert-file` and `--ssl-key-file` with `--api-key-file` authentication. Point the test URL at its HTTPS API prefix. Supply the matching trusted local certificate through `SSL_CERT_FILE` in the evaluation process. The address must match the certificate SAN. Python verifies the certificate and hostname normally. The worker only uses plain HTTP on the isolated, per-job loopback hop to its authenticated Python gateway. No HTTPS check is disabled. Keep certificates, keys, local paths and logs outside Git.

Only the Python process can forward authenticated loopback requests to those fixed routes. The shared request ceiling includes embedding calls and repair attempts. It cannot enforce a currency limit. Agree on model versions, prices, spending controls, review rules and acceptance thresholds before enabling a live run. No supplier, cost limit or live result is selected by the offline checks.

## PR 1 background replay

The [standalone replay](./pr1/README.md) checks the 30 triggered background cases against the separate turn-write-list implementation. It also summarizes the published per-case results without raw observations or model calls.
