"""Declarative action, observation, reward, and environment schemas for SPHinXsim RL."""

from __future__ import annotations

from enum import Enum
import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from sphinxsim.agent.calibration import ParameterPatchTarget
from sphinxsim.agent.time_series_extractors import TimeSeriesReduction


class ActionChannelSpec(BaseModel):
    """Maps one normalized [-1, 1] RL action component to a bounded physical control."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    lower_bound: float
    upper_bound: float
    unit: str = Field(default="dimensionless", min_length=1, max_length=64)
    mode: Literal["config_patch", "simbody_force", "simbody_torque", "custom"] = "config_patch"
    patch_target: ParameterPatchTarget | None = None
    body_name: str | None = None
    component: int = Field(default=0, ge=0, le=2)

    @model_validator(mode="after")
    def _validate_channel(self) -> "ActionChannelSpec":
        if not math.isfinite(self.lower_bound) or not math.isfinite(self.upper_bound):
            raise ValueError("action bounds must be finite")
        if self.lower_bound >= self.upper_bound:
            raise ValueError("action lower_bound must be smaller than upper_bound")
        if self.mode == "config_patch" and self.patch_target is None:
            raise ValueError("config_patch action channel requires patch_target")
        if self.mode in {"simbody_force", "simbody_torque"} and not self.body_name:
            raise ValueError(f"{self.mode} action channel requires body_name")
        return self

    def denormalize(self, normalized: float) -> float:
        clipped = min(max(float(normalized), -1.0), 1.0)
        return float(self.lower_bound + 0.5 * (clipped + 1.0) * (self.upper_bound - self.lower_bound))

    def normalize(self, physical: float) -> float:
        clipped = min(max(float(physical), self.lower_bound), self.upper_bound)
        return float(2.0 * (clipped - self.lower_bound) / (self.upper_bound - self.lower_bound) - 1.0)


class ObservationChannelSpec(BaseModel):
    """Declarative extraction of one scalar observation component."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    source: Literal[
        "vtp_position",
        "dat_series",
        "simbody_state",
        "simulation_time",
        "previous_action",
        "step_fraction",
    ]
    body_name: str | None = None
    component_index: int = Field(default=0, ge=0, le=5)
    position_reduction: Literal["minimum", "maximum", "span"] = "maximum"
    file_pattern: str | None = Field(default=None, max_length=200)
    column: str | int = 1
    series_reduction: TimeSeriesReduction = TimeSeriesReduction.FINAL
    state_field: Literal[
        "position_x",
        "position_y",
        "position_z",
        "velocity_x",
        "velocity_y",
        "velocity_z",
        "angular_velocity_z",
    ] = "position_x"
    action_index: int = Field(default=0, ge=0, le=31)
    lower_bound: float = -1e6
    upper_bound: float = 1e6
    scale: float = 1.0
    offset: float = 0.0
    initial_value: float = 0.0
    unit: str = Field(default="dimensionless", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _validate_channel(self) -> "ObservationChannelSpec":
        if not math.isfinite(self.lower_bound) or not math.isfinite(self.upper_bound):
            raise ValueError("observation bounds must be finite")
        if self.lower_bound >= self.upper_bound:
            raise ValueError("observation lower_bound must be smaller than upper_bound")
        if not math.isfinite(self.scale) or self.scale == 0.0 or not math.isfinite(self.offset):
            raise ValueError("observation scale/offset must be finite and non-zero")
        if not math.isfinite(self.initial_value):
            raise ValueError("observation initial_value must be finite")
        if self.source in {"vtp_position", "simbody_state"} and not self.body_name:
            raise ValueError(f"{self.source} observation requires body_name")
        if self.source == "dat_series":
            if not self.file_pattern:
                raise ValueError("dat_series observation requires file_pattern")
            if "/" in self.file_pattern or "\\" in self.file_pattern or ".." in self.file_pattern:
                raise ValueError("dat_series file_pattern must be a basename pattern")
        return self


class RewardTermKind(str, Enum):
    TARGET_L1 = "target_l1"
    TARGET_L2 = "target_l2"
    MINIMIZE = "minimize"
    MAXIMIZE = "maximize"
    ACTION_L2_PENALTY = "action_l2_penalty"
    ACTION_SMOOTHNESS_PENALTY = "action_smoothness_penalty"
    ALIVE_BONUS = "alive_bonus"


class RewardTermSpec(BaseModel):
    """Safe declarative reward term; no arbitrary Python expression is allowed."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    kind: RewardTermKind
    observation_name: str | None = None
    target_value: float = 0.0
    weight: float = Field(default=1.0, gt=0.0)

    @model_validator(mode="after")
    def _validate_term(self) -> "RewardTermSpec":
        if not math.isfinite(self.target_value) or not math.isfinite(self.weight):
            raise ValueError("reward target_value and weight must be finite")
        needs_obs = self.kind in {
            RewardTermKind.TARGET_L1,
            RewardTermKind.TARGET_L2,
            RewardTermKind.MINIMIZE,
            RewardTermKind.MAXIMIZE,
        }
        if needs_obs and not self.observation_name:
            raise ValueError(f"reward term {self.kind.value} requires observation_name")
        return self


class TerminationRuleSpec(BaseModel):
    """Early episode termination condition based on an extracted observation."""

    model_config = ConfigDict(extra="forbid")

    observation_name: str = Field(..., min_length=1)
    min_allowed: float | None = None
    max_allowed: float | None = None
    terminal_penalty: float = 0.0

    @model_validator(mode="after")
    def _validate_rule(self) -> "TerminationRuleSpec":
        if self.min_allowed is None and self.max_allowed is None:
            raise ValueError("termination rule requires min_allowed and/or max_allowed")
        if (
            self.min_allowed is not None
            and self.max_allowed is not None
            and self.min_allowed >= self.max_allowed
        ):
            raise ValueError("min_allowed must be smaller than max_allowed")
        if not math.isfinite(self.terminal_penalty):
            raise ValueError("terminal_penalty must be finite")
        return self


class RLEnvSpec(BaseModel):
    """Complete data-only specification of a SPHinXsim Gymnasium environment."""

    model_config = ConfigDict(extra="forbid")

    env_id: str = Field(default="sphinxsim_rl_env", pattern=r"^[A-Za-z0-9_-]+$")
    description: str = Field(default="SPHinXsim Gymnasium RL environment", min_length=1)
    baseline_config_path: str | None = None
    template_id: str | None = None
    generation_description: str | None = None
    execution_mode: Literal["episodic", "step_by"] = "episodic"
    control_dt: float = Field(default=0.1, gt=0.0)
    max_steps: int = Field(default=1, ge=1, le=1000)
    actions: list[ActionChannelSpec] = Field(..., min_length=1, max_length=32)
    observations: list[ObservationChannelSpec] = Field(..., min_length=1, max_length=64)
    reward_terms: list[RewardTermSpec] = Field(..., min_length=1, max_length=32)
    termination_rules: list[TerminationRuleSpec] = Field(default_factory=list)
    failure_penalty: float = -100.0

    @model_validator(mode="after")
    def _validate_env(self) -> "RLEnvSpec":
        act_names = [a.name for a in self.actions]
        if len(act_names) != len(set(act_names)):
            raise ValueError("action channel names must be unique")
        obs_names = [o.name for o in self.observations]
        if len(obs_names) != len(set(obs_names)):
            raise ValueError("observation channel names must be unique")
        known_obs = set(obs_names)
        for obs in self.observations:
            if obs.source == "previous_action" and obs.action_index >= len(self.actions):
                raise ValueError(
                    f"previous_action index {obs.action_index} exceeds action dimension {len(self.actions)}"
                )
        for term in self.reward_terms:
            if term.observation_name and term.observation_name not in known_obs:
                raise ValueError(
                    f"reward term references unknown observation {term.observation_name!r}"
                )
        for rule in self.termination_rules:
            if rule.observation_name not in known_obs:
                raise ValueError(
                    f"termination rule references unknown observation {rule.observation_name!r}"
                )
        if not math.isfinite(self.control_dt) or not math.isfinite(self.failure_penalty):
            raise ValueError("control_dt and failure_penalty must be finite")
        return self


def evaluate_reward_terms(
    terms: list[RewardTermSpec],
    named_observations: dict[str, float],
    normalized_action: np.ndarray,
    previous_normalized_action: np.ndarray,
) -> tuple[float, dict[str, float]]:
    """Compute scalar step reward and per-term breakdown deterministically."""
    total = 0.0
    breakdown: dict[str, float] = {}
    for idx, term in enumerate(terms):
        label = term.name or f"{term.kind.value}_{idx + 1}"
        if term.kind == RewardTermKind.TARGET_L1:
            assert term.observation_name is not None
            diff = abs(named_observations[term.observation_name] - term.target_value)
            val = -term.weight * diff
        elif term.kind == RewardTermKind.TARGET_L2:
            assert term.observation_name is not None
            diff = named_observations[term.observation_name] - term.target_value
            val = -term.weight * (diff * diff)
        elif term.kind == RewardTermKind.MINIMIZE:
            assert term.observation_name is not None
            val = -term.weight * named_observations[term.observation_name]
        elif term.kind == RewardTermKind.MAXIMIZE:
            assert term.observation_name is not None
            val = term.weight * named_observations[term.observation_name]
        elif term.kind == RewardTermKind.ACTION_L2_PENALTY:
            val = -term.weight * float(np.mean(np.square(normalized_action)))
        elif term.kind == RewardTermKind.ACTION_SMOOTHNESS_PENALTY:
            val = -term.weight * float(
                np.mean(np.square(normalized_action - previous_normalized_action))
            )
        elif term.kind == RewardTermKind.ALIVE_BONUS:
            val = float(term.weight)
        else:  # pragma: no cover
            raise ValueError(f"unsupported reward term kind: {term.kind}")
        breakdown[label] = float(val)
        total += float(val)
    return float(total), breakdown
