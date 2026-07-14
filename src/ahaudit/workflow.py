from __future__ import annotations

import json
import os
import re
import shutil
import time
from contextlib import contextmanager, suppress
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

import pdfplumber

from ahaudit.sprite_math import run_statistical_check
from ahaudit.utils import (
    compact_snippet,
    directory_digest,
    file_manifest,
    lock_stage,
    read_csv,
    read_json,
    require_lock,
    sha256_file,
    sha256_text,
    slugify,
    utc_now_iso,
    write_csv,
    write_json,
)

METHOD_FRAMING = (
    "Codex-orchestrated evidence extraction and adjudication with deterministic "
    "statistical verification."
)
SIMPLE_AGENTIC_NORTH_STAR = (
    "North Star: this manuscript audit is looking for in-scope SPRITE/impossible-SD "
    "errors. The agent's job is to bind the exact manuscript evidence needed for the "
    "deterministic math engine: reported mean, reported SD, sample size n, bounded-scale "
    "lower/upper limits, granularity or range-only status, SD-label support, and "
    "page/table/snippet provenance for the same outcome, arm, and timepoint."
)

DETERMINISTIC_ENGINE_CONTRACT = """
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
""".strip()

ARTICLE_HEADERS = [
    "article_id",
    "source_filename",
    "managed_pdf_path",
    "title",
    "journal",
    "year",
    "eligibility_status",
    "in_scope",
    "status",
    "status_reason",
]

CANDIDATE_HEADERS = [
    "candidate_id",
    "article_id",
    "outcome_name",
    "arm",
    "timepoint",
    "mean",
    "mean_reported_text",
    "reported_mean_text",
    "sd",
    "sd_reported_text",
    "reported_sd_text",
    "n",
    "scale_lower",
    "scale_upper",
    "granularity",
    "spread_label",
    "page",
    "table_id",
    "line",
    "snippet",
    "provenance",
    "support_status",
    "support_reason",
    "evidence_support",
    "source_role",
    "agent_review_status",
    "agent_output_id",
    "agent_notes",
]

BINDING_EVIDENCE_FIELDS = [
    "n_source_scope",
    "n_binding_reason",
    "bounds_source_scope",
    "bounds_binding_reason",
    "competing_bounds_reviewed",
    "granularity_source",
    "spread_label_source",
]

KNOWN_SCALE_REGISTRY = [
    {
        "scale": "EQ-5D 3L dimension",
        "aliases": ["EQ-5D mobility", "EQ-5D self-care", "EQ-5D usual activities", "EQ-5D pain/discomfort", "EQ-5D anxiety/depression"],
        "lower": "1",
        "upper": "3",
        "granularity": "1",
        "use_rule": "Use only for named EQ-5D dimension rows, not EQ-5D VAS rows, and only when article context does not identify a 5L version.",
    },
    {
        "scale": "EQ-5D VAS",
        "aliases": ["EQ-5D VAS", "EQ VAS", "EuroQol visual analogue scale"],
        "lower": "0",
        "upper": "100",
        "granularity": "continuous_observed_range",
        "use_rule": "Use for EQ-5D visual analogue scale rows only; do not apply to dimension rows.",
    },
    {
        "scale": "Mini-Mental State Examination",
        "aliases": ["MMSE", "Mini-Mental State Examination", "Mini Mental State Examination"],
        "lower": "0",
        "upper": "30",
        "granularity": "1",
        "use_rule": "Use only for named MMSE total-score rows when article context does not identify a nonstandard version.",
    },
    {
        "scale": "Hamilton Anxiety Rating Scale",
        "aliases": ["HAMA", "HAM-A", "Hamilton Anxiety Scale", "Hamilton Anxiety Rating Scale"],
        "lower": "0",
        "upper": "56",
        "granularity": "1",
        "use_rule": "Use only for named HAMA/HAM-A total-score rows when article context does not identify a nonstandard version.",
    },
    {
        "scale": "Hamilton Depression Rating Scale 24-item",
        "aliases": ["HAMD-24", "HAM-D-24", "HDRS-24", "24-item HAMD", "24-item Hamilton Depression"],
        "lower": "0",
        "upper": "76",
        "granularity": "1",
        "use_rule": "Use only for named 24-item HAMD/HAM-D/HDRS total-score rows.",
    },
    {
        "scale": "Hamilton Depression Rating Scale 17-item",
        "aliases": ["HAMD-17", "HAM-D-17", "HDRS-17", "17-item HAMD", "17-item Hamilton Depression"],
        "lower": "0",
        "upper": "52",
        "granularity": "1",
        "use_rule": "Use only for named 17-item HAMD/HAM-D/HDRS total-score rows.",
    },
    {
        "scale": "Beck Depression Inventory",
        "aliases": ["BDI", "BDI-II", "Beck Depression Inventory"],
        "lower": "0",
        "upper": "63",
        "granularity": "1",
        "use_rule": "Use only for named BDI/BDI-II total-score rows when article context does not identify a nonstandard version.",
    },
    {
        "scale": "Clinical Global Impression - Severity",
        "aliases": ["CGI-S", "CGI Severity", "Clinical Global Impression Severity"],
        "lower": "1",
        "upper": "7",
        "granularity": "1",
        "use_rule": "Use only for named CGI-S severity rows, not CGI improvement or unrelated global ratings.",
    },
]

ROLE_PROMPTS = {
    "full_paper_reader": (
        "Read the whole manuscript packet, including tables, captions, methods, supplements, and "
        "scale descriptions. Map outcomes, arms, timepoints, table locations, scale definitions, "
        "mean/SD/n evidence, spread labels, and uncertainty. Do not make statistical decisions. "
        "The priority is evidence coverage: identify every plausible table row and every competing "
        "scale/n/spread interpretation, even when the row may later be unsupported."
    ),
    "statistical_input_builder": (
        "Build deterministic math inputs only from defensible evidence. For every candidate, bind "
        "mean, SD, n, bounds, granularity, arm, timepoint, outcome, and provenance. Never guess n, "
        "SD labels, bounds, granularity, arm, timepoint, or outcome mapping. If a parser draft has "
        "wrong bindings, revise the row when the PDF evidence supports the correction; otherwise "
        "mark it unsupported. If exact granularity is unknown but mean, SD, n, SD status, and true "
        "scale bounds are supported, use granularity=continuous_observed_range so deterministic math "
        "can run strict range-plausibility without exact SPRITE."
    ),
    "pre_math_qc": (
        "Independently audit each candidate input against the PDF/table evidence before math. Check "
        "wrong n, wrong scale, wrong SD label, wrong arm/timepoint, duplicates, transcription errors, "
        "and provenance. Approve, revise, reject, or mark uncertain. A row that appears mathematically "
        "impossible is not rejected for that reason; if mean, SD, n, bounds, and SD status are source-"
        "supported, send it to deterministic math. Unknown exact granularity is not a rejection reason "
        "for strict range-plausibility; revise it to continuous_observed_range when bounds are supported."
    ),
    "math_triage": (
        "Interpret deterministic positives without replacing the math. Classify likely true "
        "incompatibility, wrong extracted input, unsupported evidence, scale-binding issue, "
        "n-binding issue, duplicate, or irrelevant row. A deterministic positive driven by weak "
        "granularity or scale-bound evidence must be returned to QC or escalated. Do not suppress a "
        "directly source-supported flagged row solely because a nearby rounded/counterpart row would be clean."
    ),
    "secondary_agentic_review": (
        "Perform an independent second-pass Codex review of uncertain positives, conflicts, and "
        "unsupported borderline rows after math triage. Resolve only from locked evidence and "
        "deterministic outputs. Confirm a positive only when deterministic math and evidence both "
        "support it; otherwise classify the row as agentic_review_unresolved or unsupported. A related "
        "clean counterpart does not negate a separate printed flagged row unless the printed-row evidence is invalid."
    ),
    "arbiter": (
        "Reconcile reader, input builder, QC, deterministic math, triage, and secondary review "
        "outputs. Confirmed positives require deterministic math support and evidence support. "
        "No LLM-only statistical finding is allowed. Leave unresolved uncertainty as "
        "agentic_review_unresolved or unsupported_insufficient_evidence. Preserve a direct printed "
        "deterministic positive unless a specific extraction, n, SD-label, or bounds defect is proven."
    ),
}

BLIND_REVIEW_FORBIDDEN_PATTERNS = [
    "answer_key",
    "answer-key",
    "known_answer_key_score",
    "scoring",
    "score",
    "true_positives",
    "missed_findings",
    "false_positives",
    "duplicate_flags",
    "clean_control_failures",
]

CALIBRATION_LESSONS = [
    {
        "lesson": "scale_bound_binding",
        "instruction": (
            "Bind bounds to the same instrument/domain/row. Do not inherit a nearby 1-7, 1-9, "
            "0-3, 0-10, or 0-100 range from a different table, scale, questionnaire, or outcome."
        ),
    },
    {
        "lesson": "observed_range_vs_true_scale",
        "instruction": (
            "A table row range such as 0-2 or 19-31 may support strict range-plausibility, but it "
            "does not prove exact discrete SPRITE granularity unless the measurement unit or scoring "
            "step is explicitly defined."
        ),
    },
    {
        "lesson": "range_only_when_exact_step_unknown",
        "instruction": (
            "When a true bounded scale has supported mean, SD, n, lower bound, upper bound, and SD "
            "status, but exact discrete granularity is not stated, use granularity=continuous_observed_range "
            "and let deterministic math run strict range-plausibility only. Do not mark the row unsupported "
            "solely because exact SPRITE granularity is unavailable."
        ),
    },
    {
        "lesson": "granularity_discipline",
        "instruction": (
            "Never infer granularity from decimal precision, reported means, row spacing, or a "
            "computed step between values. Use granularity=1 only for explicitly integer/binary/"
            "single-item scales; use continuous_observed_range or unsupported when the step is not defensible."
        ),
    },
    {
        "lesson": "binary_indicators",
        "instruction": (
            "Rows labeled like '(1 = urban)' or '(1 = South)' are binary indicators with bounds 0-1 "
            "and granularity 1, even when embedded among multi-item scales."
        ),
    },
    {
        "lesson": "impossibility_is_not_rejection",
        "instruction": (
            "Do not reject a row because the reported mean/SD/range combination looks impossible. "
            "If the PDF supports mean, SD, n, bounds, and SD status, approve it for deterministic math."
        ),
    },
    {
        "lesson": "revise_bad_bindings",
        "instruction": (
            "When a parser or prior role used the wrong n, bounds, spread label, arm, timepoint, "
            "or granularity, correct the structured row and log the revision instead of passing "
            "the bad input downstream."
        ),
    },
    {
        "lesson": "primary_table_priority",
        "instruction": (
            "When two tables repeat similar rows and only one has direct, coherent cell/group n "
            "evidence, preserve the primary/raw table rows and quarantine only the conflicting "
            "duplicate or adjusted/repeated table rows."
        ),
    },
    {
        "lesson": "scale_statement_precedence",
        "instruction": (
            "A direct methods/table statement such as 'nine-point scales from 1 to 9' outranks "
            "nearby unrelated 1-7, 0-10, or observed ranges. Apply it to the same table/outcome "
            "family when the manuscript wording supports that scope."
        ),
    },
    {
        "lesson": "explicit_composite_granularity",
        "instruction": (
            "Exact fractional granularity is allowed when the manuscript explicitly defines an "
            "individual score as an average or total over a fixed number of integer-scored items/"
            "attempts. In that case, granularity is item_step divided by item_count for averages."
        ),
    },
    {
        "lesson": "combined_stimulus_rating_granularity",
        "instruction": (
            "For ad, stimulus, scent, or vignette pretests, do not assume integer Likert granularity "
            "when the reported cell combines or averages multiple rated stimuli. If the evidence shows "
            "two integer-scored stimuli were combined, use granularity 0.5; otherwise mark exact "
            "granularity unsupported rather than forcing a single-item SPRITE flag."
        ),
    },
    {
        "lesson": "explicit_group_n_binding",
        "instruction": (
            "If a table omits per-cell n but an arm/condition n is explicitly stated for that "
            "table or experiment and there is no conflicting missingness, bind that group n to "
            "the column's rows and record the provenance."
        ),
    },
    {
        "lesson": "continuous_observed_range_scope",
        "instruction": (
            "Observed min-max ranges for continuous clinical variables such as age, BMI, duration, "
            "interval in months/years, lab values, or gestational age are not target bounded scales "
            "for this SPRITE audit. Do not promote them as findings unless the row is a true bounded "
            "scale, ordinal item, binary indicator, or count outcome."
        ),
    },
    {
        "lesson": "count_outcomes_are_discrete",
        "instruction": (
            "Rows that are explicitly counts, such as parity or number/no. of stillbirths, abortions, "
            "pregnancies, deliveries, events, or episodes, can use granularity 1 when the count range and "
            "n are source-supported."
        ),
    },
    {
        "lesson": "self_efficacy_average_guard",
        "instruction": (
            "For composite self-efficacy or questionnaire averages, do not infer exact fractional "
            "granularity merely from the number of items. Exact fractional SPRITE requires explicit "
            "person-level scoring/averaging evidence; otherwise keep range-plausibility only or mark unsupported."
        ),
    },
    {
        "lesson": "fixed_attempt_motor_scores",
        "instruction": (
            "When a motor-performance score is explicitly based on a fixed number of attempts/trials and "
            "each attempt is scored on a bounded integer rubric, the person-level average has granularity "
            "item_step divided by attempt_count. Apply this only to that motor score, not to separate "
            "self-efficacy/questionnaire averages unless their scoring formula is equally explicit."
        ),
    },
    {
        "lesson": "related_tables_are_not_duplicates",
        "instruction": (
            "Do not quarantine one table just because another table has similar outcomes. Treat tables as "
            "duplicates only when the same row/cell is repeated with the same analysis target. If tables "
            "have different groupings, n values, columns, or cell values, preserve both as separate candidates."
        ),
    },
    {
        "lesson": "condition_n_over_t_df_ambiguity",
        "instruction": (
            "If a condition/arm n is explicitly stated, use it for that condition's descriptive row unless "
            "the article states row-level missingness. A t-test df inconsistency alone is a conflict note, "
            "not enough to erase an explicitly stated condition n."
        ),
    },
    {
        "lesson": "known_scale_registry",
        "instruction": (
            "Use the known-scale registry only when the row names the same instrument/domain and the "
            "article does not indicate a conflicting version. Registry support must be documented in "
            "bounds_binding_reason; it is not a license to guess unrelated bounds."
        ),
    },
    {
        "lesson": "reported_precision_preservation",
        "instruction": (
            "Preserve the exact reported numeric strings from the PDF, including trailing zeros such as "
            "0.30 or 2.00. Deterministic SPRITE uses reported rounding precision; do not normalize those "
            "strings before math."
        ),
    },
    {
        "lesson": "repeated_table_recovery",
        "instruction": (
            "When the same construct appears in multiple tables, preserve each row separately if page, "
            "table, grouping, n, value, or decimal precision differs. Do not drop a row because a related "
            "table looked similar."
        ),
    },
    {
        "lesson": "direct_printed_flag_precedence",
        "instruction": (
            "A directly printed, source-supported row that deterministic math flags remains a candidate "
            "finding even when a nearby rounded, repeated, corrected, or counterpart row would be clean. "
            "Suppress only exact duplicates or rows proven to be extraction artifacts."
        ),
    },
    {
        "lesson": "change_score_scope",
        "instruction": (
            "Change-score rows can be in scope only when the underlying bounded scale, transform bounds, "
            "n, SD status, and provenance are explicit. Otherwise mark unsupported rather than guessing."
        ),
    },
    {
        "lesson": "change_score_transform_bounds",
        "instruction": (
            "When a supported row is a change from baseline/final-minus-baseline on a bounded scale, use "
            "transformed bounds of lower_minus_upper to upper_minus_lower, not the original scale bounds."
        ),
    },
    {
        "lesson": "averaged_item_composite_granularity",
        "instruction": (
            "When the manuscript states that a participant score is the average of a fixed number of "
            "integer-scored items, use item_step divided by item_count as exact granularity. For example, "
            "four 1-step items averaged together imply granularity 0.25."
        ),
    },
]

ROLE_SPECIFIC_CALIBRATION_RULES = {
    "full_paper_reader": [
        "Capture all table notes that define SD notation, including 'SDs are in parentheses' and French 'ET'.",
        "Record every candidate scale definition and which rows/tables it applies to; preserve competing scale possibilities.",
        "Flag table rows that are binary indicators, observed ranges, change scores, SEM/IQR/CI rows, or supplement-dependent.",
        "Separate primary/raw tables from repeated, adjusted, derived, or duplicate tables when both are present.",
        "Overinclude at the Reader stage: every mean/SD cell that might be a bounded-scale, ordinal, binary, or count row should be carried forward with uncertainty rather than silently omitted.",
        "Do not collapse related tables. If two tables differ in grouping, n, columns, or values, preserve both tables and their rows separately.",
        "Record the exact printed numeric strings for mean and SD before any normalization, including trailing zeros.",
        "If repeated tables report the same outcome with different table IDs, groupings, n values, values, or precision, preserve every distinct row.",
        "If a methods/table note says an outcome also appears in another table or subgroup comparison, inspect that table and extract those rows separately; do not merely note the cross-reference.",
        "For subgroup or condition tables, extract the subgroup-specific n from the table/header/footnote even when a related earlier table has different group n values.",
    ],
    "statistical_input_builder": [
        "For VAS or other continuous scales, use continuous_observed_range unless an exact scoring step is explicitly stated.",
        "For single Likert-item rows, granularity 1 is defensible when the item range is explicitly reported.",
        "For composite or questionnaire totals/averages, infer a fractional step only when item count and scoring formula are explicit; otherwise mark unsupported or continuous_observed_range.",
        "Use observed table min/max ranges for strict range-plausibility only; do not convert them into exact SPRITE unless the unit is explicit.",
        "If a true bounded scale has supported lower/upper bounds but no exact response step, set granularity=continuous_observed_range and keep the row ready for strict range-plausibility.",
        "Do not send continuous clinical observed-range rows such as age, BMI, interval months, duration years, gestational age, or lab values to math as positives; mark them unsupported/out-of-scope for this audit unless they are true bounded scales.",
        "For count-like outcomes such as parity or number/no. of events, revise granularity to 1 when n and observed count bounds are source-supported.",
        "For fixed-attempt motor performance, use granularity item_step/attempt_count when the paper explicitly states both the attempt count and per-attempt bounded scoring rubric.",
        "If a manuscript states all rows/items in a table use 1-9 scales, do not bind a neighboring 1-7 scale from another construct.",
        "When related tables differ in grouping, n, columns, or values, keep both tables as separate candidates; quarantine only exact duplicated rows.",
        "Use explicitly stated experiment/condition n for a table column when row cells omit n and no table-specific conflict exists.",
        "If condition n is stated but a t-test df implies possible missingness, bind the condition n and record the conflict unless the article states row-level missingness.",
        "Use known-scale registry bounds only when the candidate row names the matching instrument/domain and the article does not identify a conflicting version.",
        "When the Reader output identifies a named instrument plus item/version evidence, such as HAMA 14 items or HAMD 24 items, use the matching known-scale registry row if no conflict is present.",
        "For every ready row, fill or explain: n_source_scope, n_binding_reason, bounds_source_scope, bounds_binding_reason, competing_bounds_reviewed, granularity_source, spread_label_source.",
        "Populate mean_reported_text and sd_reported_text from the exact PDF text; these text fields are what deterministic math should use.",
        "For averaged composite rows, bind fractional granularity only when the manuscript states both fixed item/attempt count and that the person score is averaged.",
        "For content/arousal/symptom composites that average a fixed number of integer items, calculate granularity as item_step/item_count and record the exact item-count evidence.",
        "For change-score rows, transform bounds from the source scale as lower-upper to upper-lower when the row is explicitly a difference/change score.",
        "For combined stimulus/ad/pretest rows, do not use single-item granularity when the reported cell aggregates multiple rated stimuli; document the stimulus count or mark exact granularity unsupported.",
    ],
    "pre_math_qc": [
        "Check scale-bound domain before approval: row outcome, table caption, methods scale text, and supplement must agree.",
        "Check n binding hierarchy: row cell, column/header, table note, arm/timepoint text, then only unambiguous article-level n.",
        "Approve source-supported impossible-looking rows for math; the deterministic engine decides incompatibility.",
        "Reject or revise rows whose exact SPRITE flag would depend on guessed granularity.",
        "Do not reject a true bounded-scale row solely because exact granularity is unknown; revise granularity to continuous_observed_range and approve for strict range-plausibility when mean, SD, n, bounds, and SD status are supported.",
        "Do not reject a directly printed narrative/table row solely because a related table cell is messy or differently formatted; if mean, SD, n, bounds, SD status, and provenance are defensible, approve for math and document the conflict for triage.",
        "Revise bounds when a direct table/methods scale statement applies and a prior role used an unrelated nearby scale.",
        "Revise granularity from continuous_observed_range to an exact fractional value only when the score formula/item count is explicit.",
        "Reject continuous observed-range rows for age, BMI, interval months, duration years, gestational age, and labs as out of scope for bounded-scale SPRITE findings.",
        "Revise count-like observed-range rows to granularity 1 when the outcome is explicitly a count and the count bounds are source-supported.",
        "Revise fixed-attempt motor-performance averages to the explicit item_step/attempt_count granularity when source-supported.",
        "Do not reject a table row merely because a related table has similar outcomes; preserve related tables unless they are exact duplicate rows.",
        "Do not reject explicitly stated condition n solely because a t-test df suggests possible missingness; log the conflict and use the condition n unless row-level missingness is stated.",
        "Allow known-scale registry bounds only when the candidate row names the matching instrument/domain and no conflicting instrument version is present.",
        "Revise to the matching known-scale registry bounds when the locked Reader output supports the instrument and version, such as HAMA 14 items or HAMD 24 items.",
        "Check that mean_reported_text and sd_reported_text preserve printed trailing zeros; revise them from PDF evidence before approving math.",
        "For averaged fixed-item composites, verify that granularity equals item_step/item_count before approving exact SPRITE.",
        "For change scores, verify transformed bounds are used; reject original-scale bounds on difference rows.",
        "For averaged composite rows, revise granularity to item_step/item_count only when source-supported; otherwise keep unsupported or range-only.",
        "For combined ad/stimulus pretest rows, revise single-item granularity to the supported aggregate step, such as 0.5 for two averaged integer-scored stimuli.",
    ],
    "math_triage": [
        "For every positive, ask whether changing only bounds/granularity/n to the defensible PDF-supported value would remove the flag.",
        "Return positives to QC when the input uses a nearby but wrong scale range or guessed fractional granularity.",
        "Return positives to QC when they come from continuous clinical observed ranges rather than bounded scales, ordinal items, binary indicators, or count outcomes.",
        "Escalate repeated-table conflicts and duplicated rows to secondary agentic review instead of confirming them.",
        "If a positive comes from a primary/raw table with direct n evidence, do not suppress it solely because a later duplicate table conflicts.",
        "Do not classify a flagged row as unresolved merely because a similar rounded/counterpart row is clean; require a specific reason that the flagged row is not actually printed or is wrongly bound.",
        "If a positive depends on rounded SD precision, verify the math used the exact printed SD string rather than a normalized numeric value.",
    ],
    "secondary_agentic_review": [
        "Independently re-check unresolved positives against the locked evidence packet, deterministic row, and triage rationale.",
        "Classify as confirmed only when deterministic math support and source evidence support are both present.",
        "Classify unresolved conflicts as agentic_review_unresolved, not as positives.",
        "If a deterministic flag has direct printed evidence and the competing clean row is a different table/cell/precision, confirm or preserve the flagged row rather than letting the clean counterpart erase it.",
        "Classify weak or missing evidence as unsupported_insufficient_evidence.",
        "Do not introduce article-specific assumptions or non-SPRITE error families.",
    ],
    "arbiter": [
        "Do not confirm a positive unless the final structured row has defensible n, bounds, granularity, and SD-status evidence.",
        "Treat unresolved scale-bound conflicts, repeated-table n conflicts, and guessed granularity as agentic_review_unresolved or unsupported.",
        "Do not demote a source-supported deterministic positive because a nearby rounded/counterpart row is clean; demote only with a concrete extraction, n, SD-label, bounds, or duplicate defect.",
        "Do not confirm positives from continuous clinical observed-range rows unless the row is clearly a bounded scale, ordinal item, binary indicator, or count outcome.",
        "Keep confirmed rows from primary/raw tables when duplicate-table conflict has already been isolated to the duplicate table.",
        "Do not classify physical intake or consumption observed-range rows as SPRITE findings unless the study defines them as bounded scale scores.",
    ],
}

ROLE_DEPENDENCIES = {
    "full_paper_reader": [],
    "statistical_input_builder": ["reader_pass"],
    "pre_math_qc": ["input_builder_pass"],
    "math_triage": ["deterministic_math"],
    "secondary_agentic_review": ["deterministic_math", "math_triage"],
    "arbiter": [
        "reader_pass",
        "input_builder_pass",
        "pre_math_qc",
        "deterministic_math",
        "math_triage",
        "secondary_agentic_review",
    ],
}

ROLE_OUTPUT_FILES = {
    "full_paper_reader": [
        "article_evidence_map.json",
        "table_inventory.csv",
        "scale_inventory.csv",
        "candidate_outcome_inventory.csv",
        "uncertainty_notes.md",
    ],
    "statistical_input_builder": ["candidate_input.csv", "candidate_input.json", "candidate_packets/"],
    "pre_math_qc": [
        "pre_math_qc.csv",
        "approved_math_inputs.csv",
        "rejected_or_uncertain_inputs.csv",
        "revision_log.csv",
    ],
    "math_triage": [
        "triage_results.csv",
        "error_reason_classification.csv",
        "recommended_next_action.csv",
    ],
    "secondary_agentic_review": [
        "secondary_review_results.csv",
        "uncertainty_resolution.csv",
        "recommended_final_classification.csv",
    ],
    "arbiter": [
        "arbiter_results.csv",
        "disagreement_log.csv",
        "missed_candidate_review.csv",
        "false_positive_review.csv",
    ],
}

AGENTIC_ROLES = tuple(ROLE_OUTPUT_FILES)
ARTICLE_JOB_ROLES = AGENTIC_ROLES
MAX_AGENT_JOB_RETRIES = 3
LEDGER_LOCK_STALE_SECONDS = 600
ROLE_STAGE_MAP = {
    "full_paper_reader": "reader_pass",
    "statistical_input_builder": "input_builder_pass",
    "pre_math_qc": "pre_math_qc",
    "math_triage": "math_triage",
    "secondary_agentic_review": "secondary_agentic_review",
    "arbiter": "arbiter",
}
AGENT_ATTESTATION_FILE = "agent_attestation.json"
PROTOCOL_VALIDATION_STAGE = "agentic_protocol_validation"
ARTICLE_JOB_LEDGER_HEADERS = [
    "run_id",
    "article_id",
    "role",
    "status",
    "subagent_id",
    "prompt_hash",
    "allowed_input_hashes",
    "dependency_lock_hashes",
    "pdf_hash",
    "output_hash",
    "created_at",
    "updated_at",
    "started_at",
    "locked_at",
    "retry_count",
    "lock_path",
    "output_path",
    "last_error",
]
SIMPLE_AGENTIC_ROLES = ("evidence_extraction", "result_review")
SIMPLE_ROLE_OUTPUT_FILES = {
    "evidence_extraction": [
        "candidate_input.csv",
        "candidate_input.json",
        "unsupported_rows.csv",
        "table_inventory.csv",
        "review_notes.md",
    ],
    "result_review": [
        "review_results.csv",
        "missed_candidate_review.csv",
        "false_positive_review.csv",
        "unsupported_review.csv",
    ],
}
SPECIFIC_EVIDENCE_DEFECTS = {
    "wrong_mean",
    "wrong_sd",
    "wrong_spread_label",
    "wrong_n",
    "wrong_bounds",
    "wrong_scale",
    "wrong_domain",
    "duplicate_exact_row",
    "out_of_scope_non_scale",
}
TERMINAL_JOB_BLOCKERS = {"blocked"}
PARSER_DRAFT_MARKERS = [
    "draft_parser_scaffold",
    "needs_codex",
    "needs_statistical_input_builder_agent_review",
    "needs_codex_full_paper_reader_review",
    "Parser-created draft",
    "Auto-extracted draft",
]


def repo_paths(root: Path) -> dict[str, Path]:
    return {
        "data": root / "data",
        "corpus": root / "data" / "manuscript_corpus",
        "input_papers": root / "data" / "manuscript_corpus" / "input_papers",
        "managed_pdfs": root / "data" / "manuscript_corpus" / "managed_pdfs",
        "artifacts": root / "artifacts",
        "agentic_runs": root / "artifacts" / "agentic_runs",
        "reports": root / "reports",
    }


def ingest_corpus(root: Path, source_dir: Path, manifest: Path | None = None) -> Path:
    paths = repo_paths(root)
    paths["managed_pdfs"].mkdir(parents=True, exist_ok=True)
    paths["corpus"].mkdir(parents=True, exist_ok=True)
    manifest_rows = _manifest_by_filename(manifest)
    article_rows: list[dict[str, str]] = []
    hash_rows: list[dict[str, str]] = []
    eligibility_rows: list[dict[str, str]] = []
    stage_rows: list[dict[str, str]] = []
    seen_hashes: dict[str, str] = {}

    for index, pdf_path in enumerate(sorted(source_dir.glob("*.pdf")), start=1):
        metadata = manifest_rows.get(pdf_path.name, {})
        article_id = metadata.get("article_id") or slugify(pdf_path.stem, fallback=f"article-{index:04d}")
        pdf_hash = sha256_file(pdf_path)
        duplicate_of = seen_hashes.get(pdf_hash, "")
        seen_hashes.setdefault(pdf_hash, article_id)
        readable, readable_reason = _pdf_readable(pdf_path)
        metadata_present, missing_metadata = _metadata_present(metadata)
        in_scope = (metadata.get("in_scope") or "").lower() in {"yes", "true", "1", "in_scope"}
        status_reasons = []
        if not readable:
            status_reasons.append(readable_reason)
        if duplicate_of:
            status_reasons.append(f"duplicate_of:{duplicate_of}")
        if not metadata_present:
            status_reasons.append(f"metadata_missing:{';'.join(missing_metadata)}")
        if not metadata.get("eligibility_status"):
            status_reasons.append("eligibility_status_missing")
        if metadata.get("in_scope") == "":
            status_reasons.append("in_scope_missing")
        managed_path = paths["managed_pdfs"] / f"{article_id}.pdf"
        if not duplicate_of:
            shutil.copy2(pdf_path, managed_path)
        status = "ready" if readable and metadata_present and not duplicate_of else "qc_failed"
        row = {
            "article_id": article_id,
            "source_filename": pdf_path.name,
            "managed_pdf_path": str(managed_path if not duplicate_of else ""),
            "title": metadata.get("title", ""),
            "journal": metadata.get("journal", ""),
            "year": metadata.get("year", ""),
            "eligibility_status": metadata.get("eligibility_status", ""),
            "in_scope": metadata.get("in_scope", ""),
            "status": status,
            "status_reason": ";".join(status_reasons),
        }
        article_rows.append(row)
        hash_rows.append(
            {
                "article_id": article_id,
                "source_filename": pdf_path.name,
                "sha256": pdf_hash,
                "bytes": str(pdf_path.stat().st_size),
                "duplicate_of": duplicate_of,
            }
        )
        eligibility_rows.append(
            {
                "article_id": article_id,
                "eligibility_status": metadata.get("eligibility_status", ""),
                "in_scope": str(in_scope).lower(),
                "qc_status": "pass" if metadata_present and metadata.get("eligibility_status") and metadata.get("in_scope") else "fail",
                "missing_fields": ";".join(missing_metadata),
            }
        )
        stage_rows.append(
            {
                "article_id": article_id,
                "stage": "corpus_manager",
                "status": status,
                "qc_pdf_readable": str(readable).lower(),
                "qc_metadata_present": str(metadata_present).lower(),
                "qc_no_duplicate": str(not duplicate_of).lower(),
                "qc_hash_recorded": "true",
                "updated_at": utc_now_iso(),
            }
        )

    write_csv(paths["corpus"] / "article_manifest.csv", article_rows, ARTICLE_HEADERS)
    write_csv(paths["corpus"] / "pdf_hash_manifest.csv", hash_rows)
    write_csv(paths["corpus"] / "eligibility_status.csv", eligibility_rows)
    write_csv(paths["corpus"] / "stage_status.csv", stage_rows)
    return paths["corpus"]


def prepare_agentic_run(root: Path, run_id: str, source_dir: Path, manifest: Path, batch_size: int = 4) -> Path:
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")
    corpus_dir = ingest_corpus(root, source_dir, manifest)
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    blind_root = run_root / "blind_workspace"
    orchestration_root = run_root / "orchestration"
    input_dir = blind_root / "input_papers"
    batch_dir = blind_root / "batch_prompts"
    if blind_root.exists():
        raise FileExistsError(f"Refusing to overwrite existing blind workspace: {blind_root}")
    input_dir.mkdir(parents=True, exist_ok=False)
    batch_dir.mkdir(parents=True, exist_ok=True)
    orchestration_root.mkdir(parents=True, exist_ok=True)

    ready_articles = [row for row in read_csv(corpus_dir / "article_manifest.csv") if row.get("status") == "ready"]
    hash_rows = {row.get("article_id", ""): row for row in read_csv(corpus_dir / "pdf_hash_manifest.csv")}
    article_status_rows: list[dict[str, str]] = []
    source_manifest_rows: list[dict[str, str]] = []
    job_rows: list[dict[str, str]] = []
    for row in ready_articles:
        article_id = row["article_id"]
        managed_pdf = Path(row["managed_pdf_path"])
        blind_pdf = input_dir / f"{article_id}.pdf"
        shutil.copy2(managed_pdf, blind_pdf)
        hash_row = hash_rows.get(article_id, {})
        article_status_rows.append(
            {
                "article_id": article_id,
                "source_filename": row.get("source_filename", ""),
                "blind_pdf_path": str(blind_pdf),
                "sha256": sha256_file(blind_pdf),
                "status": "not_started",
                "current_role": "full_paper_reader",
                "updated_at": utc_now_iso(),
            }
        )
        source_manifest_rows.append(
            {
                "article_id": article_id,
                "source_filename": row.get("source_filename", ""),
                "blind_pdf_path": str(blind_pdf.relative_to(blind_root)),
                "sha256": hash_row.get("sha256", sha256_file(blind_pdf)),
                "title": row.get("title", ""),
                "journal": row.get("journal", ""),
                "year": row.get("year", ""),
                "eligibility_status": row.get("eligibility_status", ""),
                "in_scope": row.get("in_scope", ""),
            }
        )
        for role in ARTICLE_JOB_ROLES:
            job_rows.append(
                {
                    "run_id": run_id,
                    "article_id": article_id,
                    "role": role,
                    "status": "pending",
                    "subagent_id": "",
                    "prompt_hash": "",
                    "allowed_input_hashes": "",
                    "dependency_lock_hashes": "",
                    "pdf_hash": sha256_file(blind_pdf),
                    "output_hash": "",
                    "created_at": utc_now_iso(),
                    "updated_at": utc_now_iso(),
                    "started_at": "",
                    "locked_at": "",
                    "retry_count": "0",
                    "lock_path": "",
                    "output_path": "",
                    "last_error": "",
                }
            )

    write_csv(blind_root / "article_status.csv", article_status_rows)
    write_csv(blind_root / "source_manifest.csv", source_manifest_rows)
    write_json(
        blind_root / "state.json",
        {
            "run_id": run_id,
            "prepared_at": utc_now_iso(),
            "batch_size": batch_size,
            "article_count": len(ready_articles),
            "method_framing": METHOD_FRAMING,
            "status": "prepared_for_fresh_context_codex_agents",
            "strict_agentic": True,
            "forbidden_paths": ["answer_keys", "known_answer_key_score", "scoring", "prior_root_cause"],
            "required_roles": list(ARTICLE_JOB_ROLES),
            "required_job_count": len(job_rows),
        },
    )
    write_csv(orchestration_root / "agent_job_ledger.csv", job_rows, ARTICLE_JOB_LEDGER_HEADERS)
    write_json(
        orchestration_root / "orchestration_state.json",
        {
            "run_id": run_id,
            "status": "prepared",
            "strict_agentic": True,
            "article_count": len(ready_articles),
            "required_job_count": len(job_rows),
            "role_order": list(ARTICLE_JOB_ROLES),
            "updated_at": utc_now_iso(),
        },
    )
    _write_agentic_runbook(blind_root / "RUN_IN_CODEX.md", run_id, batch_size)
    for batch_number, start in enumerate(range(0, len(ready_articles), batch_size), start=1):
        batch_rows = source_manifest_rows[start : start + batch_size]
        _write_batch_prompt(batch_dir / f"batch_{batch_number:03d}.md", run_id, batch_number, batch_rows)
    write_json(
        blind_root / "blind_workspace_manifest.json",
        {
            "run_id": run_id,
            "created_at": utc_now_iso(),
            "source_dir": str(source_dir),
            "manifest": str(manifest),
            "blind_workspace_digest": directory_digest(blind_root),
            "article_count": len(ready_articles),
            "batch_count": len(list(batch_dir.glob("batch_*.md"))),
        },
    )
    lock_stage(
        run_root,
        "agentic_run_prepared",
        blind_root,
        metadata={
            "run_id": run_id,
            "purpose": "blind_workspace_for_fresh_context_codex_agents",
            "parser_scaffold_allowed": False,
        },
    )
    return blind_root


def prepare_simple_agentic_run(root: Path, run_id: str, source_dir: Path, manifest: Path, batch_size: int = 8) -> Path:
    paths = repo_paths(root)
    ingest_corpus(root, source_dir, manifest)
    run_root = paths["agentic_runs"] / run_id
    if run_root.exists():
        raise FileExistsError(f"Refusing to overwrite existing run folder: {run_root}")
    blind_root = run_root / "blind_workspace"
    input_dir = blind_root / "input_papers"
    prompt_dir = run_root / "simple_orchestration" / "job_prompts"
    input_dir.mkdir(parents=True, exist_ok=True)
    prompt_dir.mkdir(parents=True, exist_ok=True)

    ready_articles = [row for row in read_csv(paths["corpus"] / "article_manifest.csv") if row.get("status") == "ready"]
    hash_rows = {row.get("article_id", ""): row for row in read_csv(paths["corpus"] / "pdf_hash_manifest.csv")}
    source_manifest_rows: list[dict[str, str]] = []
    job_rows: list[dict[str, str]] = []
    for article in ready_articles:
        article_id = article["article_id"]
        source_pdf = Path(article["managed_pdf_path"])
        blind_pdf = input_dir / f"{article_id}.pdf"
        shutil.copy2(source_pdf, blind_pdf)
        pdf_hash = hash_rows.get(article_id, {}).get("sha256", sha256_file(blind_pdf))
        source_manifest_rows.append(
            {
                "article_id": article_id,
                "source_filename": article.get("source_filename", ""),
                "blind_pdf_path": str(blind_pdf.relative_to(blind_root)),
                "sha256": pdf_hash,
                "title": article.get("title", ""),
                "journal": article.get("journal", ""),
                "year": article.get("year", ""),
                "eligibility_status": article.get("eligibility_status", ""),
                "in_scope": article.get("in_scope", ""),
            }
        )
        job_rows.append(_simple_job_row(run_id, article_id, "evidence_extraction", pdf_hash))

    write_csv(blind_root / "source_manifest.csv", source_manifest_rows)
    write_json(
        blind_root / "state.json",
        {
            "run_id": run_id,
            "prepared_at": utc_now_iso(),
            "batch_size": batch_size,
            "article_count": len(ready_articles),
            "method_framing": METHOD_FRAMING,
            "workflow": "simple_agentic_v2",
            "status": "prepared_for_simple_fresh_context_codex_agents",
            "forbidden_paths": ["answer_keys", "known_answer_key_score", "scoring", "prior_root_cause"],
            "required_roles": list(SIMPLE_AGENTIC_ROLES),
        },
    )
    write_csv(_simple_job_ledger_path(run_root), job_rows, ARTICLE_JOB_LEDGER_HEADERS)
    _write_simple_runbook(blind_root / "RUN_IN_CODEX.md", run_id)
    write_json(
        run_root / "simple_orchestration" / "simple_state.json",
        {
            "run_id": run_id,
            "workflow": "simple_agentic_v2",
            "status": "prepared",
            "article_count": len(ready_articles),
            "updated_at": utc_now_iso(),
        },
    )
    lock_stage(
        run_root,
        "simple_agentic_run_prepared",
        blind_root,
        metadata={"workflow": "simple_agentic_v2", "parser_scaffold_allowed": False},
    )
    return blind_root


def claim_next_simple_job(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_simple_agentic_run(run_root)
    report_dir = run_root / "simple_orchestration"
    report_dir.mkdir(parents=True, exist_ok=True)
    with _job_ledger_lock(run_root):
        rows = _read_simple_job_ledger(run_root)
        in_progress_rows = [row for row in rows if row.get("status") == "in_progress"]
        batch_size = int(read_json(run_root / "blind_workspace" / "state.json").get("batch_size") or 1)
        if len(in_progress_rows) >= batch_size:
            in_progress = in_progress_rows[0]
            payload = _simple_job_payload("await_agent_output", run_id, in_progress, "batch_limit_reached")
            write_json(report_dir / "claimed_simple_job.json", payload)
            return report_dir / "claimed_simple_job.json"
        pending = next((row for row in rows if row.get("status") in {"pending", "failed"}), None)
        if pending is None:
            payload = _next_simple_action(root, run_root)
            write_json(report_dir / "claimed_simple_job.json", payload)
            return report_dir / "claimed_simple_job.json"
        prompt_path = _write_simple_job_prompt(root, run_root, pending["article_id"], pending["role"])
        prompt_hash = sha256_file(prompt_path)
        pending.update(
            {
                "status": "in_progress",
                "prompt_hash": prompt_hash,
                "started_at": utc_now_iso(),
                "updated_at": utc_now_iso(),
                "last_error": "",
            }
        )
        _write_simple_job_ledger(run_root, rows)
        payload = _simple_job_payload("simple_agent_job_claimed", run_id, pending, "ready_for_fresh_context_subagent")
        payload["prompt_path"] = str(prompt_path)
        payload["prompt_text"] = prompt_path.read_text(encoding="utf-8")
        payload["import_command"] = (
            f"uv run ahaudit import-simple-agent-output --run-id {run_id} --role {pending['role']} "
            f"--article-id {pending['article_id']} --input-path <agent_output_dir> --subagent-id <subagent_id>"
        )
    write_json(report_dir / "claimed_simple_job.json", payload)
    return report_dir / "claimed_simple_job.json"


def import_simple_agent_output(
    root: Path,
    run_id: str,
    role: str,
    article_id: str,
    input_path: Path,
    subagent_id: str = "",
) -> Path:
    _validate_simple_role(role)
    if not input_path.exists() or not input_path.is_dir():
        raise ValueError(f"Simple agent output must be an existing directory: {input_path}")
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_simple_agentic_run(run_root)
    job = _require_simple_job_row(run_root, article_id, role)
    if job.get("status") != "in_progress":
        raise ValueError(f"Cannot import simple output for {role}/{article_id}; job status is {job.get('status')}.")
    if subagent_id and job.get("subagent_id") and subagent_id != job.get("subagent_id"):
        raise ValueError(f"subagent_id mismatch for {role}/{article_id}.")
    _ensure_no_pdf_payload(input_path)
    issues = _simple_output_issues(run_root, article_id, role, input_path)
    if issues:
        _record_simple_job_failure(run_root, article_id, role, "; ".join(issue["issue"] for issue in issues[:5]))
        raise ValueError(f"Simple agent output failed validation: {'; '.join(issue['issue'] for issue in issues[:5])}")

    output_dir = run_root / "simple_agent_outputs" / role / article_id
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite simple agent output: {output_dir}")
    payload_dir = output_dir / "payload"
    shutil.copytree(input_path, payload_dir)
    output_hash = directory_digest(payload_dir)
    write_json(
        output_dir / "simple_agent_output_manifest.json",
        {
            "run_id": run_id,
            "article_id": article_id,
            "role": role,
            "subagent_id": subagent_id,
            "imported_at": utc_now_iso(),
            "payload_digest": output_hash,
            "files": file_manifest(payload_dir),
        },
    )
    lock_path = lock_stage(
        run_root,
        _simple_job_lock_stage(role, article_id),
        output_dir,
        metadata={"workflow": "simple_agentic_v2", "role": role, "article_id": article_id, "subagent_id": subagent_id},
    )
    _update_simple_job_row(
        run_root,
        article_id,
        role,
        {
            "status": "locked",
            "subagent_id": subagent_id or job.get("subagent_id", ""),
            "output_hash": output_hash,
            "locked_at": utc_now_iso(),
            "lock_path": str(lock_path),
            "output_path": str(output_dir),
        },
    )
    return output_dir


def run_simple_deterministic_math(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_simple_agentic_run(run_root)
    rows = _read_simple_job_ledger(run_root)
    evidence_jobs = [row for row in rows if row.get("role") == "evidence_extraction"]
    if not evidence_jobs or any(row.get("status") != "locked" for row in evidence_jobs):
        raise ValueError("All evidence_extraction jobs must be locked before simple deterministic math.")

    evidence_dir = run_root / "simple_evidence"
    pre_math_dir = run_root / "pre_math_qc"
    math_dir = run_root / "deterministic_math"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    pre_math_dir.mkdir(parents=True, exist_ok=True)
    math_dir.mkdir(parents=True, exist_ok=True)

    candidates: list[dict[str, str]] = []
    unsupported: list[dict[str, str]] = []
    tables: list[dict[str, str]] = []
    for job in evidence_jobs:
        payload = _simple_job_payload_dir(run_root, job["role"], job["article_id"])
        candidates.extend(read_csv(payload / "candidate_input.csv"))
        unsupported.extend(read_csv(payload / "unsupported_rows.csv"))
        tables.extend(read_csv(payload / "table_inventory.csv"))
    write_csv(evidence_dir / "candidate_input.csv", candidates)
    write_json(evidence_dir / "candidate_input.json", candidates)
    write_csv(evidence_dir / "unsupported_rows.csv", unsupported)
    write_csv(evidence_dir / "table_inventory.csv", tables)
    lock_stage(run_root, "simple_evidence", evidence_dir, metadata={"workflow": "simple_agentic_v2"})

    qc_rows: list[dict[str, str]] = []
    approved: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    revisions: list[dict[str, str]] = []
    for source_row in candidates:
        normalized, normalization_revisions = _normalize_pre_math_row(source_row)
        approval, reason = _simple_math_input_approval(normalized)
        qc_row = {**normalized, "pre_math_qc_status": approval, "pre_math_qc_reason": reason}
        qc_rows.append(qc_row)
        revisions.extend(normalization_revisions)
        if approval == "approved":
            approved.append(qc_row)
        else:
            rejected.append(qc_row)
    write_csv(pre_math_dir / "pre_math_qc.csv", qc_rows)
    write_csv(pre_math_dir / "approved_math_inputs.csv", approved)
    write_csv(pre_math_dir / "rejected_or_uncertain_inputs.csv", rejected)
    write_csv(pre_math_dir / "revision_log.csv", revisions)
    lock_stage(run_root, "pre_math_qc", pre_math_dir, metadata={"workflow": "simple_agentic_v2", "role": "evidence_gate"})

    result_rows = _run_deterministic_rows(approved)
    write_csv(math_dir / "deterministic_results.csv", result_rows)
    write_json(
        math_dir / "formula_threshold_log.json",
        {
            "authority": "deterministic_code_only",
            "exact_sprite": "enumerates bounded discrete datasets when feasible",
            "strict_range_plausibility": "Bhatia-Davis bounded SD maximum with sample correction",
        },
    )
    write_json(math_dir / "code_version_manifest.json", {"package": "ahaudit", "method_framing": METHOD_FRAMING})
    write_json(math_dir / "reproducibility_log.json", {"input_stage": "simple_evidence", "rows": len(result_rows)})
    lock_stage(run_root, "deterministic_math", math_dir, metadata={"workflow": "simple_agentic_v2", "role": "deterministic_math_engine"})
    _ensure_simple_review_jobs(run_root)
    return math_dir


def finalize_simple_agentic_lock(root: Path, run_id: str) -> Path:
    validate_simple_agentic_run(root, run_id)
    run_root = repo_paths(root)["agentic_runs"] / run_id
    output_dir = run_root / "agentic_final_lock"
    output_dir.mkdir(parents=True, exist_ok=True)
    review_by_candidate = _simple_review_index(run_root)
    final_rows: list[dict[str, str]] = []
    finalization_log: list[dict[str, str]] = []
    seen_positive_signatures: set[str] = set()

    for row in read_csv(run_root / "deterministic_math" / "deterministic_results.csv"):
        reviewed = {**row, **review_by_candidate.get(_agentic_article_candidate_key(row), {})}
        classification = _simple_final_classification(reviewed)
        final_row = {
            **reviewed,
            "arbiter_original_classification": reviewed.get("review_classification", ""),
            "arbiter_classification": classification,
            "final_classification": classification,
            "agentic_final_lock_status": "agentic_locked" if classification != "agentic_review_unresolved" else "agentic_unresolved",
        }
        positive_signature = _agentic_positive_signature(final_row)
        if positive_signature and positive_signature in seen_positive_signatures:
            finalization_log.append(
                {
                    "candidate_id": final_row.get("candidate_id", ""),
                    "final_classification": classification,
                    "agentic_final_lock_status": "duplicate_suppressed",
                    "notes": "Suppressed exact duplicate confirmed positive in simple final lock.",
                }
            )
            continue
        if positive_signature:
            seen_positive_signatures.add(positive_signature)
        final_rows.append(final_row)
        finalization_log.append(
            {
                "candidate_id": final_row.get("candidate_id", ""),
                "final_classification": classification,
                "agentic_final_lock_status": final_row["agentic_final_lock_status"],
                "notes": "Locked by simple agentic workflow from deterministic math and review output.",
            }
        )

    missed_rows = _simple_post_review_deterministic_rows(run_root)
    post_dir = run_root / "post_review_deterministic_math"
    if post_dir.exists():
        write_csv(post_dir / "deterministic_results.csv", missed_rows)
        write_json(
            post_dir / "reproducibility_log.json",
            {"input_stage": "result_review.missed_candidate_review", "rows": len(missed_rows)},
        )
        lock_stage(
            run_root,
            "post_review_deterministic_math",
            post_dir,
            metadata={"workflow": "simple_agentic_v2", "role": "post_review_deterministic_math_engine"},
        )
        for row in missed_rows:
            classification = _simple_final_classification(row)
            final_row = {
                **row,
                "arbiter_original_classification": row.get("review_classification", ""),
                "arbiter_classification": classification,
                "final_classification": classification,
                "agentic_final_lock_status": "agentic_locked" if classification != "agentic_review_unresolved" else "agentic_unresolved",
            }
            positive_signature = _agentic_positive_signature(final_row)
            if positive_signature and positive_signature in seen_positive_signatures:
                finalization_log.append(
                    {
                        "candidate_id": final_row.get("candidate_id", ""),
                        "final_classification": classification,
                        "agentic_final_lock_status": "duplicate_suppressed",
                        "notes": "Suppressed post-review duplicate confirmed positive in simple final lock.",
                    }
                )
                continue
            if positive_signature:
                seen_positive_signatures.add(positive_signature)
            final_rows.append(final_row)
            finalization_log.append(
                {
                    "candidate_id": final_row.get("candidate_id", ""),
                    "final_classification": classification,
                    "agentic_final_lock_status": final_row["agentic_final_lock_status"],
                    "notes": "Locked post-review deterministic math row after duplicate check.",
                }
            )

    write_csv(output_dir / "locked_manuscript_database.csv", final_rows)
    write_csv(output_dir / "agentic_finalization_log.csv", finalization_log)
    write_json(
        output_dir / "agentic_final_lock_manifest.json",
        {
            "method_framing": METHOD_FRAMING,
            "schema_version": "agentic_final_lock_v2",
            "workflow": "simple_agentic_v2",
            "locked_at": utc_now_iso(),
            "rows": len(final_rows),
            "rule": "deterministic_math_support_plus_simple_agentic_review",
        },
    )
    lock_stage(run_root, "agentic_final_lock", output_dir, metadata={"workflow": "simple_agentic_v2", "role": "agentic_final_lock"})
    return output_dir


def validate_simple_agentic_run(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_simple_agentic_run(run_root)
    report_dir = run_root / "simple_protocol_validation"
    report_dir.mkdir(parents=True, exist_ok=True)
    issues = _simple_protocol_issues(run_root)
    write_csv(report_dir / "simple_protocol_issues.csv", issues)
    write_json(
        report_dir / "simple_protocol_validation.json",
        {
            "run_id": run_id,
            "workflow": "simple_agentic_v2",
            "validated_at": utc_now_iso(),
            "status": "fail" if issues else "pass",
            "issue_count": len(issues),
        },
    )
    if issues:
        raise ValueError(f"Simple agentic validation failed with {len(issues)} issue(s).")
    lock_stage(run_root, "simple_agentic_protocol_validation", report_dir, metadata={"workflow": "simple_agentic_v2"})
    return report_dir


def prepare_agent_packets(root: Path, run_id: str, role: str) -> Path:
    _validate_role(role)
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    for dependency in ROLE_DEPENDENCIES[role]:
        require_lock(run_root, dependency)
    if role == "full_paper_reader" and not (paths["corpus"] / "article_manifest.csv").exists():
        raise FileNotFoundError("Corpus must be ingested before preparing Full-Paper Reader packets.")

    output_dir = run_root / "agent_packets" / role
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_role_prompt(output_dir, role)
    write_json(
        output_dir / "output_contract.json",
        {
            "role": role,
            "method_framing": METHOD_FRAMING,
            "required_outputs": ROLE_OUTPUT_FILES[role],
            "forbidden_input_patterns": BLIND_REVIEW_FORBIDDEN_PATTERNS,
            "deterministic_engine_contract": "DETERMINISTIC_ENGINE_CONTRACT.md",
            "calibration_lessons": CALIBRATION_LESSONS,
            "role_specific_rules": ROLE_SPECIFIC_CALIBRATION_RULES[role],
            "binding_evidence_fields": BINDING_EVIDENCE_FIELDS,
            "known_scale_registry": KNOWN_SCALE_REGISTRY,
            "global_rules": [
                "Codex agents read, extract, QC, triage, and adjudicate evidence.",
                "Deterministic code is the only arithmetic judge.",
                "Never guess missing n, SD labels, scale bounds, granularity, arms, timepoints, or outcome mappings.",
                "Unsupported evidence must be marked unsupported_insufficient_evidence or agentic_review_unresolved.",
                "Do not copy full copyrighted article text into public-release artifacts.",
            ],
        },
    )
    _write_blind_review_guardrail(output_dir)
    _write_deterministic_engine_contract(output_dir)
    _write_calibration_lessons(output_dir, role)
    _write_known_scale_registry(output_dir)
    write_csv(output_dir / "source_manifest.csv", _agent_source_manifest(root, run_root, role))
    write_csv(output_dir / "qc_gate_checklist.csv", _role_qc_checklist(role))
    _write_role_output_templates(output_dir, role)
    lock_stage(
        run_root,
        f"agent_packet_{role}",
        output_dir,
        metadata={"role": role, "purpose": "codex_agent_review_packet"},
    )
    return output_dir


def import_agent_output(root: Path, run_id: str, role: str, input_path: Path) -> Path:
    _validate_role(role)
    if not input_path.exists():
        raise FileNotFoundError(f"Agent output path does not exist: {input_path}")
    _ensure_no_pdf_payload(input_path)
    _validate_agent_output_payload(root, run_id, role, input_path)
    run_root = repo_paths(root)["agentic_runs"] / run_id
    output_dir = run_root / "agent_outputs" / role
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing imported agent output: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=False)
    payload_path = output_dir / "payload"
    if input_path.is_dir():
        shutil.copytree(input_path, payload_path)
        imported_files = file_manifest(payload_path)
    else:
        payload_path.mkdir(parents=True, exist_ok=True)
        target = payload_path / input_path.name
        shutil.copy2(input_path, target)
        imported_files = file_manifest(payload_path)
    write_json(
        output_dir / "agent_output_manifest.json",
        {
            "role": role,
            "imported_at": utc_now_iso(),
            "source_path": str(input_path),
            "payload_digest": directory_digest(payload_path),
            "files": imported_files,
            "output_contract": ROLE_OUTPUT_FILES[role],
            "note": "Imported Codex-agent role output. Stage commands prefer this over parser draft scaffolding.",
        },
    )
    lock_stage(
        run_root,
        f"agent_output_{role}",
        output_dir,
        metadata={"role": role, "purpose": "locked_agent_role_output"},
    )
    return output_dir


def next_agent_job(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    report_dir = run_root / "orchestration"
    report_dir.mkdir(parents=True, exist_ok=True)
    payload = _next_agent_job_payload(root, run_root)
    write_json(report_dir / "next_agent_job.json", payload)
    return report_dir / "next_agent_job.json"


def claim_next_agent_job(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    report_dir = run_root / "orchestration"
    report_dir.mkdir(parents=True, exist_ok=True)
    with _job_ledger_lock(run_root):
        payload = _claim_next_agent_job_payload(root, run_root)
    write_json(report_dir / "claimed_agent_job.json", payload)
    return report_dir / "claimed_agent_job.json"


def build_agent_job_prompt(root: Path, run_id: str, role: str, article_id: str) -> Path:
    _validate_role(role)
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    job = _require_job_row(run_root, article_id, role)
    _ensure_job_dependencies_locked(root, run_root, article_id, role)
    prepare_agent_packets(root, run_id, role)
    prompt_dir = run_root / "orchestration" / "agent_job_prompts" / role / article_id
    if prompt_dir.exists():
        shutil.rmtree(prompt_dir)
    prompt_dir.mkdir(parents=True, exist_ok=True)
    allowed_inputs = _job_allowed_inputs(root, run_root, article_id, role)
    allowed_hashes = {row["path"]: row["sha256"] for row in allowed_inputs}
    dependency_hashes = _job_dependency_lock_hashes(root, run_root, article_id, role)
    prompt = _agent_job_prompt_text(run_id, article_id, role, allowed_inputs, dependency_hashes)
    prompt_hash = sha256_text(prompt)
    (prompt_dir / "PROMPT.md").write_text(prompt, encoding="utf-8")
    write_csv(prompt_dir / "allowed_inputs_manifest.csv", allowed_inputs)
    write_json(
        prompt_dir / "job_contract.json",
        {
            "run_id": run_id,
            "article_id": article_id,
            "role": role,
            "prompt_hash": prompt_hash,
            "allowed_input_hashes": allowed_hashes,
            "dependency_lock_hashes": dependency_hashes,
            "required_outputs": ROLE_OUTPUT_FILES[role],
            "attestation_required": True,
            "fresh_context_required": True,
        },
    )
    lock_stage(
        run_root,
        _job_prompt_lock_stage(role, article_id),
        prompt_dir,
        metadata={"role": role, "article_id": article_id, "purpose": "fresh_context_agent_job_prompt"},
    )
    _update_job_row(
        run_root,
        article_id,
        role,
        {
            "status": "in_progress" if job.get("status") == "in_progress" else "prompt_built",
            "prompt_hash": prompt_hash,
            "allowed_input_hashes": json.dumps(allowed_hashes, sort_keys=True),
            "dependency_lock_hashes": json.dumps(dependency_hashes, sort_keys=True),
            "updated_at": utc_now_iso(),
            "last_error": "",
        },
    )
    return prompt_dir


def record_agent_spawn(root: Path, run_id: str, role: str, article_id: str, subagent_id: str) -> Path:
    _validate_role(role)
    if not subagent_id:
        raise ValueError("subagent_id is required.")
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    with _job_ledger_lock(run_root):
        job = _require_job_row(run_root, article_id, role)
        if job.get("status") != "in_progress":
            raise ValueError(f"Cannot record subagent for {role}/{article_id}; job is {job.get('status')}.")
        existing_subagent = job.get("subagent_id", "")
        if existing_subagent and existing_subagent != subagent_id:
            raise ValueError(
                f"Job {role}/{article_id} is already bound to subagent_id {existing_subagent}."
            )
        _update_job_row(
            run_root,
            article_id,
            role,
            {
                "subagent_id": subagent_id,
                "started_at": job.get("started_at") or utc_now_iso(),
                "updated_at": utc_now_iso(),
            },
        )
    report_dir = run_root / "orchestration" / "agent_spawns" / role
    report_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        report_dir / f"{article_id}.json",
        {
            "run_id": run_id,
            "article_id": article_id,
            "role": role,
            "subagent_id": subagent_id,
            "recorded_at": utc_now_iso(),
        },
    )
    return report_dir / f"{article_id}.json"


def validate_agent_job(root: Path, run_id: str, role: str, article_id: str, input_path: Path | None = None) -> Path:
    _validate_role(role)
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    payload_dir = input_path or _agent_job_payload_dir(run_root, role, article_id)
    report_dir = run_root / "orchestration" / "job_validation" / role
    report_dir.mkdir(parents=True, exist_ok=True)
    issues = _job_validation_issues(root, run_root, article_id, role, payload_dir)
    write_csv(report_dir / f"{article_id}.csv", issues)
    write_json(
        report_dir / f"{article_id}.json",
        {
            "run_id": run_id,
            "article_id": article_id,
            "role": role,
            "status": "fail" if issues else "pass",
            "issue_count": len(issues),
            "validated_at": utc_now_iso(),
            "input_path": str(payload_dir),
        },
    )
    if issues:
        raise ValueError(f"Agent job validation failed for {role}/{article_id} with {len(issues)} issue(s).")
    return report_dir / f"{article_id}.json"


def import_agent_job_output(
    root: Path,
    run_id: str,
    role: str,
    article_id: str,
    input_path: Path,
    subagent_id: str = "",
) -> Path:
    _validate_role(role)
    if not input_path.exists():
        raise FileNotFoundError(f"Agent job output path does not exist: {input_path}")
    if not input_path.is_dir():
        raise ValueError("Agent job output must be a directory.")
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    job = _require_job_row(run_root, article_id, role)
    if not job.get("prompt_hash"):
        raise ValueError(f"Agent job prompt has not been built for {role}/{article_id}.")
    if job.get("status") != "in_progress":
        raise ValueError(
            f"Cannot import agent output for {role}/{article_id}; job status is {job.get('status')}. "
            "Use claim-next-agent-job first."
        )
    expected_subagent_id = job.get("subagent_id", "")
    if not subagent_id:
        raise ValueError("subagent_id is required for strict article-level imports.")
    if not expected_subagent_id:
        raise ValueError(
            f"Cannot import agent output for {role}/{article_id}; no subagent has been recorded. "
            "Use record-agent-spawn first."
        )
    if expected_subagent_id != subagent_id:
        raise ValueError(
            f"Cannot import agent output for {role}/{article_id}; expected subagent_id "
            f"{expected_subagent_id}, got {subagent_id}."
        )
    output_dir = _agent_job_output_dir(run_root, role, article_id)
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite existing imported agent job output: {output_dir}")
    try:
        _ensure_no_pdf_payload(input_path)
        issues = _job_validation_issues(root, run_root, article_id, role, input_path)
        if issues:
            raise ValueError("; ".join(issue["issue"] for issue in issues[:5]))
    except Exception as exc:
        _record_job_failure(run_root, article_id, role, str(exc))
        raise
    payload_path = output_dir / "payload"
    shutil.copytree(input_path, payload_path)
    manifest_dir = output_dir
    output_hash = directory_digest(payload_path)
    write_json(
        manifest_dir / "agent_job_output_manifest.json",
        {
            "run_id": run_id,
            "article_id": article_id,
            "role": role,
            "subagent_id": subagent_id,
            "imported_at": utc_now_iso(),
            "source_path": str(input_path),
            "payload_digest": output_hash,
            "files": file_manifest(payload_path),
            "output_contract": ROLE_OUTPUT_FILES[role],
        },
    )
    lock_path = lock_stage(
        run_root,
        _job_lock_stage(role, article_id),
        output_dir,
        metadata={
            "role": role,
            "article_id": article_id,
            "source": "fresh_context_codex_agent_job",
            "subagent_id": subagent_id,
        },
    )
    _update_job_row(
        run_root,
        article_id,
        role,
        {
            "status": "locked",
            "subagent_id": subagent_id,
            "output_hash": output_hash,
            "updated_at": utc_now_iso(),
            "locked_at": utc_now_iso(),
            "lock_path": str(lock_path),
            "output_path": str(output_dir),
            "last_error": "",
        },
    )
    return output_dir


def advance_agent_stage(root: Path, run_id: str, role: str) -> Path:
    _validate_role(role)
    run_root = repo_paths(root)["agentic_runs"] / run_id
    _require_strict_agentic_run(run_root)
    unlocked = [
        row
        for row in _read_job_ledger(run_root)
        if row.get("role") == role and row.get("status") != "locked"
    ]
    if unlocked:
        raise ValueError(f"Cannot advance {role}; {len(unlocked)} article job(s) are not locked.")
    stage = ROLE_STAGE_MAP[role]
    stage_lock = run_root / "stage_locks" / f"{stage}.lock.json"
    if stage_lock.exists():
        lock_payload = read_json(stage_lock)
        if lock_payload.get("metadata", {}).get("source") == "article_level_codex_agent_outputs":
            return run_root / stage
        raise ValueError(f"Refusing to overwrite existing non-agentic stage lock: {stage_lock}")
    output_dir = run_root / stage
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError(f"Refusing to merge article jobs into non-empty unlocked stage directory: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    _merge_article_job_payloads(run_root, role, output_dir)
    lock_stage(
        run_root,
        stage,
        output_dir,
        metadata={"role": role, "source": "article_level_codex_agent_outputs"},
    )
    return output_dir


def orchestration_status(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    report_dir = run_root / "orchestration"
    report_dir.mkdir(parents=True, exist_ok=True)
    rows = _read_job_ledger(run_root)
    summary: list[dict[str, str]] = []
    for role in ARTICLE_JOB_ROLES:
        role_rows = [row for row in rows if row.get("role") == role]
        for status in ["pending", "prompt_built", "in_progress", "failed", "blocked", "locked"]:
            summary.append(
                {
                    "role": role,
                    "status": status,
                    "count": str(sum(1 for row in role_rows if row.get("status") == status)),
                }
            )
    write_csv(report_dir / "orchestration_status.csv", summary)
    write_json(
        report_dir / "orchestration_status.json",
        {
            "run_id": run_id,
            "strict_agentic": _strict_agentic_run(run_root),
            "job_count": len(rows),
            "locked_jobs": sum(1 for row in rows if row.get("status") == "locked"),
            "status": "complete" if rows and all(row.get("status") == "locked" for row in rows) else "in_progress",
            "next": _next_agent_job_payload(root, run_root),
            "updated_at": utc_now_iso(),
        },
    )
    return report_dir


def validate_agentic_protocol(root: Path, run_id: str) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    if _simple_agentic_run(run_root):
        return validate_simple_agentic_run(root, run_id)
    report_dir = run_root / "protocol_validation"
    report_dir.mkdir(parents=True, exist_ok=True)
    issues = _agentic_protocol_issues(root, run_root)
    status = "fail" if issues else "pass"
    write_csv(report_dir / "agentic_protocol_issues.csv", issues)
    write_json(
        report_dir / "agentic_protocol_validation.json",
        {
            "run_id": run_id,
            "validated_at": utc_now_iso(),
            "status": status,
            "issue_count": len(issues),
            "required_roles": list(AGENTIC_ROLES),
            "method_framing": METHOD_FRAMING,
        },
    )
    if issues:
        _mark_protocol_invalid(run_root, f"Agentic protocol validation failed with {len(issues)} issue(s).")
        raise ValueError(f"Agentic protocol validation failed with {len(issues)} issue(s).")
    lock_stage(
        run_root,
        PROTOCOL_VALIDATION_STAGE,
        report_dir,
        metadata={"status": "pass", "purpose": "fail_closed_agentic_protocol_gate"},
    )
    return report_dir


def require_agentic_protocol(root: Path, run_id: str) -> Path:
    return validate_agentic_protocol(root, run_id)


def run_scaffold_draft(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    run_reader_pass(root, run_id)
    run_input_builder_pass(root, run_id)
    run_pre_math_qc(root, run_id)
    run_deterministic_math(root, run_id)
    run_math_triage(root, run_id)
    run_secondary_agentic_review(root, run_id)
    output = run_arbiter(root, run_id)
    _mark_protocol_invalid(
        run_root,
        "Explicit parser/scaffold draft run. It is not valid for scoring, readiness, or Agentic Final Lock.",
    )
    return output


def run_reader_pass(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    output_dir = run_root / "reader_pass"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "full_paper_reader", output_dir, "reader_pass"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "full_paper_reader")
    prepare_agent_packets(root, run_id, "full_paper_reader")
    prompt_dir = run_root / "prompts"
    _write_role_prompt(prompt_dir, "full_paper_reader")
    article_rows = [row for row in read_csv(paths["corpus"] / "article_manifest.csv") if row.get("status") == "ready"]
    all_tables: list[dict[str, str]] = []
    all_scales: list[dict[str, str]] = []
    all_candidates: list[dict[str, str]] = []
    for article in article_rows:
        article_id = article["article_id"]
        pdf_path = Path(article["managed_pdf_path"])
        article_dir = output_dir / article_id
        article_dir.mkdir(parents=True, exist_ok=True)
        pages = _extract_pdf_pages(pdf_path)
        tables = _table_inventory(article_id, pages)
        scales = _scale_inventory(article_id, pages)
        candidates = [_with_draft_candidate_fields(row) for row in _candidate_inventory(article_id, pages, scales)]
        evidence_map = {
            "article_id": article_id,
            "method_framing": METHOD_FRAMING,
            "role_boundary": "Parser output is draft scaffolding for Codex review, not the final evidence reader.",
            "agent_role": "full_paper_reader",
            "agent_review_status": "needs_codex_full_paper_reader_review",
            "source_pdf_sha256": sha256_file(pdf_path),
            "pages_checked": len(pages),
            "tables_checked": len(tables),
            "supplement_references_checked": True,
            "scale_bounds_policy": "supported_or_marked_unknown",
            "sd_label_policy": "recorded_or_marked_unclear",
            "no_unsupported_assumptions": True,
            "pages": [{"page": page["page"], "text_snippet": compact_snippet(page["text"])} for page in pages],
        }
        write_json(article_dir / "article_evidence_map.json", evidence_map)
        write_csv(article_dir / "table_inventory.csv", tables)
        write_csv(article_dir / "scale_inventory.csv", scales)
        write_csv(article_dir / "candidate_outcome_inventory.csv", candidates, CANDIDATE_HEADERS)
        (article_dir / "uncertainty_notes.md").write_text(_uncertainty_notes(scales, candidates), encoding="utf-8")
        all_tables.extend(tables)
        all_scales.extend(scales)
        all_candidates.extend(candidates)
    write_csv(output_dir / "table_inventory.csv", all_tables)
    write_csv(output_dir / "scale_inventory.csv", all_scales)
    write_csv(output_dir / "candidate_outcome_inventory.csv", all_candidates, CANDIDATE_HEADERS)
    lock_stage(run_root, "reader_pass", output_dir, metadata={"role": "full_paper_reader"})
    return output_dir


def run_input_builder_pass(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "reader_pass")
    output_dir = run_root / "input_builder_pass"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "statistical_input_builder", output_dir, "input_builder_pass"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "statistical_input_builder")
    prepare_agent_packets(root, run_id, "statistical_input_builder")
    _write_role_prompt(run_root / "prompts", "statistical_input_builder")
    candidates = read_csv(run_root / "reader_pass" / "candidate_outcome_inventory.csv")
    input_rows: list[dict[str, str]] = []
    for row in candidates:
        supported, reason = _candidate_supported(row)
        candidate = {
            **row,
            "input_status": "ready_for_qc" if supported else "unsupported",
            "input_qc_reason": reason,
            "source_role": row.get("source_role") or "draft_parser_scaffold",
            "agent_review_status": row.get("agent_review_status") or "needs_statistical_input_builder_agent_review",
            "agent_notes": row.get("agent_notes") or "Parser-created draft; Codex role review should verify before manuscript use.",
        }
        input_rows.append(candidate)
        packet_dir = output_dir / "candidate_packets" / row["candidate_id"]
        packet_dir.mkdir(parents=True, exist_ok=True)
        write_json(packet_dir / "evidence_packet.json", candidate)
        (packet_dir / "START_HERE.md").write_text(_candidate_packet_markdown(candidate), encoding="utf-8")
    write_csv(output_dir / "candidate_input.csv", input_rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    write_json(output_dir / "candidate_input.json", input_rows)
    lock_stage(run_root, "input_builder_pass", output_dir, metadata={"role": "statistical_input_builder"})
    return output_dir


def run_pre_math_qc(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "input_builder_pass")
    output_dir = run_root / "pre_math_qc"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "pre_math_qc", output_dir, "pre_math_qc"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "pre_math_qc")
    prepare_agent_packets(root, run_id, "pre_math_qc")
    _write_role_prompt(run_root / "prompts", "pre_math_qc")
    rows = read_csv(run_root / "input_builder_pass" / "candidate_input.csv")
    qc_rows: list[dict[str, str]] = []
    approved: list[dict[str, str]] = []
    rejected: list[dict[str, str]] = []
    revision_rows: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str, str, str, str, str]] = set()
    seen_repeated_value_keys: set[tuple[str, str, str, str, str, str, str, str]] = set()
    seen_cross_table_outcome_values: dict[tuple[str, str, str, str, str, str, str, str], str] = {}
    for row in rows:
        row, normalization_revisions = _normalize_pre_math_row(row)
        key = (
            row.get("article_id", ""),
            row.get("outcome_name", ""),
            row.get("arm", ""),
            row.get("timepoint", ""),
            row.get("mean", ""),
            row.get("sd", ""),
        )
        repeated_value_key = _repeated_table_value_key(row)
        cross_table_value_key = _cross_table_outcome_value_key(row)
        prior_table = seen_cross_table_outcome_values.get(cross_table_value_key)
        duplicate = key in seen_keys or (
            _repeated_table_context(row) and repeated_value_key in seen_repeated_value_keys
        ) or (
            bool(prior_table)
            and bool(row.get("table_id", ""))
            and prior_table != row.get("table_id", "")
        )
        seen_keys.add(key)
        seen_repeated_value_keys.add(repeated_value_key)
        if cross_table_value_key not in seen_cross_table_outcome_values:
            seen_cross_table_outcome_values[cross_table_value_key] = row.get("table_id", "")
        approval, reason = _pre_math_approval(row, duplicate=duplicate)
        qc_row = {**row, "pre_math_qc_status": approval, "pre_math_qc_reason": reason}
        qc_rows.append(qc_row)
        revision_rows.extend(normalization_revisions)
        if approval == "approved":
            approved.append(qc_row)
        else:
            rejected.append(qc_row)
            revision_rows.append(
                {
                    "candidate_id": row.get("candidate_id", ""),
                    "revision_status": "not_revised",
                    "reason": reason,
                    "logged_at": utc_now_iso(),
                }
            )
    write_csv(output_dir / "pre_math_qc.csv", qc_rows)
    write_csv(output_dir / "approved_math_inputs.csv", approved)
    write_csv(output_dir / "rejected_or_uncertain_inputs.csv", rejected)
    write_csv(output_dir / "revision_log.csv", revision_rows)
    lock_stage(run_root, "pre_math_qc", output_dir, metadata={"role": "pre_math_qc"})
    return output_dir


def run_deterministic_math(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "pre_math_qc")
    output_dir = run_root / "deterministic_math"
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = read_csv(run_root / "pre_math_qc" / "approved_math_inputs.csv")
    result_rows: list[dict[str, str]] = []
    for source_row in rows:
        for row in _deterministic_input_rows(source_row):
            mean_text = _reported_numeric_text(row, "mean")
            sd_text = _reported_numeric_text(row, "sd")
            try:
                result = run_statistical_check(
                    mean=mean_text,
                    sd=sd_text,
                    n=row["n"],
                    lower_bound=row["scale_lower"],
                    upper_bound=row["scale_upper"],
                    granularity=row.get("granularity") or "1",
                )
                status = result.status
                check_type = result.check_type
                method = result.method
                message = result.message
                max_sd = result.max_sd
            except ValueError as exc:
                status = "invalid_input"
                check_type = "unsupported_sprite_context"
                method = "input_validation"
                message = str(exc)
                max_sd = ""
            result_rows.append(
                {
                    **row,
                    "math_mean_text": mean_text,
                    "math_sd_text": sd_text,
                    "deterministic_status": status,
                    "check_type": check_type,
                    "method": method,
                    "math_message": message,
                    "max_sd": max_sd,
                }
            )
    write_csv(output_dir / "deterministic_results.csv", result_rows)
    write_json(
        output_dir / "formula_threshold_log.json",
        {
            "authority": "deterministic_code_only",
            "exact_sprite": "enumerates bounded discrete datasets when feasible",
            "strict_range_plausibility": "Bhatia-Davis bounded SD maximum with sample correction",
        },
    )
    write_json(
        output_dir / "code_version_manifest.json",
        {"package": "ahaudit", "method_framing": METHOD_FRAMING},
    )
    write_json(
        output_dir / "reproducibility_log.json",
        {"input_lock": str(run_root / "stage_locks" / "pre_math_qc.lock.json"), "rows": len(result_rows)},
    )
    lock_stage(run_root, "deterministic_math", output_dir, metadata={"role": "deterministic_math_engine"})
    return output_dir


def _deterministic_input_rows(row: dict[str, str]) -> list[dict[str, str]]:
    normalized = _normalize_deterministic_bound_fields(row)
    if _has_row_level_math_values(normalized):
        return [normalized]
    if not _has_deterministic_bounds(normalized):
        return [normalized]

    expanded: list[dict[str, str]] = []
    for prefix in ["group_a", "group_b"]:
        arm_row = _deterministic_arm_row(normalized, prefix)
        if arm_row:
            expanded.append(arm_row)
    return expanded or [normalized]


def _normalize_deterministic_bound_fields(row: dict[str, str]) -> dict[str, str]:
    normalized = dict(row)
    if not normalized.get("n"):
        normalized["n"] = _first_present_value(normalized, ["n_value", "sample_size", "sample_n"])
    if not normalized.get("scale_lower"):
        normalized["scale_lower"] = _first_present_value(normalized, ["lower_bound", "bounds_lower", "scale_min", "lower"])
    if not normalized.get("scale_upper"):
        normalized["scale_upper"] = _first_present_value(normalized, ["upper_bound", "bounds_upper", "scale_max", "upper"])
    return normalized


def _first_present_value(row: dict[str, str], fields: list[str]) -> str:
    for field in fields:
        value = str(row.get(field, "")).strip()
        if value:
            return value
    return ""


def _has_row_level_math_values(row: dict[str, str]) -> bool:
    return all(str(row.get(field, "")).strip() for field in ["n", "mean", "sd"])


def _has_deterministic_bounds(row: dict[str, str]) -> bool:
    return bool(str(row.get("scale_lower", "")).strip() and str(row.get("scale_upper", "")).strip())


def _deterministic_arm_row(row: dict[str, str], prefix: str) -> dict[str, str] | None:
    n = str(row.get(f"{prefix}_n", "")).strip()
    mean = str(row.get(f"{prefix}_mean", "")).strip()
    sd = str(row.get(f"{prefix}_sd", "")).strip()
    if not (n and mean and sd):
        return None
    group_label = str(row.get(f"{prefix}_label", "")).strip() or prefix
    candidate_id = row.get("candidate_id", "")
    expanded = dict(row)
    expanded.update(
        {
            "candidate_id": f"{candidate_id}__{prefix}" if candidate_id else prefix,
            "source_candidate_id": candidate_id,
            "arm": group_label,
            "group_id": prefix,
            "group_label": group_label,
            "n": n,
            "mean": mean,
            "sd": sd,
            "mean_reported_text": row.get(f"{prefix}_mean_reported_text", "") or mean,
            "reported_mean_text": row.get(f"{prefix}_mean_reported_text", "") or mean,
            "sd_reported_text": row.get(f"{prefix}_sd_reported_text", "") or sd,
            "reported_sd_text": row.get(f"{prefix}_sd_reported_text", "") or sd,
            "deterministic_input_shape": "expanded_group_arm",
            "deterministic_input_source": prefix,
        }
    )
    expanded["provenance_note"] = "; ".join(
        filter(None, [row.get("provenance_note", ""), f"deterministic math expanded {prefix} from wide arm-level row"])
    )
    return expanded


def run_math_triage(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "deterministic_math")
    output_dir = run_root / "math_triage"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "math_triage", output_dir, "math_triage"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "math_triage")
    prepare_agent_packets(root, run_id, "math_triage")
    _write_role_prompt(run_root / "prompts", "math_triage")
    rows = read_csv(run_root / "deterministic_math" / "deterministic_results.csv")
    triage_rows: list[dict[str, str]] = []
    reason_rows: list[dict[str, str]] = []
    action_rows: list[dict[str, str]] = []
    for row in rows:
        positive = row.get("deterministic_status") == "flag"
        if row.get("deterministic_status") == "invalid_input" or (
            positive and BAD_SPREAD_RE.search(row.get("snippet", ""))
        ):
            classification = "wrong_or_unsupported_input"
            action = "return_to_pre_math_qc"
        elif positive and row.get("pre_math_qc_status") in {"approved", "revised"}:
            classification = "true_statistical_incompatibility"
            action = "send_to_arbiter"
        elif positive:
            classification = "wrong_or_unsupported_input"
            action = "return_to_pre_math_qc"
        else:
            classification = "no_deterministic_incompatibility"
            action = "send_to_arbiter"
        triage = {
            **row,
            "triage_classification": classification,
            "recommended_next_action": action,
            "triage_reviewer": "math_triage_agent",
        }
        triage_rows.append(triage)
        reason_rows.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "error_reason_classification": classification,
                "deterministic_status": row.get("deterministic_status", ""),
            }
        )
        action_rows.append({"candidate_id": row.get("candidate_id", ""), "recommended_next_action": action})
    write_csv(output_dir / "triage_results.csv", triage_rows)
    write_csv(output_dir / "error_reason_classification.csv", reason_rows)
    write_csv(output_dir / "recommended_next_action.csv", action_rows)
    lock_stage(run_root, "math_triage", output_dir, metadata={"role": "math_triage"})
    return output_dir


def run_secondary_agentic_review(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "deterministic_math")
    require_lock(run_root, "math_triage")
    output_dir = run_root / "secondary_agentic_review"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "secondary_agentic_review", output_dir, "secondary_agentic_review"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "secondary_agentic_review")
    prepare_agent_packets(root, run_id, "secondary_agentic_review")
    _write_role_prompt(run_root / "prompts", "secondary_agentic_review")
    rows = read_csv(run_root / "math_triage" / "triage_results.csv")
    review_rows: list[dict[str, str]] = []
    resolution_rows: list[dict[str, str]] = []
    classification_rows: list[dict[str, str]] = []
    for row in rows:
        classification = _secondary_review_classification(row)
        reason = _secondary_review_reason(row, classification)
        reviewed = {
            **row,
            "secondary_review_classification": classification,
            "secondary_review_reason": reason,
            "secondary_reviewer": "secondary_agentic_review",
        }
        review_rows.append(reviewed)
        resolution_rows.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "triage_classification": row.get("triage_classification", ""),
                "secondary_review_classification": classification,
                "secondary_review_reason": reason,
            }
        )
        classification_rows.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "recommended_final_classification": classification,
            }
        )
    write_csv(output_dir / "secondary_review_results.csv", review_rows)
    write_csv(output_dir / "uncertainty_resolution.csv", resolution_rows)
    write_csv(output_dir / "recommended_final_classification.csv", classification_rows)
    lock_stage(run_root, "secondary_agentic_review", output_dir, metadata={"role": "secondary_agentic_review"})
    return output_dir


def run_arbiter(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    for stage in [
        "reader_pass",
        "input_builder_pass",
        "pre_math_qc",
        "deterministic_math",
        "math_triage",
        "secondary_agentic_review",
    ]:
        require_lock(run_root, stage)
    output_dir = run_root / "arbiter"
    output_dir.mkdir(parents=True, exist_ok=True)
    if _use_imported_role_output(run_root, "arbiter", output_dir, "arbiter"):
        return output_dir
    _raise_if_strict_stage_fallback(run_root, "arbiter")
    prepare_agent_packets(root, run_id, "arbiter")
    _write_role_prompt(run_root / "prompts", "arbiter")
    triage_rows = read_csv(run_root / "secondary_agentic_review" / "secondary_review_results.csv")
    rejected_rows = read_csv(run_root / "pre_math_qc" / "rejected_or_uncertain_inputs.csv")
    final_rows: list[dict[str, str]] = []
    disagreement_rows: list[dict[str, str]] = []
    for row in triage_rows:
        classification = _arbiter_classification(row)
        final_rows.append({**row, "arbiter_classification": classification, "arbiter_reason": _arbiter_reason(row)})
        if classification == "agentic_review_unresolved":
            disagreement_rows.append(
                {
                    "candidate_id": row.get("candidate_id", ""),
                    "disagreement_type": "unresolved_agentic_evidence_conflict",
                    "reason": _arbiter_reason(row),
                }
            )
    for row in rejected_rows:
        final_rows.append(
            {
                **row,
                "deterministic_status": "",
                "check_type": "unsupported_sprite_context",
                "triage_classification": "not_sent_to_math",
                "arbiter_classification": "unsupported_insufficient_evidence",
                "arbiter_reason": row.get("pre_math_qc_reason", row.get("input_qc_reason", "")),
            }
        )
    write_csv(output_dir / "arbiter_results.csv", final_rows)
    write_csv(output_dir / "disagreement_log.csv", disagreement_rows)
    write_csv(output_dir / "missed_candidate_review.csv", [])
    write_csv(
        output_dir / "false_positive_review.csv",
        [row for row in final_rows if row.get("arbiter_classification") == "agentic_review_unresolved"],
    )
    lock_stage(run_root, "arbiter", output_dir, metadata={"role": "arbiter"})
    return output_dir


def finalize_agentic_lock(
    root: Path,
    run_id: str,
    *,
    require_protocol: bool = True,
) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    if require_protocol:
        require_agentic_protocol(root, run_id)
    require_lock(run_root, "arbiter")
    output_dir = run_root / "agentic_final_lock"
    output_dir.mkdir(parents=True, exist_ok=True)
    final_rows: list[dict[str, str]] = []
    finalization_log: list[dict[str, str]] = []
    deterministic_index = _deterministic_agentic_index(run_root)
    seen_positive_signatures: set[str] = set()
    for row in read_csv(run_root / "arbiter" / "arbiter_results.csv"):
        row = _enrich_agentic_row_from_deterministic(row, deterministic_index)
        candidate_id = row.get("candidate_id", "")
        check_type = _canonical_agentic_check_type(row)
        classification = _canonical_agentic_classification(row, check_type)
        lock_status = "agentic_unresolved" if classification == "agentic_review_unresolved" else "agentic_locked"
        scale_lower = _first_present_value(row, ["scale_lower", "lower_bound", "bounds_lower"])
        scale_upper = _first_present_value(row, ["scale_upper", "upper_bound", "bounds_upper"])
        reported_mean = _first_present_value(
            row,
            ["mean_reported_text", "reported_mean_text", "reported_mean", "math_mean_text", "mean_text", "mean"],
        )
        reported_sd = _first_present_value(
            row,
            ["sd_reported_text", "reported_sd_text", "reported_sd", "math_sd_text", "sd_text", "sd"],
        )
        final_row = {
            **row,
            "check_type": check_type or row.get("check_type", ""),
            "mean_reported_text": row.get("mean_reported_text", "") or reported_mean,
            "sd_reported_text": row.get("sd_reported_text", "") or reported_sd,
            "scale_lower": row.get("scale_lower", "") or scale_lower,
            "scale_upper": row.get("scale_upper", "") or scale_upper,
            "arbiter_original_classification": row.get("arbiter_classification", ""),
            "arbiter_classification": classification,
            "final_classification": classification,
            "agentic_final_lock_status": lock_status,
        }
        positive_signature = _agentic_positive_signature(final_row)
        if positive_signature and positive_signature in seen_positive_signatures:
            finalization_log.append(
                {
                    "candidate_id": candidate_id,
                    "arbiter_classification": classification,
                    "final_classification": classification,
                    "agentic_final_lock_status": "duplicate_suppressed",
                    "notes": "Suppressed exact duplicate confirmed positive in agentic final lock.",
                }
            )
            continue
        if positive_signature:
            seen_positive_signatures.add(positive_signature)
        final_rows.append(final_row)
        finalization_log.append(
            {
                "candidate_id": candidate_id,
                "arbiter_classification": classification,
                "final_classification": classification,
                "agentic_final_lock_status": lock_status,
                "notes": "Locked by agentic finalization from arbiter output.",
            }
        )
    write_csv(output_dir / "locked_manuscript_database.csv", final_rows)
    write_csv(output_dir / "agentic_finalization_log.csv", finalization_log)
    write_json(
        output_dir / "agentic_final_lock_manifest.json",
        {
            "method_framing": METHOD_FRAMING,
            "schema_version": "agentic_final_lock_v2",
            "locked_at": utc_now_iso(),
            "rows": len(final_rows),
            "rule": "deterministic_math_support_plus_agentic_adjudication",
        },
    )
    lock_stage(run_root, "agentic_final_lock", output_dir, metadata={"role": "agentic_final_lock"})
    return output_dir


def _deterministic_agentic_index(run_root: Path) -> dict[str, dict[str, dict[str, str]]]:
    path = run_root / "deterministic_math" / "deterministic_results.csv"
    by_candidate: dict[str, dict[str, str]] = {}
    by_signature: dict[str, dict[str, str]] = {}
    if not path.exists():
        return {"candidate": by_candidate, "signature": by_signature}
    for row in read_csv(path):
        candidate_key = _agentic_article_candidate_key(row)
        if candidate_key:
            by_candidate[candidate_key] = row
        signature = _agentic_value_signature(row)
        if signature and signature not in by_signature:
            by_signature[signature] = row
    return {"candidate": by_candidate, "signature": by_signature}


def _enrich_agentic_row_from_deterministic(
    row: dict[str, str],
    deterministic_index: dict[str, dict[str, dict[str, str]]],
) -> dict[str, str]:
    match = deterministic_index["candidate"].get(_agentic_article_candidate_key(row))
    if not match:
        signature = _agentic_value_signature(row)
        if signature:
            match = deterministic_index["signature"].get(signature)
    if not match:
        return row
    enriched = dict(row)
    for field in [
        "deterministic_status",
        "check_type",
        "method",
        "deterministic_method",
        "pre_math_qc_status",
        "mean_reported_text",
        "sd_reported_text",
        "math_mean_text",
        "math_sd_text",
        "n",
        "scale_lower",
        "scale_upper",
        "bounds_lower",
        "bounds_upper",
        "lower_bound",
        "upper_bound",
        "granularity",
    ]:
        if str(match.get(field, "")).strip():
            enriched[field] = match[field]
    return enriched


def _canonical_agentic_check_type(row: dict[str, str]) -> str:
    raw_check_type = row.get("check_type", "").strip()
    check_type = _canonical_positive_check_type(raw_check_type)
    if check_type:
        return check_type
    if raw_check_type and raw_check_type not in {"clean_or_unresolved", "unsupported_sprite_context"}:
        return raw_check_type
    if row.get("deterministic_status") != "flag":
        return _canonical_check_type_from_agentic_labels(row)
    method = row.get("deterministic_method", row.get("method", "")).strip().lower()
    return _canonical_positive_check_type(method) or _canonical_check_type_from_agentic_labels(row)


def _canonical_positive_check_type(value: str) -> str:
    value = value.strip().lower()
    if not value:
        return ""
    if value in {"exact_sprite", "exact_discrete", "sprite", "sprite_error"}:
        return "sprite_error"
    if value in {"strict_range_plausibility", "range_plausibility", "range_plausibility_error"}:
        return "range_plausibility_error"
    return ""


def _canonical_check_type_from_agentic_labels(row: dict[str, str]) -> str:
    label_text = " ".join(
        row.get(field, "")
        for field in [
            "final_classification",
            "arbiter_classification",
            "arbiter_final_classification",
            "arbiter_decision",
            "secondary_review_classification",
            "secondary_review_decision",
            "triage_classification",
            "triage_decision",
            "recommended_classification",
            "recommended_action",
            "arbiter_action",
        ]
    ).lower()
    if "range_plausibility" in label_text or "range_error" in label_text:
        return "range_plausibility_error"
    if "sprite_error" in label_text or "deterministic_flag" in label_text or "math_flag" in label_text:
        return "sprite_error"
    return ""


def _canonical_agentic_classification(row: dict[str, str], check_type: str) -> str:
    classification_values = [
        row.get("final_classification", ""),
        row.get("arbiter_classification", ""),
        row.get("arbiter_final_classification", ""),
        row.get("secondary_review_classification", ""),
        row.get("recommended_classification", ""),
    ]
    for classification in classification_values:
        classification = classification.strip()
        if classification in {
            "confirmed_sprite_error",
            "confirmed_range_plausibility_error",
            "no_error_detected",
            "unsupported_insufficient_evidence",
            "agentic_review_unresolved",
            "excluded_not_in_scope",
        }:
            return classification
    if _agentic_row_confirms_positive(row, check_type):
        if check_type == "sprite_error":
            return "confirmed_sprite_error"
        return "confirmed_range_plausibility_error"
    decision = _first_present_value(
        row,
        [
            "arbiter_decision",
            "secondary_review_decision",
            "triage_decision",
            "recommended_action",
            "arbiter_action",
        ],
    ).lower()
    if decision in {
        "no_action",
        "clean",
        "clean_no_issue",
        "no_error_detected",
        "no_math_error_detected",
        "no_confirmed_math_error",
        "retain_clean_math",
        "retain_clean_result",
        "not_confirmed_clean",
        "not_confirmed_range_plausible",
        "no_confirmed_finding",
        "context_only_clean",
    }:
        return "no_error_detected"
    if decision in {
        "unsupported_insufficient_evidence",
        "agentic_review_unresolved",
        "unresolved",
        "uncertain",
        "insufficient_evidence",
    }:
        return "agentic_review_unresolved" if decision in {"unresolved", "uncertain"} else decision
    return row.get("arbiter_classification", "").strip()


def _agentic_row_confirms_positive(row: dict[str, str], check_type: str) -> bool:
    if row.get("deterministic_status") != "flag" or check_type not in {"sprite_error", "range_plausibility_error"}:
        return False
    positive_values = {
        "confirmed",
        "confirm",
        "confirmed_deterministic_flag",
        "confirmed_deterministic_error",
        "confirmed_deterministic_issue",
        "confirmed_source_supported_math_flag",
        "confirmed_source_supported_deterministic_flag",
        "confirmed_source_supported_deterministic_math_error",
        "confirmed_source_supported_deterministic_math_flag",
        "confirm_deterministic_flag",
        "confirm_source_supported_math_flag",
        "confirmed_math_flag",
        "carry_math_flag",
        "carry_forward_confirmed_error",
        "carry_forward_confirmed_deterministic_error",
        "source_supported_math_flag",
        "advance_confirmed_range_error",
        "advance_confirmed_sprite_error",
        "confirmed_sprite_error",
        "confirmed_range_plausibility_error",
    }
    fields = [
        "final_classification",
        "arbiter_classification",
        "arbiter_final_classification",
        "arbiter_decision",
        "secondary_review_classification",
        "secondary_review_decision",
        "triage_classification",
        "triage_decision",
        "recommended_classification",
        "recommended_action",
        "arbiter_action",
    ]
    return any(row.get(field, "").strip().lower() in positive_values for field in fields)


def _agentic_positive_signature(row: dict[str, str]) -> str:
    if row.get("final_classification") not in {"confirmed_sprite_error", "confirmed_range_plausibility_error"}:
        return ""
    return _agentic_value_signature(row, include_check_type=False)


def _agentic_value_signature(row: dict[str, str], *, include_check_type: bool = False) -> str:
    article_id = _agentic_normalized_article(row.get("article_id", row.get("Article ID", "")))
    mean = _agentic_number(
        _first_present_value(
            row,
            ["mean_reported_text", "reported_mean_text", "reported_mean", "math_mean_text", "mean_text", "mean"],
        )
    )
    sd = _agentic_number(
        _first_present_value(
            row,
            ["sd_reported_text", "reported_sd_text", "reported_sd", "math_sd_text", "sd_text", "sd"],
        )
    )
    n = _agentic_number(row.get("n", ""))
    lower = _agentic_number(_first_present_value(row, ["scale_lower", "lower_bound", "bounds_lower"]))
    upper = _agentic_number(_first_present_value(row, ["scale_upper", "upper_bound", "bounds_upper"]))
    required = [article_id, mean, sd, n, lower, upper]
    if include_check_type:
        required.insert(1, _canonical_agentic_check_type(row))
    if not all(required):
        return ""
    return "|".join(required)


def _agentic_article_candidate_key(row: dict[str, str]) -> str:
    article_id = _agentic_normalized_article(row.get("article_id", row.get("Article ID", "")))
    candidate_id = row.get("candidate_id", "").strip()
    if not article_id or not candidate_id:
        return ""
    return f"{article_id}|{candidate_id}"


def _agentic_normalized_article(value: str) -> str:
    return value.strip().lower().replace("_", "-")


def _agentic_number(value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    try:
        normalized = Decimal(text)
    except InvalidOperation:
        return text.lower()
    return format(normalized.normalize(), "f")


def finalize_publication_lock(
    root: Path,
    run_id: str,
    *,
    require_protocol: bool = True,
) -> Path:
    return finalize_agentic_lock(root, run_id, require_protocol=require_protocol)


PAPER_VERDICT_POSITIVE_CLASSES = {"confirmed_sprite_error", "confirmed_range_plausibility_error"}
PAPER_VERDICT_SOURCE_BLOCK_TERMS = {
    "access_denied",
    "blank_pdf",
    "browser_challenge",
    "cloudflare",
    "failed_extraction",
    "image_only",
    "missing_article_text",
    "missing_source",
    "no_extractable_text",
    "ocr_unavailable",
    "pdf_unreadable",
    "source_blocked",
    "source_unreadable",
    "unreadable_pdf",
}


def build_paper_verdicts(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "agentic_final_lock")
    output_dir = run_root / "paper_verdicts"
    reports_dir = output_dir / "article_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    source_rows = read_csv(run_root / "blind_workspace" / "source_manifest.csv")
    final_rows = read_csv(run_root / "agentic_final_lock" / "locked_manuscript_database.csv")
    approved_rows = read_csv(run_root / "pre_math_qc" / "approved_math_inputs.csv")
    rejected_rows = read_csv(run_root / "pre_math_qc" / "rejected_or_uncertain_inputs.csv")
    unsupported_rows = read_csv(run_root / "simple_evidence" / "unsupported_rows.csv")

    article_ids = _paper_article_ids(source_rows, final_rows, approved_rows, rejected_rows, unsupported_rows)
    source_by_article = {
        _agentic_normalized_article(row.get("article_id", "")): row
        for row in source_rows
        if row.get("article_id", "")
    }
    verdict_rows: list[dict[str, str]] = []
    verdict_json: list[dict[str, Any]] = []
    for article_id in article_ids:
        article_final = [_paper_with_article(row, article_id) for row in final_rows if _paper_article_id(row) == article_id]
        article_approved = [_paper_with_article(row, article_id) for row in approved_rows if _paper_article_id(row) == article_id]
        article_rejected = [_paper_with_article(row, article_id) for row in rejected_rows if _paper_article_id(row) == article_id]
        article_unsupported = [_paper_with_article(row, article_id) for row in unsupported_rows if _paper_article_id(row) == article_id]
        positive_rows = [row for row in article_final if _paper_is_positive(row)]
        source = source_by_article.get(article_id, {})
        report_path = reports_dir / f"{slugify(article_id, fallback='article')}.md"
        if positive_rows:
            verdict = "yes_sprite_error_found"
            has_error = "yes"
            reason = "At least one source-supported row was confirmed by deterministic math as SPRITE/impossible-SD."
        elif _paper_has_source_block(article_final + article_rejected + article_unsupported):
            verdict = "unsupported_source_or_evidence"
            has_error = "unsupported"
            reason = "The source or extracted evidence was not adequate for a fair paper-level YES/NO decision."
        else:
            verdict = "no_in_scope_sprite_error_found"
            has_error = "no"
            reason = _paper_negative_reason(article_final, article_approved, article_rejected, article_unsupported)
        strongest = [_paper_evidence_row(row) for row in positive_rows[:3]]
        compact_summary = _paper_error_summary(strongest[0]) if strongest else ""
        verdict_record = {
            "article_id": article_id,
            "title": source.get("title", ""),
            "journal": source.get("journal", ""),
            "year": source.get("year", ""),
            "verdict": verdict,
            "has_in_scope_sprite_error": has_error,
            "verdict_reason": reason,
            "positive_finding_count": str(len(positive_rows)),
            "reviewed_candidate_count": str(len(article_final) + len(article_rejected)),
            "unsupported_candidate_count": str(len(article_unsupported)),
            "strongest_evidence_location": strongest[0].get("location", "") if strongest else "",
            "strongest_error_summary": compact_summary,
            "strongest_math_message": strongest[0].get("math_message", "") if strongest else "",
            "report_path": str(report_path),
        }
        verdict_rows.append(verdict_record)
        verdict_json.append({**verdict_record, "evidence_rows": strongest})
        report_path.write_text(
            _paper_article_report(verdict_record, strongest, article_final, article_rejected, article_unsupported),
            encoding="utf-8",
        )

    write_csv(output_dir / "paper_verdicts.csv", verdict_rows)
    write_json(output_dir / "paper_verdicts.json", verdict_json)
    counts = _paper_verdict_counts(verdict_rows)
    start_here = [
        "# Paper-Level SPRITE Verdicts",
        "",
        "This folder is the paper-first review surface. Row-level evidence remains available as support.",
        "",
        f"- Run ID: `{run_id}`",
        f"- YES: {counts['yes_sprite_error_found']}",
        f"- NO: {counts['no_in_scope_sprite_error_found']}",
        f"- UNSUPPORTED: {counts['unsupported_source_or_evidence']}",
        "",
        "Verdict labels:",
        "- `yes_sprite_error_found`: at least one in-scope SPRITE/impossible-SD row was deterministically confirmed.",
        "- `no_in_scope_sprite_error_found`: no in-scope SPRITE/impossible-SD error was found.",
        "- `unsupported_source_or_evidence`: source/evidence quality prevents a fair paper-level decision.",
    ]
    (output_dir / "START_HERE.md").write_text("\n".join(start_here) + "\n", encoding="utf-8")
    lock_stage(
        run_root,
        "paper_verdicts",
        output_dir,
        metadata={"role": "paper_verdicts", "article_count": len(verdict_rows), **counts},
    )
    return output_dir


def _paper_article_ids(*row_groups: list[dict[str, str]]) -> list[str]:
    ids: set[str] = set()
    for rows in row_groups:
        for row in rows:
            article_id = _paper_article_id(row)
            if article_id:
                ids.add(article_id)
    return sorted(ids)


def _paper_article_id(row: dict[str, str]) -> str:
    return _agentic_normalized_article(row.get("article_id", row.get("Article ID", "")))


def _paper_with_article(row: dict[str, str], article_id: str) -> dict[str, str]:
    if row.get("article_id"):
        return row
    copy = dict(row)
    copy["article_id"] = article_id
    return copy


def _paper_is_positive(row: dict[str, str]) -> bool:
    classification = row.get("final_classification", row.get("arbiter_classification", "")).strip()
    return classification in PAPER_VERDICT_POSITIVE_CLASSES


def _paper_has_source_block(rows: list[dict[str, str]]) -> bool:
    for row in rows:
        text = " ".join(str(value) for value in row.values()).lower()
        if any(term in text for term in PAPER_VERDICT_SOURCE_BLOCK_TERMS):
            return True
    return False


def _paper_negative_reason(
    final_rows: list[dict[str, str]],
    approved_rows: list[dict[str, str]],
    rejected_rows: list[dict[str, str]],
    unsupported_rows: list[dict[str, str]],
) -> str:
    if final_rows or approved_rows:
        return "Candidate rows were reviewed and deterministic math found no in-scope SPRITE/impossible-SD error."
    text = " ".join(" ".join(str(value).lower() for value in row.values()) for row in rejected_rows + unsupported_rows)
    if any(term in text for term in ["sem", "standard error", "iqr", "interquartile", "confidence interval", " ci "]):
        return "Candidate rows used SEM/IQR/CI or unclear spread rather than confirmed SD."
    if any(term in text for term in ["missing_n", "unclear_n", "sample size", "missing_sample", "missing scale", "bounds", "scale"]):
        return "Candidate rows lacked defensible sample size or bounded-scale evidence."
    if unsupported_rows:
        return "Reviewed candidate rows were unsupported under the evidence rules."
    return "No defensible mean + SD + n + bounded-scale candidate was found."


def _paper_evidence_row(row: dict[str, str]) -> dict[str, str]:
    return {
        "candidate_id": row.get("candidate_id", row.get("row_id", "")),
        "check_type": _canonical_agentic_check_type(row),
        "outcome": _first_present_value(row, ["outcome_name", "outcome", "measure", "construct", "variable"]),
        "arm": _first_present_value(row, ["arm", "group", "condition", "participant_group", "arm_or_group"]),
        "timepoint": _first_present_value(row, ["timepoint", "timepoint_or_group", "level"]),
        "mean": _first_present_value(row, ["mean_reported_text", "reported_mean_text", "math_mean_text", "mean"]),
        "sd": _first_present_value(row, ["sd_reported_text", "reported_sd_text", "math_sd_text", "sd"]),
        "n": row.get("n", ""),
        "scale_lower": _first_present_value(row, ["scale_lower", "lower_bound", "bounds_lower"]),
        "scale_upper": _first_present_value(row, ["scale_upper", "upper_bound", "bounds_upper"]),
        "granularity": row.get("granularity", ""),
        "location": _first_present_value(row, ["provenance", "source_location", "source_locator", "page", "table_id"]),
        "snippet": compact_snippet(row.get("snippet", row.get("evidence_snippet", ""))),
        "math_message": row.get("math_message", ""),
        "deterministic_status": row.get("deterministic_status", ""),
    }


def _paper_error_summary(row: dict[str, str]) -> str:
    return (
        f"{row.get('outcome', 'outcome')} mean={row.get('mean', '')}, SD={row.get('sd', '')}, "
        f"n={row.get('n', '')}, bounds={row.get('scale_lower', '')}-{row.get('scale_upper', '')}, "
        f"check={row.get('check_type', '')}"
    ).strip()


def _paper_article_report(
    verdict: dict[str, str],
    strongest: list[dict[str, str]],
    final_rows: list[dict[str, str]],
    rejected_rows: list[dict[str, str]],
    unsupported_rows: list[dict[str, str]],
) -> str:
    label = {
        "yes_sprite_error_found": "YES: SPRITE/impossible-SD error found",
        "no_in_scope_sprite_error_found": "NO: No in-scope SPRITE/impossible-SD error found",
        "unsupported_source_or_evidence": "UNSUPPORTED: source/evidence not adequate",
    }[verdict["verdict"]]
    lines = [
        f"# {verdict['article_id']}",
        "",
        f"**Verdict:** {label}",
        "",
        f"**Reason:** {verdict['verdict_reason']}",
        "",
    ]
    if strongest:
        lines.extend(["## Strongest Evidence", ""])
        for row in strongest:
            lines.extend(
                [
                    f"- `{row.get('candidate_id', '')}`: {_paper_error_summary(row)}",
                    f"  - Location: {row.get('location', '')}",
                    f"  - Deterministic reason: {row.get('math_message', '')}",
                    f"  - Evidence: {row.get('snippet', '')}",
                ]
            )
        lines.append("")
    lines.extend(
        [
            "## Audit Counts",
            "",
            f"- Final locked rows reviewed: {len(final_rows)}",
            f"- Rejected or uncertain rows reviewed: {len(rejected_rows)}",
            f"- Unsupported rows reviewed: {len(unsupported_rows)}",
        ]
    )
    return "\n".join(lines) + "\n"


def _paper_verdict_counts(rows: list[dict[str, str]]) -> dict[str, str]:
    return {
        "yes_sprite_error_found": str(sum(1 for row in rows if row.get("verdict") == "yes_sprite_error_found")),
        "no_in_scope_sprite_error_found": str(
            sum(1 for row in rows if row.get("verdict") == "no_in_scope_sprite_error_found")
        ),
        "unsupported_source_or_evidence": str(
            sum(1 for row in rows if row.get("verdict") == "unsupported_source_or_evidence")
        ),
    }


def build_research_packet(root: Path, run_id: str) -> Path:
    paths = repo_paths(root)
    run_root = paths["agentic_runs"] / run_id
    require_lock(run_root, "agentic_final_lock")
    paper_verdict_dir = run_root / "paper_verdicts"
    if not (paper_verdict_dir / "paper_verdicts.csv").exists():
        paper_verdict_dir = build_paper_verdicts(root, run_id)
    output_dir = run_root / "research_packet"
    output_dir.mkdir(parents=True, exist_ok=True)
    manuscript_db = run_root / "agentic_final_lock" / "locked_manuscript_database.csv"
    rows = read_csv(manuscript_db)
    verdict_rows = read_csv(paper_verdict_dir / "paper_verdicts.csv")
    verdict_counts = _paper_verdict_counts(verdict_rows)
    summary = [
        "# Research Staff Packet",
        "",
        f"Method framing: {METHOD_FRAMING}",
        "",
        f"- Run ID: `{run_id}`",
        f"- Paper verdicts: YES {verdict_counts['yes_sprite_error_found']}; "
        f"NO {verdict_counts['no_in_scope_sprite_error_found']}; "
        f"UNSUPPORTED {verdict_counts['unsupported_source_or_evidence']}",
        f"- Manuscript database rows: {len(rows)}",
        "- Start with `paper_verdicts/paper_verdicts.csv` and the markdown article reports.",
        "- Deterministic math is the only arithmetic judge.",
        "- Codex roles are evidence readers, input builders, QC reviewers, triagers, secondary reviewers, arbiters, and finalizers.",
        "- Parser extraction is draft scaffolding only; Codex role outputs carry the manuscript-use evidence burden.",
        "- Agentic Final Lock closes the pipeline without an external decision file.",
    ]
    (output_dir / "START_HERE.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    write_csv(
        output_dir / "file_map.csv",
        [
            {"artifact": "paper_verdicts", "path": str(paper_verdict_dir / "paper_verdicts.csv")},
            {"artifact": "paper_verdict_reports", "path": str(paper_verdict_dir / "article_reports")},
            {"artifact": "locked_manuscript_database", "path": str(manuscript_db)},
            {"artifact": "stage_locks", "path": str(run_root / "stage_locks")},
            {"artifact": "prompts", "path": str(run_root / "prompts")},
            {"artifact": "agent_packets", "path": str(run_root / "agent_packets")},
            {"artifact": "agent_outputs", "path": str(run_root / "agent_outputs")},
        ],
    )
    lock_stage(run_root, "research_packet", output_dir, metadata={"role": "research_packet"})
    return output_dir


PUBLIC_RELEASE_SAFE_SUBDIRS = [
    "stage_locks",
    "deterministic_math",
    "post_review_deterministic_math",
    "agentic_final_lock",
    "paper_verdicts",
    "research_packet",
    "known_answer_key_score",
    "known_answer_key_score_post_fix",
    "paper_level_score_post_fix",
    "simple_protocol_validation",
    "protocol_validation",
]


def build_public_release(root: Path, run_id: str, output_dir: Path | None = None) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    if not run_root.exists():
        raise FileNotFoundError(f"Run not found: {run_root}")
    release_dir = output_dir or root / "reports" / "public_release_bundles" / run_id
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_dir.mkdir(parents=True)

    manifest_rows: list[dict[str, str]] = []
    for subdir in PUBLIC_RELEASE_SAFE_SUBDIRS:
        source = run_root / subdir
        if not source.exists():
            continue
        for path in source.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(run_root)
            include, reason = _public_release_file_allowed(path)
            manifest_rows.append(
                {
                    "source_path": str(path),
                    "release_path": str(release_dir / relative) if include else "",
                    "included": "yes" if include else "no",
                    "reason": reason,
                    "sha256": sha256_file(path) if include else "",
                }
            )
            if not include:
                continue
            destination = release_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)

    start_here = [
        "# Public Release Bundle",
        "",
        f"- Run ID: `{run_id}`",
        f"- Method framing: {METHOD_FRAMING}",
        "- PDFs and full copyrighted article text are excluded.",
        "- Included files are derived outputs, hashes, locks, verdicts, deterministic results, and research packet materials.",
        "- Validate with `uv run ahaudit validate-public-release --release-dir <this folder>`.",
    ]
    (release_dir / "START_HERE.md").write_text("\n".join(start_here) + "\n", encoding="utf-8")
    write_csv(release_dir / "public_release_manifest.csv", manifest_rows)
    return release_dir


def _public_release_file_allowed(path: Path) -> tuple[bool, str]:
    if path.suffix.lower() == ".pdf":
        if path.name == "publication_evidence_packet_public_safe.pdf":
            return True, "generated_public_safe_evidence_packet"
        return False, "pdf_excluded"
    if path.suffix.lower() not in {".json", ".csv", ".md", ".txt"}:
        return False, "unsupported_file_type"
    text = path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r"\b(full_text|page_text|raw_text)\b", text):
        return False, "possible_full_text_field_excluded"
    if len(text) > 200000 and "article_evidence_map" in path.name:
        return False, "large_evidence_map_excluded"
    return True, "included"


def validate_public_release(root: Path, release_dir: Path | None = None) -> Path:
    target = release_dir or repo_paths(root)["agentic_runs"]
    report_dir = root / "reports" / "public_release_validation"
    report_dir.mkdir(parents=True, exist_ok=True)
    issues: list[dict[str, str]] = []
    if target.exists():
        for path in target.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() == ".pdf" and path.name != "publication_evidence_packet_public_safe.pdf":
                issues.append({"path": str(path), "issue": "pdf_file_not_allowed"})
                continue
            if path.suffix.lower() in {".json", ".csv", ".md", ".txt"}:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if re.search(r"\b(full_text|page_text|raw_text)\b", text):
                    issues.append({"path": str(path), "issue": "possible_full_text_field"})
                if len(text) > 200000 and "article_evidence_map" in path.name:
                    issues.append({"path": str(path), "issue": "large_evidence_map_review_required"})
    write_csv(report_dir / "public_release_issues.csv", issues)
    write_json(
        report_dir / "public_release_validation.json",
        {"status": "pass" if not issues else "fail", "issue_count": len(issues), "checked_path": str(target)},
    )
    if issues:
        raise ValueError(f"Public release validation failed with {len(issues)} issue(s).")
    return report_dir


def _simple_job_row(run_id: str, article_id: str, role: str, pdf_hash: str) -> dict[str, str]:
    return {
        "run_id": run_id,
        "article_id": article_id,
        "role": role,
        "status": "pending",
        "subagent_id": "",
        "prompt_hash": "",
        "allowed_input_hashes": "",
        "dependency_lock_hashes": "",
        "pdf_hash": pdf_hash,
        "output_hash": "",
        "created_at": utc_now_iso(),
        "updated_at": utc_now_iso(),
        "started_at": "",
        "locked_at": "",
        "retry_count": "0",
        "lock_path": "",
        "output_path": "",
        "last_error": "",
    }


def _simple_job_ledger_path(run_root: Path) -> Path:
    return run_root / "simple_orchestration" / "simple_job_ledger.csv"


def _read_simple_job_ledger(run_root: Path) -> list[dict[str, str]]:
    return read_csv(_simple_job_ledger_path(run_root))


def _write_simple_job_ledger(run_root: Path, rows: list[dict[str, str]]) -> None:
    write_csv(_simple_job_ledger_path(run_root), rows, ARTICLE_JOB_LEDGER_HEADERS)


def _simple_job_lock_stage(role: str, article_id: str) -> str:
    return f"simple_job_{role}_{slugify(article_id, fallback='article')}"


def _simple_job_payload_dir(run_root: Path, role: str, article_id: str) -> Path:
    return run_root / "simple_agent_outputs" / role / article_id / "payload"


def _validate_simple_role(role: str) -> None:
    if role not in SIMPLE_AGENTIC_ROLES:
        raise ValueError(f"Unknown simple role: {role}. Expected one of: {', '.join(SIMPLE_AGENTIC_ROLES)}")


def _simple_agentic_run(run_root: Path) -> bool:
    state = run_root / "blind_workspace" / "state.json"
    if not state.exists():
        return False
    try:
        return read_json(state).get("workflow") == "simple_agentic_v2"
    except Exception:
        return False


def _require_simple_agentic_run(run_root: Path) -> None:
    if not _simple_agentic_run(run_root):
        raise ValueError(f"Run is not a simple_agentic_v2 run: {run_root.name}")


def _require_simple_job_row(run_root: Path, article_id: str, role: str) -> dict[str, str]:
    for row in _read_simple_job_ledger(run_root):
        if row.get("article_id") == article_id and row.get("role") == role:
            return row
    raise ValueError(f"Unknown simple job: {role}/{article_id}")


def _update_simple_job_row(run_root: Path, article_id: str, role: str, updates: dict[str, str]) -> None:
    rows = _read_simple_job_ledger(run_root)
    updated = False
    for row in rows:
        if row.get("article_id") == article_id and row.get("role") == role:
            row.update(updates)
            row["updated_at"] = updates.get("updated_at", utc_now_iso())
            updated = True
            break
    if not updated:
        raise ValueError(f"Unknown simple job: {role}/{article_id}")
    _write_simple_job_ledger(run_root, rows)


def _record_simple_job_failure(run_root: Path, article_id: str, role: str, error: str) -> None:
    job = _require_simple_job_row(run_root, article_id, role)
    retry_count = int(job.get("retry_count") or "0") + 1
    _update_simple_job_row(
        run_root,
        article_id,
        role,
        {
            "status": "blocked" if retry_count >= MAX_AGENT_JOB_RETRIES else "failed",
            "retry_count": str(retry_count),
            "last_error": error,
        },
    )


def _simple_job_payload(action: str, run_id: str, job: dict[str, str], reason: str) -> dict[str, str]:
    return {
        "action": action,
        "run_id": run_id,
        "article_id": job.get("article_id", ""),
        "role": job.get("role", ""),
        "status": job.get("status", ""),
        "subagent_id": job.get("subagent_id", ""),
        "retry_count": job.get("retry_count", "0"),
        "last_error": job.get("last_error", ""),
        "reason": reason,
    }


def _next_simple_action(root: Path, run_root: Path) -> dict[str, str]:
    del root
    rows = _read_simple_job_ledger(run_root)
    if any(row.get("status") == "blocked" for row in rows):
        blocked = next(row for row in rows if row.get("status") == "blocked")
        return _simple_job_payload("hard_blocker", run_root.name, blocked, "retry_limit_reached")
    if any(row.get("status") == "in_progress" for row in rows):
        active = next(row for row in rows if row.get("status") == "in_progress")
        return _simple_job_payload("await_agent_output", run_root.name, active, "job_already_in_progress")
    evidence_jobs = [row for row in rows if row.get("role") == "evidence_extraction"]
    review_jobs = [row for row in rows if row.get("role") == "result_review"]
    if (
        evidence_jobs
        and all(row.get("status") == "locked" for row in evidence_jobs)
        and not (run_root / "stage_locks" / "deterministic_math.lock.json").exists()
    ):
        return {
            "action": "run_simple_deterministic_math",
            "run_id": run_root.name,
            "command": f"uv run ahaudit run-simple-deterministic-math --run-id {run_root.name}",
        }
    if review_jobs and all(row.get("status") == "locked" for row in review_jobs):
        if not (run_root / "stage_locks" / "simple_agentic_protocol_validation.lock.json").exists():
            return {
                "action": "validate_simple_agentic_run",
                "run_id": run_root.name,
                "command": f"uv run ahaudit validate-simple-agentic-run --run-id {run_root.name}",
            }
        if not (run_root / "stage_locks" / "agentic_final_lock.lock.json").exists():
            return {
                "action": "finalize_simple_agentic_lock",
                "run_id": run_root.name,
                "command": f"uv run ahaudit finalize-simple-agentic-lock --run-id {run_root.name}",
            }
    return {"action": "complete", "run_id": run_root.name, "status": "complete"}


def _write_simple_job_prompt(root: Path, run_root: Path, article_id: str, role: str) -> Path:
    _validate_simple_role(role)
    output_dir = run_root / "simple_orchestration" / "job_prompts" / role / article_id
    output_dir.mkdir(parents=True, exist_ok=True)
    contract_path = output_dir / "DETERMINISTIC_ENGINE_CONTRACT.md"
    _write_deterministic_engine_contract(output_dir)
    allowed_inputs = _simple_allowed_inputs(root, run_root, article_id, role)
    allowed_inputs.append(
        {
            "input_type": "deterministic_engine_contract",
            "path": str(contract_path),
            "sha256": sha256_file(contract_path),
        }
    )
    input_lines = [f"- {item['input_type']}: `{item['path']}` sha256={item['sha256']}" for item in allowed_inputs]
    required = SIMPLE_ROLE_OUTPUT_FILES[role]
    if role == "evidence_extraction":
        role_text = (
            "Read the full PDF. Extract every plausible mean/SD/n/bounded-scale row and every unsupported "
            "near-miss. Do not decide final SPRITE validity. Include all tables checked and enough provenance "
            "for deterministic math and later missed-candidate review. Use the known-scale registry as an "
            "explicit external backup for named instruments only when the manuscript names the same scale and "
            "does not state conflicting bounds."
        )
    else:
        role_text = (
            "Review deterministic positives and negatives for this article. Confirm positives unless a specific "
            "evidence defect is present. Also inspect clean/negative output for missed mean/SD/n/bounds rows. "
            "If a row has mean, SD, n, provenance, and a named known-scale registry match, send it for fresh "
            "deterministic math instead of keeping it unsupported solely because the PDF omits full bounds."
        )
    prompt = "\n".join(
        [
            f"# Simple Agentic Job: {role} / {article_id}",
            "",
            f"Run ID: `{run_root.name}`",
            f"Article ID: `{article_id}`",
            f"Role: `{role}`",
            f"Method framing: {METHOD_FRAMING}",
            "",
            "## North Star",
            "",
            SIMPLE_AGENTIC_NORTH_STAR,
            "",
            "This is not a general paper review. Ignore non-SPRITE statistical issues unless they also contain a defensible mean + SD + n + bounded-scale row.",
            "",
            "## Role Task",
            "",
            role_text,
            "",
            "Use only the allowed inputs below. Do not open answer keys, scoring folders, prior challenge notes, or downstream conclusions.",
            "Deterministic code is the only arithmetic judge; agents extract and review evidence.",
            "A deterministic positive may be rejected only with one of these evidence_defect values: "
            + ", ".join(sorted(SPECIFIC_EVIDENCE_DEFECTS))
            + ".",
            "Nearby clean rows do not suppress a separate printed math-positive row.",
            "Unknown exact granularity must not block strict range-plausibility when mean, SD, n, SD label, and bounds are supported.",
            "",
            "## Deterministic Engine Contract",
            "",
            DETERMINISTIC_ENGINE_CONTRACT,
            "",
            "## Allowed Inputs",
            "",
            *input_lines,
            "",
            "## Required Output Files",
            "",
            *[f"- `{item}`" for item in required],
            "",
            "## Attestation",
            "",
            "`agent_attestation.json` must include role, article_ids, allowed_inputs_used, forbidden_inputs_not_used=true, forbidden_inputs_used=[], prompt_hash, output_hash, timestamp, and fresh_context=true.",
        ]
    ) + "\n"
    prompt_path = output_dir / "PROMPT.md"
    prompt_path.write_text(prompt, encoding="utf-8")
    write_json(
        output_dir / "job_contract.json",
        {
            "run_id": run_root.name,
            "article_id": article_id,
            "role": role,
            "prompt_hash": sha256_file(prompt_path),
            "required_outputs": required,
            "allowed_inputs": allowed_inputs,
            "deterministic_engine_contract": {
                "path": str(contract_path),
                "sha256": sha256_file(contract_path),
            },
        },
    )
    return prompt_path


def _simple_allowed_inputs(root: Path, run_root: Path, article_id: str, role: str) -> list[dict[str, str]]:
    if role == "evidence_extraction":
        article = _article_manifest_row(root, article_id)
        pdf_path = Path(article.get("managed_pdf_path", ""))
        return [
            {
                "input_type": "source_pdf",
                "path": str(pdf_path),
                "sha256": sha256_file(pdf_path) if pdf_path.exists() else "",
            }
        ]
    paths = [
        ("simple_evidence", run_root / "simple_evidence"),
        ("deterministic_math", run_root / "deterministic_math"),
        ("pre_math_qc", run_root / "pre_math_qc"),
    ]
    return [
        {
            "input_type": input_type,
            "path": str(path),
            "sha256": directory_digest(path) if path.exists() else "",
        }
        for input_type, path in paths
    ]


def _simple_output_issues(run_root: Path, article_id: str, role: str, payload_dir: Path) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for required in SIMPLE_ROLE_OUTPUT_FILES[role]:
        if not (payload_dir / required).exists():
            issues.append({"role": role, "scope": article_id, "issue": f"missing_required_output:{required}"})
    attestations = _read_agent_attestations(payload_dir)
    if not attestations:
        issues.append({"role": role, "scope": article_id, "issue": "missing_agent_attestation"})
        return issues
    job = _require_simple_job_row(run_root, article_id, role)
    for _, attestation in attestations:
        if attestation.get("role") != role:
            issues.append({"role": role, "scope": article_id, "issue": "attestation_role_mismatch"})
        if _attested_article_ids(attestation) != {article_id}:
            issues.append({"role": role, "scope": article_id, "issue": "attestation_article_scope_mismatch"})
        if not _truthy(attestation.get("fresh_context")):
            issues.append({"role": role, "scope": article_id, "issue": "fresh_context_not_attested"})
        if not _truthy(attestation.get("forbidden_inputs_not_used")):
            issues.append({"role": role, "scope": article_id, "issue": "forbidden_inputs_not_used_not_attested"})
        if not _empty_forbidden_inputs(attestation.get("forbidden_inputs_used")):
            issues.append({"role": role, "scope": article_id, "issue": "forbidden_inputs_used_not_empty"})
        if job.get("prompt_hash") and _attestation_prompt_hash(attestation) != job.get("prompt_hash"):
            issues.append({"role": role, "scope": article_id, "issue": "prompt_hash_mismatch"})
    issues.extend(_forbidden_artifact_issues(payload_dir, role, "simple_agent_output_payload"))
    return issues


def _ensure_simple_review_jobs(run_root: Path) -> None:
    rows = _read_simple_job_ledger(run_root)
    existing = {(row.get("article_id", ""), row.get("role", "")) for row in rows}
    additions: list[dict[str, str]] = []
    for row in rows:
        if row.get("role") != "evidence_extraction":
            continue
        key = (row["article_id"], "result_review")
        if key not in existing:
            additions.append(_simple_job_row(run_root.name, row["article_id"], "result_review", row.get("pdf_hash", "")))
    if additions:
        _write_simple_job_ledger(run_root, [*rows, *additions])


def _run_deterministic_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    result_rows: list[dict[str, str]] = []
    for source_row in rows:
        for row in _deterministic_input_rows(source_row):
            mean_text = _reported_numeric_text(row, "mean")
            sd_text = _reported_numeric_text(row, "sd")
            try:
                result = run_statistical_check(
                    mean=mean_text,
                    sd=sd_text,
                    n=row["n"],
                    lower_bound=row["scale_lower"],
                    upper_bound=row["scale_upper"],
                    granularity=row.get("granularity") or "1",
                )
                status = result.status
                check_type = result.check_type
                method = result.method
                message = result.message
                max_sd = result.max_sd
            except ValueError as exc:
                status = "invalid_input"
                check_type = "unsupported_sprite_context"
                method = "input_validation"
                message = str(exc)
                max_sd = ""
            result_rows.append(
                {
                    **row,
                    "math_mean_text": mean_text,
                    "math_sd_text": sd_text,
                    "deterministic_status": status,
                    "check_type": check_type,
                    "method": method,
                    "math_message": message,
                    "max_sd": max_sd,
                }
            )
    return result_rows


def _simple_math_input_approval(row: dict[str, str]) -> tuple[str, str]:
    if row.get("input_status") and row.get("input_status") not in {"ready_for_qc", "ready_for_math", "supported"}:
        return "rejected", row.get("input_qc_reason", "input_not_ready")
    if _continuous_granularity_label(row.get("granularity", "")) and _continuous_observed_range_out_of_scope(row):
        return "rejected", "continuous_observed_range_not_bounded_scale_or_count"
    for field in ["mean", "sd", "n", "scale_lower", "scale_upper"]:
        try:
            _parse_floatish(row.get(field, ""))
        except ValueError:
            return "rejected", f"nonnumeric_{field}"
    if not _granularity_supported(row.get("granularity", "")):
        return "rejected", "invalid_granularity"
    if _parse_floatish(row["scale_upper"]) <= _parse_floatish(row["scale_lower"]):
        return "rejected", "invalid_scale_bounds"
    if not _valid_sample_size(row.get("n", "")):
        return "rejected", "invalid_sample_size_n"
    if _granularity_is_numeric(row.get("granularity", "")) and _parse_floatish(row["granularity"]) <= 0:
        return "rejected", "invalid_granularity"
    if not _spread_label_is_sd(row.get("spread_label", "")):
        return "rejected", "spread_not_confirmed_as_sd"
    if not row.get("snippet") or not row.get("provenance"):
        return "rejected", "missing_required_provenance"
    return "approved", "approved_for_deterministic_math"


def _simple_review_index(run_root: Path) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for job in _read_simple_job_ledger(run_root):
        if job.get("role") != "result_review" or job.get("status") != "locked":
            continue
        for row in read_csv(_simple_job_payload_dir(run_root, "result_review", job["article_id"]) / "review_results.csv"):
            key = _agentic_article_candidate_key(row)
            if key:
                index[key] = row
    return index


def _simple_post_review_deterministic_rows(run_root: Path) -> list[dict[str, str]]:
    missed_inputs: list[dict[str, str]] = []
    rejected_inputs: list[dict[str, str]] = []
    revisions: list[dict[str, str]] = []
    for job in _read_simple_job_ledger(run_root):
        if job.get("status") != "locked":
            continue
        if job.get("role") == "result_review":
            path = _simple_job_payload_dir(run_root, "result_review", job["article_id"]) / "missed_candidate_review.csv"
            for row in read_csv(path):
                if _simple_review_promotes_fresh_math(row):
                    _collect_simple_post_review_input(row, "missed_candidate_review", missed_inputs, rejected_inputs, revisions)
            unsupported_path = _simple_job_payload_dir(run_root, "result_review", job["article_id"]) / "unsupported_review.csv"
            for row in read_csv(unsupported_path):
                if _simple_known_scale_unsupported_promotes_fresh_math(row):
                    _collect_simple_post_review_input(
                        {
                            **row,
                            "review_classification": "known_scale_registry_fresh_math",
                            "input_qc_reason": "known_scale_registry_policy_reopened_missing_bounds_row",
                        },
                        "unsupported_review_known_scale_registry",
                        missed_inputs,
                        rejected_inputs,
                        revisions,
                    )
        elif job.get("role") == "evidence_extraction":
            unsupported_path = _simple_job_payload_dir(run_root, "evidence_extraction", job["article_id"]) / "unsupported_rows.csv"
            for row in read_csv(unsupported_path):
                if _simple_known_scale_unsupported_promotes_fresh_math(row):
                    _collect_simple_post_review_input(
                        {
                            **row,
                            "review_classification": "known_scale_registry_fresh_math",
                            "input_qc_reason": "known_scale_registry_policy_reopened_missing_bounds_row",
                        },
                        "unsupported_rows_known_scale_registry",
                        missed_inputs,
                        rejected_inputs,
                        revisions,
                    )
    post_dir = run_root / "post_review_deterministic_math"
    if missed_inputs or rejected_inputs or revisions:
        post_dir.mkdir(parents=True, exist_ok=True)
        write_csv(post_dir / "approved_math_inputs.csv", missed_inputs)
        write_csv(post_dir / "rejected_or_uncertain_inputs.csv", rejected_inputs)
        write_csv(post_dir / "revision_log.csv", revisions)
    return _run_deterministic_rows(missed_inputs)


def _collect_simple_post_review_input(
    row: dict[str, str],
    source: str,
    approved_rows: list[dict[str, str]],
    rejected_rows: list[dict[str, str]],
    revisions: list[dict[str, str]],
) -> None:
    normalized, normalization_revisions = _normalize_pre_math_row(row)
    revisions.extend(normalization_revisions)
    approval, reason = _simple_math_input_approval(normalized)
    output_row = {
        **normalized,
        "pre_math_qc_status": "approved" if approval == "approved" else "rejected",
        "pre_math_qc_reason": reason,
        "post_review_source": source,
    }
    if approval == "approved":
        approved_rows.append(output_row)
    else:
        rejected_rows.append(output_row)


def _simple_review_promotes_fresh_math(row: dict[str, str]) -> bool:
    decision_text = " ".join(
        [
            row.get("review_classification", ""),
            row.get("review_decision", ""),
            row.get("missed_candidate_decision", ""),
            row.get("recommended_action", ""),
            row.get("result_review_decision", ""),
            row.get("reason_for_fresh_math", ""),
            row.get("fresh_math_request_reason", ""),
            row.get("needed_bound_source", ""),
            row.get("source_reason", ""),
            row.get("review_note", ""),
        ]
    ).strip().lower()
    promoted_markers = {
        "missed_defensible_candidate",
        "add_candidate",
        "missed_candidate",
        "fresh_deterministic_math",
        "fresh_math",
        "promote_to_math",
        "promoted_to_math",
        "requires_fresh_deterministic_math",
    }
    return any(marker in decision_text for marker in promoted_markers)


def _simple_known_scale_unsupported_promotes_fresh_math(row: dict[str, str]) -> bool:
    reason_text = " ".join(
        [
            row.get("unsupported_reason", ""),
            row.get("support_reason", ""),
            row.get("input_qc_reason", ""),
            row.get("review_note", ""),
            row.get("notes", ""),
        ]
    ).lower().replace("_", " ")
    if "missing" not in reason_text or not re.search(r"\b(?:scale|bound|bounds|granularity)\b", reason_text):
        return False
    if any(term in reason_text for term in ["out_of_scope", "out of scope", "non_scale", "non-scale", "conflict"]):
        return False
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("outcome", ""),
            row.get("instrument", ""),
            row.get("scale_or_measure", ""),
            row.get("construct", ""),
            row.get("measure", ""),
            row.get("snippet", ""),
            row.get("provenance", ""),
            row.get("review_note", ""),
            row.get("notes", ""),
        ]
    )
    if not _known_scale_from_line(text):
        return False
    return (
        _defensible_field_value(_reported_numeric_text(row, "mean"))
        and _defensible_field_value(_reported_numeric_text(row, "sd"))
        and _defensible_field_value(row.get("n", ""))
        and _defensible_field_value(row.get("snippet", ""))
    )


def _simple_final_classification(row: dict[str, str]) -> str:
    if row.get("deterministic_status") != "flag":
        if row.get("deterministic_status") == "invalid_input":
            return "unsupported_insufficient_evidence"
        return "no_error_detected"
    defect = row.get("evidence_defect", "").strip().lower()
    review_classification = row.get("review_classification", "").strip().lower()
    if defect:
        return "unsupported_insufficient_evidence" if defect in SPECIFIC_EVIDENCE_DEFECTS else "agentic_review_unresolved"
    if review_classification in {"reject_positive", "rejected_positive", "unsupported", "agentic_review_unresolved"}:
        return "agentic_review_unresolved"
    check_type = _canonical_agentic_check_type(row)
    if check_type == "sprite_error":
        return "confirmed_sprite_error"
    if check_type == "range_plausibility_error":
        return "confirmed_range_plausibility_error"
    return "agentic_review_unresolved"


def _simple_protocol_issues(run_root: Path) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    rows = _read_simple_job_ledger(run_root)
    if not rows:
        return [{"role": "simple_orchestration", "scope": "simple_job_ledger", "issue": "missing_simple_job_ledger"}]
    for row in rows:
        if row.get("status") != "locked":
            issues.append({"role": row.get("role", ""), "scope": row.get("article_id", ""), "issue": f"simple_job_not_locked:{row.get('status', '')}"})
            continue
        payload = _simple_job_payload_dir(run_root, row["role"], row["article_id"])
        issues.extend(_simple_output_issues(run_root, row["article_id"], row["role"], payload))
    for stage in ["simple_evidence", "pre_math_qc", "deterministic_math"]:
        if not (run_root / "stage_locks" / f"{stage}.lock.json").exists():
            issues.append({"role": "simple_orchestration", "scope": stage, "issue": "missing_stage_lock"})
    return issues


def _write_simple_runbook(path: Path, run_id: str) -> None:
    path.write_text(
        "\n".join(
            [
                f"# Simple Agentic Run: {run_id}",
                "",
                "This workflow intentionally replaces the older six-role loop for calibration speed and accuracy.",
                "",
                "1. Claim each `evidence_extraction` job.",
                "2. Spawn one fresh-context Codex agent per PDF.",
                "3. Import and lock the evidence output.",
                "4. Run deterministic math after all evidence outputs are locked.",
                "5. Claim each `result_review` job.",
                "6. Review positives, negatives, unsupported rows, and missed candidates.",
                "7. Validate and finalize the simple agentic lock.",
                "",
                "Do not open answer keys or scoring folders until final lock exists.",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def _validate_role(role: str) -> None:
    if role not in ROLE_PROMPTS:
        raise ValueError(f"Unknown Codex role: {role}. Expected one of: {', '.join(sorted(ROLE_PROMPTS))}")


def _ensure_no_pdf_payload(path: Path) -> None:
    candidates = [path] if path.is_file() else list(path.rglob("*"))
    pdfs = [item for item in candidates if item.is_file() and item.suffix.lower() == ".pdf"]
    if pdfs:
        raise ValueError("Imported agent outputs must not include PDFs; use paths and hashes instead.")


def _validate_agent_output_payload(root: Path, run_id: str, role: str, input_path: Path) -> None:
    missing = []
    for required in ROLE_OUTPUT_FILES[role]:
        required_path = input_path / required.rstrip("/") if input_path.is_dir() else input_path.parent / required.rstrip("/")
        if not required_path.exists():
            missing.append(required)
    if missing:
        raise ValueError(f"Imported {role} output is incomplete; missing: {', '.join(missing)}")
    issues = _payload_contract_issues(root, repo_paths(root)["agentic_runs"] / run_id, role, input_path)
    if issues:
        details = "; ".join(issue["issue"] for issue in issues[:5])
        raise ValueError(f"Imported {role} output failed agentic protocol checks: {details}")


def _payload_contract_issues(
    root: Path,
    run_root: Path,
    role: str,
    payload_dir: Path,
    *,
    expected_article_id: str | None = None,
    require_all_articles: bool = True,
    expected_dependency_lock_hashes: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if not payload_dir.is_dir():
        return [{"role": role, "scope": "agent_output", "issue": "agent_output_must_be_directory"}]
    attestations = _read_agent_attestations(payload_dir)
    if not attestations:
        issues.append({"role": role, "scope": "agent_output", "issue": "missing_agent_attestation"})
        return issues
    ready_article_ids = _ready_article_ids(root)
    expected_pdf_hashes = _expected_pdf_hashes(root)
    expected_dependency_lock_hashes = expected_dependency_lock_hashes or {}
    covered_article_ids: set[str] = set()
    for attestation_path, attestation in attestations:
        scope = str(attestation_path.relative_to(payload_dir))
        attested_role = str(attestation.get("role", ""))
        if attested_role != role:
            issues.append({"role": role, "scope": scope, "issue": f"attestation_role_mismatch:{attested_role}"})
        if not _truthy(attestation.get("fresh_context")):
            issues.append({"role": role, "scope": scope, "issue": "fresh_context_not_attested"})
        if not _empty_forbidden_inputs(attestation.get("forbidden_inputs_used")):
            issues.append({"role": role, "scope": scope, "issue": "forbidden_inputs_used_not_empty"})
        if not _truthy(attestation.get("forbidden_inputs_not_used")):
            issues.append({"role": role, "scope": scope, "issue": "forbidden_inputs_not_used_not_attested"})
        for required_field in ["allowed_inputs_used", "prompt_hash", "output_hash", "timestamp"]:
            if not attestation.get(required_field):
                issues.append({"role": role, "scope": scope, "issue": f"attestation_missing_{required_field}"})
        article_ids = _attested_article_ids(attestation)
        if not article_ids:
            issues.append({"role": role, "scope": scope, "issue": "attestation_missing_article_ids"})
        if expected_article_id and article_ids != {expected_article_id}:
            issues.append({"role": role, "scope": scope, "issue": f"attestation_article_scope_mismatch:{';'.join(sorted(article_ids))}"})
        covered_article_ids.update(article_ids)
        for article_id, attested_hash in _attested_pdf_hashes(attestation).items():
            expected_hash = expected_pdf_hashes.get(article_id, "")
            if expected_hash and attested_hash and expected_hash != attested_hash:
                issues.append({"role": role, "scope": scope, "issue": f"pdf_hash_mismatch:{article_id}"})
        attested_dependency_hashes = _attested_dependency_lock_hashes(attestation)
        for dependency_name, expected_hash in expected_dependency_lock_hashes.items():
            observed_hash = attested_dependency_hashes.get(dependency_name, "")
            if not observed_hash:
                issues.append({"role": role, "scope": scope, "issue": f"dependency_lock_hash_missing:{dependency_name}"})
            elif observed_hash != expected_hash:
                issues.append({"role": role, "scope": scope, "issue": f"dependency_lock_hash_mismatch:{dependency_name}"})
    if require_all_articles and ready_article_ids and not ready_article_ids.issubset(covered_article_ids):
        missing_articles = sorted(ready_article_ids - covered_article_ids)
        issues.append(
            {
                "role": role,
                "scope": "article_coverage",
                "issue": f"attestation_missing_articles:{';'.join(missing_articles[:25])}",
            }
        )
    issues.extend(_forbidden_artifact_issues(payload_dir, role, "agent_output_payload"))
    issues.extend(_parser_marker_issues(payload_dir, role, "agent_output_payload"))
    return issues


def _agentic_protocol_issues(root: Path, run_root: Path) -> list[dict[str, str]]:
    if _strict_agentic_run(run_root):
        return _strict_agentic_protocol_issues(root, run_root)
    issues: list[dict[str, str]] = []
    if not (repo_paths(root)["corpus"] / "article_manifest.csv").exists():
        issues.append({"role": "corpus_manager", "scope": "corpus", "issue": "missing_article_manifest"})
    ready_article_ids = _ready_article_ids(root)
    if not ready_article_ids:
        issues.append({"role": "corpus_manager", "scope": "corpus", "issue": "no_ready_articles"})
    for role in AGENTIC_ROLES:
        agent_output_dir = run_root / "agent_outputs" / role
        payload_dir = agent_output_dir / "payload"
        if not agent_output_dir.exists():
            issues.append({"role": role, "scope": "agent_output", "issue": "missing_imported_agent_output"})
            continue
        if not (agent_output_dir / "agent_output_manifest.json").exists():
            issues.append({"role": role, "scope": "agent_output", "issue": "missing_agent_output_manifest"})
        if not (run_root / "stage_locks" / f"agent_output_{role}.lock.json").exists():
            issues.append({"role": role, "scope": "agent_output", "issue": "missing_agent_output_lock"})
        if not payload_dir.exists():
            issues.append({"role": role, "scope": "agent_output", "issue": "missing_agent_output_payload"})
            continue
        for required in ROLE_OUTPUT_FILES[role]:
            if not (payload_dir / required.rstrip("/")).exists():
                issues.append({"role": role, "scope": "agent_output", "issue": f"missing_required_output:{required}"})
        issues.extend(_payload_contract_issues(root, run_root, role, payload_dir))
        stage = ROLE_STAGE_MAP[role]
        stage_dir = run_root / stage
        stage_lock = run_root / "stage_locks" / f"{stage}.lock.json"
        if not stage_lock.exists():
            issues.append({"role": role, "scope": stage, "issue": "missing_stage_lock"})
            continue
        try:
            lock_payload = read_json(stage_lock)
        except Exception as exc:
            issues.append({"role": role, "scope": stage, "issue": f"unreadable_stage_lock:{exc}"})
            continue
        if lock_payload.get("metadata", {}).get("source") != "imported_codex_agent_output":
            issues.append({"role": role, "scope": stage, "issue": "stage_not_locked_from_imported_codex_agent_output"})
        if not stage_dir.exists():
            issues.append({"role": role, "scope": stage, "issue": "missing_stage_output_dir"})
            continue
        issues.extend(_forbidden_artifact_issues(stage_dir, role, stage))
        issues.extend(_parser_marker_issues(stage_dir, role, stage))
    if not (run_root / "stage_locks" / "deterministic_math.lock.json").exists():
        issues.append({"role": "deterministic_math_engine", "scope": "deterministic_math", "issue": "missing_stage_lock"})
    return issues


def _ready_article_ids(root: Path) -> set[str]:
    return {
        row.get("article_id", "")
        for row in read_csv(repo_paths(root)["corpus"] / "article_manifest.csv")
        if row.get("status") == "ready" and row.get("article_id")
    }


def _expected_pdf_hashes(root: Path) -> dict[str, str]:
    return {
        row.get("article_id", ""): row.get("sha256", "")
        for row in read_csv(repo_paths(root)["corpus"] / "pdf_hash_manifest.csv")
        if row.get("article_id") and row.get("sha256")
    }


def _read_agent_attestations(payload_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    attestations: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(payload_dir.rglob(AGENT_ATTESTATION_FILE)):
        try:
            payload = read_json(path)
        except Exception:
            payload = {}
        attestations.append((path, payload if isinstance(payload, dict) else {}))
    return attestations


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower().rstrip(".")
        return normalized in {
            "true",
            "yes",
            "1",
            "attested",
            "none used",
            "not used",
            "no forbidden inputs used",
            "no disallowed inputs used",
            "no disallowed role inputs were used",
        }
    return bool(value)


def _empty_forbidden_inputs(value: Any) -> bool:
    if value in (None, "", False):
        return True
    if isinstance(value, list | tuple | set):
        return len(value) == 0
    if isinstance(value, str):
        return value.strip().lower() in {"", "none", "[]", "no", "false"}
    return False


def _attested_article_ids(attestation: dict[str, Any]) -> set[str]:
    value = attestation.get("article_ids", attestation.get("article_id", ""))
    if isinstance(value, str):
        return {item.strip() for item in re.split(r"[,;\s]+", value) if item.strip()}
    if isinstance(value, list | tuple | set):
        return {str(item).strip() for item in value if str(item).strip()}
    return set()


def _attested_pdf_hashes(attestation: dict[str, Any]) -> dict[str, str]:
    value = attestation.get("pdf_hashes", attestation.get("input_pdf_hashes", {}))
    if isinstance(value, dict):
        hashes: dict[str, str] = {}
        for article_id, pdf_hash in value.items():
            if isinstance(pdf_hash, dict):
                observed_hash = str(pdf_hash.get("sha256", pdf_hash.get("pdf_hash", "")))
            else:
                observed_hash = str(pdf_hash)
            if str(article_id) and observed_hash:
                hashes[str(article_id)] = observed_hash
        return hashes
    rows = value if isinstance(value, list | tuple) else []
    row_hashes: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        article_id = str(row.get("article_id", ""))
        pdf_hash = str(row.get("sha256", row.get("pdf_hash", "")))
        if article_id and pdf_hash:
            row_hashes[article_id] = pdf_hash
    return row_hashes


def _attested_dependency_lock_hashes(attestation: dict[str, Any]) -> dict[str, str]:
    value = attestation.get("dependency_lock_hashes", {})
    if isinstance(value, dict):
        return {str(name): str(lock_hash) for name, lock_hash in value.items() if str(name) and str(lock_hash)}
    rows = value if isinstance(value, list | tuple) else []
    hashes: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name", row.get("dependency", "")))
        lock_hash = str(row.get("sha256", row.get("lock_hash", "")))
        if name and lock_hash:
            hashes[name] = lock_hash
    return hashes


def _forbidden_artifact_issues(root_dir: Path, role: str, scope: str) -> list[dict[str, str]]:
    patterns = [
        "answer_key",
        "answer-key",
        "known_answer_key_score",
        "scoring_summary",
        "true_positives",
        "missed_findings",
    ]
    issues: list[dict[str, str]] = []
    for path in sorted(item for item in root_dir.rglob("*") if item.is_file()):
        rel = str(path.relative_to(root_dir))
        rel_lower = rel.lower()
        for pattern in patterns:
            if pattern in rel_lower:
                issues.append({"role": role, "scope": scope, "issue": f"forbidden_artifact_path:{rel}"})
                break
    return issues


def _parser_marker_issues(root_dir: Path, role: str, scope: str) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for path in sorted(item for item in root_dir.rglob("*") if item.is_file() and item.suffix.lower() in {".csv", ".json", ".md", ".txt"}):
        if path.name == AGENT_ATTESTATION_FILE:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for marker in PARSER_DRAFT_MARKERS:
            if marker in text:
                issues.append(
                    {
                        "role": role,
                        "scope": scope,
                        "issue": f"parser_draft_marker:{path.relative_to(root_dir)}:{marker}",
                    }
                )
                break
    return issues


def _mark_protocol_invalid(run_root: Path, reason: str) -> Path:
    output_dir = run_root / "protocol_invalid"
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        output_dir / "protocol_invalid.json",
        {
            "status": "protocol_invalid",
            "reason": reason,
            "recorded_at": utc_now_iso(),
            "manuscript_readiness_allowed": False,
            "scoring_allowed": False,
            "agentic_final_lock_allowed": False,
        },
    )
    (output_dir / "PROTOCOL_INVALID.md").write_text(
        "\n".join(
            [
                "# Protocol Invalid",
                "",
                reason,
                "",
                "This run cannot be used for readiness, scoring, or Agentic Final Lock claims.",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return output_dir


def _strict_agentic_run(run_root: Path) -> bool:
    state_path = run_root / "blind_workspace" / "state.json"
    orchestration_path = run_root / "orchestration" / "agent_job_ledger.csv"
    if orchestration_path.exists():
        return True
    if not state_path.exists():
        return False
    try:
        state = read_json(state_path)
    except Exception:
        return False
    return bool(state.get("strict_agentic"))


def _require_strict_agentic_run(run_root: Path) -> None:
    if not _strict_agentic_run(run_root):
        raise ValueError("This command requires a strict prepared agentic run. Run prepare-agentic-run first.")


def _job_ledger_path(run_root: Path) -> Path:
    return run_root / "orchestration" / "agent_job_ledger.csv"


@contextmanager
def _job_ledger_lock(run_root: Path) -> Any:
    lock_path = run_root / "orchestration" / "agent_job_ledger.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd: int | None = None
    deadline = time.monotonic() + 30
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"pid={os.getpid()} acquired_at={utc_now_iso()}\n".encode())
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > LEDGER_LOCK_STALE_SECONDS:
                    lock_path.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out waiting for orchestration ledger lock: {lock_path}") from None
            time.sleep(0.1)
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)
        with suppress(FileNotFoundError):
            lock_path.unlink()


def _read_job_ledger(run_root: Path) -> list[dict[str, str]]:
    return read_csv(_job_ledger_path(run_root))


def _write_job_ledger(run_root: Path, rows: list[dict[str, str]]) -> None:
    write_csv(_job_ledger_path(run_root), rows, ARTICLE_JOB_LEDGER_HEADERS)


def _require_job_row(run_root: Path, article_id: str, role: str) -> dict[str, str]:
    for row in _read_job_ledger(run_root):
        if row.get("article_id") == article_id and row.get("role") == role:
            return row
    raise ValueError(f"Unknown agent job: {role}/{article_id}")


def _update_job_row(run_root: Path, article_id: str, role: str, updates: dict[str, str]) -> None:
    rows = _read_job_ledger(run_root)
    updated = False
    for row in rows:
        if row.get("article_id") == article_id and row.get("role") == role:
            row.update(updates)
            row["updated_at"] = updates.get("updated_at", utc_now_iso())
            updated = True
            break
    if not updated:
        raise ValueError(f"Unknown agent job: {role}/{article_id}")
    _write_job_ledger(run_root, rows)


def _record_job_failure(run_root: Path, article_id: str, role: str, error: str) -> None:
    job = _require_job_row(run_root, article_id, role)
    retry_count = int(job.get("retry_count") or "0") + 1
    status = "blocked" if retry_count >= MAX_AGENT_JOB_RETRIES else "failed"
    _update_job_row(
        run_root,
        article_id,
        role,
        {
            "status": status,
            "retry_count": str(retry_count),
            "last_error": compact_snippet(error, 500),
            "updated_at": utc_now_iso(),
        },
    )


def _job_lock_stage(role: str, article_id: str) -> str:
    return f"agent_job_{role}_{slugify(article_id, fallback='article')}"


def _job_prompt_lock_stage(role: str, article_id: str) -> str:
    return f"agent_job_prompt_{role}_{slugify(article_id, fallback='article')}"


def _agent_job_output_dir(run_root: Path, role: str, article_id: str) -> Path:
    return run_root / "agent_outputs" / role / article_id


def _agent_job_payload_dir(run_root: Path, role: str, article_id: str) -> Path:
    return _agent_job_output_dir(run_root, role, article_id) / "payload"


def _article_role_dependencies(role: str) -> list[str]:
    return {
        "full_paper_reader": [],
        "statistical_input_builder": ["full_paper_reader"],
        "pre_math_qc": ["statistical_input_builder"],
        "math_triage": ["pre_math_qc"],
        "secondary_agentic_review": ["math_triage"],
        "arbiter": [
            "full_paper_reader",
            "statistical_input_builder",
            "pre_math_qc",
            "math_triage",
            "secondary_agentic_review",
        ],
    }[role]


def _ensure_job_dependencies_locked(root: Path, run_root: Path, article_id: str, role: str) -> None:
    for dependency_role in _article_role_dependencies(role):
        dependency = _require_job_row(run_root, article_id, dependency_role)
        if dependency.get("status") != "locked":
            raise ValueError(f"Dependency job is not locked for {role}/{article_id}: {dependency_role}")
    if role in {"math_triage", "secondary_agentic_review", "arbiter"}:
        require_lock(run_root, "deterministic_math")
    if role == "secondary_agentic_review":
        require_lock(run_root, "math_triage")
    if role == "arbiter":
        for dependency_stage in [
            "reader_pass",
            "input_builder_pass",
            "pre_math_qc",
            "math_triage",
            "secondary_agentic_review",
        ]:
            require_lock(run_root, dependency_stage)
    elif role in {"statistical_input_builder", "pre_math_qc"}:
        previous_stage = ROLE_STAGE_MAP[_article_role_dependencies(role)[0]]
        require_lock(run_root, previous_stage)


def _job_dependency_lock_hashes(root: Path, run_root: Path, article_id: str, role: str) -> dict[str, str]:
    del root
    hashes: dict[str, str] = {}
    for dependency_role in _article_role_dependencies(role):
        lock_path = run_root / "stage_locks" / f"{_job_lock_stage(dependency_role, article_id)}.lock.json"
        if lock_path.exists():
            hashes[f"agent_job:{dependency_role}:{article_id}"] = sha256_file(lock_path)
    if role in {"math_triage", "secondary_agentic_review", "arbiter"}:
        math_lock = run_root / "stage_locks" / "deterministic_math.lock.json"
        if math_lock.exists():
            hashes["stage:deterministic_math"] = sha256_file(math_lock)
    if role == "secondary_agentic_review":
        triage_lock = run_root / "stage_locks" / "math_triage.lock.json"
        if triage_lock.exists():
            hashes["stage:math_triage"] = sha256_file(triage_lock)
    if role == "arbiter":
        for dependency_stage in [
            "reader_pass",
            "input_builder_pass",
            "pre_math_qc",
            "math_triage",
            "secondary_agentic_review",
        ]:
            lock_path = run_root / "stage_locks" / f"{dependency_stage}.lock.json"
            if lock_path.exists():
                hashes[f"stage:{dependency_stage}"] = sha256_file(lock_path)
    elif role in {"statistical_input_builder", "pre_math_qc"}:
        previous_stage = ROLE_STAGE_MAP[_article_role_dependencies(role)[0]]
        lock_path = run_root / "stage_locks" / f"{previous_stage}.lock.json"
        if lock_path.exists():
            hashes[f"stage:{previous_stage}"] = sha256_file(lock_path)
    return hashes


def _job_allowed_inputs(root: Path, run_root: Path, article_id: str, role: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    packet_dir = run_root / "agent_packets" / role
    for input_type, path in [
        ("role_output_contract", packet_dir / "output_contract.json"),
        ("deterministic_engine_contract", packet_dir / "DETERMINISTIC_ENGINE_CONTRACT.md"),
        ("known_scale_registry", packet_dir / "KNOWN_SCALE_REGISTRY.csv"),
        ("role_calibration_lessons", packet_dir / "CALIBRATION_LESSONS.md"),
    ]:
        if path.exists():
            rows.append(
                {
                    "input_type": input_type,
                    "role": role,
                    "article_id": article_id,
                    "path": str(path),
                    "sha256": sha256_file(path),
                    "allowed_use": "role rules, output schema, calibration lessons, and permitted registry context",
                }
            )
    article = _article_manifest_row(root, article_id)
    pdf_path = Path(article.get("managed_pdf_path", ""))
    if role == "full_paper_reader" and pdf_path.exists():
        rows.append(
            {
                "input_type": "source_pdf",
                "role": role,
                "article_id": article_id,
                "path": str(pdf_path),
                "sha256": sha256_file(pdf_path),
                "allowed_use": "read PDF only; do not copy full text into public artifacts",
            }
        )
    for dependency_role in _article_role_dependencies(role):
        payload_dir = _agent_job_payload_dir(run_root, dependency_role, article_id)
        lock_path = run_root / "stage_locks" / f"{_job_lock_stage(dependency_role, article_id)}.lock.json"
        rows.append(
            {
                "input_type": "locked_agent_job_payload",
                "role": role,
                "article_id": article_id,
                "path": str(payload_dir),
                "sha256": directory_digest(payload_dir) if payload_dir.exists() else "",
                "allowed_use": f"locked prior {dependency_role} output for this article",
            }
        )
        rows.append(
            {
                "input_type": "locked_agent_job_lock",
                "role": role,
                "article_id": article_id,
                "path": str(lock_path),
                "sha256": sha256_file(lock_path) if lock_path.exists() else "",
                "allowed_use": "dependency lock verification",
            }
        )
    if role in {"math_triage", "secondary_agentic_review", "arbiter"}:
        math_dir = run_root / "deterministic_math"
        math_lock = run_root / "stage_locks" / "deterministic_math.lock.json"
        rows.append(
            {
                "input_type": "deterministic_math_output",
                "role": role,
                "article_id": article_id,
                "path": str(math_dir),
                "sha256": directory_digest(math_dir) if math_dir.exists() else "",
                "allowed_use": "deterministic arithmetic results only",
            }
        )
    if role == "secondary_agentic_review":
        triage_dir = run_root / "math_triage"
        triage_lock = run_root / "stage_locks" / "math_triage.lock.json"
        rows.append(
            {
                "input_type": "math_triage_output",
                "role": role,
                "article_id": article_id,
                "path": str(triage_dir),
                "sha256": directory_digest(triage_dir) if triage_dir.exists() else "",
                "allowed_use": "locked math triage output for second-pass uncertainty review",
            }
        )
        rows.append(
            {
                "input_type": "math_triage_lock",
                "role": role,
                "article_id": article_id,
                "path": str(triage_lock),
                "sha256": sha256_file(triage_lock) if triage_lock.exists() else "",
                "allowed_use": "math triage lock verification",
            }
        )
        rows.append(
            {
                "input_type": "deterministic_math_lock",
                "role": role,
                "article_id": article_id,
                "path": str(math_lock),
                "sha256": sha256_file(math_lock) if math_lock.exists() else "",
                "allowed_use": "deterministic math lock verification",
            }
        )
    return rows


def _article_manifest_row(root: Path, article_id: str) -> dict[str, str]:
    for row in read_csv(repo_paths(root)["corpus"] / "article_manifest.csv"):
        if row.get("article_id") == article_id:
            return row
    raise ValueError(f"Unknown article_id: {article_id}")


def _agent_job_prompt_text(
    run_id: str,
    article_id: str,
    role: str,
    allowed_inputs: list[dict[str, str]],
    dependency_hashes: dict[str, str],
) -> str:
    input_lines = [f"- {row['input_type']}: `{row['path']}` sha256={row['sha256']}" for row in allowed_inputs]
    dependency_lines = [f"- `{name}`: `{value}`" for name, value in sorted(dependency_hashes.items())] or ["- none"]
    role_rule_lines = [f"- {rule}" for rule in ROLE_SPECIFIC_CALIBRATION_RULES.get(role, [])] or ["- Follow the role output contract."]
    return "\n".join(
        [
            f"# Fresh-Context Agent Job: {role} / {article_id}",
            "",
            f"Run ID: `{run_id}`",
            f"Article ID: `{article_id}`",
            f"Role: `{role}`",
            "",
            f"Method framing: {METHOD_FRAMING}",
            "",
            "Use only the allowed inputs below. Do not open answer keys, scoring folders, old challenge notes, or downstream conclusions.",
            "Use the allowed role contract, deterministic engine contract, calibration lessons, and known-scale registry when present; they are part of this role's blind packet.",
            "Produce only the required role outputs and an `agent_attestation.json`.",
            "Do not calculate or decide SPRITE validity unless this role is deterministic math; deterministic code is the only arithmetic judge.",
            "If evidence is weak, mark it unsupported_insufficient_evidence or agentic_review_unresolved; never guess.",
            "Do not include forbidden downstream/key/scoring vocabulary in role outputs except where the attestation schema explicitly requires it.",
            "",
            "## Deterministic Engine Contract",
            "",
            DETERMINISTIC_ENGINE_CONTRACT,
            "",
            "## Allowed Inputs",
            "",
            *input_lines,
            "",
            "## Role-Specific Calibration Rules",
            "",
            *role_rule_lines,
            "",
            "## Dependency Lock Hashes To Attest",
            "",
            *dependency_lines,
            "",
            "## Required Output Files",
            "",
            *[f"- `{item}`" for item in ROLE_OUTPUT_FILES[role]],
            "",
            "## Attestation Requirements",
            "",
            "`agent_attestation.json` must include role, article_ids, allowed_inputs_used, forbidden_inputs_not_used, forbidden_inputs_used, prompt_hash, output_hash, pdf_hashes when a PDF was used, dependency_lock_hashes, model/settings if available, timestamp, and fresh_context=true.",
            "Use a plain string SHA-256 value for `prompt_hash`; do not wrap it in an object.",
            "Use JSON boolean `true` for `forbidden_inputs_not_used`, JSON array `[]` for `forbidden_inputs_used`, and JSON boolean `true` for `fresh_context`; do not write prose for those fields.",
        ]
    ) + "\n"


def _job_validation_issues(root: Path, run_root: Path, article_id: str, role: str, payload_dir: Path) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if not payload_dir.exists():
        return [{"role": role, "scope": article_id, "issue": "missing_agent_job_payload"}]
    for required in ROLE_OUTPUT_FILES[role]:
        if not (payload_dir / required.rstrip("/")).exists():
            issues.append({"role": role, "scope": article_id, "issue": f"missing_required_output:{required}"})
    expected_dependencies = _job_dependency_lock_hashes(root, run_root, article_id, role)
    issues.extend(
        _payload_contract_issues(
            root,
            run_root,
            role,
            payload_dir,
            expected_article_id=article_id,
            require_all_articles=False,
            expected_dependency_lock_hashes=expected_dependencies,
        )
    )
    job = _require_job_row(run_root, article_id, role)
    prompt_hash = job.get("prompt_hash", "")
    for _, attestation in _read_agent_attestations(payload_dir):
        if prompt_hash and _attestation_prompt_hash(attestation) != prompt_hash:
            issues.append({"role": role, "scope": article_id, "issue": "prompt_hash_mismatch"})
    return issues


def _attestation_prompt_hash(attestation: dict[str, Any]) -> str:
    value = attestation.get("prompt_hash", "")
    if isinstance(value, dict):
        value = value.get("sha256") or value.get("value") or ""
    text = str(value).strip()
    if text.lower().startswith("sha256:"):
        return text.split(":", 1)[1].strip()
    return text


def _strict_agentic_protocol_issues(root: Path, run_root: Path) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    rows = _read_job_ledger(run_root)
    ready_articles = _ready_article_ids(root)
    if not rows:
        issues.append({"role": "orchestration", "scope": "agent_job_ledger", "issue": "missing_agent_job_ledger"})
        return issues
    for article_id in sorted(ready_articles):
        for role in ARTICLE_JOB_ROLES:
            matches = [row for row in rows if row.get("article_id") == article_id and row.get("role") == role]
            if not matches:
                issues.append({"role": role, "scope": article_id, "issue": "missing_article_role_job"})
                continue
            row = matches[0]
            if row.get("status") != "locked":
                issues.append({"role": role, "scope": article_id, "issue": f"article_role_job_not_locked:{row.get('status', '')}"})
                continue
            lock_path = Path(row.get("lock_path", ""))
            payload_dir = _agent_job_payload_dir(run_root, role, article_id)
            if not lock_path.exists():
                issues.append({"role": role, "scope": article_id, "issue": "missing_article_role_job_lock"})
            if not payload_dir.exists():
                issues.append({"role": role, "scope": article_id, "issue": "missing_article_role_payload"})
                continue
            issues.extend(_job_validation_issues(root, run_root, article_id, role, payload_dir))
    for role in ARTICLE_JOB_ROLES:
        stage = ROLE_STAGE_MAP[role]
        stage_lock = run_root / "stage_locks" / f"{stage}.lock.json"
        if not stage_lock.exists():
            issues.append({"role": role, "scope": stage, "issue": "missing_stage_lock"})
            continue
        lock_payload = read_json(stage_lock)
        if lock_payload.get("metadata", {}).get("source") != "article_level_codex_agent_outputs":
            issues.append({"role": role, "scope": stage, "issue": "stage_not_locked_from_article_level_codex_outputs"})
        stage_dir = run_root / stage
        issues.extend(_forbidden_artifact_issues(stage_dir, role, stage))
        issues.extend(_parser_marker_issues(stage_dir, role, stage))
    if not (run_root / "stage_locks" / "deterministic_math.lock.json").exists():
        issues.append({"role": "deterministic_math_engine", "scope": "deterministic_math", "issue": "missing_stage_lock"})
    return issues


def _next_agent_job_payload(root: Path, run_root: Path) -> dict[str, Any]:
    rows = _read_job_ledger(run_root)
    if not rows:
        return {"action": "prepare_agentic_run", "reason": "missing_agent_job_ledger"}
    blocked = _first_job_with_status(rows, "blocked")
    if blocked:
        return _job_payload("hard_blocker", run_root.name, blocked, reason="retry_limit_reached")
    in_progress = _first_job_with_status(rows, "in_progress")
    if in_progress:
        return _job_payload(
            "await_agent_output",
            run_root.name,
            in_progress,
            reason="job_already_in_progress",
        )
    for role in ARTICLE_JOB_ROLES:
        stage = ROLE_STAGE_MAP[role]
        role_rows = [row for row in rows if row.get("role") == role]
        if role == "math_triage" and not (run_root / "stage_locks" / "deterministic_math.lock.json").exists():
            if _all_role_jobs_locked(rows, "pre_math_qc") and (run_root / "stage_locks" / "pre_math_qc.lock.json").exists():
                return {"action": "run_deterministic_math", "run_id": run_root.name, "command": f"uv run ahaudit run-deterministic-math --run-id {run_root.name}"}
            return {"action": "wait", "reason": "pre_math_qc_not_ready_for_deterministic_math"}
        for row in role_rows:
            if (
                row.get("status") in {"pending", "prompt_built", "failed"}
                and int(row.get("retry_count") or "0") < MAX_AGENT_JOB_RETRIES
                and _job_dependencies_ready(run_root, row.get("article_id", ""), role)
            ):
                return {
                    "action": "agent_job",
                    "run_id": run_root.name,
                    "article_id": row.get("article_id", ""),
                    "role": role,
                    "status": row.get("status", ""),
                    "build_prompt_command": f"uv run ahaudit build-agent-job-prompt --run-id {run_root.name} --role {role} --article-id {row.get('article_id', '')}",
                    "claim_command": f"uv run ahaudit claim-next-agent-job --run-id {run_root.name}",
                }
        if role_rows and all(row.get("status") == "locked" for row in role_rows):
            stage_lock = run_root / "stage_locks" / f"{stage}.lock.json"
            if not stage_lock.exists():
                return {
                    "action": "advance_agent_stage",
                    "run_id": run_root.name,
                    "role": role,
                    "command": f"uv run ahaudit advance-agent-stage --run-id {run_root.name} --role {role}",
                }
    return {
        "action": "validate_agentic_protocol",
        "run_id": run_root.name,
        "command": f"uv run ahaudit validate-agentic-protocol --run-id {run_root.name}",
    }


def _claim_next_agent_job_payload(root: Path, run_root: Path) -> dict[str, Any]:
    payload = _next_agent_job_payload(root, run_root)
    if payload.get("action") != "agent_job":
        return payload
    article_id = payload["article_id"]
    role = payload["role"]
    job = _require_job_row(run_root, article_id, role)
    if int(job.get("retry_count") or "0") >= MAX_AGENT_JOB_RETRIES:
        return _job_payload("hard_blocker", run_root.name, job, reason="retry_limit_reached")
    _update_job_row(
        run_root,
        article_id,
        role,
        {
            "status": "in_progress",
            "subagent_id": "",
            "started_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
        },
    )
    if not job.get("prompt_hash"):
        prompt_dir = build_agent_job_prompt(root, run_root.name, role, article_id)
        job = _require_job_row(run_root, article_id, role)
        prompt_path = prompt_dir / "PROMPT.md"
    else:
        prompt_path = (
            run_root / "orchestration" / "agent_job_prompts" / role / article_id / "PROMPT.md"
        )
    return {
        **_job_payload("agent_job_claimed", run_root.name, job, reason="ready_for_fresh_context_subagent"),
        "prompt_path": str(prompt_path),
        "prompt_text": prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else "",
        "record_spawn_command": (
            f"uv run ahaudit record-agent-spawn --run-id {run_root.name} --role {role} "
            f"--article-id {article_id} --subagent-id <subagent_id>"
        ),
        "import_command": (
            f"uv run ahaudit import-agent-job-output --run-id {run_root.name} --role {role} "
            f"--article-id {article_id} --input-path <agent_output_dir> --subagent-id <subagent_id>"
        ),
    }


def _first_job_with_status(rows: list[dict[str, str]], status: str) -> dict[str, str] | None:
    for role in ARTICLE_JOB_ROLES:
        for row in rows:
            if row.get("role") == role and row.get("status") == status:
                return row
    return None


def _job_payload(action: str, run_id: str, job: dict[str, str], *, reason: str) -> dict[str, Any]:
    return {
        "action": action,
        "run_id": run_id,
        "article_id": job.get("article_id", ""),
        "role": job.get("role", ""),
        "status": job.get("status", ""),
        "subagent_id": job.get("subagent_id", ""),
        "retry_count": job.get("retry_count", "0"),
        "last_error": job.get("last_error", ""),
        "reason": reason,
    }


def _job_dependencies_ready(run_root: Path, article_id: str, role: str) -> bool:
    for dependency_role in _article_role_dependencies(role):
        try:
            dependency = _require_job_row(run_root, article_id, dependency_role)
        except ValueError:
            return False
        if dependency.get("status") != "locked":
            return False
    return not (
        role in {"math_triage", "secondary_agentic_review", "arbiter"}
        and not (run_root / "stage_locks" / "deterministic_math.lock.json").exists()
    )


def _all_role_jobs_locked(rows: list[dict[str, str]], role: str) -> bool:
    role_rows = [row for row in rows if row.get("role") == role]
    return bool(role_rows) and all(row.get("status") == "locked" for row in role_rows)


def _merge_article_job_payloads(run_root: Path, role: str, output_dir: Path) -> None:
    rows = [row for row in _read_job_ledger(run_root) if row.get("role") == role]
    combined_csvs: dict[str, list[dict[str, str]]] = {name: [] for name in _role_csv_outputs(role)}
    combined_json_rows: list[Any] = []
    for row in rows:
        article_id = row["article_id"]
        payload_dir = _agent_job_payload_dir(run_root, role, article_id)
        article_output_dir = output_dir / article_id
        shutil.copytree(payload_dir, article_output_dir)
        for csv_name in combined_csvs:
            combined_csvs[csv_name].extend(read_csv(payload_dir / csv_name))
        if role == "statistical_input_builder":
            try:
                payload = read_json(payload_dir / "candidate_input.json")
                if isinstance(payload, list):
                    combined_json_rows.extend(payload)
                else:
                    combined_json_rows.append(payload)
            except Exception:
                pass
    for csv_name, csv_rows in combined_csvs.items():
        write_csv(output_dir / csv_name, csv_rows)
    if role == "statistical_input_builder":
        write_json(output_dir / "candidate_input.json", combined_json_rows)
        packets_dir = output_dir / "candidate_packets"
        packets_dir.mkdir(parents=True, exist_ok=True)
        for row in rows:
            article_id = row["article_id"]
            source_packets = _agent_job_payload_dir(run_root, role, article_id) / "candidate_packets"
            if source_packets.exists():
                target = packets_dir / article_id
                shutil.copytree(source_packets, target)
    if role == "full_paper_reader":
        write_json(
            output_dir / "article_evidence_map.json",
            {"articles": [row["article_id"] for row in rows], "source": "article_level_codex_agent_outputs"},
        )


def _role_csv_outputs(role: str) -> list[str]:
    return [item for item in ROLE_OUTPUT_FILES[role] if item.endswith(".csv")]


def _imported_payload_dir(run_root: Path, role: str) -> Path | None:
    payload_dir = run_root / "agent_outputs" / role / "payload"
    return payload_dir if payload_dir.exists() else None


def _use_imported_role_output(run_root: Path, role: str, output_dir: Path, stage: str) -> bool:
    if _strict_agentic_run(run_root):
        return False
    payload_dir = _imported_payload_dir(run_root, role)
    if payload_dir is None:
        return False
    missing = []
    for required in ROLE_OUTPUT_FILES[role]:
        required_path = payload_dir / required.rstrip("/")
        if not required_path.exists():
            missing.append(required)
    if missing:
        raise ValueError(f"Imported {role} output is incomplete; missing: {', '.join(missing)}")
    for item in payload_dir.iterdir():
        target = output_dir / item.name
        if item.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)
    lock_stage(
        run_root,
        stage,
        output_dir,
        metadata={"role": role, "source": "imported_codex_agent_output"},
    )
    return True


def _raise_if_strict_stage_fallback(run_root: Path, role: str) -> None:
    if _strict_agentic_run(run_root):
        raise ValueError(
            f"Strict agentic run requires locked article-level Codex output for {role}; "
            "use build-agent-job-prompt, import-agent-job-output, and advance-agent-stage."
        )


def _agent_source_manifest(root: Path, run_root: Path, role: str) -> list[dict[str, str]]:
    paths = repo_paths(root)
    rows: list[dict[str, str]] = []
    if role == "full_paper_reader":
        hashes = {row.get("article_id", ""): row for row in read_csv(paths["corpus"] / "pdf_hash_manifest.csv")}
        for article in read_csv(paths["corpus"] / "article_manifest.csv"):
            if article.get("status") != "ready":
                continue
            hash_row = hashes.get(article.get("article_id", ""), {})
            rows.append(
                {
                    "role": role,
                    "artifact_type": "source_pdf_pointer",
                    "article_id": article.get("article_id", ""),
                    "path": article.get("managed_pdf_path", ""),
                    "sha256": hash_row.get("sha256", ""),
                    "allowed_use": "read locally for agent review; do not copy into public release",
                }
            )
        return rows

    for dependency in ROLE_DEPENDENCIES[role]:
        lock_path = run_root / "stage_locks" / f"{dependency}.lock.json"
        output_dir = run_root / dependency
        rows.append(
            {
                "role": role,
                "artifact_type": "locked_prior_stage",
                "article_id": "",
                "path": str(output_dir),
                "sha256": sha256_file(lock_path) if lock_path.exists() else "",
                "allowed_use": "role input; later-stage conclusions excluded unless this role explicitly requires them",
            }
        )
    return rows


def _role_qc_checklist(role: str) -> list[dict[str, str]]:
    gates = {
        "full_paper_reader": [
            "every_table_checked",
            "supplement_references_checked",
            "scale_bounds_supported_or_unknown",
            "sd_label_support_recorded",
            "no_unsupported_assumptions",
        ],
        "statistical_input_builder": [
            "mean_numeric",
            "sd_numeric",
            "n_numeric_and_correctly_bound",
            "scale_bounds_defensible",
            "competing_bounds_reviewed",
            "granularity_source_documented",
            "continuous_observed_range_scope_checked",
            "count_like_rows_marked_discrete_when_supported",
            "sd_not_se_ci_iqr_sem",
            "provenance_for_every_required_field",
        ],
        "pre_math_qc": [
            "candidate_compared_to_pdf_evidence",
            "wrong_n_checked",
            "wrong_scale_checked",
            "wrong_sd_label_checked",
            "continuous_observed_range_scope_checked",
            "count_like_discrete_granularity_checked",
            "duplicates_checked",
            "uncertainty_escalated",
        ],
        "math_triage": [
            "every_positive_reviewed",
            "wrong_input_possibility_checked",
            "scale_binding_checked",
            "n_binding_checked",
            "continuous_observed_range_positive_scope_checked",
            "uncertain_positive_sent_to_secondary_review",
        ],
        "secondary_agentic_review": [
            "uncertain_positive_rechecked",
            "deterministic_support_verified",
            "evidence_support_verified",
            "unresolved_cases_not_forced_positive",
            "unsupported_cases_marked_unsupported",
        ],
        "arbiter": [
            "all_disagreements_logged",
            "positives_have_deterministic_support",
            "positives_have_evidence_support",
            "uncertain_cases_remain_agentic_review_unresolved_or_unsupported",
            "no_llm_only_statistical_finding",
        ],
    }
    return [{"role": role, "qc_gate": gate, "status": "pending_agent_review"} for gate in gates[role]]


def _write_role_output_templates(output_dir: Path, role: str) -> None:
    (output_dir / "START_HERE.md").write_text(
        "\n".join(
            [
                f"# Codex Role Packet: {role.replace('_', ' ').title()}",
                "",
                f"Method framing: {METHOD_FRAMING}",
                "",
                "Use the prompt and source manifest in this folder to create the required role output.",
                "The parser may provide draft scaffolding, but the role output is the reviewed evidence artifact.",
                "Do not calculate or decide SPRITE validity unless this is the deterministic math stage.",
                "Mark weak evidence as unsupported_insufficient_evidence or agentic_review_unresolved.",
                "Read `BLIND_REVIEW_GUARDRAIL.md`, `DETERMINISTIC_ENGINE_CONTRACT.md`, and `CALIBRATION_LESSONS.md` before producing outputs.",
                "Use `KNOWN_SCALE_REGISTRY.csv` only under its documented use rules.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    if role == "full_paper_reader":
        write_csv(output_dir / "candidate_outcome_inventory_template.csv", [], CANDIDATE_HEADERS)
        write_csv(
            output_dir / "table_inventory_template.csv",
            [],
            ["article_id", "table_id", "page", "title_or_caption", "checked", "notes"],
        )
        write_csv(
            output_dir / "scale_inventory_template.csv",
            [],
            ["article_id", "scale_id", "page", "scale_label", "lower_bound", "upper_bound", "granularity", "provenance"],
        )
    elif role == "statistical_input_builder":
        write_csv(
            output_dir / "candidate_input_template.csv",
            [],
            [*CANDIDATE_HEADERS, *BINDING_EVIDENCE_FIELDS, "input_status", "input_qc_reason"],
        )
    elif role == "pre_math_qc":
        write_csv(
            output_dir / "pre_math_qc_template.csv",
            [],
            [
                *CANDIDATE_HEADERS,
                *BINDING_EVIDENCE_FIELDS,
                "input_status",
                "input_qc_reason",
                "pre_math_qc_status",
                "pre_math_qc_reason",
            ],
        )
    elif role == "math_triage":
        write_csv(
            output_dir / "triage_results_template.csv",
            [],
            [
                *CANDIDATE_HEADERS,
                "deterministic_status",
                "check_type",
                "triage_classification",
                "recommended_next_action",
                "triage_reviewer",
            ],
        )
    elif role == "secondary_agentic_review":
        write_csv(
            output_dir / "secondary_review_results_template.csv",
            [],
            [
                *CANDIDATE_HEADERS,
                "deterministic_status",
                "check_type",
                "triage_classification",
                "secondary_review_classification",
                "secondary_review_reason",
            ],
        )
    elif role == "arbiter":
        write_csv(
            output_dir / "arbiter_results_template.csv",
            [],
            [
                *CANDIDATE_HEADERS,
                "deterministic_status",
                "check_type",
                "triage_classification",
                "arbiter_classification",
                "arbiter_reason",
            ],
        )


def _write_agentic_runbook(path: Path, run_id: str, batch_size: int) -> None:
    lines = [
        f"# Agentic Run: {run_id}",
        "",
        f"Method framing: {METHOD_FRAMING}",
        "",
        "This is a blind Codex-agent execution workspace. It contains PDFs, metadata, prompts, role contracts, and state files only.",
        "",
        "## Non-Negotiable Protocol",
        "",
        "1. Do not open answer keys, scoring folders, prior root-cause notes, or downstream outputs before the relevant role lock.",
        "2. Use a fresh-context Codex pass for each PDF and each role.",
        "3. Use `ahaudit next-agent-job --run-id "
        f"{run_id}` to decide the next required action.",
        "4. For `agent_job` actions, run `ahaudit claim-next-agent-job`; it builds/locks the job prompt and marks exactly one job `in_progress`.",
        "5. Spawn one fresh-context Codex subagent with `fork_context=false` using the claimed prompt text/path.",
        "6. Immediately record the returned subagent ID with `ahaudit record-agent-spawn`.",
        "7. Import the reviewed output with `ahaudit import-agent-job-output`; import fails unless the job was claimed and the subagent ID matches.",
        "8. For `advance_agent_stage` actions, run `ahaudit advance-agent-stage` for the listed role.",
        "9. For `run_deterministic_math`, run the deterministic math command exactly once after Pre-Math QC is advanced.",
        "10. Every imported article-role output must include `agent_attestation.json`.",
        "11. Parser/scaffold output is navigation help only; it cannot become final evidence without Codex review and import.",
        "12. If a job fails import validation three times, stop as a hard blocker; do not skip it.",
        "13. Run `ahaudit validate-agentic-protocol --run-id "
        f"{run_id}` before deterministic scoring, Agentic Final Lock, or readiness claims.",
        "",
        "## Loop Command Skeleton",
        "",
        "```bash",
        f"uv run ahaudit next-agent-job --run-id {run_id}",
        f"uv run ahaudit claim-next-agent-job --run-id {run_id}",
        "# Spawn a fresh-context Codex subagent with the claimed prompt; do not fork prior answer-key context.",
        f"uv run ahaudit record-agent-spawn --run-id {run_id} --role <role> --article-id <article_id> --subagent-id <subagent_id>",
        f"uv run ahaudit import-agent-job-output --run-id {run_id} --role <role> --article-id <article_id> --input-path <agent_output_dir> --subagent-id <subagent_id>",
        f"uv run ahaudit advance-agent-stage --run-id {run_id} --role <role>",
        f"uv run ahaudit run-deterministic-math --run-id {run_id}",
        f"uv run ahaudit orchestration-status --run-id {run_id}",
        f"uv run ahaudit validate-agentic-protocol --run-id {run_id}",
        "```",
        "",
        "## Exact Driver Goal",
        "",
        "```text",
        f"/goal Operate the strict Agentic Hormone Audit orchestration loop for `{run_id}` in the current repo.",
        "",
        "Objective: complete every required `article_id x Codex role` job using the strict fresh-context agent protocol, then validate the protocol and build Agentic Final Lock. Do not use parser-only shortcuts.",
        "",
        "Loop:",
        f"1. Run `uv run ahaudit next-agent-job --run-id {run_id}`.",
        f"2. If action is `agent_job`, run `uv run ahaudit claim-next-agent-job --run-id {run_id}`.",
        "3. Spawn exactly one fresh-context Codex subagent with `fork_context=false` using the claimed prompt text/path.",
        "4. Require the subagent to write the exact required role output files plus `agent_attestation.json`.",
        f"5. Run `uv run ahaudit record-agent-spawn --run-id {run_id} --role <role> --article-id <article_id> --subagent-id <subagent_id>`.",
        f"6. Run `uv run ahaudit import-agent-job-output --run-id {run_id} --role <role> --article-id <article_id> --input-path <agent_output_dir> --subagent-id <subagent_id>`.",
        "7. If action is `advance_agent_stage`, run exactly the command returned by `next-agent-job`.",
        "8. If action is `run_deterministic_math`, run exactly the command returned by `next-agent-job`.",
        "9. If action is `validate_agentic_protocol`, run exactly the command returned by `next-agent-job`.",
        f"10. After protocol validation passes, run `uv run ahaudit finalize-agentic-lock --run-id {run_id}`.",
        f"11. Run `uv run ahaudit build-research-packet --run-id {run_id}`.",
        "12. Run `uv run ahaudit validate-public-release`.",
        f"13. Run `uv run ahaudit orchestration-status --run-id {run_id}` and report the final status.",
        "",
        "Required behavior: never open answer keys, scoring folders, old challenge notes, prior root-cause notes, or downstream conclusions before the relevant lock. Never substitute parser/scaffold outputs for Codex role outputs. Never merge article jobs into aggregate-only outputs. Never skip a failed, blocked, or incomplete job.",
        "",
        "Stop only if `next-agent-job` returns a hard blocker, an import fails three times for the same job, protocol validation fails, a command errors in a way that requires code repair or missing source files, or the run appears contaminated by answer-key or scoring exposure.",
        "```",
        "",
        "## Proof Ladder Before 136 Papers",
        "",
        "1. Mechanical fake-output dry run.",
        "2. Three real non-final PDFs through true fresh-context subagents.",
        "3. Ten real non-final PDFs through the same harness.",
        "4. Only then run the 136-paper corpus.",
        "",
        "## Required Role Order",
        "",
        "- full_paper_reader",
        "- statistical_input_builder",
        "- pre_math_qc",
        "- deterministic_math_engine",
        "- math_triage",
        "- secondary_agentic_review",
        "- arbiter",
        "- agentic_final_lock",
        "",
        f"Batch size: {batch_size}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_batch_prompt(path: Path, run_id: str, batch_number: int, rows: list[dict[str, str]]) -> None:
    article_lines = [
        f"- `{row['article_id']}`: `{row['blind_pdf_path']}` sha256={row['sha256']}" for row in rows
    ]
    lines = [
        f"# Fresh-Context Agent Batch {batch_number:03d}",
        "",
        f"Run ID: `{run_id}`",
        "",
        "Use only the listed PDFs, the source manifest, role prompts, role contracts, and locked prior-stage outputs allowed for the current role.",
        "Do not use answer keys, score outputs, prior root-cause folders, or old challenge notes.",
        "",
        "## Articles",
        "",
        *article_lines,
        "",
        "## Required Attestation",
        "",
        "Each role output must include `agent_attestation.json` with:",
        "",
        "- role",
        "- article_ids",
        "- allowed_inputs_used",
        "- forbidden_inputs_not_used",
        "- forbidden_inputs_used",
        "- prompt_hash",
        "- output_hash",
        "- model/settings if available",
        "- timestamp",
        "- fresh_context",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _with_draft_candidate_fields(row: dict[str, str]) -> dict[str, str]:
    return {
        **row,
        "evidence_support": row.get("evidence_support") or "draft_parser_scaffold",
        "source_role": row.get("source_role") or "draft_parser_scaffold",
        "agent_review_status": row.get("agent_review_status") or "needs_codex_full_paper_reader_review",
        "agent_output_id": row.get("agent_output_id") or "",
        "agent_notes": row.get("agent_notes") or "Auto-extracted draft for Codex role review; not final evidence.",
    }


def _manifest_by_filename(path: Path | None) -> dict[str, dict[str, str]]:
    rows = read_csv(path) if path else []
    mapping: dict[str, dict[str, str]] = {}
    for row in rows:
        filename = row.get("source_filename") or row.get("filename") or row.get("pdf_filename") or row.get("file")
        if filename:
            mapping[filename] = row
    return mapping


def _metadata_present(metadata: dict[str, str]) -> tuple[bool, list[str]]:
    required = ["title", "journal", "year", "eligibility_status", "in_scope"]
    missing = [field for field in required if not metadata.get(field)]
    return not missing, missing


def _pdf_readable(path: Path) -> tuple[bool, str]:
    try:
        with pdfplumber.open(path) as pdf:
            return bool(pdf.pages), ""
    except Exception as exc:
        return False, f"pdf_not_readable:{exc}"


def _extract_pdf_pages(path: Path) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            pages.append({"page": index, "text": text, "tables": tables})
    return pages


def _table_inventory(article_id: str, pages: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for page in pages:
        for index, table in enumerate(page["tables"], start=1):
            rows.append(
                {
                    "article_id": article_id,
                    "table_id": f"page_{page['page']}_table_{index}",
                    "page": str(page["page"]),
                    "rows": str(len(table)),
                    "columns": str(max((len(row) for row in table if row), default=0)),
                    "checked": "true",
                }
            )
    return rows


NUMBER_PATTERN = r"[-–−]?(?:\d+(?:\.\d+)?|\.\d+)"
SCALE_RE = re.compile(
    rf"(?:range|ranges|scored|scores|scale|possible scores?|rated|rating)\D{{0,80}}"
    rf"(?P<lower>{NUMBER_PATTERN})\s*(?:to|-|–|—|and)\s*(?P<upper>{NUMBER_PATTERN})",
    re.I,
)
LIKERT_ANCHOR_RE = re.compile(
    rf"(?:likert|scale|scaled|rating|agreement).{{0,160}}?"
    rf"(?P<lower>{NUMBER_PATTERN})\s*=\D{{0,160}}?(?:and|to)\s*(?P<upper>{NUMBER_PATTERN})\s*=",
    re.I | re.S,
)
LIKERT_POINT_RE = re.compile(
    rf"(?:(?P<points>\d+)[ -]?point\s+)?(?:likert|scale|rating|rated).{{0,160}}?"
    rf"(?:from|going from|ranging from)\s*(?P<lower>{NUMBER_PATTERN})"
    rf".{{0,120}}?(?:to|and|-|–|—)\D*?(?P<upper>{NUMBER_PATTERN})",
    re.I | re.S,
)
POINT_ENDPOINT_RE = re.compile(
    rf"(?:seven|nine|ten|\d+)[ -]?point.{{0,220}}?endpoints?.{{0,120}}?"
    rf"\((?P<lower>{NUMBER_PATTERN})\).{{0,120}}?\((?P<upper>{NUMBER_PATTERN})\)",
    re.I | re.S,
)
POINTS_BOUNDS_RE = re.compile(
    rf"worth\s+(?P<upper>{NUMBER_PATTERN})\s+points?.{{0,180}}?"
    rf"(?:off-target|minimum|lowest|not selected).{{0,120}}?(?P<lower>{NUMBER_PATTERN})\s+points?",
    re.I | re.S,
)
FRENCH_VALUE_BOUNDS_RE = re.compile(
    rf"valeur\s+(?P<lower>{NUMBER_PATTERN}).{{0,260}}?valeur\s+(?P<upper>{NUMBER_PATTERN})",
    re.I | re.S,
)
SCALE_ALLOW_RE = re.compile(
    r"\b(?:scale|scales|score|scores|scored|rating|rated|likert|questionnaire|instrument|"
    r"item|items|vas|eq-5d|fsfi|hdrs|bssi|vss|symptom|pain|range)\b",
    re.I,
)
SCALE_BLOCK_RE = re.compile(
    r"\b(?:aged?|age|years?|height|weight|bmi|kg/m2|kg/m²|demographic|participants?|"
    r"sample|gestational|pregnancy|percentile|confidence interval|ci)\b",
    re.I,
)


def _scale_inventory(article_id: str, pages: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for page in pages:
        for match in _scale_matches(page["text"]):
            rows.append(
                {
                    "article_id": article_id,
                    "scale_id": f"{article_id}_scale_{len(rows) + 1:04d}",
                    "page": str(page["page"]),
                    "scale_label": compact_snippet(match.group(0), 120),
                    "lower_bound": _clean_number(match.group("lower")),
                    "upper_bound": _clean_number(match.group("upper")),
                    "granularity": "1",
                    "provenance": compact_snippet(match.group(0)),
                    "bounds_supported": "true",
                }
            )
    return rows


def _scale_matches(text: str) -> list[re.Match[str]]:
    matches: list[re.Match[str]] = []
    for pattern in [LIKERT_ANCHOR_RE, LIKERT_POINT_RE, POINT_ENDPOINT_RE, POINTS_BOUNDS_RE, FRENCH_VALUE_BOUNDS_RE, SCALE_RE]:
        for match in pattern.finditer(text):
            if _scale_context_allowed(match.group(0)):
                matches.append(match)
    return matches


def _scale_context_allowed(text: str) -> bool:
    normalized = text.replace("\n", " ")
    glued = re.sub(r"\s+", "", normalized).lower()
    has_allow = bool(SCALE_ALLOW_RE.search(normalized)) or "scale" in glued or "likert" in glued
    has_block = bool(SCALE_BLOCK_RE.search(normalized))
    has_strong_scale = bool(
        re.search(r"\b(?:likert|vas|eq-5d|fsfi|hdrs|bssi|vss|symptom|pain|questionnaire)\b", normalized, re.I)
        or any(token in glued for token in ["likertscale", "visualanaloguescale", "eq-5d"])
        or ("point" in glued and "endpoint" in glued)
    )
    if ("womenaged" in glued or "aged" in glued or "agefrom" in glued or "waves" in glued) and not has_strong_scale:
        return False
    return has_allow and (has_strong_scale or not has_block)


MEAN_SD_RE = re.compile(
    r"(?P<label>[A-Za-z][A-Za-z0-9 /_-]{0,80}?)?"
    r"(?:n\s*[=:]?\s*(?P<n1>\d{1,5}).{0,40})?"
    rf"(?P<mean>{NUMBER_PATTERN})\s*(?:\(\s*(?P<sd1>{NUMBER_PATTERN})\s*\)|(?:\+/-|±)\s*(?P<sd2>{NUMBER_PATTERN}))",
    re.I,
)
N_RE = re.compile(r"\bn\s*[=:]?\s*(?P<n>\d{1,5})\b", re.I)
TABLE_N_RE = re.compile(r"\(\s*n\s*[=:]?\s*(?P<n>\d{1,5})\s*\)", re.I)
CASES_RE = re.compile(r"(?P<n>\d{1,5})\s*cases\b", re.I)
DENOMINATOR_N_RE = re.compile(r"/(?P<n>\d{1,5})\)")
BAD_SPREAD_RE = re.compile(r"\b(?:sem|s\.e\.m\.|standard error|ci|confidence interval|iqr|interquartile)\b", re.I)
SD_LABEL_RE = re.compile(r"\b(?:sd|s\.d\.|standard deviation|mean\s*\(\s*sd\s*\)|mean\s*(?:\+/-|±)\s*sd)\b", re.I)
SD_FOOTER_RE = re.compile(
    r"\b(?:standard deviations? are in parentheses|sds? are in parentheses|"
    r"standard deviations? in parentheses|sd in parentheses|sd in brackets|mean scores? \(sd)\b",
    re.I,
)
INLINE_RANGE_RE = re.compile(rf"\(\s*(?P<lower>{NUMBER_PATTERN})\s*(?:to|-|–|—)\s*(?P<upper>{NUMBER_PATTERN})\s*\)")
BINARY_INDICATOR_RE = re.compile(r"\(\s*1\s*=\s*[^)]{1,80}\)", re.I)
PLAIN_NUMBER_RE = re.compile(rf"(?<![\w.-])(?P<number>{NUMBER_PATTERN})(?![\w.-])")
MEAN_SD_HEADER_RE = re.compile(r"\b(?:m|mean)\s+(?:sd|s\.d\.|et)\b|\bmoyenne et écart type\b", re.I)
NON_SCALE_OUTCOME_RE = re.compile(
    r"\b(?:age|aged|height|weight|bmi|body mass|kg/m2|kg/m²|rural|urban|housewife|"
    r"house wife|education|gestational|parity|marital|occupation|laboratory|serum|blood|"
    r"calor\w*|energy|intake|consum(?:ed|ption)|package|pizzaslices\w*|saladconsumed\w*|howmanycalories\w*|male|female|race|ethnicity|income)\b",
    re.I,
)
EXPLICIT_RANGE_NON_SCALE_RE = re.compile(
    r"\b(?:age|aged|height|weight|bmi|body mass|kg/m2|kg/m²|interval|period|months?|years?|"
    r"calor\w*|energy|intake|consum(?:ed|ption)|package)\b",
    re.I,
)
PERCENT_COUNT_RE = re.compile(r"\bn\s*\(%\)|\bno\.?\s*\(%\)|\bfrequency\b|\bpercentage\b|%", re.I)
COUNT_LIKE_OUTCOME_RE = re.compile(
    r"\b(?:parity|gravidity|number\s+of|no\.?\s+of|count|counts|stillbirths?|births?|"
    r"abortions?|pregnanc(?:y|ies)|deliveries|events?|episodes?)\b",
    re.I,
)
CONTINUOUS_OBSERVED_RANGE_OUT_OF_SCOPE_RE = re.compile(
    r"\b(?:age|aged|height|weight|bmi|body mass|kg/m2|kg/m²|interval|duration|period|"
    r"months?|years?|gestational age|gestation|laborator(?:y|ies)|serum|blood|dose|"
    r"time to|length of|infertility|calor\w*|energy|intake|consum(?:ed|ption)|package)\b",
    re.I,
)
COMPOSITE_ITEM_COUNT_RE = re.compile(
    r"\b(?P<count>\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\s+"
    r"(?:[\w-]+\s+){0,4}"
    r"(?:items?|ratings?|questions?|attempts?|trials?|stimuli|stimulus|primes?|"
    r"vignettes?|ads?|advertisements?|components?|domains?|subscales?)\b",
    re.I,
)
AVERAGED_COUNT_RE = re.compile(
    r"\b(?:average|averaged|averaging|mean(?:\s+score)?|composite)\b"
    r"[^.;:\n]{0,120}?\b(?P<count>\d+|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\s+"
    r"(?:[\w-]+\s+){0,4}"
    r"(?:items?|ratings?|questions?|attempts?|trials?|stimuli|stimulus|primes?|"
    r"vignettes?|ads?|advertisements?|components?|domains?|subscales?)\b",
    re.I,
)
COMPOSITE_AVERAGE_RE = re.compile(
    r"\b(?:average|averaged|averaging|mean of|mean score|composite)\b",
    re.I,
)
NUMBER_WORDS = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
}


def _candidate_inventory(
    article_id: str,
    pages: list[dict[str, Any]],
    scales: list[dict[str, str]],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    global_group_ns = _global_group_ns(pages)
    global_equal_n = _global_equal_group_n(pages)
    for page in pages:
        lines = page["text"].splitlines()
        for line_number, line in enumerate(lines, start=1):
            parse_line = _normalize_numeric_spacing(line)
            matches = list(MEAN_SD_RE.finditer(parse_line))
            for match_index, match in enumerate(matches):
                sd = match.group("sd1") or match.group("sd2") or ""
                n = (
                    match.group("n1")
                    or _nearby_n(lines, line_number - 1, occurrence_index=match_index)
                    or _fallback_group_n(global_group_ns, match_index)
                    or global_equal_n
                )
                inline_scale = _inline_scale_from_line(parse_line, match)
                scale = inline_scale or _known_scale_from_line(parse_line) or _nearest_scale(scales, page["page"])
                spread_label = "unclear"
                local_window = _line_window(lines, line_number - 1, before=6, after=6)
                change_window = _line_window(lines, line_number - 1, before=2, after=0)
                if BAD_SPREAD_RE.search(local_window):
                    spread_label = "not_sd"
                elif SD_LABEL_RE.search(local_window) or _standard_deviation_footer(local_window):
                    spread_label = "sd"
                support_status = "candidate"
                support_reason = ""
                if _sd_only_note_line(parse_line):
                    support_status = "unsupported"
                    support_reason = "sd_only_or_note_line"
                elif _non_scale_context(parse_line, local_window, explicit_bounds=inline_scale is not None):
                    support_status = "unsupported"
                    support_reason = "non_scale_outcome"
                elif _change_score_context(change_window):
                    support_status = "unsupported"
                    support_reason = "change_score_without_bounds"
                elif spread_label != "sd":
                    support_status = "unsupported"
                    support_reason = "spread_not_confirmed_as_sd"
                elif not n:
                    support_status = "unsupported"
                    support_reason = "sample_size_missing"
                elif scale is None:
                    support_status = "unsupported"
                    support_reason = "scale_bounds_missing"
                rows.append(
                    {
                        "candidate_id": f"{article_id}_cand_{len(rows) + 1:04d}",
                        "article_id": article_id,
                        "outcome_name": compact_snippet((match.group("label") or "outcome").strip(" :;|"), 80),
                        "arm": "",
                        "timepoint": "",
                        "mean": match.group("mean"),
                        "mean_reported_text": match.group("mean"),
                        "reported_mean_text": match.group("mean"),
                        "sd": sd,
                        "sd_reported_text": sd,
                        "reported_sd_text": sd,
                        "n": n,
                        "scale_lower": scale.get("lower_bound", "") if scale else "",
                        "scale_upper": scale.get("upper_bound", "") if scale else "",
                        "granularity": scale.get("granularity", "") if scale else "",
                        "spread_label": spread_label,
                        "page": str(page["page"]),
                        "table_id": "",
                        "line": str(line_number),
                        "snippet": compact_snippet(line),
                        "provenance": f"page={page['page']};line={line_number}",
                        "support_status": support_status,
                        "support_reason": support_reason,
                    }
                )
            if not matches and _stacked_mean_sd_start(line, lines, line_number - 1):
                rows.extend(
                    _stacked_mean_sd_candidates(
                        article_id, page, lines, line_number, line, scales, len(rows), global_group_ns, global_equal_n
                    )
                )
            elif not matches and _separate_mean_sd_context(lines, line_number - 1, line):
                rows.extend(
                    _separate_mean_sd_candidates(
                        article_id, page, lines, line_number, line, scales, len(rows), global_group_ns, global_equal_n
                    )
                )
    return rows


def _nearby_n(lines: list[str], index: int, *, occurrence_index: int = 0) -> str:
    for line_index in range(index, -1, -1):
        table_ns = _n_values_from_line(lines[line_index])
        if not table_ns:
            continue
        if len(table_ns) > 1 and occurrence_index < len(table_ns):
            return table_ns[occurrence_index]
        if len(table_ns) > 1 and len(set(table_ns)) == 1:
            return table_ns[0]
        if len(table_ns) == 1:
            return table_ns[0]
    return ""


def _n_values_from_line(line: str) -> list[str]:
    values = [match.group("n") for match in TABLE_N_RE.finditer(line)]
    if values:
        return values
    values = [match.group("n") for match in N_RE.finditer(line)]
    if values:
        return values
    values = [match.group("n") for match in CASES_RE.finditer(line)]
    if values:
        return values
    return [match.group("n") for match in DENOMINATOR_N_RE.finditer(line)]


def _nearest_scale(scales: list[dict[str, str]], page: int) -> dict[str, str] | None:
    if not scales:
        return None
    same_page = [scale for scale in scales if scale.get("page") == str(page)]
    if same_page:
        return same_page[-1]
    previous_page = [scale for scale in scales if scale.get("page") == str(page - 1)]
    return previous_page[-1] if previous_page else None


def _line_window(lines: list[str], index: int, *, before: int, after: int) -> str:
    start = max(0, index - before)
    end = min(len(lines), index + after + 1)
    return "\n".join(lines[start:end])


def _standard_deviation_footer(value: str) -> bool:
    glued = re.sub(r"\s+", "", value).lower()
    return bool(SD_FOOTER_RE.search(value)) or "standarddeviationsareinparentheses" in glued


def _inline_scale_from_line(line: str, match: re.Match[str]) -> dict[str, str] | None:
    tail = line[match.end() : match.end() + 32]
    range_match = INLINE_RANGE_RE.search(tail)
    if not range_match:
        return None
    return {
        "lower_bound": _clean_number(range_match.group("lower")),
        "upper_bound": _clean_number(range_match.group("upper")),
        "granularity": "1",
        "provenance": compact_snippet(range_match.group(0)),
    }


def _known_scale_from_line(line: str) -> dict[str, str] | None:
    normalized = line.lower()
    glued = re.sub(r"\s+", "", normalized)
    if BINARY_INDICATOR_RE.search(line):
        return _scale_dict("0", "1", "binary indicator")
    if re.search(r"\bmmse\b|mini[-\s]?mental state examination", normalized):
        return _scale_dict("0", "30", "known MMSE total-score registry")
    if re.search(r"\bham-a\b|\bhama\b|hamilton anxiety", normalized):
        return _scale_dict("0", "56", "known HAMA total-score registry")
    if re.search(
        r"\b(?:ham-d|hamd|hdrs)[-\s]?24\b"
        r"|24[-\s]?item (?:hamd|ham-d|hdrs|hamilton depression)"
        r"|(?:hamd|ham-d|hdrs|hamilton depression)[^.;,\n]{0,80}\b24\s*(?:item|items)\b",
        normalized,
    ):
        return _scale_dict("0", "76", "known HAMD-24 total-score registry")
    if re.search(
        r"\b(?:ham-d|hamd|hdrs)[-\s]?17\b"
        r"|17[-\s]?item (?:hamd|ham-d|hdrs|hamilton depression)"
        r"|(?:hamd|ham-d|hdrs|hamilton depression)[^.;,\n]{0,80}\b17\s*(?:item|items)\b",
        normalized,
    ):
        return _scale_dict("0", "52", "known HAMD-17 total-score registry")
    if re.search(r"\bbdi(?:-ii)?\b|beck depression inventory", normalized):
        return _scale_dict("0", "63", "known BDI total-score registry")
    if re.search(r"\bcgi[-\s]?s\b|clinical global impression[^.;,\n]{0,40}severity", normalized):
        return _scale_dict("1", "7", "known CGI-S severity registry")
    if "eq-5dvas" in glued or "visualanalogscale" in glued or re.search(r"\bvas\b", normalized):
        return _scale_dict("0", "100" if "eq-5d" in normalized and "vas" in normalized else "10", "known VAS convention")
    if "eq-5d" in normalized or "eq-5d" in glued:
        return _scale_dict("1", "3", "known EQ-5D dimension convention")
    return None


def _scale_dict(lower: str, upper: str, provenance: str) -> dict[str, str]:
    return {"lower_bound": lower, "upper_bound": upper, "granularity": "1", "provenance": provenance}


def _non_scale_context(line: str, local_window: str, *, explicit_bounds: bool) -> bool:
    if explicit_bounds:
        return bool(EXPLICIT_RANGE_NON_SCALE_RE.search(line))
    if PERCENT_COUNT_RE.search(line):
        return True
    if not NON_SCALE_OUTCOME_RE.search(line):
        return False
    return not re.search(r"\b(?:scale|score|symptom|pain|vas|eq-5d|fsfi|hdrs|bssi|vss)\b", line, re.I)


def _sd_only_note_line(line: str) -> bool:
    stripped = line.strip().lower()
    return stripped.startswith("(") and ("high score" in stripped or "sd" in stripped or "standard deviation" in stripped)


def _separate_mean_sd_context(lines: list[str], index: int, line: str) -> bool:
    if re.match(r"\s*(?:m|et)\s*=", line, re.I):
        return False
    if BINARY_INDICATOR_RE.search(line):
        return True
    header_window = _line_window(lines, index, before=8, after=0)
    return bool(MEAN_SD_HEADER_RE.search(header_window))


def _separate_mean_sd_candidates(
    article_id: str,
    page: dict[str, Any],
    lines: list[str],
    line_number: int,
    line: str,
    scales: list[dict[str, str]],
    existing_count: int,
    global_group_ns: list[str],
    global_equal_n: str,
) -> list[dict[str, str]]:
    numeric_line = BINARY_INDICATOR_RE.sub("", line)
    values = [match.group("number") for match in PLAIN_NUMBER_RE.finditer(numeric_line)]
    if len(values) < 2:
        return []
    pairs = [(values[index], values[index + 1]) for index in range(0, len(values) - 1, 2)]
    if not pairs:
        return []
    scale = _known_scale_from_line(line) or _nearest_scale(scales, page["page"])
    local_window = _line_window(lines, line_number - 1, before=6, after=6)
    spread_label = "not_sd" if BAD_SPREAD_RE.search(local_window) else "sd"
    output: list[dict[str, str]] = []
    for pair_index, (mean, sd) in enumerate(pairs):
        n = (
            _nearby_n(lines, line_number - 1, occurrence_index=pair_index)
            or _fallback_group_n(global_group_ns, pair_index)
            or global_equal_n
        )
        support_status = "candidate"
        support_reason = ""
        if _non_scale_context(line, local_window, explicit_bounds=scale is not None):
            support_status = "unsupported"
            support_reason = "non_scale_outcome"
        elif _change_score_context(_line_window(lines, line_number - 1, before=2, after=0)):
            support_status = "unsupported"
            support_reason = "change_score_without_bounds"
        elif not n:
            support_status = "unsupported"
            support_reason = "sample_size_missing"
        elif scale is None:
            support_status = "unsupported"
            support_reason = "scale_bounds_missing"
        output.append(
            {
                "candidate_id": f"{article_id}_cand_{existing_count + len(output) + 1:04d}",
                "article_id": article_id,
                "outcome_name": compact_snippet(line.split(values[0], 1)[0].strip(" :;|") or "outcome", 80),
                "arm": "",
                "timepoint": "",
                "mean": _clean_number(mean),
                "mean_reported_text": _clean_number(mean),
                "reported_mean_text": _clean_number(mean),
                "sd": _clean_number(sd),
                "sd_reported_text": _clean_number(sd),
                "reported_sd_text": _clean_number(sd),
                "n": n,
                "scale_lower": scale.get("lower_bound", "") if scale else "",
                "scale_upper": scale.get("upper_bound", "") if scale else "",
                "granularity": scale.get("granularity", "") if scale else "",
                "spread_label": spread_label,
                "page": str(page["page"]),
                "table_id": "",
                "line": str(line_number),
                "snippet": compact_snippet(line),
                "provenance": f"page={page['page']};line={line_number};separate_mean_sd_columns=true",
                "support_status": support_status,
                "support_reason": support_reason,
            }
        )
    return output


def _stacked_mean_sd_start(line: str, lines: list[str], index: int) -> bool:
    if not re.match(r"\s*m\s*=", line, re.I):
        return False
    return index + 1 < len(lines) and bool(re.match(r"\s*et\s*=", lines[index + 1], re.I))


def _stacked_mean_sd_candidates(
    article_id: str,
    page: dict[str, Any],
    lines: list[str],
    line_number: int,
    line: str,
    scales: list[dict[str, str]],
    existing_count: int,
    global_group_ns: list[str],
    global_equal_n: str,
) -> list[dict[str, str]]:
    sd_line = lines[line_number] if line_number < len(lines) else ""
    mean_values = [match.group("number") for match in PLAIN_NUMBER_RE.finditer(line)]
    sd_values = [match.group("number") for match in PLAIN_NUMBER_RE.finditer(sd_line)]
    count = min(len(mean_values), len(sd_values))
    if count == 0:
        return []
    scale = _nearest_scale(scales, page["page"])
    output: list[dict[str, str]] = []
    for index in range(count):
        n = (
            _nearby_n(lines, line_number - 1, occurrence_index=index)
            or _fallback_group_n(global_group_ns, index)
            or global_equal_n
        )
        support_status = "candidate"
        support_reason = ""
        if not n:
            support_status = "unsupported"
            support_reason = "sample_size_missing"
        elif scale is None:
            support_status = "unsupported"
            support_reason = "scale_bounds_missing"
        output.append(
            {
                "candidate_id": f"{article_id}_cand_{existing_count + len(output) + 1:04d}",
                "article_id": article_id,
                "outcome_name": "stacked_mean_sd",
                "arm": "",
                "timepoint": "",
                "mean": _clean_number(mean_values[index]),
                "mean_reported_text": _clean_number(mean_values[index]),
                "reported_mean_text": _clean_number(mean_values[index]),
                "sd": _clean_number(sd_values[index]),
                "sd_reported_text": _clean_number(sd_values[index]),
                "reported_sd_text": _clean_number(sd_values[index]),
                "n": n,
                "scale_lower": scale.get("lower_bound", "") if scale else "",
                "scale_upper": scale.get("upper_bound", "") if scale else "",
                "granularity": scale.get("granularity", "") if scale else "",
                "spread_label": "sd",
                "page": str(page["page"]),
                "table_id": "",
                "line": str(line_number),
                "snippet": compact_snippet(f"{line} / {sd_line}"),
                "provenance": f"page={page['page']};line={line_number};stacked_mean_sd=true",
                "support_status": support_status,
                "support_reason": support_reason,
            }
        )
    return output


def _number_label_sd_block_start(lines: list[str], index: int) -> bool:
    if index + 2 >= len(lines):
        return False
    current_numbers = [match.group("number") for match in PLAIN_NUMBER_RE.finditer(lines[index])]
    sd_numbers = re.findall(rf"\(\s*({NUMBER_PATTERN})\s*\)", lines[index + 2])
    if len(current_numbers) < 2 or len(sd_numbers) < 2:
        return False
    local_window = _line_window(lines, index, before=4, after=4)
    return bool(re.search(r"\bmean scores?\s*\(\s*sd|sd in brackets|standard deviations?\b", local_window, re.I))


def _number_label_sd_block_candidates(
    article_id: str,
    page: dict[str, Any],
    lines: list[str],
    line_number: int,
    scales: list[dict[str, str]],
    existing_count: int,
    global_group_ns: list[str],
    global_equal_n: str,
) -> list[dict[str, str]]:
    mean_line = lines[line_number - 1]
    label_line = lines[line_number] if line_number < len(lines) else ""
    sd_line = lines[line_number + 1] if line_number + 1 < len(lines) else ""
    means = [match.group("number") for match in PLAIN_NUMBER_RE.finditer(mean_line)]
    sds = re.findall(rf"\(\s*({NUMBER_PATTERN})\s*\)", sd_line)
    count = min(len(means), len(sds))
    if count == 0:
        return []
    scale = _known_scale_from_line(label_line) or _nearest_scale(scales, page["page"])
    output: list[dict[str, str]] = []
    for index in range(count):
        n = (
            _nearby_n(lines, line_number - 1, occurrence_index=index)
            or _fallback_group_n(global_group_ns, index)
            or global_equal_n
        )
        support_status = "candidate"
        support_reason = ""
        if not n:
            support_status = "unsupported"
            support_reason = "sample_size_missing"
        elif scale is None:
            support_status = "unsupported"
            support_reason = "scale_bounds_missing"
        output.append(
            {
                "candidate_id": f"{article_id}_cand_{existing_count + len(output) + 1:04d}",
                "article_id": article_id,
                "outcome_name": compact_snippet(label_line.strip(" :;|") or "outcome", 80),
                "arm": "",
                "timepoint": "",
                "mean": _clean_number(means[index]),
                "mean_reported_text": _clean_number(means[index]),
                "reported_mean_text": _clean_number(means[index]),
                "sd": _clean_number(sds[index]),
                "sd_reported_text": _clean_number(sds[index]),
                "reported_sd_text": _clean_number(sds[index]),
                "n": n,
                "scale_lower": scale.get("lower_bound", "") if scale else "",
                "scale_upper": scale.get("upper_bound", "") if scale else "",
                "granularity": scale.get("granularity", "") if scale else "",
                "spread_label": "sd",
                "page": str(page["page"]),
                "table_id": "",
                "line": str(line_number),
                "snippet": compact_snippet(f"{mean_line} / {label_line} / {sd_line}"),
                "provenance": f"page={page['page']};line={line_number};number_label_sd_block=true",
                "support_status": support_status,
                "support_reason": support_reason,
            }
        )
    return output


def _fallback_group_n(global_group_ns: list[str], occurrence_index: int) -> str:
    if occurrence_index < len(global_group_ns):
        return global_group_ns[occurrence_index]
    if global_group_ns and len(set(global_group_ns)) == 1:
        return global_group_ns[0]
    return ""


def _global_group_ns(pages: list[dict[str, Any]]) -> list[str]:
    values: list[str] = []
    for page in pages:
        for line in page["text"].splitlines():
            line_values = [match.group("n") for match in DENOMINATOR_N_RE.finditer(line)]
            if len(line_values) >= 2:
                values = line_values
    return values


def _global_equal_group_n(pages: list[dict[str, Any]]) -> str:
    text = "\n".join(page["text"] for page in pages)
    match = re.search(
        r"(?P<total>\d+|eighty|sixty|forty|one hundred)\D{0,180}?"
        r"(?:assigned|randomly selected and assigned)\D{0,80}?"
        r"(?P<groups>\d+|four|three|two)\s+equal groups",
        text,
        re.I | re.S,
    )
    if not match:
        return ""
    total = _word_or_int(match.group("total"))
    groups = _word_or_int(match.group("groups"))
    if not total or not groups or total % groups:
        return ""
    return str(total // groups)


def _word_or_int(value: str) -> int:
    words = {
        **NUMBER_WORDS,
        "forty": 40,
        "sixty": 60,
        "eighty": 80,
        "one hundred": 100,
    }
    normalized = value.lower().strip()
    if normalized in words:
        return words[normalized]
    try:
        return int(normalized)
    except ValueError:
        return 0


def _clean_number(value: str) -> str:
    cleaned = (
        value.replace("–", "-")
        .replace("—", "-")
        .replace("−", "-")
        .replace("‑", "-")
        .replace("\u00a0", " ")
        .replace(",", "")
        .strip()
    )
    if cleaned.startswith("-."):
        return "-0" + cleaned[1:]
    if cleaned.startswith("."):
        return "0" + cleaned
    return cleaned


def _numeric_text(value: Any) -> str:
    return _clean_number(str(value))


def _parse_floatish(value: Any) -> float:
    return float(_numeric_text(value))


def _normalize_numeric_spacing(line: str) -> str:
    return re.sub(r"(?P<int>\d)\.\s+(?P<frac>\d{1,3})(?=\s*(?:\+/-|±|\())", r"\g<int>.\g<frac>", line)


def _uncertainty_notes(scales: list[dict[str, str]], candidates: list[dict[str, str]]) -> str:
    unsupported = [row for row in candidates if row.get("support_status") == "unsupported"]
    return "\n".join(
        [
            "# Uncertainty Notes",
            "",
            f"- Scale definitions found: {len(scales)}",
            f"- Candidate rows found: {len(candidates)}",
            f"- Unsupported candidates: {len(unsupported)}",
            "- No unsupported assumptions are allowed; missing n, SD label, or bounds remain unsupported.",
            "",
        ]
    )


def _candidate_supported(row: dict[str, str]) -> tuple[bool, str]:
    required = ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity", "snippet", "provenance"]
    missing = [field for field in required if not row.get(field)]
    if missing:
        return False, f"missing_required_fields:{';'.join(missing)}"
    if not _spread_label_is_sd(row.get("spread_label", "")):
        return False, "spread_not_confirmed_as_sd"
    if row.get("support_status") == "unsupported":
        return False, row.get("support_reason", "unsupported_evidence")
    return True, "all_required_fields_supported"


def _normalize_pre_math_row(row: dict[str, str]) -> tuple[dict[str, str], list[dict[str, str]]]:
    normalized = dict(row)
    revisions: list[dict[str, str]] = []
    alias_map = {
        "candidate_id": ["row_id", "row_uid"],
        "outcome_name": ["outcome", "outcome_label", "construct", "measure", "variable_name", "row_label"],
        "arm": ["group_label", "group", "group_description", "condition", "group_or_target"],
        "timepoint": ["timepoint_or_contrast"],
        "mean": ["mean_for_fresh_math", "mean_text", "mean_reported_text", "reported_mean_text", "reported_mean"],
        "sd": ["sd_for_fresh_math", "sd_text", "sd_reported_text", "reported_sd_text", "reported_sd"],
        "scale_lower": ["scale_min", "lower_bound", "scale_anchor_low"],
        "scale_upper": ["scale_max", "upper_bound", "scale_anchor_high"],
        "granularity": ["scale_resolution"],
        "spread_label": ["spread_type", "spread_label_support", "spread_label_evidence"],
        "page": ["source_pdf_page", "pdf_page", "source_page", "article_page", "printed_page", "journal_page"],
        "table_id": ["source_locator", "source_item", "source_table", "table_or_section", "table_or_text"],
        "snippet": ["evidence_snippet", "provenance_snippet", "verbatim_snippet"],
        "provenance": ["source_location", "source_locator", "bounds_provenance", "bounds_basis"],
        "support_reason": [
            "extractor_notes",
            "extraction_notes",
            "extraction_note",
            "notes",
            "review_note",
            "review_reason",
            "reason_for_fresh_math",
        ],
        "review_classification": ["review_decision", "recommended_action", "result_review_decision"],
        "bounds_binding_reason": ["bounds_support", "bounds_evidence", "scale_bounds_provenance"],
        "n_binding_reason": ["n_support", "n_evidence"],
        "spread_label_source": ["spread_label_evidence", "spread_label_support"],
    }
    for target, sources in alias_map.items():
        if normalized.get(target):
            continue
        for source in sources:
            if normalized.get(source):
                normalized[target] = normalized[source]
                revisions.append(
                    {
                        "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                        "article_id": row.get("article_id", ""),
                        "field": target,
                        "old_value": "",
                        "new_value": normalized[source],
                        "revision_category": "agent_output_alias_normalization",
                        "evidence_basis": source,
                        "logged_at": utc_now_iso(),
                    }
                )
                break
    for numeric_field in ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity"]:
        value = normalized.get(numeric_field, "")
        if value and not _continuous_granularity_label(value):
            cleaned = _numeric_text(value)
            if cleaned != value:
                normalized[numeric_field] = cleaned
                revisions.append(
                    {
                        "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                        "article_id": row.get("article_id", ""),
                        "field": numeric_field,
                        "old_value": value,
                        "new_value": cleaned,
                        "revision_category": "numeric_text_normalization",
                        "evidence_basis": "normalized_unicode_minus_commas_or_spacing_before_deterministic_math",
                        "logged_at": utc_now_iso(),
                    }
                )
    known_scale_revision = _normalize_named_known_scale_bounds(normalized)
    if known_scale_revision:
        revisions.append(known_scale_revision)
    if not normalized.get("granularity") and normalized.get("scale_lower") and normalized.get("scale_upper"):
        normalized["granularity"] = "continuous_observed_range"
        revisions.append(
            {
                "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                "article_id": row.get("article_id", ""),
                "field": "granularity",
                "old_value": "",
                "new_value": "continuous_observed_range",
                "revision_category": "missing_exact_granularity_default",
                "evidence_basis": "supported_bounds_without_exact_step",
                "logged_at": utc_now_iso(),
            }
        )
    if _continuous_granularity_label(normalized.get("granularity", "")) and _discrete_scale_context(normalized):
        normalized["granularity"] = "1"
        revisions.append(
            {
                "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                "article_id": row.get("article_id", ""),
                "field": "granularity",
                "old_value": row.get("granularity", ""),
                "new_value": "1",
                "revision_category": "discrete_scale_granularity_normalization",
                "evidence_basis": "row_context_identifies_likert_score_questionnaire_or_item_scale",
                "logged_at": utc_now_iso(),
            }
        )
    if normalized.get("snippet") and not normalized.get("provenance"):
        provenance_parts = [
            normalized.get("page", ""),
            normalized.get("table_id", ""),
            normalized.get("source_location", ""),
            normalized.get("source_locator", ""),
            normalized.get("source_item", ""),
        ]
        provenance = "; ".join(part for part in provenance_parts if part) or "agent_extracted_snippet"
        normalized["provenance"] = provenance
        revisions.append(
            {
                "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                "article_id": row.get("article_id", ""),
                "field": "provenance",
                "old_value": "",
                "new_value": provenance,
                "revision_category": "snippet_location_provenance_normalization",
                "evidence_basis": "agent_output_contains_snippet_and_location_context",
                "logged_at": utc_now_iso(),
            }
        )
    if not normalized.get("spread_label"):
        spread_evidence = " ".join(
            [
                normalized.get("snippet", ""),
                normalized.get("evidence_snippet", ""),
                normalized.get("support_reason", ""),
                normalized.get("extractor_notes", ""),
            ]
        ).lower()
        if (
            (
                "standard deviation" in spread_evidence
                or " sd" in f" {spread_evidence}"
                or "(sd" in spread_evidence
                or "x +/- s" in spread_evidence
                or "x±s" in spread_evidence
            )
            and not any(term in spread_evidence for term in ["sem", "standard error", " se ", "iqr", "interquartile"])
        ):
            normalized["spread_label"] = "SD"
            revisions.append(
                {
                    "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                    "article_id": row.get("article_id", ""),
                    "field": "spread_label",
                    "old_value": "",
                    "new_value": "SD",
                    "revision_category": "explicit_sd_label_inference",
                    "evidence_basis": "snippet_or_notes_explicitly_identifies_sd",
                    "logged_at": utc_now_iso(),
                }
            )
    elif str(normalized.get("spread_label", "")).strip().lower() in {"x +/- s", "x±s", "mean +/- s", "mean ± s"}:
        normalized["spread_label"] = "SD"
        revisions.append(
            {
                "candidate_id": normalized.get("candidate_id", row.get("candidate_id", "")),
                "article_id": row.get("article_id", ""),
                "field": "spread_label",
                "old_value": row.get("spread_label", ""),
                "new_value": "SD",
                "revision_category": "x_plus_minus_s_sd_normalization",
                "evidence_basis": "table_header_uses_x_plus_minus_s_convention",
                "logged_at": utc_now_iso(),
            }
        )
    for value_field in ["mean", "sd"]:
        reported_text = _reported_numeric_text(row, value_field)
        for reported_field in _reported_text_fields(value_field):
            if not normalized.get(reported_field) and reported_text:
                normalized[reported_field] = reported_text
    status_normalization = _source_supported_status_normalization(normalized)
    if status_normalization:
        normalized["input_status"] = "ready_for_qc"
        normalized["input_qc_reason"] = "source_supported_role_output_promoted_for_pre_math_qc"
        revisions.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "article_id": row.get("article_id", ""),
                "field": "input_status",
                "old_value": row.get("input_status", ""),
                "new_value": "ready_for_qc",
                "revision_category": "source_supported_status_handoff",
                "evidence_basis": status_normalization,
                "logged_at": utc_now_iso(),
            }
        )
    change_score_revision = _normalize_change_score_bounds(normalized)
    if change_score_revision:
        revisions.append(change_score_revision)
    fractional_revision = _normalize_fractional_granularity(normalized)
    if fractional_revision:
        revisions.append(fractional_revision)
    if _continuous_granularity_label(row.get("granularity", "")) and _count_like_discrete_context(row):
        normalized["granularity"] = "1"
        note = (
            "pre_math_normalized_count_like_observed_range_to_discrete_granularity_1"
        )
        normalized["pre_math_normalization_note"] = note
        revisions.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "article_id": row.get("article_id", ""),
                "field": "granularity",
                "old_value": row.get("granularity", ""),
                "new_value": "1",
                "revision_category": "count_like_outcome_discrete_granularity",
                "evidence_basis": "Outcome/snippet describes an explicit count-like bounded row.",
                "logged_at": utc_now_iso(),
            }
        )
    composite_granularity = ""
    if not _explicit_fractional_granularity(row.get("granularity", "")):
        composite_granularity = _explicit_composite_average_granularity(normalized)
    if composite_granularity and row.get("granularity", "") != composite_granularity:
        normalized["granularity"] = composite_granularity
        note = "pre_math_normalized_explicit_composite_average_granularity"
        existing_note = normalized.get("pre_math_normalization_note", "")
        normalized["pre_math_normalization_note"] = ";".join(filter(None, [existing_note, note]))
        revisions.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "article_id": row.get("article_id", ""),
                "field": "granularity",
                "old_value": row.get("granularity", ""),
                "new_value": composite_granularity,
                "revision_category": "explicit_composite_average_granularity",
                "evidence_basis": "Source text states a fixed item/attempt count and averaged/composite score.",
                "logged_at": utc_now_iso(),
            }
        )
    combined_stimulus_granularity = _combined_stimulus_average_granularity(normalized)
    if combined_stimulus_granularity and row.get("granularity", "") != combined_stimulus_granularity:
        normalized["granularity"] = combined_stimulus_granularity
        note = "pre_math_normalized_combined_stimulus_average_granularity"
        existing_note = normalized.get("pre_math_normalization_note", "")
        normalized["pre_math_normalization_note"] = ";".join(filter(None, [existing_note, note]))
        normalized["granularity_source"] = "; ".join(
            filter(
                None,
                [
                    normalized.get("granularity_source", ""),
                    "Combined stimulus/ad pretest evidence supports aggregate two-stimulus granularity 0.5.",
                ],
            )
        )
        revisions.append(
            {
                "candidate_id": row.get("candidate_id", ""),
                "article_id": row.get("article_id", ""),
                "field": "granularity",
                "old_value": row.get("granularity", ""),
                "new_value": combined_stimulus_granularity,
                "revision_category": "combined_stimulus_average_granularity",
                "evidence_basis": "Source text indicates participants rated all advertisements/stimuli and the reported pretest cell combines stimulus variants.",
                "logged_at": utc_now_iso(),
            }
        )
    return normalized, revisions


def _source_supported_status_normalization(row: dict[str, str]) -> str:
    if row.get("input_status") == "ready_for_qc":
        return ""
    required = ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity", "snippet", "provenance"]
    if any(not _defensible_field_value(row.get(field, "")) for field in required):
        return ""
    if not _spread_label_is_sd(row.get("spread_label", "")):
        return ""
    evidence_text = " ".join(
        [
            row.get("input_qc_reason", ""),
            row.get("support_reason", ""),
            row.get("evidence_support", ""),
            row.get("n_binding_reason", ""),
            row.get("bounds_binding_reason", ""),
            row.get("granularity_source", ""),
            row.get("spread_label_source", ""),
            row.get("agent_notes", ""),
        ]
    )
    normalized_text = evidence_text.lower()
    blocker_terms = [
        "missing_required",
        "missing required",
        "not explicit",
        "unclear",
        "out-of-scope",
        "out of scope",
        "do not send",
        "unless",
        "not defensibly",
        "not input-ready",
        "not exact",
        "implicit",
        "unavailable",
        "no source-stated",
        "no source stated",
        "finite upper bound",
        "wrong binding",
        "conflicting",
        "unsupported for sprite",
    ]
    if any(term in normalized_text for term in blocker_terms):
        return ""
    support_patterns = [
        r"\bsource[- ]supported\b",
        r"\bdirectly supported\b",
        r"\bn,\s*mean,\s*sd label,\s*bounds\b",
        r"\bmean,\s*sd,\s*n,\s*bounds\b",
        r"\blikert row has supported\b",
        r"\bincluded as its own table\b",
        r"\bpreserved separately\b",
    ]
    for pattern in support_patterns:
        if re.search(pattern, normalized_text):
            return evidence_text.strip() or "source-supported role output"
    return ""


def _defensible_field_value(value: str) -> bool:
    normalized = str(value).strip().lower()
    return bool(normalized) and normalized not in {"unknown", "unsupported", "na", "n/a", "none", "null"}


def _normalize_named_known_scale_bounds(row: dict[str, str]) -> dict[str, str] | None:
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("instrument", ""),
            row.get("scale_or_measure", ""),
            row.get("domain", ""),
            row.get("snippet", ""),
            row.get("provenance", ""),
            row.get("support_reason", ""),
            row.get("bounds_binding_reason", ""),
            row.get("bounds_source_scope", ""),
            row.get("scale_bounds_provenance", ""),
            row.get("scale_snippet", ""),
            row.get("agent_notes", ""),
            row.get("input_qc_reason", ""),
        ]
    )
    if _change_score_context(text):
        return None
    scale = _known_scale_from_line(text)
    if not scale:
        return None
    old_lower = row.get("scale_lower", "")
    old_upper = row.get("scale_upper", "")
    old_granularity = row.get("granularity", "")
    lower_supported = _defensible_field_value(old_lower)
    upper_supported = _defensible_field_value(old_upper)
    granularity_supported = _defensible_field_value(old_granularity)
    if lower_supported and old_lower != scale["lower_bound"]:
        return None
    if upper_supported and old_upper != scale["upper_bound"]:
        return None
    if granularity_supported and not (
        old_granularity == scale["granularity"] or _continuous_granularity_label(old_granularity)
    ):
        return None
    changed = False
    if not lower_supported:
        row["scale_lower"] = scale["lower_bound"]
        changed = True
    if not upper_supported:
        row["scale_upper"] = scale["upper_bound"]
        changed = True
    if not granularity_supported or _continuous_granularity_label(old_granularity):
        row["granularity"] = scale["granularity"]
        changed = True
    if not changed:
        return None
    basis = (
        f"Named instrument matched {scale['provenance']}; using registry bounds "
        f"{scale['lower_bound']} to {scale['upper_bound']} with granularity {scale['granularity']}."
    )
    row["bounds_binding_reason"] = "; ".join(filter(None, [row.get("bounds_binding_reason", ""), basis]))
    row["granularity_source"] = "; ".join(filter(None, [row.get("granularity_source", ""), basis]))
    if (
        all(_defensible_field_value(row.get(field, "")) for field in ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity"])
        and _spread_label_is_sd(row.get("spread_label", ""))
    ):
        row["input_status"] = "ready_for_qc"
        row["input_qc_reason"] = "known_scale_registry_bounds_for_named_instrument"
    return {
        "candidate_id": row.get("candidate_id", ""),
        "article_id": row.get("article_id", ""),
        "field": "scale_lower;scale_upper;granularity",
        "old_value": f"{old_lower};{old_upper};{old_granularity}",
        "new_value": f"{row.get('scale_lower', '')};{row.get('scale_upper', '')};{row.get('granularity', '')}",
        "revision_category": "known_scale_registry_bounds_for_named_instrument",
        "evidence_basis": basis,
        "logged_at": utc_now_iso(),
    }


def _normalize_change_score_bounds(row: dict[str, str]) -> dict[str, str] | None:
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("snippet", ""),
            row.get("provenance", ""),
            row.get("agent_notes", ""),
            row.get("bounds_source_scope", ""),
            row.get("bounds_binding_reason", ""),
            row.get("competing_bounds_reviewed", ""),
            row.get("input_qc_reason", ""),
        ]
    )
    if not _change_score_context(text):
        return None
    scale = _known_scale_from_line(text)
    if not scale:
        return None
    old_lower = row.get("scale_lower", "")
    old_upper = row.get("scale_upper", "")
    old_granularity = row.get("granularity", "")
    if _defensible_field_value(old_lower) and _defensible_field_value(old_upper) and _defensible_field_value(old_granularity):
        return None
    raw_lower = Decimal(scale["lower_bound"])
    raw_upper = Decimal(scale["upper_bound"])
    row["scale_lower"] = _format_decimal(raw_lower - raw_upper)
    row["scale_upper"] = _format_decimal(raw_upper - raw_lower)
    row["granularity"] = scale["granularity"]
    basis = (
        f"Named change-score row matched {scale['provenance']}; transform bounds are "
        f"{row['scale_lower']} to {row['scale_upper']} with granularity {row['granularity']}."
    )
    row["bounds_binding_reason"] = "; ".join(filter(None, [row.get("bounds_binding_reason", ""), basis]))
    row["granularity_source"] = "; ".join(filter(None, [row.get("granularity_source", ""), basis]))
    if (
        (_source_supported_status_normalization({**row, "input_status": "unsupported"}) or row.get("input_status") != "ready_for_qc")
        and all(_defensible_field_value(row.get(field, "")) for field in ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity"])
        and _spread_label_is_sd(row.get("spread_label", ""))
    ):
        row["input_status"] = "ready_for_qc"
        row["input_qc_reason"] = "change_score_bounds_from_named_bounded_scale"
    return {
        "candidate_id": row.get("candidate_id", ""),
        "article_id": row.get("article_id", ""),
        "field": "scale_lower;scale_upper;granularity",
        "old_value": f"{old_lower};{old_upper};{old_granularity}",
        "new_value": f"{row['scale_lower']};{row['scale_upper']};{row['granularity']}",
        "revision_category": "named_scale_change_score_transform_bounds",
        "evidence_basis": basis,
        "logged_at": utc_now_iso(),
    }


def _normalize_fractional_granularity(row: dict[str, str]) -> dict[str, str] | None:
    value = str(row.get("granularity", "")).strip()
    fraction = _explicit_fractional_granularity(value)
    if fraction is None:
        return None
    old_value = value
    if _denominator_has_finite_decimal(fraction.denominator):
        row["granularity"] = _format_decimal(Decimal(fraction.numerator) / Decimal(fraction.denominator))
        category = "finite_fractional_granularity"
        basis = f"Converted explicit granularity fraction {old_value} to exact terminating decimal {row['granularity']}."
    else:
        row["granularity"] = "continuous_observed_range"
        category = "nonterminating_fractional_granularity_range_only"
        basis = (
            f"Explicit granularity fraction {old_value} is non-terminating in decimal form; "
            "use strict range-plausibility only rather than approximate exact SPRITE."
        )
    row["granularity_source"] = "; ".join(filter(None, [row.get("granularity_source", ""), basis]))
    return {
        "candidate_id": row.get("candidate_id", ""),
        "article_id": row.get("article_id", ""),
        "field": "granularity",
        "old_value": old_value,
        "new_value": row["granularity"],
        "revision_category": category,
        "evidence_basis": basis,
        "logged_at": utc_now_iso(),
    }


def _explicit_fractional_granularity(value: str) -> Fraction | None:
    text = str(value).strip()
    if not re.fullmatch(r"-?\d+\s*/\s*[1-9]\d*", text):
        return None
    return Fraction(text.replace(" ", ""))


def _denominator_has_finite_decimal(denominator: int) -> bool:
    while denominator % 2 == 0:
        denominator //= 2
    while denominator % 5 == 0:
        denominator //= 5
    return denominator == 1


def _format_decimal(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text == "-0" else text


def _valid_sample_size(value: Any) -> bool:
    try:
        sample_size = Decimal(_numeric_text(value))
    except InvalidOperation:
        return False
    return sample_size > 0 and sample_size == sample_size.to_integral_value()


def _pre_math_approval(row: dict[str, str], *, duplicate: bool) -> tuple[str, str]:
    if duplicate:
        return "rejected", "duplicate_candidate"
    if row.get("input_status") != "ready_for_qc":
        return "rejected", row.get("input_qc_reason", "input_not_ready")
    if _continuous_granularity_label(row.get("granularity", "")) and _continuous_observed_range_out_of_scope(row):
        return "rejected", "continuous_observed_range_not_bounded_scale_or_count"
    numeric_fields = ["mean", "sd", "n", "scale_lower", "scale_upper"]
    for field in numeric_fields:
        try:
            _parse_floatish(row.get(field, ""))
        except ValueError:
            return "rejected", f"nonnumeric_{field}"
    if not _granularity_supported(row.get("granularity", "")):
        return "rejected", "invalid_granularity"
    if _parse_floatish(row["scale_upper"]) <= _parse_floatish(row["scale_lower"]):
        return "rejected", "invalid_scale_bounds"
    if not _valid_sample_size(row.get("n", "")):
        return "rejected", "invalid_sample_size_n"
    if _granularity_is_numeric(row.get("granularity", "")) and _parse_floatish(row.get("granularity") or "1") <= 0:
        return "rejected", "invalid_granularity"
    if not _spread_label_is_sd(row.get("spread_label", "")):
        return "rejected", "spread_not_confirmed_as_sd"
    return "approved", "approved_for_deterministic_math"


def _repeated_table_value_key(row: dict[str, str]) -> tuple[str, str, str, str, str, str, str, str]:
    return (
        row.get("article_id", ""),
        _normalize_duplicate_label(row.get("timepoint", "")),
        _reported_numeric_text(row, "mean"),
        _reported_numeric_text(row, "sd"),
        row.get("n", ""),
        row.get("scale_lower", ""),
        row.get("scale_upper", ""),
        row.get("granularity", ""),
    )


def _cross_table_outcome_value_key(row: dict[str, str]) -> tuple[str, str, str, str, str, str, str, str]:
    return (
        row.get("article_id", ""),
        _normalize_duplicate_label(row.get("outcome_name", "")),
        _reported_numeric_text(row, "mean"),
        _reported_numeric_text(row, "sd"),
        row.get("n", ""),
        row.get("scale_lower", ""),
        row.get("scale_upper", ""),
        row.get("granularity", ""),
    )


def _normalize_duplicate_label(value: str) -> str:
    normalized = value.lower().replace("$", "usd")
    normalized = re.sub(r"\b(?:discounted|discount|price|condition|by|group|cell)\b", "", normalized)
    return re.sub(r"[^a-z0-9]+", "", normalized)


def _repeated_table_context(row: dict[str, str]) -> bool:
    text = " ".join(
        [
            row.get("input_qc_reason", ""),
            row.get("support_reason", ""),
            row.get("agent_notes", ""),
            row.get("provenance", ""),
            row.get("snippet", ""),
            row.get("competing_bounds_reviewed", ""),
        ]
    )
    return bool(re.search(r"\b(?:repeated|related|duplicate)\b.*\btable\b|\btable\b.*\b(?:repeated|related|duplicate)\b", text, re.I))


def _count_like_discrete_context(row: dict[str, str]) -> bool:
    text = " ".join([row.get("outcome_name", ""), row.get("snippet", ""), row.get("agent_notes", "")])
    return bool(COUNT_LIKE_OUTCOME_RE.search(text))


def _discrete_scale_context(row: dict[str, str]) -> bool:
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("snippet", ""),
            row.get("support_reason", ""),
            row.get("provenance", ""),
            row.get("scale_resolution", ""),
            row.get("scale_type", ""),
            row.get("scale_snippet", ""),
            row.get("bounds_basis", ""),
            row.get("agent_notes", ""),
        ]
    )
    if re.search(
        r"\b(?:likert|item|items|score|scored|questionnaire|scale|rating|rated|strongly agree|strongly disagree|not at all|very much|hamd|hama|hamd17|bdi|cgi|mmse|moca|epds|pabs)\b",
        text,
        re.I,
    ):
        try:
            return float(row.get("scale_lower", "")).is_integer() and float(row.get("scale_upper", "")).is_integer()
        except ValueError:
            return False
    return False


def _continuous_observed_range_out_of_scope(row: dict[str, str]) -> bool:
    if _count_like_discrete_context(row):
        return False
    text = " ".join([row.get("outcome_name", ""), row.get("snippet", ""), row.get("agent_notes", "")])
    if not CONTINUOUS_OBSERVED_RANGE_OUT_OF_SCOPE_RE.search(text):
        return False
    return not bool(
        re.search(r"\b(?:scale|score|scored|likert|vas|eq-5d|questionnaire|item|items|symptom|pain)\b", text, re.I)
    )


def _reported_numeric_text(row: dict[str, str], value_field: str) -> str:
    for field in _reported_text_fields(value_field):
        value = row.get(field, "")
        if str(value).strip():
            return _numeric_text(value)
    return _numeric_text(row.get(value_field, ""))


def _reported_text_fields(value_field: str) -> list[str]:
    if value_field == "mean":
        return ["mean_reported_text", "reported_mean_text", "math_mean_text", "reported_mean"]
    if value_field == "sd":
        return ["sd_reported_text", "reported_sd_text", "math_sd_text", "reported_sd"]
    return []


def _explicit_composite_average_granularity(row: dict[str, str]) -> str:
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("snippet", ""),
            row.get("provenance", ""),
            row.get("agent_notes", ""),
            row.get("granularity_source", ""),
            row.get("bounds_source_scope", ""),
            row.get("bounds_binding_reason", ""),
            row.get("competing_bounds_reviewed", ""),
        ]
    )
    if not COMPOSITE_AVERAGE_RE.search(text):
        return ""
    item_count = _explicit_composite_item_count(text)
    if item_count <= 1:
        return ""
    if not _integer_bounded_scale(row):
        return ""
    return _decimal_step("1", item_count)


def _explicit_composite_item_count(text: str) -> int:
    match = AVERAGED_COUNT_RE.search(text) or COMPOSITE_ITEM_COUNT_RE.search(text)
    if not match:
        return 0
    return _word_or_int(match.group("count"))


def _integer_bounded_scale(row: dict[str, str]) -> bool:
    try:
        return float(row.get("scale_lower", "")).is_integer() and float(row.get("scale_upper", "")).is_integer()
    except ValueError:
        return False


def _combined_stimulus_average_granularity(row: dict[str, str]) -> str:
    try:
        granularity = Decimal(str(row.get("granularity", "") or ""))
        lower = Decimal(str(row.get("scale_lower", "") or ""))
        upper = Decimal(str(row.get("scale_upper", "") or ""))
    except InvalidOperation:
        return ""
    if granularity != Decimal("1") or lower != Decimal("1") or upper != Decimal("7"):
        return ""
    text = " ".join(
        [
            row.get("outcome_name", ""),
            row.get("arm", ""),
            row.get("timepoint", ""),
            row.get("snippet", ""),
            row.get("provenance", ""),
            row.get("n_binding_reason", ""),
            row.get("bounds_binding_reason", ""),
            row.get("granularity_source", ""),
            row.get("agent_notes", ""),
        ]
    )
    if not re.search(r"\b(?:ad|ads|advertisements?|stimuli|stimulus|vignette|vignettes|scent|scents)\b", text, re.I):
        return ""
    if not re.search(r"\b(?:pretest|pre-test|rated all|all advertisements|all stimuli|combined|averaged|average)\b", text, re.I):
        return ""
    if re.search(r"\b(?:single[- ]item|single item|one item)\b", text, re.I) and not re.search(
        r"\b(?:rated all|all advertisements|all stimuli|combined|averaged|average)\b", text, re.I
    ):
        return ""
    return "0.5"


def _decimal_step(numerator: str, denominator: int) -> str:
    value = Decimal(numerator) / Decimal(denominator)
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _secondary_review_classification(row: dict[str, str]) -> str:
    if row.get("deterministic_status") == "invalid_input" or row.get("check_type") == "unsupported_sprite_context":
        return "unsupported_insufficient_evidence"
    if row.get("triage_classification") == "true_statistical_incompatibility":
        if not _deterministic_positive_has_evidence_support(row):
            return "agentic_review_unresolved"
        if row.get("check_type") == "sprite_error":
            return "confirmed_sprite_error"
        if row.get("check_type") == "range_plausibility_error":
            return "confirmed_range_plausibility_error"
    if row.get("triage_classification") == "no_deterministic_incompatibility":
        return "no_error_detected"
    if row.get("deterministic_status") == "flag":
        return "agentic_review_unresolved"
    return "unsupported_insufficient_evidence"


def _secondary_review_reason(row: dict[str, str], classification: str) -> str:
    if classification in {"confirmed_sprite_error", "confirmed_range_plausibility_error"}:
        return "deterministic_math_flag_with_evidence_support_after_secondary_agentic_review"
    if classification == "agentic_review_unresolved":
        return "deterministic_or_binding_conflict_remains_unresolved_after_secondary_agentic_review"
    if classification == "unsupported_insufficient_evidence":
        return row.get("math_message") or row.get("pre_math_qc_reason") or "insufficient_evidence_for_agentic_confirmation"
    return "deterministic_math_did_not_flag"


def _arbiter_classification(row: dict[str, str]) -> str:
    secondary = row.get("secondary_review_classification", "")
    if secondary in {
        "confirmed_sprite_error",
        "confirmed_range_plausibility_error",
        "no_error_detected",
        "unsupported_insufficient_evidence",
        "agentic_review_unresolved",
    }:
        if secondary in {"confirmed_sprite_error", "confirmed_range_plausibility_error"}:
            return secondary if _deterministic_positive_has_evidence_support(row) else "agentic_review_unresolved"
        return secondary
    if row.get("deterministic_status") == "invalid_input" or row.get("check_type") == "unsupported_sprite_context":
        return "unsupported_insufficient_evidence"
    if row.get("triage_classification") == "true_statistical_incompatibility":
        if not _deterministic_positive_has_evidence_support(row):
            return "agentic_review_unresolved"
        if row.get("check_type") == "sprite_error":
            return "confirmed_sprite_error"
        if row.get("check_type") == "range_plausibility_error":
            return "confirmed_range_plausibility_error"
    if row.get("triage_classification") == "no_deterministic_incompatibility":
        return "no_error_detected"
    return "agentic_review_unresolved"


def _deterministic_positive_has_evidence_support(row: dict[str, str]) -> bool:
    if row.get("deterministic_status") != "flag":
        return False
    if row.get("pre_math_qc_status") not in {"approved", "revised"}:
        return False
    required = ["mean", "sd", "n", "scale_lower", "scale_upper", "granularity", "snippet", "provenance"]
    if any(not row.get(field) for field in required):
        return False
    return _spread_label_is_sd(row.get("spread_label", ""))


def _spread_label_is_sd(value: str) -> bool:
    normalized = re.sub(r"[^a-z]+", " ", value.lower()).strip()
    compact = re.sub(r"[^a-z]+", "", value.lower())
    if re.search(r"\b(?:not|no|without|unclear|unknown)\s+sd\b", normalized) or compact in {"notsd", "nosd"}:
        return False
    if normalized in {"sd", "s d"} or compact in {"sd", "sds"}:
        return True
    if re.search(r"\b(?:mean|value|score|change|baseline|final)?\s*sd\b", normalized):
        return True
    if re.search(r"\bsd\b", normalized) and not re.search(r"\b(?:se|sem|ci|iqr|range)\b", normalized):
        return True
    if "standard deviation" in normalized or "std deviation" in normalized or "std dev" in normalized:
        return True
    if "sd in parentheses" in normalized or "sd in brackets" in normalized:
        return True
    if "parentheses described as sd" in normalized:
        return True
    return "ecart type" in normalized or "écart type" in value.lower() or compact == "et"


def _granularity_supported(value: str) -> bool:
    return _granularity_is_numeric(value) or _continuous_granularity_label(value)


def _granularity_is_numeric(value: str) -> bool:
    try:
        _parse_floatish(value or "1")
    except ValueError:
        return False
    return True


def _continuous_granularity_label(value: str) -> bool:
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return normalized in {
        "continuous",
        "continuous_range",
        "continuous_observed_range",
        "observed_range",
        "range_only",
    }


def _arbiter_reason(row: dict[str, str]) -> str:
    if row.get("deterministic_status") == "flag":
        if _deterministic_positive_has_evidence_support(row):
            return "deterministic_math_flag_with_pre_math_qc_approval_and_evidence_support"
        return "deterministic_math_flag_unresolved_after_agentic_review"
    if row.get("deterministic_status") == "invalid_input":
        return row.get("math_message", "invalid_deterministic_math_input")
    return "deterministic_math_did_not_flag"


def _change_score_context(value: str) -> bool:
    return bool(re.search(r"\b(?:change|change from baseline|delta|difference|mean change)\b", value, re.I))


def _candidate_packet_markdown(row: dict[str, str]) -> str:
    return "\n".join(
        [
            f"# Candidate Evidence Packet: {row.get('candidate_id', '')}",
            "",
            "This packet is an input-builder artifact, not a final statistical decision.",
            "",
            f"- Article: `{row.get('article_id', '')}`",
            f"- Outcome: {row.get('outcome_name', '')}",
            f"- Mean: {row.get('mean', '')}",
            f"- SD: {row.get('sd', '')}",
            f"- n: {row.get('n', '')}",
            f"- Bounds: {row.get('scale_lower', '')} to {row.get('scale_upper', '')}",
            f"- Spread label: {row.get('spread_label', '')}",
            f"- Provenance: {row.get('provenance', '')}",
            f"- Snippet: {row.get('snippet', '')}",
            "",
        ]
    )


def _write_role_prompt(prompt_dir: Path, role: str) -> None:
    _validate_role(role)
    prompt_dir.mkdir(parents=True, exist_ok=True)
    (prompt_dir / f"{role}.md").write_text(
        "\n".join(
            [
                f"# {role.replace('_', ' ').title()} Prompt",
                "",
                ROLE_PROMPTS[role],
                "",
                "## Blind-Review Boundary",
                "Do not use answer keys, scoring outputs, prior score summaries, missed/false-positive files, or downstream conclusions.",
                "Lock this role's output before any answer-key comparison.",
                "",
                "## Deterministic Engine Contract",
                DETERMINISTIC_ENGINE_CONTRACT,
                "",
                "## Calibration Lessons To Apply",
                *[f"- {item['lesson']}: {item['instruction']}" for item in CALIBRATION_LESSONS],
                "",
                "## Known Scale Registry",
                "Use registry entries only when the candidate row names the same instrument/domain and no conflicting version is present.",
                *[
                    f"- {item['scale']}: {item['lower']} to {item['upper']}, granularity {item['granularity']}; {item['use_rule']}"
                    for item in KNOWN_SCALE_REGISTRY
                ],
                "",
                "## Role-Specific Rules",
                *[f"- {rule}" for rule in ROLE_SPECIFIC_CALIBRATION_RULES[role]],
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_blind_review_guardrail(output_dir: Path) -> None:
    output_dir.joinpath("BLIND_REVIEW_GUARDRAIL.md").write_text(
        "\n".join(
            [
                "# Blind Review Guardrail",
                "",
                "This packet is for a pre-score role pass. Do not open or search paths containing:",
                "",
                *[f"- `{pattern}`" for pattern in BLIND_REVIEW_FORBIDDEN_PATTERNS],
                "",
                "Allowed inputs are the PDFs, the source manifest, and locked prerequisite stage outputs named in this packet.",
                "If an answer key or score artifact is accidentally surfaced, stop using it and document the contamination.",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_deterministic_engine_contract(output_dir: Path) -> None:
    output_dir.joinpath("DETERMINISTIC_ENGINE_CONTRACT.md").write_text(
        DETERMINISTIC_ENGINE_CONTRACT + "\n",
        encoding="utf-8",
    )


def _write_calibration_lessons(output_dir: Path, role: str) -> None:
    output_dir.joinpath("CALIBRATION_LESSONS.md").write_text(
        "\n".join(
            [
                "# Calibration Lessons",
                "",
                "These are generalizable lessons from prior blind-to-key calibration failures. They are not answer-key rows.",
                "",
                "## Shared Lessons",
                "",
                *[f"- **{item['lesson']}**: {item['instruction']}" for item in CALIBRATION_LESSONS],
                "",
                "## Role-Specific Rules",
                "",
                *[f"- {rule}" for rule in ROLE_SPECIFIC_CALIBRATION_RULES[role]],
                "",
            ]
        ),
        encoding="utf-8",
    )


def _write_known_scale_registry(output_dir: Path) -> None:
    write_csv(output_dir / "KNOWN_SCALE_REGISTRY.csv", KNOWN_SCALE_REGISTRY)
