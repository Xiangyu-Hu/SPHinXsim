"""Gymnasium compatibility layer with an offline fallback shim when gymnasium is absent."""

from __future__ import annotations

from typing import Any
import numpy as np

try:
    import gymnasium as gym
    from gymnasium import Env
    from gymnasium.spaces import Box

    HAS_GYMNASIUM = True
except ModuleNotFoundError:  # pragma: no cover - exercised only when [rl] extra is absent
    gym = None  # type: ignore[assignment]
    HAS_GYMNASIUM = False

    class Box:  # type: ignore[no-redef]
        """Minimal Gymnasium-compatible Box space for environments without gymnasium."""

        def __init__(
            self,
            low: float | np.ndarray,
            high: float | np.ndarray,
            shape: tuple[int, ...] | None = None,
            dtype: Any = np.float32,
            seed: int | np.random.Generator | None = None,
        ) -> None:
            self.dtype = np.dtype(dtype)
            if shape is not None:
                self.low = np.broadcast_to(np.asarray(low, dtype=self.dtype), shape).copy()
                self.high = np.broadcast_to(np.asarray(high, dtype=self.dtype), shape).copy()
            else:
                self.low = np.asarray(low, dtype=self.dtype)
                self.high = np.asarray(high, dtype=self.dtype)
            if self.low.shape != self.high.shape:
                raise ValueError("Box low and high shapes must match")
            self.shape = self.low.shape
            self._np_random = (
                seed if isinstance(seed, np.random.Generator) else np.random.default_rng(seed)
            )

        def seed(self, seed: int | None = None) -> int:
            if seed is None:
                seed = int(np.random.SeedSequence().entropy) % (2**31 - 1)
            self._np_random = np.random.default_rng(seed)
            return seed

        def sample(self) -> np.ndarray:
            return self._np_random.uniform(self.low, self.high).astype(self.dtype)

        def contains(self, x: Any) -> bool:
            if not isinstance(x, np.ndarray):
                return False
            if x.shape != self.shape or x.dtype != self.dtype:
                return False
            return bool(np.all(x >= self.low) and np.all(x <= self.high))

        def __repr__(self) -> str:
            return f"Box({self.low}, {self.high}, {self.shape}, {self.dtype})"

    class Env:  # type: ignore[no-redef]
        """Minimal Gymnasium-compatible base Env."""

        metadata: dict[str, Any] = {"render_modes": []}
        render_mode: str | None = None
        action_space: Box
        observation_space: Box
        _np_random: np.random.Generator | None = None

        @property
        def np_random(self) -> np.random.Generator:
            if self._np_random is None:
                self._np_random = np.random.default_rng()
            return self._np_random

        def reset(
            self,
            *,
            seed: int | None = None,
            options: dict[str, Any] | None = None,
        ) -> tuple[Any, dict[str, Any]]:
            if seed is not None or self._np_random is None:
                self._np_random = np.random.default_rng(seed)
            return None, {}

        def step(self, action: Any) -> tuple[Any, float, bool, bool, dict[str, Any]]:
            raise NotImplementedError

        def render(self) -> Any:
            return None

        def close(self) -> None:
            return None
