"""Tests for generalized AgentCAE multi-parameter search, patches, and .dat extractors."""

from __future__ import annotations

import json
import math
from pathlib import Path
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from sphinxsim.agent import (
    AnalysisPlan,
    AgentCAEReport,
    AgentTaskStore,
    CalibrationObservation,
    CalibrationSpec,
    CalibrationWorkflowDefinition,
    CalibrationWorkflowStatus,
    CaseToolError,
    CaseWorkspace,
    CoordinateSearchPolicy,
    DeterministicCalibrationWorkflow,
    GridSweepPolicy,
    NelderMeadSearchPolicy,
    ObjectiveGoal,
    ObjectiveSpec,
    ParameterPatchTarget,
    ParameterSpec,
    SearchPolicyKind,
    TimeSeriesExtractorSpec,
    TimeSeriesOutputSpec,
    TimeSeriesReduction,
    build_calibration_graph,
)
from sphinxsim.cli import main
from sphinxsim.results import AnalysisError
from sphinxsim.services import CLICommandResult
from sphinxsim.visualization.agent_preview import WorkflowPreviewSource


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BAFFLE_CASE = (
    PROJECT_ROOT
    / "project"
    / "simulation"
    / "2d_dambreak_baffle_rl"
    / "dambreak_baffle_rl.json"
)


def _ok(name: str) -> CLICommandResult:
    return CLICommandResult(command=(name,), returncode=0, stdout="ok", stderr="", duration_seconds=0.01)


class QuadraticBaffleAdapter:
    """Synthetic solver writing observer .dat pressure as a 2D bowl in (vel_y, spacing)."""

    cwd = PROJECT_ROOT

    def __init__(self) -> None:
        self.run_calls = 0

    def generate(self, description, output_path, *, timeout=None) -> CLICommandResult:
        Path(output_path).write_text(BAFFLE_CASE.read_text(encoding="utf-8"), encoding="utf-8")
        return _ok("generate")

    def validate(self, config_path, *, timeout=None) -> CLICommandResult:
        json.loads(Path(config_path).read_text(encoding="utf-8"))
        return _ok("validate")

    def run(self, config_path, *, output_dir=None, timeout=None) -> CLICommandResult:
        self.run_calls += 1
        payload = json.loads(Path(config_path).read_text(encoding="utf-8"))
        vel_y = float(payload["body_constraints"][0]["velocity"][1])
        end_t = float(payload["solver_parameters"]["end_time"])
        # Non-monotonic quadratic bowl with minimum peak pressure 12.0 at vel_y=0.10, end_t=1.20
        peak_p = 12.0 + 400.0 * (vel_y - 0.10) ** 2 + 50.0 * (end_t - 1.20) ** 2
        out = Path(output_dir) / "output"
        out.mkdir(parents=True, exist_ok=True)
        (out / "FluidObserver_Pressure.dat").write_text(
            "run_time Pressure_0\n"
            f"0.0 1.5\n"
            f"{end_t * 0.5:.4f} {peak_p:.8f}\n"
            f"{end_t:.4f} {0.5 * peak_p:.8f}\n",
            encoding="utf-8",
        )
        return _ok("run")


def test_time_series_extractor_reductions_and_path_safety(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="basename"):
        TimeSeriesOutputSpec(output_name="bad", file_pattern="../secret.dat")

    out_dir = tmp_path / "run_01" / "output"
    out_dir.mkdir(parents=True)
    (out_dir / "FluidObserver_Pressure.dat").write_text(
        "run_time Pressure_0 Velocity_x\n"
        "0.0  2.0  -1.0\n"
        "0.5  10.0 -4.0\n"
        "1.0  6.0   2.0\n",
        encoding="utf-8",
    )

    spec = TimeSeriesExtractorSpec(
        extractor_id="wall_probe_stats",
        description="Summarize wall observer pressure and velocity.",
        body_name="FluidObserver",
        outputs=[
            TimeSeriesOutputSpec(output_name="p_init", file_pattern="*FluidObserver*", column="Pressure_0", reduction=TimeSeriesReduction.INITIAL),
            TimeSeriesOutputSpec(output_name="p_final", file_pattern="*FluidObserver*", column=1, reduction=TimeSeriesReduction.FINAL),
            TimeSeriesOutputSpec(output_name="p_max", file_pattern="*FluidObserver*", column="Pressure_0", reduction=TimeSeriesReduction.MAXIMUM),
            TimeSeriesOutputSpec(output_name="p_mean", file_pattern="*FluidObserver*", column="Pressure_0", reduction=TimeSeriesReduction.MEAN),
            TimeSeriesOutputSpec(output_name="v_abs_max", file_pattern="*FluidObserver*", column="Velocity_x", reduction=TimeSeriesReduction.ABS_MAXIMUM),
        ],
        unit="Pa",
    )
    plan = AnalysisPlan(kind="time_series", metric_name="p_max", time_series=spec)
    registry, invoke_spec = plan.registry_and_spec()
    res = registry.analyze(BAFFLE_CASE, tmp_path / "run_01", invoke_spec)

    assert res.values["p_init"] == pytest.approx(2.0)
    assert res.values["p_final"] == pytest.approx(6.0)
    assert res.values["p_max"] == pytest.approx(10.0)
    assert res.values["p_mean"] == pytest.approx(6.0)
    assert res.values["v_abs_max"] == pytest.approx(4.0)
    assert res.extractor_fingerprint == spec.fingerprint

    # Reject non-finite data
    (out_dir / "Bad_Energy.dat").write_text("time E\n0.0 NaN\n", encoding="utf-8")
    bad_plan = AnalysisPlan(
        kind="time_series",
        metric_name="e_end",
        time_series=TimeSeriesExtractorSpec(
            extractor_id="bad_energy",
            description="Check NaN rejection.",
            outputs=[TimeSeriesOutputSpec(output_name="e_end", file_pattern="Bad_Energy.dat")],
        ),
    )
    reg2, inv2 = bad_plan.registry_and_spec()
    with pytest.raises(AnalysisError, match="non-finite"):
        reg2.analyze(BAFFLE_CASE, tmp_path / "run_01", inv2)


def test_case_workspace_parameter_patches_scalar_array_vector_and_scale(tmp_path: Path) -> None:
    ws = CaseWorkspace(tmp_path, source_root=PROJECT_ROOT)
    working = ws.prepare_case(BAFFLE_CASE, tmp_path / "cases" / "baffle_copy.json")

    _, applied = ws.apply_parameter_patches(
        working,
        [
            {
                "name": "baffle_vy",
                "value": 0.25,
                "patch_target": {
                    "path": "body_constraints",
                    "match": {"body_name": "BaffleGate"},
                    "field_path": "velocity",
                    "index": 1,
                },
            },
            {
                "name": "end_time_ms",
                "value": 1800.0,
                "patch_target": {
                    "path": "solver_parameters.end_time",
                    "scale": 0.001,
                },
            },
        ],
    )
    assert applied["baffle_vy"] == pytest.approx(0.25)
    assert applied["end_time_ms"] == pytest.approx(1.8)
    patched = json.loads(working.read_text(encoding="utf-8"))
    assert patched["body_constraints"][0]["velocity"] == [0.0, 0.25]
    assert patched["solver_parameters"]["end_time"] == pytest.approx(1.8)

    with pytest.raises(CaseToolError, match="expected exactly one element"):
        ws.apply_parameter_patches(
            working,
            [{"name": "missing", "value": 1.0, "patch_target": {"path": "body_constraints", "match": {"body_name": "Ghost"}, "field_path": "velocity"}}],
        )


def test_non_monotonic_coordinate_nelder_mead_and_grid_sweep_policies() -> None:
    params = [
        ParameterSpec(
            name="x",
            lower_bound=-2.0,
            upper_bound=2.0,
            unit="m",
            grid_points=3,
            patch_target=ParameterPatchTarget(path="solver_parameters.end_time"),
        ),
        ParameterSpec(
            name="y",
            lower_bound=-2.0,
            upper_bound=2.0,
            unit="m",
            grid_points=3,
            patch_target=ParameterPatchTarget(path="solver_parameters.output_interval"),
        ),
    ]

    # 1. GridSweepPolicy evaluates all 3x3 = 9 points and picks minimum
    sweep_spec = CalibrationSpec(
        calibration_id="sweep_2d",
        parameters=params,
        objective=ObjectiveSpec(metric_name="loss", goal=ObjectiveGoal.MINIMIZE, unit="Pa"),
        search_policy=SearchPolicyKind.GRID_SWEEP,
        maximum_iterations=12,
    )
    sweep_policy = GridSweepPolicy()
    obs_list: list[CalibrationObservation] = []
    while True:
        dec = sweep_policy.propose_next(sweep_spec, obs_list)
        if dec.status.value != "next":
            break
        assert dec.candidate_values is not None
        x_v, y_v = dec.candidate_values["x"], dec.candidate_values["y"]
        metric = (x_v - 0.0) ** 2 + (y_v - 2.0) ** 2
        obs_list.append(CalibrationObservation(parameter_value=x_v, parameter_values=dec.candidate_values, metric_value=metric))
    assert len(obs_list) == 9
    assert dec.best_parameter_values == {"x": pytest.approx(0.0), "y": pytest.approx(2.0)}
    assert dec.best_metric_value == pytest.approx(0.0)

    # 2. CoordinateSearchPolicy maximizes a concave 2D peak without monotonicity
    coord_spec = CalibrationSpec(
        calibration_id="coord_2d",
        parameters=params,
        objective=ObjectiveSpec(metric_name="gain", goal=ObjectiveGoal.MAXIMIZE, unit="W"),
        search_policy=SearchPolicyKind.COORDINATE_SEARCH,
        maximum_iterations=25,
    )
    coord_policy = CoordinateSearchPolicy(step_tolerance_fraction=0.05)
    coord_obs: list[CalibrationObservation] = []
    while True:
        dec = coord_policy.propose_next(coord_spec, coord_obs)
        if dec.status.value != "next":
            break
        assert dec.candidate_values is not None
        x_v, y_v = dec.candidate_values["x"], dec.candidate_values["y"]
        gain = 10.0 - ((x_v - 0.5) ** 2 + (y_v + 0.5) ** 2)
        coord_obs.append(CalibrationObservation(parameter_value=x_v, parameter_values=dec.candidate_values, metric_value=gain))
    assert dec.best_metric_value is not None and dec.best_metric_value > 9.95

    # 3. NelderMeadSearchPolicy minimizes a 2D Rosenbrock/quadratic bowl statelesly
    nm_spec = CalibrationSpec(
        calibration_id="nm_2d",
        parameters=params,
        objective=ObjectiveSpec(metric_name="loss", goal=ObjectiveGoal.MINIMIZE, unit="Pa"),
        search_policy=SearchPolicyKind.NELDER_MEAD,
        maximum_iterations=30,
    )
    nm_policy = NelderMeadSearchPolicy(simplex_tolerance_fraction=0.02)
    nm_obs: list[CalibrationObservation] = []
    while True:
        dec = nm_policy.propose_next(nm_spec, nm_obs)
        if dec.status.value != "next":
            break
        assert dec.candidate_values is not None
        x_v, y_v = dec.candidate_values["x"], dec.candidate_values["y"]
        val = (x_v - 0.3) ** 2 + 2.0 * (y_v + 0.4) ** 2
        nm_obs.append(CalibrationObservation(parameter_value=x_v, parameter_values=dec.candidate_values, metric_value=val))
    assert dec.best_metric_value is not None and dec.best_metric_value < 0.05


def test_end_to_end_multi_parameter_optimization_workflow_report_preview_and_promote(
    tmp_path: Path,
    capsys,
) -> None:
    ws_root = tmp_path / "opt_ws"
    store = AgentTaskStore(ws_root / "store")
    definition = CalibrationWorkflowDefinition(
        workflow_kind="optimization",
        baseline_config_path=str(BAFFLE_CASE),
        case_name="baffle_opt",
        body_name="WaterBody",
        calibration=CalibrationSpec(
            calibration_id="minimize_wall_pressure",
            parameters=[
                ParameterSpec(
                    name="baffle_vy",
                    lower_bound=-0.10,
                    upper_bound=0.30,
                    unit="m/s",
                    patch_target=ParameterPatchTarget(
                        path="body_constraints",
                        match={"body_name": "BaffleGate"},
                        field_path="velocity",
                        index=1,
                    ),
                ),
                ParameterSpec(
                    name="end_time",
                    lower_bound=1.0,
                    upper_bound=1.4,
                    unit="s",
                    patch_target=ParameterPatchTarget(path="solver_parameters.end_time"),
                ),
            ],
            objective=ObjectiveSpec(
                tool_name="analyze_result",
                metric_name="peak_pressure",
                goal=ObjectiveGoal.MINIMIZE,
                unit="Pa",
            ),
            search_policy=SearchPolicyKind.COORDINATE_SEARCH,
            maximum_iterations=12,
        ),
        analysis_plan=AnalysisPlan(
            kind="time_series",
            metric_name="peak_pressure",
            time_series=TimeSeriesExtractorSpec(
                extractor_id="observer_peak_pressure",
                description="Read peak wall pressure from FluidObserver.",
                body_name="FluidObserver",
                outputs=[
                    TimeSeriesOutputSpec(
                        output_name="peak_pressure",
                        file_pattern="*FluidObserver*",
                        column="Pressure_0",
                        reduction=TimeSeriesReduction.MAXIMUM,
                    )
                ],
                unit="Pa",
            ),
        ),
    )

    class _StaticPlanner:
        def plan(self, _prompt: str) -> CalibrationWorkflowDefinition:
            return definition

    adapter = QuadraticBaffleAdapter()
    workflow = DeterministicCalibrationWorkflow(store, _StaticPlanner(), adapter)
    graph = build_calibration_graph(workflow, checkpointer=InMemorySaver())
    graph.invoke(
        {"user_prompt": "Minimize downstream wall impact pressure.", "workflow_id": "opt_2d"},
        {"configurable": {"thread_id": "opt_2d"}},
    )

    loaded = workflow.load("opt_2d")
    assert loaded.status in {CalibrationWorkflowStatus.CONVERGED, CalibrationWorkflowStatus.EXHAUSTED}
    assert loaded.final_decision is not None
    assert loaded.final_decision.best_metric_value == pytest.approx(12.0, abs=1e-4)
    assert loaded.final_decision.best_parameter_values == {
        "baffle_vy": pytest.approx(0.10),
        "end_time": pytest.approx(1.20),
    }

    report = AgentCAEReport.from_workflow(loaded)
    assert report.workflow_kind == "optimization"
    assert report.objective_goal == "minimize"
    assert report.best_result is not None
    assert report.best_result.parameter_values == {
        "baffle_vy": pytest.approx(0.10),
        "end_time": pytest.approx(1.20),
    }

    # Verify Preview observer resolves best multi-parameter candidate cleanly
    preview_src = WorkflowPreviewSource(ws_root, "opt_2d")
    preview_src.selection = "best"
    observed = preview_src.poll()
    assert observed is not None
    assert "baffle_vy=0.1" in observed.label

    # Verify `agent promote` promotes the minimum-loss candidate (not minimum abs(metric - 0))
    promoted_dest = tmp_path / "promoted_baffle.json"
    rc = main(
        [
            "agent",
            "--workspace",
            str(ws_root),
            "promote",
            "opt_2d",
            str(promoted_dest),
            "--json",
        ]
    )
    assert rc == 0
    promo_out = json.loads(capsys.readouterr().out)
    assert promo_out["metric_value"] == pytest.approx(12.0, abs=1e-4)
    promoted_cfg = json.loads(promoted_dest.read_text(encoding="utf-8"))
    assert promoted_cfg["body_constraints"][0]["velocity"][1] == pytest.approx(0.10)
    assert promoted_cfg["solver_parameters"]["end_time"] == pytest.approx(1.20)
