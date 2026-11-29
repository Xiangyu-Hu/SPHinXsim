"""English command-line lifecycle for durable AgentCAE workflows (calibration & RL)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

from .agent import (
    AgentCAE,
    AgentRuntime,
    AgentRuntimeSettings,
    AgentServiceError,
    ExtractorPlanningContext,
    MockExtractorPlannerClient,
    ProviderExtractorPlannerClient,
    build_default_workflow_registry,
    resolve_workflow_kind,
)
from .llm import normalize_llm_provider
from .llm.structured_provider import create_structured_backend


def configure_agent_parser(subparsers, project_root: Path) -> None:
    agent = subparsers.add_parser(
        "agent",
        help="Manage durable AgentCAE workflows (calibration, Gymnasium RL, and extractors).",
    )
    agent.add_argument(
        "--workspace",
        default=str(project_root / ".build-temp" / "agent"),
        help="Persistent Agent workspace containing state and SQLite checkpoints.",
    )
    agent.set_defaults(agent_project_root=str(project_root))
    commands = agent.add_subparsers(dest="agent_command", required=True)

    start = commands.add_parser("start", help="Plan and start a new Agent workflow.")
    start.add_argument(
        "prompt",
        nargs="?",
        default="",
        help="English simulation, optimization, sweep, or RL control objective.",
    )
    start.add_argument("--workflow-id", default=None)
    start.add_argument(
        "--workflow-kind",
        "--kind",
        dest="workflow_kind",
        choices=("auto", "calibration", "optimization", "sweep", "rl"),
        default="auto",
        help="Workflow family to run (default: auto-detect from prompt or --spec-file).",
    )
    start.add_argument(
        "--spec-file",
        "--spec",
        dest="spec_file",
        default=None,
        help="Optional JSON file containing an explicit CalibrationWorkflowDefinition or RLWorkflowDefinition.",
    )
    start.add_argument("--planner", default=None, help=argparse.SUPPRESS)
    start.add_argument(
        "--replanner",
        default=None,
        help=argparse.SUPPRESS,
    )
    start.add_argument(
        "--generation-provider",
        default=None,
        help=argparse.SUPPRESS,
    )
    start.add_argument(
        "--preview-provider",
        default=None,
        help=(
            "Multimodal reviewer: mock, ollama, openai, or nvidia_nim. "
            "Defaults to SPHINXSIM_LLM_PROVIDER."
        ),
    )
    start.add_argument("--timeout", type=float, default=300.0)
    start.add_argument(
        "--analysis-plan",
        help="JSON file defining a builtin or declarative AnalysisPlan.",
    )
    start.add_argument("--no-approval", action="store_true")
    start.add_argument("--json", action="store_true")
    start.set_defaults(func=cmd_agent_start)

    for name, help_text, handler in (
        ("status", "Show persisted workflow status.", cmd_agent_status),
        (
            "approve",
            "Approve the complete Plan and run it to a terminal state.",
            cmd_agent_approve,
        ),
        ("resume", "Resume a non-approval checkpoint.", cmd_agent_resume),
        ("cancel", "Cancel the workflow.", cmd_agent_cancel),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("workflow_id")
        command.add_argument("--json", action="store_true")
        if name in {"approve", "resume"}:
            command.add_argument(
                "--background",
                action="store_true",
                help="Submit a durable worker and return immediately.",
            )
        command.set_defaults(func=handler)

    for name in ("events", "execution", "results"):
        command = commands.add_parser(
            name,
            help="Inspect persisted execution events or live result frames.",
        )
        command.add_argument("workflow_id")
        command.add_argument("--after", type=int, default=0)
        command.set_defaults(func=cmd_agent_execution)

    report = commands.add_parser("report", help="Build an auditable workflow report.")
    report.add_argument("workflow_id")
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=cmd_agent_report)

    promote = commands.add_parser(
        "promote",
        help=(
            "Promote a calibration workflow's best JSON config or an RL workflow's "
            "trained policy bundle."
        ),
    )
    promote.add_argument("workflow_id")
    promote.add_argument(
        "config_path",
        help="Destination JSON file (calibration) or policy bundle directory (RL).",
    )
    promote.add_argument(
        "--candidate",
        default="best",
        help="Select 'best' (default) or a 1-based iteration/chunk number.",
    )
    promote.add_argument("--dry-run", action="store_true")
    promote.add_argument("--json", action="store_true")
    promote.set_defaults(func=cmd_agent_promote)

    extractor = commands.add_parser(
        "extractor",
        help="Plan and run safe declarative VTP extractors.",
    )
    extractor_commands = extractor.add_subparsers(
        dest="extractor_command",
        required=True,
    )
    plan_extractor = extractor_commands.add_parser(
        "plan",
        help="Ask a structured planner for one data-only extractor definition.",
    )
    plan_extractor.add_argument("request")
    plan_extractor.add_argument(
        "--config",
        required=True,
        help="Validated case JSON used to derive body and dimension allow-lists.",
    )
    plan_extractor.add_argument("--provider", default=None, help=argparse.SUPPRESS)
    plan_extractor.add_argument(
        "--response-file",
        help="Mock provider JSON response used for deterministic evaluation.",
    )
    plan_extractor.add_argument("--json", action="store_true")
    plan_extractor.set_defaults(func=cmd_agent_extractor_plan)

    list_extractors = extractor_commands.add_parser(
        "list",
        help="List persisted safe extractor definitions.",
    )
    list_extractors.add_argument("--json", action="store_true")
    list_extractors.set_defaults(func=cmd_agent_extractor_list)

    analyze = extractor_commands.add_parser(
        "analyze",
        help="Apply a persisted extractor to existing SPHinXsim artifacts.",
    )
    analyze.add_argument("extractor_id")
    analyze.add_argument("config_path")
    analyze.add_argument("output_dir")
    analyze.add_argument("--json", action="store_true")
    analyze.set_defaults(func=cmd_agent_extractor_analyze)


def cmd_agent_start(args: argparse.Namespace) -> int:
    runtime = AgentRuntime(args.agent_project_root, args.workspace)
    workflow_id = args.workflow_id or f"agent_{uuid4().hex[:12]}"
    try:
        configured_provider = normalize_llm_provider()
        spec_payload = None
        spec_file = None
        if getattr(args, "spec_file", None):
            spec_path = Path(args.spec_file).resolve()
            spec_file = str(spec_path)
            spec_payload = json.loads(spec_path.read_text(encoding="utf-8"))
        resolved_kind = resolve_workflow_kind(
            args.prompt,
            requested_kind=getattr(args, "workflow_kind", "auto"),
            spec_payload=spec_payload,
            registry=build_default_workflow_registry(),
        )
        prompt_text = args.prompt.strip()
        if not prompt_text and spec_file is not None:
            prompt_text = f"Execute {resolved_kind} workflow from {Path(spec_file).name}."
        if not prompt_text:
            raise ValueError("Provide a non-empty prompt or --spec-file FILE")
        settings = AgentRuntimeSettings(
            workflow_id=workflow_id,
            workflow_kind=resolved_kind,
            spec_file=spec_file,
            planner_provider=args.planner or configured_provider,
            replanner_provider=args.replanner or configured_provider,
            generation_provider=args.generation_provider or configured_provider,
            preview_provider=args.preview_provider or configured_provider,
            require_approval=not args.no_approval,
            command_timeout=args.timeout,
            analysis_plan=(
                json.loads(Path(args.analysis_plan).read_text(encoding="utf-8"))
                if getattr(args, "analysis_plan", None)
                else None
            ),
        )
        runtime.save_settings(settings)
        status = runtime.create_service(settings, starting=True).start(
            prompt_text,
            workflow_id=workflow_id,
        )
        if not args.json:
            print(f"[Agent] Project root: {runtime.project_root}")
            print(f"[Agent] Workspace: {runtime.workspace}")
        _print_status(status, as_json=args.json)
        return _status_code(status.status.value)
    except (AgentServiceError, OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Agent start failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_status(args: argparse.Namespace) -> int:
    return _run_existing(args, "status", execution_enabled=False)


def cmd_agent_approve(args: argparse.Namespace) -> int:
    return _run_managed(args, "approve")


def cmd_agent_resume(args: argparse.Namespace) -> int:
    return _run_managed(args, "resume")


def cmd_agent_cancel(args: argparse.Namespace) -> int:
    try:
        status = AgentCAE(args.agent_project_root, args.workspace).cancel(
            args.workflow_id
        )
        _print_status(status, as_json=args.json)
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Agent cancel failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_execution(args):
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        result = (
            facade.events(args.workflow_id, after=args.after)
            if args.agent_command == "events"
            else facade.live_results(args.workflow_id)
            if args.agent_command == "results"
            else facade.execution_status(args.workflow_id)
        )
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Agent inspection failed: {exc}", file=sys.stderr)
        return 1


def _run_managed(args, action):
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        record = facade.submit(args.workflow_id, action=action)
        if getattr(args, "background", False):
            print(json.dumps(record, indent=2))
            return 0
        previous = None
        while True:
            execution = facade.execution_status(args.workflow_id)
            status = facade.status(args.workflow_id)
            if not args.json and _progress_key(status) != previous:
                _print_progress(status)
                previous = _progress_key(status)
            if execution.get("state") not in {"starting", "running", "cancelling"}:
                break
            time.sleep(1)
        _print_status(status, as_json=args.json)
        if execution.get("state") == "interrupted":
            print(
                "Worker interrupted; use resume to recover. "
                + execution.get("error_message", ""),
                file=sys.stderr,
            )
            return 1
        return _status_code(status.status.value)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Agent {action} failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_report(args: argparse.Namespace) -> int:
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        report = facade.report(args.workflow_id)
        if args.json:
            print(report.model_dump_json(indent=2))
        elif report.workflow_kind == "rl":
            print(f"Workflow ID: {report.workflow_id}")
            print("Workflow Kind: rl")
            print(f"Status: {report.status.value}")
            if report.rl_summary is not None:
                print(
                    f"Environment: {report.rl_summary.env_id} "
                    f"(algorithm={report.rl_summary.algorithm})"
                )
            print(f"Chunks: {len(report.rl_iterations)}")
            if report.baseline_return is not None:
                print(f"Baseline return (zero policy): {report.baseline_return:g}")
            if report.best_eval_return is not None:
                print(f"Best eval return: {report.best_eval_return:g}")
            if report.best_policy_dir is not None:
                print(f"Best policy bundle: {report.best_policy_dir}")
        else:
            print(f"Workflow ID: {report.workflow_id}")
            if report.workflow_kind != "calibration":
                print(f"Workflow Kind: {report.workflow_kind}")
            print(f"Status: {report.status.value}")
            if report.target_metric is not None and report.target_value is not None:
                print(f"Target: {report.target_metric} ({report.objective_goal}) = {report.target_value:g}")
            print(f"Iterations: {len(report.iterations)}")
            if report.best_result is not None:
                if report.best_result.parameter_values and len(report.best_result.parameter_values) > 1:
                    formatted_params = ", ".join(
                        f"{k}={v:g}" for k, v in report.best_result.parameter_values.items()
                    )
                    print(f"Best parameters: {formatted_params}")
                else:
                    print(f"Best parameter: {report.best_result.parameter_value:g}")
                print(f"Best metric: {report.best_result.metric_value:g}")
                print(f"Best absolute error: {report.best_result.absolute_error:g}")
        return _status_code(report.status.value)
    except (AgentServiceError, OSError, ValueError) as exc:
        print(f"Agent report failed: {exc}", file=sys.stderr)
        return 1


def _promote_rl_workflow(
    args: argparse.Namespace,
    workflow_data: dict,
) -> int:
    from .runtime.export_vtp import hash_file

    iterations = workflow_data.get("iterations", [])
    if not iterations:
        raise ValueError(
            f"RL workflow {args.workflow_id!r} has no completed training chunks"
        )
    choice = str(args.candidate).strip().lower()
    if choice == "best":
        selected = max(iterations, key=lambda item: item["eval_mean_return"])
        source_bundle = Path(
            workflow_data.get("best_policy_dir")
            or (Path(selected["checkpoint_dir"]) / "exported_policy")
        ).resolve()
    else:
        idx = int(choice)
        selected = next(
            (item for item in iterations if item["iteration"] == idx), None
        )
        if selected is None:
            raise ValueError(
                f"Chunk {idx} not found in RL workflow {args.workflow_id!r}"
            )
        source_bundle = (
            Path(selected["checkpoint_dir"]).resolve() / "exported_policy"
        )

    if not (source_bundle / "policy_manifest.json").is_file():
        raise ValueError(f"Exported RL policy bundle not found: {source_bundle}")

    target_dir = Path(args.config_path).resolve()
    if not args.dry_run:
        if target_dir.exists():
            shutil.rmtree(target_dir)
        shutil.copytree(source_bundle, target_dir)

    manifest_file = (
        target_dir / "policy_manifest.json"
        if not args.dry_run
        else source_bundle / "policy_manifest.json"
    )
    payload = {
        "workflow_id": args.workflow_id,
        "workflow_kind": "rl",
        "iteration": selected["iteration"],
        "episodes_completed": selected["episodes_completed"],
        "eval_mean_return": selected["eval_mean_return"],
        "improvement_vs_baseline": selected["improvement_vs_baseline"],
        "source_bundle": str(source_bundle),
        "policy_dir": str(target_dir),
        "applied": not args.dry_run,
        "dry_run": bool(args.dry_run),
        "manifest_sha256": hash_file(manifest_file),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        mode = "Dry run for RL policy" if args.dry_run else "Promoted RL policy"
        print(
            f"{mode} from workflow {args.workflow_id} "
            f"(chunk {selected['iteration']}, eval_return={selected['eval_mean_return']:g}) "
            f"-> {target_dir}"
        )
    return 0


def cmd_agent_promote(args: argparse.Namespace) -> int:
    import difflib
    from .agent.store import AgentTaskStore
    from .config.migrations import migrate_legacy_configuration
    from .config.schemas import SimulationConfig
    from .runtime.export_vtp import hash_file
    from .runtime.physics import check_config

    try:
        from .json_editor.json_format import format_json_like_source
    except ImportError:
        def format_json_like_source(payload, _ref_text, _ref_path):
            return json.dumps(payload, indent=2) + "\n"

    workspace = Path(args.workspace).resolve()
    workflow_file = (
        workspace / "store" / "workflows" / args.workflow_id / "workflow.json"
    )
    if not workflow_file.is_file():
        print(
            f"Agent promote failed: workflow {args.workflow_id!r} not found in {workspace}",
            file=sys.stderr,
        )
        return 1

    try:
        workflow_data = json.loads(workflow_file.read_text(encoding="utf-8"))
        if workflow_data.get("workflow_kind") == "rl":
            return _promote_rl_workflow(args, workflow_data)

        iterations = workflow_data.get("iterations", [])
        if not iterations:
            raise ValueError(
                f"Workflow {args.workflow_id!r} has no completed candidate iterations"
            )

        choice = str(args.candidate).strip().lower()
        if choice == "best":
            selected = min(
                iterations,
                key=lambda item: (
                    item["objective_loss"]
                    if item.get("objective_loss") is not None
                    else item["absolute_error"]
                ),
            )
        else:
            idx = int(choice)
            selected = next(
                (item for item in iterations if item["iteration"] == idx), None
            )
            if selected is None:
                raise ValueError(
                    f"Iteration {idx} not found in workflow {args.workflow_id!r}"
                )

        candidate_path = Path(selected["case_path"]).resolve()
        if not candidate_path.is_file():
            raise ValueError(f"Candidate configuration not found: {candidate_path}")

        candidate_payload = migrate_legacy_configuration(
            json.loads(candidate_path.read_text(encoding="utf-8"))
        )
        checked, _ = check_config(candidate_payload)
        SimulationConfig.model_validate(checked)

        target_path = Path(args.config_path).resolve()
        if target_path.suffix.lower() != ".json":
            raise ValueError("Destination config_path must end with .json")

        existing_text = (
            target_path.read_bytes().decode("utf-8") if target_path.is_file() else ""
        )
        reference_text = existing_text or candidate_path.read_bytes().decode("utf-8")
        formatted = format_json_like_source(
            candidate_payload,
            reference_text,
            target_path if target_path.is_file() else candidate_path,
        )
        diff = "".join(
            difflib.unified_diff(
                existing_text.splitlines(True),
                formatted.splitlines(True),
                fromfile=f"a/{target_path.name}" if existing_text else "/dev/null",
                tofile=f"b/{target_path.name}",
            )
        )

        backup_path = None
        if not args.dry_run:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if existing_text and existing_text != formatted:
                backup_path = target_path.with_name(target_path.name + ".bak")
                AgentTaskStore._atomic_write(backup_path, existing_text)
            AgentTaskStore._atomic_write(target_path, formatted)

        payload = {
            "workflow_id": args.workflow_id,
            "iteration": selected["iteration"],
            "parameter_value": selected["parameter_value"],
            "parameter_values": selected.get("parameter_values"),
            "metric_value": selected["metric_value"],
            "absolute_error": selected["absolute_error"],
            "objective_loss": selected.get("objective_loss"),
            "source_case": str(candidate_path),
            "config_file": str(target_path),
            "applied": not args.dry_run,
            "dry_run": bool(args.dry_run),
            "backup_file": str(backup_path) if backup_path is not None else None,
            "diff": diff,
            "sha256": hash_file(target_path) if target_path.is_file() else None,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            mode = "Dry run for" if args.dry_run else "Promoted"
            print(
                f"{mode} workflow {args.workflow_id} (iteration {selected['iteration']}, "
                f"parameter={selected['parameter_value']:g}, error={selected['absolute_error']:g}) "
                f"-> {target_path}"
            )
            if backup_path is not None:
                print(f"Backup written to: {backup_path}")
            if diff:
                print(diff.rstrip())
        return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Agent promote failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_extractor_plan(args: argparse.Namespace) -> int:
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        provider = normalize_llm_provider(args.provider)
        if provider == "mock":
            if not args.response_file:
                raise AgentServiceError(
                    "mock extractor planning requires --response-file"
                )
            raw = json.loads(Path(args.response_file).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise AgentServiceError("mock extractor response must be a JSON object")
            client = MockExtractorPlannerClient(raw)
        else:
            client = ProviderExtractorPlannerClient(
                create_structured_backend(provider)
            )
        context = ExtractorPlanningContext.from_case(args.config)
        spec = facade.plan_extractor(args.request, context, client)
        if args.json:
            print(spec.model_dump_json(indent=2))
        else:
            print(f"Extractor ID: {spec.extractor_id}")
            print(f"Body: {spec.body_name}")
            print(f"Outputs: {len(spec.outputs)}")
            print(f"Fingerprint: {spec.fingerprint}")
        return 0
    except (
        AgentServiceError,
        OSError,
        ValueError,
        RuntimeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"Agent extractor plan failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_extractor_list(args: argparse.Namespace) -> int:
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        catalog = facade.load_extractors()
        if args.json:
            print(catalog.model_dump_json(indent=2))
        elif not catalog.extractors:
            print("No extractors are registered.")
        else:
            for spec in catalog.extractors:
                print(f"{spec.extractor_id}: {spec.description}")
        return 0
    except (OSError, ValueError) as exc:
        print(f"Agent extractor list failed: {exc}", file=sys.stderr)
        return 1


def cmd_agent_extractor_analyze(args: argparse.Namespace) -> int:
    facade = AgentCAE(args.agent_project_root, args.workspace)
    try:
        result = facade.analyze(
            args.extractor_id,
            args.config_path,
            args.output_dir,
        )
        if args.json:
            print(result.model_dump_json(indent=2))
        else:
            print(f"Extractor ID: {result.metric}")
            print(f"State file: {result.state_file}")
            print(f"Particles: {result.particle_count}")
            for name, value in sorted(result.values.items()):
                print(f"{name}: {value:g} {result.unit}")
        return 0
    except (OSError, ValueError) as exc:
        print(f"Agent extractor analyze failed: {exc}", file=sys.stderr)
        return 1


def _run_existing(
    args: argparse.Namespace,
    operation: str,
    *,
    execution_enabled: bool,
) -> int:
    runtime = AgentRuntime(args.agent_project_root, args.workspace)
    try:
        settings = runtime.load_settings(args.workflow_id)
        service = runtime.create_service(
            settings,
            starting=False,
            execution_enabled=execution_enabled,
        )
        status = getattr(service, operation)(args.workflow_id)
        _print_status(status, as_json=args.json)
        return _status_code(status.status.value)
    except (AgentServiceError, OSError, ValueError, RuntimeError) as exc:
        print(f"Agent {operation} failed: {exc}", file=sys.stderr)
        return 1


def _run_approve_with_progress(args: argparse.Namespace) -> int:
    """Approve in a worker while printing durable workflow progress."""
    runtime = AgentRuntime(args.agent_project_root, args.workspace)
    try:
        settings = runtime.load_settings(args.workflow_id)
        service = runtime.create_service(
            settings,
            starting=False,
            execution_enabled=True,
        )
        print("[Agent] Plan approved. Execution started.", flush=True)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(service.approve, args.workflow_id)
            last_key = None
            while not future.done():
                try:
                    status = service.status(args.workflow_id)
                    key = _progress_key(status)
                    if key != last_key:
                        _print_progress(status)
                        last_key = key
                except (AgentServiceError, OSError, ValueError, RuntimeError) as exc:
                    print(
                        f"[Agent] Progress temporarily unavailable: {exc}",
                        flush=True,
                    )
                time.sleep(1.0)
            status = future.result()
        _print_status(status, as_json=False)
        return _status_code(status.status.value)
    except (AgentServiceError, OSError, ValueError, RuntimeError) as exc:
        print(f"Agent approve failed: {exc}", file=sys.stderr)
        return 1


def _progress_key(status) -> tuple[object, ...]:
    return (
        status.workflow_kind,
        status.status.value,
        status.phase,
        status.current_node,
        status.current_candidate_value,
        status.iteration_count,
        status.episodes_completed,
        status.best_parameter_value,
        status.best_metric_value,
        status.best_absolute_error,
        status.best_eval_return,
        status.error_message,
    )


def _print_progress(status) -> None:
    node = status.next_nodes[0] if status.next_nodes else "workflow_complete"
    if getattr(status, "workflow_kind", "calibration") == "rl":
        activities = {
            "prepare_case": "preparing the isolated RL baseline case",
            "preview_case": "rendering and reviewing the RL case",
            "decide": "scheduling the next RL training chunk",
            "execute_candidate": "running Gymnasium training episodes and policy evaluation",
            "replan": "evaluating recovery after a failed RL chunk",
            "workflow_complete": "workflow reached a terminal state",
        }
        print(
            "[Agent] "
            f"phase={status.phase}; "
            f"activity={activities.get(node, node)}; "
            f"episodes={status.episodes_completed or 0}/"
            f"{status.total_episodes or 0}",
            flush=True,
        )
        if status.best_eval_return is not None:
            print(
                f"[Agent] best_eval_return={status.best_eval_return:.6g}",
                flush=True,
            )
        if status.error_message:
            print(f"[Agent] message={status.error_message}", flush=True)
        return

    activities = {
        "prepare_case": "preparing the isolated simulation case",
        "preview_case": "rendering and reviewing the generated case",
        "decide": "selecting the next calibration candidate",
        "execute_candidate": "running SPHinXsim and analyzing the VTP result",
        "replan": "evaluating recovery after a failed candidate",
        "workflow_complete": "workflow reached a terminal state",
    }
    print(
        "[Agent] "
        f"phase={status.phase}; "
        f"activity={activities.get(node, node)}; "
        f"simulations={status.iteration_count}/"
        f"{status.plan_summary.maximum_simulations}; "
        f"target={status.target_metric} {status.target_value:g} "
        f"{status.plan_summary.target_unit}",
        flush=True,
    )
    if status.best_metric_value is not None:
        print(
            "[Agent] "
            f"best_parameter={status.best_parameter_value:g} "
            f"{status.plan_summary.parameter_unit}; "
            f"best_metric={status.best_metric_value:.9g} "
            f"{status.plan_summary.target_unit}; "
            f"error={status.best_absolute_error:.9g} "
            f"{status.plan_summary.target_unit}",
            flush=True,
        )
    if status.current_candidate_value is not None:
        print(
            "[Agent] "
            f"current_candidate={status.current_candidate_value:g} "
            f"{status.plan_summary.parameter_unit}",
            flush=True,
        )
    if status.error_message:
        print(f"[Agent] message={status.error_message}", flush=True)


def _print_status(status, *, as_json: bool) -> None:
    if as_json:
        print(status.model_dump_json(indent=2))
        return
    print(f"Workflow ID: {status.workflow_id}")
    if getattr(status, "workflow_kind", "calibration") != "calibration":
        print(f"Workflow Kind: {status.workflow_kind}")
    print(f"Status: {status.status.value}")
    print(f"Phase: {status.phase}")
    if getattr(status, "workflow_kind", "calibration") == "rl" and status.rl_summary is not None:
        rl = status.rl_summary
        print("Plan:")
        print(f"  Simulation: {rl.case_name}")
        print(f"  Environment: {rl.env_id}")
        print(f"  Algorithm: {rl.algorithm}")
        print(f"  Actuators: {', '.join(rl.actuator_names)} (obs_dim={rl.observation_dim})")
        print(f"  Horizon: {rl.max_steps_per_episode} steps x {rl.action_dt:g} s")
        print(
            f"  Episode budget: {rl.total_episodes} "
            f"(chunk size: {rl.episodes_per_chunk})"
        )
        if rl.target_return is not None:
            print(f"  Target return: {rl.target_return:g}")
        print(f"Plan approved: {'yes' if status.plan_approved else 'no'}")
        print(f"Case prepared: {'yes' if status.case_prepared else 'no'}")
        print(
            f"Episodes completed: {status.episodes_completed or 0}/{rl.total_episodes}"
        )
        print(f"Chunks: {status.iteration_count}")
        print(f"Replans: {status.replan_count}")
        if status.awaiting_approval and status.approval_request:
            print("Awaiting Plan approval: yes")
            print("Run the approve command to execute the complete Plan.")
        else:
            print("Awaiting Plan approval: no")
        if status.baseline_return is not None:
            print(f"Baseline return: {status.baseline_return:g}")
        if status.best_eval_return is not None:
            print(f"Best eval return: {status.best_eval_return:g}")
        if status.error_message:
            print(f"Error: {status.error_message}")
        return

    print("Plan:")
    print(f"  Simulation: {status.plan_summary.case_name}")
    print(f"  Body: {status.plan_summary.body_name}")
    bounds = status.plan_summary.parameter_bounds
    print(
        f"  Parameter: {status.plan_summary.parameter_name} "
        f"[{bounds[0]:g}, {bounds[1]:g}] "
        f"{status.plan_summary.parameter_unit}"
    )
    print(
        f"  Target: {status.plan_summary.target_metric} = "
        f"{status.plan_summary.target_value:g} "
        f"{status.plan_summary.target_unit}"
    )
    print(f"  Tolerance: {status.plan_summary.target_tolerance:g}")
    print(f"  Maximum simulations: {status.plan_summary.maximum_simulations}")
    print(f"Plan approved: {'yes' if status.plan_approved else 'no'}")
    print(f"Case prepared: {'yes' if status.case_prepared else 'no'}")
    print(f"Iterations: {status.iteration_count}")
    print(f"Replans: {status.replan_count}")
    if status.awaiting_approval and status.approval_request:
        print("Awaiting Plan approval: yes")
        print("Run the approve command to execute the complete Plan.")
    else:
        print("Awaiting Plan approval: no")
    if status.best_parameter_value is not None:
        print(f"Best parameter: {status.best_parameter_value:g}")
        print(f"Best metric: {status.best_metric_value:g}")
        print(f"Best absolute error: {status.best_absolute_error:g}")
    if status.error_message:
        print(f"Error: {status.error_message}")


def _status_code(status: str) -> int:
    return 1 if status == "failed" else 0
