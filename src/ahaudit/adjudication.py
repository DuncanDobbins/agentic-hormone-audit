from __future__ import annotations

import json
import math
import platform
import random
import shutil
import sys
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ahaudit.sprite_math import check_range_plausibility, rounding_interval, run_statistical_check
from ahaudit.utils import (
    directory_digest,
    file_manifest,
    read_csv,
    read_json,
    sha256_file,
    sha256_text,
    slugify,
    utc_now_iso,
    write_csv,
    write_json,
)
from ahaudit.workflow import DETERMINISTIC_ENGINE_CONTRACT, METHOD_FRAMING, repo_paths

ADJUDICATION_SCHEMA_VERSION = "independent_adjudication_v1"
REVIEW_ROLES = {"reviewer_a", "reviewer_b", "external_scale_verifier", "arbiter"}
VERIFIED_EXTERNAL_SCALE_STATUSES = {"verified", "verified_exact_match", "verified_scale_only"}
FINAL_CLASSIFICATIONS = {"confirmed_error", "no_error", "unresolved"}
TARGET_VERDICTS = {"yes_sprite_error_found", "unsupported_source_or_evidence"}
NO_VERDICT = "no_in_scope_sprite_error_found"

JOB_HEADERS = [
    "run_id",
    "adjudication_id",
    "article_id",
    "role",
    "status",
    "subagent_id",
    "prompt_hash",
    "pdf_hash",
    "output_hash",
    "created_at",
    "started_at",
    "locked_at",
    "retry_count",
    "output_path",
    "lock_path",
    "last_error",
]

CANDIDATE_HEADERS = [
    "article_id",
    "candidate_id",
    "reviewer_role",
    "outcome_name",
    "instrument",
    "instrument_version",
    "domain",
    "arm",
    "timepoint",
    "mean_reported_text",
    "mean",
    "sd_reported_text",
    "sd",
    "spread_label",
    "spread_label_evidence",
    "n",
    "n_evidence",
    "scale_lower",
    "scale_upper",
    "granularity",
    "bounds_source_type",
    "bounds_evidence",
    "pdf_page",
    "printed_page",
    "table_id",
    "row_label",
    "short_quote",
    "screenshot_id",
    "provenance",
    "evidence_status",
    "plausible_in_scope",
    "external_source_needed",
    "uncertainty_reason",
]

TABLE_HEADERS = [
    "article_id",
    "table_id",
    "pdf_page",
    "printed_page",
    "caption",
    "checked",
    "contains_mean_sd",
    "notes",
]

SCREENSHOT_HEADERS = [
    "article_id",
    "screenshot_id",
    "candidate_id",
    "pdf_page",
    "image_path",
    "image_sha256",
    "crop_left",
    "crop_top",
    "crop_right",
    "crop_bottom",
    "description",
]

MATH_HEADERS = [
    *CANDIDATE_HEADERS,
    "engine_status",
    "engine_check_type",
    "engine_method",
    "engine_message",
    "engine_max_sd",
    "reference_status",
    "reference_check_type",
    "reference_message",
    "reference_max_sd",
    "engine_reference_agreement",
]

REQUIRED_REVIEW_FILES = {
    "reviewer_a": [
        "paper_review.json",
        "candidates.csv",
        "table_inventory.csv",
        "screenshots_manifest.csv",
        "review_notes.md",
        "agent_attestation.json",
    ],
    "reviewer_b": [
        "paper_review.json",
        "candidates.csv",
        "table_inventory.csv",
        "screenshots_manifest.csv",
        "review_notes.md",
        "agent_attestation.json",
    ],
    "external_scale_verifier": [
        "scale_evidence.csv",
        "source_notes.md",
        "agent_attestation.json",
    ],
    "arbiter": [
        "paper_adjudication.json",
        "candidate_adjudication.csv",
        "disagreement_log.csv",
        "arbiter_reasoning.md",
        "agent_attestation.json",
    ],
}


def prepare_independent_adjudication(
    root: Path,
    run_id: str,
    adjudication_id: str,
    *,
    no_sample_size: int = 60,
    seed: int = 20260713,
) -> Path:
    run_root = repo_paths(root)["agentic_runs"] / run_id
    verdict_path = run_root / "paper_verdicts" / "paper_verdicts.csv"
    source_manifest_path = run_root / "blind_workspace" / "source_manifest.csv"
    final_lock_path = run_root / "stage_locks" / "agentic_final_lock.lock.json"
    if not verdict_path.exists() or not source_manifest_path.exists() or not final_lock_path.exists():
        raise FileNotFoundError("The source run must have locked paper verdicts and an Agentic Final Lock.")

    adjudication_root = _adjudication_root(root, run_id, adjudication_id)
    if adjudication_root.exists():
        raise FileExistsError(f"Refusing to overwrite adjudication run: {adjudication_root}")
    adjudication_root.mkdir(parents=True)
    (adjudication_root / "job_prompts").mkdir()
    (adjudication_root / "agent_outputs").mkdir()

    verdicts = read_csv(verdict_path)
    source_rows = read_csv(source_manifest_path)
    targets = [row for row in verdicts if row.get("verdict") in TARGET_VERDICTS]
    no_rows = sorted(
        [row for row in verdicts if row.get("verdict") == NO_VERDICT],
        key=lambda row: row["article_id"],
    )
    if not 0 <= no_sample_size <= len(no_rows):
        raise ValueError(f"no_sample_size must be between 0 and {len(no_rows)}.")
    sampled_ids = set(random.Random(seed).sample([row["article_id"] for row in no_rows], no_sample_size))
    selected = targets + [row for row in no_rows if row["article_id"] in sampled_ids]

    selection_rows: list[dict[str, str]] = []
    hash_rows: list[dict[str, str]] = []
    job_rows: list[dict[str, str]] = []
    for verdict in sorted(selected, key=lambda row: row["article_id"]):
        article_id = verdict["article_id"]
        source = _source_for_verdict(verdict, source_rows)
        pdf_path = run_root / "blind_workspace" / source["blind_pdf_path"]
        observed_hash = sha256_file(pdf_path)
        if observed_hash != source.get("sha256"):
            raise ValueError(f"Source PDF hash mismatch for {article_id}.")
        selection_group = (
            "target_yes"
            if verdict["verdict"] == "yes_sprite_error_found"
            else "target_unsupported"
            if verdict["verdict"] == "unsupported_source_or_evidence"
            else "no_random_sample"
        )
        dual_review = selection_group in {"target_yes", "target_unsupported"}
        selection_rows.append(
            {
                "article_id": article_id,
                "source_filename": source.get("source_filename", ""),
                "pdf_path": str(pdf_path),
                "pdf_sha256": observed_hash,
                "selection_group": selection_group,
                "review_requirement": "dual_independent" if dual_review else "single_with_escalation",
                "original_verdict": verdict["verdict"],
                "selected_by_seed": str(seed) if selection_group == "no_random_sample" else "",
            }
        )
        hash_rows.append(
            {
                "artifact_type": "source_pdf",
                "article_id": article_id,
                "path": str(pdf_path),
                "sha256": observed_hash,
                "bytes": str(pdf_path.stat().st_size),
            }
        )
        job_rows.append(_job_row(run_id, adjudication_id, article_id, "reviewer_a", observed_hash))
        if dual_review:
            job_rows.append(_job_row(run_id, adjudication_id, article_id, "reviewer_b", observed_hash))

    for artifact_type, path in [
        ("original_verdicts", verdict_path),
        ("source_manifest", source_manifest_path),
        ("original_final_lock", final_lock_path),
    ]:
        hash_rows.append(
            {
                "artifact_type": artifact_type,
                "article_id": "",
                "path": str(path),
                "sha256": sha256_file(path),
                "bytes": str(path.stat().st_size),
            }
        )

    write_csv(adjudication_root / "selection_manifest.csv", selection_rows)
    write_csv(adjudication_root / "input_hash_manifest.csv", hash_rows)
    write_csv(adjudication_root / "job_ledger.csv", job_rows, JOB_HEADERS)
    write_json(
        adjudication_root / "state.json",
        {
            "schema_version": ADJUDICATION_SCHEMA_VERSION,
            "run_id": run_id,
            "adjudication_id": adjudication_id,
            "created_at": utc_now_iso(),
            "status": "prepared",
            "seed": seed,
            "target_count": len(targets),
            "no_population_count": len(no_rows),
            "no_sample_size": no_sample_size,
            "no_expansion_triggered": False,
            "reviewer_blinding": "pdf_only_before_evidence_lock",
            "external_bounds_policy": "authoritative_sources_only_after_pdf_review_lock",
        },
    )
    (adjudication_root / "protocol.md").write_text(
        _protocol_text(run_id, adjudication_id, no_sample_size, seed), encoding="utf-8"
    )
    _write_adjudication_lock(adjudication_root, "prepared", adjudication_root)
    return adjudication_root


def claim_next_adjudication_job(root: Path, run_id: str, adjudication_id: str) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    with _ledger_lock(adjudication_root):
        rows = read_csv(adjudication_root / "job_ledger.csv")
        pending = next((row for row in rows if row.get("status") in {"pending", "failed"}), None)
        if pending is None:
            action = _next_action(adjudication_root, rows)
            output = adjudication_root / "next_action.json"
            write_json(output, action)
            return output
        prompt_path = _write_job_prompt(adjudication_root, pending)
        pending.update(
            {
                "status": "in_progress",
                "prompt_hash": sha256_file(prompt_path),
                "started_at": utc_now_iso(),
                "last_error": "",
            }
        )
        write_csv(adjudication_root / "job_ledger.csv", rows, JOB_HEADERS)
        payload = {
            "action": "adjudication_job_claimed",
            "run_id": run_id,
            "adjudication_id": adjudication_id,
            "article_id": pending["article_id"],
            "role": pending["role"],
            "prompt_path": str(prompt_path),
            "prompt_hash": pending["prompt_hash"],
            "prompt_text": prompt_path.read_text(encoding="utf-8"),
        }
        output = adjudication_root / "claimed_job.json"
        write_json(output, payload)
        return output


def record_adjudication_agent_spawn(
    root: Path,
    run_id: str,
    adjudication_id: str,
    article_id: str,
    role: str,
    subagent_id: str,
) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    if role not in REVIEW_ROLES:
        raise ValueError(f"Unknown adjudication role: {role}")
    with _ledger_lock(adjudication_root):
        rows = read_csv(adjudication_root / "job_ledger.csv")
        job = _find_job(rows, article_id, role)
        if job.get("status") not in {"in_progress", "failed"}:
            raise ValueError(f"Cannot record spawn for job in status {job.get('status')}.")
        if job.get("subagent_id") and job["subagent_id"] != subagent_id:
            raise ValueError("A different subagent is already recorded for this job.")
        job["subagent_id"] = subagent_id
        job["status"] = "in_progress"
        write_csv(adjudication_root / "job_ledger.csv", rows, JOB_HEADERS)
    output = adjudication_root / "spawn_records" / f"{role}_{slugify(article_id)}.json"
    write_json(
        output,
        {
            "article_id": article_id,
            "role": role,
            "subagent_id": subagent_id,
            "recorded_at": utc_now_iso(),
        },
    )
    return output


def fail_adjudication_job(
    root: Path,
    run_id: str,
    adjudication_id: str,
    article_id: str,
    role: str,
    reason: str,
) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    _fail_job(adjudication_root, article_id, role, reason)
    output = adjudication_root / "failure_records" / f"{role}_{slugify(article_id)}.json"
    write_json(
        output,
        {
            "article_id": article_id,
            "role": role,
            "reason": reason,
            "recorded_at": utc_now_iso(),
        },
    )
    return output


def invalidate_adjudication_output(
    root: Path,
    run_id: str,
    adjudication_id: str,
    article_id: str,
    role: str,
    reason: str,
) -> Path:
    """Preserve a locked but protocol-invalid attempt and reopen its job."""
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    if role not in REVIEW_ROLES:
        raise ValueError(f"Unknown adjudication role: {role}")
    with _ledger_lock(adjudication_root):
        rows = read_csv(adjudication_root / "job_ledger.csv")
        job = _find_job(rows, article_id, role)
        if job.get("status") != "locked":
            raise ValueError(f"Cannot invalidate job in status {job.get('status')}.")
        output_dir = Path(job["output_path"])
        lock_path = Path(job["lock_path"])
        if not output_dir.is_dir() or not lock_path.is_file():
            raise ValueError("Locked output or lock manifest is missing.")

        attempt = int(job.get("retry_count") or 0) + 1
        invalidated_dir = (
            adjudication_root
            / "invalidated_outputs"
            / role
            / article_id
            / f"attempt_{attempt:02d}"
        )
        if invalidated_dir.exists():
            raise FileExistsError(f"Invalidated output already exists: {invalidated_dir}")
        invalidated_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(output_dir), str(invalidated_dir))
        invalidated_lock = invalidated_dir / "original_lock.json"
        shutil.move(str(lock_path), str(invalidated_lock))
        preserved_digest = directory_digest(invalidated_dir)

        job.update(
            {
                "status": "failed",
                "subagent_id": "",
                "output_hash": "",
                "locked_at": "",
                "retry_count": str(attempt),
                "output_path": "",
                "lock_path": "",
                "last_error": f"invalidated_locked_output: {reason}",
            }
        )
        write_csv(adjudication_root / "job_ledger.csv", rows, JOB_HEADERS)

    record = adjudication_root / "invalidation_records" / f"{role}_{slugify(article_id)}.json"
    write_json(
        record,
        {
            "article_id": article_id,
            "role": role,
            "reason": reason,
            "invalidated_at": utc_now_iso(),
            "preserved_output_path": str(invalidated_dir),
            "preserved_output_digest": preserved_digest,
            "original_lock_path": str(invalidated_lock),
        },
    )
    return record


def import_adjudication_output(
    root: Path,
    run_id: str,
    adjudication_id: str,
    article_id: str,
    role: str,
    input_path: Path,
    subagent_id: str,
) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    if role not in REVIEW_ROLES:
        raise ValueError(f"Unknown adjudication role: {role}")
    if not input_path.is_dir():
        raise ValueError(f"Agent output must be a directory: {input_path}")
    rows = read_csv(adjudication_root / "job_ledger.csv")
    job = _find_job(rows, article_id, role)
    if job.get("status") != "in_progress":
        raise ValueError(f"Cannot import job in status {job.get('status')}.")
    if not job.get("subagent_id") or job["subagent_id"] != subagent_id:
        raise ValueError("Imported subagent ID does not match the recorded fresh-context agent.")
    issues = _agent_output_issues(adjudication_root, job, input_path)
    if issues:
        _fail_job(adjudication_root, article_id, role, "; ".join(issues[:5]))
        raise ValueError("Adjudication output failed validation: " + "; ".join(issues[:5]))

    output_dir = adjudication_root / "agent_outputs" / role / article_id
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite locked output: {output_dir}")
    payload = output_dir / "payload"
    shutil.copytree(input_path, payload)
    output_hash = directory_digest(payload)
    write_json(
        output_dir / "output_manifest.json",
        {
            "schema_version": ADJUDICATION_SCHEMA_VERSION,
            "run_id": run_id,
            "adjudication_id": adjudication_id,
            "article_id": article_id,
            "role": role,
            "subagent_id": subagent_id,
            "imported_at": utc_now_iso(),
            "payload_digest": output_hash,
            "files": file_manifest(payload),
        },
    )
    lock_path = _write_adjudication_lock(adjudication_root, f"job_{role}_{slugify(article_id)}", output_dir)
    with _ledger_lock(adjudication_root):
        rows = read_csv(adjudication_root / "job_ledger.csv")
        job = _find_job(rows, article_id, role)
        job.update(
            {
                "status": "locked",
                "output_hash": output_hash,
                "locked_at": utc_now_iso(),
                "output_path": str(output_dir),
                "lock_path": str(lock_path),
            }
        )
        write_csv(adjudication_root / "job_ledger.csv", rows, JOB_HEADERS)
    return output_dir


def run_adjudication_math(root: Path, run_id: str, adjudication_id: str) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    jobs = read_csv(adjudication_root / "job_ledger.csv")
    review_jobs = [row for row in jobs if row["role"] in {"reviewer_a", "reviewer_b"}]
    if not review_jobs or any(row["status"] != "locked" for row in review_jobs):
        raise ValueError("All currently scheduled PDF reviewer jobs must be locked before math.")

    candidates = _merged_candidates(adjudication_root, jobs)
    external = _external_scale_index(adjudication_root, jobs)
    result_rows: list[dict[str, str]] = []
    for row in candidates:
        prepared = _apply_external_scale_evidence(row, external)
        if prepared.get("evidence_status") != "math_ready":
            result_rows.append(_unsupported_math_row(prepared))
            continue
        result_rows.append(_compute_math_row(prepared))

    pass_number = len(list((adjudication_root / "math_passes").glob("pass_*"))) + 1
    output_dir = adjudication_root / "math_passes" / f"pass_{pass_number:03d}"
    output_dir.mkdir(parents=True)
    write_csv(output_dir / "deterministic_and_reference_results.csv", result_rows, MATH_HEADERS)
    write_json(
        output_dir / "reproducibility_log.json",
        {
            "schema_version": ADJUDICATION_SCHEMA_VERSION,
            "created_at": utc_now_iso(),
            "input_digest": _review_input_digest(adjudication_root, jobs),
            "rows": len(result_rows),
            "engine": "ahaudit.sprite_math.run_statistical_check",
            "reference": "independent bounded-range and discrete-moment proof",
        },
    )
    _write_adjudication_lock(adjudication_root, f"math_pass_{pass_number:03d}", output_dir)
    write_json(
        adjudication_root / "current_math.json",
        {
            "pass_number": pass_number,
            "path": str(output_dir),
            "input_digest": _review_input_digest(adjudication_root, jobs),
            "output_digest": directory_digest(output_dir),
        },
    )

    additions: list[dict[str, str]] = []
    selection = {row["article_id"]: row for row in read_csv(adjudication_root / "selection_manifest.csv")}
    by_article: dict[str, list[dict[str, str]]] = {}
    for row in result_rows:
        by_article.setdefault(row["article_id"], []).append(row)
    existing = {(row["article_id"], row["role"]) for row in jobs}
    for article_id, article_rows in by_article.items():
        group = selection[article_id]["selection_group"]
        if (
            group in {"no_random_sample", "no_expansion"}
            and (article_id, "reviewer_b") not in existing
            and _requires_second_no_review(adjudication_root, article_id, article_rows)
        ):
            additions.append(
                _job_row(
                    run_id,
                    adjudication_id,
                    article_id,
                    "reviewer_b",
                    selection[article_id]["pdf_sha256"],
                )
            )
        if (article_id, "external_scale_verifier") not in existing and any(
            row.get("external_source_needed", "").lower() in {"yes", "true", "1"}
            and row.get("instrument")
            and not row.get("scale_lower")
            for row in article_rows
        ):
            additions.append(
                _job_row(run_id, adjudication_id, article_id, "external_scale_verifier", selection[article_id]["pdf_sha256"])
            )

    if additions:
        write_csv(adjudication_root / "job_ledger.csv", [*jobs, *additions], JOB_HEADERS)
    else:
        existing_arbiters = {row["article_id"] for row in jobs if row["role"] == "arbiter"}
        for selection_row in read_csv(adjudication_root / "selection_manifest.csv"):
            if selection_row["article_id"] in existing_arbiters:
                continue
            additions.append(
                _job_row(
                    run_id,
                    adjudication_id,
                    selection_row["article_id"],
                    "arbiter",
                    selection_row["pdf_sha256"],
                )
            )
        if additions:
            write_csv(adjudication_root / "job_ledger.csv", [*jobs, *additions], JOB_HEADERS)
    return output_dir


def finalize_independent_adjudication(root: Path, run_id: str, adjudication_id: str) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    jobs = read_csv(adjudication_root / "job_ledger.csv")
    if any(row["status"] != "locked" for row in jobs):
        raise ValueError("All scheduled adjudication jobs must be locked before finalization.")
    if not (adjudication_root / "current_math.json").exists():
        raise ValueError("A locked adjudication math pass is required before finalization.")
    math_state = read_json(adjudication_root / "current_math.json")
    if math_state.get("input_digest") != _review_input_digest(adjudication_root, jobs):
        raise ValueError("Reviewer outputs changed after the current math pass; rerun adjudication math.")

    selection = {row["article_id"]: row for row in read_csv(adjudication_root / "selection_manifest.csv")}
    math_rows = read_csv(Path(math_state["path"]) / "deterministic_and_reference_results.csv")
    math_by_article: dict[str, list[dict[str, str]]] = {}
    for row in math_rows:
        math_by_article.setdefault(row["article_id"], []).append(row)

    verdict_rows: list[dict[str, str]] = []
    revision_rows: list[dict[str, str]] = []
    disagreement_rows: list[dict[str, str]] = []
    for article_id, selection_row in selection.items():
        arbiter_dir = _job_payload_dir(adjudication_root, "arbiter", article_id)
        decision = read_json(arbiter_dir / "paper_adjudication.json")
        candidate_decisions = read_csv(arbiter_dir / "candidate_adjudication.csv")
        classification = decision.get("final_classification", "")
        article_math = math_by_article.get(article_id, [])
        _validate_final_decision(
            article_id,
            classification,
            decision,
            article_math,
            candidate_decisions,
        )
        revision_category = _revision_category(selection_row["original_verdict"], classification)
        confirmed_rows = [
            row
            for row in article_math
            if row.get("engine_status") == "flag"
            and row.get("engine_reference_agreement") != "contradiction"
        ]
        verdict_rows.append(
            {
                "article_id": article_id,
                "source_filename": selection_row["source_filename"],
                "selection_group": selection_row["selection_group"],
                "original_verdict": selection_row["original_verdict"],
                "adjudicated_classification": classification,
                "confirmed_error_count": str(len(confirmed_rows)) if classification == "confirmed_error" else "0",
                "rationale": decision.get("rationale", ""),
                "confirmed_candidate_ids": ";".join(decision.get("confirmed_candidate_ids", [])),
                "unresolved_candidate_ids": ";".join(decision.get("unresolved_candidate_ids", [])),
                "revision_category": revision_category,
            }
        )
        revision_rows.append(
            {
                "article_id": article_id,
                "original_verdict": selection_row["original_verdict"],
                "adjudicated_classification": classification,
                "revision_category": revision_category,
                "reason": decision.get("rationale", ""),
            }
        )
        disagreement_rows.extend(read_csv(arbiter_dir / "disagreement_log.csv"))

    sampled_misses = [
        row
        for row in verdict_rows
        if row["selection_group"] == "no_random_sample" and row["adjudicated_classification"] == "confirmed_error"
    ]
    state = read_json(adjudication_root / "state.json")
    if sampled_misses and not state.get("no_expansion_triggered"):
        _schedule_no_expansion(root, adjudication_root, run_id, adjudication_id, selection)
        state["no_expansion_triggered"] = True
        state["status"] = "expanded_no_audit_pending"
        state["expansion_trigger_article_ids"] = [row["article_id"] for row in sampled_misses]
        write_json(adjudication_root / "state.json", state)
        raise ValueError("Confirmed NO-sample miss triggered review of all remaining original NO papers.")

    output_dir = adjudication_root / "final"
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite finalized adjudication: {output_dir}")
    output_dir.mkdir(parents=True)
    write_csv(output_dir / "adjudicated_paper_verdicts.csv", verdict_rows)
    write_csv(output_dir / "revision_log.csv", revision_rows)
    write_csv(output_dir / "disagreement_log.csv", disagreement_rows)
    sample_rows = [row for row in verdict_rows if row["selection_group"] == "no_random_sample"]
    misses = sum(row["adjudicated_classification"] == "confirmed_error" for row in sample_rows)
    unresolved = sum(row["adjudicated_classification"] == "unresolved" for row in sample_rows)
    lower, upper = _clopper_pearson(misses, len(sample_rows)) if sample_rows else (0.0, 1.0)
    summary = [
        {"metric": "papers_adjudicated", "value": str(len(verdict_rows))},
        {"metric": "confirmed_error", "value": str(sum(row["adjudicated_classification"] == "confirmed_error" for row in verdict_rows))},
        {"metric": "no_error", "value": str(sum(row["adjudicated_classification"] == "no_error" for row in verdict_rows))},
        {"metric": "unresolved", "value": str(sum(row["adjudicated_classification"] == "unresolved" for row in verdict_rows))},
        {"metric": "no_sample_reviewed", "value": str(len(sample_rows))},
        {"metric": "no_sample_confirmed_misses", "value": str(misses)},
        {"metric": "no_sample_unresolved", "value": str(unresolved)},
        {"metric": "no_sample_miss_proportion", "value": f"{misses / len(sample_rows):.6f}" if sample_rows else ""},
        {"metric": "no_sample_exact_95ci_lower", "value": f"{lower:.6f}"},
        {"metric": "no_sample_exact_95ci_upper", "value": f"{upper:.6f}"},
        {"metric": "no_expansion_triggered", "value": str(bool(state.get("no_expansion_triggered"))).lower()},
    ]
    write_csv(output_dir / "adjudication_summary.csv", summary)
    write_csv(output_dir / "no_sample_audit.csv", sample_rows)
    write_json(
        output_dir / "final_manifest.json",
        {
            "schema_version": ADJUDICATION_SCHEMA_VERSION,
            "finalized_at": utc_now_iso(),
            "method_framing": METHOD_FRAMING,
            "source_run_immutable": True,
            "rows": len(verdict_rows),
        },
    )
    _write_adjudication_lock(adjudication_root, "final", output_dir)
    state["status"] = "finalized"
    write_json(adjudication_root / "state.json", state)
    return output_dir


def build_adjudication_packet(root: Path, run_id: str, adjudication_id: str) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    final_dir = adjudication_root / "final"
    if not final_dir.exists():
        raise FileNotFoundError("Finalize the adjudication before building evidence packets.")
    research_root = root / "research_runs" / run_id / adjudication_id
    if research_root.exists():
        raise FileExistsError(f"Refusing to overwrite evidence packet: {research_root}")
    internal_dir = research_root / "internal"
    public_dir = research_root / "public_safe"
    internal_dir.mkdir(parents=True)
    public_dir.mkdir(parents=True)

    verdicts = read_csv(final_dir / "adjudicated_paper_verdicts.csv")
    math_state = read_json(adjudication_root / "current_math.json")
    math_rows = read_csv(Path(math_state["path"]) / "deterministic_and_reference_results.csv")
    math_by_article: dict[str, list[dict[str, str]]] = {}
    for row in math_rows:
        math_by_article.setdefault(row["article_id"], []).append(row)

    shutil.copy2(final_dir / "adjudicated_paper_verdicts.csv", internal_dir / "adjudicated_paper_verdicts.csv")
    shutil.copy2(final_dir / "revision_log.csv", internal_dir / "revision_log.csv")
    shutil.copy2(final_dir / "disagreement_log.csv", internal_dir / "disagreement_log.csv")
    shutil.copy2(final_dir / "adjudication_summary.csv", internal_dir / "adjudication_summary.csv")
    shutil.copy2(adjudication_root / "protocol.md", internal_dir / "protocol.md")
    screenshots_dir = internal_dir / "table_screenshots"
    screenshots_dir.mkdir()
    screenshots_by_article: dict[str, list[Path]] = {}
    for role in ["reviewer_a", "reviewer_b"]:
        role_root = adjudication_root / "agent_outputs" / role
        if not role_root.exists():
            continue
        for article_dir in sorted(path for path in role_root.iterdir() if path.is_dir()):
            payload = article_dir / "payload"
            for screenshot in read_csv(payload / "screenshots_manifest.csv"):
                source = payload / screenshot.get("image_path", "")
                if source.is_file():
                    destination = screenshots_dir / f"{role}_{article_dir.name}_{source.name}"
                    shutil.copy2(source, destination)
                    screenshots_by_article.setdefault(article_dir.name, []).append(destination)

    public_rows: list[dict[str, str]] = []
    for verdict in verdicts:
        article_rows = math_by_article.get(verdict["article_id"], [])
        strongest = next((row for row in article_rows if row.get("engine_status") == "flag"), article_rows[0] if article_rows else {})
        public_rows.append(
            {
                **verdict,
                "mean": strongest.get("mean", ""),
                "sd": strongest.get("sd", ""),
                "n": strongest.get("n", ""),
                "scale_lower": strongest.get("scale_lower", ""),
                "scale_upper": strongest.get("scale_upper", ""),
                "pdf_page": strongest.get("pdf_page", ""),
                "table_id": strongest.get("table_id", ""),
                "short_quote": _word_limit(strongest.get("short_quote", ""), 20),
                "deterministic_result": strongest.get("engine_check_type", ""),
                "calculation": strongest.get("engine_message", ""),
            }
        )
    write_csv(public_dir / "adjudicated_paper_verdicts_public_safe.csv", public_rows)
    shutil.copy2(final_dir / "adjudication_summary.csv", public_dir / "adjudication_summary.csv")
    shutil.copy2(final_dir / "revision_log.csv", public_dir / "revision_log.csv")
    _write_review_package_materials(
        root,
        adjudication_root,
        internal_dir,
        public_dir,
        verdicts,
        public_rows,
        math_by_article,
        screenshots_by_article,
    )
    methods = _methods_results_text(run_id, adjudication_id, verdicts, final_dir)
    (internal_dir / "methods_and_results.md").write_text(methods, encoding="utf-8")
    (public_dir / "methods_and_results.md").write_text(methods, encoding="utf-8")
    _build_evidence_pdf(internal_dir / "publication_evidence_packet_internal.pdf", verdicts, math_by_article, screenshots_dir)
    _build_evidence_pdf(public_dir / "publication_evidence_packet_public_safe.pdf", public_rows, math_by_article, None)

    write_csv(internal_dir / "packet_manifest.csv", file_manifest(internal_dir))
    write_csv(public_dir / "packet_manifest.csv", file_manifest(public_dir))
    _zip_directory(internal_dir, research_root / "independent_adjudication_internal.zip")
    _zip_directory(public_dir, research_root / "independent_adjudication_public_safe.zip")
    write_json(
        research_root / "packet_manifest.json",
        {
            "schema_version": ADJUDICATION_SCHEMA_VERSION,
            "created_at": utc_now_iso(),
            "internal_digest": directory_digest(internal_dir),
            "public_safe_digest": directory_digest(public_dir),
        },
    )
    _write_adjudication_lock(adjudication_root, "research_packet", research_root)
    return research_root


def validate_independent_adjudication(root: Path, run_id: str, adjudication_id: str) -> Path:
    adjudication_root = _require_adjudication(root, run_id, adjudication_id)
    issues: list[dict[str, str]] = []
    selection = read_csv(adjudication_root / "selection_manifest.csv")
    jobs = read_csv(adjudication_root / "job_ledger.csv")
    for row in selection:
        pdf_path = Path(row["pdf_path"])
        if not pdf_path.exists() or sha256_file(pdf_path) != row["pdf_sha256"]:
            issues.append({"scope": row["article_id"], "issue": "source_pdf_hash_mismatch"})
    for job in jobs:
        if job["status"] != "locked":
            issues.append({"scope": f"{job['role']}/{job['article_id']}", "issue": f"job_not_locked:{job['status']}"})
            continue
        output = Path(job["output_path"])
        if not output.exists() or directory_digest(output / "payload") != job["output_hash"]:
            issues.append({"scope": f"{job['role']}/{job['article_id']}", "issue": "locked_output_digest_mismatch"})
    final_dir = adjudication_root / "final"
    if final_dir.exists():
        for row in read_csv(final_dir / "adjudicated_paper_verdicts.csv"):
            if row["adjudicated_classification"] not in FINAL_CLASSIFICATIONS:
                issues.append({"scope": row["article_id"], "issue": "invalid_final_classification"})
    research_root = root / "research_runs" / run_id / adjudication_id
    public_dir = research_root / "public_safe"
    if public_dir.exists():
        for path in public_dir.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
                issues.append({"scope": str(path), "issue": "public_safe_image_forbidden"})
            if path.suffix.lower() == ".pdf" and path.name != "publication_evidence_packet_public_safe.pdf":
                issues.append({"scope": str(path), "issue": "source_or_unapproved_pdf_forbidden"})
            if path.suffix.lower() in {".csv", ".json", ".md", ".txt"}:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if any(term in text.lower() for term in ["full_text", "page_text", "raw_text"]):
                    issues.append({"scope": str(path), "issue": "possible_full_text_field"})
        for row in read_csv(public_dir / "adjudicated_paper_verdicts_public_safe.csv"):
            if len(row.get("short_quote", "").split()) > 25:
                issues.append({"scope": row["article_id"], "issue": "public_quote_exceeds_25_words"})
    report_dir = adjudication_root / "validation"
    report_dir.mkdir(exist_ok=True)
    write_csv(report_dir / "validation_issues.csv", issues)
    write_json(
        report_dir / "validation_report.json",
        {
            "validated_at": utc_now_iso(),
            "status": "pass" if not issues else "fail",
            "issue_count": len(issues),
        },
    )
    if issues:
        raise ValueError(f"Independent adjudication validation failed with {len(issues)} issue(s).")
    _write_adjudication_lock(adjudication_root, "validation", report_dir)
    return report_dir


def _protocol_text(run_id: str, adjudication_id: str, sample_size: int, seed: int) -> str:
    return f"""# Independent Adjudication Protocol

- Source run: `{run_id}`
- Adjudication: `{adjudication_id}`
- Method: {METHOD_FRAMING}
- Original run files are immutable.
- All current YES and UNSUPPORTED papers receive two independent PDF-only reviews.
- A reproducible sample of {sample_size} original NO papers uses seed {seed}.
- Reviewers cannot see prior verdicts, prior role outputs, keys, scores, or challenge notes.
- Reviewer evidence locks before external scale lookup, deterministic math, comparison, or arbitration.
- Any confirmed sampled NO miss expands review to all original NO papers.
- Final labels are `confirmed_error`, `no_error`, or `unresolved`.
"""


def _job_row(run_id: str, adjudication_id: str, article_id: str, role: str, pdf_hash: str) -> dict[str, str]:
    return {
        "run_id": run_id,
        "adjudication_id": adjudication_id,
        "article_id": article_id,
        "role": role,
        "status": "pending",
        "subagent_id": "",
        "prompt_hash": "",
        "pdf_hash": pdf_hash,
        "output_hash": "",
        "created_at": utc_now_iso(),
        "started_at": "",
        "locked_at": "",
        "retry_count": "0",
        "output_path": "",
        "lock_path": "",
        "last_error": "",
    }


def _write_job_prompt(adjudication_root: Path, job: dict[str, str]) -> Path:
    article_id = job["article_id"]
    role = job["role"]
    selection = {row["article_id"]: row for row in read_csv(adjudication_root / "selection_manifest.csv")}
    source = selection[article_id]
    output_path = adjudication_root / "working" / role / article_id
    output_path.mkdir(parents=True, exist_ok=True)
    if role in {"reviewer_a", "reviewer_b"}:
        prompt = _reviewer_prompt(article_id, role, source, output_path)
    elif role == "external_scale_verifier":
        prompt = _external_prompt(adjudication_root, article_id, source, output_path)
    else:
        prompt = _arbiter_prompt(adjudication_root, article_id, source, output_path)
    prompt_path = adjudication_root / "job_prompts" / f"{role}_{slugify(article_id)}.md"
    prompt_path.write_text(prompt, encoding="utf-8")
    return prompt_path


def _reviewer_prompt(article_id: str, role: str, source: dict[str, str], output_path: Path) -> str:
    return f"""# Fresh-Context Independent PDF Reviewer

You are `{role}` for article `{article_id}`. Read only this PDF:
`{source['pdf_path']}`

Do not inspect any prior verdict, agent output, answer key, score, challenge note, or adjudication output. Do not search externally yet. Read the complete paper and visually inspect every table, caption, footnote, methods scale definition, and supplement reference. Your purpose is evidence recovery and binding for SPRITE/impossible-SD, not arithmetic judgment.

{DETERMINISTIC_ENGINE_CONTRACT}

Write exactly these files to `{output_path}`:

1. `paper_review.json`: article_id, source_pdf_sha256, reviewer_role, full_paper_review_complete (true), pages_reviewed, tables_total, tables_reviewed, supplement_references_checked, evidence_status (`complete_no_candidate`, `candidates_ready_for_math`, or `unresolved_evidence`), requires_second_review, and rationale.
2. `candidates.csv` with these exact columns: {', '.join(CANDIDATE_HEADERS)}. Include every plausible in-scope bounded-scale mean+SD row. Use evidence_status `math_ready`, `unsupported`, or `out_of_scope`. Never guess.
3. `table_inventory.csv` with: {', '.join(TABLE_HEADERS)}. Include every manuscript table, even if irrelevant.
4. `screenshots_manifest.csv` with: {', '.join(SCREENSHOT_HEADERS)}. For every math-ready or plausible unresolved candidate, render the relevant PDF page at 300 DPI and save a readable table/row crop under `screenshots/`. Record exact file SHA-256 and crop coordinates.
5. `review_notes.md` explaining what was checked, what was excluded, and every uncertainty.
6. `agent_attestation.json` with role, article_id, pdf_hash, prompt_hash placeholder, fresh_context=true, allowed_inputs_used containing only the PDF and this prompt, forbidden_inputs_used=[], forbidden_inputs_not_used=true, model/settings, timestamp, and output_hash placeholder.

Short quotes must be brief and row-specific. Keep printed and PDF page numbers separate. Do not classify mathematical compatibility yourself.
"""


def _external_prompt(adjudication_root: Path, article_id: str, source: dict[str, str], output_path: Path) -> str:
    review_paths = [
        str(path / "payload" / "candidates.csv")
        for role in ["reviewer_a", "reviewer_b"]
        if (path := adjudication_root / "agent_outputs" / role / article_id).exists()
    ]
    return f"""# Authoritative Scale Evidence Verifier

Article: `{article_id}`. PDF hash: `{source['pdf_sha256']}`.
PDF-only reviewer evidence is already locked. Use only these locked candidate files plus authoritative primary scale papers/manuals:
{chr(10).join(f'- `{path}`' for path in review_paths)}

Do not inspect prior verdicts, keys, scores, or old agent outputs. Verify only named instruments that reviewers explicitly marked `external_source_needed`. Require exact instrument version/domain matching and no conflict with the PDF.

Write to `{output_path}`:
- `scale_evidence.csv`: article_id, candidate_id, instrument, instrument_version, domain, scale_lower, scale_upper, granularity, source_title, source_url, accessed_at, short_quote, source_sha256, verification_status, reason.
- `source_notes.md`.
- `agent_attestation.json` using the same fresh-context/forbidden-input fields.
"""


def _arbiter_prompt(adjudication_root: Path, article_id: str, source: dict[str, str], output_path: Path) -> str:
    review_paths = [
        str(path / "payload")
        for role in ["reviewer_a", "reviewer_b", "external_scale_verifier"]
        if (path := adjudication_root / "agent_outputs" / role / article_id).exists()
    ]
    math_path = Path(read_json(adjudication_root / "current_math.json")["path"]) / "deterministic_and_reference_results.csv"
    return f"""# Independent Adjudication Arbiter

Article: `{article_id}`. PDF: `{source['pdf_path']}`. PDF hash: `{source['pdf_sha256']}`.
Use only the PDF, these locked independent-review outputs, and the locked deterministic/reference math:
{chr(10).join(f'- `{path}`' for path in review_paths)}
- `{math_path}`

Do not inspect original verdicts, prior production-agent outputs, keys, scores, or challenge notes. Reconcile evidence; do not invent missing fields. A confirmed error requires a source-supported row and deterministic flag. A no-error decision requires a complete full-paper/table review and no unresolved plausible candidate. Otherwise classify unresolved.

Write to `{output_path}`:
- `paper_adjudication.json`: article_id, final_classification (`confirmed_error`, `no_error`, or `unresolved`), rationale, confirmed_candidate_ids, unresolved_candidate_ids, all_tables_reviewed, evidence_sufficient.
- `candidate_adjudication.csv`: article_id, candidate_id, final_candidate_classification, evidence_assessment, deterministic_assessment, reasoning.
- `disagreement_log.csv`: article_id, candidate_id, disagreement_type, reviewer_a_position, reviewer_b_position, resolution, rationale.
- `arbiter_reasoning.md`.
- `agent_attestation.json` with fresh-context and forbidden-input declarations.
"""


def _agent_output_issues(adjudication_root: Path, job: dict[str, str], path: Path) -> list[str]:
    issues: list[str] = []
    for name in REQUIRED_REVIEW_FILES[job["role"]]:
        if not (path / name).exists():
            issues.append(f"missing_required_file:{name}")
    if issues:
        return issues
    if list(path.rglob("*.pdf")):
        issues.append("source_pdf_copied_into_agent_output")
    try:
        attestation = read_json(path / "agent_attestation.json")
    except Exception as exc:
        return [f"invalid_attestation:{exc}"]
    if attestation.get("role") != job["role"]:
        issues.append("attestation_role_mismatch")
    attested_article = attestation.get("article_id") or (
        attestation.get("article_ids", [""])[0] if attestation.get("article_ids") else ""
    )
    if attested_article != job["article_id"]:
        issues.append("attestation_article_mismatch")
    attested_hash = attestation.get("pdf_hash") or attestation.get("pdf_hashes", {}).get(job["article_id"], "")
    if isinstance(attested_hash, dict):
        attested_hash = attested_hash.get("sha256", "")
    if attested_hash != job["pdf_hash"]:
        issues.append("attestation_pdf_hash_mismatch")
    if not attestation.get("fresh_context"):
        issues.append("fresh_context_not_attested")
    if attestation.get("forbidden_inputs_used") not in ([], None):
        issues.append("forbidden_inputs_used")
    if not attestation.get("forbidden_inputs_not_used"):
        issues.append("forbidden_input_abstinence_not_attested")
    attested_prompt_hash = str(attestation.get("prompt_hash", "")).strip().lower()
    if (
        job.get("prompt_hash")
        and attested_prompt_hash != job["prompt_hash"].lower()
        and "placeholder" not in attested_prompt_hash
    ):
        issues.append("prompt_hash_mismatch")

    if job["role"] in {"reviewer_a", "reviewer_b"}:
        review = read_json(path / "paper_review.json")
        if review.get("article_id") != job["article_id"]:
            issues.append("paper_review_article_mismatch")
        if review.get("source_pdf_sha256") != job["pdf_hash"]:
            issues.append("paper_review_pdf_hash_mismatch")
        if not review.get("full_paper_review_complete"):
            issues.append("full_paper_review_not_complete")
        reviewed_tables = review.get("tables_reviewed", "")
        reviewed_count = len(reviewed_tables) if isinstance(reviewed_tables, list) else reviewed_tables
        if str(review.get("tables_total", "")) != str(reviewed_count) and not _unavailable_tables_accounted_for(
            review, read_csv(path / "table_inventory.csv")
        ):
            issues.append("not_all_tables_reviewed")
        for row in read_csv(path / "candidates.csv"):
            missing = [field for field in CANDIDATE_HEADERS if field not in row]
            if missing:
                issues.append(f"candidate_schema_missing:{','.join(missing)}")
                break
        for shot in read_csv(path / "screenshots_manifest.csv"):
            image = path / shot.get("image_path", "")
            if not image.is_file():
                issues.append(f"missing_screenshot:{shot.get('screenshot_id', '')}")
            elif shot.get("image_sha256") != sha256_file(image):
                issues.append(f"screenshot_hash_mismatch:{shot.get('screenshot_id', '')}")
    if job["role"] == "arbiter":
        decision = read_json(path / "paper_adjudication.json")
        if decision.get("final_classification") not in FINAL_CLASSIFICATIONS:
            issues.append("invalid_arbiter_classification")
    return issues


def _unavailable_tables_accounted_for(
    review: dict[str, Any], table_inventory: list[dict[str, str]]
) -> bool:
    if review.get("evidence_status") != "unresolved_evidence":
        return False
    if not review.get("requires_second_review") or not review.get("supplement_references_checked"):
        return False
    unchecked = [row for row in table_inventory if row.get("checked", "").lower() not in {"true", "yes", "1"}]
    if not unchecked:
        return False
    unavailable_terms = (
        "not embedded",
        "not included",
        "unavailable",
        "not supplied",
        "separate supplement",
    )
    return all(
        any(term in f"{row.get('caption', '')} {row.get('notes', '')}".lower() for term in unavailable_terms)
        for row in unchecked
    )


def _merged_candidates(adjudication_root: Path, jobs: list[dict[str, str]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for job in jobs:
        if job["role"] not in {"reviewer_a", "reviewer_b"} or job["status"] != "locked":
            continue
        for source in read_csv(_job_payload_dir(adjudication_root, job["role"], job["article_id"]) / "candidates.csv"):
            normalized = {header: source.get(header, "") for header in CANDIDATE_HEADERS}
            normalized["reviewer_role"] = job["role"]
            rows.append(normalized)
    return rows


def _external_scale_index(adjudication_root: Path, jobs: list[dict[str, str]]) -> dict[tuple[str, str], dict[str, str]]:
    index: dict[tuple[str, str], dict[str, str]] = {}
    for job in jobs:
        if job["role"] != "external_scale_verifier" or job["status"] != "locked":
            continue
        for row in read_csv(_job_payload_dir(adjudication_root, job["role"], job["article_id"]) / "scale_evidence.csv"):
            if row.get("verification_status") in VERIFIED_EXTERNAL_SCALE_STATUSES:
                index[(job["article_id"], row.get("candidate_id", ""))] = row
    return index


def _apply_external_scale_evidence(row: dict[str, str], external: dict[tuple[str, str], dict[str, str]]) -> dict[str, str]:
    evidence = external.get((row["article_id"], row["candidate_id"]))
    if not evidence:
        return row
    if row.get("instrument") != evidence.get("instrument"):
        return {**row, "uncertainty_reason": "external_instrument_mismatch", "evidence_status": "unsupported"}
    if row.get("instrument_version") and row.get("instrument_version") != evidence.get("instrument_version"):
        return {**row, "uncertainty_reason": "external_version_mismatch", "evidence_status": "unsupported"}
    if row.get("domain") and row.get("domain") != evidence.get("domain"):
        return {**row, "uncertainty_reason": "external_domain_mismatch", "evidence_status": "unsupported"}
    return {
        **row,
        "scale_lower": evidence.get("scale_lower", ""),
        "scale_upper": evidence.get("scale_upper", ""),
        "granularity": evidence.get("granularity", "") or "continuous_observed_range",
        "bounds_source_type": "authoritative_external_after_pdf_lock",
        "bounds_evidence": evidence.get("short_quote", ""),
        "evidence_status": "math_ready" if _candidate_numeric_except_bounds(row) else "unsupported",
    }


def _compute_math_row(row: dict[str, str]) -> dict[str, str]:
    try:
        result = run_statistical_check(
            mean=row["mean_reported_text"] or row["mean"],
            sd=row["sd_reported_text"] or row["sd"],
            n=row["n"],
            lower_bound=row["scale_lower"],
            upper_bound=row["scale_upper"],
            granularity=row["granularity"] or "continuous_observed_range",
        )
        reference = _reference_check(row)
        agreement = _math_agreement(result.status, result.check_type, reference)
        return {
            **row,
            "engine_status": result.status,
            "engine_check_type": result.check_type,
            "engine_method": result.method,
            "engine_message": result.message,
            "engine_max_sd": result.max_sd,
            "reference_status": reference["status"],
            "reference_check_type": reference["check_type"],
            "reference_message": reference["message"],
            "reference_max_sd": reference["max_sd"],
            "engine_reference_agreement": agreement,
        }
    except (ValueError, InvalidOperation) as exc:
        return {**_unsupported_math_row(row), "engine_message": str(exc)}


def _unsupported_math_row(row: dict[str, str]) -> dict[str, str]:
    return {
        **row,
        "engine_status": "unsupported",
        "engine_check_type": "unsupported_sprite_context",
        "engine_method": "not_run",
        "engine_message": row.get("uncertainty_reason", "insufficient_evidence"),
        "engine_max_sd": "",
        "reference_status": "unsupported",
        "reference_check_type": "unsupported_sprite_context",
        "reference_message": row.get("uncertainty_reason", "insufficient_evidence"),
        "reference_max_sd": "",
        "engine_reference_agreement": "not_applicable",
    }


def _reference_check(row: dict[str, str]) -> dict[str, str]:
    mean_text = row["mean_reported_text"] or row["mean"]
    sd_text = row["sd_reported_text"] or row["sd"]
    n = int(row["n"])
    lower = Decimal(row["scale_lower"])
    upper = Decimal(row["scale_upper"])
    bounded = check_range_plausibility(mean_text, sd_text, n=n, lower_bound=lower, upper_bound=upper)
    if bounded.supported and bounded.consistent is False:
        return {
            "status": "flag",
            "check_type": "range_plausibility_error",
            "message": "Independent bounded-variance calculation proves the reported summary impossible.",
            "max_sd": str(bounded.max_sd or ""),
        }
    granularity = row.get("granularity", "")
    try:
        step = Decimal(granularity)
    except InvalidOperation:
        return {
            "status": "clean",
            "check_type": "clean_or_unresolved",
            "message": "Independent bounded-range calculation did not find an impossible SD; exact step unavailable.",
            "max_sd": str(bounded.max_sd or ""),
        }
    proof = _discrete_moment_proof(mean_text, sd_text, n, lower, upper, step)
    return {**proof, "max_sd": str(bounded.max_sd or "")}


def _discrete_moment_proof(
    mean_text: str,
    sd_text: str,
    n: int,
    lower: Decimal,
    upper: Decimal,
    step: Decimal,
) -> dict[str, str]:
    if step <= 0 or (lower / step) != (lower / step).to_integral_value() or (upper / step) != (upper / step).to_integral_value():
        return {"status": "inconclusive", "check_type": "clean_or_unresolved", "message": "Independent discrete proof unavailable for nonintegral transformed bounds."}
    mean_interval = rounding_interval(mean_text)
    sd_interval = rounding_interval(sd_text)
    low_sum = math.ceil(float(mean_interval.lower * Decimal(n) / step))
    high_sum = math.floor(float(mean_interval.upper * Decimal(n) / step))
    lower_step = int(lower / step)
    upper_step = int(upper / step)
    low_sum = max(low_sum, n * lower_step)
    high_sum = min(high_sum, n * upper_step)
    if low_sum > high_sum:
        return {"status": "unsupported", "check_type": "mean_only_out_of_scope", "message": "Reported mean is unattainable; mean-only issue is outside scope."}
    possible_overlap = False
    for total in range(low_sum, high_sum + 1):
        base, remainder = divmod(total, n)
        if base < lower_step or base + (1 if remainder else 0) > upper_step:
            continue
        min_sumsq = (n - remainder) * base * base + remainder * (base + 1) * (base + 1)
        remaining = total - n * lower_step
        width = upper_step - lower_step
        extremes, residual = divmod(remaining, width) if width else (0, 0)
        max_sumsq = extremes * upper_step * upper_step + (n - extremes) * lower_step * lower_step
        if residual:
            max_sumsq -= lower_step * lower_step
            max_sumsq += (lower_step + residual) * (lower_step + residual)
        mean_value = Decimal(total) * step / Decimal(n)
        min_variance = (Decimal(min_sumsq) * step * step - Decimal(n) * mean_value * mean_value) / Decimal(n - 1)
        max_variance = (Decimal(max_sumsq) * step * step - Decimal(n) * mean_value * mean_value) / Decimal(n - 1)
        min_sd = max(Decimal(0), min_variance).sqrt()
        max_sd = max(Decimal(0), max_variance).sqrt()
        if sd_interval.upper >= min_sd and sd_interval.lower <= max_sd:
            possible_overlap = True
            break
    if not possible_overlap:
        return {"status": "flag", "check_type": "sprite_error", "message": "Independent discrete moment bounds prove no compatible dataset exists."}
    return {"status": "inconclusive", "check_type": "clean_or_unresolved", "message": "Independent moment bounds overlap; exact attainability requires the production engine search."}


def _math_agreement(engine_status: str, engine_type: str, reference: dict[str, str]) -> str:
    if reference["status"] == "inconclusive":
        return "reference_inconclusive"
    engine_flag = engine_status == "flag"
    reference_flag = reference["status"] == "flag"
    if engine_flag != reference_flag:
        return "contradiction"
    if engine_flag and engine_type != reference["check_type"]:
        if {engine_type, reference["check_type"]} <= {"sprite_error", "range_plausibility_error"}:
            return "agree_impossible_different_proof"
        return "contradiction"
    return "agree"


def _requires_second_no_review(
    adjudication_root: Path, article_id: str, rows: list[dict[str, str]]
) -> bool:
    review = read_json(_job_payload_dir(adjudication_root, "reviewer_a", article_id) / "paper_review.json")
    if review.get("requires_second_review") or review.get("evidence_status") == "unresolved_evidence":
        return True
    return any(
        row.get("engine_status") == "flag"
        or row.get("engine_reference_agreement") == "contradiction"
        or (row.get("plausible_in_scope", "").lower() in {"yes", "true", "1"} and row.get("evidence_status") == "unsupported")
        for row in rows
    )


def _validate_final_decision(
    article_id: str,
    classification: str,
    decision: dict[str, Any],
    math_rows: list[dict[str, str]],
    candidate_decisions: list[dict[str, str]],
) -> None:
    if classification not in FINAL_CLASSIFICATIONS:
        raise ValueError(f"Invalid final classification for {article_id}: {classification}")
    positives = [row for row in math_rows if row.get("engine_status") == "flag" and row.get("engine_reference_agreement") != "contradiction"]
    unresolved = [
        row
        for row in math_rows
        if row.get("engine_reference_agreement") == "contradiction"
        or (row.get("plausible_in_scope", "").lower() in {"yes", "true", "1"} and row.get("engine_status") == "unsupported")
    ]
    if classification == "confirmed_error" and not positives:
        raise ValueError(f"Arbiter confirmed {article_id} without deterministic support.")
    unresolved_positives = [
        row for row in positives if not _arbiter_explicitly_rejected_candidate(row, candidate_decisions)
    ]
    unresolved_evidence = [
        row for row in unresolved if not _arbiter_explicitly_rejected_candidate(row, candidate_decisions)
    ]
    if classification == "no_error" and (unresolved_positives or unresolved_evidence):
        raise ValueError(f"Arbiter marked {article_id} no_error despite positive or unresolved evidence.")
    if classification != "unresolved" and not decision.get("all_tables_reviewed"):
        raise ValueError(f"Arbiter did not attest complete table review for {article_id}.")


def _arbiter_explicitly_rejected_candidate(
    math_row: dict[str, str], candidate_decisions: list[dict[str, str]]
) -> bool:
    candidate_id = math_row.get("candidate_id", "")
    if not candidate_id:
        return False
    for row in candidate_decisions:
        if row.get("final_candidate_classification") != "no_error":
            continue
        explanation = " ".join(
            [
                row.get("evidence_assessment", ""),
                row.get("deterministic_assessment", ""),
                row.get("reasoning", ""),
            ]
        )
        if not all(row.get(field, "").strip() for field in ["evidence_assessment", "deterministic_assessment", "reasoning"]):
            continue
        if row.get("candidate_id") == candidate_id or candidate_id in explanation:
            return True
    return False


def _revision_category(original: str, final: str) -> str:
    if original == "yes_sprite_error_found":
        return "confirmed_original" if final == "confirmed_error" else "reversed_false_positive" if final == "no_error" else "remains_unresolved"
    if original == "unsupported_source_or_evidence":
        return "resolved_unsupported_to_error" if final == "confirmed_error" else "resolved_unsupported_to_no_error" if final == "no_error" else "remains_unresolved"
    if original == NO_VERDICT:
        return "new_missed_error" if final == "confirmed_error" else "confirmed_original" if final == "no_error" else "remains_unresolved"
    return "remains_unresolved"


def _schedule_no_expansion(
    root: Path,
    adjudication_root: Path,
    run_id: str,
    adjudication_id: str,
    selected: dict[str, dict[str, str]],
) -> None:
    source_run = repo_paths(root)["agentic_runs"] / run_id
    verdicts = read_csv(source_run / "paper_verdicts" / "paper_verdicts.csv")
    sources = read_csv(source_run / "blind_workspace" / "source_manifest.csv")
    selection_rows = list(selected.values())
    jobs = read_csv(adjudication_root / "job_ledger.csv")
    for verdict in sorted(verdicts, key=lambda row: row["article_id"]):
        article_id = verdict["article_id"]
        if verdict.get("verdict") != NO_VERDICT or article_id in selected:
            continue
        source = _source_for_verdict(verdict, sources)
        pdf_path = source_run / "blind_workspace" / source["blind_pdf_path"]
        pdf_hash = sha256_file(pdf_path)
        selection_rows.append(
            {
                "article_id": article_id,
                "source_filename": source.get("source_filename", ""),
                "pdf_path": str(pdf_path),
                "pdf_sha256": pdf_hash,
                "selection_group": "no_expansion",
                "review_requirement": "single_with_escalation",
                "original_verdict": NO_VERDICT,
                "selected_by_seed": "expansion_after_confirmed_sample_miss",
            }
        )
        jobs.append(_job_row(run_id, adjudication_id, article_id, "reviewer_a", pdf_hash))
    write_csv(adjudication_root / "selection_manifest.csv", selection_rows)
    write_csv(adjudication_root / "job_ledger.csv", jobs, JOB_HEADERS)


def _methods_results_text(run_id: str, adjudication_id: str, verdicts: list[dict[str, str]], final_dir: Path) -> str:
    summary = {row["metric"]: row["value"] for row in read_csv(final_dir / "adjudication_summary.csv")}
    return f"""# Independent Adjudication Methods and Results

## Method

We independently re-read selected PDFs from `{run_id}` using fresh-context Codex reviewers blinded to prior verdicts and scores. PDF-only evidence was locked before external scale verification, deterministic SPRITE/range-plausibility calculation, comparison with prior outputs, or arbitration. Deterministic code remained the arithmetic authority. The adjudication run was `{adjudication_id}`.

## Results

- Papers adjudicated: {len(verdicts)}
- Confirmed errors: {summary.get('confirmed_error', '0')}
- No error: {summary.get('no_error', '0')}
- Unresolved: {summary.get('unresolved', '0')}
- Random original-NO papers reviewed: {summary.get('no_sample_reviewed', '0')}
- Confirmed sampled misses: {summary.get('no_sample_confirmed_misses', '0')}
- Exact 95% interval for the sampled miss proportion: {summary.get('no_sample_exact_95ci_lower', '')} to {summary.get('no_sample_exact_95ci_upper', '')}

The original production run was not overwritten. Revisions are recorded as a versioned overlay.
"""


def _write_review_package_materials(
    root: Path,
    adjudication_root: Path,
    internal_dir: Path,
    public_dir: Path,
    verdicts: list[dict[str, str]],
    public_rows: list[dict[str, str]],
    math_by_article: dict[str, list[dict[str, str]]],
    screenshots_by_article: dict[str, list[Path]],
) -> None:
    counts = dict.fromkeys(FINAL_CLASSIFICATIONS, 0)
    for row in verdicts:
        counts[row["adjudicated_classification"]] += 1
    conclusion = (
        f"Independent review classified {counts['confirmed_error']} papers as YES, "
        f"{counts['no_error']} as NO, and {counts['unresolved']} as UNRESOLVED. "
        "UNRESOLVED means the evidence was not strong enough to force a statistical conclusion."
    )
    internal_start = (
        "# START HERE\n\n"
        f"{conclusion}\n\n"
        "Start with `master_paper_review.csv`. Each row links to a paper report containing "
        "the evidence, calculations, and screenshots used in adjudication. Source PDFs remain private.\n"
    )
    public_start = (
        "# START HERE\n\n"
        f"{conclusion}\n\n"
        "This copyright-safe package excludes source PDFs, screenshots, credentials, private data, "
        "and long article excerpts. Start with `master_paper_review.csv`; each row links to a public-safe paper report.\n"
    )
    (internal_dir / "START_HERE.md").write_text(internal_start, encoding="utf-8")
    (public_dir / "START_HERE.md").write_text(public_start, encoding="utf-8")

    public_index = {row["article_id"]: row for row in public_rows}
    internal_master: list[dict[str, str]] = []
    public_master: list[dict[str, str]] = []
    internal_reports = internal_dir / "paper_reports"
    public_reports = public_dir / "paper_reports"
    internal_reports.mkdir()
    public_reports.mkdir()
    for verdict in verdicts:
        article_id = verdict["article_id"]
        display = _display_verdict(verdict["adjudicated_classification"])
        evidence_link = f"paper_reports/{article_id}/REPORT.md"
        master_row = {
            "paper": verdict.get("source_filename") or article_id,
            "article_id": article_id,
            "verdict": display,
            "reason": verdict.get("rationale", ""),
            "evidence_link": evidence_link,
        }
        internal_master.append(master_row)
        public_master.append({**master_row, "reason": _word_limit(master_row["reason"], 40)})
        internal_article_dir = internal_reports / article_id
        public_article_dir = public_reports / article_id
        internal_article_dir.mkdir()
        public_article_dir.mkdir()
        copied_screenshots: list[Path] = []
        if screenshots_by_article.get(article_id):
            article_screenshots = internal_article_dir / "screenshots"
            article_screenshots.mkdir()
            for source in screenshots_by_article[article_id]:
                destination = article_screenshots / source.name
                shutil.copy2(source, destination)
                copied_screenshots.append(destination)
        rows = math_by_article.get(article_id, [])
        (internal_article_dir / "REPORT.md").write_text(
            _paper_report_text(verdict, rows, copied_screenshots, public_safe=False),
            encoding="utf-8",
        )
        (public_article_dir / "REPORT.md").write_text(
            _paper_report_text(public_index[article_id], rows, [], public_safe=True),
            encoding="utf-8",
        )
    write_csv(internal_dir / "master_paper_review.csv", internal_master)
    write_csv(public_dir / "master_paper_review.csv", public_master)

    workflow = f"""# Workflow Diagram

```mermaid
flowchart LR
    A[Locked source PDF] --> B[Fresh PDF Reviewer A]
    A --> C[Fresh PDF Reviewer B when required]
    B --> D[Locked evidence candidates]
    C --> D
    D --> E[Authoritative scale verification when required]
    E --> F[Deterministic SPRITE and range math]
    D --> F
    F --> G[Independent fresh-context arbiter]
    G --> H[YES / NO / UNRESOLVED]
    H --> I[Versioned evidence packet]
```

Codex agents recover and adjudicate evidence. Deterministic code is the only arithmetic authority. The method is: {METHOD_FRAMING}
"""
    (internal_dir / "workflow_diagram.md").write_text(workflow, encoding="utf-8")
    (public_dir / "workflow_diagram.md").write_text(workflow, encoding="utf-8")

    history = _chronological_history(adjudication_root)
    (internal_dir / "methodology_and_calibration_history.md").write_text(history, encoding="utf-8")
    (public_dir / "methodology_and_calibration_history.md").write_text(history, encoding="utf-8")
    guide = _reproducibility_guide(root, adjudication_root)
    (internal_dir / "reproducibility_guide.md").write_text(guide, encoding="utf-8")
    (public_dir / "reproducibility_guide.md").write_text(guide, encoding="utf-8")
    shutil.copy2(adjudication_root / "input_hash_manifest.csv", internal_dir / "input_hash_manifest.csv")
    public_hashes = []
    for row in read_csv(adjudication_root / "input_hash_manifest.csv"):
        public_hashes.append({**row, "path": Path(row.get("path", "")).name})
    write_csv(public_dir / "input_hash_manifest.csv", public_hashes)
    shutil.copy2(adjudication_root / "job_ledger.csv", internal_dir / "agent_job_ledger.csv")
    write_csv(public_dir / "agent_prompt_hash_manifest.csv", _public_prompt_hash_rows(adjudication_root))
    (public_dir / "agent_role_contracts.md").write_text(_public_role_contracts(), encoding="utf-8")
    prompts_dir = internal_dir / "exact_agent_prompts"
    shutil.copytree(adjudication_root / "job_prompts", prompts_dir)
    write_csv(internal_dir / "source_code_hash_manifest.csv", file_manifest(root / "src"))
    write_csv(public_dir / "source_code_hash_manifest.csv", file_manifest(root / "src"))


def _display_verdict(classification: str) -> str:
    return {"confirmed_error": "YES", "no_error": "NO", "unresolved": "UNRESOLVED"}[classification]


def _paper_report_text(
    verdict: dict[str, str],
    rows: list[dict[str, str]],
    screenshots: list[Path],
    *,
    public_safe: bool,
) -> str:
    rationale = verdict.get("rationale", "")
    if public_safe:
        rationale = _word_limit(rationale, 40)
    lines = [
        f"# {verdict['article_id']}",
        "",
        f"**Verdict:** {_display_verdict(verdict['adjudicated_classification'])}",
        "",
        f"**Reason:** {rationale}",
        "",
        "## Deterministic evidence",
        "",
        "| Candidate | Outcome | Mean | SD | n | Bounds | Result | Calculation |",
        "|---|---|---:|---:|---:|---|---|---|",
    ]
    relevant = [row for row in rows if row.get("engine_status") == "flag"]
    if not relevant:
        relevant = [row for row in rows if row.get("engine_status") != "unsupported"][:12]
    for row in relevant:
        lines.append(
            "| {candidate} | {outcome} | {mean} | {sd} | {n} | {lower}-{upper} | {result} | {message} |".format(
                candidate=row.get("candidate_id", ""),
                outcome=_word_limit(row.get("outcome_name", ""), 10).replace("|", "/"),
                mean=row.get("mean", ""),
                sd=row.get("sd", ""),
                n=row.get("n", ""),
                lower=row.get("scale_lower", ""),
                upper=row.get("scale_upper", ""),
                result=row.get("engine_check_type", ""),
                message=_word_limit(row.get("engine_message", ""), 24).replace("|", "/"),
            )
        )
    if not relevant:
        lines.append("| - | No defensible math-ready candidate | - | - | - | - | - | - |")
    lines.extend(["", "## Provenance", ""])
    strongest = relevant[0] if relevant else {}
    quote = _word_limit(strongest.get("short_quote", ""), 20 if public_safe else 35)
    lines.append(
        f"PDF page {strongest.get('pdf_page', '')}; table {strongest.get('table_id', '')}; short evidence: {quote or 'No short quote recorded.'}"
    )
    if screenshots and not public_safe:
        lines.extend(["", "## Screenshots", ""])
        lines.extend(f"- [{path.name}](screenshots/{path.name})" for path in screenshots)
    return "\n".join(lines) + "\n"


def _chronological_history(adjudication_root: Path) -> str:
    events: list[tuple[str, str, str]] = []
    for lock in (adjudication_root / "locks").glob("*.lock.json"):
        data = read_json(lock)
        events.append((str(data.get("locked_at", "")), str(data.get("stage", lock.stem)), str(data.get("output_digest", ""))))
    events.sort()
    lines = [
        "# Methodology and Calibration History",
        "",
        f"Method: {METHOD_FRAMING}",
        "",
        "The original 136-paper outputs were retained unchanged. Independent adjudication was added as a versioned overlay.",
        "",
        "## Chronology",
        "",
        "| Timestamp (UTC) | Locked stage | Output digest |",
        "|---|---|---|",
    ]
    lines.extend(f"| {timestamp} | {stage} | `{digest}` |" for timestamp, stage, digest in events)
    if (adjudication_root / "superseded_finals/pass_002_provisional/SUPERSESSION.md").exists():
        lines.extend(
            [
                "",
                "Math pass 2 and its first packet were preserved as superseded after a verifier-status mapping defect was found. Math pass 3 applied the already-locked external scale evidence, and only affected arbiters were rerun.",
            ]
        )
    return "\n".join(lines) + "\n"


def _reproducibility_guide(root: Path, adjudication_root: Path) -> str:
    state = read_json(adjudication_root / "state.json")
    return f"""# Reproducibility Guide

## Environment

- Python: `{platform.python_version()}`
- Platform: `{platform.platform()}`
- Package: `ahaudit 0.1.0`
- Python executable family: `{Path(sys.executable).name}`
- Adjudication schema: `{ADJUDICATION_SCHEMA_VERSION}`
- Run: `{state.get('run_id', '')}`
- Adjudication: `{state.get('adjudication_id', '')}`

## Exact command sequence

```bash
uv sync --extra dev --python 3.12
uv run ahaudit prepare-independent-adjudication --run-id final_136_simple_agentic_001 --adjudication-id independent_adjudication_001 --no-sample-size 60 --seed 20260713
# Repeat claim, fresh-context Codex execution, spawn recording, validation, and import for every scheduled job.
uv run ahaudit run-adjudication-math --run-id final_136_simple_agentic_001 --adjudication-id independent_adjudication_001
uv run ahaudit finalize-independent-adjudication --run-id final_136_simple_agentic_001 --adjudication-id independent_adjudication_001
uv run ahaudit build-adjudication-packet --run-id final_136_simple_agentic_001 --adjudication-id independent_adjudication_001
uv run ahaudit validate-independent-adjudication --run-id final_136_simple_agentic_001 --adjudication-id independent_adjudication_001
uv run ahaudit validate-public-release --release-dir research_runs/final_136_simple_agentic_001/independent_adjudication_001/public_safe
uv run --extra dev pytest
uv run --extra dev ruff check .
uv run --extra dev mypy src
```

Exact source/PDF hashes are in `input_hash_manifest.csv`. Prompt hashes and agent identifiers are in the job ledger (internal) or prompt-hash manifest (public). Source code hashes are in `source_code_hash_manifest.csv`. Locked stage hashes are recorded under the adjudication run's `locks/` directory.
"""


def _public_prompt_hash_rows(adjudication_root: Path) -> list[dict[str, str]]:
    return [
        {
            "article_id": row["article_id"],
            "role": row["role"],
            "prompt_hash": row["prompt_hash"],
            "output_hash": row["output_hash"],
            "locked_at": row["locked_at"],
        }
        for row in read_csv(adjudication_root / "job_ledger.csv")
    ]


def _public_role_contracts() -> str:
    return f"""# Agent Role Contracts

## PDF reviewer
Read the complete assigned PDF in a fresh context. Inventory every table and candidate bounded-scale mean, SD, and n row. Preserve page/table/row provenance and screenshots internally. Do not perform final arithmetic and do not see prior verdicts or scores.

## External scale verifier
After PDF evidence locks, verify only reviewer-named instruments against authoritative sources. Require exact instrument version and domain matching. Never infer bounds from a related scale.

## Arbiter
After deterministic math locks, reconcile source evidence and calculations. Confirm an error only when the row is source-supported and deterministically flagged. Use UNRESOLVED rather than invent missing evidence.

## Arithmetic authority
{DETERMINISTIC_ENGINE_CONTRACT}
"""


def _build_evidence_pdf(
    path: Path,
    verdicts: list[dict[str, str]],
    math_by_article: dict[str, list[dict[str, str]]],
    screenshots_dir: Path | None,
) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        Image,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    styles = getSampleStyleSheet()
    story: list[Any] = [Paragraph("Independent Final-136 Adjudication Evidence Packet", styles["Title"]), Spacer(1, 12)]
    story.append(Paragraph(METHOD_FRAMING, styles["BodyText"]))
    story.append(PageBreak())
    for verdict in verdicts:
        article_id = verdict["article_id"]
        story.append(Paragraph(article_id.replace("-", " ").title(), styles["Heading1"]))
        story.append(Paragraph(f"Classification: <b>{verdict.get('adjudicated_classification', '')}</b>", styles["BodyText"]))
        story.append(Paragraph(verdict.get("rationale", ""), styles["BodyText"]))
        rows = math_by_article.get(article_id, [])
        table_data = [["Outcome", "Mean", "SD", "n", "Bounds", "Result"]]
        for row in rows[:12]:
            table_data.append(
                [
                    _word_limit(row.get("outcome_name", ""), 8),
                    row.get("mean", ""),
                    row.get("sd", ""),
                    row.get("n", ""),
                    f"{row.get('scale_lower', '')}-{row.get('scale_upper', '')}",
                    row.get("engine_check_type", ""),
                ]
            )
        if len(table_data) > 1:
            table = Table(table_data, repeatRows=1, colWidths=[2.1 * inch, 0.55 * inch, 0.55 * inch, 0.45 * inch, 0.7 * inch, 1.25 * inch])
            table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9E8F5")), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 7), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(Spacer(1, 8))
            story.append(table)
        if screenshots_dir is not None:
            matches = sorted(screenshots_dir.glob(f"*_{article_id}_*"))[:3]
            for image_path in matches:
                try:
                    story.append(Spacer(1, 8))
                    story.append(Image(str(image_path), width=6.8 * inch, height=4.2 * inch, kind="proportional"))
                except Exception:
                    continue
        story.append(PageBreak())
    doc = SimpleDocTemplate(str(path), pagesize=letter, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    doc.build(story)


def _clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    lower = 0.0 if k == 0 else _bisect_probability(lambda p: 1.0 - _binom_cdf(k - 1, n, p), alpha / 2)
    upper = 1.0 if k == n else _bisect_probability(lambda p: _binom_cdf(k, n, p), alpha / 2, decreasing=True)
    return lower, upper


def _binom_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * (p**i) * ((1 - p) ** (n - i)) for i in range(k + 1))


def _bisect_probability(function: Any, target: float, *, decreasing: bool = False) -> float:
    low, high = 0.0, 1.0
    for _ in range(80):
        middle = (low + high) / 2
        value = function(middle)
        if (value > target) ^ decreasing:
            high = middle
        else:
            low = middle
    return (low + high) / 2


def _next_action(adjudication_root: Path, jobs: list[dict[str, str]]) -> dict[str, Any]:
    current_math = adjudication_root / "current_math.json"
    current_digest = _review_input_digest(adjudication_root, jobs)
    if not current_math.exists() or read_json(current_math).get("input_digest") != current_digest:
        return {"action": "run_adjudication_math", "reason": "review_outputs_locked_or_changed"}
    if not any(row["role"] == "arbiter" for row in jobs):
        return {"action": "run_adjudication_math", "reason": "schedule_followups_or_arbiters"}
    return {"action": "finalize_independent_adjudication", "reason": "all_jobs_locked_and_math_current"}


def _candidate_numeric_except_bounds(row: dict[str, str]) -> bool:
    try:
        Decimal(row.get("mean", ""))
        Decimal(row.get("sd", ""))
        int(row.get("n", ""))
    except (InvalidOperation, ValueError):
        return False
    return row.get("spread_label", "").strip().lower() in {"sd", "standard deviation", "standard_deviation"}


def _source_for_verdict(
    verdict: dict[str, str], source_rows: list[dict[str, str]]
) -> dict[str, str]:
    article_id = verdict["article_id"]
    direct = [row for row in source_rows if row.get("article_id") == article_id]
    if len(direct) == 1:
        return direct[0]
    verdict_title = _identity_text(verdict.get("title", ""))
    title_matches = [
        row for row in source_rows if verdict_title and _identity_text(row.get("title", "")) == verdict_title
    ]
    if len(title_matches) == 1:
        return title_matches[0]
    id_identity = _identity_text(article_id)
    id_matches = [
        row
        for row in source_rows
        if _identity_text(row.get("article_id", "")).startswith(id_identity)
        or id_identity.startswith(_identity_text(row.get("article_id", "")))
    ]
    if len(id_matches) == 1:
        return id_matches[0]
    raise ValueError(
        f"Could not uniquely match verdict article {article_id} to source manifest "
        f"(title matches={len(title_matches)}, id matches={len(id_matches)})."
    )


def _identity_text(value: str) -> str:
    return "".join(character for character in str(value).lower() if character.isalnum())


def _review_input_digest(adjudication_root: Path, jobs: list[dict[str, str]]) -> str:
    inputs = [
        {"article_id": row["article_id"], "role": row["role"], "output_hash": row["output_hash"]}
        for row in jobs
        if row["role"] in {"reviewer_a", "reviewer_b", "external_scale_verifier"} and row["status"] == "locked"
    ]
    return sha256_text(json.dumps(sorted(inputs, key=lambda row: (row["article_id"], row["role"])), sort_keys=True))


def _job_payload_dir(adjudication_root: Path, role: str, article_id: str) -> Path:
    return adjudication_root / "agent_outputs" / role / article_id / "payload"


def _find_job(rows: list[dict[str, str]], article_id: str, role: str) -> dict[str, str]:
    for row in rows:
        if row["article_id"] == article_id and row["role"] == role:
            return row
    raise ValueError(f"No adjudication job exists for {role}/{article_id}.")


def _fail_job(adjudication_root: Path, article_id: str, role: str, error: str) -> None:
    with _ledger_lock(adjudication_root):
        rows = read_csv(adjudication_root / "job_ledger.csv")
        job = _find_job(rows, article_id, role)
        job["status"] = "failed"
        job["retry_count"] = str(int(job.get("retry_count") or 0) + 1)
        job["last_error"] = error
        job["subagent_id"] = ""
        write_csv(adjudication_root / "job_ledger.csv", rows, JOB_HEADERS)


def _adjudication_root(root: Path, run_id: str, adjudication_id: str) -> Path:
    return repo_paths(root)["agentic_runs"] / run_id / "adjudication_runs" / adjudication_id


def _require_adjudication(root: Path, run_id: str, adjudication_id: str) -> Path:
    path = _adjudication_root(root, run_id, adjudication_id)
    if not (path / "state.json").exists():
        raise FileNotFoundError(f"Independent adjudication is not prepared: {path}")
    return path


def _write_adjudication_lock(adjudication_root: Path, stage: str, output_dir: Path) -> Path:
    lock_root = adjudication_root / "locks"
    lock_root.mkdir(exist_ok=True)
    lock_path = lock_root / f"{stage}.lock.json"
    if lock_path.exists():
        raise FileExistsError(f"Refusing to overwrite adjudication lock: {lock_path}")
    write_json(
        lock_path,
        {
            "stage": stage,
            "locked_at": utc_now_iso(),
            "output_dir": str(output_dir),
            "output_digest": directory_digest(output_dir),
            "files": file_manifest(output_dir),
        },
    )
    return lock_path


@contextmanager
def _ledger_lock(adjudication_root: Path) -> Iterator[None]:
    lock = adjudication_root / ".ledger.lock"
    for _ in range(100):
        try:
            lock.mkdir()
            break
        except FileExistsError:
            time.sleep(0.05)
    else:
        raise TimeoutError("Could not acquire adjudication ledger lock.")
    try:
        yield
    finally:
        lock.rmdir()


def _word_limit(value: str, limit: int) -> str:
    words = str(value or "").split()
    return " ".join(words[:limit])


def _zip_directory(source: Path, destination: Path) -> None:
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(item for item in source.rglob("*") if item.is_file()):
            archive.write(path, path.relative_to(source))
