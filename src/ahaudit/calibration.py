from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path

from ahaudit.utils import read_csv, read_json, write_csv, write_json
from ahaudit.workflow import build_paper_verdicts, repo_paths, require_agentic_protocol

POSITIVE_CLASSES = {"confirmed_sprite_error", "confirmed_range_plausibility_error"}
POSITIVE_CHECKS = {"sprite_error", "range_plausibility_error"}


def score_known_answer_key(
    root: Path,
    *,
    run_id: str,
    answer_key_dir: Path,
    output_dir: Path | None = None,
    require_protocol: bool = True,
) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    if require_protocol:
        require_agentic_protocol(root, run_id)
    arbiter_path = run_root / "arbiter" / "arbiter_results.csv"
    final_lock_path = _usable_final_lock_path(run_root)
    observed_path = final_lock_path if final_lock_path.exists() else arbiter_path
    if not observed_path.exists():
        raise FileNotFoundError(f"Agentic results not found: {observed_path}")
    key_path = answer_key_dir / "answer_key.csv"
    if not key_path.exists():
        raise FileNotFoundError(f"Answer key not found: {key_path}")

    out = output_dir or run_root / "known_answer_key_score"
    out.mkdir(parents=True, exist_ok=True)
    keys = read_csv(key_path)
    observed = read_csv(observed_path)
    deterministic_index = _deterministic_index(run_root)
    run_article_ids = _run_article_ids(run_root)
    normalized_keys = [_normalize_key(row) for row in keys]
    out_of_run_keys: list[dict[str, str]] = []
    if run_article_ids:
        scoring_keys = []
        for row in normalized_keys:
            if row.get("article_id", "") in run_article_ids:
                scoring_keys.append(row)
            else:
                out_of_run_keys.append(row)
    else:
        scoring_keys = normalized_keys
    findable = [row for row in scoring_keys if row.get("expected_status") == "find"]
    clean_controls = [row["article_id"] for row in scoring_keys if row.get("expected_status") == "clean"]
    positives = [
        normalized
        for row in observed
        if _is_observed_positive(row)
        for normalized in [_normalize_observed(row, deterministic_index)]
    ]

    true_positives: list[dict[str, str]] = []
    missed: list[dict[str, str]] = []
    duplicate_flags: list[dict[str, str]] = []
    used_positive_indexes: set[int] = set()
    for expected in findable:
        matches = [
            (index, row)
            for index, row in enumerate(positives)
            if index not in used_positive_indexes and _matches(expected, row)
        ]
        if not matches:
            missed.append(expected)
            continue
        first_index, first = matches[0]
        used_positive_indexes.add(first_index)
        true_positives.append(
            {
                **expected,
                "observed_candidate_id": first.get("candidate_id", ""),
                "observed_mean_reported_text": first.get("mean_reported_text", ""),
                "observed_sd_reported_text": first.get("sd_reported_text", ""),
            }
        )
        for duplicate_index, duplicate in matches[1:]:
            used_positive_indexes.add(duplicate_index)
            duplicate_flags.append({**duplicate, "matched_error_id": expected.get("error_id", "")})

    false_positives = [
        row
        for index, row in enumerate(positives)
        if index not in used_positive_indexes and not _matches_any(row, findable)
    ]
    clean_failures = [
        row for row in positives if _normalize_article(row.get("article_id", "")) in clean_controls
    ]
    non_sprite_false_positives = [
        row for row in positives if row.get("check_type", "") not in POSITIVE_CHECKS
    ]
    deterministic_support_failures = [
        row
        for row in positives
        if row.get("deterministic_status", "") != "flag" or row.get("check_type", "") not in POSITIVE_CHECKS
    ]
    qc_failures = [
        row for row in positives if row.get("pre_math_qc_status", "") and not _is_approved_qc_status(row)
    ]
    precision = _ratio(len(true_positives), len(true_positives) + len(false_positives))
    recall = _ratio(len(true_positives), len(findable))
    gate_status = (
        "pass"
        if not missed
        and not false_positives
        and not duplicate_flags
        and not clean_failures
        and not non_sprite_false_positives
        and not deterministic_support_failures
        and not qc_failures
        else "fail"
    )

    summary = [
        {"metric": "answer_key_findable", "value": str(len(findable))},
        {"metric": "answer_key_out_of_run", "value": str(len(out_of_run_keys))},
        {"metric": "ai_flags", "value": str(len(positives))},
        {"metric": "true_positives", "value": str(len(true_positives))},
        {"metric": "missed_findings", "value": str(len(missed))},
        {"metric": "false_positives", "value": str(len(false_positives))},
        {"metric": "duplicate_flags", "value": str(len(duplicate_flags))},
        {"metric": "clean_controls", "value": str(len(clean_controls))},
        {"metric": "clean_control_failures", "value": str(len(clean_failures))},
        {"metric": "non_sprite_false_positives", "value": str(len(non_sprite_false_positives))},
        {"metric": "deterministic_support_failures", "value": str(len(deterministic_support_failures))},
        {"metric": "qc_failures", "value": str(len(qc_failures))},
        {"metric": "precision", "value": precision},
        {"metric": "recall", "value": recall},
        {"metric": "gate_status", "value": gate_status},
    ]
    write_csv(out / "scoring_summary.csv", summary)
    write_csv(out / "true_positives.csv", true_positives)
    write_csv(out / "missed_findings.csv", missed)
    write_csv(out / "false_positives.csv", false_positives)
    write_csv(out / "duplicate_flags.csv", duplicate_flags)
    write_csv(out / "clean_control_failures.csv", clean_failures)
    write_csv(out / "non_sprite_false_positives.csv", non_sprite_false_positives)
    write_csv(out / "deterministic_support_failures.csv", deterministic_support_failures)
    write_csv(out / "qc_failures.csv", qc_failures)
    write_csv(out / "out_of_run_answer_key_rows.csv", out_of_run_keys)
    write_csv(out / "article_performance.csv", _article_performance(findable, true_positives, missed, false_positives))
    write_json(
        out / "scoring_manifest.json",
        {
            "run_id": run_id,
            "answer_key_dir": str(answer_key_dir),
            "observed_results": str(observed_path),
            "arbiter_results": str(arbiter_path),
            "gate_status": gate_status,
        },
    )
    return out


def score_paper_verdicts(
    root: Path,
    *,
    run_id: str,
    answer_key_dir: Path,
    output_dir: Path | None = None,
    require_protocol: bool = True,
) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    if require_protocol:
        require_agentic_protocol(root, run_id)
    key_path = answer_key_dir / "answer_key.csv"
    if not key_path.exists():
        raise FileNotFoundError(f"Answer key not found: {key_path}")
    verdict_dir = run_root / "paper_verdicts"
    if not (verdict_dir / "paper_verdicts.csv").exists():
        verdict_dir = build_paper_verdicts(root, run_id)
    verdicts = read_csv(verdict_dir / "paper_verdicts.csv")
    if not verdicts:
        raise FileNotFoundError(f"Paper verdicts not found: {verdict_dir / 'paper_verdicts.csv'}")

    normalized_keys = [_normalize_key(row) for row in read_csv(key_path)]
    run_article_ids = {_normalize_article(row.get("article_id", "")) for row in verdicts if row.get("article_id", "")}
    findable_articles = {
        row["article_id"]
        for row in normalized_keys
        if row.get("expected_status") == "find" and row.get("article_id") in run_article_ids
    }
    rows: list[dict[str, str]] = []
    true_positives: list[dict[str, str]] = []
    true_negatives: list[dict[str, str]] = []
    false_positives: list[dict[str, str]] = []
    false_negatives: list[dict[str, str]] = []
    unsupported: list[dict[str, str]] = []
    for verdict in verdicts:
        article_id = _normalize_article(verdict.get("article_id", ""))
        truth = "positive" if article_id in findable_articles else "negative"
        predicted = _paper_prediction(verdict.get("verdict", ""))
        scored = {
            **verdict,
            "truth": truth,
            "prediction": predicted,
            "paper_score": "",
        }
        if predicted == "unsupported":
            scored["paper_score"] = "unsupported"
            unsupported.append(scored)
        elif truth == "positive" and predicted == "positive":
            scored["paper_score"] = "TP"
            true_positives.append(scored)
        elif truth == "negative" and predicted == "negative":
            scored["paper_score"] = "TN"
            true_negatives.append(scored)
        elif truth == "negative" and predicted == "positive":
            scored["paper_score"] = "FP"
            false_positives.append(scored)
        elif truth == "positive" and predicted == "negative":
            scored["paper_score"] = "FN"
            false_negatives.append(scored)
        rows.append(scored)

    out = output_dir or run_root / "paper_level_score"
    out.mkdir(parents=True, exist_ok=True)
    supported_total = len(true_positives) + len(true_negatives) + len(false_positives) + len(false_negatives)
    summary = [
        {"metric": "paper_truth_positives", "value": str(len(findable_articles))},
        {"metric": "paper_truth_negatives", "value": str(len(run_article_ids - findable_articles))},
        {"metric": "paper_predicted_unsupported", "value": str(len(unsupported))},
        {"metric": "true_positives", "value": str(len(true_positives))},
        {"metric": "true_negatives", "value": str(len(true_negatives))},
        {"metric": "false_positives", "value": str(len(false_positives))},
        {"metric": "false_negatives", "value": str(len(false_negatives))},
        {"metric": "accuracy", "value": _ratio(len(true_positives) + len(true_negatives), supported_total)},
        {"metric": "paper_level_sensitivity", "value": _ratio(len(true_positives), len(true_positives) + len(false_negatives))},
        {"metric": "paper_level_specificity", "value": _ratio(len(true_negatives), len(true_negatives) + len(false_positives))},
    ]
    confusion = [
        {"truth": "positive", "predicted_positive": str(len(true_positives)), "predicted_negative": str(len(false_negatives))},
        {"truth": "negative", "predicted_positive": str(len(false_positives)), "predicted_negative": str(len(true_negatives))},
    ]
    write_csv(out / "paper_level_scoring_summary.csv", summary)
    write_csv(out / "paper_level_confusion_matrix.csv", confusion)
    write_csv(out / "paper_level_verdicts_scored.csv", rows)
    write_csv(out / "missed_error_papers.csv", false_negatives)
    write_csv(out / "false_alarm_papers.csv", false_positives)
    write_csv(out / "unsupported_papers.csv", unsupported)
    write_json(
        out / "paper_level_scoring_manifest.json",
        {
            "run_id": run_id,
            "answer_key_dir": str(answer_key_dir),
            "paper_verdicts": str(verdict_dir / "paper_verdicts.csv"),
            "supported_scoring_denominator": supported_total,
        },
    )
    return out


def _paper_prediction(verdict: str) -> str:
    if verdict == "yes_sprite_error_found":
        return "positive"
    if verdict == "unsupported_source_or_evidence":
        return "unsupported"
    return "negative"


def _usable_final_lock_path(run_root: Path) -> Path:
    path = run_root / "agentic_final_lock" / "locked_manuscript_database.csv"
    manifest = run_root / "agentic_final_lock" / "agentic_final_lock_manifest.json"
    if not path.exists() or not manifest.exists():
        return Path("__missing_final_lock__")
    try:
        payload = read_json(manifest)
    except Exception:
        return Path("__missing_final_lock__")
    if payload.get("schema_version") != "agentic_final_lock_v2":
        return Path("__missing_final_lock__")
    return path


def _normalize_key(row: dict[str, str]) -> dict[str, str]:
    reported_mean = _first_value(row, "Reported Mean", "mean_reported_text", "reported_mean_text", "mean")
    reported_sd = _first_value(row, "Reported SD", "sd_reported_text", "reported_sd_text", "sd")
    return {
        "article_id": _normalize_article(_article_id(row)),
        "expected_status": _expected_status(row),
        "error_id": row.get("Error ID", row.get("error_id", "")),
        "check_type": _canonical_positive_check_type(row.get("Check Type", row.get("check_type", ""))),
        "mean": _number(reported_mean),
        "mean_reported_text": reported_mean,
        "sd": _number(reported_sd),
        "sd_reported_text": reported_sd,
        "n": _number(row.get("N", row.get("n", ""))),
        "scale_lower": _number(row.get("Lower Bound", row.get("lower_bound", ""))),
        "scale_upper": _number(row.get("Upper Bound", row.get("upper_bound", ""))),
        "granularity": _number(row.get("Granularity", row.get("granularity", ""))),
        "evidence": row.get("Evidence", row.get("evidence", "")),
        "difficulty": row.get("Difficulty", row.get("difficulty", "")),
    }


def _normalize_observed(
    row: dict[str, str],
    deterministic_index: dict[str, dict[str, dict[str, str]]] | None = None,
) -> dict[str, str]:
    if deterministic_index:
        row = _enrich_observed_with_deterministic(row, deterministic_index)
    reported_mean = _first_value(
        row,
        "mean_reported_text",
        "reported_mean_text",
        "reported_mean",
        "math_mean_text",
        "mean_text",
        "mean",
    )
    reported_sd = _first_value(
        row,
        "sd_reported_text",
        "reported_sd_text",
        "reported_sd",
        "math_sd_text",
        "sd_text",
        "sd",
    )
    check_type = _observed_check_type(row)
    arbiter_classification = _observed_arbiter_classification(row, check_type)
    return {
        "article_id": _normalize_article(row.get("article_id", row.get("Article ID", ""))),
        "candidate_id": row.get("candidate_id", ""),
        "check_type": check_type,
        "mean": _number(reported_mean),
        "mean_reported_text": reported_mean,
        "sd": _number(reported_sd),
        "sd_reported_text": reported_sd,
        "n": _number(row.get("n", "")),
        "scale_lower": _number(_first_value(row, "scale_lower", "lower_bound", "bounds_lower")),
        "scale_upper": _number(_first_value(row, "scale_upper", "upper_bound", "bounds_upper")),
        "granularity": _number(row.get("granularity", "")),
        "deterministic_status": row.get("deterministic_status", ""),
        "pre_math_qc_status": row.get("pre_math_qc_status", ""),
        "arbiter_classification": arbiter_classification,
        "triage_classification": row.get("triage_classification", ""),
        "snippet": row.get("snippet", ""),
    }


def _deterministic_index(run_root: Path) -> dict[str, dict[str, dict[str, str]]]:
    by_candidate: dict[str, dict[str, str]] = {}
    by_signature: dict[str, dict[str, str]] = {}
    for path in [
        run_root / "deterministic_math" / "deterministic_results.csv",
        run_root / "post_review_deterministic_math" / "deterministic_results.csv",
    ]:
        if not path.exists():
            continue
        for row in read_csv(path):
            candidate_id = row.get("candidate_id", "").strip()
            if candidate_id:
                by_candidate[_article_candidate_key(row)] = row
            signature = _row_signature(row)
            if signature and signature not in by_signature:
                by_signature[signature] = row
    return {"candidate": by_candidate, "signature": by_signature}


def _enrich_observed_with_deterministic(
    row: dict[str, str],
    deterministic_index: dict[str, dict[str, dict[str, str]]],
) -> dict[str, str]:
    match = deterministic_index["candidate"].get(_article_candidate_key(row))
    if not match:
        signature = _row_signature(row)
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
        if not str(enriched.get(field, "")).strip() and str(match.get(field, "")).strip():
            enriched[field] = match[field]
    return enriched


def _row_signature(row: dict[str, str]) -> str:
    article_id = _normalize_article(row.get("article_id", row.get("Article ID", "")))
    mean = _number(
        _first_value(row, "mean_reported_text", "reported_mean_text", "reported_mean", "math_mean_text", "mean_text", "mean")
    )
    sd = _number(_first_value(row, "sd_reported_text", "reported_sd_text", "reported_sd", "math_sd_text", "sd_text", "sd"))
    n = _number(row.get("n", ""))
    lower = _number(_first_value(row, "scale_lower", "lower_bound", "bounds_lower"))
    upper = _number(_first_value(row, "scale_upper", "upper_bound", "bounds_upper"))
    if not all([article_id, mean, sd, n, lower, upper]):
        return ""
    return "|".join([article_id, mean, sd, n, lower, upper])


def _article_candidate_key(row: dict[str, str]) -> str:
    article_id = _normalize_article(row.get("article_id", row.get("Article ID", "")))
    candidate_id = row.get("candidate_id", "").strip()
    if not article_id or not candidate_id:
        return ""
    return f"{article_id}|{candidate_id}"


def _first_value(row: dict[str, str], *fields: str) -> str:
    for field in fields:
        value = row.get(field, "")
        if str(value).strip():
            return str(value).strip()
    return ""


def _expected_status(row: dict[str, str]) -> str:
    return row.get("Expected Status", row.get("expected_status", "")).strip().lower()


def _article_id(row: dict[str, str]) -> str:
    return row.get("Article ID", row.get("article_id", ""))


def _normalize_article(value: str) -> str:
    return value.strip().lower().replace("_", "-")


def _run_article_ids(run_root: Path) -> set[str]:
    simple_manifest = run_root / "blind_workspace" / "source_manifest.csv"
    if simple_manifest.exists():
        simple_ids = {
            _normalize_article(row.get("article_id", ""))
            for row in read_csv(simple_manifest)
            if row.get("article_id", "")
        }
        if simple_ids:
            return simple_ids
    reader_dir = run_root / "reader_pass"
    if not reader_dir.exists():
        return set()
    ids: set[str] = set()
    for path in reader_dir.iterdir():
        if path.is_dir() and (path / "article_evidence_map.json").exists():
            ids.add(_normalize_article(path.name))
    for filename in ["candidate_outcome_inventory.csv", "table_inventory.csv", "scale_inventory.csv"]:
        csv_path = reader_dir / filename
        if not csv_path.exists():
            continue
        for row in read_csv(csv_path):
            article_id = row.get("article_id", "")
            if article_id:
                ids.add(_normalize_article(article_id))
    return ids


def _number(value: str) -> str:
    text = (
        str(value)
        .replace("–", "-")
        .replace("—", "-")
        .replace("−", "-")
        .replace("‑", "-")
        .replace("\u00a0", " ")
        .replace(",", "")
        .strip()
    )
    if not text:
        return ""
    try:
        normalized = Decimal(text)
    except InvalidOperation:
        return text.lower()
    return format(normalized.normalize(), "f")


def _is_observed_positive(row: dict[str, str]) -> bool:
    check_type = _observed_check_type(row)
    classification = _observed_arbiter_classification(row, check_type)
    return classification in POSITIVE_CLASSES or (
        check_type in POSITIVE_CHECKS and row.get("triage_classification") == "true_statistical_incompatibility"
    )


def _observed_check_type(row: dict[str, str]) -> str:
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


def _observed_arbiter_classification(row: dict[str, str], check_type: str) -> str:
    for field in [
        "final_classification",
        "arbiter_classification",
        "arbiter_final_classification",
        "secondary_review_classification",
        "recommended_classification",
    ]:
        classification = row.get(field, "").strip()
        if classification in POSITIVE_CLASSES:
            return classification
    if _row_confirms_positive(row, check_type):
        if check_type == "sprite_error":
            return "confirmed_sprite_error"
        return "confirmed_range_plausibility_error"
    return row.get("arbiter_classification", "").strip()


def _row_confirms_positive(row: dict[str, str], check_type: str) -> bool:
    if row.get("deterministic_status") != "flag" or check_type not in POSITIVE_CHECKS:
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
    return any(
        row.get(field, "").strip().lower() in positive_values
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
    )


def _is_approved_qc_status(row: dict[str, str]) -> bool:
    status = row.get("pre_math_qc_status", "").strip().lower()
    return status in {
        "approved",
        "revised",
        "approved_for_math",
        "approved_for_deterministic_math",
        "qc_approved",
        "pre_math_qc_approved",
    }


def _matches(expected: dict[str, str], observed: dict[str, str]) -> bool:
    if expected["article_id"] != observed["article_id"]:
        return False
    if (
        expected["check_type"]
        and observed["check_type"]
        and expected["check_type"] != observed["check_type"]
        and (expected["check_type"] not in POSITIVE_CHECKS or observed["check_type"] not in POSITIVE_CHECKS)
    ):
        return False
    fields = ["mean", "sd", "n", "scale_lower", "scale_upper"]
    return all(not expected[field] or expected[field] == observed[field] for field in fields)


def _matches_any(observed: dict[str, str], expected_rows: list[dict[str, str]]) -> bool:
    return any(_matches(expected, observed) for expected in expected_rows)


def _ratio(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "1.000"
    return f"{numerator / denominator:.3f}"


def _article_performance(
    findable: list[dict[str, str]],
    true_positives: list[dict[str, str]],
    missed: list[dict[str, str]],
    false_positives: list[dict[str, str]],
) -> list[dict[str, str]]:
    article_ids = sorted(
        {
            row.get("article_id", "")
            for rows in [findable, true_positives, missed, false_positives]
            for row in rows
            if row.get("article_id")
        }
    )
    return [
        {
            "article_id": article_id,
            "expected_findable": str(sum(1 for row in findable if row.get("article_id") == article_id)),
            "true_positives": str(sum(1 for row in true_positives if row.get("article_id") == article_id)),
            "missed_findings": str(sum(1 for row in missed if row.get("article_id") == article_id)),
            "false_positives": str(sum(1 for row in false_positives if row.get("article_id") == article_id)),
        }
        for article_id in article_ids
    ]
