"""Lightweight, dependency-free RL policies and Cross-Entropy Method optimizer."""

from __future__ import annotations

from typing import Any, Callable, Literal
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from .env import SPHinXsimEnv


class StepRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: int
    time: float
    normalized_action: list[float]
    physical_actions: dict[str, float]
    observations: dict[str, float]
    reward: float
    terminated: bool
    truncated: bool


class EpisodeTrajectory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    episode: int = Field(..., ge=1)
    episode_return: float
    steps: list[StepRecord]
    case_path: str | None = None
    output_dir: str | None = None
    policy_parameters: list[float] | None = None


class RLRolloutSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    env_id: str
    policy_kind: str
    episodes_completed: int
    best_episode: int
    best_return: float
    mean_return: float
    best_physical_actions: dict[str, float]
    best_case_path: str | None = None
    best_output_dir: str | None = None
    episodes: list[EpisodeTrajectory]


class RandomPolicy:
    """Uniform random policy over [-1, 1]^d."""

    def __init__(self, action_dim: int, *, seed: int | None = None) -> None:
        self.action_dim = action_dim
        self.rng = np.random.default_rng(seed)

    def act(self, obs: np.ndarray, step: int = 0) -> np.ndarray:
        return self.rng.uniform(-1.0, 1.0, size=(self.action_dim,)).astype(np.float32)


class ZeroPolicy:
    """Constant midpoint (0.0 -> center of physical bounds) policy."""

    def __init__(self, action_dim: int) -> None:
        self.action_dim = action_dim

    def act(self, obs: np.ndarray, step: int = 0) -> np.ndarray:
        return np.zeros((self.action_dim,), dtype=np.float32)


class LinearFeedbackPolicy:
    """Closed-loop linear controller a = tanh(W @ obs + b) in [-1, 1]^d."""

    def __init__(self, obs_dim: int, action_dim: int, params: np.ndarray | list[float]) -> None:
        self.obs_dim = obs_dim
        self.action_dim = action_dim
        expected = action_dim * obs_dim + action_dim
        arr = np.asarray(params, dtype=np.float64).reshape(-1)
        if arr.size != expected:
            raise ValueError(f"Expected {expected} linear policy parameters, got {arr.size}")
        self.weights = arr[: action_dim * obs_dim].reshape(action_dim, obs_dim)
        self.bias = arr[action_dim * obs_dim :]

    def act(self, obs: np.ndarray, step: int = 0) -> np.ndarray:
        raw = self.weights @ np.asarray(obs, dtype=np.float64).reshape(-1) + self.bias
        return np.tanh(raw).astype(np.float32)


class CrossEntropyMethodOptimizer:
    """Checkpointable Cross-Entropy Method (CEM) policy/trajectory optimizer.

    Supports both open-loop action sequences (dimension = max_steps * action_dim)
    and closed-loop linear feedback policies (dimension = action_dim * obs_dim + action_dim).
    """

    def __init__(
        self,
        param_dim: int,
        *,
        population_size: int = 4,
        elite_fraction: float = 0.5,
        initial_std: float = 0.6,
        min_std: float = 0.05,
        smoothing: float = 0.7,
        seed: int = 0,
    ) -> None:
        if param_dim < 1:
            raise ValueError("param_dim must be >= 1")
        if population_size < 2:
            raise ValueError("population_size must be >= 2")
        self.param_dim = param_dim
        self.population_size = population_size
        self.elite_count = max(1, int(round(population_size * elite_fraction)))
        self.min_std = min_std
        self.smoothing = smoothing
        self.seed = seed
        self.mean = np.zeros(param_dim, dtype=np.float64)
        self.std = np.full(param_dim, float(initial_std), dtype=np.float64)
        self.generation_buffer: list[tuple[list[float], float]] = []
        self.sample_count = 0

    def ask(self) -> np.ndarray:
        """Propose the next parameter vector deterministically from persisted state."""
        rng = np.random.default_rng(self.seed + 10007 * (self.sample_count + 1))
        if self.sample_count == 0:
            candidate = self.mean.copy()
        else:
            candidate = self.mean + self.std * rng.standard_normal(self.param_dim)
        return np.clip(candidate, -1.0, 1.0)

    def tell(self, params: np.ndarray | list[float], episode_return: float) -> bool:
        """Record one evaluated episode return; update distribution at generation end."""
        vec = [float(x) for x in np.asarray(params, dtype=np.float64).reshape(-1)]
        if len(vec) != self.param_dim:
            raise ValueError("CEM tell parameter dimension mismatch")
        self.generation_buffer.append((vec, float(episode_return)))
        self.sample_count += 1
        if len(self.generation_buffer) < self.population_size:
            return False

        ranked = sorted(self.generation_buffer, key=lambda item: item[1], reverse=True)
        elites = np.asarray([item[0] for item in ranked[: self.elite_count]], dtype=np.float64)
        elite_mean = np.mean(elites, axis=0)
        elite_std = np.maximum(np.std(elites, axis=0), self.min_std)
        self.mean = np.clip(
            self.smoothing * elite_mean + (1.0 - self.smoothing) * self.mean,
            -1.0,
            1.0,
        )
        self.std = np.maximum(
            self.smoothing * elite_std + (1.0 - self.smoothing) * self.std,
            self.min_std,
        )
        self.generation_buffer.clear()
        return True

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "param_dim": self.param_dim,
            "population_size": self.population_size,
            "elite_count": self.elite_count,
            "min_std": self.min_std,
            "smoothing": self.smoothing,
            "seed": self.seed,
            "mean": [float(x) for x in self.mean],
            "std": [float(x) for x in self.std],
            "generation_buffer": [
                {"params": list(p), "return": float(r)}
                for p, r in self.generation_buffer
            ],
            "sample_count": self.sample_count,
        }

    @classmethod
    def from_state_dict(cls, data: dict[str, Any]) -> "CrossEntropyMethodOptimizer":
        elite_fraction = float(data["elite_count"]) / float(data["population_size"])
        inst = cls(
            int(data["param_dim"]),
            population_size=int(data["population_size"]),
            elite_fraction=elite_fraction,
            min_std=float(data["min_std"]),
            smoothing=float(data["smoothing"]),
            seed=int(data["seed"]),
        )
        inst.elite_count = int(data["elite_count"])
        inst.mean = np.asarray(data["mean"], dtype=np.float64)
        inst.std = np.asarray(data["std"], dtype=np.float64)
        inst.generation_buffer = [
            ([float(x) for x in item["params"]], float(item["return"]))
            for item in data.get("generation_buffer", [])
        ]
        inst.sample_count = int(data.get("sample_count", 0))
        return inst


def run_rollout(
    env: SPHinXsimEnv,
    *,
    episodes: int = 4,
    policy: Literal["cem", "cem_linear", "random", "zero"] = "cem",
    seed: int = 0,
    population_size: int = 4,
    on_episode: Callable[[EpisodeTrajectory], None] | None = None,
) -> RLRolloutSummary:
    """Execute *episodes* rollouts on *env* using a built-in policy or CEM learner."""
    if episodes < 1:
        raise ValueError("episodes must be >= 1")

    act_dim = len(env.rl_spec.actions)
    obs_dim = len(env.rl_spec.observations)
    horizon = env.rl_spec.max_steps

    cem: CrossEntropyMethodOptimizer | None = None
    rand_policy = RandomPolicy(act_dim, seed=seed)
    zero_policy = ZeroPolicy(act_dim)

    if policy == "cem":
        cem = CrossEntropyMethodOptimizer(
            horizon * act_dim,
            population_size=max(2, min(population_size, episodes)),
            seed=seed,
        )
    elif policy == "cem_linear":
        cem = CrossEntropyMethodOptimizer(
            act_dim * obs_dim + act_dim,
            population_size=max(2, min(population_size, episodes)),
            seed=seed,
        )

    trajectories: list[EpisodeTrajectory] = []
    for ep_idx in range(1, episodes + 1):
        obs, _ = env.reset(seed=seed + ep_idx)
        cand_params: np.ndarray | None = cem.ask() if cem is not None else None
        linear_ctrl = (
            LinearFeedbackPolicy(obs_dim, act_dim, cand_params)
            if policy == "cem_linear" and cand_params is not None
            else None
        )

        steps: list[StepRecord] = []
        ep_return = 0.0
        last_info: dict[str, Any] = {}

        for step_idx in range(horizon):
            if policy == "random":
                action = rand_policy.act(obs, step_idx)
            elif policy == "zero":
                action = zero_policy.act(obs, step_idx)
            elif policy == "cem":
                assert cand_params is not None
                start = step_idx * act_dim
                action = cand_params[start : start + act_dim].astype(np.float32)
            elif policy == "cem_linear":
                assert linear_ctrl is not None
                action = linear_ctrl.act(obs, step_idx)
            else:
                raise ValueError(f"Unsupported policy {policy!r}")

            obs, reward, terminated, truncated, info = env.step(action)
            ep_return += float(reward)
            last_info = info
            steps.append(
                StepRecord(
                    step=step_idx + 1,
                    time=float(info["time"]),
                    normalized_action=list(info["normalized_action"]),
                    physical_actions=dict(info["physical_actions"]),
                    observations=dict(info["named_observations"]),
                    reward=float(reward),
                    terminated=bool(terminated),
                    truncated=bool(truncated),
                )
            )
            if terminated or truncated:
                break

        if cem is not None and cand_params is not None:
            cem.tell(cand_params, ep_return)

        traj = EpisodeTrajectory(
            episode=ep_idx,
            episode_return=float(ep_return),
            steps=steps,
            case_path=str(env.active_case_path) if env.active_case_path else None,
            output_dir=str(env.active_output_dir) if env.active_output_dir else None,
            policy_parameters=[float(x) for x in cand_params] if cand_params is not None else None,
        )
        trajectories.append(traj)
        if on_episode is not None:
            on_episode(traj)

    best = max(trajectories, key=lambda item: item.episode_return)
    mean_ret = float(sum(t.episode_return for t in trajectories) / len(trajectories))
    best_phys = dict(best.steps[-1].physical_actions) if best.steps else {}
    return RLRolloutSummary(
        env_id=env.rl_spec.env_id,
        policy_kind=policy,
        episodes_completed=len(trajectories),
        best_episode=best.episode,
        best_return=best.episode_return,
        mean_return=mean_ret,
        best_physical_actions=best_phys,
        best_case_path=best.case_path,
        best_output_dir=best.output_dir,
        episodes=trajectories,
    )
