"""Chunked, checkpointable RL trainers (pure-NumPy CEM & PPO + optional SB3 adapter)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator


class RLAlgorithmSpec(BaseModel):
    """Allow-listed RL trainer contract consumed by RLWorkflowDriver."""

    model_config = ConfigDict(extra="forbid")

    algorithm: Literal["cem", "numpy_ppo", "sb3_ppo", "sb3_sac"] = "cem"
    seed: int = Field(default=42, ge=0)
    total_episodes: int = Field(default=16, ge=2, le=100_000)
    episodes_per_chunk: int = Field(default=4, ge=1, le=5_000)
    eval_episodes: int = Field(default=1, ge=1, le=100)
    target_return: float | None = None
    hidden_sizes: tuple[int, ...] = (16,)
    learning_rate: float = Field(default=0.05, gt=0.0, le=5.0)
    elite_fraction: float = Field(default=0.35, gt=0.0, le=1.0)
    initial_std: float = Field(default=0.45, gt=0.0, le=5.0)
    min_std: float = Field(default=0.05, gt=0.0, le=2.0)
    gamma: float = Field(default=0.98, gt=0.0, le=1.0)
    gae_lambda: float = Field(default=0.95, ge=0.0, le=1.0)
    clip_ratio: float = Field(default=0.2, gt=0.0, le=1.0)
    ppo_epochs: int = Field(default=6, ge=1, le=50)

    @model_validator(mode="after")
    def _validate_spec(self) -> "RLAlgorithmSpec":
        if any(size < 1 or size > 512 for size in self.hidden_sizes):
            raise ValueError("hidden_sizes entries must be between 1 and 512")
        if len(self.hidden_sizes) > 3:
            raise ValueError("at most 3 hidden layers are supported")
        if self.min_std > self.initial_std:
            raise ValueError("min_std must not exceed initial_std")
        return self


@dataclass(frozen=True)
class ChunkTrainMetrics:
    episodes_run: int
    episode_returns: tuple[float, ...]
    mean_return: float
    max_return: float


@dataclass(frozen=True)
class PolicyEvalMetrics:
    episodes_run: int
    episode_returns: tuple[float, ...]
    mean_return: float
    final_info: dict[str, Any]


class RLTrainer(Protocol):
    """Uniform chunked training, evaluation, and checkpointing interface."""

    episodes_completed: int

    def train_chunk(
        self,
        env: Any,
        *,
        episodes: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ChunkTrainMetrics: ...

    def evaluate(
        self,
        env: Any,
        *,
        episodes: int = 1,
        record_output_dir: Path | None = None,
    ) -> PolicyEvalMetrics: ...

    def predict(self, obs: np.ndarray, *, deterministic: bool = True) -> np.ndarray: ...

    def save_checkpoint(self, directory: str | Path) -> Path: ...

    def load_checkpoint(self, directory: str | Path) -> None: ...

    def export_policy(
        self,
        directory: str | Path,
        *,
        env_spec_fingerprint: str,
    ) -> Path: ...


class TanhMLPPolicy:
    """Lightweight NumPy tanh MLP policy with flat parameter vector conversion."""

    def __init__(
        self,
        obs_dim: int,
        act_dim: int,
        hidden_sizes: tuple[int, ...],
        rng: np.random.Generator,
    ) -> None:
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.hidden_sizes = tuple(int(h) for h in hidden_sizes)
        layer_dims = (self.obs_dim, *self.hidden_sizes, self.act_dim)
        self.shapes: list[tuple[tuple[int, int], tuple[int, ...]]] = []
        self.weights: list[np.ndarray] = []
        self.biases: list[np.ndarray] = []
        for idx in range(len(layer_dims) - 1):
            fan_in, fan_out = layer_dims[idx], layer_dims[idx + 1]
            scale = 0.05 if idx == len(layer_dims) - 2 else math.sqrt(1.0 / max(1, fan_in))
            w = rng.normal(0.0, scale, size=(fan_in, fan_out)).astype(np.float64)
            b = np.zeros(fan_out, dtype=np.float64)
            self.shapes.append((w.shape, b.shape))
            self.weights.append(w)
            self.biases.append(b)

    @property
    def num_params(self) -> int:
        return sum(w.size + b.size for w, b in zip(self.weights, self.biases))

    def get_flat_params(self) -> np.ndarray:
        parts: list[np.ndarray] = []
        for w, b in zip(self.weights, self.biases):
            parts.append(w.ravel())
            parts.append(b.ravel())
        return np.concatenate(parts).astype(np.float64)

    def set_flat_params(self, flat: np.ndarray) -> None:
        vec = np.asarray(flat, dtype=np.float64).ravel()
        if vec.size != self.num_params:
            raise ValueError(f"Expected {self.num_params} policy parameters, got {vec.size}")
        offset = 0
        for idx, (w_shape, b_shape) in enumerate(self.shapes):
            w_size = int(np.prod(w_shape))
            b_size = int(np.prod(b_shape))
            self.weights[idx] = vec[offset : offset + w_size].reshape(w_shape).copy()
            offset += w_size
            self.biases[idx] = vec[offset : offset + b_size].reshape(b_shape).copy()
            offset += b_size

    def forward_with_cache(
        self,
        obs_batch: np.ndarray,
    ) -> tuple[np.ndarray, list[np.ndarray], list[np.ndarray]]:
        x = np.asarray(obs_batch, dtype=np.float64)
        single = x.ndim == 1
        if single:
            x = x[None, :]
        activations = [x]
        pre_activations: list[np.ndarray] = []
        h = x
        for idx, (w, b) in enumerate(zip(self.weights, self.biases)):
            z = h @ w + b
            pre_activations.append(z)
            h = np.tanh(z)
            activations.append(h)
        out = activations[-1][0] if single else activations[-1]
        return out, activations, pre_activations

    def forward(self, obs: np.ndarray) -> np.ndarray:
        out, _, _ = self.forward_with_cache(obs)
        return out.astype(np.float32)

    def backward(
        self,
        grad_output: np.ndarray,
        activations: list[np.ndarray],
    ) -> np.ndarray:
        """Backpropagate dL/d(tanh_out) through the tanh MLP to a flat parameter gradient."""
        # Output layer is also tanh: dz_last = grad_output * (1 - out^2)
        delta = grad_output * (1.0 - activations[-1] ** 2)
        grad_w: list[np.ndarray] = [np.zeros_like(w) for w in self.weights]
        grad_b: list[np.ndarray] = [np.zeros_like(b) for b in self.biases]
        for idx in range(len(self.weights) - 1, -1, -1):
            grad_w[idx] = activations[idx].T @ delta
            grad_b[idx] = np.sum(delta, axis=0)
            if idx > 0:
                delta = (delta @ self.weights[idx].T) * (1.0 - activations[idx] ** 2)
        parts: list[np.ndarray] = []
        for gw, gb in zip(grad_w, grad_b):
            parts.append(gw.ravel())
            parts.append(gb.ravel())
        return np.concatenate(parts)


import math  # placed above runtime usage in TanhMLPPolicy


def evaluate_passive_zero_policy(
    env: Any,
    *,
    episodes: int = 1,
    seed: int = 0,
    record_output_dir: Path | None = None,
) -> PolicyEvalMetrics:
    """Measure uncontrolled baseline return (zero normalized action) for comparison."""
    returns: list[float] = []
    last_info: dict[str, Any] = {}
    zero_action = np.zeros(env.action_space.shape, dtype=np.float32)
    for ep in range(episodes):
        opts: dict[str, Any] = {"randomize": False}
        if ep == 0 and record_output_dir is not None:
            opts["record_output_dir"] = str(record_output_dir)
        obs, info = env.reset(seed=seed + ep, options=opts)
        del obs
        ep_ret = 0.0
        done = False
        while not done:
            _, reward, terminated, truncated, info = env.step(zero_action)
            ep_ret += float(reward)
            done = bool(terminated or truncated)
        returns.append(ep_ret)
        last_info = info
    return PolicyEvalMetrics(
        episodes_run=episodes,
        episode_returns=tuple(returns),
        mean_return=float(np.mean(returns)),
        final_info=last_info,
    )


class CrossEntropyTrainer:
    """Sample-efficient Cross-Entropy Method with rolling elite archive for SPH control."""

    def __init__(
        self,
        obs_dim: int,
        act_dim: int,
        spec: RLAlgorithmSpec,
    ) -> None:
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.spec = spec.model_copy(deep=True)
        self.rng = np.random.default_rng(spec.seed)
        # Compact linear-tanh or 1-layer tanh policy keeps parameter count small for fast convergence
        effective_hidden = () if self.obs_dim * self.act_dim <= 12 else self.spec.hidden_sizes[:1]
        self.policy = TanhMLPPolicy(self.obs_dim, self.act_dim, effective_hidden, self.rng)
        self.mean = np.zeros(self.policy.num_params, dtype=np.float64)
        self.std = np.full(self.policy.num_params, self.spec.initial_std, dtype=np.float64)
        self.policy.set_flat_params(self.mean)
        self.elite_archive: list[tuple[float, np.ndarray]] = []
        self.episodes_completed = 0

    def predict(self, obs: np.ndarray, *, deterministic: bool = True) -> np.ndarray:
        del deterministic
        self.policy.set_flat_params(self.mean)
        return np.clip(self.policy.forward(obs), -1.0, 1.0)

    def train_chunk(
        self,
        env: Any,
        *,
        episodes: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ChunkTrainMetrics:
        candidates: list[np.ndarray] = [self.mean.copy()]
        for _ in range(max(0, episodes - 1)):
            candidates.append(self.mean + self.std * self.rng.standard_normal(self.mean.size))

        chunk_returns: list[float] = []
        evaluated: list[tuple[float, np.ndarray]] = []
        for idx, theta in enumerate(candidates):
            if should_cancel is not None and should_cancel():
                break
            self.policy.set_flat_params(theta)
            obs, _ = env.reset(
                seed=self.spec.seed + 1000 + self.episodes_completed + idx,
                options={"randomize": False},
            )
            ep_return = 0.0
            done = False
            while not done:
                action = np.clip(self.policy.forward(obs), -1.0, 1.0)
                obs, reward, terminated, truncated, _ = env.step(action)
                ep_return += float(reward)
                done = bool(terminated or truncated)
            chunk_returns.append(ep_return)
            evaluated.append((ep_return, theta.copy()))
            self.episodes_completed += 1

        if evaluated:
            pool = [*self.elite_archive, *evaluated]
            pool.sort(key=lambda item: item[0], reverse=True)
            n_elites = max(2, min(len(pool), int(math.ceil(len(evaluated) * self.spec.elite_fraction)) + 1))
            elites = pool[:n_elites]
            self.elite_archive = elites[:6]
            elite_mat = np.stack([item[1] for item in elites], axis=0)
            # Rank-weighted mean toward best elite
            weights = np.linspace(1.0, 0.35, num=len(elites))
            weights /= np.sum(weights)
            target_mean = np.sum(elite_mat * weights[:, None], axis=0)
            target_std = np.maximum(
                self.spec.min_std,
                np.sqrt(np.sum(((elite_mat - target_mean) ** 2) * weights[:, None], axis=0) + 1e-6),
            )
            alpha = min(1.0, max(0.35, self.spec.learning_rate * 8.0))
            self.mean = (1.0 - alpha) * self.mean + alpha * target_mean
            self.std = np.maximum(self.spec.min_std, 0.6 * self.std + 0.4 * target_std)
            # If the top elite strictly beats the smoothed mean's historical best, anchor near top elite
            self.policy.set_flat_params(self.mean)

        if not chunk_returns:
            chunk_returns = [0.0]
        return ChunkTrainMetrics(
            episodes_run=len(evaluated),
            episode_returns=tuple(chunk_returns),
            mean_return=float(np.mean(chunk_returns)),
            max_return=float(np.max(chunk_returns)),
        )

    def evaluate(
        self,
        env: Any,
        *,
        episodes: int = 1,
        record_output_dir: Path | None = None,
    ) -> PolicyEvalMetrics:
        best_theta = (
            self.elite_archive[0][1]
            if self.elite_archive
            else self.mean
        )
        # Compare smoothed mean vs best elite on episode 0 if needed; use smoothed mean if untested
        self.policy.set_flat_params(best_theta)
        returns: list[float] = []
        last_info: dict[str, Any] = {}
        for ep in range(episodes):
            opts: dict[str, Any] = {"randomize": False}
            if ep == 0 and record_output_dir is not None:
                opts["record_output_dir"] = str(record_output_dir)
            obs, info = env.reset(seed=self.spec.seed + ep, options=opts)
            ep_ret = 0.0
            done = False
            while not done:
                action = np.clip(self.policy.forward(obs), -1.0, 1.0)
                obs, reward, terminated, truncated, info = env.step(action)
                ep_ret += float(reward)
                done = bool(terminated or truncated)
            returns.append(ep_ret)
            last_info = info
        return PolicyEvalMetrics(
            episodes_run=episodes,
            episode_returns=tuple(returns),
            mean_return=float(np.mean(returns)),
            final_info=last_info,
        )

    def save_checkpoint(self, directory: str | Path) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        archive_returns = np.array([r for r, _ in self.elite_archive], dtype=np.float64)
        archive_thetas = (
            np.stack([t for _, t in self.elite_archive], axis=0)
            if self.elite_archive
            else np.zeros((0, self.mean.size), dtype=np.float64)
        )
        np.savez(
            dest / "checkpoint_weights.npz",
            mean=self.mean,
            std=self.std,
            best_theta=(self.elite_archive[0][1] if self.elite_archive else self.mean),
            archive_returns=archive_returns,
            archive_thetas=archive_thetas,
        )
        meta = {
            "algorithm": "cem",
            "obs_dim": self.obs_dim,
            "act_dim": self.act_dim,
            "hidden_sizes": list(self.policy.hidden_sizes),
            "episodes_completed": self.episodes_completed,
            "rng_state": self.rng.bit_generator.state,
        }
        (dest / "checkpoint_meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        return dest

    def load_checkpoint(self, directory: str | Path) -> None:
        src = Path(directory).resolve()
        meta = json.loads((src / "checkpoint_meta.json").read_text(encoding="utf-8"))
        with np.load(src / "checkpoint_weights.npz") as data:
            self.mean = data["mean"].astype(np.float64)
            self.std = data["std"].astype(np.float64)
            self.elite_archive = [
                (float(r), t.astype(np.float64))
                for r, t in zip(data["archive_returns"], data["archive_thetas"])
            ]
        self.episodes_completed = int(meta["episodes_completed"])
        self.rng.bit_generator.state = meta["rng_state"]
        self.policy.set_flat_params(self.mean)

    def export_policy(
        self,
        directory: str | Path,
        *,
        env_spec_fingerprint: str,
    ) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        deployed = self.elite_archive[0][1] if self.elite_archive else self.mean
        np.savez(dest / "policy_weights.npz", flat_params=deployed)
        manifest = {
            "format": "numpy_tanh_mlp_v1",
            "algorithm": "cem",
            "obs_dim": self.obs_dim,
            "act_dim": self.act_dim,
            "hidden_sizes": list(self.policy.hidden_sizes),
            "episodes_completed": self.episodes_completed,
            "env_spec_fingerprint": env_spec_fingerprint,
        }
        (dest / "policy_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        return dest


class NumPyPPOTrainer:
    """Pure-NumPy Clipped PPO + GAE(lambda) Actor-Critic trainer (no PyTorch dependency)."""

    def __init__(
        self,
        obs_dim: int,
        act_dim: int,
        spec: RLAlgorithmSpec,
    ) -> None:
        self.obs_dim = int(obs_dim)
        self.act_dim = int(act_dim)
        self.spec = spec.model_copy(deep=True)
        self.rng = np.random.default_rng(spec.seed)
        self.actor = TanhMLPPolicy(self.obs_dim, self.act_dim, self.spec.hidden_sizes, self.rng)
        self.log_std = np.full(self.act_dim, math.log(self.spec.initial_std), dtype=np.float64)
        # Linear + quadratic feature baseline for stable low-sample value estimation
        feat_dim = 1 + 2 * self.obs_dim
        self.value_weights = np.zeros(feat_dim, dtype=np.float64)
        self.best_actor_params = self.actor.get_flat_params()
        self.best_eval_score = -math.inf
        self.episodes_completed = 0

    @staticmethod
    def _value_features(obs_batch: np.ndarray) -> np.ndarray:
        ones = np.ones((obs_batch.shape[0], 1), dtype=np.float64)
        return np.concatenate([ones, obs_batch, obs_batch ** 2], axis=1)

    def predict(self, obs: np.ndarray, *, deterministic: bool = True) -> np.ndarray:
        mean = self.actor.forward(obs).astype(np.float64)
        if deterministic:
            return np.clip(mean, -1.0, 1.0).astype(np.float32)
        noise = np.exp(self.log_std) * self.rng.standard_normal(self.act_dim)
        return np.clip(mean + noise, -1.0, 1.0).astype(np.float32)

    def _gaussian_log_prob(self, actions: np.ndarray, means: np.ndarray) -> np.ndarray:
        var = np.exp(2.0 * self.log_std)
        return -0.5 * np.sum(
            ((actions - means) ** 2) / var + 2.0 * self.log_std + math.log(2.0 * math.pi),
            axis=1,
        )

    def train_chunk(
        self,
        env: Any,
        *,
        episodes: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ChunkTrainMetrics:
        obs_buf: list[np.ndarray] = []
        act_buf: list[np.ndarray] = []
        logp_buf: list[float] = []
        adv_buf: list[np.ndarray] = []
        ret_buf: list[np.ndarray] = []
        ep_returns: list[float] = []

        std = np.exp(self.log_std)
        for ep in range(episodes):
            if should_cancel is not None and should_cancel():
                break
            obs, _ = env.reset(
                seed=self.spec.seed + 5000 + self.episodes_completed + ep,
                options={"randomize": True},
            )
            ep_obs: list[np.ndarray] = []
            ep_acts: list[np.ndarray] = []
            ep_rews: list[float] = []
            ep_logp: list[float] = []
            done = False
            while not done:
                mean = self.actor.forward(obs).astype(np.float64)
                raw_act = mean + std * self.rng.standard_normal(self.act_dim)
                clipped = np.clip(raw_act, -1.0, 1.0).astype(np.float32)
                lp = float(self._gaussian_log_prob(raw_act[None, :], mean[None, :])[0])
                next_obs, reward, terminated, truncated, _ = env.step(clipped)
                ep_obs.append(obs.astype(np.float64))
                ep_acts.append(raw_act)
                ep_rews.append(float(reward))
                ep_logp.append(lp)
                obs = next_obs
                done = bool(terminated or truncated)

            ep_total = float(sum(ep_rews))
            ep_returns.append(ep_total)
            if ep_total > self.best_eval_score:
                self.best_eval_score = ep_total
                self.best_actor_params = self.actor.get_flat_params()
            self.episodes_completed += 1

            obs_arr = np.stack(ep_obs, axis=0)
            vals = self._value_features(obs_arr) @ self.value_weights
            vals_ext = np.append(vals, 0.0)
            gae = 0.0
            advantages = np.zeros(len(ep_rews), dtype=np.float64)
            for t in range(len(ep_rews) - 1, -1, -1):
                delta = ep_rews[t] + self.spec.gamma * vals_ext[t + 1] - vals_ext[t]
                gae = delta + self.spec.gamma * self.spec.gae_lambda * gae
                advantages[t] = gae
            returns = advantages + vals
            obs_buf.append(obs_arr)
            act_buf.append(np.stack(ep_acts, axis=0))
            logp_buf.extend(ep_logp)
            adv_buf.append(advantages)
            ret_buf.append(returns)

        if obs_buf:
            all_obs = np.concatenate(obs_buf, axis=0)
            all_acts = np.concatenate(act_buf, axis=0)
            old_logp = np.asarray(logp_buf, dtype=np.float64)
            all_adv = np.concatenate(adv_buf, axis=0)
            all_ret = np.concatenate(ret_buf, axis=0)
            all_adv = (all_adv - np.mean(all_adv)) / (np.std(all_adv) + 1e-8)

            # Ridge regression update for value baseline
            feats = self._value_features(all_obs)
            reg = 1e-3 * np.eye(feats.shape[1])
            self.value_weights = np.linalg.solve(feats.T @ feats + reg, feats.T @ all_ret)

            # Clipped PPO gradient ascent steps
            n_samples = all_obs.shape[0]
            var = np.exp(2.0 * self.log_std)
            lr = self.spec.learning_rate * 0.25
            for _ in range(self.spec.ppo_epochs):
                means, activations, _ = self.actor.forward_with_cache(all_obs)
                new_logp = self._gaussian_log_prob(all_acts, means)
                ratio = np.exp(np.clip(new_logp - old_logp, -10.0, 10.0))
                unclipped = ratio * all_adv
                clipped_ratio = np.clip(
                    ratio, 1.0 - self.spec.clip_ratio, 1.0 + self.spec.clip_ratio
                )
                # Active mask where unclipped objective is binding
                active = (
                    (all_adv >= 0) & (ratio <= 1.0 + self.spec.clip_ratio)
                ) | (
                    (all_adv < 0) & (ratio >= 1.0 - self.spec.clip_ratio)
                )
                del unclipped, clipped_ratio
                weights = np.where(active, ratio * all_adv, 0.0) / max(1, n_samples)
                # d(log_prob)/d(mean) = (action - mean) / var
                d_mean = weights[:, None] * ((all_acts - means) / var[None, :])
                grad_flat = self.actor.backward(d_mean, activations)
                grad_norm = float(np.linalg.norm(grad_flat))
                if grad_norm > 1.0:
                    grad_flat = grad_flat / grad_norm
                self.actor.set_flat_params(self.actor.get_flat_params() + lr * grad_flat)

                d_log_std = np.sum(
                    weights[:, None] * (((all_acts - means) ** 2) / var[None, :] - 1.0),
                    axis=0,
                )
                self.log_std = np.clip(
                    self.log_std + 0.1 * lr * d_log_std,
                    math.log(self.spec.min_std),
                    math.log(self.spec.initial_std),
                )

        if not ep_returns:
            ep_returns = [0.0]
        return ChunkTrainMetrics(
            episodes_run=len(ep_returns),
            episode_returns=tuple(ep_returns),
            mean_return=float(np.mean(ep_returns)),
            max_return=float(np.max(ep_returns)),
        )

    def evaluate(
        self,
        env: Any,
        *,
        episodes: int = 1,
        record_output_dir: Path | None = None,
    ) -> PolicyEvalMetrics:
        returns: list[float] = []
        last_info: dict[str, Any] = {}
        for ep in range(episodes):
            opts: dict[str, Any] = {"randomize": False}
            if ep == 0 and record_output_dir is not None:
                opts["record_output_dir"] = str(record_output_dir)
            obs, info = env.reset(seed=self.spec.seed + ep, options=opts)
            ep_ret = 0.0
            done = False
            while not done:
                action = self.predict(obs, deterministic=True)
                obs, reward, terminated, truncated, info = env.step(action)
                ep_ret += float(reward)
                done = bool(terminated or truncated)
            returns.append(ep_ret)
            last_info = info
        mean_ret = float(np.mean(returns))
        if mean_ret >= self.best_eval_score:
            self.best_eval_score = mean_ret
            self.best_actor_params = self.actor.get_flat_params()
        return PolicyEvalMetrics(
            episodes_run=episodes,
            episode_returns=tuple(returns),
            mean_return=mean_ret,
            final_info=last_info,
        )

    def save_checkpoint(self, directory: str | Path) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        np.savez(
            dest / "checkpoint_weights.npz",
            actor_params=self.actor.get_flat_params(),
            best_actor_params=self.best_actor_params,
            log_std=self.log_std,
            value_weights=self.value_weights,
        )
        meta = {
            "algorithm": "numpy_ppo",
            "obs_dim": self.obs_dim,
            "act_dim": self.act_dim,
            "hidden_sizes": list(self.actor.hidden_sizes),
            "episodes_completed": self.episodes_completed,
            "best_eval_score": self.best_eval_score,
            "rng_state": self.rng.bit_generator.state,
        }
        (dest / "checkpoint_meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        return dest

    def load_checkpoint(self, directory: str | Path) -> None:
        src = Path(directory).resolve()
        meta = json.loads((src / "checkpoint_meta.json").read_text(encoding="utf-8"))
        with np.load(src / "checkpoint_weights.npz") as data:
            self.actor.set_flat_params(data["actor_params"])
            self.best_actor_params = data["best_actor_params"].astype(np.float64)
            self.log_std = data["log_std"].astype(np.float64)
            self.value_weights = data["value_weights"].astype(np.float64)
        self.episodes_completed = int(meta["episodes_completed"])
        self.best_eval_score = float(meta["best_eval_score"])
        self.rng.bit_generator.state = meta["rng_state"]

    def export_policy(
        self,
        directory: str | Path,
        *,
        env_spec_fingerprint: str,
    ) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        np.savez(dest / "policy_weights.npz", flat_params=self.best_actor_params)
        manifest = {
            "format": "numpy_tanh_mlp_v1",
            "algorithm": "numpy_ppo",
            "obs_dim": self.obs_dim,
            "act_dim": self.act_dim,
            "hidden_sizes": list(self.actor.hidden_sizes),
            "episodes_completed": self.episodes_completed,
            "env_spec_fingerprint": env_spec_fingerprint,
        }
        (dest / "policy_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        return dest


class StableBaselines3Trainer:
    """Optional Stable-Baselines3 adapter when ``.[rl-sb3]`` is installed."""

    def __init__(
        self,
        env: Any,
        spec: RLAlgorithmSpec,
    ) -> None:
        try:
            import stable_baselines3 as sb3
        except ImportError as exc:
            raise RuntimeError(
                f"Algorithm {spec.algorithm!r} requires stable-baselines3; "
                "install optional extra '.[rl-sb3]' or select 'cem' / 'numpy_ppo'."
            ) from exc

        self.spec = spec.model_copy(deep=True)
        self._sb3 = sb3
        self.episodes_completed = 0
        algo_cls = sb3.PPO if spec.algorithm == "sb3_ppo" else sb3.SAC
        self.model = algo_cls(
            "MlpPolicy",
            env,
            learning_rate=spec.learning_rate * 1e-2,
            gamma=spec.gamma,
            seed=spec.seed,
            verbose=0,
        )

    def predict(self, obs: np.ndarray, *, deterministic: bool = True) -> np.ndarray:
        action, _ = self.model.predict(obs, deterministic=deterministic)
        return np.asarray(action, dtype=np.float32)

    def train_chunk(
        self,
        env: Any,
        *,
        episodes: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ChunkTrainMetrics:
        del should_cancel
        self.model.set_env(env)
        max_steps = getattr(env.spec_model.episode, "max_steps", 20)
        self.model.learn(total_timesteps=episodes * max_steps, reset_num_timesteps=False)
        self.episodes_completed += episodes
        eval_res = self.evaluate(env, episodes=1)
        return ChunkTrainMetrics(
            episodes_run=episodes,
            episode_returns=eval_res.episode_returns,
            mean_return=eval_res.mean_return,
            max_return=eval_res.mean_return,
        )

    def evaluate(
        self,
        env: Any,
        *,
        episodes: int = 1,
        record_output_dir: Path | None = None,
    ) -> PolicyEvalMetrics:
        returns: list[float] = []
        last_info: dict[str, Any] = {}
        for ep in range(episodes):
            opts: dict[str, Any] = {"randomize": False}
            if ep == 0 and record_output_dir is not None:
                opts["record_output_dir"] = str(record_output_dir)
            obs, info = env.reset(seed=self.spec.seed + ep, options=opts)
            ep_ret = 0.0
            done = False
            while not done:
                action = self.predict(obs, deterministic=True)
                obs, reward, terminated, truncated, info = env.step(action)
                ep_ret += float(reward)
                done = bool(terminated or truncated)
            returns.append(ep_ret)
            last_info = info
        return PolicyEvalMetrics(
            episodes_run=episodes,
            episode_returns=tuple(returns),
            mean_return=float(np.mean(returns)),
            final_info=last_info,
        )

    def save_checkpoint(self, directory: str | Path) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        self.model.save(str(dest / "sb3_model.zip"))
        (dest / "checkpoint_meta.json").write_text(
            json.dumps(
                {
                    "algorithm": self.spec.algorithm,
                    "episodes_completed": self.episodes_completed,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return dest

    def load_checkpoint(self, directory: str | Path) -> None:
        src = Path(directory).resolve()
        meta = json.loads((src / "checkpoint_meta.json").read_text(encoding="utf-8"))
        algo_cls = self._sb3.PPO if self.spec.algorithm == "sb3_ppo" else self._sb3.SAC
        self.model = algo_cls.load(str(src / "sb3_model.zip"))
        self.episodes_completed = int(meta["episodes_completed"])

    def export_policy(
        self,
        directory: str | Path,
        *,
        env_spec_fingerprint: str,
    ) -> Path:
        dest = Path(directory).resolve()
        dest.mkdir(parents=True, exist_ok=True)
        self.model.save(str(dest / "sb3_model.zip"))
        (dest / "policy_manifest.json").write_text(
            json.dumps(
                {
                    "format": "sb3_zip_v1",
                    "algorithm": self.spec.algorithm,
                    "episodes_completed": self.episodes_completed,
                    "env_spec_fingerprint": env_spec_fingerprint,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return dest


class ExportedPolicyRunner:
    """Deterministic inference wrapper for an exported policy bundle."""

    def __init__(self, manifest: dict[str, Any], predictor: Callable[[np.ndarray], np.ndarray]) -> None:
        self.manifest = manifest
        self._predictor = predictor

    def predict(self, obs: np.ndarray, *, deterministic: bool = True) -> np.ndarray:
        del deterministic
        return self._predictor(obs)


def load_exported_policy(directory: str | Path) -> ExportedPolicyRunner:
    """Load a promoted policy directory for standalone evaluation or deployment."""
    src = Path(directory).resolve()
    manifest = json.loads((src / "policy_manifest.json").read_text(encoding="utf-8"))
    fmt = manifest.get("format")
    if fmt == "numpy_tanh_mlp_v1":
        policy = TanhMLPPolicy(
            int(manifest["obs_dim"]),
            int(manifest["act_dim"]),
            tuple(manifest["hidden_sizes"]),
            np.random.default_rng(0),
        )
        with np.load(src / "policy_weights.npz") as weights:
            policy.set_flat_params(weights["flat_params"])
        return ExportedPolicyRunner(
            manifest,
            lambda obs: np.clip(policy.forward(obs), -1.0, 1.0),
        )
    if fmt == "sb3_zip_v1":
        import stable_baselines3 as sb3

        algo_cls = sb3.PPO if manifest["algorithm"] == "sb3_ppo" else sb3.SAC
        model = algo_cls.load(str(src / "sb3_model.zip"))
        return ExportedPolicyRunner(
            manifest,
            lambda obs: np.asarray(model.predict(obs, deterministic=True)[0], dtype=np.float32),
        )
    raise ValueError(f"Unsupported exported policy format: {fmt!r}")


def create_rl_trainer(env: Any, spec: RLAlgorithmSpec) -> RLTrainer:
    """Instantiate the configured RL trainer for a validated SPHinXsimGymEnv."""
    obs_dim = int(env.observation_space.shape[0])
    act_dim = int(env.action_space.shape[0])
    if spec.algorithm == "cem":
        return CrossEntropyTrainer(obs_dim, act_dim, spec)
    if spec.algorithm == "numpy_ppo":
        return NumPyPPOTrainer(obs_dim, act_dim, spec)
    if spec.algorithm in {"sb3_ppo", "sb3_sac"}:
        return StableBaselines3Trainer(env, spec)
    raise ValueError(f"Unsupported RL algorithm: {spec.algorithm!r}")
