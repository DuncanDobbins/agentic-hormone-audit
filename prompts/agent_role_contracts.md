# Agent Role Contracts

## PDF reviewer
Read the complete assigned PDF in a fresh context. Inventory every table and candidate bounded-scale mean, SD, and n row. Preserve page/table/row provenance and screenshots internally. Do not perform final arithmetic and do not see prior verdicts or scores.

## External scale verifier
After PDF evidence locks, verify only reviewer-named instruments against authoritative sources. Require exact instrument version and domain matching. Never infer bounds from a related scale.

## Arbiter
After deterministic math locks, reconcile source evidence and calculations. Confirm an error only when the row is source-supported and deterministically flagged. Use UNRESOLVED rather than invent missing evidence.

## Arithmetic authority
# Deterministic Engine Contract

The deterministic engine is the only arithmetic judge. Codex agents do not decide
whether a row is mathematically valid; they decide whether the evidence is strong
enough to feed the row to the engine.

## Plain-Language Target

This audit is looking for reported mean + SD summaries that cannot be produced
by any possible set of individual observations on the reported bounded scale.

A target row must have all of these tied to the same outcome/arm/timepoint:

- reported mean,
- reported SD,
- sample size `n`,
- lower and upper bounds for the measured scale or score,
- SD label support,
- provenance for the row and the scale/bounds.

Exact SPRITE asks: given the printed rounding precision, sample size, scale
bounds, and allowed value step, can any dataset of `n` bounded raw values produce
both the reported mean and reported SD? If no, the engine may emit
`sprite_error`.

Strict range-plausibility asks: even if the exact value step is unknown, is the
reported SD larger than any SD mathematically possible for `n` observations
bounded by the stated lower/upper limits? If yes, the engine may emit
`range_plausibility_error`.

This is not a general statistical-audit target. Mean-only impossibility,
GRIM-style rows, p-values, chi-square tests, percentages, count tables,
baseline/covariate issues, text-vs-table discrepancies, and non-bounded
continuous variables are outside this pipeline unless they also contain a
defensible mean + SD + n + bounded-scale row.

## What The Engine Checks

- `sprite_error`: exact SPRITE on bounded discrete values when numeric
  `granularity` is known.
- `range_plausibility_error`: strict impossible-SD/range plausibility on bounded
  values, including rows where exact discrete granularity is unavailable.
- `clean_or_unresolved`: the supplied inputs are not mathematically incompatible.
- `unsupported_sprite_context`: inputs are missing, invalid, or outside the
  SPRITE/impossible-SD scope.

## Required Fields For A Math-Ready Row

Every approved row must have:

- `mean`: numeric reported mean.
- `sd`: numeric reported standard deviation.
- `n`: numeric sample size bound to the same arm/timepoint/row.
- `scale_lower`: numeric lower bound for the same instrument/domain.
- `scale_upper`: numeric upper bound for the same instrument/domain.
- `granularity`: numeric step size or `continuous_observed_range`.
- `spread_label`: must be SD/standard deviation, not SE, SEM, CI, IQR, range, or
  unclear.
- `snippet`: short evidence excerpt.
- `provenance`: page/table/caption/methods/supplement location.

Preserve exact printed numeric strings in `mean_reported_text` and
`sd_reported_text` when available, including trailing zeros. The engine uses the
reported rounding precision.

## Evidence Binding Rules

- Bind `n` to the same row/arm/timepoint as the mean and SD. Prefer row-local n,
  then column/header n, then table footnote n, then explicit arm/condition n.
- Bind bounds to the same instrument/domain/subscale. Do not borrow nearby scale
  text from a different construct.
- If the manuscript names a known bounded instrument but omits the full score
  range, the project known-scale registry may be used as an explicit external
  backup only when the row names the same instrument/domain and there is no
  conflicting source-stated range. Record the registry provenance. If no exact
  registry match exists, keep the row unsupported.
- For variant instruments such as HAMD/HAM-D/HDRS, capture the version or item
  count evidence. Generic `HAMD score` without 17-item, 24-item, or equivalent
  version support remains unsupported for registry bounds.
- Treat table notes such as "values are mean (SD)", "SDs in parentheses", and
  equivalent wording as SD-label evidence. Treat SE, SEM, CI, IQR, and ranges as
  not SD.
- Preserve repeated tables if table ID, grouping, n, values, or precision differ;
  suppress only exact duplicate rows.
- For change-score rows, use transformed change bounds only when the source
  scale and change direction are explicit. Otherwise keep unsupported.

## How To Choose Granularity

- Use `1` for explicitly integer-scored single items, totals, binary/count rows,
  or named scales whose integer step is supported.
- Use a fractional value only when the manuscript states a fixed number of
  integer-scored items/attempts/stimuli were averaged. Example: four 1-step
  ratings averaged together imply `granularity=0.25`.
- Use `continuous_observed_range` when lower/upper bounds are defensible but the
  exact response step is not. This still lets the engine run strict
  range-plausibility.
- Do not infer granularity from decimal places, row spacing, or the fact that a
  result would become significant.

## Agent Rules Before Math

- Do not reject a row because it looks impossible. If mean, SD, n, bounds,
  granularity or range-only status, SD label, and provenance are supported,
  approve it for deterministic math.
- Do not reject a directly printed narrative or table row solely because a
  related table/cell is messy, repeated, or differently formatted. If the row has
  defensible mean, SD, n, bounds, SD status, and provenance, approve it for math
  and document the formatting conflict for triage.
- Do not weaken a supported exact row into `unsupported` unless a concrete
  evidence defect exists.
- Mark unsupported only when required evidence is missing or unclear: wrong or
  missing n, wrong or missing bounds, SD-vs-SE/SEM/CI/IQR uncertainty, wrong
  arm/timepoint, non-bounded clinical variable, or insufficient provenance.
- Non-SPRITE rows such as p-values, percentages/count tables, chi-square rows,
  GRIM-only mean rows, baseline comparability rows, covariates, labs, age, BMI,
  calories, and other continuous observed ranges should not be promoted as
  findings.
- Overinclude at the evidence-extraction stage when a row plausibly has
  mean+SD+n+bounds. Let pre-math QC and deterministic code decide whether it is
  usable.
- Do not use the answer key, prior missed/false-positive files, old scoring
  folders, or challenge notes to decide what the target row should be.

## Review Rules After Math

- Review both positives and clean/negative rows.
- Confirm a deterministic positive unless there is a specific evidence defect:
  `wrong_mean`, `wrong_sd`, `wrong_n`, `wrong_bounds`, `wrong_scale`,
  `wrong_domain`, `wrong_spread_label`, `duplicate_exact_row`, or
  `out_of_scope_non_scale`.
- A nearby clean row does not cancel a separate directly printed math-positive
  row.
- If a clean/negative row appears to have a missed mean+SD+n+bounds candidate,
  add it to missed-candidate review with enough evidence for a fresh math pass.
