"""Machine-readable capabilities exposed to future RAG and LLM planning."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .tools import ToolRegistry


class CapabilityRegistry(BaseModel):
    """Versioned description of currently implemented AgentCAE capabilities."""

    model_config = ConfigDict(extra="forbid")

    version: str
    tools: list[dict[str, Any]]
    simulation_dimensions: list[int]
    parameters: dict[str, dict[str, Any]]
    metrics: dict[str, dict[str, Any]]
    artifact_formats: dict[str, dict[str, Any]]
    workflows: dict[str, dict[str, Any]] = Field(default_factory=dict)


def build_capability_registry(tool_registry: ToolRegistry) -> CapabilityRegistry:
    """Build capabilities from tool schemas, workflow drivers, and domain support."""
    from .workflows.registry import build_default_workflow_registry

    return CapabilityRegistry(
        version="1.0",
        tools=tool_registry.export_capabilities(),
        simulation_dimensions=[2, 3],
        parameters={
            "friction_angle": {
                "tool": "set_friction_angle",
                "supported_materials": ["plastic_continuum"],
                "input_units": ["degree"],
                "storage_unit": "radian",
                "input_range": {"minimum": 0.0, "maximum_exclusive": 90.0},
            },
            "parameter_patch": {
                "tool": "apply_parameter_patch",
                "description": "Bounded scalar or vector config-path parameter mutation.",
                "supports_array_match": True,
                "supports_vector_index": True,
                "supports_affine_scale": True,
            },
        },
        metrics={
            "runout": {
                "tool": "analyze_runout",
                "outputs": ["initial_front", "final_front", "runout_extension"],
                "front_methods": ["maximum"],
                "initial_front_sources": ["bounding_box_geometry"],
                "geometry_representations": ["inline_bounds", "primitive_reference"],
                "direction": "normalized_2d_or_3d_vector",
                "unit": "m",
            },
            "time_series": {
                "tool": "analyze_result",
                "source": "dat_time_series",
                "reductions": ["initial", "final", "minimum", "maximum", "mean", "abs_maximum", "l2"],
            },
        },
        artifact_formats={
            "simulation_config": {"format": "json"},
            "particle_state": {
                "format": "vtp",
                "encoding": ["ascii"],
                "required_array": "Position",
            },
            "rl_policy_bundle": {
                "format": "directory",
                "files": ["policy_manifest.json", "policy_weights.npz", "env_spec.json", "config.json"],
            },
        },
        workflows=build_default_workflow_registry().export_capabilities(),
    )
