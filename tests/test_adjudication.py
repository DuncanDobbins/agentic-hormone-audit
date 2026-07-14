from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image as PILImage
from reportlab.pdfgen import canvas

from ahaudit.adjudication import (
    CANDIDATE_HEADERS,
    SCREENSHOT_HEADERS,
    TABLE_HEADERS,
    _clopper_pearson,
    _external_scale_index,
    _unavailable_tables_accounted_for,
    _validate_final_decision,
    build_adjudication_packet,
    claim_next_adjudication_job,
    finalize_independent_adjudication,
    import_adjudication_output,
    invalidate_adjudication_output,
    prepare_independent_adjudication,
    record_adjudication_agent_spawn,
    run_adjudication_math,
    validate_independent_adjudication,
)
from ahaudit.utils import read_csv, read_json, sha256_file, write_csv, write_json


def _write_pdf(path: Path, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = canvas.Canvas(str(path))
    document.drawString(72, 740, label)
    document.drawString(72, 710, "Table 1. Values are mean (SD). Scale range 0 to 1.")
    document.save()


def test_unresolved_decision_allows_unavailable_tables() -> None:
    _validate_final_decision(
        "article-001",
        "unresolved",
        {"all_tables_reviewed": False, "evidence_sufficient": False},
        [],
        [],
    )


def test_no_error_decision_requires_complete_table_review() -> None:
    with pytest.raises(ValueError, match="complete table review"):
        _validate_final_decision(
            "article-001",
            "no_error",
            {"all_tables_reviewed": False, "evidence_sufficient": False},
            [],
            [],
        )


def _prepare_source_run(root: Path) -> None:
    run_root = root / "artifacts" / "agentic_runs" / "source_run"
    input_dir = run_root / "blind_workspace" / "input_papers"
    rows = []
    verdicts = []
    for article_id, verdict in [
        ("positive-paper", "yes_sprite_error_found"),
        ("negative-paper", "no_in_scope_sprite_error_found"),
        ("second-negative", "no_in_scope_sprite_error_found"),
    ]:
        pdf = input_dir / f"{article_id}.pdf"
        _write_pdf(pdf, article_id)
        rows.append(
            {
                "article_id": article_id,
                "source_filename": pdf.name,
                "blind_pdf_path": f"input_papers/{pdf.name}",
                "sha256": sha256_file(pdf),
                "title": article_id,
                "journal": "fixture",
                "year": "2026",
                "eligibility_status": "eligible",
                "in_scope": "yes",
            }
        )
        verdicts.append(
            {
                "article_id": article_id,
                "verdict": verdict,
                "has_in_scope_sprite_error": "yes" if verdict == "yes_sprite_error_found" else "no",
            }
        )
    write_csv(run_root / "blind_workspace" / "source_manifest.csv", rows)
    write_csv(run_root / "paper_verdicts" / "paper_verdicts.csv", verdicts)
    write_json(run_root / "stage_locks" / "agentic_final_lock.lock.json", {"stage": "agentic_final_lock"})


def _candidate(article_id: str, role: str, *, positive: bool) -> dict[str, str]:
    row = dict.fromkeys(CANDIDATE_HEADERS, "")
    row.update(
        {
            "article_id": article_id,
            "candidate_id": f"{article_id}-{role}",
            "reviewer_role": role,
            "outcome_name": "Bounded symptom score",
            "instrument": "Fixture scale",
            "instrument_version": "1",
            "domain": "total",
            "arm": "treatment",
            "timepoint": "week 4",
            "mean_reported_text": "0.50",
            "mean": "0.50",
            "sd_reported_text": "2.00" if positive else "0.50",
            "sd": "2.00" if positive else "0.50",
            "spread_label": "SD",
            "spread_label_evidence": "Values are mean (SD).",
            "n": "10",
            "n_evidence": "Treatment n=10",
            "scale_lower": "0",
            "scale_upper": "1",
            "granularity": "continuous_observed_range",
            "bounds_source_type": "pdf_methods",
            "bounds_evidence": "Scale range 0 to 1.",
            "pdf_page": "1",
            "table_id": "Table 1",
            "row_label": "Bounded symptom score",
            "short_quote": "Values are mean (SD).",
            "screenshot_id": f"shot-{article_id}-{role}",
            "provenance": "PDF page 1, Table 1",
            "evidence_status": "math_ready",
            "plausible_in_scope": "yes",
            "external_source_needed": "no",
        }
    )
    return row


def _write_review_payload(
    path: Path,
    article_id: str,
    role: str,
    pdf_hash: str,
    prompt_hash: str,
    *,
    positive: bool,
) -> None:
    path.mkdir(parents=True)
    screenshot_dir = path / "screenshots"
    screenshot_dir.mkdir()
    screenshot = screenshot_dir / "table.png"
    PILImage.new("RGB", (1200, 500), "white").save(screenshot)
    candidate = _candidate(article_id, role, positive=positive)
    write_json(
        path / "paper_review.json",
        {
            "article_id": article_id,
            "source_pdf_sha256": pdf_hash,
            "reviewer_role": role,
            "full_paper_review_complete": True,
            "pages_reviewed": 1,
            "tables_total": 1,
            "tables_reviewed": 1,
            "supplement_references_checked": True,
            "evidence_status": "candidates_ready_for_math",
            "requires_second_review": False,
            "rationale": "Complete fixture review.",
        },
    )
    write_csv(path / "candidates.csv", [candidate], CANDIDATE_HEADERS)
    table = dict.fromkeys(TABLE_HEADERS, "")
    table.update(
        {
            "article_id": article_id,
            "table_id": "Table 1",
            "pdf_page": "1",
            "checked": "yes",
            "contains_mean_sd": "yes",
        }
    )
    write_csv(path / "table_inventory.csv", [table], TABLE_HEADERS)
    shot = dict.fromkeys(SCREENSHOT_HEADERS, "")
    shot.update(
        {
            "article_id": article_id,
            "screenshot_id": candidate["screenshot_id"],
            "candidate_id": candidate["candidate_id"],
            "pdf_page": "1",
            "image_path": "screenshots/table.png",
            "image_sha256": sha256_file(screenshot),
            "crop_left": "0",
            "crop_top": "0",
            "crop_right": "1200",
            "crop_bottom": "500",
            "description": "Table 1 row",
        }
    )
    write_csv(path / "screenshots_manifest.csv", [shot], SCREENSHOT_HEADERS)
    (path / "review_notes.md").write_text("Complete independent fixture review.\n", encoding="utf-8")
    _write_attestation(path, article_id, role, pdf_hash, prompt_hash)


def _write_arbiter_payload(
    path: Path,
    article_id: str,
    pdf_hash: str,
    prompt_hash: str,
    *,
    confirmed: bool,
) -> None:
    path.mkdir(parents=True)
    write_json(
        path / "paper_adjudication.json",
        {
            "article_id": article_id,
            "final_classification": "confirmed_error" if confirmed else "no_error",
            "rationale": "Deterministic flag confirmed." if confirmed else "Complete review found no deterministic error.",
            "confirmed_candidate_ids": [f"{article_id}-reviewer_a"] if confirmed else [],
            "unresolved_candidate_ids": [],
            "all_tables_reviewed": True,
            "evidence_sufficient": True,
        },
    )
    write_csv(
        path / "candidate_adjudication.csv",
        [
            {
                "article_id": article_id,
                "candidate_id": f"{article_id}-reviewer_a",
                "final_candidate_classification": "confirmed_error" if confirmed else "no_error",
                "evidence_assessment": "supported",
                "deterministic_assessment": "flag" if confirmed else "clean",
                "reasoning": "Fixture arbitration.",
            }
        ],
    )
    write_csv(path / "disagreement_log.csv", [])
    (path / "arbiter_reasoning.md").write_text("Fixture arbitration.\n", encoding="utf-8")
    _write_attestation(path, article_id, "arbiter", pdf_hash, prompt_hash)


def _write_attestation(path: Path, article_id: str, role: str, pdf_hash: str, prompt_hash: str) -> None:
    write_json(
        path / "agent_attestation.json",
        {
            "role": role,
            "article_id": article_id,
            "pdf_hash": pdf_hash,
            "prompt_hash": prompt_hash,
            "fresh_context": True,
            "allowed_inputs_used": ["blind PDF and job prompt"],
            "forbidden_inputs_used": [],
            "forbidden_inputs_not_used": True,
            "model": "fixture",
            "settings": {},
            "timestamp": "2026-07-13T00:00:00Z",
            "output_hash": "computed_at_import",
        },
    )


def _claim_import_review_jobs(root: Path, adjudication_id: str) -> None:
    adjudication_root = root / "artifacts" / "agentic_runs" / "source_run" / "adjudication_runs" / adjudication_id
    selection = {row["article_id"]: row for row in read_csv(adjudication_root / "selection_manifest.csv")}
    while True:
        claim = read_json(claim_next_adjudication_job(root, "source_run", adjudication_id))
        if claim["action"] != "adjudication_job_claimed":
            break
        article_id = claim["article_id"]
        role = claim["role"]
        if role == "arbiter":
            _write_arbiter_payload(
                adjudication_root / "fixture_outputs" / role / article_id,
                article_id,
                selection[article_id]["pdf_sha256"],
                claim["prompt_hash"],
                confirmed=article_id == "positive-paper",
            )
        else:
            _write_review_payload(
                adjudication_root / "fixture_outputs" / role / article_id,
                article_id,
                role,
                selection[article_id]["pdf_sha256"],
                claim["prompt_hash"],
                positive=article_id == "positive-paper",
            )
        subagent_id = f"agent-{role}-{article_id}"
        record_adjudication_agent_spawn(root, "source_run", adjudication_id, article_id, role, subagent_id)
        import_adjudication_output(
            root,
            "source_run",
            adjudication_id,
            article_id,
            role,
            adjudication_root / "fixture_outputs" / role / article_id,
            subagent_id,
        )


def test_prepare_independent_adjudication_locks_targets_and_seeded_no_sample(tmp_path: Path) -> None:
    _prepare_source_run(tmp_path)

    output = prepare_independent_adjudication(
        tmp_path, "source_run", "adjudication_001", no_sample_size=1, seed=20260713
    )

    selection = read_csv(output / "selection_manifest.csv")
    assert {row["selection_group"] for row in selection} == {"target_yes", "no_random_sample"}
    jobs = read_csv(output / "job_ledger.csv")
    assert sum(row["article_id"] == "positive-paper" for row in jobs) == 2
    assert len(jobs) == 3
    assert (output / "locks" / "prepared.lock.json").exists()


def test_independent_adjudication_end_to_end(tmp_path: Path) -> None:
    _prepare_source_run(tmp_path)
    prepare_independent_adjudication(
        tmp_path, "source_run", "adjudication_001", no_sample_size=1, seed=20260713
    )

    _claim_import_review_jobs(tmp_path, "adjudication_001")
    run_adjudication_math(tmp_path, "source_run", "adjudication_001")
    _claim_import_review_jobs(tmp_path, "adjudication_001")
    output = finalize_independent_adjudication(tmp_path, "source_run", "adjudication_001")

    verdicts = {row["article_id"]: row for row in read_csv(output / "adjudicated_paper_verdicts.csv")}
    assert verdicts["positive-paper"]["adjudicated_classification"] == "confirmed_error"
    sampled_no = next(row for row in verdicts.values() if row["selection_group"] == "no_random_sample")
    assert sampled_no["adjudicated_classification"] == "no_error"

    packet = build_adjudication_packet(tmp_path, "source_run", "adjudication_001")
    validate_independent_adjudication(tmp_path, "source_run", "adjudication_001")
    assert (packet / "internal" / "publication_evidence_packet_internal.pdf").exists()
    assert (packet / "public_safe" / "publication_evidence_packet_public_safe.pdf").exists()
    assert (packet / "internal" / "START_HERE.md").exists()
    assert (packet / "public_safe" / "master_paper_review.csv").exists()
    assert (packet / "public_safe" / "workflow_diagram.md").exists()
    assert (packet / "public_safe" / "methodology_and_calibration_history.md").exists()
    assert (packet / "public_safe" / "reproducibility_guide.md").exists()
    assert (packet / "public_safe" / "agent_role_contracts.md").exists()
    assert (packet / "internal" / "paper_reports" / "positive-paper" / "REPORT.md").exists()
    assert (packet / "public_safe" / "paper_reports" / "positive-paper" / "REPORT.md").exists()
    assert not list((packet / "public_safe").rglob("*.png"))
    public_hash_manifest = read_csv(packet / "public_safe" / "input_hash_manifest.csv")
    assert all("/" not in row["path"] for row in public_hash_manifest)


def test_locked_adjudication_output_can_be_preserved_and_reopened(tmp_path: Path) -> None:
    _prepare_source_run(tmp_path)
    output = prepare_independent_adjudication(
        tmp_path, "source_run", "adjudication_001", no_sample_size=1, seed=20260713
    )
    claim = read_json(claim_next_adjudication_job(tmp_path, "source_run", "adjudication_001"))
    article_id = claim["article_id"]
    role = claim["role"]
    selection = {row["article_id"]: row for row in read_csv(output / "selection_manifest.csv")}
    fixture = output / "fixture_outputs" / role / article_id
    _write_review_payload(
        fixture,
        article_id,
        role,
        selection[article_id]["pdf_sha256"],
        claim["prompt_hash"],
        positive=article_id == "positive-paper",
    )
    subagent_id = "agent-invalidated-attempt"
    record_adjudication_agent_spawn(
        tmp_path, "source_run", "adjudication_001", article_id, role, subagent_id
    )
    import_adjudication_output(
        tmp_path,
        "source_run",
        "adjudication_001",
        article_id,
        role,
        fixture,
        subagent_id,
    )

    record = invalidate_adjudication_output(
        tmp_path,
        "source_run",
        "adjudication_001",
        article_id,
        role,
        "reviewer disclosed forbidden prior-project context",
    )

    assert record.exists()
    preserved = output / "invalidated_outputs" / role / article_id / "attempt_01"
    assert (preserved / "original_lock.json").exists()
    assert (preserved / "payload" / "paper_review.json").exists()
    job = next(
        row
        for row in read_csv(output / "job_ledger.csv")
        if row["article_id"] == article_id and row["role"] == role
    )
    assert job["status"] == "failed"
    assert job["retry_count"] == "1"
    reclaimed = read_json(claim_next_adjudication_job(tmp_path, "source_run", "adjudication_001"))
    assert (reclaimed["article_id"], reclaimed["role"]) == (article_id, role)


def test_zero_miss_clopper_pearson_reports_nonzero_upper_bound() -> None:
    lower, upper = _clopper_pearson(0, 60)

    assert lower == 0
    assert 0.05 < upper < 0.07


def test_unavailable_supplement_tables_can_remain_explicitly_unresolved() -> None:
    review = {
        "evidence_status": "unresolved_evidence",
        "requires_second_review": True,
        "supplement_references_checked": True,
    }
    inventory = [
        {"checked": "true", "caption": "Table 1", "notes": "Reviewed in PDF."},
        {
            "checked": "false",
            "caption": "Table S1",
            "notes": "Referenced separate supplement was not embedded in the assigned PDF.",
        },
    ]

    assert _unavailable_tables_accounted_for(review, inventory)


def test_unavailable_supplement_tables_accept_not_included_wording() -> None:
    review = {
        "evidence_status": "unresolved_evidence",
        "requires_second_review": True,
        "supplement_references_checked": True,
    }
    inventory = [
        {"checked": "true", "caption": "Funding table", "notes": "Reviewed in PDF."},
        {
            "checked": "false",
            "caption": "Table S1",
            "notes": "Referenced but not included or embedded in the supplied PDF.",
        },
    ]

    assert _unavailable_tables_accounted_for(review, inventory)


def test_external_scale_index_accepts_locked_verified_status(tmp_path: Path) -> None:
    payload = tmp_path / "agent_outputs" / "external_scale_verifier" / "article-1" / "payload"
    write_csv(
        payload / "scale_evidence.csv",
        [
            {
                "article_id": "article-1",
                "candidate_id": "candidate-1",
                "verification_status": "verified",
                "instrument": "Fixture scale",
                "scale_lower": "0",
                "scale_upper": "10",
                "granularity": "1",
            }
        ],
    )
    jobs = [
        {
            "article_id": "article-1",
            "role": "external_scale_verifier",
            "status": "locked",
        }
    ]

    index = _external_scale_index(tmp_path, jobs)

    assert index[("article-1", "candidate-1")]["scale_upper"] == "10"
