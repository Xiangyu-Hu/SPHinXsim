"""Typed calibration/optimization objectives and deterministic search contracts."""

from __future__ import annotations

import math
from enum import Enum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .tools import ToolRegistry, ToolRegistryError


class CalibrationError(ValueError):
    """Raised when a calibration/optimization contract or observation set is invalid."""


class Monotonicity(str, Enum):
    INCREASING = "increasing"
    DECREASING = "decreasing"


class ObjectiveGoal(str, Enum):
    TARGET = "target"
    MINIMIZE = "minimize"
    MAXIMIZE = "maximize"


class SearchPolicyKind(str, Enum):
    MONOTONIC_BRACKET = "monotonic_bracket"
    COORDINATE_SEARCH = "coordinate_search"
    NELDER_MEAD = "nelder_mead"
    GRID_SWEEP = "grid_sweep"


class CalibrationDecisionStatus(str, Enum):
    NEXT = "next"
    CONVERGED = "converged"
    EXHAUSTED = "exhausted"


class ParameterPatchTarget(BaseModel):
    """Deterministic config-path mutation target for generalized parameters."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(..., min_length=1, max_length=240)
    match: dict[str, Any] | None = None
    field_path: str | None = Field(default=None, max_length=240)
    index: int | None = Field(default=None, ge=0, le=15)
    scale: float = 1.0
    offset: float = 0.0

    @model_validator(mode="after")
    def validate_target(self) -> "ParameterPatchTarget":
        if not math.isfinite(self.scale) or self.scale == 0.0:
            raise ValueError("patch_target scale must be finite and non-zero")
        if not math.isfinite(self.offset):
            raise ValueError("patch_target offset must be finite")
        if self.match is not None and not self.match:
            raise ValueError("patch_target match dictionary must not be empty")
        if self.field_path is not None and not self.field_path.strip():
            raise ValueError("patch_target field_path must not be empty when provided")
        return self

    def storage_value(self, raw_value: float) -> float:
        return float(self.offset + self.scale * float(raw_value))


class ParameterSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    tool_name: str = Field(default="apply_parameter_patch", min_length=1)
    input_field: str = Field(default="value", min_length=1)
    lower_bound: float
    upper_bound: float
    unit: str = Field(..., min_length=1)
    patch_target: ParameterPatchTarget | None = None
    grid_points: int = Field(default=5, ge=2, le=64)

    @property
    def effective_name(self) -> str:
        return self.name or self.input_field

    @model_validator(mode="after")
    def validate_bounds(self) -> "ParameterSpec":
        if not math.isfinite(self.lower_bound) or not math.isfinite(self.upper_bound):
            raise ValueError("parameter bounds must be finite")
        if self.lower_bound >= self.upper_bound:
            raise ValueError("lower_bound must be smaller than upper_bound")
        if self.tool_name == "apply_parameter_patch" and self.patch_target is None:
            raise ValueError("apply_parameter_patch requires a patch_target definition")
        return self


class ObjectiveSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(default="analyze_result", min_length=1)
    metric_name: str = Field(..., min_length=1)
    goal: ObjectiveGoal = ObjectiveGoal.TARGET
    target_value: float = 0.0
    tolerance: float | None = Field(default=None, gt=0.0)
    unit: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_numbers(self) -> "ObjectiveSpec":
        if not math.isfinite(self.target_value):
            raise ValueError("target_value must be finite")
        if self.tolerance is not None and not math.isfinite(self.tolerance):
            raise ValueError("tolerance must be finite")
        if self.goal == ObjectiveGoal.TARGET and self.tolerance is None:
            raise ValueError("target objective goal requires a positive tolerance")
        return self

    def loss(self, metric_value: float) -> float:
        """Return a scalar loss where smaller is always better."""
        if self.goal == ObjectiveGoal.TARGET:
            return abs(metric_value - self.target_value)
        if self.goal == ObjectiveGoal.MINIMIZE:
            return float(metric_value)
        return float(-metric_value)

    def error_from_target(self, metric_value: float) -> float:
        if self.goal == ObjectiveGoal.TARGET:
            return abs(metric_value - self.target_value)
        return abs(metric_value - self.target_value) if self.tolerance is not None else 0.0

    def is_satisfied(self, metric_value: float) -> bool:
        if self.goal == ObjectiveGoal.TARGET:
            assert self.tolerance is not None
            return abs(metric_value - self.target_value) <= self.tolerance
        if self.tolerance is None:
            return False
        if self.goal == ObjectiveGoal.MINIMIZE:
            return metric_value <= self.target_value + self.tolerance
        return metric_value >= self.target_value - self.tolerance


class CalibrationSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calibration_id: str = Field(..., min_length=1, pattern=r"^[A-Za-z0-9_-]+$")
    parameter: ParameterSpec | None = None
    parameters: list[ParameterSpec] | None = None
    objective: ObjectiveSpec
    expected_monotonicity: Monotonicity | None = None
    search_policy: SearchPolicyKind | None = None
    maximum_iterations: int = Field(default=8, ge=2, le=200)

    @model_validator(mode="after")
    def validate_parameters_and_policy(self) -> "CalibrationSpec":
        if self.parameter is None and not self.parameters:
            raise ValueError("at least one parameter or parameters list is required")
        if self.parameters is not None:
            if not self.parameters:
                raise ValueError("parameters list must not be empty")
            names = [item.effective_name for item in self.parameters]
            if len(names) != len(set(names)):
                raise ValueError("parameter names must be unique")
            if self.parameter is None:
                self.parameter = self.parameters[0]
            elif self.parameter != self.parameters[0]:
                raise ValueError("parameter and parameters[0] must match when both are provided")

        effective_params = self.parameter_list
        if self.search_policy is None:
            if (
                self.expected_monotonicity is not None
                and len(effective_params) == 1
                and self.objective.goal == ObjectiveGoal.TARGET
            ):
                self.search_policy = SearchPolicyKind.MONOTONIC_BRACKET
            else:
                self.search_policy = SearchPolicyKind.COORDINATE_SEARCH

        if self.search_policy == SearchPolicyKind.MONOTONIC_BRACKET:
            if len(effective_params) != 1:
                raise ValueError("monotonic_bracket search supports exactly one parameter")
            if self.expected_monotonicity is None:
                raise ValueError("monotonic_bracket search requires expected_monotonicity")
            if self.objective.goal != ObjectiveGoal.TARGET:
                raise ValueError("monotonic_bracket search requires objective.goal='target'")
        return self

    @property
    def parameter_list(self) -> list[ParameterSpec]:
        if self.parameters:
            return list(self.parameters)
        assert self.parameter is not None
        return [self.parameter]

    def validate_tools(self, registry: ToolRegistry) -> None:
        """Check that referenced tools and fields exist in the Tool Registry."""
        try:
            registry.get(self.objective.tool_name)
            for param in self.parameter_list:
                parameter_tool = registry.get(param.tool_name)
                fields = parameter_tool.input_model.model_fields
                if param.input_field not in fields:
                    raise CalibrationError(
                        f"tool {param.tool_name!r} has no input field "
                        f"{param.input_field!r}"
                    )
        except ToolRegistryError as exc:
            raise CalibrationError(str(exc)) from exc


class CalibrationObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameter_value: float
    parameter_values: dict[str, float] | None = None
    metric_value: float
    run_id: str | None = None
    analysis_id: str | None = None

    @model_validator(mode="after")
    def validate_numbers(self) -> "CalibrationObservation":
        if not math.isfinite(self.parameter_value) or not math.isfinite(
            self.metric_value
        ):
            raise ValueError("observation values must be finite")
        if self.parameter_values is not None:
            for key, val in self.parameter_values.items():
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                    raise ValueError(f"observation parameter {key!r} must be finite")
        return self

    def vector_for(self, spec: CalibrationSpec) -> tuple[float, ...]:
        params = spec.parameter_list
        if len(params) == 1 and not self.parameter_values:
            return (float(self.parameter_value),)
        if not self.parameter_values:
            raise CalibrationError("multi-parameter observation requires parameter_values")
        return tuple(float(self.parameter_values[p.effective_name]) for p in params)


class CalibrationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: CalibrationDecisionStatus
    reason: str
    candidate_value: float | None = None
    candidate_values: dict[str, float] | None = None
    best_parameter_value: float | None = None
    best_parameter_values: dict[str, float] | None = None
    best_metric_value: float | None = None
    best_absolute_error: float | None = Field(default=None, ge=0.0)
    best_objective_loss: float | None = None


class SearchPolicy(Protocol):
    def propose_next(
        self,
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> CalibrationDecision: ...


class BoundedSearchPolicy:
    """Choose candidates by deterministic bracketing and midpoint refinement."""

    def propose_next(
        self,
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> CalibrationDecision:
        assert spec.parameter is not None
        self._validate_observations(spec, observations)
        best = self._best(spec, observations)

        if best is not None and spec.objective.tolerance is not None and best[2] <= spec.objective.tolerance:
            return self._decision(
                CalibrationDecisionStatus.CONVERGED,
                "An observation satisfies the objective tolerance.",
                best,
            )

        if len(observations) >= spec.maximum_iterations:
            return self._decision(
                CalibrationDecisionStatus.EXHAUSTED,
                "The maximum number of calibration iterations was reached.",
                best,
            )

        lower = spec.parameter.lower_bound
        upper = spec.parameter.upper_bound
        sampled = {observation.parameter_value for observation in observations}
        if lower not in sampled:
            return self._decision(
                CalibrationDecisionStatus.NEXT,
                "Sample the lower parameter bound to establish the response bracket.",
                best,
                lower,
            )
        if upper not in sampled:
            return self._decision(
                CalibrationDecisionStatus.NEXT,
                "Sample the upper parameter bound to establish the response bracket.",
                best,
                upper,
            )

        lower_bracket, upper_bracket = self._metric_bracket(spec, observations)
        candidate = (lower_bracket.parameter_value + upper_bracket.parameter_value) / 2.0
        if candidate in sampled:
            return self._decision(
                CalibrationDecisionStatus.EXHAUSTED,
                "The bounded search cannot produce a new floating-point candidate.",
                best,
            )
        return self._decision(
            CalibrationDecisionStatus.NEXT,
            "Refine the parameter interval with its midpoint.",
            best,
            candidate,
        )

    @staticmethod
    def _best(
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> tuple[float, float, float] | None:
        if not observations:
            return None
        observation = min(
            observations,
            key=lambda item: abs(item.metric_value - spec.objective.target_value),
        )
        return (
            observation.parameter_value,
            observation.metric_value,
            abs(item_diff := observation.metric_value - spec.objective.target_value),
        )

    @staticmethod
    def _decision(
        status: CalibrationDecisionStatus,
        reason: str,
        best: tuple[float, float, float] | None,
        candidate: float | None = None,
    ) -> CalibrationDecision:
        return CalibrationDecision(
            status=status,
            reason=reason,
            candidate_value=candidate,
            best_parameter_value=None if best is None else best[0],
            best_metric_value=None if best is None else best[1],
            best_absolute_error=None if best is None else best[2],
        )

    @staticmethod
    def _validate_observations(
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> None:
        assert spec.parameter is not None
        values = [observation.parameter_value for observation in observations]
        if len(values) != len(set(values)):
            raise CalibrationError("parameter observations must be unique")
        if any(
            value < spec.parameter.lower_bound
            or value > spec.parameter.upper_bound
            for value in values
        ):
            raise CalibrationError("parameter observation is outside the configured bounds")

        ordered = sorted(observations, key=lambda item: item.parameter_value)
        metrics = [observation.metric_value for observation in ordered]
        pairs = zip(metrics, metrics[1:])
        if spec.expected_monotonicity == Monotonicity.INCREASING:
            monotonic = all(left <= right for left, right in pairs)
        else:
            monotonic = all(left >= right for left, right in pairs)
        if not monotonic:
            raise CalibrationError(
                "observations violate the expected monotonic response"
            )

    @staticmethod
    def _metric_bracket(
        spec: CalibrationSpec,
        observations: list[CalibrationObservation],
    ) -> tuple[CalibrationObservation, CalibrationObservation]:
        target = spec.objective.target_value
        if spec.expected_monotonicity == Monotonicity.INCREASING:
            lower_side = [item for item in observations if item.metric_value < target]
            upper_side = [item for item in observations if item.metric_value > target]
        else:
            lower_side = [item for item in observations if item.metric_value > target]
            upper_side = [item for item in observations if item.metric_value < target]

        if not lower_side or not upper_side:
            raise CalibrationError(
                "the target metric is not bracketed by the sampled parameter bounds"
            )
        return (
            max(lower_side, key=lambda item: item.parameter_value),
            min(upper_side, key=lambda item: item.parameter_value),
        )
