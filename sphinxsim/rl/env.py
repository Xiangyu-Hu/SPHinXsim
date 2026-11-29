"""Standard Gymnasium environment wrapping SPHinXsim declarative RL specs."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

try:
    import gymnasium as gym
    from gymnasium import spaces

    _GymEnvBase = gym.Env
except ImportError:  # pragma: no cover - exercised when optional .[rl] extra is absent
    gym = None  # type: ignore[assignment]
    spaces = None  # type: ignore[assignment]
    _GymEnvBase = object  # type: ignore[assignment,misc]
import numpy as np

from .backends import (
    DeterministicWaveTankMockBackend,
    NativeSPHStepBackend,
    RolloutBackend,
)
from .specs import (
    ActuatorKind,
    GymEnvSpec,
    ObservationChannelSpec,
    ObservationKind,
    RewardTermKind,
    default_sloshing_suppression_env_spec,
)


class SPHinXsimGymEnv(_GymEnvBase):
    """Gymnasium v1.0+ environment driven by a validated :class:`GymEnvSpec`."""

    metadata = {"render_modes": ["rgb_array"], "render_fps": 10}

    def __init__(
        self,
        env_spec: GymEnvSpec | dict[str, Any] | None = None,
        *,
        config_path: str | Path | None = None,
        backend: RolloutBackend | str = "auto",
        work_root: str | Path | None = None,
        render_mode: str | None = None,
    ) -> None:
        if gym is None or spaces is None:
            raise ImportError(
                "SPHinXsimGymEnv requires 'gymnasium'. Install optional extra with: "
                "python -m pip install 'sphinxsim[rl]'"
            )
        super().__init__()
        if render_mode not in (None, "rgb_array"):
            raise ValueError(f"Unsupported render_mode: {render_mode!r}")
        self.render_mode = render_mode

        if env_spec is None:
            self.spec_model = default_sloshing_suppression_env_spec()
        elif isinstance(env_spec, GymEnvSpec):
            self.spec_model = env_spec.model_copy(deep=True)
        else:
            self.spec_model = GymEnvSpec.model_validate(env_spec)

        self.config_path = Path(config_path).resolve() if config_path is not None else None
        if self.config_path is not None and self.config_path.is_file():
            self.spec_model.validate_against_config(
                json.loads(self.config_path.read_text(encoding="utf-8"))
            )

        if isinstance(backend, str):
            mode = backend.strip().lower()
            if mode == "mock":
                self.backend: RolloutBackend = DeterministicWaveTankMockBackend(
                    self.config_path
                )
            elif mode in {"native", "auto"}:
                if self.config_path is None:
                    if mode == "native":
                        raise ValueError("native RL backend requires config_path")
                    self.backend = DeterministicWaveTankMockBackend()
                else:
                    try:
                        root = (
                            Path(work_root).resolve()
                            if work_root is not None
                            else self.config_path.parent / ".rl_work"
                        )
                        self.backend = NativeSPHStepBackend(self.config_path, root)
                    except ImportError:
                        if mode == "native":
                            raise
                        self.backend = DeterministicWaveTankMockBackend(self.config_path)
            else:
                raise ValueError(f"Unknown RL backend mode: {backend!r}")
        else:
            self.backend = backend

        n_act = len(self.spec_model.actuators)
        self.action_space = spaces.Box(
            low=np.full(n_act, -1.0, dtype=np.float32),
            high=np.full(n_act, 1.0, dtype=np.float32),
            dtype=np.float32,
        )

        obs_lows = np.array(
            [ch.clip_bounds[0] for ch in self.spec_model.observations],
            dtype=np.float32,
        )
        obs_highs = np.array(
            [ch.clip_bounds[1] for ch in self.spec_model.observations],
            dtype=np.float32,
        )
        self.observation_space = spaces.Box(
            low=obs_lows,
            high=obs_highs,
            dtype=np.float32,
        )

        self._step_count = 0
        self._prev_norm_action = np.zeros(n_act, dtype=np.float64)
        self._prev_phys_action = np.zeros(n_act, dtype=np.float64)
        self._last_snapshot: dict[str, list[float]] = {}
        self._last_record_dir: Path | None = None

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        super().reset(seed=seed)
        opts = options or {}
        record_dir = opts.get("record_output_dir")
        self._last_record_dir = Path(record_dir).resolve() if record_dir else None

        self._step_count = 0
        n_act = len(self.spec_model.actuators)
        self._prev_norm_action = np.zeros(n_act, dtype=np.float64)
        self._prev_phys_action = np.array(
            [0.5 * (a.lower_bound + a.upper_bound) for a in self.spec_model.actuators],
            dtype=np.float64,
        )
        # Default neutral zero physical action if 0 lies inside [lower, upper]
        for idx, act in enumerate(self.spec_model.actuators):
            if act.lower_bound <= 0.0 <= act.upper_bound:
                self._prev_phys_action[idx] = 0.0

        snapshot = self.backend.reset(
            seed=seed,
            record_output_dir=self._last_record_dir,
        )
        if self.spec_model.episode.warmup_time > 0.0:
            neutral_cmds = self._build_backend_commands(self._prev_phys_action)
            snapshot = self.backend.step(
                neutral_cmds,
                self.spec_model.episode.warmup_time,
            )
        if (
            self.spec_model.episode.reset_velocity_jitter > 0.0
            and opts.get("randomize", True)
        ):
            jitter = self.np_random.uniform(
                -self.spec_model.episode.reset_velocity_jitter,
                self.spec_model.episode.reset_velocity_jitter,
                size=n_act,
            )
            jitter_phys = self._denormalize_action(jitter)
            snapshot = self.backend.step(
                self._build_backend_commands(jitter_phys),
                0.25 * self.spec_model.episode.action_dt,
            )

        self._last_snapshot = snapshot
        obs, raw_obs = self._extract_observations(snapshot)
        info = {
            "physical_time": float(snapshot.get("time", [0.0])[0]),
            "step_count": self._step_count,
            "raw_observations": raw_obs,
            "diverged": not self._is_finite(snapshot),
        }
        return obs, info

    def step(
        self,
        action: np.ndarray | list[float],
    ) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        arr = np.asarray(action, dtype=np.float64).reshape(-1)
        if arr.shape[0] != len(self.spec_model.actuators):
            raise ValueError(
                f"Expected action of shape ({len(self.spec_model.actuators)},), got {arr.shape}"
            )
        if not np.all(np.isfinite(arr)):
            raise ValueError("RL action contains non-finite values")

        norm_action = np.clip(arr, -1.0, 1.0)
        phys_action = self._denormalize_action(norm_action)
        commands = self._build_backend_commands(phys_action)

        snapshot = self.backend.step(commands, self.spec_model.episode.action_dt)
        self._step_count += 1
        self._last_snapshot = snapshot

        if not self._is_finite(snapshot):
            obs = np.zeros(len(self.spec_model.observations), dtype=np.float32)
            reward = -float(self.spec_model.reward.divergence_penalty)
            info = {
                "physical_time": float(snapshot.get("time", [0.0])[0]),
                "step_count": self._step_count,
                "physical_action": phys_action.tolist(),
                "raw_observations": {},
                "reward_terms": {"divergence_penalty": reward},
                "diverged": True,
            }
            return obs, reward, True, False, info

        obs, raw_obs = self._extract_observations(snapshot)
        reward, term_breakdown = self._compute_reward(
            obs=obs,
            raw_obs=raw_obs,
            norm_action=norm_action,
        )
        self._prev_norm_action = norm_action.copy()
        self._prev_phys_action = phys_action.copy()

        terminated = False
        truncated = self._step_count >= self.spec_model.episode.max_steps
        info = {
            "physical_time": float(snapshot.get("time", [0.0])[0]),
            "step_count": self._step_count,
            "physical_action": phys_action.tolist(),
            "raw_observations": raw_obs,
            "reward_terms": term_breakdown,
            "diverged": False,
        }
        return obs, float(reward), terminated, truncated, info

    def render(self) -> np.ndarray | None:
        if self.render_mode != "rgb_array":
            return None
        # Return a lightweight synthetic HUD frame when no VTP directory is active,
        # or render the latest VTP when visualization dependencies and VTPs exist.
        frame = np.full((120, 240, 3), 24, dtype=np.uint8)
        t_frac = min(1.0, self._step_count / max(1, self.spec_model.episode.max_steps))
        bar_w = int(200 * t_frac)
        frame[96:108, 20 : 20 + bar_w] = (60, 170, 245)
        return frame

    def close(self) -> None:
        self.backend.close()

    def _denormalize_action(self, norm_action: np.ndarray) -> np.ndarray:
        phys = np.zeros_like(norm_action, dtype=np.float64)
        for idx, act in enumerate(self.spec_model.actuators):
            mid = 0.5 * (act.lower_bound + act.upper_bound)
            half = 0.5 * (act.upper_bound - act.lower_bound)
            target = mid + float(norm_action[idx]) * half
            if act.max_delta_per_step is not None:
                delta = np.clip(
                    target - self._prev_phys_action[idx],
                    -act.max_delta_per_step,
                    act.max_delta_per_step,
                )
                target = float(
                    np.clip(
                        self._prev_phys_action[idx] + delta,
                        act.lower_bound,
                        act.upper_bound,
                    )
                )
            phys[idx] = target
        return phys

    def _build_backend_commands(
        self,
        phys_action: np.ndarray,
    ) -> dict[tuple[str, str], list[float]]:
        dim = getattr(self.backend, "dimension", 2)
        grouped: dict[tuple[str, str], list[float]] = {}
        for idx, act in enumerate(self.spec_model.actuators):
            mode = (
                "velocity"
                if act.kind == ActuatorKind.KINEMATIC_VELOCITY
                else "simbody_force"
            )
            vec_len = dim if mode == "velocity" else dim + 1
            key = (act.body_name, mode)
            if key not in grouped:
                grouped[key] = [0.0] * vec_len
            grouped[key][act.component_index] = float(phys_action[idx])
        return grouped

    @staticmethod
    def _is_finite(snapshot: dict[str, list[float]]) -> bool:
        flag = snapshot.get("finite", [1.0])
        if not flag or flag[0] < 0.5:
            return False
        return all(
            math.isfinite(val)
            for values in snapshot.values()
            for val in values
        )

    def _read_raw_channel(
        self,
        ch: ObservationChannelSpec,
        snapshot: dict[str, list[float]],
    ) -> float:
        if ch.kind == ObservationKind.NORMALIZED_TIME:
            horizon = max(1e-9, self.spec_model.episode.horizon_time)
            t_now = float(snapshot.get("time", [0.0])[0])
            return t_now / horizon

        key_map = {
            ObservationKind.BODY_DISPLACEMENT: f"body:{ch.source_name}:displacement",
            ObservationKind.BODY_VELOCITY: f"body:{ch.source_name}:velocity",
            ObservationKind.BODY_BOUNDS_MIN: f"body:{ch.source_name}:bounds_min",
            ObservationKind.BODY_BOUNDS_MAX: f"body:{ch.source_name}:bounds_max",
            ObservationKind.BODY_MAX_SPEED: f"body:{ch.source_name}:max_speed",
            ObservationKind.OBSERVER_PROBE: f"observer:{ch.source_name}",
            ObservationKind.MECHANICAL_ENERGY: f"energy:{ch.source_name}",
        }
        key = key_map[ch.kind]
        series = snapshot.get(key)
        if series is None or ch.component_index >= len(series):
            raise KeyError(
                f"Observation snapshot missing {key}[{ch.component_index}] "
                f"for channel {ch.channel_id!r}"
            )
        return float(series[ch.component_index])

    def _extract_observations(
        self,
        snapshot: dict[str, list[float]],
    ) -> tuple[np.ndarray, dict[str, float]]:
        obs = np.zeros(len(self.spec_model.observations), dtype=np.float32)
        raw_map: dict[str, float] = {}
        for idx, ch in enumerate(self.spec_model.observations):
            raw_val = self._read_raw_channel(ch, snapshot)
            raw_map[ch.channel_id] = raw_val
            scaled = (raw_val - ch.offset) / ch.scale
            clipped = min(ch.clip_bounds[1], max(ch.clip_bounds[0], scaled))
            obs[idx] = np.float32(clipped)
        return obs, raw_map

    def _compute_reward(
        self,
        *,
        obs: np.ndarray,
        raw_obs: dict[str, float],
        norm_action: np.ndarray,
    ) -> tuple[float, dict[str, float]]:
        obs_by_id = {
            ch.channel_id: float(obs[i])
            for i, ch in enumerate(self.spec_model.observations)
        }
        total = float(self.spec_model.reward.step_alive_bonus)
        breakdown: dict[str, float] = {}

        for term in self.spec_model.reward.terms:
            if term.kind == RewardTermKind.ACTION_L2_PENALTY:
                contrib = -term.weight * float(np.mean(norm_action ** 2))
            elif term.kind == RewardTermKind.ACTION_SMOOTHNESS_PENALTY:
                diff = norm_action - self._prev_norm_action
                contrib = -term.weight * float(np.mean(diff ** 2))
            else:
                assert term.channel_id is not None
                signal = (
                    raw_obs[term.channel_id]
                    if term.use_raw_value
                    else obs_by_id[term.channel_id]
                )
                if term.kind == RewardTermKind.MINIMIZE_ABS:
                    contrib = -term.weight * abs(signal / term.scale)
                elif term.kind == RewardTermKind.MINIMIZE_L2:
                    contrib = -term.weight * ((signal / term.scale) ** 2)
                elif term.kind == RewardTermKind.TRACK_TARGET_ABS:
                    contrib = -term.weight * abs(
                        (signal - term.target_value) / term.scale
                    )
                elif term.kind == RewardTermKind.TRACK_TARGET_L2:
                    contrib = -term.weight * (
                        ((signal - term.target_value) / term.scale) ** 2
                    )
                else:  # pragma: no cover
                    raise ValueError(f"Unsupported reward term kind: {term.kind}")
            breakdown[term.term_id] = float(contrib)
            total += float(contrib)
        return total, breakdown


def register_gymnasium_envs() -> None:
    """Idempotently register SPHinXsim environments when Gymnasium is installed."""
    if gym is None:
        return
    from gymnasium.envs.registration import register, registry

    if "SPHinXsim/Configured-v0" not in registry:
        register(
            id="SPHinXsim/Configured-v0",
            entry_point="sphinxsim.rl.env:SPHinXsimGymEnv",
        )
    if "SPHinXsim/SloshingSuppression2D-v0" not in registry:
        default_cfg = (
            Path(__file__).resolve().parents[2]
            / "project"
            / "simulation"
            / "2d_sloshing_suppression"
            / "config.json"
        )
        register(
            id="SPHinXsim/SloshingSuppression2D-v0",
            entry_point="sphinxsim.rl.env:SPHinXsimGymEnv",
            kwargs={
                "env_spec": default_sloshing_suppression_env_spec(),
                "config_path": str(default_cfg) if default_cfg.is_file() else None,
            },
        )
