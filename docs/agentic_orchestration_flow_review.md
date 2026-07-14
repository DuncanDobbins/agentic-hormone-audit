# Agentic Orchestration Flow Review

This document explains the current Agentic Hormone Audit flow after strict orchestration and Agentic Final Lock changes. It is meant for review before any large 136-paper or manuscript-scale run.

## Core Idea

Method framing:

> Codex-orchestrated evidence extraction and adjudication with deterministic statistical verification.

That means:

- Codex agents read PDFs, build evidence maps, create candidate rows, QC inputs, triage math results, run secondary uncertainty review, adjudicate conflicts, and finalize the database.
- Deterministic code is the only arithmetic judge for SPRITE/impossible-SD and strict range-plausibility.
- Publication QA happens outside the pipeline and is not a required pipeline gate.
- Parser/scaffold output can help navigation, but it cannot count as final production evidence.

## Very Short Version

1. PDFs and metadata are ingested.
2. A strict blind run is prepared.
3. The run creates one required job for every paper and every Codex role.
4. Codex claims one job at a time.
5. Codex spawns one fresh-context subagent for that job.
6. The subagent writes the required role outputs.
7. The repo imports, validates, hashes, and locks that job.
8. After every article for a role is locked, the role stage is advanced.
9. Deterministic math runs only after Pre-Math QC is locked.
10. Math Triage and Secondary Agentic Review handle positives and uncertainty.
11. Arbiter reconciles all locked evidence.
12. Protocol validation checks that no shortcut happened.
13. Agentic Final Lock writes the manuscript database.

For 136 papers, this requires:

`136 papers x 6 agent roles = 816 locked article-role jobs`

## What The Repo Enforces

- A strict run has an article-level job ledger.
- Every `article_id x role` job must be locked.
- Aggregate role output cannot satisfy a strict run.
- Parser-only/scaffold runs are marked `protocol_invalid`.
- `run-all`, known-answer-key scoring, and Agentic Final Lock require protocol validation.
- An imported job must include required files and an `agent_attestation.json`.
- The attestation must say the agent used only allowed inputs and did not use forbidden inputs.
- Imported outputs cannot include PDFs.
- Answer keys and scoring folders are forbidden before output lock.
- Jobs cannot be silently skipped.
- Failed imports can be retried, but after three failed imports the job becomes blocked.

## What The Repo Does Not Do By Itself

The Python repo does not itself run frontier-model reasoning. It prepares prompts, validates outputs, tracks state, and enforces locks. The Codex app loop still has to:

- read `claim-next-agent-job`,
- spawn a fresh-context Codex subagent,
- give that subagent the claimed prompt,
- collect the subagent output folder,
- record the subagent ID,
- import the output back into `ahaudit`,
- repeat until complete.

So the repo is the state machine and enforcement layer. The Codex app loop is the execution layer.

## Main Artifacts

Created under `artifacts/agentic_runs/<run_id>/`:

- `blind_workspace/`: blind input workspace with PDFs, manifest, state, and run instructions.
- `orchestration/`: job ledger, claimed job state, prompts, spawn records, status files.
- `agent_outputs/<role>/<article_id>/payload/`: locked imported output from each fresh-context subagent.
- `stage_locks/`: lock files proving each stage output was frozen.
- `reader_pass/`, `input_builder_pass/`, `pre_math_qc/`, `deterministic_math/`, `math_triage/`, `secondary_agentic_review/`, `arbiter/`: merged locked stages.
- `agentic_final_lock/`: final pipeline database after agentic adjudication.
- `research_packet/`: staff-facing packet after Agentic Final Lock.

## Required Roles

1. Corpus Manager: ingest PDFs, metadata, hashes, duplicate status, and eligibility.
2. Full-Paper Reader Agent: read full manuscripts, tables, captions, methods, supplements, and scale descriptions.
3. Statistical Input Builder Agent: build defensible mean/SD/n/bounds/granularity candidate inputs with provenance.
4. Pre-Math QC Agent: independently approve, revise, reject, or mark uncertain before math.
5. Deterministic Math Engine: exact SPRITE and strict range-plausibility only on approved inputs.
6. Math Triage Agent: review deterministic outputs without replacing the math.
7. Secondary Agentic Review: second-pass review of unresolved positives and conflicts.
8. Arbiter Agent: reconcile all locked prior outputs.
9. Agentic Final Lock: write the locked manuscript database from arbiter classifications.

Allowed final classifications:

- `confirmed_sprite_error`
- `confirmed_range_plausibility_error`
- `no_error_detected`
- `unsupported_insufficient_evidence`
- `agentic_review_unresolved`
- `excluded_not_in_scope`

No positive should be confirmed unless it has both deterministic math support and evidence support.

## Strict Run Order

1. Full-Paper Reader jobs for all papers.
2. Advance Full-Paper Reader stage.
3. Statistical Input Builder jobs for all papers.
4. Advance Statistical Input Builder stage.
5. Pre-Math QC jobs for all papers.
6. Advance Pre-Math QC stage.
7. Run deterministic math once.
8. Math Triage jobs for all papers.
9. Advance Math Triage stage.
10. Secondary Agentic Review jobs for all papers.
11. Advance Secondary Agentic Review stage.
12. Arbiter jobs for all papers.
13. Advance Arbiter stage.
14. Validate agentic protocol.
15. Agentic Final Lock.
16. Research packet.
17. Public-release validation.

## Strict Validation Gate

`ahaudit validate-agentic-protocol` fails if any of these are true:

- any article-role job is missing,
- any article-role job is not locked,
- a required role output file is missing,
- an attestation is missing,
- an attestation has the wrong role,
- an attestation does not declare fresh context,
- an attestation says forbidden inputs were used,
- article ID scope is wrong,
- PDF hash is wrong,
- dependency lock hashes are missing or wrong,
- parser/scaffold markers appear in final role outputs,
- forbidden answer-key/scoring artifacts appear,
- role-stage locks are missing,
- stage locks did not come from article-level Codex outputs,
- deterministic math lock is missing.

## Known-Answer-Key Scoring

Known-answer-key scoring is only for calibration or challenge runs with a locked answer key. It is not the normal 136-paper manuscript workflow unless a separate reference key exists.

Scoring is blocked unless protocol validation passes.

## What A Valid 136-Paper Run Would Prove

A valid 136-paper run would prove:

- each paper went through every required role,
- every role output was imported from a claimed Codex subagent job,
- every job was locked with hashes and attestations,
- deterministic math ran only on QC-approved inputs,
- positives were triaged, second-pass reviewed, and arbitrated,
- Agentic Final Lock wrote the final database,
- the final database has an audit trail.

It would not prove that the method is perfect. It would prove the audit process was followed.

## Places For Duncan Feedback

- Is one fresh-context subagent per paper-role strict enough?
- Should any role require two independent Codex agents instead of one?
- Should the Reader and Builder roles be allowed to use parser/scaffold navigation, or should they read only PDFs?
- Should three failed imports be the right retry limit?
- Should the research packet include every unsupported row or only positives and unresolved rows?
- Should the 136-paper run be done in batches for monitoring, or as one continuous run with no scoring until the end?

## Driver Prompt Skeleton

```text
Repeatedly run ahaudit next-agent-job. If the action is agent_job, claim it, spawn exactly one fresh-context Codex subagent with fork_context=false, record the returned subagent ID, import the output, and continue. If the action is advance_agent_stage or run_deterministic_math, run exactly that command. If any job becomes blocked or protocol validation fails, stop and report the blocker. Never open answer keys, scoring folders, or prior challenge notes.
```
