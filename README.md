# Agentic Hormone Audit

**Method:** Codex-orchestrated evidence extraction and adjudication with deterministic statistical verification.

This repository contains the code, prompt contracts, audit documentation, and copyright-safe results for an independent statistical review of 136 hormone-related clinical-study manuscripts. Codex agents located and adjudicated evidence; deterministic code was the only arithmetic authority.

## Final Adjudication

- 136 papers reviewed
- 9 papers with a confirmed SPRITE/impossible-SD error
- 75 papers with no in-scope error confirmed
- 52 papers unresolved because the available source evidence was insufficient for a defensible YES or NO decision

These are adjudicated paper verdicts, not an accuracy estimate against a complete external truth set. An unresolved paper was never forced into a positive or negative result.

## Start Here

1. [Plain-language results](results/final_136_independent_adjudication/START_HERE.md)
2. [Master paper review table](results/final_136_independent_adjudication/master_paper_review.csv)
3. [Methods and results](results/final_136_independent_adjudication/methods_and_results.md)
4. [Workflow diagram](results/final_136_independent_adjudication/workflow_diagram.md)
5. [Reproducibility guide](results/final_136_independent_adjudication/reproducibility_guide.md)
6. [Public-safe evidence PDF](results/final_136_independent_adjudication/publication_evidence_packet_public_safe.pdf)

Every paper has a report under `results/final_136_independent_adjudication/paper_reports/`.

## Verification Model

1. Fresh-context agents reviewed PDFs without prior verdicts, answer keys, or scoring artifacts.
2. Candidate rows required defensible mean, SD, sample size, bounded-scale evidence, and provenance.
3. Deterministic SPRITE/range-plausibility code evaluated supported inputs.
4. Independent arbiters reconciled locked evidence and calculations.
5. Hashes and stage manifests preserve the audit trail.

## Local Validation

```bash
uv sync --extra dev
uv run --extra dev pytest
uv run --extra dev ruff check .
uv run --extra dev mypy src
uv run ahaudit validate-public-release \
  --release-dir results/final_136_independent_adjudication
```

## Copyright And Privacy

This repository does not contain source journal PDFs, article screenshots, full copyrighted text, credentials, or private data. It contains hashes, metadata, short evidence excerpts, derived statistical inputs, deterministic results, and adjudication labels.

