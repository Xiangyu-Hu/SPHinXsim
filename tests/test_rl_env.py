"""Tests for SPHinXsimEnv Gymnasium compliance, episodic/step_by modes, and CEM."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from sphinxsim.agent.calibration import ParameterPatchTarget
from sphinxsim.agent.time_series_extractors import TimeSeriesReduction
from sphinxsim.cli import main
from sphinxsim.rl import (
    ActionChannelSpec,
    HAS_GYMNASIUM,
    ObservationChannelSpec,
    RLEnvSpec,
    RewardTermKind,
    RewardTermSpec,
    SPHinXsimEnv,
    TerminationRuleSpec,
    build_rl_preset_spec,
    run_rollout,
)
from sphinxsim.services import CLICommandResult


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BAFFLE_CASE = (
    PROJECT_ROOT
    / "project"
    / "simulation"
    / "2d_dambreak_baffle_rl"
    / "dambreak_baffle_rl.json"
)


def _make_synthetic_spec() -> RLEnvSpec:
    return RLEnvSpec(
        env_id="synthetic_gate_v0",
        description="Multi-step synthetic gate control test environment.",
        execution_mode="episodic",
        control_dt=0.2,
        max_steps=4,
        actions=[
            ActionChannelSpec(
                name="gate_vel",
                lower_bound=-1.0,
                upper_bound=1.0,
                unit="m/s",
                mode="custom",
            )
        ],
        observations=[
            ObservationChannelSpec(
                name="water_level",
                source="vtp_position",
                body_name="WaterBody",
                lower_bound=-10.0,
                upper_bound=10.0,
                initial_value=1.0,
                unit="m",
            ),
            ObservationChannelSpec(
                name="sim_t",
                source="simulation_time",
                lower_bound=0.0,
                upper_bound=10.0,
                initial_value=0.0,
                unit="s",
            ),
            ObservationChannelSpec(
                name="prev_u",
                source="previous_action",
                action_index=0,
                lower_bound=-1.0,
                upper_bound=1.0,
                initial_value=0.0,
            ),
        ],
        reward_terms=[
            RewardTermSpec(
                name="level_target",
                kind=RewardTermKind.TARGET_L2,
                observation_name="water_level",
                target_value=0.5,
                weight=2.0,
            ),
            RewardTermSpec(
                name="effort",
                kind=RewardTermKind.ACTION_L2_PENALTY,
                weight=0.05,
            ),
        ],
        termination_rules=[
            TerminationRuleSpec(
                observation_name="water_level",
                min_allowed=-5.0,
                max_allowed=5.0,
                terminal_penalty=-10.0,
            )
        ],
    )


def test_benchmark_template_validates_and_registers_in_templates(tmp_path: Path, capsys) -> None:
    dest = tmp_path / "baffle_copy.json"
    assert main(["init", "project/2d_dambreak_baffle_rl", str(dest), "--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["data"]["dimension"] == 2
    assert dest.is_file()


@pytest.mark.skipif(not HAS_GYMNASIUM, reason="gymnasium extra is not installed")
def test_gymnasium_check_env_and_make_registration(tmp_path: Path) -> None:
    import gymnasium as gym
    from gymnasium.utils.env_checker import check_env

    state = {"level": 1.0}

    def sim_fn(actions: dict[str, float], step_idx: int, _t: float) -> dict[str, float]:
        if step_idx == 1:
            state["level"] = 1.0
        state["level"] = float(0.8 * state["level"] + 0.3 * actions["gate_vel"])
        return {"water_level": state["level"]}

    env = gym.make(
        "SPHinXsim-v0",
        disable_env_checker=True,
        spec=_make_synthetic_spec(),
        project_root=PROJECT_ROOT,
        workspace=tmp_path / "gym_check",
        step_simulator=sim_fn,
    )
    try:
        check_env(env.unwrapped, skip_render_check=True)
    finally:
        env.close()


def test_episodic_mode_patches_config_and_reads_vtp_and_dat(tmp_path: Path) -> None:
    class MockEpisodicAdapter:
        cwd = PROJECT_ROOT

        def run(self, config_path: str, *, output_dir: str | None = None, timeout=None) -> CLICommandResult:
            cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
            vy = float(cfg["body_constraints"][0]["velocity"][1])
            pressure = 20.0 + 100.0 * (vy - 0.15) ** 2
            front_x = 2.2 - 0.4 * vy
            out = Path(output_dir) / "output"
            out.mkdir(parents=True, exist_ok=True)
            (out / "FluidObserver_Pressure.dat").write_text(
                f"run_time Pressure_0\n0.0 0.0\n1.5 {pressure:.6f}\n",
                encoding="utf-8",
            )
            (out / "WaterBody_0001.vtp").write_text(
                f"""<VTKFile xmlns="urn:vtk"><PolyData>
                <FieldData><DataArray Name="TimeValue">1.5</DataArray></FieldData>
                <Piece Name="WaterBody" NumberOfPoints="2"><Points>
                <DataArray Name="Position" NumberOfComponents="3" format="ascii">0.1 0.1 0 {front_x:.6f} 0.4 0</DataArray>
                </Points></Piece></PolyData></VTKFile>""",
                encoding="utf-8",
            )
            return CLICommandResult(command=("run",), returncode=0, stdout="ok", stderr="", duration_seconds=0.01)

    spec = build_rl_preset_spec("dambreak_baffle", config_path=BAFFLE_CASE, execution_mode="episodic")
    env = SPHinXsimEnv(
        spec,
        project_root=PROJECT_ROOT,
        workspace=tmp_path / "episodic_ws",
        command_adapter=MockEpisodicAdapter(),
    )
    try:
        summary = run_rollout(env, episodes=8, policy="cem", seed=42, population_size=4)
        assert summary.episodes_completed == 8
        # Optimal baffle_velocity_y is near 0.15 -> peak_wall_pressure near 20 -> return near -20
        assert summary.best_return > -22.0
        assert abs(summary.best_physical_actions["baffle_velocity_y"] - 0.15) < 0.12
        assert summary.best_case_path is not None and Path(summary.best_case_path).is_file()
    finally:
        env.close()


def test_step_by_mode_online_simbody_actuation_and_state_observation(
    tmp_path: Path,
    monkeypatch,
) -> None:
    class FakeLiveSPHSimulation:
        def __init__(self, config_path: str) -> None:
            self.config_path = Path(config_path)
            self.output_root = Path(config_path).parent
            self.time = 0.0
            self.gate_y = 0.05
            self.gate_vy = 0.0
            self.applied_force_y = 0.0

        def resetOutputRoot(self, output_root: str, keep_existing: bool = False) -> None:
            self.output_root = Path(output_root)

        def buildGeometries(self) -> None:
            pass

        def generateParticles(self) -> None:
            pass

        def buildSimulation(self) -> None:
            pass

        def initializeSimulation(self) -> None:
            self._write_outputs(pressure=30.0)

        def getPhysicalTime(self) -> float:
            return self.time

        def setSimbodyForce(self, body_name: str, force: list[float], torque: list[float]) -> None:
            assert body_name == "BaffleGate"
            self.applied_force_y = float(force[1])

        def getSimbodyState(self, body_name: str) -> dict[str, float]:
            assert body_name == "BaffleGate"
            return {
                "position_x": 1.5,
                "position_y": self.gate_y,
                "position_z": 0.0,
                "velocity_x": 0.0,
                "velocity_y": self.gate_vy,
                "velocity_z": 0.0,
                "angular_velocity_z": 0.0,
            }

        def stepBy(self, interval: float) -> None:
            self.time += float(interval)
            self.gate_vy = 0.5 * self.gate_vy + 0.1 * self.applied_force_y
            self.gate_y += self.gate_vy * float(interval)
            pressure = 10.0 + 50.0 * (self.gate_y - 0.20) ** 2
            self._write_outputs(pressure=pressure)

        def _write_outputs(self, *, pressure: float) -> None:
            out = self.output_root / "output"
            out.mkdir(parents=True, exist_ok=True)
            (out / "FluidObserver_Pressure.dat").write_text(
                f"run_time Pressure_0\n0.0 30.0\n{self.time:.4f} {pressure:.6f}\n",
                encoding="utf-8",
            )

    class FakeModule:
        SPHSimulation = FakeLiveSPHSimulation

    monkeypatch.setattr(
        "sphinxsim.bindings.loader.load_sphinxsys_core_nd",
        lambda _dim: FakeModule,
    )

    spec = RLEnvSpec(
        env_id="online_baffle_step_by_v0",
        description="Closed-loop stepBy control using Simbody force and live state.",
        baseline_config_path=str(BAFFLE_CASE),
        execution_mode="step_by",
        control_dt=0.25,
        max_steps=3,
        actions=[
            ActionChannelSpec(
                name="baffle_force_y",
                lower_bound=-5.0,
                upper_bound=5.0,
                unit="N",
                mode="simbody_force",
                body_name="BaffleGate",
                component=1,
            )
        ],
        observations=[
            ObservationChannelSpec(
                name="gate_y",
                source="simbody_state",
                body_name="BaffleGate",
                state_field="position_y",
                lower_bound=-2.0,
                upper_bound=2.0,
                initial_value=0.05,
                unit="m",
            ),
            ObservationChannelSpec(
                name="wall_pressure",
                source="dat_series",
                file_pattern="*FluidObserver*",
                column=1,
                series_reduction=TimeSeriesReduction.FINAL,
                lower_bound=0.0,
                upper_bound=1000.0,
                initial_value=30.0,
                unit="Pa",
            ),
        ],
        reward_terms=[
            RewardTermSpec(
                name="pressure_penalty",
                kind=RewardTermKind.MINIMIZE,
                observation_name="wall_pressure",
                weight=1.0,
            )
        ],
    )

    env = SPHinXsimEnv(spec, project_root=PROJECT_ROOT, workspace=tmp_path / "step_by_ws")
    try:
        obs, info = env.reset(seed=3)
        assert obs.shape == (2,)
        assert obs[0] == pytest.approx(0.05)

        summary = run_rollout(env, episodes=6, policy="cem_linear", seed=5, population_size=3)
        assert summary.episodes_completed == 6
        assert len(summary.episodes[0].steps) == 3
        assert summary.episodes[0].steps[-1].truncated is True
    finally:
        env.close()
