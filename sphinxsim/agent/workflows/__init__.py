"""Generalized workflow registry, drivers, and durable LangGraph spine."""

from .base import (
    SharedCasePreflightMixin,
    WorkflowCapabilitySpec,
    WorkflowDriver,
    WorkflowStatus,
    WorkflowUnitDecision,
    WorkflowUnitStatus,
)
from .calibration_driver import (
    CALIBRATION_WORKFLOW_CAPABILITY,
    OPTIMIZATION_WORKFLOW_CAPABILITY,
    SWEEP_WORKFLOW_CAPABILITY,
    CalibrationWorkflowDriver,
)
try:
    from .graph import (
        DurableWorkflowGraph,
        DurableWorkflowGraphState,
        build_workflow_graph,
        open_sqlite_workflow_graph,
    )
except ModuleNotFoundError as _exc:
    if (_exc.name or "").split(".")[0] != "langgraph":
        raise
from .planner import resolve_workflow_kind
from .registry import (
    WorkflowRegistration,
    WorkflowRegistry,
    WorkflowRegistryError,
    build_default_workflow_registry,
)
from .rl_driver import (
    RL_WORKFLOW_CAPABILITY,
    MockSloshingRLPlanner,
    RLChunkIteration,
    RLPlanSummary,
    RLPlanner,
    RLWorkflowDefinition,
    RLWorkflowDriver,
    RLWorkflowResult,
    SpecFileRLPlanner,
    StructuredRLPlanner,
)


def __getattr__(name: str):
    if name in {
        "DurableWorkflowGraph",
        "DurableWorkflowGraphState",
        "build_workflow_graph",
        "open_sqlite_workflow_graph",
    }:
        raise ImportError(
            f"{name} requires 'langgraph'. Install optional extra with: pip install -e '.[agent]'"
        )
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CALIBRATION_WORKFLOW_CAPABILITY",
    "CalibrationWorkflowDriver",
    "DurableWorkflowGraph",
    "DurableWorkflowGraphState",
    "MockSloshingRLPlanner",
    "OPTIMIZATION_WORKFLOW_CAPABILITY",
    "RL_WORKFLOW_CAPABILITY",
    "RLChunkIteration",
    "RLPlanSummary",
    "RLPlanner",
    "RLWorkflowDefinition",
    "RLWorkflowDriver",
    "RLWorkflowResult",
    "SWEEP_WORKFLOW_CAPABILITY",
    "SharedCasePreflightMixin",
    "SpecFileRLPlanner",
    "StructuredRLPlanner",
    "WorkflowCapabilitySpec",
    "WorkflowDriver",
    "WorkflowRegistration",
    "WorkflowRegistry",
    "WorkflowRegistryError",
    "WorkflowStatus",
    "WorkflowUnitDecision",
    "WorkflowUnitStatus",
    "build_default_workflow_registry",
    "build_workflow_graph",
    "open_sqlite_workflow_graph",
    "resolve_workflow_kind",
]
