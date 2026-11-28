"""Built-in and auto-inferred RLEnvSpec presets for SPHinXsim."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Literal

from sphinxsim.agent.calibration import ParameterPatchTarget
from sphinxsim.agent.time_series_extractors import TimeSeriesReduction
from sphinxsim.config.migrations import migrate_legacy_configuration
from sphinxsim.config.schemas import SimulationConfig
from sphinxsim.runtime.physics import check_config
from .spaces import (
    ActionChannelSpec,
    ObservationChannelSpec,
    RLEnvSpec,
    RewardTermKind,
    RewardTermSpec,
)


def list_rl_presets() -> list[dict[str, str]]:
    return [
        {
            "name": "dambreak_baffle",
            "template": "project/2d_dambreak_baffle_rl",
            "description": "Fast 2D dam-break with controllable baffle gate minimizing downstream wall impact pressure.",
        },
        {
            "name": "column_collapse",
            "template": "2d/column_collapse",
            "description": "2D granular column collapse matching target final x runout extent.",
        },
    ]


def build_rl_preset_spec(
    preset: str,
    *,
    config_path: str | Path | None = None,
    execution_mode: Literal["episodic", "step_by"] | None = None,
) -> RLEnvSpec:
    key = preset.strip().lower()
    cfg_str = str(Path(config_path).resolve()) if config_path is not None else None
    if key in {"dambreak_baffle", "2d_dambreak_baffle_rl"}:
        mode = execution_mode or "episodic"
        action_spec = (
            ActionChannelSpec(
                name="baffle_force_y",
                lower_bound=-5.0,
                upper_bound=5.0,
                unit="N",
                mode="simbody_force",
                body_name="BaffleGate",
                component=1,
            )
            if mode == "step_by"
            else ActionChannelSpec(
                name="baffle_velocity_y",
                lower_bound=-0.25,
                upper_bound=0.35,
                unit="m/s",
                mode="config_patch",
                patch_target=ParameterPatchTarget(
                    path="body_constraints",
                    match={"body_name": "BaffleGate"},
                    field_path="velocity",
                    index=1,
                ),
            )
        )
        return RLEnvSpec(
            env_id="dambreak_baffle_rl_v0",
            description="Control 2D dam-break baffle gate motion to minimize peak downstream wall pressure.",
            baseline_config_path=cfg_str,
            template_id=None if cfg_str else "project/2d_dambreak_baffle_rl",
            execution_mode=mode,
            control_dt=0.3 if mode == "step_by" else 1.5,
            max_steps=5 if mode == "step_by" else 1,
            actions=[action_spec],
            observations=[
                ObservationChannelSpec(
                    name="peak_wall_pressure",
                    source="dat_series",
                    file_pattern="*FluidObserver*",
                    column=1,
                    series_reduction=TimeSeriesReduction.MAXIMUM,
                    lower_bound=-1e4,
                    upper_bound=1e5,
                    initial_value=0.0,
                    unit="Pa",
                ),
                ObservationChannelSpec(
                    name="water_front_x",
                    source="vtp_position",
                    body_name="WaterBody",
                    component_index=0,
                    position_reduction="maximum",
                    lower_bound=0.0,
                    upper_bound=5.0,
                    initial_value=1.0,
                    unit="m",
                ),
            ],
            reward_terms=[
                RewardTermSpec(
                    name="minimize_impact_pressure",
                    kind=RewardTermKind.MINIMIZE,
                    observation_name="peak_wall_pressure",
                    weight=1.0,
                ),
                RewardTermSpec(
                    name="control_effort",
                    kind=RewardTermKind.ACTION_L2_PENALTY,
                    weight=0.05,
                ),
            ],
        )

    if key == "column_collapse":
        return RLEnvSpec(
            env_id="column_collapse_rl_v0",
            description="Control 2D granular friction angle to match target final front 0.40 m.",
            baseline_config_path=cfg_str,
            template_id=None if cfg_str else "2d/column_collapse",
            execution_mode=execution_mode or "episodic",
            control_dt=0.8,
            max_steps=1,
            actions=[
                ActionChannelSpec(
                    name="friction_angle_deg",
                    lower_bound=5.0,
                    upper_bound=40.0,
                    unit="degree",
                    mode="config_patch",
                    patch_target=ParameterPatchTarget(
                        path="continuum_bodies",
                        match={"name": "GranularBody"},
                        field_path="material.friction_angle",
                        scale=math.pi / 180.0,
                    ),
                )
            ],
            observations=[
                ObservationChannelSpec(
                    name="final_x",
                    source="vtp_position",
                    body_name="GranularBody",
                    component_index=0,
                    position_reduction="maximum",
                    lower_bound=0.0,
                    upper_bound=2.0,
                    initial_value=0.2,
                    unit="m",
                )
            ],
            reward_terms=[
                RewardTermSpec(
                    name="runout_target",
                    kind=RewardTermKind.TARGET_L1,
                    observation_name="final_x",
                    target_value=0.40,
                    weight=1.0,
                )
            ],
        )

    raise ValueError(
        f"Unknown RL preset {preset!r}; available presets: "
        + ", ".join(p["name"] for p in list_rl_presets())
    )


def infer_rl_spec_from_config(
    config_path: str | Path,
    *,
    execution_mode: Literal["episodic", "step_by"] = "episodic",
) -> RLEnvSpec:
    """Derive a default validated RLEnvSpec from any loaded SimulationConfig."""
    resolved = Path(config_path).resolve()
    raw = migrate_legacy_configuration(json.loads(resolved.read_text(encoding="utf-8")))
    normalized, _ = check_config(raw)
    cfg = SimulationConfig.model_validate(normalized)

    primary_body = (
        cfg.fluid_bodies[0].name
        if cfg.fluid_bodies
        else cfg.continuum_bodies[0].name
        if cfg.continuum_bodies
        else cfg.solid_bodies[0].name
    )

    action: ActionChannelSpec | None = None
    for cb in raw.get("continuum_bodies", []):
        if isinstance(cb, dict) and isinstance(cb.get("material"), dict) and cb["material"].get("type") == "plastic_continuum":
            action = ActionChannelSpec(
                name="friction_angle_deg",
                lower_bound=5.0,
                upper_bound=40.0,
                unit="degree",
                mode="config_patch",
                patch_target=ParameterPatchTarget(
                    path="continuum_bodies",
                    match={"name": cb["name"]},
                    field_path="material.friction_angle",
                    scale=math.pi / 180.0,
                ),
            )
            break

    if action is None:
        for bc in raw.get("body_constraints", []):
            if isinstance(bc, dict) and bc.get("type") == "simbody" and isinstance(bc.get("velocity"), list) and len(bc["velocity"]) >= 2:
                v_y = float(bc["velocity"][1])
                span = max(0.2, abs(v_y))
                action = ActionChannelSpec(
                    name="constraint_velocity_y",
                    lower_bound=v_y - span,
                    upper_bound=v_y + span,
                    unit="m/s",
                    mode="config_patch",
                    patch_target=ParameterPatchTarget(
                        path="body_constraints",
                        match={"body_name": bc["body_name"]},
                        field_path="velocity",
                        index=1,
                    ),
                )
                break

    if action is None:
        for fbc in raw.get("fluid_boundary_conditions", []):
            if isinstance(fbc, dict) and fbc.get("type") == "emitter" and "inflow_speed" in fbc:
                spd = float(fbc["inflow_speed"])
                action = ActionChannelSpec(
                    name="inflow_speed",
                    lower_bound=max(0.05, 0.25 * spd),
                    upper_bound=max(1.0, 2.0 * spd),
                    unit="m/s",
                    mode="config_patch",
                    patch_target=ParameterPatchTarget(
                        path="fluid_boundary_conditions",
                        match={"body_name": fbc["body_name"], "type": "emitter"},
                        field_path="inflow_speed",
                    ),
                )
                break

    if action is None:
        end_t = float(raw.get("solver_parameters", {}).get("end_time", 1.0))
        action = ActionChannelSpec(
            name="end_time",
            lower_bound=max(0.01, 0.5 * end_t),
            upper_bound=max(0.05, 1.5 * end_t),
            unit="s",
            mode="config_patch",
            patch_target=ParameterPatchTarget(path="solver_parameters.end_time"),
        )

    obs_channels: list[ObservationChannelSpec] = [
        ObservationChannelSpec(
            name="front_x",
            source="vtp_position",
            body_name=primary_body,
            component_index=0,
            position_reduction="maximum",
            lower_bound=-1e4,
            upper_bound=1e4,
            initial_value=0.0,
            unit="m",
        )
    ]
    if raw.get("observers"):
        obs_name = raw["observers"][0]["name"]
        obs_channels.append(
            ObservationChannelSpec(
                name="observer_max",
                source="dat_series",
                file_pattern=f"*{obs_name}*",
                column=1,
                series_reduction=TimeSeriesReduction.MAXIMUM,
                lower_bound=-1e6,
                upper_bound=1e6,
                initial_value=0.0,
            )
        )

    end_time = float(raw.get("solver_parameters", {}).get("end_time", 1.0))
    return RLEnvSpec(
        env_id=f"{resolved.stem}_rl_v0",
        description=f"Auto-inferred Gymnasium RL environment for {resolved.name}",
        baseline_config_path=str(resolved),
        execution_mode=execution_mode,
        control_dt=end_time if execution_mode == "episodic" else max(0.05, end_time / 5.0),
        max_steps=1 if execution_mode == "episodic" else 5,
        actions=[action],
        observations=obs_channels,
        reward_terms=[
            RewardTermSpec(
                name="objective_term",
                kind=RewardTermKind.MINIMIZE,
                observation_name=obs_channels[-1].name,
                weight=1.0,
            ),
            RewardTermSpec(
                name="action_penalty",
                kind=RewardTermKind.ACTION_L2_PENALTY,
                weight=0.01,
            ),
        ],
    )
