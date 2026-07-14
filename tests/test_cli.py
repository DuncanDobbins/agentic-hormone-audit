from __future__ import annotations

from pathlib import Path

import pytest

from ahaudit.cli import main


def test_run_all_fails_closed_without_agentic_protocol(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match="Agentic protocol validation failed"):
        main(["run-all", "--run-id", "missing_agent_outputs"])


def test_scaffold_draft_requires_explicit_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match="Refusing parser scaffold run"):
        main(["run-scaffold-draft", "--run-id", "draft_run"])


def test_simple_result_review_command_refuses_shortcut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit, match="Result review is not a parser/math shortcut"):
        main(["run-simple-result-review", "--run-id", "simple_run"])
