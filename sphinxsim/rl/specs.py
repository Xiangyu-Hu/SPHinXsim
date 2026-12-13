"""Declarative, code-injection-free schemas for SPHinXsim Gymnasium environments."""

from __future__ import annotations

from enum import Enum
import hashlib
import json
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ActuatorKind(str, Enum):
    KINEMATIC_VELOCITY = "kinematic_velocity"
    SIMBODY_FORCE = "simbody_force"


class ActuatorChannelSpec(BaseModel):
    """One scalar control channel mapped onto a moving body's actuator."""

    model_config = ConfigDict(extra="forbid")

    actuator_id: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    kind: ActuatorKind = ActuatorKind.KINEMATIC_VELOCITY
    body_name: str = Field(..., min_length=1, max_length=200)
    component_index: int = Field(default=0, ge=0, le=3)
    lower_bound: float
    upper_bound: float
    max_delta_per_step: float | None = Field(default=None, gt=0.0)
    unit: str = Field(default="m/s", min_length=1, max_length=32)

    @model_validator(mode="after")
    def _validate_bounds(self) -> "ActuatorChannelSpec":
        if not (math.isfinite(self.lower_bound) and math.isfinite(self.upper_bound)):
            raise ValueError("actuator bounds must be finite")
        if self.upper_bound <= self.lower_bound:
            raise ValueError("actuator upper_bound must be greater than lower_bound")
        if self.max_delta_per_step is not None and not math.isfinite(
            self.max_delta_per_step
        ):
            raise ValueError("actuator max_delta_per_step must be finite")
        return self


class ObservationKind(str, Enum):
    BODY_DISPLACEMENT = "body_displacement"
    BODY_VELOCITY = "body_velocity"
    BODY_BOUNDS_MIN = "body_bounds_min"
    BODY_BOUNDS_MAX = "body_bounds_max"
    BODY_MAX_SPEED = "body_max_speed"
    OBSERVER_PROBE = "observer_probe"
    MECHANICAL_ENERGY = "mechanical_energy"
    NORMALIZED_TIME = "normalized_time"


class ObservationChannelSpec(BaseModel):
    """One scalar feature extracted from the simulator's observation snapshot."""

    model_config = ConfigDict(extra="forbid")

    channel_id: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    kind: ObservationKind
    source_name: str = Field(default="", max_length=200)
    component_index: int = Field(default=0, ge=0, le=64)
    offset: float = 0.0
    scale: float = Field(default=1.0, gt=0.0)
    clip_bounds: tuple[float, float] = (-10.0, 10.0)
    unit: str = Field(default="1", min_length=1, max_length=32)

    @model_validator(mode="after")
    def _validate_channel(self) -> "ObservationChannelSpec":
        if self.kind != ObservationKind.NORMALIZED_TIME and not self.source_name.strip():
            raise ValueError(f"{self.kind.value} observation requires source_name")
        if not (math.isfinite(self.offset) and math.isfinite(self.scale)):
            raise ValueError("observation offset and scale must be finite")
        lo, hi = self.clip_bounds
        if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
            raise ValueError("observation clip_bounds must be finite with low < high")
        return self


class RewardTermKind(str, Enum):
    MINIMIZE_ABS = "minimize_abs"
    MINIMIZE_L2 = "minimize_l2"
    TRACK_TARGET_ABS = "track_target_abs"
    TRACK_TARGET_L2 = "track_target_l2"
    ACTION_L2_PENALTY = "action_l2_penalty"
    ACTION_SMOOTHNESS_PENALTY = "action_smoothness_penalty"


class RewardTermSpec(BaseModel):
    """One allow-listed, data-only term in the step reward sum."""

    model_config = ConfigDict(extra="forbid")

    term_id: str = Field(..., pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    kind: RewardTermKind
    channel_id: str | None = None
    use_raw_value: bool = True
    target_value: float = 0.0
    scale: float = Field(default=1.0, gt=0.0)
    weight: float = Field(default=1.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_term(self) -> "RewardTermSpec":
        needs_channel = self.kind in {
            RewardTermKind.MINIMIZE_ABS,
            RewardTermKind.MINIMIZE_L2,
            RewardTermKind.TRACK_TARGET_ABS,
            RewardTermKind.TRACK_TARGET_L2,
        }
        if needs_channel and not self.channel_id:
            raise ValueError(f"{self.kind.value} reward term requires channel_id")
        if not needs_channel and self.channel_id is not None:
            raise ValueError(f"{self.kind.value} reward term must not set channel_id")
        if not all(
            math.isfinite(val) for val in (self.target_value, self.scale, self.weight)
        ):
            raise ValueError("reward term parameters must be finite")
        return self


class RewardSpec(BaseModel):
    """Deterministic scalar reward composition with non-finite state protection."""

    model_config = ConfigDict(extra="forbid")

    terms: list[RewardTermSpec] = Field(..., min_length=1, max_length=16)
    step_alive_bonus: float = 0.0
    divergence_penalty: float = Field(default=50.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_reward(self) -> "RewardSpec":
        ids = [item.term_id for item in self.terms]
        if len(ids) != len(set(ids)):
            raise ValueError("reward term_id values must be unique")
        if not (
            math.isfinite(self.step_alive_bonus)
            and math.isfinite(self.divergence_penalty)
        ):
            raise ValueError("reward bonuses and penalties must be finite")
        return self


class EpisodeSpec(BaseModel):
    """Decision horizon and physical step interval for one RL episode."""

    model_config = ConfigDict(extra="forbid")

    action_dt: float = Field(..., gt=0.0)
    max_steps: int = Field(..., ge=1, le=10000)
    warmup_time: float = Field(default=0.0, ge=0.0)
    reset_velocity_jitter: float = Field(default=0.0, ge=0.0, le=0.5)

    @model_validator(mode="after")
    def _validate_episode(self) -> "EpisodeSpec":
        if not all(
            math.isfinite(v)
            for v in (self.action_dt, self.warmup_time, self.reset_velocity_jitter)
        ):
            raise ValueError("episode timing parameters must be finite")
        return self

    @property
    def horizon_time(self) -> float:
        return self.warmup_time + self.action_dt * self.max_steps


class GymEnvSpec(BaseModel):
    """Complete, auditable Gymnasium environment specification for a SPHinXsim case."""

    model_config = ConfigDict(extra="forbid")

    env_id: str = Field(
        default="sloshing_suppression_2d",
        pattern=r"^[A-Za-z][A-Za-z0-9_-]*$",
    )
    description: str = Field(..., min_length=1, max_length=500)
    actuators: list[ActuatorChannelSpec] = Field(..., min_length=1, max_length=16)
    observations: list[ObservationChannelSpec] = Field(..., min_length=1, max_length=64)
    reward: RewardSpec
    episode: EpisodeSpec

    @model_validator(mode="after")
    def _validate_internal_references(self) -> "GymEnvSpec":
        act_ids = [item.actuator_id for item in self.actuators]
        if len(act_ids) != len(set(act_ids)):
            raise ValueError("actuator_id values must be unique")
        act_targets = [(item.kind, item.body_name, item.component_index) for item in self.actuators]
        if len(act_targets) != len(set(act_targets)):
            raise ValueError("duplicate actuator target (kind, body_name, component_index)")

        obs_ids = [item.channel_id for item in self.observations]
        if len(obs_ids) != len(set(obs_ids)):
            raise ValueError("observation channel_id values must be unique")

        obs_set = set(obs_ids)
        for term in self.reward.terms:
            if term.channel_id is not None and term.channel_id not in obs_set:
                raise ValueError(
                    f"reward term {term.term_id!r} references unknown observation "
                    f"channel {term.channel_id!r}"
                )
        return self

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def validate_against_config(self, config_payload: dict[str, Any]) -> None:
        """Verify that every actuator, body, observer, and energy source exists in config."""
        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.runtime.physics import check_config

        normalized, _ = check_config(config_payload)
        parsed = SimulationConfig.model_validate(normalized)
        dim = parsed._infer_spatial_dim()
        if dim not in (2, 3):
            raise ValueError("RL environment requires a 2D or 3D SimulationConfig")

        constraints_by_body: dict[str, set[str]] = {}
        for body in (*parsed.continuum_bodies, *parsed.solid_bodies):
            for constraint in body.constraints:
                constraints_by_body.setdefault(body.name, set()).add(constraint.type.value)
        for constraint in parsed.extra_constraints:
            constraints_by_body.setdefault(constraint.body_name, set()).add(
                constraint.type.value
            )

        for act in self.actuators:
            ctypes = constraints_by_body.get(act.body_name, set())
            if act.kind == ActuatorKind.KINEMATIC_VELOCITY:
                if "kinematic_controlled" not in ctypes:
                    raise ValueError(
                        f"actuator {act.actuator_id!r} requires a 'kinematic_controlled' "
                        f"body_constraint on body {act.body_name!r}"
                    )
                if act.component_index >= dim:
                    raise ValueError(
                        f"actuator {act.actuator_id!r} component_index {act.component_index} "
                        f"exceeds spatial dimension {dim}"
                    )
            elif act.kind == ActuatorKind.SIMBODY_FORCE:
                if "simbody" not in ctypes:
                    raise ValueError(
                        f"actuator {act.actuator_id!r} requires a 'simbody' "
                        f"body_constraint on body {act.body_name!r}"
                    )
                if act.component_index > dim:
                    raise ValueError(
                        f"actuator {act.actuator_id!r} component_index {act.component_index} "
                        f"exceeds force/torque dimension {dim + 1}"
                    )

        fluid_and_continuum = {b.name for b in parsed.fluid_bodies} | {
            b.name for b in parsed.continuum_bodies
        }
        all_bodies = fluid_and_continuum | {b.name for b in parsed.solid_bodies}
        observers_by_name = {ob.name: ob for ob in parsed.observers}
        energy_sources = {er.name for er in parsed.energy_recording} | {
            er.body for er in parsed.energy_recording
        }

        for obs in self.observations:
            if obs.kind == ObservationKind.NORMALIZED_TIME:
                continue
            if obs.kind in {
                ObservationKind.BODY_DISPLACEMENT,
                ObservationKind.BODY_VELOCITY,
            }:
                if obs.source_name not in all_bodies:
                    raise ValueError(
                        f"observation {obs.channel_id!r} references unknown body {obs.source_name!r}"
                    )
                if obs.component_index >= dim:
                    raise ValueError(
                        f"observation {obs.channel_id!r} component_index exceeds dimension {dim}"
                    )
            elif obs.kind in {
                ObservationKind.BODY_BOUNDS_MIN,
                ObservationKind.BODY_BOUNDS_MAX,
            }:
                if obs.source_name not in fluid_and_continuum:
                    raise ValueError(
                        f"observation {obs.channel_id!r} requires a fluid or continuum body, "
                        f"got {obs.source_name!r}"
                    )
                if obs.component_index >= dim:
                    raise ValueError(
                        f"observation {obs.channel_id!r} component_index exceeds dimension {dim}"
                    )
            elif obs.kind == ObservationKind.BODY_MAX_SPEED:
                if obs.source_name not in fluid_and_continuum:
                    raise ValueError(
                        f"observation {obs.channel_id!r} requires a fluid or continuum body"
                    )
                if obs.component_index != 0:
                    raise ValueError("body_max_speed observation requires component_index == 0")
            elif obs.kind == ObservationKind.OBSERVER_PROBE:
                ob = observers_by_name.get(obs.source_name)
                if ob is None:
                    raise ValueError(
                        f"observation {obs.channel_id!r} references unknown observer {obs.source_name!r}"
                    )
                per_point = dim if ob.variable.vector_type is not None else 1
                total_components = len(ob.positions) * per_point
                if obs.component_index >= total_components:
                    raise ValueError(
                        f"observation {obs.channel_id!r} component_index {obs.component_index} "
                        f"exceeds observer {obs.source_name!r} size {total_components}"
                    )
            elif obs.kind == ObservationKind.MECHANICAL_ENERGY:
                if obs.source_name not in energy_sources:
                    raise ValueError(
                        f"observation {obs.channel_id!r} references unknown energy_recording "
                        f"source {obs.source_name!r}"
                    )
                if obs.component_index != 0:
                    raise ValueError("mechanical_energy observation requires component_index == 0")


def default_sloshing_suppression_config() -> dict[str, Any]:
    """Embedded copy of the 2D sloshing suppression case for installed-wheel environments."""
    return {
        "characteristic_dimensions": [
            {"value": 1.0, "name": "Length", "hint": "geometries.primitives[name=TankInner].upper_bound"},
            {"value": 9.81, "name": "Gravity", "hint": "gravity"},
            {"value": 1000.0, "name": "Density", "hint": "fluid_bodies[name=WaterBody].material.density"},
        ],
        "simulation_type": "fluid_dynamics",
        "log_level": "warning",
        "geometries": {
            "global_resolution": {"particle_spacing": 0.03},
            "primitives": [
                {"name": "TankInner", "type": "bounding_box", "lower_bound": [0.0, 0.0], "upper_bound": [1.0, 0.6]},
                {"name": "WaterColumn", "type": "bounding_box", "lower_bound": [0.0, 0.0], "upper_bound": [0.42, 0.36]},
                {"name": "BaffleBox", "type": "box", "half_size": [0.045, 0.12], "transform": {"translation": [0.56, 0.14], "rotation_angle": 0.0}},
            ],
            "shapes": [
                {"name": "WaterBody", "type": "bounding_box", "primitive": "WaterColumn"},
                {"name": "ActiveBaffle", "type": "box", "primitive": "BaffleBox"},
                {"name": "WallBoundary", "type": "multipolygon", "polygons": [{"operation": "union", "type": "container_box", "inner_box": {"primitive": "TankInner"}, "thickness": 0.12}]},
            ],
        },
        "particle_generation": {
            "bodies": [{"name": "WaterBody"}, {"name": "ActiveBaffle", "solid_body": {}}, {"name": "WallBoundary", "solid_body": {}}],
            "relaxation_parameters": {"total_iterations": 200},
        },
        "fluid_bodies": [{"name": "WaterBody", "material": {"type": "weakly_compressible_fluid", "density": 1000.0}}],
        "solid_bodies": [
            {"name": "ActiveBaffle", "is_moving": True, "material": {"type": "rigid_body"}},
            {"name": "WallBoundary", "material": {"type": "rigid_body"}},
        ],
        "gravity": [0.0, -9.81],
        "extra_constraints": [
            {"body_name": "ActiveBaffle", "type": "kinematic_controlled", "velocity": [0.0, 0.0], "lower_offset_bound": [-0.12, 0.0], "upper_offset_bound": [0.22, 0.0]}
        ],
        "observers": [
            {"name": "WallPressureObserver", "observed_body": "WaterBody", "variable": {"real_type": "Pressure"}, "positions": [[0.98, 0.04], [0.98, 0.14], [0.02, 0.04]]},
            {"name": "WaveVelocityObserver", "observed_body": "WaterBody", "variable": {"vector_type": "Velocity"}, "positions": [[0.48, 0.06], [0.78, 0.06]]},
        ],
        "energy_recording": [{"name": "FluidMechanicalEnergy", "body": "WaterBody", "quantity": "TotalMechanicalEnergy", "gravity": [0.0, -9.81]}],
        "extra_state_recording": [
            {"name": "WaterBody", "variables": [{"real_type": ["Pressure"]}]},
            {"name": "ActiveBaffle", "variables": [{"vector_type": ["Velocity", "NormalDirection"]}]},
        ],
        "solver_parameters": {
            "end_time": 1.2,
            "output_interval": 0.1,
            "screen_interval": 500,
            "observation_interval": 50,
            "fluid_dynamics": {"acoustic_cfl": 0.6, "advection_cfl": 0.25, "particle_sort_frequency": 100},
        },
    }


def default_sloshing_suppression_env_spec(
    *,
    action_dt: float = 0.1,
    max_steps: int = 12,
) -> GymEnvSpec:
    """Return the reference 2D active-baffle sloshing suppression Gymnasium contract."""
    return GymEnvSpec(
        env_id="sloshing_suppression_2d",
        description=(
            "Control the horizontal velocity of ActiveBaffle in a 2D tank to damp "
            "sloshing mechanical energy and right-wall impact pressure."
        ),
        actuators=[
            ActuatorChannelSpec(
                actuator_id="baffle_vx",
                kind=ActuatorKind.KINEMATIC_VELOCITY,
                body_name="ActiveBaffle",
                component_index=0,
                lower_bound=-0.6,
                upper_bound=0.6,
                max_delta_per_step=0.4,
                unit="m/s",
            )
        ],
        observations=[
            ObservationChannelSpec(
                channel_id="baffle_dx",
                kind=ObservationKind.BODY_DISPLACEMENT,
                source_name="ActiveBaffle",
                component_index=0,
                scale=0.22,
                unit="m",
            ),
            ObservationChannelSpec(
                channel_id="baffle_vx_obs",
                kind=ObservationKind.BODY_VELOCITY,
                source_name="ActiveBaffle",
                component_index=0,
                scale=0.6,
                unit="m/s",
            ),
            ObservationChannelSpec(
                channel_id="right_wall_pressure",
                kind=ObservationKind.OBSERVER_PROBE,
                source_name="WallPressureObserver",
                component_index=0,
                scale=2500.0,
                unit="Pa",
            ),
            ObservationChannelSpec(
                channel_id="mid_wave_vx",
                kind=ObservationKind.OBSERVER_PROBE,
                source_name="WaveVelocityObserver",
                component_index=0,
                scale=2.0,
                unit="m/s",
            ),
            ObservationChannelSpec(
                channel_id="fluid_energy",
                kind=ObservationKind.MECHANICAL_ENERGY,
                source_name="FluidMechanicalEnergy",
                component_index=0,
                scale=300.0,
                unit="J",
            ),
            ObservationChannelSpec(
                channel_id="time_fraction",
                kind=ObservationKind.NORMALIZED_TIME,
                scale=1.0,
                clip_bounds=(0.0, 1.0),
                unit="1",
            ),
        ],
        reward=RewardSpec(
            terms=[
                RewardTermSpec(
                    term_id="damp_fluid_energy",
                    kind=RewardTermKind.MINIMIZE_ABS,
                    channel_id="fluid_energy",
                    scale=300.0,
                    weight=1.0,
                ),
                RewardTermSpec(
                    term_id="limit_wall_pressure",
                    kind=RewardTermKind.MINIMIZE_ABS,
                    channel_id="right_wall_pressure",
                    scale=2500.0,
                    weight=0.5,
                ),
                RewardTermSpec(
                    term_id="control_effort",
                    kind=RewardTermKind.ACTION_L2_PENALTY,
                    weight=0.05,
                ),
                RewardTermSpec(
                    term_id="control_smoothness",
                    kind=RewardTermKind.ACTION_SMOOTHNESS_PENALTY,
                    weight=0.02,
                ),
            ],
            divergence_penalty=50.0,
        ),
        episode=EpisodeSpec(
            action_dt=action_dt,
            max_steps=max_steps,
            warmup_time=0.0,
        ),
    )
