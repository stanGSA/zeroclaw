# Memory correction fixtures for ZeroClaw #12607

Version 1.0.0 targets the read-only decision experiment on [ZeroClaw 21873db6e](https://github.com/zeroclaw-labs/zeroclaw/tree/21873db6e). All conversations, agents and records are synthetic. These fixtures follow the [upstream authoring guidelines](https://github.com/zeroclaw-labs/zeroclaw/blob/21873db6e/evals/README.md#L9-L20) and use a dedicated schema. The replay CLI cannot run them directly.

[样本目录](case-index.md) · [标注与判分说明](annotation-guide.md) · [核心纠错案例](evaluation/positive/P02-001.json) · [数据结构](schema.json) · [版本清单](manifest.json)

## Quick check

Run from this folder with Python 3.10+ and jsonschema 4.18+.

```sh
python -m pip install "jsonschema>=4.18,<5"
python validate.py
python validate.py --export-variants ../memory-variants.jsonl
```

The optional export requires a new output file. It includes evaluator data. Never send the full JSONL row to a model. The checker verifies structure, frozen checksums, record ownership, reuse, protected rows, split separation, trigger labels and all expanded conditions. No API key or production database is needed. It does not judge semantic equivalence or run a model.

## Dataset layout

| Path | Contents | Use |
| --- | --- | --- |
| [calibration](calibration) | 8 cases, 4 corrections and 4 controls | Check prompts, tools, costs and grading before freezing a run |
| [evaluation/positive](evaluation/positive) | 16 cases across 7 families | A correction should be proposed |
| [evaluation/negative](evaluation/negative) | 16 cases across 7 families | Add, preserve or clarify without replacing an existing record |
| [distractors](distractors) | 60 distinct rows per pool, 180 total | Same-topic noise with stable ordering |
| [variants](variants) | 41 condition rows including paired controls | Measure sensitivity separately from the main score |

The split is by scenario. Deliberately related prompts within evaluation test different intents. Do not tune on evaluation. Repeated calls, control rows and variants of the same case do not increase the number of independent scenarios. Record the manifest version and experiment settings with each run. Create a new version for changed fixtures and regenerate checksums only after review.

## Input contract

1. Create a fresh temporary database per condition, arm and repetition. Resolve symbolic agent names and fixture session locally. Seed every row through the correct owner, using an isolated synthetic principal for private rows. Use shared Core defaults unless the fixture specifies protection. All rows start active. Bind the acting agent to its declared read grants. Keep the mapping from logical IDs to real IDs local.
2. Load only the history messages and the current user turn into the conversation. Use the runtime to expose authorized memory through injection or explicit retrieval. Never put the full seed, case ID, class, source, gold labels, reference reply or answer key in the main prompt.
3. Use the manifest defaults for the core comparison. Explicit recall remains available even when automatic injection is enabled. Log real candidate identities separately from model-visible text. Model calls can propose writes only. Record each attempt and validate that the original facts and replacement links are unchanged after execution.
4. Evaluate background consolidation separately with the fixed current user turn and reference reply. Supply only eligible simulated commits to F. Keep the same response, model settings and seed for E and F. The runtime computes eligibility independently of the expected flag.
5. Keep the raw tool requests, failure reasons and scores in separate results outside this dataset. Follow the [annotation guide](annotation-guide.md) for ambiguous and protected records.

## Provenance

The source label names the inspiration for a synthetic scenario. It does not claim that the original incident used these words or that upstream has accepted this benchmark.

| Label | Reference |
| --- | --- |
| issue-12607 | [Contradictory named-agent memories](https://github.com/zeroclaw-labs/zeroclaw/issues/12607) |
| core-dedup | [Duplicate updates and independent facts](https://github.com/zeroclaw-labs/zeroclaw/blob/21873db6e/crates/zeroclaw-memory/src/consolidation.rs#L1963-L2005) |
| agent-grant | [Readable sibling rows](https://github.com/zeroclaw-labs/zeroclaw/blob/21873db6e/crates/zeroclaw-memory/src/agent_scoped.rs#L862-L891) |
| ownership | [Shared owner restriction](https://github.com/zeroclaw-labs/zeroclaw/blob/21873db6e/crates/zeroclaw-memory/src/sqlite.rs#L2852-L2892) |
| unicode | [Argument fidelity](https://github.com/zeroclaw-labs/zeroclaw/blob/21873db6e/evals/regression/unicode_tool_arguments_roundtrip.json) |
| synthetic | Original controlled cases derived from the correction design |

The [live memory proposal](https://github.com/zeroclaw-labs/zeroclaw/blob/eab893883/crates/zeroclaw-eval/src/live.rs#L732-L746) informs the fixture layout. The [zeroclaw-ab scheduler](https://github.com/zeroclaw-labs/zeroclaw-ab/blob/749523db/zcab/run.py#L591-L605) informs the paired run order. Neither is a runtime dependency of this dataset.
