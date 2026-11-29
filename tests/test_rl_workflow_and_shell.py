"""Tests for durable AgentCAE RL workflows, CLI/MCP RL operations, and shell RL commands."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from sphinxsim.agent import (
    AgentCAE,
    AgentTaskStore,
    CalibrationWorkflowStatus,
    DeterministicRLWorkflow,
    RLAgentService,
    RLWorkflowDefinition,
    StaticRLPlanner,
)
from sphinxsim.cli import main
from sphinxsim.operations import Operations
from sphinxsim.rl import build_rl_preset_spec


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BAFFLE_CASE = (
    PROJECT_ROOT
    / "project"
    / "simulation"
    / "2d_dambreak_baffle_rl"
    / "dambreak_baffle_rl.json"
)


def _make_rl_workflow_spec(config_path: Path, *, episodes: int = 4) -> dict:
    env_spec = build_rl_preset_spec("dambreak_baffle", config_path=config_path, execution_mode="episodic")
    return RLWorkflowDefinition(
        case_name="baffle_rl_case",
        body_name="WaterBody",
        env=env_spec,
        policy="cem",
        maximum_episodes=episodes,
        population_size=2,
        seed=11,
    ).model_dump(mode="json")


def test_durable_rl_service_approve_sqlite_resume_report_and_promote(
    tmp_path: Path,
    capsys,
) -> None:
    ws = tmp_path / "agent_rl_ws"
    store = AgentTaskStore(ws / "store")
    db_path = ws / "checkpoints.sqlite"

    spec_dict = _make_rl_workflow_spec(BAFFLE_CASE, episodes=4)

    def fast_sim(actions: dict[str, float], _step: int, _t: float) -> dict[str, float]:
        vy = actions["baffle_velocity_y"]
        return {
            "peak_wall_pressure": 15.0 + 80.0 * (vy - 0.12) ** 2,
            "water_front_x": 2.1 - 0.3 * vy,
        }

    # Start with approval gate enabled and pause after each episode to test SQLite resume
    svc1 = RLAgentService(
        store,
        db_path,
        StaticRLPlanner(spec_dict),
        command_adapter=None,
        project_root=PROJECT_ROOT,
        require_approval=True,
        interrupt_after=["execute_candidate"],
        step_simulator=fast_sim,
    )
    started = svc1.start("Train baffle control policy via Gymnasium RL.", workflow_id="rl_durable")
    assert started.workflow_kind == "rl"
    assert started.awaiting_approval is True
    assert started.approval_request["action"] == "approve_rl_plan"

    # Approve -> executes episode 1 then checkpoints
    after_ep1 = svc1.approve("rl_durable")
    assert after_ep1.iteration_count == 1
    assert after_ep1.status == CalibrationWorkflowStatus.RUNNING

    # Reopen from fresh service instance without interrupt_after -> finishes episodes 2..4
    svc2 = RLAgentService(
        store,
        db_path,
        StaticRLPlanner(spec_dict),
        command_adapter=None,
        project_root=PROJECT_ROOT,
        require_approval=True,
        step_simulator=fast_sim,
    )
    finished = svc2.resume("rl_durable")
    assert finished.status == CalibrationWorkflowStatus.CONVERGED
    assert finished.iteration_count == 4
    assert finished.best_metric_value is not None and finished.best_metric_value > -17.0

    # Verify AgentCAE.report() reads persisted RL workflow truth cleanly
    facade = AgentCAE(PROJECT_ROOT, ws)
    facade.runtime.save_settings(
        facade.runtime.create_service.__annotations__  # dummy check avoided below
        and __import__("sphinxsim.agent.runtime", fromlist=["AgentRuntimeSettings"]).AgentRuntimeSettings(
            workflow_id="rl_durable",
            workflow_kind="rl",
            workflow_spec=spec_dict,
        )
    )
    report = facade.report("rl_durable")
    assert report.workflow_kind == "rl"
    assert report.succeeded is True
    assert report.rl_summary is not None
    assert report.rl_summary["episodes_completed"] == 4
    assert report.best_result is not None

    # Verify CLI `sphinxsim agent start --kind rl --spec ...` pre-approval + status + cancel
    spec_file = tmp_path / "rl_workflow_spec.json"
    spec_file.write_text(json.dumps(spec_dict, indent=2), encoding="utf-8")
    cli_ws = tmp_path / "cli_rl_ws"
    assert main(
        [
            "agent",
            "--workspace",
            str(cli_ws),
            "start",
            "--kind",
            "rl",
            "--spec",
            str(spec_file),
            "--workflow-id",
            "cli_rl_01",
            "--json",
        ]
    ) == 0
    cli_started = json.loads(capsys.readouterr().out)
    assert cli_started["workflow_kind"] == "rl"
    assert cli_started["awaiting_approval"] is True

    assert main(["agent", "--workspace", str(cli_ws), "cancel", "cli_rl_01", "--json"]) == 0
    cli_cancelled = json.loads(capsys.readouterr().out)
    assert cli_cancelled["status"] == "cancelled"


def test_agent_cli_cross_drive_workspace_fallback(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    """Simulate Windows cross-drive project_root (D:) vs tmp_path workspace (C:)."""
    monkeypatch.setattr(
        "sphinxsim.agent.runtime.os.path.commonpath",
        lambda _paths: (_ for _ in ()).throw(ValueError("Paths don't have the same drive")),
    )
    spec_dict = _make_rl_workflow_spec(BAFFLE_CASE, episodes=2)
    spec_file = tmp_path / "cross_drive_spec.json"
    spec_file.write_text(json.dumps(spec_dict, indent=2), encoding="utf-8")
    cli_ws = tmp_path / "cross_drive_ws"

    assert (
        main(
            [
                "agent",
                "--workspace",
                str(cli_ws),
                "start",
                "--kind",
                "rl",
                "--spec",
                str(spec_file),
                "--workflow-id",
                "cross_drive_01",
                "--json",
            ]
        )
        == 0
    )
    started = json.loads(capsys.readouterr().out)
    assert started["workflow_kind"] == "rl"
    assert started["awaiting_approval"] is True

    from sphinxsim.agent.runtime import AgentRuntime

    rt = AgentRuntime(PROJECT_ROOT, cli_ws)
    svc = rt.create_service(rt.load_settings("cross_drive_01"), starting=False)
    assert svc.workflow.command_adapter.root == cli_ws.resolve()
    staged = svc.workflow.command_adapter.prepare_case(
        BAFFLE_CASE, cli_ws / "staged" / "baffle.json"
    )
    assert staged.is_file()

    assert main(["agent", "--workspace", str(cli_ws), "cancel", "cross_drive_01", "--json"]) == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["status"] == "cancelled"


def test_cli_rl_info_and_mcp_inspect_operations(tmp_path: Path, capsys) -> None:
    case_copy = tmp_path / "baffle.json"
    case_copy.write_text(BAFFLE_CASE.read_text(encoding="utf-8"), encoding="utf-8")
    env_spec = build_rl_preset_spec("dambreak_baffle", config_path=case_copy)
    spec_file = tmp_path / "env_spec.json"
    spec_file.write_text(env_spec.model_dump_json(indent=2), encoding="utf-8")

    assert main(["rl", "info", str(spec_file), "--root", str(tmp_path), "--json"]) == 0
    info_res = json.loads(capsys.readouterr().out)
    assert info_res["ok"] is True
    assert info_res["data"]["env_id"] == "dambreak_baffle_rl_v0"
    assert info_res["data"]["action_space"]["shape"] == [1]
    assert info_res["data"]["observation_space"]["shape"] == [2]

    ops = Operations(tmp_path)
    via_preset = ops.call("rl_env_inspect", {"preset": "dambreak_baffle", "config_file": "baffle.json"})
    assert via_preset["max_steps"] == 1


def test_shell_interactive_rl_commands_init_info_reset_step_rollout_close(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    monkeypatch.chdir(tmp_path)

    def fake_execute_episodic(self, case_path: Path, output_dir: Path) -> None:
        cfg = json.loads(case_path.read_text(encoding="utf-8"))
        vy = float(cfg["body_constraints"][0]["velocity"][1])
        pressure = 10.0 + 50.0 * (vy - 0.08) ** 2
        out = output_dir / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "FluidObserver_Pressure.dat").write_text(
            f"run_time Pressure_0\n0.0 1.0\n1.5 {pressure:.6f}\n",
            encoding="utf-8",
        )
        (out / "WaterBody_0001.vtp").write_text(
            """<VTKFile xmlns="urn:vtk"><PolyData>
            <FieldData><DataArray Name="TimeValue">1.5</DataArray></FieldData>
            <Piece Name="WaterBody" NumberOfPoints="2"><Points>
            <DataArray Name="Position" NumberOfComponents="3" format="ascii">0.0 0.0 0 2.1 0.5 0</DataArray>
            </Points></Piece></PolyData></VTKFile>""",
            encoding="utf-8",
        )

    monkeypatch.setattr("sphinxsim.rl.env.SPHinXsimEnv._execute_episodic_run", fake_execute_episodic)

    inputs = [
        "rl presets --json",
        "init project/2d_dambreak_baffle_rl local_baffle.json",
        "rl init --preset dambreak_baffle --json",
        "/rl info --json",
        "rl reset --seed 7 --json",
        "rl step 0.2 --json",
        "rl rollout --episodes 4 --policy cem --seed 3 --json",
        "rl close --json",
        "exit",
    ]
    with patch("builtins.input", side_effect=inputs):
        assert main(["shell", "--root", str(tmp_path)]) == 0

    lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip().startswith("{")
    ]
    assert len(lines) == 7
    assert any(p["name"] == "dambreak_baffle" for p in lines[0]["data"]["presets"])
    assert lines[1]["data"]["env_id"] == "dambreak_baffle_rl_v0"
    assert lines[2]["data"]["action_space"]["shape"] == [1]
    assert lines[3]["data"]["episode"] == 1
    assert lines[3]["data"]["info"]["step"] == 0
    assert lines[4]["data"]["truncated"] is True
    assert lines[5]["data"]["episodes_completed"] == 4
    assert lines[6]["data"]["closed"] is True
