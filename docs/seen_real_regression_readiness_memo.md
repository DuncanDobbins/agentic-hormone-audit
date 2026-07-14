# Seen Real Regression Readiness Memo

Method framing: Codex-orchestrated evidence extraction and adjudication with deterministic statistical verification.

## Current Decision

The repo is not ready for the full manuscript corpus yet.

The deterministic math engine is substantially stronger and validated by unit tests, but the evidence extraction layer still misses too many real-paper cases that require supplement evidence, image/table OCR, French-language scale context, or multi-row table reconstruction.

## Stable Regression Run

Run ID: `seen_real_pdf_subset_009`

Corpus: 11 non-holdout PDFs copied from the previously used seen-real regression set. The protected holdout was not used.

Score:

- answer_key_findable: 40
- true_positives: 17
- missed_findings: 23
- false_positives: 0
- duplicate_flags: 0
- precision: 1.000
- recall: 0.425
- gate_status: fail

## What Improved

- Filtered scoring so answer-key rows for papers not included in the PDF subset are reported as out-of-run instead of false misses.
- Replaced the prototype math engine with interval-aware exact SPRITE and strict bounded-SD range plausibility checks.
- Added support for glued OCR Likert bounds, line-broken scale definitions, VAS/EQ-5D/binary scale cues, row-level ranges, table `n`, `cases`, denominator-derived `n`, repeated group `n`, decimals without leading zero, OCR decimal spacing, and simple mean/SD columns.
- Added guards for demographic/count/calorie rows, SEM/CI/IQR spread labels, SD-only note lines, and far-away scale bleed.
- Preserved the role-based stage locks and Agentic Final Lock workflow.

## Remaining Failure Classes

- Supplement-only or external key evidence, such as EQ-5D subgroup `n`.
- Image/table-only cases where the needed row is not recoverable from native PDF text.
- Multi-row table blocks where mean rows, labels, and SD rows are separated in ways that need visual/table-region review.
- French-language table scale binding, especially 0-3 ranking and 1-8 rating context.
- Tables where group sample sizes are only inferable from study design prose or prior tables.
- Tables where a deterministic parser can find candidate values but cannot safely bind all required evidence without a reader/QC agent.

## Next Required Work

Do not run the 900-paper corpus as manuscript-ready yet.

The next step should be an explicit Codex review layer over paper packets:

1. Generate per-article evidence packets from PDFs.
2. Have a reader agent map all tables, scales, `n`, SD labels, and supplements.
3. Have an input-builder agent create candidate rows with evidence links.
4. Have pre-math QC approve only defensible inputs.
5. Run deterministic math only on approved inputs.
6. Human-lock positives before manuscript use.

This parser is now useful as a candidate harvester and evidence organizer, but not as a standalone final detector.
