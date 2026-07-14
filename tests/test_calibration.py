from __future__ import annotations

from pathlib import Path

import pytest

from ahaudit.calibration import score_known_answer_key, score_paper_verdicts
from ahaudit.utils import lock_stage, read_csv, write_csv, write_json


def test_score_known_answer_key_reports_tp_fp_missed_and_clean_failure(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "range_plausibility_error",
                "Reported Mean": "1.00",
                "Reported SD": "2.00",
                "N": "10",
                "Lower Bound": "0",
                "Upper Bound": "2",
                "Granularity": "1",
                "Difficulty": "fixture",
            },
            {
                "Article ID": "article-b",
                "Error ID": "b-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "0.33",
                "Reported SD": "0.50",
                "N": "3",
                "Lower Bound": "0",
                "Upper Bound": "1",
                "Granularity": "1",
                "Difficulty": "fixture",
            },
            {
                "Article ID": "article-clean",
                "Error ID": "clean",
                "Expected Status": "clean",
                "Check Type": "none",
            },
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-1",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "arbiter_classification": "confirmed_range_plausibility_error",
                "triage_classification": "true_statistical_incompatibility",
                "mean": "1.0",
                "sd": "2.0",
                "n": "10",
                "scale_lower": "0",
                "scale_upper": "2",
                "granularity": "1",
            },
            {
                "article_id": "article-clean",
                "candidate_id": "cand-2",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "arbiter_classification": "confirmed_range_plausibility_error",
                "triage_classification": "true_statistical_incompatibility",
                "mean": "1",
                "sd": "2",
                "n": "10",
                "scale_lower": "0",
                "scale_upper": "2",
                "granularity": "1",
            },
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["answer_key_findable"] == "2"
    assert summary["true_positives"] == "1"
    assert summary["missed_findings"] == "1"
    assert summary["false_positives"] == "1"
    assert summary["clean_control_failures"] == "1"
    assert summary["non_sprite_false_positives"] == "0"
    assert summary["deterministic_support_failures"] == "0"
    assert summary["qc_failures"] == "0"
    assert summary["gate_status"] == "fail"
    true_positive = read_csv(output / "true_positives.csv")[0]
    false_positive = read_csv(output / "false_positives.csv")[0]
    assert true_positive["sd_reported_text"] == "2.00"
    assert true_positive["observed_sd_reported_text"] == "2.0"
    assert false_positive["sd_reported_text"] == "2"


def test_score_paper_verdicts_reports_tp_tn_fp_fn(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "paper_score_run"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        run_root / "blind_workspace" / "source_manifest.csv",
        [
            {"article_id": "article-a", "title": "A"},
            {"article_id": "article-b", "title": "B"},
            {"article_id": "article-c", "title": "C"},
            {"article_id": "article-d", "title": "D"},
        ],
    )
    final_dir = run_root / "agentic_final_lock"
    write_csv(
        final_dir / "locked_manuscript_database.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "a-flag",
                "final_classification": "confirmed_range_plausibility_error",
                "arbiter_classification": "confirmed_range_plausibility_error",
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "mean": "1",
                "sd": "2",
                "n": "10",
                "scale_lower": "0",
                "scale_upper": "2",
            },
            {
                "article_id": "article-b",
                "candidate_id": "b-clean",
                "final_classification": "no_error_detected",
                "arbiter_classification": "no_error_detected",
                "deterministic_status": "clean",
            },
            {
                "article_id": "article-d",
                "candidate_id": "d-flag",
                "final_classification": "confirmed_sprite_error",
                "arbiter_classification": "confirmed_sprite_error",
                "deterministic_status": "flag",
                "check_type": "sprite_error",
                "mean": "0.33",
                "sd": "0.50",
                "n": "3",
                "scale_lower": "0",
                "scale_upper": "1",
            },
        ],
    )
    write_json(final_dir / "agentic_final_lock_manifest.json", {"schema_version": "agentic_final_lock_v2"})
    lock_stage(run_root, "agentic_final_lock", final_dir)
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {"Article ID": "article-a", "Expected Status": "find", "Check Type": "range_plausibility_error"},
            {"Article ID": "article-b", "Expected Status": "clean"},
            {"Article ID": "article-c", "Expected Status": "find", "Check Type": "sprite_error"},
            {"Article ID": "article-d", "Expected Status": "clean"},
        ],
    )

    output = score_paper_verdicts(
        tmp_path,
        run_id="paper_score_run",
        answer_key_dir=answer_key_dir,
        require_protocol=False,
    )
    summary = {row["metric"]: row["value"] for row in read_csv(output / "paper_level_scoring_summary.csv")}

    assert summary["true_positives"] == "1"
    assert summary["true_negatives"] == "1"
    assert summary["false_positives"] == "1"
    assert summary["false_negatives"] == "1"
    assert summary["accuracy"] == "0.500"
    assert read_csv(output / "missed_error_papers.csv")[0]["article_id"] == "article-c"
    assert read_csv(output / "false_alarm_papers.csv")[0]["article_id"] == "article-d"


def test_score_known_answer_key_canonicalizes_fresh_agent_confirmed_rows(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "22.65",
                "Reported SD": "0.13",
                "N": "306",
                "Lower Bound": "0",
                "Upper Bound": "30",
                "Granularity": "1",
            }
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "deterministic_status": "flag",
                "deterministic_method": "exact_discrete",
                "pre_math_qc_status": "approved",
                "arbiter_decision": "confirmed",
                "mean_text": "22.65",
                "sd_text": "0.13",
                "n": "306",
                "scale_lower": "0",
                "scale_upper": "30",
                "granularity": "1",
            }
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["ai_flags"] == "1"
    assert summary["true_positives"] == "1"
    assert summary["missed_findings"] == "0"
    assert summary["gate_status"] == "pass"


def test_score_known_answer_key_counts_deterministic_confirmation_aliases(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "3.89",
                "Reported SD": "0.30",
                "N": "19",
                "Lower Bound": "1",
                "Upper Bound": "7",
                "Granularity": "1",
            },
            {
                "Article ID": "article-b",
                "Error ID": "b-1",
                "Expected Status": "find",
                "Check Type": "range_plausibility_error",
                "Reported Mean": "5.57",
                "Reported SD": "4.04",
                "N": "346",
                "Lower Bound": "0",
                "Upper Bound": "10",
                "Granularity": "1",
            },
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "check_type": "sprite_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved_for_deterministic_math",
                "arbiter_final_classification": "confirmed_source_supported_deterministic_math_error",
                "arbiter_decision": "carry_forward_confirmed_error",
                "mean_reported_text": "3.89",
                "sd_reported_text": "0.30",
                "n": "19",
                "scale_lower": "1",
                "scale_upper": "7",
                "granularity": "1",
            },
            {
                "article_id": "article-b",
                "candidate_id": "cand-b",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "arbiter_classification": "confirmed_deterministic_issue",
                "mean_reported_text": "5.57",
                "sd_reported_text": "4.04",
                "n": "346",
                "scale_lower": "0",
                "scale_upper": "10",
                "granularity": "1",
            },
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["ai_flags"] == "2"
    assert summary["true_positives"] == "2"
    assert summary["missed_findings"] == "0"
    assert summary["qc_failures"] == "0"
    assert summary["gate_status"] == "pass"


def test_score_known_answer_key_matches_positive_check_family_aliases(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "1.20",
                "Reported SD": "1.10",
                "N": "12",
                "Lower Bound": "0",
                "Upper Bound": "3",
            },
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "final_classification": "confirmed_range_plausibility_error",
                "mean": "1.20",
                "sd": "1.10",
                "n": "12",
                "scale_lower": "0",
                "scale_upper": "3",
            },
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["true_positives"] == "1"
    assert summary["missed_findings"] == "0"
    assert summary["false_positives"] == "0"
    assert summary["gate_status"] == "pass"


def test_score_known_answer_key_enriches_post_review_deterministic_results(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_post_review"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "range_plausibility_error",
                "Reported Mean": "0.50",
                "Reported SD": "1.00",
                "N": "10",
                "Lower Bound": "0",
                "Upper Bound": "1",
                "Granularity": "1",
            }
        ],
    )
    write_csv(
        run_root / "agentic_final_lock" / "locked_manuscript_database.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "post-cand",
                "final_classification": "confirmed_range_plausibility_error",
            }
        ],
    )
    write_csv(
        run_root / "post_review_deterministic_math" / "deterministic_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "post-cand",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "mean_reported_text": "0.50",
                "sd_reported_text": "1.00",
                "n": "10",
                "scale_lower": "0",
                "scale_upper": "1",
                "granularity": "1",
            }
        ],
    )
    write_json(
        run_root / "agentic_final_lock" / "agentic_final_lock_manifest.json",
        {"schema_version": "agentic_final_lock_v2"},
    )

    output = score_known_answer_key(tmp_path, run_id="run_post_review", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["ai_flags"] == "1"
    assert summary["true_positives"] == "1"
    assert summary["missed_findings"] == "0"
    assert summary["gate_status"] == "pass"


def test_score_known_answer_key_normalizes_imported_agent_alias_fields(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "2.41",
                "Reported SD": ".74",
                "N": "32",
                "Lower Bound": "1",
                "Upper Bound": "7",
                "Granularity": "1",
            },
            {
                "Article ID": "article-b",
                "Error ID": "b-1",
                "Expected Status": "find",
                "Check Type": "range_plausibility_error",
                "Reported Mean": "0.40",
                "Reported SD": "4.10",
                "N": "30",
                "Lower Bound": "0",
                "Upper Bound": "4",
                "Granularity": "1",
            },
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "check_type": "",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "arbiter_decision": "confirmed_sprite_error",
                "reported_mean": "2.41",
                "reported_sd": ".74",
                "n": "32",
                "lower_bound": "1",
                "upper_bound": "7",
                "granularity": "1",
            },
            {
                "article_id": "article-b",
                "candidate_id": "cand-b",
                "check_type": "strict_range_plausibility",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "final_classification": "confirmed_range_plausibility_error",
                "reported_mean": "0.40",
                "reported_sd": "4.10",
                "n": "30",
                "bounds_lower": "0",
                "bounds_upper": "4",
                "granularity": "continuous_observed_range",
            },
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}
    true_positives = read_csv(output / "true_positives.csv")

    assert summary["ai_flags"] == "2"
    assert summary["true_positives"] == "2"
    assert summary["missed_findings"] == "0"
    assert summary["false_positives"] == "0"
    assert summary["gate_status"] == "pass"
    assert true_positives[0]["observed_mean_reported_text"] == "2.41"
    assert true_positives[0]["observed_sd_reported_text"] == ".74"


def test_score_known_answer_key_enriches_deterministic_rows_by_article_scoped_candidate_id(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "2.41",
                "Reported SD": ".74",
                "N": "32",
                "Lower Bound": "1",
                "Upper Bound": "7",
            },
        ],
    )
    write_csv(
        run_root / "deterministic_math" / "deterministic_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "C015",
                "check_type": "sprite_error",
                "deterministic_status": "flag",
                "mean_reported_text": "2.41",
                "sd_reported_text": ".74",
                "n": "32",
                "scale_lower": "1",
                "scale_upper": "7",
            },
            {
                "article_id": "article-b",
                "candidate_id": "C015",
                "check_type": "clean",
                "deterministic_status": "clean",
                "mean_reported_text": "15.38",
                "sd_reported_text": "13.27",
                "n": "32",
                "scale_lower": "0",
                "scale_upper": "60",
            },
        ],
    )
    write_csv(
        run_root / "arbiter" / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "C015",
                "deterministic_status": "flag",
                "arbiter_classification": "confirmed_sprite_error",
                "reported_mean": "2.41",
                "reported_sd": ".74",
                "n": "32",
                "bounds_lower": "1",
                "bounds_upper": "7",
            }
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}
    true_positive = read_csv(output / "true_positives.csv")[0]

    assert summary["true_positives"] == "1"
    assert summary["false_positives"] == "0"
    assert summary["deterministic_support_failures"] == "0"
    assert true_positive["observed_mean_reported_text"] == "2.41"


def test_score_known_answer_key_filters_to_combined_reader_article_inventory(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "1",
                "Reported SD": "1",
                "N": "4",
                "Lower Bound": "0",
                "Upper Bound": "2",
            },
            {
                "Article ID": "article-out-of-run",
                "Error ID": "outside-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "9",
                "Reported SD": "9",
                "N": "9",
                "Lower Bound": "0",
                "Upper Bound": "10",
            },
        ],
    )
    write_csv(run_root / "reader_pass" / "candidate_outcome_inventory.csv", [{"article_id": "article-a"}])
    write_csv(
        run_root / "arbiter" / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "check_type": "sprite_error",
                "deterministic_status": "flag",
                "pre_math_qc_status": "approved",
                "arbiter_classification": "confirmed_sprite_error",
                "triage_classification": "true_statistical_incompatibility",
                "mean": "1",
                "sd": "1",
                "n": "4",
                "scale_lower": "0",
                "scale_upper": "2",
            }
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["answer_key_findable"] == "1"
    assert summary["answer_key_out_of_run"] == "1"
    assert summary["true_positives"] == "1"
    assert summary["deterministic_support_failures"] == "0"


def test_score_known_answer_key_gate_fails_for_positive_without_deterministic_support(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(
        answer_key_dir / "answer_key.csv",
        [
            {
                "Article ID": "article-a",
                "Error ID": "a-1",
                "Expected Status": "find",
                "Check Type": "sprite_error",
                "Reported Mean": "0.33",
                "Reported SD": "0.50",
                "N": "3",
                "Lower Bound": "0",
                "Upper Bound": "1",
            },
        ],
    )
    write_csv(
        run_root / "arbiter_results.csv",
        [
            {
                "article_id": "article-a",
                "candidate_id": "cand-a",
                "check_type": "p_value_error",
                "deterministic_status": "clean",
                "pre_math_qc_status": "rejected",
                "arbiter_classification": "confirmed_sprite_error",
                "triage_classification": "true_statistical_incompatibility",
                "mean": "0.33",
                "sd": "0.50",
                "n": "3",
                "scale_lower": "0",
                "scale_upper": "1",
            }
        ],
    )

    output = score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir, require_protocol=False)
    summary = {row["metric"]: row["value"] for row in read_csv(output / "scoring_summary.csv")}

    assert summary["non_sprite_false_positives"] == "1"
    assert summary["deterministic_support_failures"] == "1"
    assert summary["qc_failures"] == "1"
    assert summary["gate_status"] == "fail"


def test_score_known_answer_key_refuses_protocol_invalid_run(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_score" / "arbiter"
    answer_key_dir = tmp_path / "answer_keys"
    write_csv(answer_key_dir / "answer_key.csv", [{"Article ID": "article-a", "Expected Status": "clean"}])
    write_csv(run_root / "arbiter_results.csv", [])

    with pytest.raises(ValueError, match="Agentic protocol validation failed"):
        score_known_answer_key(tmp_path, run_id="run_score", answer_key_dir=answer_key_dir)
