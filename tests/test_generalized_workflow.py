"""Tests for generalized parameter patches, .dat time-series extractors, search policies, and optimization/sweep workflows."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from uuid import uuid4

import pytest

from sphinxsim.agent import (
    AgentCAEReport,
    AgentTaskStore,
    AnalysisError,
    AnalysisPlan,
    CalibrationObservation,
    CalibrationSpec,
    CalibrationWorkflowDefinition,
    CalibrationWorkflowDriver,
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
    TimeSeriesExtractorCompiler,
    TimeSeriesExtractorSpec,
    TimeSeriesOutputSpec,
    TimeSeriesReduction,
)
from sphinxsim.agent_cli import cmd_agent_promote
from sphinxsim.services import CLICommandResult
from sphinxsim.visualization.agent_preview import WorkflowPreviewSource


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SLOSHING_CONFIG = PROJECT_ROOT / "project" / "simulation" / "2d_sloshing_suppression" / "config.json"
COLUMN_COLLAPSE_CONFIG = (
    PROJECT_ROOT
    / "tests"
    / "test_simulation"
    / "test_2d_simulation"
    / "cases"
    / "column_collapse"
    / "config.json"
)


def test_time_series_extractor_reductions_and_safety(tmp_path: Path) -> None:
    out_dir = tmp_path / "run_01" / "output"
    out_dir.mkdir(parents=True)
    dat_file = out_dir / "WaterBody_TotalMechanicalEnergy.dat"
    dat_file.write_text(
        "run_time TotalMechanicalEnergy\n"
        "0.0 10.0\n"
        "0.5 -30.0\n"
        "1.0 20.0\n",
        encoding="utf-8",
    )

    spec = TimeSeriesExtractorSpec(
        extractor_id="energy_stats",
        description="Summarize mechanical energy time series.",
        body_name="WaterBody",
        unit="J",
        outputs=[
            TimeSeriesOutputSpec(
                output_name="initial_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column="TotalMechanicalEnergy",
                reduction=TimeSeriesReduction.INITIAL,
            ),
            TimeSeriesOutputSpec(
                output_name="peak_abs",
                file_pattern="*TotalMechanicalEnergy.dat",
                column="TotalMechanicalEnergy",
                reduction=TimeSeriesReduction.ABS_MAXIMUM,
            ),
            TimeSeriesOutputSpec(
                output_name="final_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column="TotalMechanicalEnergy",
                reduction=TimeSeriesReduction.FINAL,
            ),
            TimeSeriesOutputSpec(
                output_name="max_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column=1,
                reduction=TimeSeriesReduction.MAXIMUM,
            ),
            TimeSeriesOutputSpec(
                output_name="min_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column=1,
                reduction=TimeSeriesReduction.MINIMUM,
            ),
            TimeSeriesOutputSpec(
                output_name="mean_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column=1,
                reduction=TimeSeriesReduction.MEAN,
            ),
            TimeSeriesOutputSpec(
                output_name="l2_val",
                file_pattern="*TotalMechanicalEnergy.dat",
                column=1,
                reduction=TimeSeriesReduction.L2,
            ),
        ],
    )
    plan = AnalysisPlan(kind="time_series", metric_name="peak_abs", time_series=spec)
    registry, invocation = plan.registry_and_spec()
    result = registry.analyze(tmp_path / "config.json", tmp_path / "run_01", invocation)

    assert result.row_count == 3
    assert result.values["initial_val"] == pytest.approx(10.0)
    assert result.values["peak_abs"] == pytest.approx(30.0)
    assert result.values["final_val"] == pytest.approx(20.0)
    assert result.values["max_val"] == pytest.approx(20.0)
    assert result.values["min_val"] == pytest.approx(-30.0)
    assert result.values["mean_val"] == pytest.approx(0.0)
    assert result.values["l2_val"] == pytest.approx(math.sqrt((100.0 + 900.0 + 400.0) / 3.0))

    # Reject path traversal in file_pattern
    with pytest.raises(ValueError, match="basename"):
        TimeSeriesOutputSpec(
            output_name="bad",
            file_pattern="../secret.dat",
            column=1,
            reduction=TimeSeriesReduction.MAXIMUM,
        )

    # Reject non-finite values in .dat output
    bad_dir = tmp_path / "bad_run" / "output"
    bad_dir.mkdir(parents=True)
    (bad_dir / "WaterBody_TotalMechanicalEnergy.dat").write_text(
        "run_time TotalMechanicalEnergy\n0.0 1.0\n0.5 nan\n",
        encoding="utf-8",
    )
    with pytest.raises(AnalysisError):
        registry.analyze(tmp_path / "config.json", tmp_path / "bad_run", invocation)


def test_case_workspace_apply_parameter_patches_units_and_selectors(tmp_path: Path) -> None:
    ws = CaseWorkspace(tmp_path)
    staged = ws.prepare_case(COLUMN_COLLAPSE_CONFIG, tmp_path / "case" / "config.json")
    raw_before = json.loads(staged.read_text(encoding="utf-8"))
    body_name = raw_before["continuum_bodies"][0]["name"]

    ws.apply_parameter_patches(
        staged,
        [
            {
                "name": "friction_deg",
                "value": 30.0,
                "patch_target": {
                    "path": "continuum_bodies",
                    "match": {"name": body_name},
                    "field_path": "material.friction_angle",
                    "scale": math.pi / 180.0,
                },
            },
            {
                "name": "spacing_mm",
                "value": 25.0,
                "patch_target": {
                    "path": "geometries.global_resolution.particle_spacing",
                    "scale": 0.001,
                },
            },
        ],
    )
    updated = json.loads(staged.read_text(encoding="utf-8"))
    soil = next(b for b in updated["continuum_bodies"] if b["name"] == body_name)
    assert soil["material"]["friction_angle"] == pytest.approx(math.radians(30.0))
    assert updated["geometries"]["global_resolution"]["particle_spacing"] == pytest.approx(0.025)

    with pytest.raises(CaseToolError):
        ws.apply_parameter_patches(
            staged,
            [
                {
                    "name": "missing_body",
                    "value": 0.5,
                    "patch_target": {
                        "path": "continuum_bodies",
                        "match": {"name": "MissingBody"},
                        "field_path": "material.friction_angle",
                    },
                }
            ],
        )


def test_grid_coordinate_and_nelder_mead_search_policies() -> None:
    p1 = ParameterSpec(
        name="baffle_x",
        tool_name="apply_parameter_patch",
        input_field="value",
        lower_bound=0.4,
        upper_bound=0.8,
        unit="m",
        grid_points=3,
        patch_target=ParameterPatchTarget(
            path="geometries.primitives",
            match={"name": "BaffleBox"},
            field_path="transform.translation",
            index=0,
        ),
    )
    p2 = ParameterSpec(
        name="baffle_h",
        tool_name="apply_parameter_patch",
        input_field="value",
        lower_bound=0.08,
        upper_bound=0.16,
        unit="m",
        grid_points=2,
        patch_target=ParameterPatchTarget(
            path="geometries.primitives",
            match={"name": "BaffleBox"},
            field_path="half_size",
            index=1,
        ),
    )

    sweep_spec = CalibrationSpec(
        calibration_id="sweep_2d",
        parameters=[p1, p2],
        objective=ObjectiveSpec(
            tool_name="analyze_result",
            metric_name="peak_pressure",
            goal=ObjectiveGoal.MINIMIZE,
            unit="Pa",
        ),
        search_policy=SearchPolicyKind.GRID_SWEEP,
        maximum_iterations=6,
    )
    grid = GridSweepPolicy()
    obs_list: list[CalibrationObservation] = []
    seen_points: list[dict[str, float]] = []
    for _ in range(6):
        dec = grid.propose_next(sweep_spec, obs_list)
        assert dec.status.value == "next"
        assert dec.candidate_values is not None
        cand = dec.candidate_values
        seen_points.append(cand)
        metric = (cand["baffle_x"] - 0.6) ** 2 + (cand["baffle_h"] - 0.16) ** 2
        obs_list.append(
            CalibrationObservation(
                parameter_value=cand["baffle_x"],
                parameter_values=cand,
                metric_value=metric,
            )
        )
    terminal = grid.propose_next(sweep_spec, obs_list)
    assert terminal.status.value in {"exhausted", "converged"}
    assert len(seen_points) == 6
    assert terminal.best_parameter_values == {"baffle_x": pytest.approx(0.6), "baffle_h": pytest.approx(0.16)}

    # Coordinate search maximization on 1D quadratic
    coord_spec = CalibrationSpec(
        calibration_id="coord_1d",
        parameters=[p1],
        objective=ObjectiveSpec(
            tool_name="analyze_result",
            metric_name="damping_score",
            goal=ObjectiveGoal.MAXIMIZE,
            target_value=0.99,
            unit="1",
        ),
        search_policy=SearchPolicyKind.COORDINATE_SEARCH,
        maximum_iterations=10,
    )
    coord = CoordinateSearchPolicy()
    coord_obs: list[CalibrationObservation] = []
    for _ in range(10):
        dec = coord.propose_next(coord_spec, coord_obs)
        if dec.status.value != "next":
            break
        assert dec.candidate_values is not None
        x = dec.candidate_values["baffle_x"]
        val = 1.0 - 4.0 * (x - 0.65) ** 2
        coord_obs.append(
            CalibrationObservation(
                parameter_value=x,
                parameter_values={"baffle_x": x},
                metric_value=val,
            )
        )
    final_coord = coord.propose_next(coord_spec, coord_obs)
    assert final_coord.best_metric_value is not None and final_coord.best_metric_value >= 0.98

    # Nelder-Mead minimization on 2D bowl
    nm_spec = CalibrationSpec(
        calibration_id="nm_2d",
        parameters=[p1, p2],
        objective=ObjectiveSpec(
            tool_name="analyze_result",
            metric_name="peak_pressure",
            goal=ObjectiveGoal.MINIMIZE,
            target_value=1e-3,
            unit="Pa",
        ),
        search_policy=SearchPolicyKind.NELDER_MEAD,
        maximum_iterations=18,
    )
    nm = NelderMeadSearchPolicy()
    nm_obs: list[CalibrationObservation] = []
    for _ in range(18):
        dec = nm.propose_next(nm_spec, nm_obs)
        if dec.status.value != "next":
            break
        assert dec.candidate_values is not None
        bx = dec.candidate_values["baffle_x"]
        bh = dec.candidate_values["baffle_h"]
        loss = (bx - 0.55) ** 2 + (bh - 0.13) ** 2
        nm_obs.append(
            CalibrationObservation(
                parameter_value=bx,
                parameter_values=dec.candidate_values,
                metric_value=loss,
            )
        )
    final_nm = nm.propose_next(nm_spec, nm_obs)
    assert final_nm.best_objective_loss is not None
    assert final_nm.best_objective_loss < 5e-3


class _SyntheticSloshingAdapter:
    """Deterministic adapter writing synthetic .dat pressure logs based on baffle geometry."""

    def __init__(self, ws_root: Path) -> None:
        self.cwd = PROJECT_ROOT
        self._ws = CaseWorkspace(ws_root, source_root=PROJECT_ROOT)

    def prepare_case(self, source_path: Path, target_path: Path) -> None:
        self._ws.prepare_case(source_path, target_path)

    def apply_parameter_patches(self, config_path: Path, patches: list[dict]) -> None:
        self._ws.apply_parameter_patches(config_path, patches)

    def validate(self, config_path: Path, *, timeout=None) -> CLICommandResult:
        del config_path, timeout
        return CLICommandResult(("validate",), 0, "valid", "", 0.01)

    def run(self, config_path: Path, *, output_dir: Path | None = None, timeout=None) -> CLICommandResult:
        del timeout
        assert output_dir is not None
        payload = json.loads(Path(config_path).read_text(encoding="utf-8"))
        primitives = {p["name"]: p for p in payload["geometries"]["primitives"]}
        baffle = primitives["BaffleBox"]
        bx = float(baffle["transform"]["translation"][0])
        bh = float(baffle["half_size"][1])
        peak = 1200.0 + 8000.0 * (bx - 0.58) ** 2 + 12000.0 * (bh - 0.14) ** 2

        out_sub = Path(output_dir) / "output"
        out_sub.mkdir(parents=True, exist_ok=True)
        (out_sub / "WallPressureObserver_Pressure.dat").write_text(
            f"run_time Pressure_0\n0.0 100.0\n0.5 {peak:.6f}\n1.0 {0.5 * peak:.6f}\n",
            encoding="utf-8",
        )
        return CLICommandResult(("run",), 0, "ok", "", 0.02)


class _StaticDefPlanner:
    def __init__(self, definition: CalibrationWorkflowDefinition) -> None:
        self._definition = definition

    def plan(self, user_prompt: str) -> CalibrationWorkflowDefinition:
        del user_prompt
        return self._definition.model_copy(deep=True)


def test_multi_parameter_optimization_driver_preview_and_promote(tmp_path: Path) -> None:
    workspace = tmp_path / f"opt_ws_{uuid4().hex[:8]}"
    store = AgentTaskStore(workspace / "store")

    definition = CalibrationWorkflowDefinition(
        workflow_kind="optimization",
        case_name="sloshing_baffle_opt",
        generation_description="Optimize 2D sloshing baffle placement and height.",
        baseline_config_path=str(SLOSHING_CONFIG),
        body_name="WaterBody",
        analysis_plan=AnalysisPlan(
            kind="time_series",
            metric_name="peak_wall_pressure",
            time_series=TimeSeriesExtractorSpec(
                extractor_id="wall_pressure_peak",
                description="Peak right-wall pressure.",
                body_name="WaterBody",
                unit="Pa",
                outputs=[
                    TimeSeriesOutputSpec(
                        output_name="peak_wall_pressure",
                        file_pattern="*WallPressureObserver*.dat",
                        column=1,
                        reduction=TimeSeriesReduction.MAXIMUM,
                    )
                ],
            ),
        ),
        calibration=CalibrationSpec(
            calibration_id="slosh_opt_01",
            parameters=[
                ParameterSpec(
                    name="baffle_x",
                    tool_name="apply_parameter_patch",
                    input_field="value",
                    lower_bound=0.48,
                    upper_bound=0.68,
                    unit="m",
                    patch_target=ParameterPatchTarget(
                        path="geometries.primitives",
                        match={"name": "BaffleBox"},
                        field_path="transform.translation",
                        index=0,
                    ),
                ),
                ParameterSpec(
                    name="baffle_half_h",
                    tool_name="apply_parameter_patch",
                    input_field="value",
                    lower_bound=0.08,
                    upper_bound=0.18,
                    unit="m",
                    patch_target=ParameterPatchTarget(
                        path="geometries.primitives",
                        match={"name": "BaffleBox"},
                        field_path="half_size",
                        index=1,
                    ),
                ),
            ],
            objective=ObjectiveSpec(
                tool_name="analyze_result",
                metric_name="peak_wall_pressure",
                goal=ObjectiveGoal.MINIMIZE,
                target_value=1205.0,
                unit="Pa",
            ),
            search_policy=SearchPolicyKind.NELDER_MEAD,
            maximum_iterations=8,
        ),
    )

    driver = CalibrationWorkflowDriver(
        store,
        _StaticDefPlanner(definition),
        _SyntheticSloshingAdapter(workspace / "store"),
        workflow_kind="optimization",
    )
    assert isinstance(driver.workflow, DeterministicCalibrationWorkflow)

    state = driver.draft_plan("Minimize peak wall pressure.", workflow_id="opt_01")
    approval_req = driver.build_approval_request(state)
    assert approval_req["workflow_kind"] == "optimization"
    assert approval_req["objective_goal"] == "minimize"
    assert len(approval_req["parameters"]) == 2

    state = driver.approve_plan(state)
    state = driver.prepare_case(state)
    state = driver.preview_case(state)

    while state.status == CalibrationWorkflowStatus.RUNNING:
        unit_decision = driver.propose_next_unit(state)
        if unit_decision.status.value != "next":
            break
        state = driver.execute_unit(state, unit_decision)

    assert state.status in {CalibrationWorkflowStatus.CONVERGED, CalibrationWorkflowStatus.EXHAUSTED}
    assert len(state.iterations) >= 3
    report = AgentCAEReport.from_workflow(state)
    assert report.workflow_kind == "optimization"
    assert report.objective_goal == "minimize"
    assert report.best_result is not None
    assert report.best_result.parameter_values is not None
    assert set(report.best_result.parameter_values) == {"baffle_x", "baffle_half_h"}

    # Verify WorkflowPreviewSource selects lowest objective_loss and formats multi-param label
    preview_src = WorkflowPreviewSource(workspace, "opt_01")
    preview_src.selection = "best"
    observed = preview_src.poll()
    assert observed is not None
    assert "baffle_x=" in observed.label and "baffle_half_h=" in observed.label

    # Verify cmd_agent_promote promotes the candidate with lowest objective_loss
    promoted_cfg = tmp_path / "promoted_sloshing.json"
    rc = cmd_agent_promote(
        argparse.Namespace(
            workspace=str(workspace),
            workflow_id="opt_01",
            config_path=str(promoted_cfg),
            candidate="best",
            dry_run=False,
            json=True,
        )
    )
    assert rc == 0
    assert promoted_cfg.is_file()
    best_iter = min(state.iterations, key=lambda it: it.objective_loss or float("inf"))
    promoted_payload = json.loads(promoted_cfg.read_text(encoding="utf-8"))
    baffle_prim = next(
        p for p in promoted_payload["geometries"]["primitives"] if p["name"] == "BaffleBox"
    )
    assert baffle_prim["transform"]["translation"][0] == pytest.approx(
        best_iter.parameter_values["baffle_x"]
    )
    assert baffle_prim["half_size"][1] == pytest.approx(
        best_iter.parameter_values["baffle_half_h"]
    )
