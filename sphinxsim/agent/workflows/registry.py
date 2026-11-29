"""Registry of pluggable AgentCAE workflow families and their capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .base import WorkflowCapabilitySpec, WorkflowDriver


@dataclass(frozen=True)
class WorkflowRegistration:
    """Registered metadata and factory for one workflow kind."""

    workflow_kind: str
    capability: WorkflowCapabilitySpec
    driver_factory: Callable[..., WorkflowDriver]


class WorkflowRegistryError(KeyError):
    """Raised when an unknown or duplicate workflow kind is referenced."""


class WorkflowRegistry:
    """Discoverable catalog of deterministic CAE workflow drivers."""

    def __init__(self) -> None:
        self._entries: dict[str, WorkflowRegistration] = {}

    def register(self, registration: WorkflowRegistration) -> None:
        kind = registration.workflow_kind
        if kind != registration.capability.workflow_kind:
            raise ValueError(
                "WorkflowRegistration workflow_kind must match capability.workflow_kind"
            )
        if kind in self._entries:
            raise WorkflowRegistryError(f"workflow kind already registered: {kind}")
        self._entries[kind] = registration

    def has(self, workflow_kind: str) -> bool:
        return workflow_kind in self._entries

    def get(self, workflow_kind: str) -> WorkflowRegistration:
        try:
            return self._entries[workflow_kind]
        except KeyError as exc:
            supported = ", ".join(sorted(self._entries)) or "none"
            raise WorkflowRegistryError(
                f"unknown workflow_kind {workflow_kind!r}; supported kinds: {supported}"
            ) from exc

    def kinds(self) -> tuple[str, ...]:
        return tuple(self._entries.keys())

    def export_capabilities(self) -> dict[str, dict[str, Any]]:
        return {
            kind: entry.capability.model_dump(mode="json")
            for kind, entry in self._entries.items()
        }


def build_default_workflow_registry() -> WorkflowRegistry:
    """Construct the built-in AgentCAE workflow registry."""
    from functools import partial

    from .calibration_driver import (
        CALIBRATION_WORKFLOW_CAPABILITY,
        OPTIMIZATION_WORKFLOW_CAPABILITY,
        SWEEP_WORKFLOW_CAPABILITY,
        CalibrationWorkflowDriver,
    )
    from .rl_driver import RL_WORKFLOW_CAPABILITY, RLWorkflowDriver

    registry = WorkflowRegistry()
    registry.register(
        WorkflowRegistration(
            workflow_kind="calibration",
            capability=CALIBRATION_WORKFLOW_CAPABILITY,
            driver_factory=CalibrationWorkflowDriver,
        )
    )
    registry.register(
        WorkflowRegistration(
            workflow_kind="optimization",
            capability=OPTIMIZATION_WORKFLOW_CAPABILITY,
            driver_factory=partial(
                CalibrationWorkflowDriver,
                workflow_kind="optimization",
            ),
        )
    )
    registry.register(
        WorkflowRegistration(
            workflow_kind="sweep",
            capability=SWEEP_WORKFLOW_CAPABILITY,
            driver_factory=partial(
                CalibrationWorkflowDriver,
                workflow_kind="sweep",
            ),
        )
    )
    registry.register(
        WorkflowRegistration(
            workflow_kind="rl",
            capability=RL_WORKFLOW_CAPABILITY,
            driver_factory=RLWorkflowDriver,
        )
    )
    return registry
