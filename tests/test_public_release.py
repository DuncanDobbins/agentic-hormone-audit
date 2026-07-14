from __future__ import annotations

from pathlib import Path

import pytest

from ahaudit.utils import read_csv
from ahaudit.workflow import build_public_release, validate_public_release


def test_public_release_rejects_pdfs(tmp_path: Path) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "article.pdf").write_bytes(b"%PDF-1.4 fixture")

    with pytest.raises(ValueError, match="Public release validation failed"):
        validate_public_release(tmp_path, release_dir)


def test_public_release_allows_generated_public_safe_packet_pdf(tmp_path: Path) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "publication_evidence_packet_public_safe.pdf").write_bytes(b"%PDF-1.4 derived fixture")

    report_dir = validate_public_release(tmp_path, release_dir)

    assert (report_dir / "public_release_validation.json").exists()


def test_public_release_rejects_full_text_fields(tmp_path: Path) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "artifact.json").write_text('{"full_text": "not allowed"}', encoding="utf-8")

    with pytest.raises(ValueError, match="Public release validation failed"):
        validate_public_release(tmp_path, release_dir)


def test_public_release_allows_safe_artifacts(tmp_path: Path) -> None:
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    (release_dir / "derived_results.csv").write_text(
        "article_id,candidate_id,final_classification\narticle-1,cand-1,no_error_detected\n",
        encoding="utf-8",
    )

    report_dir = validate_public_release(tmp_path, release_dir)

    assert (report_dir / "public_release_validation.json").exists()


def test_build_public_release_excludes_pdfs_and_full_text_fields(tmp_path: Path) -> None:
    run_root = tmp_path / "artifacts" / "agentic_runs" / "run_001"
    (run_root / "stage_locks").mkdir(parents=True)
    (run_root / "blind_workspace" / "input_papers").mkdir(parents=True)
    (run_root / "deterministic_math").mkdir()
    (run_root / "agentic_final_lock").mkdir()
    (run_root / "stage_locks" / "deterministic_math.lock.json").write_text('{"stage": "deterministic_math"}', encoding="utf-8")
    (run_root / "deterministic_math" / "deterministic_results.csv").write_text(
        "article_id,candidate_id,deterministic_status\narticle-1,cand-1,clean\n",
        encoding="utf-8",
    )
    (run_root / "agentic_final_lock" / "locked_manuscript_database.csv").write_text(
        "article_id,candidate_id,final_classification\narticle-1,cand-1,no_error_detected\n",
        encoding="utf-8",
    )
    (run_root / "agentic_final_lock" / "article_evidence_map.json").write_text(
        '{"full_text": "not for release"}',
        encoding="utf-8",
    )
    (run_root / "blind_workspace" / "input_papers" / "article.pdf").write_bytes(b"%PDF-1.4 fixture")

    release_dir = build_public_release(tmp_path, "run_001")
    report_dir = validate_public_release(tmp_path, release_dir)
    manifest = read_csv(release_dir / "public_release_manifest.csv")

    assert (release_dir / "deterministic_math" / "deterministic_results.csv").exists()
    assert not (release_dir / "blind_workspace" / "input_papers" / "article.pdf").exists()
    assert not (release_dir / "agentic_final_lock" / "article_evidence_map.json").exists()
    assert any(row["reason"] == "possible_full_text_field_excluded" for row in manifest)
    assert (report_dir / "public_release_validation.json").exists()
