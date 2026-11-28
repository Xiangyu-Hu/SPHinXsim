"""Standard Gymnasium environment wrapping SPHinXsim episodic and stepBy simulations."""

from __future__ import annotations

import fnmatch
import json
import math
from pathlib import Path
from typing import Any, Callable

import numpy as np

from sphinxsim.agent.case_tools import CaseWorkspace, apply_parameter_patches_to_payload
from sphinxsim.agent.store import AgentTaskStore
from sphinxsim.agent.time_series_extractors import (
    _resolve_dat_directory,
    parse_dat_file,
    reduce_series,
)
from sphinxsim.results import AnalysisError, VTPPositionReader
from ._compat import Box, Env, HAS_GYMNASIUM, gym
from .spaces import (
    ObservationChannelSpec,
    RLEnvSpec,
    evaluate_reward_terms,
)

StepSimulatorFn = Callable[[dict[str, float], int, float], dict[str, float]]


class SPHinXsimEnv(Env):
    """Gymnasium v1 environment for episodic and online SPHinXsim control."""

    metadata = {"render_modes": ["ansi"]}

    def __init__(
        self,
        spec: RLEnvSpec | dict[str, Any],
        *,
        project_root: str | Path = ".",
        workspace: str | Path = ".build-temp/rl",
        command_adapter: Any = None,
        step_simulator: StepSimulatorFn | None = None,
        render_mode: str | None = None,
    ) -> None:
        super().__init__()
        self.rl_spec = spec if isinstance(spec, RLEnvSpec) else RLEnvSpec.model_validate(spec)
        self.project_root = Path(project_root).resolve()
        ws = Path(workspace)
        if not ws.is_absolute():
            ws = self.project_root / ws
        self.workspace = ws.resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.command_adapter = command_adapter
        self.step_simulator = step_simulator
        self.render_mode = render_mode

        act_dim = len(self.rl_spec.actions)
        self.action_space = Box(
            low=np.full(act_dim, -1.0, dtype=np.float32),
            high=np.full(act_dim, 1.0, dtype=np.float32),
            dtype=np.float32,
        )
        obs_low = np.array([c.lower_bound for c in self.rl_spec.observations], dtype=np.float32)
        obs_high = np.array([c.upper_bound for c in self.rl_spec.observations], dtype=np.float32)
        self.observation_space = Box(low=obs_low, high=obs_high, dtype=np.float32)

        self._episode_index = 0
        self._step_index = 0
        self._current_time = 0.0
        self._is_reset = False
        self._prev_action = np.zeros(act_dim, dtype=np.float32)
        self._last_named_obs: dict[str, float] = {}
        self._last_info: dict[str, Any] = {}
        self._baseline_case_path: Path | None = None
        self._live_sim: Any = None
        self._live_output_dir: Path | None = None
        self._live_case_path: Path | None = None

    @property
    def episode_count(self) -> int:
        return self._episode_index

    @property
    def active_output_dir(self) -> Path | None:
        return self._live_output_dir

    @property
    def active_case_path(self) -> Path | None:
        return self._live_case_path or self._baseline_case_path

    def _ensure_baseline_case(self) -> Path:
        if self._baseline_case_path is not None and self._baseline_case_path.is_file():
            return self._baseline_case_path
        target = self.workspace / "baseline" / f"{self.rl_spec.env_id}_baseline.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.rl_spec.baseline_config_path:
            src = Path(self.rl_spec.baseline_config_path)
            if not src.is_absolute():
                src = (self.project_root / src).resolve()
            if src == target.resolve():
                self._baseline_case_path = target
                return target
            CaseWorkspace(self.workspace, source_root=self.project_root).prepare_case(src, target)
        elif self.rl_spec.template_id:
            from sphinxsim.templates import init_template
            init_template(self.rl_spec.template_id, target, overwrite=True)
        elif self.rl_spec.generation_description and self.command_adapter is not None:
            res = self.command_adapter.generate(self.rl_spec.generation_description, target)
            if not res.succeeded:
                raise RuntimeError(res.stderr.strip() or "Failed to generate RL baseline case")
        else:
            raise ValueError(
                "RLEnvSpec requires baseline_config_path, template_id, or generation_description "
                "(when step_simulator is not provided)"
            )
        self._baseline_case_path = target
        return target

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        super().reset(seed=seed)
        if seed is not None:
            self.action_space.seed(seed)
            self.observation_space.seed(seed)

        self._close_live_sim()
        self._episode_index += 1
        self._step_index = 0
        self._current_time = 0.0
        self._is_reset = True
        self._prev_action = np.zeros(len(self.rl_spec.actions), dtype=np.float32)

        ep_dir = self.workspace / "episodes" / f"ep_{self._episode_index:04d}"
        ep_dir.mkdir(parents=True, exist_ok=True)
        self._live_output_dir = ep_dir / "run_000"
        self._live_case_path = None

        if self.step_simulator is not None:
            named = {c.name: float(c.initial_value) for c in self.rl_spec.observations}
        elif self.rl_spec.execution_mode == "step_by":
            baseline = self._ensure_baseline_case()
            ep_case = ep_dir / "case.json"
            CaseWorkspace(self.workspace, source_root=self.project_root).prepare_case(baseline, ep_case)
            self._live_case_path = ep_case
            self._live_output_dir.mkdir(parents=True, exist_ok=True)
            self._init_live_simulation(ep_case, self._live_output_dir)
            named = self._extract_observations(ep_case, self._live_output_dir, initial_fallback=True)
        else:
            if any(
                x is not None
                for x in (
                    self.rl_spec.baseline_config_path,
                    self.rl_spec.template_id,
                    self.rl_spec.generation_description,
                )
            ):
                self._live_case_path = self._ensure_baseline_case()
            named = {c.name: float(c.initial_value) for c in self.rl_spec.observations}

        obs = self._pack_observation(named)
        self._last_named_obs = named
        info = {
            "step": 0,
            "time": self._current_time,
            "named_observations": dict(named),
        }
        self._last_info = info
        return obs, info

    def step(
        self,
        action: np.ndarray | list[float] | tuple[float, ...],
    ) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        if not self._is_reset:
            raise RuntimeError("Call env.reset() before env.step()")

        arr = np.asarray(action, dtype=np.float32).reshape(-1)
        if arr.shape != self.action_space.shape:
            raise ValueError(
                f"Expected action shape {self.action_space.shape}, got {arr.shape}"
            )
        if not np.all(np.isfinite(arr)):
            raise ValueError("Action contains non-finite values")
        clipped_action = np.clip(arr, -1.0, 1.0).astype(np.float32)

        physical_actions = {
            ch.name: ch.denormalize(float(clipped_action[idx]))
            for idx, ch in enumerate(self.rl_spec.actions)
        }

        self._step_index += 1
        self._current_time = round(self._step_index * self.rl_spec.control_dt, 12)
        ep_dir = self.workspace / "episodes" / f"ep_{self._episode_index:04d}"

        solver_failed = False
        error_detail: str | None = None
        step_case_path: Path | None = self._live_case_path
        step_out_dir: Path = ep_dir / f"step_{self._step_index:04d}"

        try:
            if self.step_simulator is not None:
                raw_metrics = self.step_simulator(
                    physical_actions, self._step_index, self._current_time
                )
                named = self._extract_from_simulator_dict(raw_metrics, clipped_action)
            elif self.rl_spec.execution_mode == "step_by":
                assert self._live_sim is not None and self._live_output_dir is not None and self._live_case_path is not None
                step_out_dir = self._live_output_dir
                step_case_path = self._live_case_path
                self._apply_live_actions(physical_actions)
                self._live_sim.stepBy(float(self.rl_spec.control_dt))
                if hasattr(self._live_sim, "getPhysicalTime"):
                    self._current_time = float(self._live_sim.getPhysicalTime())
                named = self._extract_observations(
                    step_case_path,
                    step_out_dir,
                    normalized_action=clipped_action,
                    initial_fallback=False,
                )
            else:
                baseline = self._ensure_baseline_case()
                step_case_path = step_out_dir / "case.json"
                step_run_dir = step_out_dir / "run"
                step_out_dir.mkdir(parents=True, exist_ok=True)
                self._prepare_and_patch_step_case(baseline, step_case_path, physical_actions)
                self._execute_episodic_run(step_case_path, step_run_dir)
                step_out_dir = step_run_dir
                self._live_case_path = step_case_path
                self._live_output_dir = step_run_dir
                named = self._extract_observations(
                    step_case_path,
                    step_run_dir,
                    normalized_action=clipped_action,
                    initial_fallback=False,
                )
        except Exception as exc:
            solver_failed = True
            error_detail = str(exc)
            named = dict(self._last_named_obs)

        if solver_failed:
            obs = self._pack_observation(named)
            reward = float(self.rl_spec.failure_penalty)
            terminated = True
            truncated = False
            reward_breakdown = {"failure_penalty": reward}
        else:
            obs = self._pack_observation(named)
            reward, reward_breakdown = evaluate_reward_terms(
                self.rl_spec.reward_terms,
                named,
                clipped_action,
                self._prev_action,
            )
            terminated = False
            for rule in self.rl_spec.termination_rules:
                val = named[rule.observation_name]
                violated = (
                    (rule.min_allowed is not None and val < rule.min_allowed)
                    or (rule.max_allowed is not None and val > rule.max_allowed)
                )
                if violated:
                    terminated = True
                    reward += float(rule.terminal_penalty)
                    reward_breakdown[f"terminal_{rule.observation_name}"] = float(rule.terminal_penalty)
                    break
            truncated = bool(not terminated and self._step_index >= self.rl_spec.max_steps)

        self._prev_action = clipped_action.copy()
        self._last_named_obs = dict(named)
        if terminated or truncated:
            self._is_reset = False

        self._live_case_path = step_case_path
        self._live_output_dir = step_out_dir
        info: dict[str, Any] = {
            "step": self._step_index,
            "time": self._current_time,
            "normalized_action": [float(x) for x in clipped_action],
            "physical_actions": physical_actions,
            "named_observations": dict(named),
            "reward_breakdown": reward_breakdown,
            "solver_failed": solver_failed,
            "error": error_detail,
        }
        self._last_info = info
        return obs, float(reward), bool(terminated), bool(truncated), info

    def render(self) -> str | None:
        if self.render_mode == "ansi":
            return json.dumps(
                {
                    "episode": self._episode_index,
                    "step": self._step_index,
                    "time": self._current_time,
                    "observations": self._last_named_obs,
                }
            )
        return None

    def close(self) -> None:
        self._close_live_sim()

    def _close_live_sim(self) -> None:
        self._live_sim = None

    def _init_live_simulation(self, case_path: Path, output_dir: Path) -> None:
        from sphinxsim.bindings.loader import load_sphinxsys_core_nd
        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.runtime.physics import check_config

        payload, report = check_config(json.loads(case_path.read_text(encoding="utf-8")))
        SimulationConfig.model_validate(payload)
        sph = load_sphinxsys_core_nd(report["dimension"])
        sim = sph.SPHSimulation(str(case_path))
        sim.resetOutputRoot(str(output_dir))
        sim.buildGeometries()
        sim.generateParticles()
        sim.buildSimulation()
        sim.initializeSimulation()
        self._live_sim = sim

    def _apply_live_actions(self, physical_actions: dict[str, float]) -> None:
        force_map: dict[str, list[float]] = {}
        torque_map: dict[str, list[float]] = {}
        for ch in self.rl_spec.actions:
            val = physical_actions[ch.name]
            if ch.mode == "simbody_force":
                assert ch.body_name is not None
                vec = force_map.setdefault(ch.body_name, [0.0, 0.0, 0.0])
                vec[ch.component] = val
            elif ch.mode == "simbody_torque":
                assert ch.body_name is not None
                vec = torque_map.setdefault(ch.body_name, [0.0, 0.0, 0.0])
                vec[ch.component] = val
        bodies = sorted(set(force_map) | set(torque_map))
        for body in bodies:
            if not hasattr(self._live_sim, "setSimbodyForce"):
                raise RuntimeError(
                    "Live Simbody force/torque control in step_by mode requires building "
                    "with SPHINXSIM_PROJECT enabled."
                )
            f_vec = force_map.get(body, [0.0, 0.0, 0.0])
            t_vec = torque_map.get(body, [0.0, 0.0, 0.0])
            self._live_sim.setSimbodyForce(body, f_vec, t_vec)

    def _prepare_and_patch_step_case(
        self,
        baseline: Path,
        destination: Path,
        physical_actions: dict[str, float],
    ) -> None:
        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.runtime.physics import check_config

        if self.command_adapter is not None and hasattr(self.command_adapter, "prepare_case"):
            self.command_adapter.prepare_case(baseline, destination)
        else:
            CaseWorkspace(self.workspace, source_root=self.project_root).prepare_case(
                baseline, destination
            )
        payload = json.loads(destination.read_text(encoding="utf-8"))
        patches: list[dict[str, Any]] = []
        for ch in self.rl_spec.actions:
            if ch.mode == "config_patch":
                assert ch.patch_target is not None
                patches.append(
                    {
                        "name": ch.name,
                        "value": physical_actions[ch.name],
                        "patch_target": ch.patch_target.model_dump(mode="json"),
                    }
                )
        if self.rl_spec.max_steps > 1:
            patches.append(
                {
                    "name": "_rl_end_time",
                    "value": self._current_time,
                    "patch_target": {"path": "solver_parameters.end_time"},
                }
            )
        if patches:
            payload, _ = apply_parameter_patches_to_payload(payload, patches)
        checked, _ = check_config(payload)
        SimulationConfig.model_validate(checked)
        AgentTaskStore._atomic_write(destination, json.dumps(payload, indent=2) + "\n")

    def _execute_episodic_run(self, case_path: Path, output_dir: Path) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        if self.command_adapter is not None:
            res = self.command_adapter.run(str(case_path), output_dir=str(output_dir))
            if not res.succeeded:
                raise RuntimeError(res.stderr.strip() or "SPHinXsim episodic RL run failed")
            return
        from sphinxsim.bindings.loader import load_sphinxsys_core_nd
        from sphinxsim.runtime.physics import check_config

        payload = json.loads(case_path.read_text(encoding="utf-8"))
        _, report = check_config(payload)
        sph = load_sphinxsys_core_nd(report["dimension"])
        sim = sph.SPHSimulation(str(case_path))
        sim.resetOutputRoot(str(output_dir))
        sim.buildGeometries()
        sim.generateParticles()
        sim.buildSimulation()
        sim.initializeSimulation()
        sim.run()

    def _extract_from_simulator_dict(
        self,
        metrics: dict[str, float],
        normalized_action: np.ndarray,
    ) -> dict[str, float]:
        named: dict[str, float] = {}
        for ch in self.rl_spec.observations:
            if ch.name in metrics:
                raw = float(metrics[ch.name])
            elif ch.source == "simulation_time":
                raw = self._current_time
            elif ch.source == "step_fraction":
                raw = float(self._step_index) / float(self.rl_spec.max_steps)
            elif ch.source == "previous_action":
                raw = float(normalized_action[ch.action_index])
            else:
                raise KeyError(f"step_simulator did not supply observation {ch.name!r}")
            val = float(ch.offset + ch.scale * raw)
            if not math.isfinite(val):
                raise ValueError(f"non-finite observation {ch.name!r}")
            named[ch.name] = val
        return named

    def _extract_observations(
        self,
        case_path: Path,
        output_dir: Path,
        *,
        normalized_action: np.ndarray | None = None,
        initial_fallback: bool = False,
    ) -> dict[str, float]:
        named: dict[str, float] = {}
        vtp_reader = VTPPositionReader()
        vtp_cache: dict[str, Any] = {}
        act_vec = (
            normalized_action
            if normalized_action is not None
            else self._prev_action
        )

        for ch in self.rl_spec.observations:
            try:
                raw = self._extract_single_channel(
                    ch, output_dir, vtp_reader, vtp_cache, act_vec
                )
                val = float(ch.offset + ch.scale * raw)
            except (AnalysisError, OSError, KeyError, ValueError):
                if not initial_fallback:
                    raise
                val = float(ch.initial_value)
            if not math.isfinite(val):
                raise ValueError(f"non-finite observation {ch.name!r}")
            named[ch.name] = val
        return named

    def _extract_single_channel(
        self,
        ch: ObservationChannelSpec,
        output_dir: Path,
        vtp_reader: VTPPositionReader,
        vtp_cache: dict[str, Any],
        act_vec: np.ndarray,
    ) -> float:
        if ch.source == "simulation_time":
            return float(self._current_time)
        if ch.source == "step_fraction":
            return float(self._step_index) / float(self.rl_spec.max_steps)
        if ch.source == "previous_action":
            return float(act_vec[ch.action_index])
        if ch.source == "simbody_state":
            assert ch.body_name is not None
            if self._live_sim is None or not hasattr(self._live_sim, "getSimbodyState"):
                raise ValueError("simbody_state observation requires live SPHINXSIM_PROJECT bridge")
            state = self._live_sim.getSimbodyState(ch.body_name)
            return float(state[ch.state_field])
        if ch.source == "vtp_position":
            assert ch.body_name is not None
            if ch.body_name not in vtp_cache:
                vtp_cache[ch.body_name] = vtp_reader.read_final_summary(output_dir, ch.body_name)
            summary = vtp_cache[ch.body_name]
            if ch.component_index >= summary.component_count:
                raise AnalysisError(f"component_index {ch.component_index} out of VTP bounds")
            if ch.position_reduction == "minimum":
                return float(summary.minimum[ch.component_index])
            if ch.position_reduction == "maximum":
                return float(summary.maximum[ch.component_index])
            return float(summary.maximum[ch.component_index] - summary.minimum[ch.component_index])
        if ch.source == "dat_series":
            assert ch.file_pattern is not None
            data_dir = _resolve_dat_directory(output_dir)
            dat_files = sorted(data_dir.glob("*.dat"))
            pattern = ch.file_pattern
            if not pattern.endswith(".dat") and "*" not in pattern and "?" not in pattern:
                matches = [p for p in dat_files if p.name == f"{pattern}.dat" or p.name.startswith(pattern)]
            else:
                matches = [p for p in dat_files if fnmatch.fnmatch(p.name, pattern)]
            if len(matches) != 1:
                raise AnalysisError(f"dat_series pattern {pattern!r} matched {len(matches)} files")
            headers, _, cols = parse_dat_file(matches[0])
            if isinstance(ch.column, int):
                col_idx = ch.column - 1
                if col_idx < 0 or col_idx >= len(cols):
                    raise AnalysisError(f"column index {ch.column} out of range")
            else:
                if ch.column not in headers:
                    raise AnalysisError(f"column {ch.column!r} not in {headers}")
                col_idx = headers.index(ch.column)
            return reduce_series(cols[col_idx], ch.series_reduction)
        raise ValueError(f"unsupported observation source: {ch.source}")

    def _pack_observation(self, named: dict[str, float]) -> np.ndarray:
        raw = np.array(
            [float(named[ch.name]) for ch in self.rl_spec.observations],
            dtype=np.float32,
        )
        return np.clip(raw, self.observation_space.low, self.observation_space.high).astype(
            np.float32
        )


def make_sphinxsim_env(**kwargs: Any) -> SPHinXsimEnv:
    """Entry point registered with gymnasium.make('SPHinXsim-v0', ...)."""
    return SPHinXsimEnv(**kwargs)


def register_gymnasium_envs() -> bool:
    """Idempotently register SPHinXsim-v0 with Gymnasium when installed."""
    if not HAS_GYMNASIUM or gym is None:
        return False
    if "SPHinXsim-v0" not in gym.envs.registry:
        gym.register(
            id="SPHinXsim-v0",
            entry_point="sphinxsim.rl.env:make_sphinxsim_env",
        )
    return True


register_gymnasium_envs()
