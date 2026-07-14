# Reproducibility Guide

## Environment

- Python: `3.12.12`
- Platform: `macOS-26.5-arm64-arm-64bit`
- Package: `ahaudit 0.1.0`
- Python executable family: `python`
- Adjudication schema: `independent_adjudication_v1`
- Run: `final_136_simple_agentic_001`
- Adjudication: `independent_adjudication_001`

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
