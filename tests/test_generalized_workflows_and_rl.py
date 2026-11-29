"""Tests for the generalized AgentCAE workflow registry, router, and durable RL workflow."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from sphinxsim.agent import (
    AgentCAE,
    AgentCAEAgentService,
    AgentTaskStore,
    MockSloshingRLPlanner,
    ReplanAction,
    RLWorkflowDriver,
    WorkflowStatus,
    build_builtin_tool_registry,
    build_capability_registry,
    build_default_workflow_registry,
    resolve_workflow_kind,
)
from sphinxsim.services import CLICommandResult
from sphinxsim.ui.chatbot.controller import AgentChatSession
from sphinxsim.visualization.agent_preview import WorkflowPreviewSource


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _LocalValidateAdapter:
    cwd = PROJECT_ROOT

    def __init__(self, control_dir: Path | None = None) -> None:
        self.control_dir = control_dir

    def validate(self, config_path, *, timeout=None) -> CLICommandResult:
        del config_path, timeout
        return CLICommandResult(
            command=("validate",),
            returncode=0,
            stdout="ok",
            stderr="",
            duration_seconds=0.01,
        )


def test_workflow_registry_and_capability_discovery() -> None:
    wf_reg = build_default_workflow_registry()
    assert set(wf_reg.kinds()) == {"calibration", "optimization", "sweep", "rl"}

    caps = build_capability_registry(build_builtin_tool_registry())
    assert set(caps.workflows) == {"calibration", "optimization", "sweep", "rl"}
    assert "cem" in caps.workflows["rl"]["details"]["algorithms"]
    assert "SPHinXsim/SloshingSuppression2D-v0" in caps.workflows["rl"]["details"]["gymnasium_env_ids"]


def test_workflow_intent_router_resolves_auto_explicit_and_conflicts() -> None:
    reg = build_default_workflow_registry()
    assert (
        resolve_workflow_kind(
            "Calibrate a 2D column-collapse runout extension to 0.2 m.",
            registry=reg,
        )
        == "calibration"
    )
    assert (
        resolve_workflow_kind(
            "Minimize peak right-wall pressure using Nelder-Mead.",
            registry=reg,
        )
        == "optimization"
    )
    assert (
        resolve_workflow_kind(
            "Run a Cartesian parameter sweep across baffle geometry.",
            registry=reg,
        )
        == "sweep"
    )
    assert (
        resolve_workflow_kind(
            "Train a Gymnasium reinforcement learning policy for active baffle sloshing suppression.",
            registry=reg,
        )
        == "rl"
    )
    assert (
        resolve_workflow_kind(
            "Optimize the case.",
            requested_kind="rl",
            registry=reg,
        )
        == "rl"
    )
    with pytest.raises(ValueError, match="conflicts"):
        resolve_workflow_kind(
            "Run workflow.",
            requested_kind="calibration",
            spec_payload={"workflow_kind": "rl"},
            registry=reg,
        )


def test_durable_rl_service_supports_approval_chunk_interrupt_and_sqlite_resume(
    build_temp_path: Path,
) -> None:
    pytest.importorskip("gymnasium")
    pytest.importorskip("langgraph")
    root = build_temp_path / f"rl_service_{uuid4().hex}"
    store = AgentTaskStore(root / "store")
    db_path = root / "checkpoints.sqlite"
    control_dir = root / "execution" / "rl_demo"
    adapter = _LocalValidateAdapter(control_dir=control_dir)
    planner = MockSloshingRLPlanner(
        algorithm="cem",
        total_episodes=12,
        episodes_per_chunk=6,
        backend_mode="mock",
    )

    first_driver = RLWorkflowDriver(store, planner, adapter)
    first_service = AgentCAEAgentService(
        store,
        db_path,
        driver=first_driver,
        require_approval=True,
        interrupt_after=["execute_unit"],
    )

    started = first_service.start(
        "Train a Gymnasium RL policy to suppress sloshing.",
        workflow_id="rl_demo",
    )
    assert started.workflow_kind == "rl"
    assert started.awaiting_approval is True
    assert started.approval_request["action"] == "approve_rl_plan"
    assert started.rl_summary is not None
    assert started.rl_summary.total_episodes == 12

    # Approve executes chunk 1 (6 episodes) and pauses due to interrupt_after=["execute_unit"]
    chunk1 = first_service.approve("rl_demo")
    assert chunk1.status == WorkflowStatus.RUNNING
    assert chunk1.iteration_count == 1
    assert chunk1.episodes_completed == 6
    assert chunk1.baseline_return is not None
    assert chunk1.best_eval_return is not None

    # Reopen in a brand-new service instance without interrupt_after and resume to completion
    reopened_service = AgentCAEAgentService(
        store,
        db_path,
        driver=RLWorkflowDriver(store, planner, adapter),
        require_approval=True,
    )
    completed = reopened_service.resume("rl_demo")
    assert completed.status == WorkflowStatus.COMPLETED
    assert completed.iteration_count == 2
    assert completed.episodes_completed == 12
    assert completed.best_eval_return > completed.baseline_return

    # Preview source & Chatbot formatting compatibility
    source = WorkflowPreviewSource(root, "rl_demo")
    live_obs = source.poll()
    assert live_obs is not None and live_obs.output_dir.is_dir()
    source.selection = "best"
    best_obs = source.poll()
    assert best_obs is not None and "Best policy" in best_obs.label
    source.selection = "candidate:1"
    epoch1_obs = source.poll()
    assert epoch1_obs is not None and "Epoch 1" in epoch1_obs.label

    formatted = AgentChatSession.format_status(started, include_plan=True)
    assert "AgentCAE RL Workflow" in formatted
    assert "baffle_vx" in formatted


def test_facade_rl_start_report_and_live_results(
    build_temp_path: Path,
    monkeypatch,
) -> None:
    pytest.importorskip("gymnasium")
    pytest.importorskip("langgraph")
    monkeypatch.setenv("SPHINXSIM_LLM_PROVIDER", "mock")
    monkeypatch.delenv("SPHINXSIM_RUN_REAL_RL", raising=False)
    workspace = build_temp_path / f"facade_rl_{uuid4().hex}"
    agent = AgentCAE(PROJECT_ROOT, workspace)

    status = agent.start(
        "Use Gymnasium reinforcement learning to damp 2D sloshing.",
        workflow_id="facade_rl_01",
        require_approval=False,
    )
    assert status.workflow_kind == "rl"
    assert status.status.value == "completed"
    assert status.episodes_completed == 12

    report = agent.report("facade_rl_01")
    assert report.workflow_kind == "rl"
    assert report.succeeded is True
    assert len(report.rl_iterations) == 3
    assert report.best_policy_dir is not None
    assert (Path(report.best_policy_dir) / "policy_manifest.json").is_file()

    frames = agent.live_results("facade_rl_01")
    assert frames and frames[0]["body_name"] == "WaterBody"


def test_rl_driver_replan_stops_when_prepare_or_preview_fails(
    build_temp_path: Path,
) -> None:
    root = build_temp_path / f"rl_replan_{uuid4().hex}"
    store = AgentTaskStore(root / "store")
    driver = RLWorkflowDriver(store, MockSloshingRLPlanner(backend_mode="mock"), _LocalValidateAdapter())
    state = driver.draft_plan("Train RL policy.", workflow_id="rl_replan_01")
    state = driver.fail(state, "prepare_case failed")

    # Failure in prepare_case or preview_case (without a decision dict) must STOP, not RETRY_CANDIDATE
    state_after, decision_dict, route, count = driver.replan_unit(
        state,
        {"failed_node": "prepare_case"},
        0,
    )
    assert route == ReplanAction.STOP.value
    assert decision_dict["action"] == ReplanAction.STOP.value
    assert count == 0
    assert state_after.status == WorkflowStatus.FAILED

    # Transient failure in execute_candidate WITH a valid decision dict may retry once
    state2 = driver.draft_plan("Train RL policy.", workflow_id="rl_replan_02")
    state2 = driver.fail(state2, "transient chunk error")
    state2_after, decision2, route2, count2 = driver.replan_unit(
        state2,
        {"failed_node": "execute_candidate", "decision": {"status": "next", "unit_index": 1}},
        0,
    )
    assert route2 == ReplanAction.RETRY_CANDIDATE.value
    assert decision2["action"] == ReplanAction.RETRY_CANDIDATE.value
    assert count2 == 1
    assert state2_after.status == WorkflowStatus.RUNNING
