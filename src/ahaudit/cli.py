from __future__ import annotations

import argparse
from pathlib import Path

from ahaudit.adjudication import (
    build_adjudication_packet,
    claim_next_adjudication_job,
    fail_adjudication_job,
    finalize_independent_adjudication,
    import_adjudication_output,
    invalidate_adjudication_output,
    prepare_independent_adjudication,
    record_adjudication_agent_spawn,
    run_adjudication_math,
    validate_independent_adjudication,
)
from ahaudit.calibration import score_known_answer_key, score_paper_verdicts
from ahaudit.workflow import (
    advance_agent_stage,
    build_agent_job_prompt,
    build_paper_verdicts,
    build_public_release,
    build_research_packet,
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
    validate_agent_job,
    validate_agentic_protocol,
    validate_public_release,
    validate_simple_agentic_run,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ahaudit",
        description="Agentic hormone statistical audit workflow.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest-corpus")
    ingest.add_argument("--source-dir", type=Path, required=True)
    ingest.add_argument("--manifest", type=Path)

    for command in [
        "run-reader-pass",
        "run-input-builder-pass",
        "run-pre-math-qc",
        "run-deterministic-math",
        "run-math-triage",
        "run-secondary-agentic-review",
        "run-arbiter",
        "build-research-packet",
    ]:
        stage = subparsers.add_parser(command)
        stage.add_argument("--run-id", required=True)

    final_agentic = subparsers.add_parser("finalize-agentic-lock")
    final_agentic.add_argument("--run-id", required=True)

    finalize = subparsers.add_parser("finalize-publication-lock")
    finalize.add_argument("--run-id", required=True)

    run_all = subparsers.add_parser("run-all")
    run_all.add_argument("--run-id", required=True)

    scaffold = subparsers.add_parser("run-scaffold-draft")
    scaffold.add_argument("--run-id", required=True)
    scaffold.add_argument("--allow-parser-scaffold", action="store_true")

    protocol = subparsers.add_parser("validate-agentic-protocol")
    protocol.add_argument("--run-id", required=True)

    next_job = subparsers.add_parser("next-agent-job")
    next_job.add_argument("--run-id", required=True)

    claim_job = subparsers.add_parser("claim-next-agent-job")
    claim_job.add_argument("--run-id", required=True)

    build_job = subparsers.add_parser("build-agent-job-prompt")
    build_job.add_argument("--run-id", required=True)
    build_job.add_argument("--role", required=True)
    build_job.add_argument("--article-id", required=True)

    validate_job = subparsers.add_parser("validate-agent-job")
    validate_job.add_argument("--run-id", required=True)
    validate_job.add_argument("--role", required=True)
    validate_job.add_argument("--article-id", required=True)
    validate_job.add_argument("--input-path", type=Path)

    import_job = subparsers.add_parser("import-agent-job-output")
    import_job.add_argument("--run-id", required=True)
    import_job.add_argument("--role", required=True)
    import_job.add_argument("--article-id", required=True)
    import_job.add_argument("--input-path", type=Path, required=True)
    import_job.add_argument("--subagent-id", default="")

    spawn = subparsers.add_parser("record-agent-spawn")
    spawn.add_argument("--run-id", required=True)
    spawn.add_argument("--role", required=True)
    spawn.add_argument("--article-id", required=True)
    spawn.add_argument("--subagent-id", required=True)

    advance = subparsers.add_parser("advance-agent-stage")
    advance.add_argument("--run-id", required=True)
    advance.add_argument("--role", required=True)

    orch_status = subparsers.add_parser("orchestration-status")
    orch_status.add_argument("--run-id", required=True)

    prepare_run = subparsers.add_parser("prepare-agentic-run")
    prepare_run.add_argument("--run-id", required=True)
    prepare_run.add_argument("--source-dir", type=Path, required=True)
    prepare_run.add_argument("--manifest", type=Path, required=True)
    prepare_run.add_argument("--batch-size", type=int, default=4)

    simple_prepare = subparsers.add_parser("prepare-simple-agentic-run")
    simple_prepare.add_argument("--run-id", required=True)
    simple_prepare.add_argument("--source-dir", type=Path, required=True)
    simple_prepare.add_argument("--manifest", type=Path, required=True)
    simple_prepare.add_argument("--batch-size", type=int, default=8)

    simple_claim = subparsers.add_parser("claim-next-simple-job")
    simple_claim.add_argument("--run-id", required=True)

    simple_import = subparsers.add_parser("import-simple-agent-output")
    simple_import.add_argument("--run-id", required=True)
    simple_import.add_argument("--role", required=True)
    simple_import.add_argument("--article-id", required=True)
    simple_import.add_argument("--input-path", type=Path, required=True)
    simple_import.add_argument("--subagent-id", default="")

    simple_math = subparsers.add_parser("run-simple-deterministic-math")
    simple_math.add_argument("--run-id", required=True)

    simple_review = subparsers.add_parser("run-simple-result-review")
    simple_review.add_argument("--run-id", required=True)

    simple_final = subparsers.add_parser("finalize-simple-agentic-lock")
    simple_final.add_argument("--run-id", required=True)

    simple_validate = subparsers.add_parser("validate-simple-agentic-run")
    simple_validate.add_argument("--run-id", required=True)

    score = subparsers.add_parser("score-known-answer-key")
    score.add_argument("--run-id", required=True)
    score.add_argument("--answer-key-dir", type=Path, required=True)
    score.add_argument("--output-dir", type=Path)

    verdicts = subparsers.add_parser("build-paper-verdicts")
    verdicts.add_argument("--run-id", required=True)

    score_verdicts = subparsers.add_parser("score-paper-verdicts")
    score_verdicts.add_argument("--run-id", required=True)
    score_verdicts.add_argument("--answer-key-dir", type=Path, required=True)
    score_verdicts.add_argument("--output-dir", type=Path)

    release = subparsers.add_parser("validate-public-release")
    release.add_argument("--release-dir", type=Path)

    build_release = subparsers.add_parser("build-public-release")
    build_release.add_argument("--run-id", required=True)
    build_release.add_argument("--output-dir", type=Path)

    packets = subparsers.add_parser("prepare-agent-packets")
    packets.add_argument("--run-id", required=True)
    packets.add_argument("--role", required=True)

    import_output = subparsers.add_parser("import-agent-output")
    import_output.add_argument("--run-id", required=True)
    import_output.add_argument("--role", required=True)
    import_output.add_argument("--input-path", type=Path, required=True)

    adjudication_prepare = subparsers.add_parser("prepare-independent-adjudication")
    adjudication_prepare.add_argument("--run-id", required=True)
    adjudication_prepare.add_argument("--adjudication-id", required=True)
    adjudication_prepare.add_argument("--no-sample-size", type=int, default=60)
    adjudication_prepare.add_argument("--seed", type=int, default=20260713)

    adjudication_claim = subparsers.add_parser("claim-next-adjudication-job")
    adjudication_claim.add_argument("--run-id", required=True)
    adjudication_claim.add_argument("--adjudication-id", required=True)

    adjudication_spawn = subparsers.add_parser("record-adjudication-agent-spawn")
    adjudication_spawn.add_argument("--run-id", required=True)
    adjudication_spawn.add_argument("--adjudication-id", required=True)
    adjudication_spawn.add_argument("--article-id", required=True)
    adjudication_spawn.add_argument("--role", required=True)
    adjudication_spawn.add_argument("--subagent-id", required=True)

    adjudication_import = subparsers.add_parser("import-adjudication-output")
    adjudication_import.add_argument("--run-id", required=True)
    adjudication_import.add_argument("--adjudication-id", required=True)
    adjudication_import.add_argument("--article-id", required=True)
    adjudication_import.add_argument("--role", required=True)
    adjudication_import.add_argument("--input-path", type=Path, required=True)
    adjudication_import.add_argument("--subagent-id", required=True)

    adjudication_fail = subparsers.add_parser("fail-adjudication-job")
    adjudication_fail.add_argument("--run-id", required=True)
    adjudication_fail.add_argument("--adjudication-id", required=True)
    adjudication_fail.add_argument("--article-id", required=True)
    adjudication_fail.add_argument("--role", required=True)
    adjudication_fail.add_argument("--reason", required=True)

    adjudication_invalidate = subparsers.add_parser("invalidate-adjudication-output")
    adjudication_invalidate.add_argument("--run-id", required=True)
    adjudication_invalidate.add_argument("--adjudication-id", required=True)
    adjudication_invalidate.add_argument("--article-id", required=True)
    adjudication_invalidate.add_argument("--role", required=True)
    adjudication_invalidate.add_argument("--reason", required=True)

    for command in [
        "run-adjudication-math",
        "finalize-independent-adjudication",
        "build-adjudication-packet",
        "validate-independent-adjudication",
    ]:
        adjudication_stage = subparsers.add_parser(command)
        adjudication_stage.add_argument("--run-id", required=True)
        adjudication_stage.add_argument("--adjudication-id", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path.cwd()
    if args.command == "ingest-corpus":
        target = ingest_corpus(root, args.source_dir, args.manifest)
        print(f"Ingested corpus metadata at {target}.")
        return 0
    if args.command == "run-reader-pass":
        target = run_reader_pass(root, args.run_id)
        print(f"Built Full-Paper Reader output at {target}.")
        return 0
    if args.command == "run-input-builder-pass":
        target = run_input_builder_pass(root, args.run_id)
        print(f"Built Statistical Input Builder output at {target}.")
        return 0
    if args.command == "run-pre-math-qc":
        target = run_pre_math_qc(root, args.run_id)
        print(f"Built Pre-Math QC output at {target}.")
        return 0
    if args.command == "run-deterministic-math":
        target = run_deterministic_math(root, args.run_id)
        print(f"Built deterministic math results at {target}.")
        return 0
    if args.command == "run-math-triage":
        target = run_math_triage(root, args.run_id)
        print(f"Built Math Triage output at {target}.")
        return 0
    if args.command == "run-secondary-agentic-review":
        target = run_secondary_agentic_review(root, args.run_id)
        print(f"Built Secondary Agentic Review output at {target}.")
        return 0
    if args.command == "run-arbiter":
        target = run_arbiter(root, args.run_id)
        print(f"Built Arbiter output at {target}.")
        return 0
    if args.command in {"finalize-agentic-lock", "finalize-publication-lock"}:
        try:
            target = finalize_agentic_lock(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Built Agentic Final Lock output at {target}.")
        return 0
    if args.command == "run-all":
        try:
            validate_agentic_protocol(root, args.run_id)
            target = finalize_agentic_lock(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Agentic protocol passed; built Agentic Final Lock output at {target}.")
        return 0
    if args.command == "run-scaffold-draft":
        if not args.allow_parser_scaffold:
            raise SystemExit("Refusing parser scaffold run without --allow-parser-scaffold.")
        target = run_scaffold_draft(root, args.run_id)
        print(f"Built parser/scaffold draft at {target}; run is protocol_invalid and cannot be scored or locked.")
        return 0
    if args.command == "validate-agentic-protocol":
        try:
            target = validate_agentic_protocol(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Agentic protocol validation passed at {target}.")
        return 0
    if args.command == "next-agent-job":
        target = next_agent_job(root, args.run_id)
        print(target.read_text(encoding="utf-8"))
        return 0
    if args.command == "claim-next-agent-job":
        try:
            target = claim_next_agent_job(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(target.read_text(encoding="utf-8"))
        return 0
    if args.command == "build-agent-job-prompt":
        try:
            target = build_agent_job_prompt(root, args.run_id, args.role, args.article_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Built agent job prompt at {target}.")
        return 0
    if args.command == "validate-agent-job":
        try:
            target = validate_agent_job(root, args.run_id, args.role, args.article_id, args.input_path)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Agent job validation passed at {target}.")
        return 0
    if args.command == "record-agent-spawn":
        try:
            target = record_agent_spawn(root, args.run_id, args.role, args.article_id, args.subagent_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Recorded Codex subagent spawn at {target}.")
        return 0
    if args.command == "import-agent-job-output":
        try:
            target = import_agent_job_output(root, args.run_id, args.role, args.article_id, args.input_path, args.subagent_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Imported locked article-level Codex output at {target}.")
        return 0
    if args.command == "advance-agent-stage":
        try:
            target = advance_agent_stage(root, args.run_id, args.role)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Advanced article-level Codex outputs into stage at {target}.")
        return 0
    if args.command == "orchestration-status":
        target = orchestration_status(root, args.run_id)
        print(f"Built orchestration status at {target}.")
        return 0
    if args.command == "prepare-agentic-run":
        target = prepare_agentic_run(root, args.run_id, args.source_dir, args.manifest, args.batch_size)
        print(f"Prepared blind agentic run workspace at {target}.")
        return 0
    if args.command == "prepare-simple-agentic-run":
        target = prepare_simple_agentic_run(root, args.run_id, args.source_dir, args.manifest, args.batch_size)
        print(f"Prepared simple blind agentic run workspace at {target}.")
        return 0
    if args.command == "claim-next-simple-job":
        try:
            target = claim_next_simple_job(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(target.read_text(encoding="utf-8"))
        return 0
    if args.command == "import-simple-agent-output":
        try:
            target = import_simple_agent_output(root, args.run_id, args.role, args.article_id, args.input_path, args.subagent_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Imported locked simple agent output at {target}.")
        return 0
    if args.command == "run-simple-deterministic-math":
        try:
            target = run_simple_deterministic_math(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Built simple deterministic math results at {target}.")
        return 0
    if args.command == "run-simple-result-review":
        raise SystemExit(
            "Result review is not a parser/math shortcut. Use "
            "`ahaudit claim-next-simple-job --run-id <run_id>` after deterministic math, "
            "spawn fresh-context result_review agents, and import their outputs."
        )
    if args.command == "finalize-simple-agentic-lock":
        try:
            target = finalize_simple_agentic_lock(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Built simple Agentic Final Lock output at {target}.")
        return 0
    if args.command == "validate-simple-agentic-run":
        try:
            target = validate_simple_agentic_run(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Simple agentic validation passed at {target}.")
        return 0
    if args.command == "score-known-answer-key":
        try:
            target = score_known_answer_key(
                root,
                run_id=args.run_id,
                answer_key_dir=args.answer_key_dir,
                output_dir=args.output_dir,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Scored known answer key at {target}.")
        return 0
    if args.command == "build-paper-verdicts":
        try:
            target = build_paper_verdicts(root, args.run_id)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Built paper-level verdicts at {target}.")
        return 0
    if args.command == "score-paper-verdicts":
        try:
            target = score_paper_verdicts(
                root,
                run_id=args.run_id,
                answer_key_dir=args.answer_key_dir,
                output_dir=args.output_dir,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Scored paper-level verdicts at {target}.")
        return 0
    if args.command == "build-research-packet":
        target = build_research_packet(root, args.run_id)
        print(f"Built research staff packet at {target}.")
        return 0
    if args.command == "prepare-agent-packets":
        target = prepare_agent_packets(root, args.run_id, args.role)
        print(f"Prepared Codex role packet at {target}.")
        return 0
    if args.command == "import-agent-output":
        target = import_agent_output(root, args.run_id, args.role, args.input_path)
        print(f"Imported locked Codex role output at {target}.")
        return 0
    if args.command == "prepare-independent-adjudication":
        target = prepare_independent_adjudication(
            root,
            args.run_id,
            args.adjudication_id,
            no_sample_size=args.no_sample_size,
            seed=args.seed,
        )
        print(f"Prepared immutable independent adjudication at {target}.")
        return 0
    if args.command == "claim-next-adjudication-job":
        target = claim_next_adjudication_job(root, args.run_id, args.adjudication_id)
        print(target.read_text(encoding="utf-8"))
        return 0
    if args.command == "record-adjudication-agent-spawn":
        target = record_adjudication_agent_spawn(
            root,
            args.run_id,
            args.adjudication_id,
            args.article_id,
            args.role,
            args.subagent_id,
        )
        print(f"Recorded adjudication agent spawn at {target}.")
        return 0
    if args.command == "import-adjudication-output":
        target = import_adjudication_output(
            root,
            args.run_id,
            args.adjudication_id,
            args.article_id,
            args.role,
            args.input_path,
            args.subagent_id,
        )
        print(f"Imported and locked independent adjudication output at {target}.")
        return 0
    if args.command == "fail-adjudication-job":
        target = fail_adjudication_job(
            root,
            args.run_id,
            args.adjudication_id,
            args.article_id,
            args.role,
            args.reason,
        )
        print(f"Recorded adjudication job failure at {target}.")
        return 0
    if args.command == "invalidate-adjudication-output":
        target = invalidate_adjudication_output(
            root,
            args.run_id,
            args.adjudication_id,
            args.article_id,
            args.role,
            args.reason,
        )
        print(f"Invalidated and preserved adjudication output at {target}.")
        return 0
    if args.command == "run-adjudication-math":
        target = run_adjudication_math(root, args.run_id, args.adjudication_id)
        print(f"Built adjudication deterministic/reference math at {target}.")
        return 0
    if args.command == "finalize-independent-adjudication":
        target = finalize_independent_adjudication(root, args.run_id, args.adjudication_id)
        print(f"Finalized independent adjudication at {target}.")
        return 0
    if args.command == "build-adjudication-packet":
        target = build_adjudication_packet(root, args.run_id, args.adjudication_id)
        print(f"Built publication-ready adjudication packet at {target}.")
        return 0
    if args.command == "validate-independent-adjudication":
        target = validate_independent_adjudication(root, args.run_id, args.adjudication_id)
        print(f"Independent adjudication validation passed at {target}.")
        return 0
    if args.command == "validate-public-release":
        target = validate_public_release(root, args.release_dir)
        print(f"Public release validation passed at {target}.")
        return 0
    if args.command == "build-public-release":
        target = build_public_release(root, args.run_id, args.output_dir)
        print(f"Built public release bundle at {target}.")
        return 0
    raise SystemExit(f"Unknown command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
