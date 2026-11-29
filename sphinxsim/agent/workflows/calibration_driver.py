"""Calibration workflow driver adapting DeterministicCalibrationWorkflow to WorkflowDriver."""

from __future__ import annotations

from typing import Any

from ..calibration import BoundedSearchPolicy, CalibrationDecisionStatus
from ..calibration_workflow import (
    CalibrationCommandAdapter,
    CalibrationPlanner,
    CalibrationWorkflowResult,
    CalibrationWorkflowStatus,
    DeterministicCalibrationWorkflow,
)
from ..executor import StaticPlanExecutor
from ..models import StepStatus, TaskStatus
from ..preview_review import PreviewReviewer
from ..replanning import (
    BoundedReplanningPolicy,
    ReplanAction,
    ReplanningContext,
    ReplanningDecision,
    ReplanningError,
    StructuredReplanner,
)
from ..store import AgentTaskStore, TaskNotFoundError
from ..tools import ToolRegistry
from .base import (
    WorkflowCapabilitySpec,
    WorkflowUnitDecision,
    WorkflowUnitStatus,
)


CALIBRATION_WORKFLOW_CAPABILITY = WorkflowCapabilitySpec(
    workflow_kind="calibration",
    description=(
        "Bounded iterative scalar or multi-parameter calibration targeting an "
        "extracted simulation metric within an explicit tolerance."
    ),
    unit_label="simulations",
    supports_approval=True,
    supports_visual_preflight=True,
    supports_replanning=True,
    supports_promote=True,
    details={
        "search_policies": [
            "bounded_monotonic_bisection",
            "coordinate_search",
            "nelder_mead",
            "grid_sweep",
        ],
        "supported_parameters": ["friction_angle", "parameter_patch"],
        "supported_metrics": [
            "runout_extension",
            "initial_front",
            "final_front",
            "declarative_position",
            "time_series",
        ],
    },
)

OPTIMIZATION_WORKFLOW_CAPABILITY = WorkflowCapabilitySpec(
    workflow_kind="optimization",
    description=(
        "Bounded scalar or multi-parameter simulation optimization (minimize, "
        "maximize, or target) using coordinate search or Nelder-Mead."
    ),
    unit_label="simulations",
    supports_approval=True,
    supports_visual_preflight=True,
    supports_replanning=True,
    supports_promote=True,
    details={
        "search_policies": [
            "coordinate_search",
            "nelder_mead",
            "bounded_monotonic_bisection",
        ],
        "supported_parameters": ["friction_angle", "parameter_patch"],
        "supported_metrics": [
            "runout_extension",
            "initial_front",
            "final_front",
            "declarative_position",
            "time_series",
        ],
    },
)

SWEEP_WORKFLOW_CAPABILITY = WorkflowCapabilitySpec(
    workflow_kind="sweep",
    description=(
        "Deterministic Cartesian grid sweep across scalar or multi-parameter "
        "simulation configurations."
    ),
    unit_label="simulations",
    supports_approval=True,
    supports_visual_preflight=True,
    supports_replanning=True,
    supports_promote=True,
    details={
        "search_policies": ["grid_sweep"],
        "supported_parameters": ["friction_angle", "parameter_patch"],
        "supported_metrics": [
            "runout_extension",
            "initial_front",
            "final_front",
            "declarative_position",
            "time_series",
        ],
    },
)


class CalibrationWorkflowDriver:
    """Adapter exposing DeterministicCalibrationWorkflow through WorkflowDriver."""

    workflow_kind = "calibration"

    def __init__(
        self,
        store: AgentTaskStore,
        planner: CalibrationPlanner,
        command_adapter: CalibrationCommandAdapter,
        *,
        workflow_kind: str = "calibration",
        search_policy: BoundedSearchPolicy | None = None,
        tool_registry: ToolRegistry | None = None,
        command_timeout: float | None = None,
        preview_reviewer: PreviewReviewer | None = None,
        replanner: StructuredReplanner | None = None,
        replanning_policy: BoundedReplanningPolicy | None = None,
    ) -> None:
        self.workflow_kind = workflow_kind
        self.store = store
        self.command_adapter = command_adapter
        self.workflow = DeterministicCalibrationWorkflow(
            store,
            planner,
            command_adapter,
            search_policy=search_policy,
            tool_registry=tool_registry,
            command_timeout=command_timeout,
            preview_reviewer=preview_reviewer,
        )
        self.replanner = replanner
        self.replanning_policy = replanning_policy or BoundedReplanningPolicy()

    def draft_plan(
        self,
        user_prompt: str,
        *,
        workflow_id: str | None = None,
    ) -> CalibrationWorkflowResult:
        result = self.workflow.draft_plan(user_prompt, workflow_id=workflow_id)
        if (
            self.workflow_kind in {"optimization", "sweep"}
            and result.definition.workflow_kind != self.workflow_kind
        ):
            result.definition.workflow_kind = self.workflow_kind  # type: ignore[assignment]
            self.workflow._save(result)
        return result

    def load(self, workflow_id: str) -> CalibrationWorkflowResult:
        return self.workflow.load(workflow_id)

    @staticmethod
    def dump_state(state: CalibrationWorkflowResult) -> dict[str, Any]:
        return state.model_dump(mode="json")

    @staticmethod
    def load_state(raw: dict[str, Any]) -> CalibrationWorkflowResult:
        cleaned = dict(raw)
        cleaned.pop("workflow_kind", None)
        return CalibrationWorkflowResult.model_validate(cleaned)

    @staticmethod
    def status_value(state: CalibrationWorkflowResult) -> str:
        return state.status.value

    @staticmethod
    def build_approval_request(state: CalibrationWorkflowResult) -> dict[str, Any]:
        calibration = state.definition.calibration
        parameter = calibration.parameter
        assert parameter is not None
        objective = calibration.objective
        payload: dict[str, Any] = {
            "action": "approve_calibration_plan",
            "workflow_id": state.workflow_id,
            "case_name": state.definition.case_name,
            "parameter_name": parameter.effective_name,
            "parameter_bounds": [parameter.lower_bound, parameter.upper_bound],
            "parameter_unit": parameter.unit,
            "target_metric": objective.metric_name,
            "target_value": objective.target_value,
            "target_tolerance": (
                objective.tolerance if objective.tolerance is not None else 0.0
            ),
            "maximum_simulations": calibration.maximum_iterations,
            "message": f"Approve the complete {state.definition.workflow_kind} Plan.",
        }
        if (
            len(calibration.parameter_list) > 1
            or objective.goal.value != "target"
            or state.definition.workflow_kind != "calibration"
        ):
            payload["workflow_kind"] = state.definition.workflow_kind
            payload["objective_goal"] = objective.goal.value
            payload["parameters"] = [
                {
                    "name": p.effective_name,
                    "bounds": [p.lower_bound, p.upper_bound],
                    "unit": p.unit,
                }
                for p in calibration.parameter_list
            ]
        return payload

    def approve_plan(self, state: CalibrationWorkflowResult) -> CalibrationWorkflowResult:
        return self.workflow.approve_plan(state)

    def cancel(
        self,
        state: CalibrationWorkflowResult,
        message: str,
    ) -> CalibrationWorkflowResult:
        return self.workflow.cancel(state, message)

    def fail(
        self,
        state: CalibrationWorkflowResult,
        message: str,
    ) -> CalibrationWorkflowResult:
        return self.workflow.fail(state, message)

    def prepare_case(self, state: CalibrationWorkflowResult) -> CalibrationWorkflowResult:
        return self.workflow.prepare_case(state)

    def preview_case(self, state: CalibrationWorkflowResult) -> CalibrationWorkflowResult:
        return self.workflow.preview_case(state)

    def propose_next_unit(
        self,
        state: CalibrationWorkflowResult,
    ) -> WorkflowUnitDecision:
        decision = self.workflow.propose_next(state)
        self.workflow.apply_decision(state, decision)
        mapped = {
            CalibrationDecisionStatus.NEXT: WorkflowUnitStatus.NEXT,
            CalibrationDecisionStatus.CONVERGED: WorkflowUnitStatus.CONVERGED,
            CalibrationDecisionStatus.EXHAUSTED: WorkflowUnitStatus.EXHAUSTED,
        }[decision.status]
        payload: dict[str, Any] = {}
        if decision.candidate_values is not None:
            payload["candidate_values"] = dict(decision.candidate_values)
        return WorkflowUnitDecision(
            status=mapped,
            unit_index=len(state.iterations) + 1,
            candidate_value=decision.candidate_value,
            payload=payload,
            reason=decision.reason,
        )

    def execute_unit(
        self,
        state: CalibrationWorkflowResult,
        decision: WorkflowUnitDecision,
    ) -> CalibrationWorkflowResult:
        cand_map = (
            decision.payload.get("candidate_values")
            if isinstance(decision.payload, dict)
            else None
        )
        if isinstance(cand_map, dict) and cand_map:
            self.workflow.execute_candidate(
                state,
                {str(k): float(v) for k, v in cand_map.items()},
            )
            return state
        candidate = decision.candidate_value
        if isinstance(candidate, bool) or not isinstance(candidate, (int, float)):
            raise ValueError(
                "LangGraph candidate execution requires a numeric candidate value."
            )
        self.workflow.execute_candidate(state, float(candidate))
        return state

    def replan_unit(
        self,
        state: CalibrationWorkflowResult,
        graph_state: dict[str, Any],
        replan_count: int,
    ) -> tuple[CalibrationWorkflowResult, dict[str, Any], str, int]:
        if self.replanner is None or state.status != CalibrationWorkflowStatus.FAILED:
            return state, {}, ReplanAction.STOP.value, replan_count
        context = ReplanningContext(
            workflow_id=state.workflow_id,
            failed_node=graph_state.get("failed_node", "unknown"),
            error_message=state.error_message or "Unknown workflow failure.",
            failure_kind=state.failure_kind,
            failed_candidate=graph_state.get("failed_candidate"),
            replan_attempt=replan_count + 1,
            maximum_replans=self.replanning_policy.maximum_replans,
            definition=state.definition,
            observations=[
                {
                    "parameter_value": item.parameter_value,
                    "metric_value": item.metric_value,
                }
                for item in state.iterations
            ],
        )
        if replan_count >= self.replanning_policy.maximum_replans:
            decision = ReplanningDecision(
                action=ReplanAction.STOP,
                reason="The maximum number of replanning attempts was reached.",
            )
        else:
            try:
                decision = self.replanner.replan(context)
                decision = self.replanning_policy.validate(context, decision)
            except (ReplanningError, ValueError) as exc:
                decision = ReplanningDecision(
                    action=ReplanAction.STOP,
                    reason=f"Replanning was rejected: {exc}",
                )

        record = {
            "attempt": context.replan_attempt,
            "failed_node": context.failed_node,
            "error_message": context.error_message,
            "failure_kind": context.failure_kind,
            "failed_candidate": context.failed_candidate,
            "decision": decision.model_dump(mode="json"),
        }
        self.workflow.record_replan(state, record)
        applied_count = replan_count + (1 if decision.action != ReplanAction.STOP else 0)
        if decision.action == ReplanAction.RETRY_CANDIDATE:
            self.workflow.resume_after_failure(state)
        elif decision.action == ReplanAction.REVISE_PARAMETER_BOUNDS:
            assert decision.lower_bound is not None
            assert decision.upper_bound is not None
            self.workflow.revise_parameter_bounds(
                state,
                lower_bound=decision.lower_bound,
                upper_bound=decision.upper_bound,
            )
        return state, decision.model_dump(mode="json"), decision.action.value, applied_count

    def build_service_status(self, state: CalibrationWorkflowResult, snapshot: Any):
        from ..service import AgentCAEAgentService

        return AgentCAEAgentService._status(state, snapshot)

    def build_report(
        self,
        state: CalibrationWorkflowResult,
        attempts: list[dict[str, Any]],
    ):
        from ..facade import AgentCAEReport

        report = AgentCAEReport.from_workflow(state)
        report.execution_attempts = attempts
        return report

    def recover_interrupted(self, workflow_id: str) -> None:
        result = self.workflow.load(workflow_id)
        task_id = f"{workflow_id}_iteration_{len(result.iterations) + 1:03d}"
        try:
            task = self.store.load_task(task_id)
            plan = self.store.load_active_plan(task_id)
            if task.status == TaskStatus.RUNNING and any(
                step.status == StepStatus.IN_PROGRESS for step in plan.steps
            ):
                StaticPlanExecutor(self.store, self.command_adapter).recover_interrupted(
                    task_id
                )
        except TaskNotFoundError:
            pass
