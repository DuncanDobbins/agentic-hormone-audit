# Human-Involvement Inventory And Removal Decisions

This inventory records built-in human/manual requirements that existed in the Agentic Hormone Audit pipeline and the replacement decisions applied to remove them from the pipeline itself.

Publication QA can still happen outside the repo, but it is not a required workflow stage, file, CLI argument, or classification inside the pipeline.

## Summary Of Changes

| Area | Prior built-in requirement | Replacement |
|---|---|---|
| Method wording | Human review locked manuscript-use findings | Codex agents read, extract, QC, triage, adjudicate, and finalize; publication QA is outside the pipeline |
| Final stage | Human Publication Lock | Agentic Final Lock |
| CLI | `--human-log` argument | removed; `finalize-agentic-lock --run-id ...` |
| Required decisions | `human_decision` values | removed |
| Lock statuses | `lock_confirmed`, `lock_rejected`, `not_locked_missing_human_review` | `agentic_locked` and `agentic_unresolved` |
| Uncertainty class | `human_review_required` | `agentic_review_unresolved` or `unsupported_insufficient_evidence` |
| Uncertainty routing | external decision file | `secondary_agentic_review` role before Arbiter |
| Tests | expected manual lock behavior | now assert agentic final lock behavior |

## Documentation Findings

### `AGENTS.md`

Found:

- Methods text said human review locks manuscript-use findings.
- Rules allowed `human_review_required`.

Decision:

- Replaced with Agentic finalization wording.
- Weak evidence now routes to `unsupported_insufficient_evidence` or `agentic_review_unresolved`.

### `README.md`

Found:

- Intro said human review locks manuscript-use findings.
- Workflow example used `finalize-publication-lock --human-log`.
- Role list contained Human Publication Lock.

Decision:

- Replaced with `finalize-agentic-lock`.
- Added Secondary Agentic Review.
- Replaced Human Publication Lock with Agentic Final Lock.

### `docs/agentic_orchestration_flow_review.md`

Found:

- Human Publication Lock stage.
- `human_review_required` final classification.
- Staff-facing questions about manual repair and publication lock.

Decision:

- Rewrote the flow review around Agentic Final Lock.
- Final uncertainty is `agentic_review_unresolved`.
- The 136-paper run is now described as 136 papers x 6 agent roles = 816 locked article-role jobs.

### `docs/seen_real_regression_readiness_memo.md`

Found:

- Historical memo referenced a human publication-lock workflow.

Decision:

- Updated wording to role-based stage locks and Agentic Final Lock.

## Workflow Behavior Findings

### `finalize_publication_lock`

Found:

- Accepted an optional `human_log`.
- Read rows keyed by `candidate_id`.
- Required `human_decision` for positives and uncertainty.
- Wrote `human_adjudication_log.csv`.
- Wrote a `publication_lock` stage with role `human_publication_lock`.

Decision:

- Added `finalize_agentic_lock`.
- Existing compatibility function now forwards to Agentic Final Lock and accepts no decision log.
- Writes `agentic_final_lock/locked_manuscript_database.csv`.
- Writes `agentic_finalization_log.csv`.
- Writes `agentic_final_lock_manifest.json`.
- Locks stage `agentic_final_lock`.

## CLI Findings

Found:

- `finalize-publication-lock --human-log ...`
- `run-all --human-log ...`

Decision:

- Removed `--human-log`.
- Added `finalize-agentic-lock --run-id ...`.
- Kept `finalize-publication-lock --run-id ...` as a compatibility alias that builds Agentic Final Lock.
- `run-all` now validates protocol and builds Agentic Final Lock.

## Classification Findings

Found:

- `human_review_required` was used for uncertain positives and weak evidence.

Decision:

- Added `secondary_agentic_review` role.
- Confirmed positives still require deterministic math support and evidence support.
- Unresolved evidence becomes `agentic_review_unresolved`.
- Weak or missing evidence becomes `unsupported_insufficient_evidence`.
- No unresolved row is forced into a positive.

## Test Findings

Found:

- Tests expected positives to stay unlocked until a manual log supplied `lock_confirmed`.
- Tests expected uncertain arbiter rows to become `human_review_required`.

Decision:

- Tests now assert positives lock through Agentic Final Lock.
- Tests now assert uncertainty becomes `agentic_review_unresolved`.
- Strict orchestration fixtures now include Secondary Agentic Review outputs.

## Generated Runbook And Research Packet Findings

Found:

- Generated runbooks listed `human_publication_lock`.
- Research packet wording said human review carried the manuscript-use evidence burden.

Decision:

- Generated runbook lists `secondary_agentic_review` and `agentic_final_lock`.
- Research packet says Codex role outputs carry the manuscript-use evidence burden and Agentic Final Lock closes the pipeline.

## Current Rule

Inside the pipeline:

- no required external decision file,
- no `human_log`,
- no `human_decision`,
- no `lock_confirmed`,
- no `lock_rejected`,
- no `not_locked_missing_human_review`,
- no `human_review_required`,
- no LLM-only positive finding,
- no guessed `n`, SD label, bounds, granularity, arm, timepoint, or outcome mapping.

Uncertainty remains conservative:

- `agentic_review_unresolved` when the agentic roles cannot reconcile a conflict,
- `unsupported_insufficient_evidence` when required evidence is weak or missing.
