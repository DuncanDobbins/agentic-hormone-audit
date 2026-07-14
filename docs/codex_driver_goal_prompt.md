# Codex Driver Goal Prompt

Use this prompt to operate a prepared strict Agentic Hormone Audit run. It is designed for the Codex app loop, not for shell-only parser execution.

## Exact Goal Prompt

```text
/goal Operate the strict Agentic Hormone Audit orchestration loop for <run_id> in <repo-path>.

Read first:
- README.md
- AGENTS.md
- docs/agentic_orchestration_flow_review.md
- artifacts/agentic_runs/<run_id>/blind_workspace/RUN_IN_CODEX.md
- artifacts/agentic_runs/<run_id>/blind_workspace/state.json
- artifacts/agentic_runs/<run_id>/orchestration/orchestration_state.json

Objective:
Complete every required article_id x Codex role job for the run using the strict fresh-context agent protocol, then validate the protocol and build Agentic Final Lock. The driver must not use parser-only shortcuts.

Loop:
1. Run `uv run ahaudit next-agent-job --run-id <run_id>`.
2. If action is `agent_job`, run `uv run ahaudit claim-next-agent-job --run-id <run_id>`.
3. Spawn exactly one fresh-context Codex subagent with `fork_context=false` using the claimed prompt text/path.
4. Require the subagent to write the exact required role output files plus `agent_attestation.json`.
5. Run `uv run ahaudit record-agent-spawn --run-id <run_id> --role <role> --article-id <article_id> --subagent-id <subagent_id>`.
6. Run `uv run ahaudit import-agent-job-output --run-id <run_id> --role <role> --article-id <article_id> --input-path <agent_output_dir> --subagent-id <subagent_id>`.
7. If action is `advance_agent_stage`, run exactly the command returned by `next-agent-job`.
8. If action is `run_deterministic_math`, run exactly the command returned by `next-agent-job`.
9. If action is `validate_agentic_protocol`, run exactly the command returned by `next-agent-job`.
10. After protocol validation passes, run `uv run ahaudit finalize-agentic-lock --run-id <run_id>`.
11. Run `uv run ahaudit build-research-packet --run-id <run_id>`.
12. Run `uv run ahaudit validate-public-release`.
13. Run `uv run ahaudit orchestration-status --run-id <run_id>` and report the final status.

Required behavior:
- Never open answer keys, scoring folders, old challenge notes, or prior root-cause notes.
- Never substitute parser/scaffold outputs for Codex role outputs.
- Never merge article jobs into aggregate-only outputs.
- Never skip a failed, blocked, or incomplete job.
- Never proceed to deterministic math before Pre-Math QC stage lock.
- Never proceed to Arbiter before Secondary Agentic Review stage lock.
- Never claim readiness unless `validate-agentic-protocol` passes and Agentic Final Lock exists.

Stop only if:
- `next-agent-job` returns a hard blocker,
- an import fails three times for the same job,
- protocol validation fails,
- a command errors in a way that requires code repair or missing source files,
- the run appears contaminated by answer-key or scoring exposure.

State/log:
- Preserve all generated run artifacts under `artifacts/agentic_runs/<run_id>/`.
- After each role stage, run `uv run ahaudit orchestration-status --run-id <run_id>`.
- In the final report, include job counts by status, stage locks created, blockers if any, and the exact validation results.
```

## Proof Ladder Before 136 Papers

Run this in order before the production 136-paper corpus:

1. Mechanical fake-output dry run.
2. Three real non-final PDFs through true fresh-context subagents.
3. Ten real non-final PDFs through the same harness.
4. Only then run the 136-paper corpus.

Each proof run must show:

- all article-role jobs locked,
- deterministic math ran only after Pre-Math QC,
- Secondary Agentic Review ran before Arbiter,
- `validate-agentic-protocol` passed,
- Agentic Final Lock was created,
- public-release validation passed.
