"""Generalized durable LangGraph state machine for pluggable AgentCAE workflows."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any, TypedDict

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..replanning import ReplanAction
from .base import WorkflowDriver, WorkflowStatus, WorkflowUnitDecision, WorkflowUnitStatus


class DurableWorkflowGraphState(TypedDict, total=False):
    """JSON-serializable state persisted across workflow nodes."""

    user_prompt: str
    workflow_id: str
    workflow_kind: str
    workflow_result: dict[str, Any]
    decision: dict[str, Any]
    approval: dict[str, Any]
    failed_node: str
    failed_candidate: float
    replan_count: int
    replan_decision: dict[str, Any]
    replan_route: str


class DurableWorkflowGraph:
    """Execute any registered WorkflowDriver with SQLite checkpoints and approval gates.

    Node names intentionally preserve ``draft_plan``, ``request_plan_approval``,
    ``prepare_case``, ``preview_case``, ``decide``, ``execute_candidate``, and
    ``replan`` so existing checkpoint inspection, progress displays, and
    ``interrupt_after`` hooks remain 100% compatible across workflow kinds.
    """

    def __init__(
        self,
        driver: WorkflowDriver,
        *,
        require_approval: bool = False,
        enable_replanning: bool = False,
    ) -> None:
        self.driver = driver
        self.require_approval = require_approval
        self.enable_replanning = enable_replanning

    def draft_plan(self, state: DurableWorkflowGraphState) -> DurableWorkflowGraphState:
        if "workflow_result" in state:
            return {}
        result = self.driver.draft_plan(
            state["user_prompt"],
            workflow_id=state["workflow_id"],
        )
        return {
            "workflow_kind": self.driver.workflow_kind,
            "workflow_result": self.driver.dump_state(result),
        }

    def request_plan_approval(
        self,
        state: DurableWorkflowGraphState,
    ) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        request_payload = self.driver.build_approval_request(result)
        response = interrupt(request_payload)
        approved = response is True or (
            isinstance(response, dict)
            and (
                response.get("approved") is True
                or response.get("action") == "approve"
            )
        )
        approval = {
            "approved": approved,
            "response": response if isinstance(response, dict) else {"value": response},
        }
        if approved:
            result = self.driver.approve_plan(result)
        else:
            label = (
                "calibration Plan"
                if self.driver.workflow_kind == "calibration"
                else f"{self.driver.workflow_kind} Plan"
            )
            result = self.driver.cancel(result, f"The user rejected the {label}.")
        return {
            "workflow_result": self.driver.dump_state(result),
            "approval": approval,
        }

    def prepare_case(
        self,
        state: DurableWorkflowGraphState,
    ) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        try:
            result = self.driver.prepare_case(result)
        except (OSError, ValueError, RuntimeError) as exc:
            result = self.driver.fail(result, str(exc))
        update: DurableWorkflowGraphState = {
            "workflow_result": self.driver.dump_state(result),
        }
        if self.driver.status_value(result) == WorkflowStatus.FAILED.value:
            update["failed_node"] = "prepare_case"
        return update

    def preview_case(
        self,
        state: DurableWorkflowGraphState,
    ) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        try:
            result = self.driver.preview_case(result)
        except (OSError, ValueError, RuntimeError) as exc:
            result = self.driver.fail(result, str(exc))
        update: DurableWorkflowGraphState = {
            "workflow_result": self.driver.dump_state(result),
        }
        if self.driver.status_value(result) == WorkflowStatus.FAILED.value:
            update["failed_node"] = "preview_case"
        return update

    def decide(self, state: DurableWorkflowGraphState) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        if self.driver.status_value(result) != WorkflowStatus.RUNNING.value:
            return {"workflow_result": self.driver.dump_state(result)}
        try:
            decision = self.driver.propose_next_unit(result)
        except (OSError, ValueError, RuntimeError) as exc:
            result = self.driver.fail(result, str(exc))
            return {
                "workflow_result": self.driver.dump_state(result),
                "failed_node": "decide",
            }
        return {
            "workflow_result": self.driver.dump_state(result),
            "decision": decision.model_dump(mode="json"),
        }

    def execute_candidate(
        self,
        state: DurableWorkflowGraphState,
    ) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        raw_decision = state.get("decision")
        if not isinstance(raw_decision, dict):
            result = self.driver.fail(
                result,
                "LangGraph unit execution requires a persisted decision object.",
            )
            return {"workflow_result": self.driver.dump_state(result)}
        try:
            decision = self._coerce_decision(raw_decision)
            result = self.driver.execute_unit(result, decision)
        except (OSError, ValueError, RuntimeError) as exc:
            result = self.driver.fail(result, str(exc))
            update: DurableWorkflowGraphState = {
                "workflow_result": self.driver.dump_state(result),
                "failed_node": "execute_candidate",
            }
            if raw_decision.get("candidate_value") is not None:
                update["failed_candidate"] = float(raw_decision["candidate_value"])
            return update
        return {"workflow_result": self.driver.dump_state(result)}

    def replan(self, state: DurableWorkflowGraphState) -> DurableWorkflowGraphState:
        result = self._load_state(state)
        if (
            not self.enable_replanning
            or self.driver.status_value(result) != WorkflowStatus.FAILED.value
        ):
            return {"replan_route": ReplanAction.STOP.value}
        count = int(state.get("replan_count", 0))
        result, decision_dict, route, applied_count = self.driver.replan_unit(
            result,
            dict(state),
            count,
        )
        return {
            "workflow_result": self.driver.dump_state(result),
            "replan_count": applied_count,
            "replan_decision": decision_dict,
            "replan_route": route,
        }

    def route_after_draft(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        if self.driver.status_value(result) != WorkflowStatus.RUNNING.value:
            return END
        return "request_plan_approval" if self.require_approval else "prepare_case"

    def route_after_plan_approval(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        if self.driver.status_value(result) == WorkflowStatus.RUNNING.value:
            return "prepare_case"
        return END

    def route_after_preparation(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        status = self.driver.status_value(result)
        if status == WorkflowStatus.FAILED.value and self.enable_replanning:
            return "replan"
        if status != WorkflowStatus.RUNNING.value:
            return END
        return "preview_case"

    def route_after_preview(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        status = self.driver.status_value(result)
        if status == WorkflowStatus.FAILED.value and self.enable_replanning:
            return "replan"
        if status != WorkflowStatus.RUNNING.value:
            return END
        return "decide"

    def route_after_decision(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        status = self.driver.status_value(result)
        if status == WorkflowStatus.FAILED.value and self.enable_replanning:
            return "replan"
        if status != WorkflowStatus.RUNNING.value:
            return END
        decision = state.get("decision")
        if decision and decision.get("status") == WorkflowUnitStatus.NEXT.value:
            return "execute_candidate"
        return END

    def route_after_candidate(self, state: DurableWorkflowGraphState) -> str:
        result = self._load_state(state)
        status = self.driver.status_value(result)
        if status == WorkflowStatus.FAILED.value and self.enable_replanning:
            return "replan"
        if status != WorkflowStatus.RUNNING.value:
            return END
        return "decide"

    def route_after_replan(self, state: DurableWorkflowGraphState) -> str:
        route = state.get("replan_route")
        if route == ReplanAction.RETRY_CANDIDATE.value:
            return "execute_candidate"
        if route == ReplanAction.REVISE_PARAMETER_BOUNDS.value:
            return "decide"
        return END

    def _load_state(self, state: DurableWorkflowGraphState) -> Any:
        raw_result = state.get("workflow_result")
        if raw_result is None:
            raise ValueError("LangGraph state does not contain workflow_result")
        return self.driver.load_state(raw_result)

    @staticmethod
    def _coerce_decision(raw: dict[str, Any]) -> WorkflowUnitDecision:
        if "unit_index" in raw or "payload" in raw:
            return WorkflowUnitDecision.model_validate(raw)
        # Support legacy CalibrationDecision snapshots seamlessly.
        return WorkflowUnitDecision(
            status=WorkflowUnitStatus(raw["status"]),
            candidate_value=raw.get("candidate_value"),
            reason=raw.get("reason", ""),
        )

    def build(
        self,
        *,
        checkpointer: Any = None,
        interrupt_after: list[str] | None = None,
    ) -> Any:
        normalized_interrupts = None
        if interrupt_after is not None:
            normalized_interrupts = [
                "execute_candidate" if name == "execute_unit" else name
                for name in interrupt_after
            ]
        builder = StateGraph(DurableWorkflowGraphState)
        builder.add_node("draft_plan", self.draft_plan)
        builder.add_node("request_plan_approval", self.request_plan_approval)
        builder.add_node("prepare_case", self.prepare_case)
        builder.add_node("preview_case", self.preview_case)
        builder.add_node("decide", self.decide)
        builder.add_node("execute_candidate", self.execute_candidate)
        builder.add_node("replan", self.replan)
        builder.add_edge(START, "draft_plan")
        builder.add_conditional_edges("draft_plan", self.route_after_draft)
        builder.add_conditional_edges(
            "request_plan_approval",
            self.route_after_plan_approval,
        )
        builder.add_conditional_edges("prepare_case", self.route_after_preparation)
        builder.add_conditional_edges("preview_case", self.route_after_preview)
        builder.add_conditional_edges("decide", self.route_after_decision)
        builder.add_conditional_edges("execute_candidate", self.route_after_candidate)
        builder.add_conditional_edges("replan", self.route_after_replan)
        return builder.compile(
            checkpointer=checkpointer,
            interrupt_after=normalized_interrupts,
        )


def build_workflow_graph(
    driver: WorkflowDriver,
    *,
    checkpointer: Any = None,
    interrupt_after: list[str] | None = None,
    require_approval: bool = False,
    enable_replanning: bool = False,
) -> Any:
    return DurableWorkflowGraph(
        driver,
        require_approval=require_approval,
        enable_replanning=enable_replanning,
    ).build(
        checkpointer=checkpointer,
        interrupt_after=interrupt_after,
    )


@contextmanager
def open_sqlite_workflow_graph(
    driver: WorkflowDriver,
    database_path: str | Path,
    *,
    interrupt_after: list[str] | None = None,
    require_approval: bool = False,
    enable_replanning: bool = False,
):
    """Open a process-restart-safe workflow graph backed by SQLite checkpoints."""
    path = Path(database_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)
    serializer = JsonPlusSerializer(allowed_msgpack_modules=[])
    checkpointer = SqliteSaver(connection, serde=serializer)
    try:
        yield build_workflow_graph(
            driver,
            checkpointer=checkpointer,
            interrupt_after=interrupt_after,
            require_approval=require_approval,
            enable_replanning=enable_replanning,
        )
    finally:
        connection.close()
