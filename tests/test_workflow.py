from __future__ import annotations

from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from ahaudit.utils import lock_stage, read_csv, read_json, sha256_file, write_csv, write_json
from ahaudit.workflow import (
    CANDIDATE_HEADERS,
    DETERMINISTIC_ENGINE_CONTRACT,
    _candidate_inventory,
    _known_scale_from_line,
    _normalize_pre_math_row,
    _paper_negative_reason,
    _pre_math_approval,
    _scale_inventory,
    _simple_math_input_approval,
    advance_agent_stage,
    build_agent_job_prompt,
    build_paper_verdicts,
    claim_next_agent_job,
    claim_next_simple_job,
    finalize_agentic_lock,
    finalize_simple_agentic_lock,
    import_agent_job_output,
    import_agent_output,
    import_simple_agent_output,
    ingest_corpus,
    next_agent_job,
    orchestration_status,
    prepare_agent_packets,
    prepare_agentic_run,
    prepare_simple_agentic_run,
    record_agent_spawn,
    run_arbiter,
    run_deterministic_math,
    run_input_builder_pass,
    run_math_triage,
    run_pre_math_qc,
    run_reader_pass,
    run_scaffold_draft,
    run_secondary_agentic_review,
    run_simple_deterministic_math,
    validate_agentic_protocol,
    validate_simple_agentic_run,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_pdf(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(path))
    y = 760
    for line in lines:
        pdf.drawString(72, y, line)
        y -= 18
    pdf.save()


def _candidate_row(candidate_id: str, **overrides: str) -> dict[str, str]:
    row = {
        "candidate_id": candidate_id,
        "article_id": "article-1",
        "outcome_name": "Vasomotor score",
        "arm": "treatment",
        "timepoint": "week 8",
        "mean": "1.00",
        "sd": "1.00",
        "n": "10",
        "scale_lower": "0",
        "scale_upper": "2",
        "granularity": "1",
        "spread_label": "sd",
        "page": "1",
        "table_id": "table_1",
        "line": "5",
        "snippet": "Values are mean (SD). Vasomotor score 1.00 (1.00)",
        "provenance": "page=1;line=5",
        "support_status": "candidate",
        "support_reason": "",
        "input_status": "ready_for_qc",
        "input_qc_reason": "all_required_fields_supported",
    }
    row.update(overrides)
    return row


def _write_attestation(
    path: Path,
    role: str,
    article_ids: list[str] | None = None,
    pdf_hashes: dict[str, str] | None = None,
    prompt_hash: str = "fixture-prompt-hash",
    dependency_lock_hashes: dict[str, str] | None = None,
) -> None:
    write_json(
        path / "agent_attestation.json",
        {
            "role": role,
            "article_ids": article_ids or ["article-1"],
            "allowed_inputs_used": ["blind PDF and locked prior role outputs"],
            "forbidden_inputs_not_used": True,
            "forbidden_inputs_used": [],
            "prompt_hash": prompt_hash,
            "output_hash": "fixture-output-hash",
            "pdf_hashes": pdf_hashes or {},
            "dependency_lock_hashes": dependency_lock_hashes or {},
            "model": "codex-fixture",
            "settings": {"reasoning": "fixture"},
            "timestamp": "2026-07-10T00:00:00+00:00",
            "fresh_context": True,
        },
    )


def _write_role_payload(
    path: Path,
    role: str,
    article_ids: list[str] | None = None,
    *,
    prompt_hash: str = "fixture-prompt-hash",
    pdf_hashes: dict[str, str] | None = None,
    dependency_lock_hashes: dict[str, str] | None = None,
) -> None:
    article_ids = article_ids or ["article-1"]
    path.mkdir(parents=True, exist_ok=True)
    row = _candidate_row(
        "codex_cand",
        article_id=article_ids[0],
        agent_review_status="codex_agent_locked",
        source_role=f"{role}_agent",
        pre_math_qc_status="approved",
        deterministic_status="flag",
        check_type="range_plausibility_error",
        triage_classification="true_statistical_incompatibility",
        arbiter_classification="confirmed_range_plausibility_error",
    )
    if role == "full_paper_reader":
        write_json(path / "article_evidence_map.json", {"articles": article_ids, "status": "codex_locked"})
        write_csv(path / "table_inventory.csv", [{"article_id": article_ids[0], "table_id": "table_1", "page": "1"}])
        write_csv(path / "scale_inventory.csv", [{"article_id": article_ids[0], "scale_id": "scale_1", "lower_bound": "0", "upper_bound": "2"}])
        write_csv(path / "candidate_outcome_inventory.csv", [row], CANDIDATE_HEADERS)
        (path / "uncertainty_notes.md").write_text("No unsupported assumptions.\n", encoding="utf-8")
    elif role == "statistical_input_builder":
        write_csv(path / "candidate_input.csv", [row], [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
        write_json(path / "candidate_input.json", [row])
        packet_dir = path / "candidate_packets" / "codex_cand"
        packet_dir.mkdir(parents=True, exist_ok=True)
        write_json(packet_dir / "evidence_packet.json", row)
    elif role == "pre_math_qc":
        write_csv(path / "pre_math_qc.csv", [row])
        write_csv(path / "approved_math_inputs.csv", [row])
        write_csv(path / "rejected_or_uncertain_inputs.csv", [])
        write_csv(path / "revision_log.csv", [])
    elif role == "math_triage":
        write_csv(path / "triage_results.csv", [row])
        write_csv(path / "error_reason_classification.csv", [{"candidate_id": "codex_cand", "error_reason_classification": "true_statistical_incompatibility"}])
        write_csv(path / "recommended_next_action.csv", [{"candidate_id": "codex_cand", "recommended_next_action": "send_to_arbiter"}])
    elif role == "secondary_agentic_review":
        reviewed = {
            **row,
            "secondary_review_classification": "confirmed_range_plausibility_error",
            "secondary_review_reason": "fixture_secondary_review_confirmed",
        }
        write_csv(path / "secondary_review_results.csv", [reviewed])
        write_csv(
            path / "uncertainty_resolution.csv",
            [
                {
                    "candidate_id": "codex_cand",
                    "triage_classification": "true_statistical_incompatibility",
                    "secondary_review_classification": "confirmed_range_plausibility_error",
                    "secondary_review_reason": "fixture_secondary_review_confirmed",
                }
            ],
        )
        write_csv(
            path / "recommended_final_classification.csv",
            [{"candidate_id": "codex_cand", "recommended_final_classification": "confirmed_range_plausibility_error"}],
        )
    elif role == "arbiter":
        write_csv(path / "arbiter_results.csv", [row])
        write_csv(path / "disagreement_log.csv", [])
        write_csv(path / "missed_candidate_review.csv", [])
        write_csv(path / "false_positive_review.csv", [])
    _write_attestation(
        path,
        role,
        article_ids,
        pdf_hashes=pdf_hashes,
        prompt_hash=prompt_hash,
        dependency_lock_hashes=dependency_lock_hashes,
    )


def _ingest_fixture_corpus(tmp_path: Path, run_article_id: str = "article-1") -> None:
    source_dir = tmp_path / "source_pdfs"
    _write_pdf(source_dir / "article.pdf", ["Methods: symptom score ranges from 0 to 2.", "Table 1. Values are mean (SD)."])
    manifest = tmp_path / "manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": run_article_id,
                "title": "Fixture",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )
    ingest_corpus(tmp_path, source_dir, manifest)


def _prepare_strict_two_article_run(tmp_path: Path, run_id: str = "strict_run") -> None:
    source_dir = tmp_path / "strict_source_pdfs"
    _write_pdf(source_dir / "article-a.pdf", ["Methods: symptom score ranges from 0 to 2.", "Table 1. Values are mean (SD)."])
    _write_pdf(source_dir / "article-b.pdf", ["Methods: symptom score ranges from 0 to 2.", "Table 1. Values are mean (SD)."])
    manifest = tmp_path / "strict_manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article-a.pdf",
                "article_id": "article-a",
                "title": "Fixture A",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            },
            {
                "source_filename": "article-b.pdf",
                "article_id": "article-b",
                "title": "Fixture B",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            },
        ],
    )
    prepare_agentic_run(tmp_path, run_id, source_dir, manifest, batch_size=1)


def _prepare_simple_one_article_run(tmp_path: Path, run_id: str = "simple_run") -> None:
    source_dir = tmp_path / "simple_source_pdfs"
    _write_pdf(
        source_dir / "article.pdf",
        [
            "Methods: symptom score ranges from 0 to 1.",
            "Table 1. Values are mean (SD). Symptom score 0.50 (1.00), n=10.",
        ],
    )
    manifest = tmp_path / "simple_manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": "article-1",
                "title": "Simple Fixture",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )
    prepare_simple_agentic_run(tmp_path, run_id, source_dir, manifest, batch_size=1)


def _prepare_simple_two_article_run(tmp_path: Path, run_id: str = "simple_two", batch_size: int = 2) -> None:
    source_dir = tmp_path / "simple_two_source_pdfs"
    _write_pdf(source_dir / "article-a.pdf", ["Table 1. Values are mean (SD). Symptom score 0.50 (1.00), n=10."])
    _write_pdf(source_dir / "article-b.pdf", ["Table 1. Values are mean (SD). Symptom score 0.25 (0.50), n=12."])
    manifest = tmp_path / "simple_two_manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article-a.pdf",
                "article_id": "article-a",
                "title": "Simple Fixture A",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            },
            {
                "source_filename": "article-b.pdf",
                "article_id": "article-b",
                "title": "Simple Fixture B",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            },
        ],
    )
    prepare_simple_agentic_run(tmp_path, run_id, source_dir, manifest, batch_size=batch_size)


def _simple_candidate(**overrides: str) -> dict[str, str]:
    row = _candidate_row(
        "simple_cand",
        mean="0.50",
        mean_reported_text="0.50",
        reported_mean_text="0.50",
        sd="1.00",
        sd_reported_text="1.00",
        reported_sd_text="1.00",
        n="10",
        scale_lower="0",
        scale_upper="1",
        granularity="continuous_observed_range",
        spread_label="SD",
        snippet="Values are mean (SD). Symptom score 0.50 (1.00), n=10.",
        provenance="page=1;table=1",
        input_status="ready_for_qc",
        input_qc_reason="mean, SD, n, bounds, and SD label are source-supported",
    )
    row.update(overrides)
    return row


def _write_simple_output(path: Path, role: str, prompt_hash: str, rows: list[dict[str, str]]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if role == "evidence_extraction":
        write_csv(path / "candidate_input.csv", rows)
        write_json(path / "candidate_input.json", rows)
        write_csv(path / "unsupported_rows.csv", [])
        write_csv(path / "table_inventory.csv", [{"article_id": "article-1", "table_id": "table_1", "page": "1"}])
        (path / "review_notes.md").write_text("All tables checked. No answer_key files used.\n", encoding="utf-8")
    elif role == "result_review":
        write_csv(path / "review_results.csv", rows)
        write_csv(path / "missed_candidate_review.csv", [])
        write_csv(path / "false_positive_review.csv", [])
        write_csv(path / "unsupported_review.csv", [])
    _write_attestation(path, role, ["article-1"], prompt_hash=prompt_hash)


def _claim_hash(path: Path) -> str:
    return read_json(Path(read_json(path)["prompt_path"]).parent / "job_contract.json")["prompt_hash"]


def _import_strict_job(tmp_path: Path, run_id: str, role: str, article_id: str) -> None:
    claim = read_json(claim_next_agent_job(tmp_path, run_id))
    assert claim["action"] == "agent_job_claimed"
    assert claim["role"] == role
    assert claim["article_id"] == article_id
    prompt_dir = Path(claim["prompt_path"]).parent
    contract = read_json(prompt_dir / "job_contract.json")
    payload_dir = tmp_path / "strict_payloads" / run_id / role / article_id
    pdf_hashes = {}
    if role == "full_paper_reader":
        managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / f"{article_id}.pdf"
        pdf_hashes = {article_id: sha256_file(managed_pdf)}
    _write_role_payload(
        payload_dir,
        role,
        [article_id],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes=pdf_hashes,
        dependency_lock_hashes=contract["dependency_lock_hashes"],
    )
    subagent_id = f"fixture-{role}-{article_id}"
    record_agent_spawn(tmp_path, run_id, role, article_id, subagent_id)
    import_agent_job_output(
        tmp_path,
        run_id,
        role,
        article_id,
        payload_dir,
        subagent_id=subagent_id,
    )


def test_full_role_based_workflow_locks_positive_with_agentic_final_lock(tmp_path: Path) -> None:
    source_dir = tmp_path / "source_pdfs"
    pdf_path = source_dir / "article.pdf"
    _write_pdf(
        pdf_path,
        [
            "Methods: The vasomotor symptom scale ranges from 0 to 2.",
            "Table 1. Outcomes. Values are mean (SD).",
            "Treatment group n=4",
            "Vasomotor symptom score 0.00 (3.00)",
        ],
    )
    manifest = tmp_path / "manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": "article-1",
                "title": "Synthetic hormone trial",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )

    ingest_corpus(tmp_path, source_dir, manifest)
    run_reader_pass(tmp_path, "run_001")
    run_input_builder_pass(tmp_path, "run_001")
    run_pre_math_qc(tmp_path, "run_001")
    run_deterministic_math(tmp_path, "run_001")
    run_math_triage(tmp_path, "run_001")
    run_secondary_agentic_review(tmp_path, "run_001")
    run_arbiter(tmp_path, "run_001")
    lock_dir = finalize_agentic_lock(tmp_path, "run_001", require_protocol=False)

    rows = read_csv(lock_dir / "locked_manuscript_database.csv")
    positives = [row for row in rows if row["arbiter_classification"] == "confirmed_range_plausibility_error"]
    assert positives
    assert positives[0]["final_classification"] == "confirmed_range_plausibility_error"
    assert positives[0]["agentic_final_lock_status"] == "agentic_locked"
    assert (lock_dir / "agentic_finalization_log.csv").exists()
    assert (lock_dir / "agentic_final_lock_manifest.json").exists()


def test_agentic_final_lock_canonicalizes_imported_agent_confirmed_rows(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_001"
    arbiter_dir = run_root / "arbiter"
    write_csv(
        arbiter_dir / "arbiter_results.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "cand_001",
                "check_type": "exact_sprite",
                "deterministic_status": "flag",
                "arbiter_decision": "confirmed_deterministic_flag",
                "reported_mean": "22.65",
                "reported_sd": "0.13",
                "n": "306",
                "bounds_lower": "0",
                "bounds_upper": "30",
                "granularity": "1",
            }
        ],
    )
    lock_stage(run_root, "arbiter", arbiter_dir)

    lock_dir = finalize_agentic_lock(tmp_path, "run_001", require_protocol=False)
    rows = read_csv(lock_dir / "locked_manuscript_database.csv")

    assert rows[0]["check_type"] == "sprite_error"
    assert rows[0]["mean_reported_text"] == "22.65"
    assert rows[0]["sd_reported_text"] == "0.13"
    assert rows[0]["scale_lower"] == "0"
    assert rows[0]["scale_upper"] == "30"
    assert rows[0]["arbiter_original_classification"] == ""
    assert rows[0]["arbiter_classification"] == "confirmed_sprite_error"
    assert rows[0]["final_classification"] == "confirmed_sprite_error"


def test_agentic_final_lock_canonicalizes_deterministic_confirmation_aliases(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_001"
    arbiter_dir = run_root / "arbiter"
    write_csv(
        arbiter_dir / "arbiter_results.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "cand-sprite",
                "check_type": "sprite_error",
                "deterministic_status": "flag",
                "arbiter_final_classification": "confirmed_source_supported_deterministic_math_error",
                "arbiter_decision": "carry_forward_confirmed_error",
                "mean_reported_text": "3.89",
                "sd_reported_text": "0.30",
                "n": "19",
                "lower_bound": "1",
                "upper_bound": "7",
                "granularity": "1",
            },
            {
                "article_id": "article-1",
                "candidate_id": "cand-range",
                "check_type": "range_plausibility_error",
                "deterministic_status": "flag",
                "arbiter_classification": "confirmed_deterministic_issue",
                "mean_reported_text": "5.57",
                "sd_reported_text": "4.04",
                "n": "346",
                "lower_bound": "0",
                "upper_bound": "10",
                "granularity": "1",
            },
        ],
    )
    lock_stage(run_root, "arbiter", arbiter_dir)

    lock_dir = finalize_agentic_lock(tmp_path, "run_001", require_protocol=False)
    rows = read_csv(lock_dir / "locked_manuscript_database.csv")
    by_id = {row["candidate_id"]: row for row in rows}

    assert by_id["cand-sprite"]["final_classification"] == "confirmed_sprite_error"
    assert by_id["cand-sprite"]["arbiter_original_classification"] == ""
    assert by_id["cand-range"]["final_classification"] == "confirmed_range_plausibility_error"
    assert by_id["cand-range"]["arbiter_original_classification"] == "confirmed_deterministic_issue"


def test_agentic_final_lock_enriches_from_deterministic_math_and_suppresses_duplicate_positive(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_001"
    write_csv(
        run_root / "deterministic_math" / "deterministic_results.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "cand-a",
                "deterministic_status": "flag",
                "check_type": "sprite_error",
                "method": "exact_sprite",
                "mean_reported_text": "3.71",
                "sd_reported_text": "1.79",
                "n": "7",
                "scale_lower": "1",
                "scale_upper": "9",
                "granularity": "1",
            },
            {
                "article_id": "article-1",
                "candidate_id": "cand-b",
                "deterministic_status": "flag",
                "check_type": "sprite_error",
                "method": "exact_sprite",
                "mean_reported_text": "3.71",
                "sd_reported_text": "1.79",
                "n": "7",
                "scale_lower": "1",
                "scale_upper": "9",
                "granularity": "1",
            },
        ],
    )
    arbiter_dir = run_root / "arbiter"
    write_csv(
        arbiter_dir / "arbiter_results.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "cand-a",
                "deterministic_status": "flag",
                "arbiter_decision": "confirmed_sprite_error",
                "mean_reported_text": "3.71",
                "sd_reported_text": "1.79",
                "n": "7",
                "lower_bound": "1",
                "upper_bound": "9",
            },
            {
                "article_id": "article-1",
                "candidate_id": "cand-b",
                "deterministic_status": "flag",
                "arbiter_decision": "confirmed_sprite_error",
                "mean_reported_text": "3.71",
                "sd_reported_text": "1.79",
                "n": "7",
                "lower_bound": "1",
                "upper_bound": "9",
            },
        ],
    )
    lock_stage(run_root, "arbiter", arbiter_dir)

    lock_dir = finalize_agentic_lock(tmp_path, "run_001", require_protocol=False)
    rows = read_csv(lock_dir / "locked_manuscript_database.csv")
    log = read_csv(lock_dir / "agentic_finalization_log.csv")

    assert len(rows) == 1
    assert rows[0]["check_type"] == "sprite_error"
    assert rows[0]["scale_lower"] == "1"
    assert rows[0]["scale_upper"] == "9"
    assert any(row["agentic_final_lock_status"] == "duplicate_suppressed" for row in log)


def test_agent_job_prompt_requires_machine_readable_attestation_fields(tmp_path: Path) -> None:
    source_dir = tmp_path / "source"
    _write_pdf(source_dir / "article.pdf", ["Table 1", "Scale 0 to 10"])
    manifest = tmp_path / "manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": "article-1",
                "title": "Fixture",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )
    prepare_agentic_run(tmp_path, "strict_run", source_dir, manifest)

    prompt_dir = build_agent_job_prompt(tmp_path, "strict_run", "full_paper_reader", "article-1")
    prompt = (prompt_dir / "PROMPT.md").read_text(encoding="utf-8")

    assert "Use JSON boolean `true` for `forbidden_inputs_not_used`" in prompt
    assert "JSON array `[]` for `forbidden_inputs_used`" in prompt


def test_pre_math_qc_blocks_duplicates_invalid_bounds_and_bad_spread(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row("cand_001"),
        _candidate_row("cand_002"),
        _candidate_row("cand_003", outcome_name="Scale error", scale_lower="5", scale_upper="0"),
        _candidate_row("cand_004", outcome_name="Spread error", spread_label="not_sd"),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_001"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_002"]["pre_math_qc_reason"] == "duplicate_candidate"
    assert qc_rows["cand_003"]["pre_math_qc_reason"] == "invalid_scale_bounds"
    assert qc_rows["cand_004"]["pre_math_qc_reason"] == "spread_not_confirmed_as_sd"


def test_pre_math_qc_accepts_codex_natural_sd_labels_and_continuous_range(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002b"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_001",
            outcome_name="Observed range row",
            granularity="continuous_observed_range",
            spread_label="SD in parentheses",
        ),
        _candidate_row(
            "cand_002",
            outcome_name="French row",
            spread_label="ET (écart type)",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002b")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_001"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_002"]["pre_math_qc_status"] == "approved"


def test_pre_math_qc_rejects_continuous_observed_range_for_clinical_duration(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002c"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_interval",
            outcome_name="Interval from primary procedure months",
            mean="16.5",
            sd="10.11",
            n="22",
            scale_lower="11",
            scale_upper="22",
            granularity="continuous_observed_range",
            snippet="Interval from primary procedure months: 16.5 +/- 10.11 (range 11-22)",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002c")
    qc_row = read_csv(output / "pre_math_qc.csv")[0]
    rejected = read_csv(output / "rejected_or_uncertain_inputs.csv")[0]

    assert qc_row["pre_math_qc_status"] == "rejected"
    assert qc_row["pre_math_qc_reason"] == "continuous_observed_range_not_bounded_scale_or_count"
    assert rejected["candidate_id"] == "cand_interval"


def test_pre_math_qc_normalizes_count_like_observed_range_to_discrete(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002d"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_stillbirths",
            outcome_name="Number of stillbirths",
            mean="0.3",
            sd="0.4",
            n="12",
            scale_lower="0",
            scale_upper="3",
            granularity="continuous_observed_range",
            snippet="No. of stillbirths 0.3 +/- 0.4 (range 0-3)",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002d")
    approved = read_csv(output / "approved_math_inputs.csv")[0]
    revisions = read_csv(output / "revision_log.csv")

    assert approved["pre_math_qc_status"] == "approved"
    assert approved["granularity"] == "1"
    assert revisions[0]["revision_category"] == "count_like_outcome_discrete_granularity"


def test_pre_math_qc_normalizes_explicit_composite_average_granularity(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_composite",
            outcome_name="Sexual arousal content rating composite",
            mean="4.71",
            sd="0.48",
            n="7",
            scale_lower="1",
            scale_upper="7",
            granularity="1",
            snippet="Participants rated sexual arousal; values are means (SD).",
            agent_notes="Experiment 3 averaged four content ratings scored from 1 to 7.",
            granularity_source="four content ratings were averaged into the reported score",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e")
    approved = read_csv(output / "approved_math_inputs.csv")[0]
    revisions = read_csv(output / "revision_log.csv")

    assert approved["pre_math_qc_status"] == "approved"
    assert approved["granularity"] == "0.25"
    assert revisions[0]["revision_category"] == "explicit_composite_average_granularity"


def test_pre_math_qc_normalizes_combined_ad_pretest_granularity(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_ads"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_ad_pretest",
            outcome_name="Limited and scarce",
            arm="Scarcity: distinctiveness",
            timepoint="Experiment 2 ad pretest",
            mean="1.48",
            sd=".55",
            n="23",
            scale_lower="1",
            scale_upper="7",
            granularity="1",
            page="8",
            table_id="table_2",
            snippet="Table 2 Limited and scarce, Scarcity: distinctiveness: 1.48 (.55); pretest n=23.",
            provenance="Experiment 2 pretest method and Table 2",
            n_binding_reason="A separate group of 23 people viewed and rated all advertisements.",
            bounds_binding_reason="All ad-pretest responses used seven-point scales from 1 to 7.",
            granularity_source="single-item seven-point response scale",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_ads")
    approved = read_csv(output / "approved_math_inputs.csv")[0]
    revisions = read_csv(output / "revision_log.csv")

    assert approved["pre_math_qc_status"] == "approved"
    assert approved["granularity"] == "0.5"
    assert any(row["revision_category"] == "combined_stimulus_average_granularity" for row in revisions)


def test_pre_math_qc_promotes_source_supported_imported_rows(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_status"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_supported_status_mismatch",
            input_status="unsupported",
            input_qc_reason="Likert row has supported n, bounds, granularity, and SD label; no row-level missingness was noted.",
        ),
        _candidate_row(
            "cand_blocked_status",
            input_status="unsupported",
            input_qc_reason="Do not send to deterministic math unless change-score bounds/granularity are explicitly adjudicated.",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_status")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}
    revisions = read_csv(output / "revision_log.csv")

    assert qc_rows["cand_supported_status_mismatch"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_supported_status_mismatch"]["input_status"] == "ready_for_qc"
    assert qc_rows["cand_blocked_status"]["pre_math_qc_status"] == "rejected"
    assert any(row["revision_category"] == "source_supported_status_handoff" for row in revisions)


def test_pre_math_qc_preserves_specific_fractional_granularity_over_composite_hint(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_fraction"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_scent_average",
            outcome_name="Male scent attractiveness index",
            mean="3.33",
            sd="0.51",
            n="24",
            scale_lower="1",
            scale_upper="7",
            granularity="1/22",
            snippet="Attractiveness index neutral M=3.33, SD=0.51; n=24.",
            agent_notes="The attractiveness index averages two 1-7 items across 11 same-condition scent samples.",
            granularity_source="two 1-7 items across 11 same-condition scent samples; average granularity 1/22",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_fraction")
    approved = read_csv(output / "approved_math_inputs.csv")[0]
    revisions = read_csv(output / "revision_log.csv")

    assert approved["pre_math_qc_status"] == "approved"
    assert approved["granularity"] == "continuous_observed_range"
    assert any(row["revision_category"] == "nonterminating_fractional_granularity_range_only" for row in revisions)
    assert not any(row["revision_category"] == "explicit_composite_average_granularity" for row in revisions)


def test_pre_math_qc_derives_named_scale_change_score_transform_bounds(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_change"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_cgis_change",
            outcome_name="CGIS change score",
            mean="-0.89",
            sd="0.26",
            n="19",
            scale_lower="",
            scale_upper="",
            granularity="unsupported",
            snippet="CGI-S change score -0.89 (0.26).",
            input_status="unsupported",
            input_qc_reason="Do not send to deterministic math unless change-score bounds/granularity are explicitly adjudicated.",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_change")
    approved = read_csv(output / "approved_math_inputs.csv")[0]
    revisions = read_csv(output / "revision_log.csv")

    assert approved["pre_math_qc_status"] == "approved"
    assert approved["scale_lower"] == "-6"
    assert approved["scale_upper"] == "6"
    assert approved["granularity"] == "1"
    assert any(row["revision_category"] == "named_scale_change_score_transform_bounds" for row in revisions)


def test_pre_math_qc_rejects_exact_repeated_table_value_duplicate(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_repeated"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_table2",
            outcome_name="I overate",
            arm="$4 discounted-price / three pieces",
            mean="3.71",
            sd="1.79",
            n="7",
            input_qc_reason="Included as its own Table 2 row; repeated/related Table 3 source is preserved separately.",
        ),
        _candidate_row(
            "cand_table3",
            outcome_name="I overate",
            arm="$4 / three pieces",
            mean="3.71",
            sd="1.79",
            n="7",
            input_qc_reason="Included as its own Table 3 row; repeated/related Table 2 source is preserved separately.",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_repeated")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_table2"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_table3"]["pre_math_qc_status"] == "rejected"
    assert qc_rows["cand_table3"]["pre_math_qc_reason"] == "duplicate_candidate"


def test_pre_math_qc_rejects_later_repeated_table_value_when_primary_row_was_plain(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_later_repeated"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_primary",
            outcome_name="Pain intensity VAS",
            arm="SSI",
            timepoint="VAS 4 (90 min)",
            mean="6.37",
            sd="7.74",
            n="165",
            scale_lower="0",
            scale_upper="10",
            granularity="2",
            table_id="Table 3",
            snippet="VAS 4 (90 min): SSI mean 6.37 +/- 7.74.",
            input_qc_reason="ready_for_qc: PDF-supported input for pre-math QC.",
            agent_notes="Primary table row.",
        ),
        _candidate_row(
            "cand_repeated",
            outcome_name="Pain intensity VAS repeated between-group table",
            arm="SSI",
            timepoint="VAS 4 (90 min)",
            mean="6.37",
            sd="7.74",
            n="165",
            scale_lower="0",
            scale_upper="10",
            granularity="2",
            table_id="Table 4",
            snippet="VAS 4 (90 min): SSI mean 6.37 +/- 7.74 repeated in between-group table.",
            input_qc_reason="ready_for_qc: PDF-supported input for pre-math QC.",
            agent_notes="Repeated values from Table 3 preserved as a separate table context.",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_later_repeated")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_primary"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_repeated"]["pre_math_qc_status"] == "rejected"
    assert qc_rows["cand_repeated"]["pre_math_qc_reason"] == "duplicate_candidate"


def test_pre_math_qc_rejects_cross_table_same_outcome_value_duplicate(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_cross_table_duplicate"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_table2",
            outcome_name="I overate",
            arm="3 pieces, $4 discounted price",
            timepoint="pieces by price condition",
            mean="3.71",
            sd="1.79",
            n="7",
            scale_lower="1",
            scale_upper="9",
            table_id="Table 2",
        ),
        _candidate_row(
            "cand_table3",
            outcome_name="I overate",
            arm="3 pieces, $4 discounted price",
            timepoint="pieces by price condition",
            mean="3.71",
            sd="1.79",
            n="7",
            scale_lower="1",
            scale_upper="9",
            table_id="Table 3",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_cross_table_duplicate")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_table2"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_table3"]["pre_math_qc_status"] == "rejected"
    assert qc_rows["cand_table3"]["pre_math_qc_reason"] == "duplicate_candidate"


def test_pre_math_qc_preserves_same_value_in_same_table_different_arms(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002e_same_table_same_value"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_arm_a",
            outcome_name="Symptom score",
            arm="treatment",
            timepoint="week 8",
            mean="1.00",
            sd="1.00",
            n="10",
            table_id="Table 1",
        ),
        _candidate_row(
            "cand_arm_b",
            outcome_name="Symptom score",
            arm="control",
            timepoint="week 8",
            mean="1.00",
            sd="1.00",
            n="10",
            table_id="Table 1",
        ),
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002e_same_table_same_value")
    qc_rows = {row["candidate_id"]: row for row in read_csv(output / "pre_math_qc.csv")}

    assert qc_rows["cand_arm_a"]["pre_math_qc_status"] == "approved"
    assert qc_rows["cand_arm_b"]["pre_math_qc_status"] == "approved"


def test_pre_math_qc_rejects_calorie_intake_observed_range(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_002f"
    input_dir = run_root / "input_builder_pass"
    rows = [
        _candidate_row(
            "cand_calorie",
            outcome_name="Calories consumed from package",
            mean="383.54",
            sd="158.70",
            n="6",
            scale_lower="0",
            scale_upper="400",
            granularity="continuous_observed_range",
            snippet="Calories consumed from large package 383.54 (158.70), observed range 0-400.",
        )
    ]
    write_csv(input_dir / "candidate_input.csv", rows, [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"])
    lock_stage(run_root, "input_builder_pass", input_dir)

    output = run_pre_math_qc(tmp_path, "run_002f")
    rejected = read_csv(output / "rejected_or_uncertain_inputs.csv")[0]

    assert rejected["candidate_id"] == "cand_calorie"
    assert rejected["pre_math_qc_reason"] == "continuous_observed_range_not_bounded_scale_or_count"


def test_deterministic_math_requires_pre_math_qc_lock(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003"
    approved_dir = run_root / "pre_math_qc"
    write_csv(approved_dir / "approved_math_inputs.csv", [_candidate_row("cand_001")])

    with pytest.raises(FileNotFoundError, match="pre_math_qc"):
        run_deterministic_math(tmp_path, "run_003")


def test_deterministic_math_records_invalid_input_without_aborting_batch(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003b"
    approved_dir = run_root / "pre_math_qc"
    write_csv(
        approved_dir / "approved_math_inputs.csv",
        [
            _candidate_row("cand_valid", mean="1.00", sd="1.15", n="4"),
            _candidate_row("cand_invalid", scale_lower="5", scale_upper="0"),
        ],
    )
    lock_stage(run_root, "pre_math_qc", approved_dir)

    output = run_deterministic_math(tmp_path, "run_003b")
    rows = {row["candidate_id"]: row for row in read_csv(output / "deterministic_results.csv")}

    assert rows["cand_valid"]["deterministic_status"] == "clean"
    assert rows["cand_invalid"]["deterministic_status"] == "invalid_input"
    assert rows["cand_invalid"]["check_type"] == "unsupported_sprite_context"
    assert rows["cand_invalid"]["method"] == "input_validation"


def test_deterministic_math_uses_reported_precision_text(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003c"
    approved_dir = run_root / "pre_math_qc"
    write_csv(
        approved_dir / "approved_math_inputs.csv",
        [
            _candidate_row(
                "cand_precision",
                outcome_name="CGI-S severity",
                mean="3.89",
                mean_reported_text="3.89",
                sd="0.3",
                sd_reported_text="0.30",
                n="19",
                scale_lower="1",
                scale_upper="7",
                granularity="1",
            )
        ],
    )
    lock_stage(run_root, "pre_math_qc", approved_dir)

    output = run_deterministic_math(tmp_path, "run_003c")
    row = read_csv(output / "deterministic_results.csv")[0]

    assert row["math_sd_text"] == "0.30"
    assert row["deterministic_status"] == "flag"
    assert row["check_type"] == "sprite_error"


def test_deterministic_math_expands_wide_group_rows(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003d"
    approved_dir = run_root / "pre_math_qc"
    write_csv(
        approved_dir / "approved_math_inputs.csv",
        [
            {
                **_candidate_row(
                    "mmse_before",
                    n="",
                    mean="",
                    sd="",
                    scale_lower="0",
                    scale_upper="30",
                    granularity="1",
                    spread_label="SD",
                ),
                "group_a_label": "A",
                "group_a_n": "306",
                "group_a_mean": "22.65",
                "group_a_sd": "0.13",
                "group_b_label": "B",
                "group_b_n": "337",
                "group_b_mean": "22.64",
                "group_b_sd": "0.19",
            }
        ],
    )
    lock_stage(run_root, "pre_math_qc", approved_dir)

    output = run_deterministic_math(tmp_path, "run_003d")
    rows = read_csv(output / "deterministic_results.csv")

    assert [row["candidate_id"] for row in rows] == ["mmse_before__group_a", "mmse_before__group_b"]
    assert {row["deterministic_input_shape"] for row in rows} == {"expanded_group_arm"}
    assert {row["deterministic_status"] for row in rows} == {"flag"}
    assert {row["check_type"] for row in rows} == {"sprite_error"}


def test_deterministic_math_accepts_lower_upper_bound_aliases(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003e"
    approved_dir = run_root / "pre_math_qc"
    write_csv(
        approved_dir / "approved_math_inputs.csv",
        [
            _candidate_row(
                "cand_alias_bounds",
                mean="1.00",
                sd="1.15",
                n="4",
                scale_lower="",
                scale_upper="",
                lower_bound="0",
                upper_bound="2",
            )
        ],
    )
    lock_stage(run_root, "pre_math_qc", approved_dir)

    output = run_deterministic_math(tmp_path, "run_003e")
    row = read_csv(output / "deterministic_results.csv")[0]

    assert row["scale_lower"] == "0"
    assert row["scale_upper"] == "2"
    assert row["deterministic_status"] == "clean"


def test_deterministic_math_accepts_fresh_agent_bound_and_n_aliases(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_003f"
    approved_dir = run_root / "pre_math_qc"
    write_csv(
        approved_dir / "approved_math_inputs.csv",
        [
            _candidate_row(
                "cand_fresh_agent_aliases",
                mean="",
                sd="",
                n="",
                mean_reported_text="1.00",
                sd_reported_text="1.15",
                scale_lower="",
                scale_upper="",
                bounds_lower="0",
                bounds_upper="2",
                n_value="4",
            )
        ],
    )
    lock_stage(run_root, "pre_math_qc", approved_dir)

    output = run_deterministic_math(tmp_path, "run_003f")
    row = read_csv(output / "deterministic_results.csv")[0]

    assert row["n"] == "4"
    assert row["scale_lower"] == "0"
    assert row["scale_upper"] == "2"
    assert row["math_mean_text"] == "1.00"
    assert row["math_sd_text"] == "1.15"
    assert row["deterministic_status"] == "clean"


def test_prepare_agent_packet_creates_role_contract_without_future_stage_outputs(tmp_path: Path) -> None:
    source_dir = tmp_path / "source_pdfs"
    _write_pdf(source_dir / "article.pdf", ["Table 1. Values are mean (SD)."])
    manifest = tmp_path / "manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": "article-1",
                "title": "Fixture",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )
    ingest_corpus(tmp_path, source_dir, manifest)

    packet_dir = prepare_agent_packets(tmp_path, "run_packets", "full_paper_reader")
    source_manifest = read_csv(packet_dir / "source_manifest.csv")

    assert (packet_dir / "output_contract.json").exists()
    assert (packet_dir / "full_paper_reader.md").exists()
    assert (packet_dir / "BLIND_REVIEW_GUARDRAIL.md").exists()
    assert (packet_dir / "DETERMINISTIC_ENGINE_CONTRACT.md").exists()
    assert (packet_dir / "CALIBRATION_LESSONS.md").exists()
    assert source_manifest[0]["artifact_type"] == "source_pdf_pointer"
    assert not any("deterministic_math" in row["path"] for row in source_manifest)
    lessons = (packet_dir / "CALIBRATION_LESSONS.md").read_text(encoding="utf-8")
    engine_contract = (packet_dir / "DETERMINISTIC_ENGINE_CONTRACT.md").read_text(encoding="utf-8")
    assert "Never infer granularity from decimal precision" in lessons
    assert "primary/raw table rows" in lessons
    assert "item_step divided by item_count" in lessons
    assert "continuous_observed_range_scope" in lessons
    assert "count_outcomes_are_discrete" in lessons
    assert "related_tables_are_not_duplicates" in lessons
    assert "fixed_attempt_motor_scores" in lessons
    assert "reported_precision_preservation" in lessons
    assert "preserve each row separately" in lessons
    assert "range_only_when_exact_step_unknown" in lessons
    assert "direct_printed_flag_precedence" in lessons
    assert "Required Fields For A Math-Ready Row" in engine_contract
    assert "Plain-Language Target" in engine_contract
    assert "can any dataset of `n` bounded raw values produce" in engine_contract
    assert "Mean-only impossibility" in engine_contract
    assert "The deterministic engine is the only arithmetic judge" in engine_contract
    assert "continuous_observed_range" in engine_contract
    assert (packet_dir / "KNOWN_SCALE_REGISTRY.csv").exists()
    registry = (packet_dir / "KNOWN_SCALE_REGISTRY.csv").read_text(encoding="utf-8")
    assert "EQ-5D 3L dimension" in registry
    assert "EQ-5D VAS" in registry
    assert "Mini-Mental State Examination" in registry
    assert "Hamilton Anxiety Rating Scale" in registry
    assert "Hamilton Depression Rating Scale 24-item" in registry
    contract = (packet_dir / "output_contract.json").read_text(encoding="utf-8")
    assert "known_answer_key_score" in contract
    assert "DETERMINISTIC_ENGINE_CONTRACT.md" in contract
    assert "binding_evidence_fields" in contract
    assert "known_scale_registry" in contract


def test_imported_input_builder_output_overrides_parser_draft(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_import"
    reader_dir = run_root / "reader_pass"
    write_csv(reader_dir / "candidate_outcome_inventory.csv", [_candidate_row("parser_cand")], CANDIDATE_HEADERS)
    lock_stage(run_root, "reader_pass", reader_dir)
    reviewed = tmp_path / "reviewed_input_builder"
    imported_row = _candidate_row(
        "codex_cand",
        agent_review_status="codex_agent_locked",
        source_role="statistical_input_builder_agent",
        agent_output_id="agent-output-001",
    )
    write_csv(
        reviewed / "candidate_input.csv",
        [imported_row],
        [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"],
    )
    write_json(reviewed / "candidate_input.json", [imported_row])
    (reviewed / "candidate_packets").mkdir(parents=True)
    write_json(reviewed / "candidate_packets" / "codex_cand.json", imported_row)
    _write_attestation(reviewed, "statistical_input_builder")

    import_agent_output(tmp_path, "run_import", "statistical_input_builder", reviewed)
    output = run_input_builder_pass(tmp_path, "run_import")
    rows = read_csv(output / "candidate_input.csv")

    assert [row["candidate_id"] for row in rows] == ["codex_cand"]
    assert rows[0]["agent_review_status"] == "codex_agent_locked"


def test_import_agent_output_requires_attestation(tmp_path: Path) -> None:
    _ingest_fixture_corpus(tmp_path)
    reviewed = tmp_path / "reviewed_input_builder"
    imported_row = _candidate_row("codex_cand", agent_review_status="codex_agent_locked")
    write_csv(
        reviewed / "candidate_input.csv",
        [imported_row],
        [*CANDIDATE_HEADERS, "input_status", "input_qc_reason"],
    )
    write_json(reviewed / "candidate_input.json", [imported_row])
    (reviewed / "candidate_packets").mkdir(parents=True)

    with pytest.raises(ValueError, match="missing_agent_attestation"):
        import_agent_output(tmp_path, "run_import_missing_attestation", "statistical_input_builder", reviewed)


def test_import_agent_output_rejects_mismatched_pdf_hash_attestation(tmp_path: Path) -> None:
    _ingest_fixture_corpus(tmp_path)
    reviewed = tmp_path / "reviewed_input_builder_hash_mismatch"
    _write_role_payload(reviewed, "statistical_input_builder")
    _write_attestation(reviewed, "statistical_input_builder", pdf_hashes={"article-1": "definitely-not-the-real-hash"})

    with pytest.raises(ValueError, match="pdf_hash_mismatch"):
        import_agent_output(tmp_path, "run_import_hash_mismatch", "statistical_input_builder", reviewed)


def test_validate_agentic_protocol_passes_only_imported_codex_outputs(tmp_path: Path) -> None:
    _ingest_fixture_corpus(tmp_path)
    run_id = "run_protocol_valid"
    for role in [
        "full_paper_reader",
        "statistical_input_builder",
        "pre_math_qc",
        "math_triage",
        "secondary_agentic_review",
        "arbiter",
    ]:
        payload = tmp_path / f"reviewed_{role}"
        _write_role_payload(payload, role)
        import_agent_output(tmp_path, run_id, role, payload)
        if role == "full_paper_reader":
            run_reader_pass(tmp_path, run_id)
        elif role == "statistical_input_builder":
            run_input_builder_pass(tmp_path, run_id)
        elif role == "pre_math_qc":
            run_pre_math_qc(tmp_path, run_id)
            run_deterministic_math(tmp_path, run_id)
        elif role == "math_triage":
            run_math_triage(tmp_path, run_id)
        elif role == "secondary_agentic_review":
            run_secondary_agentic_review(tmp_path, run_id)
        elif role == "arbiter":
            run_arbiter(tmp_path, run_id)

    report_dir = validate_agentic_protocol(tmp_path, run_id)
    report = (report_dir / "agentic_protocol_validation.json").read_text(encoding="utf-8")

    assert '"status": "pass"' in report


def test_validate_agentic_protocol_rejects_parser_scaffold_run(tmp_path: Path) -> None:
    _ingest_fixture_corpus(tmp_path)
    run_scaffold_draft(tmp_path, "run_scaffold")

    with pytest.raises(ValueError, match="Agentic protocol validation failed"):
        validate_agentic_protocol(tmp_path, "run_scaffold")

    assert (tmp_path / "artifacts" / "agentic_runs" / "run_scaffold" / "protocol_invalid" / "PROTOCOL_INVALID.md").exists()


def test_strict_agentic_run_blocks_parser_stage_fallback(tmp_path: Path) -> None:
    _prepare_strict_two_article_run(tmp_path, "strict_blocks_fallback")

    with pytest.raises(ValueError, match="Strict agentic run requires locked article-level Codex output"):
        run_reader_pass(tmp_path, "strict_blocks_fallback")


def test_prepare_agentic_run_writes_no_shortcut_driver_goal(tmp_path: Path) -> None:
    run_id = "strict_driver_prompt"
    _prepare_strict_two_article_run(tmp_path, run_id)
    runbook = (
        tmp_path
        / "artifacts"
        / "agentic_runs"
        / run_id
        / "blind_workspace"
        / "RUN_IN_CODEX.md"
    ).read_text(encoding="utf-8")

    assert "## Exact Driver Goal" in runbook
    assert "fork_context=false" in runbook
    assert "finalize-agentic-lock" in runbook
    assert "Never substitute parser/scaffold outputs for Codex role outputs" in runbook
    assert "Mechanical fake-output dry run" in runbook
    assert "Ten real non-final PDFs" in runbook


def test_strict_agent_job_prompt_includes_role_contract_and_registry(tmp_path: Path) -> None:
    run_id = "strict_job_prompt_contract"
    _prepare_strict_two_article_run(tmp_path, run_id)
    prompt_dir = build_agent_job_prompt(tmp_path, run_id, "full_paper_reader", "article-a")
    prompt = (prompt_dir / "PROMPT.md").read_text(encoding="utf-8")
    allowed = read_csv(prompt_dir / "allowed_inputs_manifest.csv")

    assert any(row["input_type"] == "role_output_contract" for row in allowed)
    assert any(row["input_type"] == "deterministic_engine_contract" for row in allowed)
    assert any(row["input_type"] == "known_scale_registry" for row in allowed)
    assert any(row["input_type"] == "role_calibration_lessons" for row in allowed)
    assert "## Deterministic Engine Contract" in prompt
    assert "Plain-Language Target" in prompt
    assert "Required Fields For A Math-Ready Row" in prompt
    assert "can any dataset of `n` bounded raw values produce" in prompt
    assert "Mean-only impossibility" in prompt
    assert "continuous_observed_range" in prompt
    assert "Do not reject a directly printed narrative or table row solely because" in prompt
    assert "## Role-Specific Calibration Rules" in prompt
    assert "If a methods/table note says an outcome also appears in another table" in prompt
    assert "Use the allowed role contract, deterministic engine contract" in prompt


def test_strict_agentic_protocol_requires_article_role_jobs(tmp_path: Path) -> None:
    _prepare_strict_two_article_run(tmp_path, "strict_missing_job")
    ledger_path = tmp_path / "artifacts" / "agentic_runs" / "strict_missing_job" / "orchestration" / "agent_job_ledger.csv"
    rows = read_csv(ledger_path)
    write_csv(
        ledger_path,
        [row for row in rows if not (row["article_id"] == "article-b" and row["role"] == "arbiter")],
        rows[0].keys(),
    )

    with pytest.raises(ValueError, match="Agentic protocol validation failed"):
        validate_agentic_protocol(tmp_path, "strict_missing_job")

    issues = read_csv(
        tmp_path
        / "artifacts"
        / "agentic_runs"
        / "strict_missing_job"
        / "protocol_validation"
        / "agentic_protocol_issues.csv"
    )
    assert any(row["issue"] == "missing_article_role_job" for row in issues)


def test_strict_agentic_protocol_rejects_aggregate_only_role_output(tmp_path: Path) -> None:
    _prepare_strict_two_article_run(tmp_path, "strict_aggregate_only")
    reviewed = tmp_path / "aggregate_reader"
    _write_role_payload(reviewed, "full_paper_reader", ["article-a", "article-b"])
    import_agent_output(tmp_path, "strict_aggregate_only", "full_paper_reader", reviewed)

    with pytest.raises(ValueError, match="Agentic protocol validation failed"):
        validate_agentic_protocol(tmp_path, "strict_aggregate_only")


def test_unclaimed_strict_agent_job_import_fails(tmp_path: Path) -> None:
    run_id = "strict_unclaimed_import"
    _prepare_strict_two_article_run(tmp_path, run_id)
    prompt_dir = build_agent_job_prompt(tmp_path, run_id, "full_paper_reader", "article-a")
    contract = read_json(prompt_dir / "job_contract.json")
    payload_dir = tmp_path / "payloads" / "unclaimed"
    managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / "article-a.pdf"
    _write_role_payload(
        payload_dir,
        "full_paper_reader",
        ["article-a"],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes={"article-a": sha256_file(managed_pdf)},
    )

    with pytest.raises(ValueError, match="Use claim-next-agent-job first"):
        import_agent_job_output(
            tmp_path,
            run_id,
            "full_paper_reader",
            "article-a",
            payload_dir,
            subagent_id="agent-a",
        )


def test_wrong_subagent_id_import_fails(tmp_path: Path) -> None:
    run_id = "strict_wrong_subagent"
    _prepare_strict_two_article_run(tmp_path, run_id)
    claim = read_json(claim_next_agent_job(tmp_path, run_id))
    assert claim["article_id"] == "article-a"
    contract = read_json(Path(claim["prompt_path"]).parent / "job_contract.json")
    payload_dir = tmp_path / "payloads" / "wrong_subagent"
    managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / "article-a.pdf"
    _write_role_payload(
        payload_dir,
        "full_paper_reader",
        ["article-a"],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes={"article-a": sha256_file(managed_pdf)},
    )
    record_agent_spawn(tmp_path, run_id, "full_paper_reader", "article-a", "agent-good")

    with pytest.raises(ValueError, match="expected subagent_id agent-good"):
        import_agent_job_output(
            tmp_path,
            run_id,
            "full_paper_reader",
            "article-a",
            payload_dir,
            subagent_id="agent-bad",
        )


def test_strict_agent_job_import_accepts_prompt_hash_object_shape(tmp_path: Path) -> None:
    run_id = "strict_prompt_hash_object"
    _prepare_strict_two_article_run(tmp_path, run_id)
    claim = read_json(claim_next_agent_job(tmp_path, run_id))
    contract = read_json(Path(claim["prompt_path"]).parent / "job_contract.json")
    payload_dir = tmp_path / "payloads" / "prompt_hash_object"
    managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / "article-a.pdf"
    _write_role_payload(
        payload_dir,
        "full_paper_reader",
        ["article-a"],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes={"article-a": sha256_file(managed_pdf)},
    )
    attestation_path = payload_dir / "agent_attestation.json"
    attestation = read_json(attestation_path)
    attestation["prompt_hash"] = {"sha256": contract["prompt_hash"], "path": str(claim["prompt_path"])}
    write_json(attestation_path, attestation)
    record_agent_spawn(tmp_path, run_id, "full_paper_reader", "article-a", "agent-a")

    import_agent_job_output(
        tmp_path,
        run_id,
        "full_paper_reader",
        "article-a",
        payload_dir,
        subagent_id="agent-a",
    )


def test_strict_agent_job_import_accepts_prompt_hash_value_object_shape(tmp_path: Path) -> None:
    run_id = "strict_prompt_hash_value_object"
    _prepare_strict_two_article_run(tmp_path, run_id)
    claim = read_json(claim_next_agent_job(tmp_path, run_id))
    contract = read_json(Path(claim["prompt_path"]).parent / "job_contract.json")
    payload_dir = tmp_path / "payloads" / "prompt_hash_value_object"
    managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / "article-a.pdf"
    _write_role_payload(
        payload_dir,
        "full_paper_reader",
        ["article-a"],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes={"article-a": sha256_file(managed_pdf)},
    )
    attestation_path = payload_dir / "agent_attestation.json"
    attestation = read_json(attestation_path)
    attestation["prompt_hash"] = {
        "algorithm": "sha256",
        "path": str(claim["prompt_path"]),
        "value": contract["prompt_hash"],
    }
    write_json(attestation_path, attestation)
    record_agent_spawn(tmp_path, run_id, "full_paper_reader", "article-a", "agent-a")

    import_agent_job_output(
        tmp_path,
        run_id,
        "full_paper_reader",
        "article-a",
        payload_dir,
        subagent_id="agent-a",
    )
    status = read_json(orchestration_status(tmp_path, run_id) / "orchestration_status.json")

    assert status["locked_jobs"] == 1


def test_read_csv_preserves_overflow_cells_without_none_key(tmp_path: Path) -> None:
    path = tmp_path / "overflow.csv"
    path.write_text("article_id,notes\narticle-a,first note,extra note\n", encoding="utf-8")

    rows = read_csv(path)

    assert rows == [{"article_id": "article-a", "notes": "first note", "__extra_columns": "extra note"}]
    assert None not in rows[0]


def test_strict_agent_job_import_accepts_pdf_hash_object_shape(tmp_path: Path) -> None:
    run_id = "strict_pdf_hash_object"
    _prepare_strict_two_article_run(tmp_path, run_id)
    claim = read_json(claim_next_agent_job(tmp_path, run_id))
    contract = read_json(Path(claim["prompt_path"]).parent / "job_contract.json")
    payload_dir = tmp_path / "payloads" / "pdf_hash_object"
    managed_pdf = tmp_path / "data" / "manuscript_corpus" / "managed_pdfs" / "article-a.pdf"
    pdf_hash = sha256_file(managed_pdf)
    _write_role_payload(
        payload_dir,
        "full_paper_reader",
        ["article-a"],
        prompt_hash=contract["prompt_hash"],
        pdf_hashes={"article-a": pdf_hash},
    )
    attestation_path = payload_dir / "agent_attestation.json"
    attestation = read_json(attestation_path)
    attestation["pdf_hashes"] = {"article-a": {"sha256": pdf_hash, "source": "attested"}}
    write_json(attestation_path, attestation)
    record_agent_spawn(tmp_path, run_id, "full_paper_reader", "article-a", "agent-a")

    import_agent_job_output(
        tmp_path,
        run_id,
        "full_paper_reader",
        "article-a",
        payload_dir,
        subagent_id="agent-a",
    )
    status = read_json(orchestration_status(tmp_path, run_id) / "orchestration_status.json")

    assert status["locked_jobs"] == 1


def test_duplicate_claim_waits_for_in_progress_job(tmp_path: Path) -> None:
    run_id = "strict_duplicate_claim"
    _prepare_strict_two_article_run(tmp_path, run_id)

    first = read_json(claim_next_agent_job(tmp_path, run_id))
    second = read_json(claim_next_agent_job(tmp_path, run_id))

    assert first["action"] == "agent_job_claimed"
    assert second["action"] == "await_agent_output"
    assert second["article_id"] == first["article_id"]
    ledger = read_csv(
        tmp_path / "artifacts" / "agentic_runs" / run_id / "orchestration" / "agent_job_ledger.csv"
    )
    assert sum(1 for row in ledger if row["status"] == "in_progress") == 1


def test_failed_agent_job_can_be_reclaimed_before_retry_limit(tmp_path: Path) -> None:
    run_id = "strict_failed_reclaim"
    _prepare_strict_two_article_run(tmp_path, run_id)
    first = read_json(claim_next_agent_job(tmp_path, run_id))
    record_agent_spawn(tmp_path, run_id, "full_paper_reader", "article-a", "agent-1")
    bad_payload = tmp_path / "payloads" / "bad_reclaim"
    bad_payload.mkdir(parents=True)

    with pytest.raises(ValueError, match="missing_required_output"):
        import_agent_job_output(
            tmp_path,
            run_id,
            "full_paper_reader",
            "article-a",
            bad_payload,
            subagent_id="agent-1",
        )
    second = read_json(claim_next_agent_job(tmp_path, run_id))

    assert first["action"] == "agent_job_claimed"
    assert second["action"] == "agent_job_claimed"
    assert second["article_id"] == "article-a"
    assert second["retry_count"] == "1"


def test_agent_job_blocks_after_three_failed_imports(tmp_path: Path) -> None:
    run_id = "strict_retry_limit"
    _prepare_strict_two_article_run(tmp_path, run_id)
    bad_payload = tmp_path / "payloads" / "bad_retry_limit"
    bad_payload.mkdir(parents=True)

    for attempt in range(1, 4):
        claim = read_json(claim_next_agent_job(tmp_path, run_id))
        assert claim["article_id"] == "article-a"
        record_agent_spawn(
            tmp_path,
            run_id,
            "full_paper_reader",
            "article-a",
            f"agent-{attempt}",
        )
        with pytest.raises(ValueError, match="missing_required_output"):
            import_agent_job_output(
                tmp_path,
                run_id,
                "full_paper_reader",
                "article-a",
                bad_payload,
                subagent_id=f"agent-{attempt}",
            )

    blocked = read_json(claim_next_agent_job(tmp_path, run_id))
    assert blocked["action"] == "hard_blocker"
    assert blocked["status"] == "blocked"
    assert blocked["retry_count"] == "3"


def test_strict_two_paper_agentic_orchestration_passes_with_locked_article_jobs(tmp_path: Path) -> None:
    run_id = "strict_two_paper"
    _prepare_strict_two_article_run(tmp_path, run_id)
    next_path = next_agent_job(tmp_path, run_id)
    assert read_json(next_path)["action"] == "agent_job"

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "full_paper_reader", article_id)
    advance_agent_stage(tmp_path, run_id, "full_paper_reader")

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "statistical_input_builder", article_id)
    advance_agent_stage(tmp_path, run_id, "statistical_input_builder")

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "pre_math_qc", article_id)
    advance_agent_stage(tmp_path, run_id, "pre_math_qc")
    run_deterministic_math(tmp_path, run_id)

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "math_triage", article_id)
    advance_agent_stage(tmp_path, run_id, "math_triage")

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "secondary_agentic_review", article_id)
    advance_agent_stage(tmp_path, run_id, "secondary_agentic_review")

    for article_id in ["article-a", "article-b"]:
        _import_strict_job(tmp_path, run_id, "arbiter", article_id)
    advance_agent_stage(tmp_path, run_id, "arbiter")

    report_dir = validate_agentic_protocol(tmp_path, run_id)
    status_dir = orchestration_status(tmp_path, run_id)

    assert read_json(report_dir / "agentic_protocol_validation.json")["status"] == "pass"
    assert read_json(status_dir / "orchestration_status.json")["status"] == "complete"


def test_reader_marks_change_score_rows_unsupported(tmp_path: Path) -> None:
    source_dir = tmp_path / "source_pdfs"
    _write_pdf(
        source_dir / "article.pdf",
        [
            "Methods: The symptom scale ranges from 0 to 10.",
            "Table 2. Change from baseline, values are mean (SD).",
            "Treatment group n=20",
            "Hot flash score change 1.20 (0.50)",
        ],
    )
    manifest = tmp_path / "manifest.csv"
    write_csv(
        manifest,
        [
            {
                "source_filename": "article.pdf",
                "article_id": "article-change",
                "title": "Change score fixture",
                "journal": "Fixture Journal",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "true",
            }
        ],
    )

    ingest_corpus(tmp_path, source_dir, manifest)
    output = run_reader_pass(tmp_path, "run_004")
    candidates = read_csv(output / "candidate_outcome_inventory.csv")

    assert candidates
    assert candidates[0]["support_status"] == "unsupported"
    assert candidates[0]["support_reason"] == "change_score_without_bounds"


def test_reader_rejects_demographic_rows_that_borrow_unrelated_scale() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "The pain VAS scale ranges from 0 to 10.",
                    "Table 1. Demographics. Values are mean ± SD.",
                    "Group A n=20 Group B n=21",
                    "Age (mean ± SD) 24.6 ± 5.3 22.4 ± 4.1",
                ]
            ),
            "tables": [],
        }
    ]
    scales = _scale_inventory("article", pages)
    candidates = _candidate_inventory("article", pages, scales)

    assert candidates
    assert all(row["support_reason"] == "non_scale_outcome" for row in candidates)


def test_reader_captures_likert_footer_bounds_and_sd_footer() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "Table 3",
                    "(n=19) (n=21)",
                    "I felt rushed 1.47 (1.23) 4.12 (2.10)",
                    "Standard deviations are in parentheses.",
                    "Measured on a Likert scale with 1=strongly disagree and 9=strongly agree.",
                ]
            ),
            "tables": [],
        }
    ]
    scales = _scale_inventory("article", pages)
    candidates = _candidate_inventory("article", pages, scales)

    assert scales[0]["lower_bound"] == "1"
    assert scales[0]["upper_bound"] == "9"
    assert candidates[0]["n"] == "19"
    assert candidates[1]["n"] == "21"
    assert candidates[0]["spread_label"] == "sd"
    assert candidates[0]["scale_lower"] == "1"
    assert candidates[0]["scale_upper"] == "9"


def test_reader_uses_inline_range_bounds_for_row_level_bounds() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "Table 1. Values are means±SD (range).",
                    "Group A n=22 Group B n=29",
                    "Parity 0.7±3.0(0–2) 0.4±1.0(0–1) NS",
                ]
            ),
            "tables": [],
        }
    ]
    candidates = _candidate_inventory("article", pages, scales=[])

    assert candidates[0]["n"] == "22"
    assert candidates[0]["scale_lower"] == "0"
    assert candidates[0]["scale_upper"] == "2"
    assert candidates[1]["n"] == "29"
    assert candidates[1]["scale_lower"] == "0"
    assert candidates[1]["scale_upper"] == "1"


def test_reader_binds_cases_counts_and_gives_row_ranges_priority() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "GroupA(22cases) GroupB(29cases) Significancepvalue",
                    "Parity 0.7±3.0(0–2) 0.4±1.0(0–1) NS",
                ]
            ),
            "tables": [],
        }
    ]
    candidates = _candidate_inventory("article", pages, scales=[])

    assert candidates[0]["n"] == "22"
    assert candidates[1]["n"] == "29"


def test_reader_handles_binary_separate_mean_sd_columns() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "Variables (n= 720)",
                    "Variable M SD",
                    "Urban (1 = urban) .52 .48 .09*",
                ]
            ),
            "tables": [],
        }
    ]
    candidates = _candidate_inventory("article", pages, scales=[])

    assert candidates[0]["mean"] == "0.52"
    assert candidates[0]["sd"] == "0.48"
    assert candidates[0]["n"] == "720"
    assert candidates[0]["scale_lower"] == "0"
    assert candidates[0]["scale_upper"] == "1"
    assert candidates[0]["spread_label"] == "sd"


def test_reader_handles_glued_likert_sd_footer() -> None:
    pages = [
        {
            "page": 1,
            "text": "\n".join(
                [
                    "$4(n=18) $8(n=19)",
                    "Iamphysicallyuncomfortable 2.17(1.88) 1.97(1.68)",
                    "AllscaledquestionsaremeasuredonaLikertscalewith1=stronglydisagreeand9=stronglyagree.Standarddeviationsareinparentheses",
                ]
            ),
            "tables": [],
        }
    ]
    scales = _scale_inventory("article", pages)
    candidates = _candidate_inventory("article", pages, scales)

    assert scales
    assert candidates[0]["scale_lower"] == "1"
    assert candidates[0]["scale_upper"] == "9"
    assert candidates[0]["spread_label"] == "sd"


def test_known_scale_registry_matches_named_instruments() -> None:
    mmse = _known_scale_from_line("MMSE before operation 22.65 (0.13)")
    hama = _known_scale_from_line("HAMA before operation 24.34 +/- 0.19")
    hamd24 = _known_scale_from_line("24-item HAMD before operation 26.75 +/- 0.39")
    hdrs17 = _known_scale_from_line("17-item HDRS score 15.58 +/- 4.33")

    assert mmse == {"lower_bound": "0", "upper_bound": "30", "granularity": "1", "provenance": "known MMSE total-score registry"}
    assert hama == {"lower_bound": "0", "upper_bound": "56", "granularity": "1", "provenance": "known HAMA total-score registry"}
    assert hamd24 == {"lower_bound": "0", "upper_bound": "76", "granularity": "1", "provenance": "known HAMD-24 total-score registry"}
    assert hdrs17 == {"lower_bound": "0", "upper_bound": "52", "granularity": "1", "provenance": "known HAMD-17 total-score registry"}


def test_known_scale_registry_uses_instrument_field_for_hdrs17_bounds() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "hdrs17_row",
            "instrument": "17-item HDRS",
            "outcome_name": "Hamilton Depression Rating Scale score",
            "mean": "15.58",
            "sd": "4.33",
            "n": "12",
            "spread_label": "SD",
            "snippet": "High-dose ketamine 4 weeks HDRS 15.58 +/- 4.33.",
            "provenance": "Table 2",
        }
    )

    assert normalized["scale_lower"] == "0"
    assert normalized["scale_upper"] == "52"
    assert normalized["granularity"] == "1"
    assert normalized["input_qc_reason"] == "known_scale_registry_bounds_for_named_instrument"
    assert any(row["revision_category"] == "known_scale_registry_bounds_for_named_instrument" for row in revisions)


def test_math_triage_sends_bad_spread_positive_back_to_qc(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_005"
    math_dir = run_root / "deterministic_math"
    write_csv(
        math_dir / "deterministic_results.csv",
        [
            {
                **_candidate_row(
                    "cand_001",
                    snippet="Values are mean (SEM). Hot flash score 0.00 (3.00)",
                    spread_label="sd",
                ),
                "pre_math_qc_status": "approved",
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "method": "strict_range_plausibility",
                "math_message": "fixture",
                "max_sd": "0",
            }
        ],
    )
    lock_stage(run_root, "deterministic_math", math_dir)

    output = run_math_triage(tmp_path, "run_005")
    triage = read_csv(output / "triage_results.csv")[0]

    assert triage["triage_classification"] == "wrong_or_unsupported_input"
    assert triage["recommended_next_action"] == "return_to_pre_math_qc"


def test_arbiter_escalates_uncertain_positive(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_006"
    for stage in ["reader_pass", "input_builder_pass", "pre_math_qc", "deterministic_math"]:
        stage_dir = run_root / stage
        stage_dir.mkdir(parents=True, exist_ok=True)
        lock_stage(run_root, stage, stage_dir)
    triage_dir = run_root / "math_triage"
    write_csv(
        triage_dir / "triage_results.csv",
        [
            {
                **_candidate_row("cand_001"),
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "triage_classification": "wrong_or_unsupported_input",
            }
        ],
    )
    lock_stage(run_root, "math_triage", triage_dir)
    write_csv(run_root / "pre_math_qc" / "rejected_or_uncertain_inputs.csv", [])
    run_secondary_agentic_review(tmp_path, "run_006")

    output = run_arbiter(tmp_path, "run_006")
    arbiter = read_csv(output / "arbiter_results.csv")[0]

    assert arbiter["arbiter_classification"] == "agentic_review_unresolved"


def test_arbiter_refuses_confirmed_positive_without_required_evidence(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_007"
    for stage in ["reader_pass", "input_builder_pass", "pre_math_qc", "deterministic_math"]:
        stage_dir = run_root / stage
        stage_dir.mkdir(parents=True, exist_ok=True)
        lock_stage(run_root, stage, stage_dir)
    triage_dir = run_root / "math_triage"
    incomplete_evidence = _candidate_row("cand_001", snippet="", provenance="")
    write_csv(
        triage_dir / "triage_results.csv",
        [
            {
                **incomplete_evidence,
                "pre_math_qc_status": "approved",
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "triage_classification": "true_statistical_incompatibility",
            }
        ],
    )
    lock_stage(run_root, "math_triage", triage_dir)
    write_csv(run_root / "pre_math_qc" / "rejected_or_uncertain_inputs.csv", [])
    run_secondary_agentic_review(tmp_path, "run_007")

    output = run_arbiter(tmp_path, "run_007")
    arbiter = read_csv(output / "arbiter_results.csv")[0]

    assert arbiter["arbiter_classification"] == "agentic_review_unresolved"
    assert arbiter["arbiter_reason"] == "deterministic_math_flag_unresolved_after_agentic_review"


def test_simple_agentic_flow_confirms_deterministic_positive(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [_simple_candidate()])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    _write_simple_output(
        review_payload,
        "result_review",
        review_hash,
        [
            {
                **_simple_candidate(),
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "review_classification": "confirm_source_supported_math_flag",
                "evidence_defect": "",
            }
        ],
    )
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")

    validate_simple_agentic_run(tmp_path, "simple_run")
    output = finalize_simple_agentic_lock(tmp_path, "simple_run")
    final = read_csv(output / "locked_manuscript_database.csv")

    assert final[0]["arbiter_classification"] == "confirmed_range_plausibility_error"
    assert final[0]["deterministic_status"] == "flag"


def test_simple_claim_allows_in_progress_jobs_up_to_batch_size(tmp_path: Path) -> None:
    _prepare_simple_two_article_run(tmp_path, batch_size=2)

    first = read_json(claim_next_simple_job(tmp_path, "simple_two"))
    second = read_json(claim_next_simple_job(tmp_path, "simple_two"))
    third = read_json(claim_next_simple_job(tmp_path, "simple_two"))

    assert first["action"] == "simple_agent_job_claimed"
    assert second["action"] == "simple_agent_job_claimed"
    assert second["article_id"] != first["article_id"]
    assert third["action"] == "await_agent_output"
    assert third["reason"] == "batch_limit_reached"


def test_simple_agent_job_prompt_includes_deterministic_engine_contract(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)

    claim = read_json(claim_next_simple_job(tmp_path, "simple_run"))
    prompt_path = Path(claim["prompt_path"])
    prompt = prompt_path.read_text(encoding="utf-8")
    contract = read_json(prompt_path.parent / "job_contract.json")

    assert "## North Star" in prompt
    assert "looking for in-scope SPRITE/impossible-SD errors" in prompt
    assert "mean, reported SD, sample size n, bounded-scale" in prompt
    assert "## Deterministic Engine Contract" in prompt
    assert "Plain-Language Target" in prompt
    assert "Required Fields For A Math-Ready Row" in prompt
    assert "can any dataset of `n` bounded raw values produce" in prompt
    assert "Mean-only impossibility" in prompt
    assert "continuous_observed_range" in prompt
    assert "deterministic_engine_contract" in contract
    assert Path(contract["deterministic_engine_contract"]["path"]).exists()


def test_deterministic_engine_contract_doc_matches_prompt_constant() -> None:
    doc = (REPO_ROOT / "docs" / "DETERMINISTIC_ENGINE_CONTRACT.md").read_text(encoding="utf-8").strip()

    assert doc == DETERMINISTIC_ENGINE_CONTRACT


def test_simple_pre_math_normalizes_agent_alias_fields() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "row_id": "CAND-001",
            "construct": "Symptom score",
            "group_label": "Treatment",
            "mean": "1.20",
            "sd": "1.10",
            "n": "12",
            "scale_min": "0",
            "scale_max": "3",
            "evidence_snippet": "Values are mean +/- SD for the 0-3 symptom score.",
            "source_locator": "Table 2",
        }
    )

    assert normalized["candidate_id"] == "CAND-001"
    assert normalized["outcome_name"] == "Symptom score"
    assert normalized["arm"] == "Treatment"
    assert normalized["scale_lower"] == "0"
    assert normalized["scale_upper"] == "3"
    assert normalized["granularity"] == "1"
    assert normalized["spread_label"] == "SD"
    assert normalized["snippet"] == "Values are mean +/- SD for the 0-3 symptom score."
    assert normalized["provenance"] == "Table 2"
    assert {row["revision_category"] for row in revisions} >= {
        "agent_output_alias_normalization",
        "discrete_scale_granularity_normalization",
        "explicit_sd_label_inference",
    }


def test_simple_pre_math_normalizes_x_plus_minus_s_and_snippet_provenance() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "CAND-002",
            "outcome_name": "MMSE score",
            "mean": "22.65",
            "sd": "0.13",
            "n": "306",
            "scale_lower": "0",
            "scale_upper": "30",
            "granularity": "continuous_observed_range",
            "spread_label": "x +/- s",
            "snippet": "Table 3: A group n=306; MMSE score before operation 22.65 +/- 0.13.",
            "page": "3",
            "table_id": "Table 3",
        }
    )

    assert normalized["spread_label"] == "SD"
    assert normalized["granularity"] == "1"
    assert normalized["provenance"] == "3; Table 3"
    assert {row["revision_category"] for row in revisions} >= {
        "x_plus_minus_s_sd_normalization",
        "known_scale_registry_bounds_for_named_instrument",
        "snippet_location_provenance_normalization",
    }


def test_simple_pre_math_detects_agreement_scale_as_discrete() -> None:
    normalized, _ = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "row_id": "CAND-003",
            "measure": "I feel guilty",
            "mean": "3.44",
            "sd": "2.47",
            "n": "18",
            "scale_min": "1",
            "scale_max": "9",
            "spread_label": "SD",
            "provenance_snippet": "Table row cell 3.44 (2.47). Footnote: 1 = strongly disagree and 9 = strongly agree; standard deviations are in parentheses.",
            "page": "3",
            "table_id": "Table 2",
        }
    )

    assert normalized["granularity"] == "1"
    assert normalized["scale_lower"] == "1"
    assert normalized["scale_upper"] == "9"


def test_simple_pre_math_preserves_averaged_prime_fractional_granularity() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "CAND-004",
            "outcome_name": "Sexual arousal averaged across four primes",
            "mean": "1.36",
            "sd": "1.13",
            "n": "7",
            "scale_lower": "1",
            "scale_upper": "7",
            "granularity": "continuous_observed_range",
            "spread_label": "SD",
            "snippet": "Participants rated each prime from 1 = not at all to 7 = very much; ratings were averaged across four primes.",
            "provenance": "Table 2 and Methods",
        }
    )

    assert normalized["granularity"] == "0.25"
    assert any(row["revision_category"] == "explicit_composite_average_granularity" for row in revisions)


def test_simple_pre_math_keeps_single_item_likert_granularity_one() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "CAND-005",
            "outcome_name": "Single-item confidence rating",
            "mean": "4.20",
            "sd": "1.10",
            "n": "18",
            "scale_lower": "1",
            "scale_upper": "7",
            "granularity": "continuous_observed_range",
            "spread_label": "SD",
            "snippet": "Participants rated confidence on a single item from 1 = not at all to 7 = very much.",
            "provenance": "Table 1",
        }
    )

    assert normalized["granularity"] == "1"
    assert not any(row["revision_category"] == "explicit_composite_average_granularity" for row in revisions)


def test_simple_pre_math_uses_named_known_scale_registry_when_bounds_missing() -> None:
    normalized, revisions = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "CAND-HAMA",
            "outcome_name": "HAMA score",
            "mean": "24.34",
            "sd": "0.19",
            "n": "337",
            "spread_label": "Mean (sd)",
            "snippet": "Table 4 reports B group HAMA score 24.34 (0.19), n=337.",
            "provenance": "Table 4",
        }
    )
    approval, reason = _simple_math_input_approval(normalized)

    assert normalized["scale_lower"] == "0"
    assert normalized["scale_upper"] == "56"
    assert normalized["granularity"] == "1"
    assert normalized["input_status"] == "ready_for_qc"
    assert approval == "approved"
    assert reason == "approved_for_deterministic_math"
    assert any(row["revision_category"] == "known_scale_registry_bounds_for_named_instrument" for row in revisions)


def test_simple_pre_math_rejects_non_integer_sample_size() -> None:
    approval, reason = _simple_math_input_approval(_simple_candidate(n="6.64"))

    assert approval == "rejected"
    assert reason == "invalid_sample_size_n"


def test_pre_math_qc_rejects_non_integer_sample_size() -> None:
    approval, reason = _pre_math_approval(_candidate_row("bad-n", n="6.64"), duplicate=False)

    assert approval == "rejected"
    assert reason == "invalid_sample_size_n"


def test_simple_pre_math_uses_hamd_24_registry_only_with_item_count_context() -> None:
    normalized, _ = _normalize_pre_math_row(
        {
            "article_id": "article-1",
            "candidate_id": "CAND-HAMD24",
            "outcome_name": "HAMD score",
            "mean": "26.75",
            "sd": "0.39",
            "n": "337",
            "spread_label": "Mean (sd)",
            "snippet": "Table 4 reports B group HAMD score 26.75 (0.39), n=337.",
            "support_reason": "Methods state the HAMD scale has 24 items.",
            "provenance": "Table 4 and methods",
        }
    )

    assert normalized["scale_lower"] == "0"
    assert normalized["scale_upper"] == "76"
    assert normalized["granularity"] == "1"


def test_simple_review_can_add_missed_negative_candidate(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    review_payload.mkdir(parents=True, exist_ok=True)
    write_csv(review_payload / "review_results.csv", [])
    write_csv(
        review_payload / "missed_candidate_review.csv",
        [{**_simple_candidate(candidate_id="missed_cand"), "review_classification": "missed_defensible_candidate"}],
    )
    write_csv(review_payload / "false_positive_review.csv", [])
    write_csv(review_payload / "unsupported_review.csv", [])
    _write_attestation(review_payload, "result_review", ["article-1"], prompt_hash=review_hash)
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")

    validate_simple_agentic_run(tmp_path, "simple_run")
    output = finalize_simple_agentic_lock(tmp_path, "simple_run")
    final = read_csv(output / "locked_manuscript_database.csv")

    assert any(row["candidate_id"] == "missed_cand" for row in final)
    assert any(row["arbiter_classification"] == "confirmed_range_plausibility_error" for row in final)


def test_simple_final_lock_suppresses_post_review_duplicate_positive(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [_simple_candidate(candidate_id="initial_cand")])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    review_payload.mkdir(parents=True, exist_ok=True)
    write_csv(review_payload / "review_results.csv", [])
    write_csv(
        review_payload / "missed_candidate_review.csv",
        [{**_simple_candidate(candidate_id="post_review_duplicate"), "review_classification": "missed_defensible_candidate"}],
    )
    write_csv(review_payload / "false_positive_review.csv", [])
    write_csv(review_payload / "unsupported_review.csv", [])
    _write_attestation(review_payload, "result_review", ["article-1"], prompt_hash=review_hash)
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")

    validate_simple_agentic_run(tmp_path, "simple_run")
    output = finalize_simple_agentic_lock(tmp_path, "simple_run")
    final = read_csv(output / "locked_manuscript_database.csv")
    log = read_csv(output / "agentic_finalization_log.csv")

    positives = [row for row in final if row["final_classification"] == "confirmed_range_plausibility_error"]
    assert len(positives) == 1
    assert any(row["agentic_final_lock_status"] == "duplicate_suppressed" for row in log)


def test_build_paper_verdicts_creates_yes_report_for_confirmed_positive(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [_simple_candidate()])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    _write_simple_output(
        review_payload,
        "result_review",
        review_hash,
        [
            {
                **_simple_candidate(),
                "deterministic_status": "flag",
                "check_type": "range_plausibility_error",
                "review_classification": "confirm_source_supported_math_flag",
            }
        ],
    )
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")
    finalize_simple_agentic_lock(tmp_path, "simple_run")

    output = build_paper_verdicts(tmp_path, "simple_run")
    verdict = read_csv(output / "paper_verdicts.csv")[0]
    report = (output / "article_reports" / "article-1.md").read_text(encoding="utf-8")

    assert verdict["verdict"] == "yes_sprite_error_found"
    assert verdict["has_in_scope_sprite_error"] == "yes"
    assert "YES: SPRITE/impossible-SD error found" in report
    assert "check=range_plausibility_error" in report


def test_build_paper_verdicts_creates_no_report_for_clean_paper(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    _write_simple_output(review_payload, "result_review", review_hash, [])
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")
    finalize_simple_agentic_lock(tmp_path, "simple_run")

    output = build_paper_verdicts(tmp_path, "simple_run")
    verdict = read_csv(output / "paper_verdicts.csv")[0]

    assert verdict["verdict"] == "no_in_scope_sprite_error_found"
    assert verdict["has_in_scope_sprite_error"] == "no"
    assert verdict["verdict_reason"] == "No defensible mean + SD + n + bounded-scale candidate was found."


def test_paper_negative_reason_prefers_math_clean_over_rejected_noise() -> None:
    reason = _paper_negative_reason(
        final_rows=[{"article_id": "article-1", "check_type": "clean_or_unresolved"}],
        approved_rows=[{"article_id": "article-1", "candidate_id": "clean-row"}],
        rejected_rows=[{"article_id": "article-1", "reason": "unclear SEM-like duplicate cell"}],
        unsupported_rows=[],
    )

    assert reason == "Candidate rows were reviewed and deterministic math found no in-scope SPRITE/impossible-SD error."


def test_build_paper_verdicts_creates_unsupported_for_source_failure(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "source_blocked_run"
    write_csv(
        run_root / "blind_workspace" / "source_manifest.csv",
        [{"article_id": "article-1", "title": "Blocked PDF"}],
    )
    final_dir = run_root / "agentic_final_lock"
    write_csv(
        final_dir / "locked_manuscript_database.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "source-blocked",
                "final_classification": "unsupported_insufficient_evidence",
                "arbiter_classification": "unsupported_insufficient_evidence",
                "unsupported_reason": "pdf_unreadable_no_extractable_text",
            }
        ],
    )
    write_json(final_dir / "agentic_final_lock_manifest.json", {"schema_version": "agentic_final_lock_v2"})
    lock_stage(run_root, "agentic_final_lock", final_dir)

    output = build_paper_verdicts(tmp_path, "source_blocked_run")
    verdict = read_csv(output / "paper_verdicts.csv")[0]

    assert verdict["verdict"] == "unsupported_source_or_evidence"
    assert verdict["has_in_scope_sprite_error"] == "unsupported"


def test_simple_review_reruns_reviewer_promoted_schema_before_final_lock(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    review_payload.mkdir(parents=True, exist_ok=True)
    write_csv(review_payload / "review_results.csv", [])
    write_csv(
        review_payload / "missed_candidate_review.csv",
        [
            {
                "article_id": "article-1",
                "row_id": "promoted_cand",
                "missed_candidate_decision": "send_for_fresh_deterministic_math",
                "fresh_math_request_reason": "Mean, SD, n, and named scale are present.",
                "needed_bound_source": "known-scale registry match required before deterministic math",
                "outcome": "Symptom score",
                "group_label": "Treatment",
                "mean_for_fresh_math": "0.50",
                "mean_reported_text": "0.50",
                "sd_reported_text": "1.00",
                "n": "10",
                "scale_lower": "0",
                "scale_upper": "1",
                "granularity": "continuous_observed_range",
                "spread_label": "Mean (sd)",
                "provenance": "Table 1",
                "snippet": "Values are mean (SD). Symptom score 0.50 (1.00), n=10.",
                "review_note": "All math-ready fields are present.",
            }
        ],
    )
    write_csv(review_payload / "false_positive_review.csv", [])
    write_csv(review_payload / "unsupported_review.csv", [])
    _write_attestation(review_payload, "result_review", ["article-1"], prompt_hash=review_hash)
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")

    validate_simple_agentic_run(tmp_path, "simple_run")
    output = finalize_simple_agentic_lock(tmp_path, "simple_run")
    final = read_csv(output / "locked_manuscript_database.csv")
    post_review = tmp_path / "artifacts" / "agentic_runs" / "simple_run" / "post_review_deterministic_math"

    assert any(row["candidate_id"] == "promoted_cand" for row in final)
    assert any(row["arbiter_classification"] == "confirmed_range_plausibility_error" for row in final)
    assert read_csv(post_review / "approved_math_inputs.csv")[0]["candidate_id"] == "promoted_cand"
    assert read_csv(post_review / "deterministic_results.csv")[0]["deterministic_status"] == "flag"


def test_simple_review_reopens_known_scale_unsupported_rows_before_final_lock(tmp_path: Path) -> None:
    _prepare_simple_one_article_run(tmp_path)
    evidence_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    evidence_hash = _claim_hash(evidence_claim_path)
    evidence_payload = tmp_path / "simple_payloads" / "evidence"
    _write_simple_output(evidence_payload, "evidence_extraction", evidence_hash, [])
    import_simple_agent_output(tmp_path, "simple_run", "evidence_extraction", "article-1", evidence_payload, "simple-agent-1")

    run_simple_deterministic_math(tmp_path, "simple_run")

    review_claim_path = claim_next_simple_job(tmp_path, "simple_run")
    review_hash = _claim_hash(review_claim_path)
    review_payload = tmp_path / "simple_payloads" / "review"
    review_payload.mkdir(parents=True, exist_ok=True)
    write_csv(review_payload / "review_results.csv", [])
    write_csv(review_payload / "missed_candidate_review.csv", [])
    write_csv(review_payload / "false_positive_review.csv", [])
    write_csv(
        review_payload / "unsupported_review.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "hama_known_scale",
                "outcome": "HAMA score",
                "instrument": "Hamilton Anxiety Rating Scale",
                "arm": "Treatment",
                "mean": "24.34",
                "sd": "0.19",
                "n": "337",
                "evidence_defect": "wrong_bounds",
                "unsupported_reason": "missing_scale_bounds_and_granularity_in_pdf",
                "review_decision": "keep_unsupported",
                "review_note": "Mean SD and n are present but allowed inputs do not provide same-scale bounds.",
                "snippet": "B group HAMA score before operation 24.34 +/- 0.19.",
                "provenance": "Table 4",
            }
        ],
    )
    _write_attestation(review_payload, "result_review", ["article-1"], prompt_hash=review_hash)
    import_simple_agent_output(tmp_path, "simple_run", "result_review", "article-1", review_payload, "simple-agent-2")

    validate_simple_agentic_run(tmp_path, "simple_run")
    finalize_simple_agentic_lock(tmp_path, "simple_run")
    post_review = tmp_path / "artifacts" / "agentic_runs" / "simple_run" / "post_review_deterministic_math"
    approved = read_csv(post_review / "approved_math_inputs.csv")

    assert approved[0]["candidate_id"] == "hama_known_scale"
    assert approved[0]["scale_lower"] == "0"
    assert approved[0]["scale_upper"] == "56"
    assert approved[0]["post_review_source"] == "unsupported_review_known_scale_registry"
