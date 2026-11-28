"""Durable LangGraph & SQLite orchestration for SPHinXsim Gymnasium RL workflows."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import json
import sqlite3
from typing import Any, Literal, Protocol, TypedDict
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from sphinxsim.rl.env import SPHinXsimEnv
from sphinxsim.rl.policies import (
    CrossEntropyMethodOptimizer,
    EpisodeTrajectory,
    LinearFeedbackPolicy,
    RandomPolicy,
    StepRecord,
    ZeroPolicy,
)
from sphinxsim.rl.spaces import (
    ActionChannelSpec,
    ObservationChannelSpec,
    RLEnvSpec,
    RewardTermKind,
    RewardTermSpec,
)
from sphinxsim.agent.calibration import ParameterPatchTarget
from .calibration_workflow import CalibrationWorkflowStatus
from .case_tools import CaseWorkspace
from .models import utc_now
from .preview_review import PreviewDecision, PreviewReviewer
from .service import AgentServiceError, AgentServiceStatus, CalibrationPlanSummary
from .store import AgentTaskStore


class RLWorkflowDefinition(BaseModel):
    """Validated planner or user specification for a durable RL workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_kind: Literal["rl"] = "rl"
    case_name: str = Field(
        default="rl_benchmark",
        min_length=1,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    body_name: str = Field(default="WaterBody", min_length=1)
    env: RLEnvSpec
    policy: Literal["cem", "cem_linear", "random", "zero"] = "cem"
    maximum_episodes: int = Field(default=6, ge=1, le=500)
    population_size: int = Field(default=4, ge=2, le=128)
    target_return: float | None = None
    seed: int = 0

    @model_validator(mode="after")
    def _validate_sources(self) -> "RLWorkflowDefinition":
        if not any(
            x is not None
            for x in (
                self.env.baseline_config_path,
                self.env.template_id,
                self.env.generation_description,
            )
        ):
            raise ValueError(
                "RLWorkflowDefinition.env requires baseline_config_path, template_id, or generation_description"
            )
        return self


class RLPlanner(Protocol):
    def plan(self, user_prompt: str) -> RLWorkflowDefinition: ...


class StaticRLPlanner:
    def __init__(self, definition: RLWorkflowDefinition | dict[str, Any]) -> None:
        self._definition = (
            definition
            if isinstance(definition, RLWorkflowDefinition)
            else RLWorkflowDefinition.model_validate(definition)
        )

    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
        return self._definition.model_copy(deep=True)


class MockRLWorkflowPlanner:
    """Deterministic mock planner producing a valid 2D column-collapse RL spec."""

    def __init__(self, *, maximum_episodes: int = 4) -> None:
        self.maximum_episodes = maximum_episodes

    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
        if not isinstance(user_prompt, str) or not user_prompt.strip():
            raise ValueError("user_prompt must not be empty")
        return RLWorkflowDefinition(
            case_name="column_collapse_rl",
            body_name="GranularBody",
            policy="cem",
            maximum_episodes=self.maximum_episodes,
            population_size=max(2, min(4, self.maximum_episodes)),
            target_return=-0.01,
            env=RLEnvSpec(
                env_id="column_collapse_rl_v0",
                description="Control granular friction angle to match target final x extent.",
                template_id="2d/column_collapse",
                execution_mode="episodic",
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
                            scale=float(np.pi / 180.0),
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
            ),
        )


class RLWorkflowResult(BaseModel):
    """Persisted state and trajectory history of a durable RL workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]+$")
    workflow_kind: Literal["rl"] = "rl"
    user_prompt: str
    definition: RLWorkflowDefinition
    status: CalibrationWorkflowStatus
    baseline_case_path: str
    case_prepared: bool = False
    preview_status: str = "pending"
    preview_fingerprint: str | None = None
    preview_attempts: list[dict[str, Any]] = Field(default_factory=list)
    plan_approved: bool = False
    approved_at: datetime | None = None
    episodes: list[EpisodeTrajectory] = Field(default_factory=list)
    iterations: list[dict[str, Any]] = Field(default_factory=list)
    cem_state: dict[str, Any] | None = None
    best_episode: int | None = None
    best_return: float | None = None
    best_physical_actions: dict[str, float] | None = None
    best_case_path: str | None = None
    best_output_dir: str | None = None
    error_message: str | None = None
    replan_history: list[dict[str, Any]] = Field(default_factory=list)
    failure_kind: str | None = None
    started_at: datetime
    finished_at: datetime | None = None

    @property
    def succeeded(self) -> bool:
        return self.status == CalibrationWorkflowStatus.CONVERGED


class DeterministicRLWorkflow:
    """Execute checkpointable Gymnasium RL episodes inside an AgentCAE workspace."""

    def __init__(
        self,
        store: AgentTaskStore,
        planner: RLPlanner,
        command_adapter: Any,
        *,
        project_root: str | Path | None = None,
        command_timeout: float | None = None,
        preview_reviewer: PreviewReviewer | None = None,
        step_simulator: Any = None,
    ) -> None:
        self.store = store
        self.planner = planner
        self.command_adapter = command_adapter
        self.project_root = Path(
            project_root or getattr(command_adapter, "cwd", Path.cwd())
        ).resolve()
        self.command_timeout = command_timeout
        self.preview_reviewer = preview_reviewer
        self.step_simulator = step_simulator

    def draft_plan(
        self,
        user_prompt: str,
        *,
        workflow_id: str | None = None,
    ) -> RLWorkflowResult:
        definition = self.planner.plan(user_prompt)
        identifier = workflow_id or f"rl_{uuid4().hex[:12]}"
        if not identifier or not identifier.replace("_", "").replace("-", "").isalnum():
            raise ValueError("workflow_id must contain only letters, digits, '_' or '-'")
        if self._result_path(identifier).exists():
            raise ValueError(f"RL workflow already exists: {identifier}")

        baseline = (
            self.store.root
            / "workflows"
            / identifier
            / "cases"
            / f"{definition.case_name}_baseline.json"
        ).resolve()

        cem_state = None
        act_dim = len(definition.env.actions)
        obs_dim = len(definition.env.observations)
        horizon = definition.env.max_steps
        if definition.policy == "cem":
            cem = CrossEntropyMethodOptimizer(
                horizon * act_dim,
                population_size=max(2, min(definition.population_size, definition.maximum_episodes)),
                seed=definition.seed,
            )
            cem_state = cem.to_state_dict()
        elif definition.policy == "cem_linear":
            cem = CrossEntropyMethodOptimizer(
                act_dim * obs_dim + act_dim,
                population_size=max(2, min(definition.population_size, definition.maximum_episodes)),
                seed=definition.seed,
            )
            cem_state = cem.to_state_dict()

        result = RLWorkflowResult(
            workflow_id=identifier,
            user_prompt=user_prompt,
            definition=definition,
            status=CalibrationWorkflowStatus.RUNNING,
            baseline_case_path=str(baseline),
            cem_state=cem_state,
            started_at=utc_now(),
        )
        self._save(result)
        return result

    def approve_plan(self, result: RLWorkflowResult) -> RLWorkflowResult:
        if result.status != CalibrationWorkflowStatus.RUNNING:
            raise ValueError("Plan approval requires a running workflow")
        result.plan_approved = True
        result.approved_at = utc_now()
        self._save(result)
        return result

    def prepare_case(self, result: RLWorkflowResult) -> RLWorkflowResult:
        if result.status != CalibrationWorkflowStatus.RUNNING:
            raise ValueError("case preparation requires a running workflow")
        if result.case_prepared:
            return result
        try:
            env_spec = result.definition.env
            dest = Path(result.baseline_case_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if env_spec.baseline_config_path:
                if hasattr(self.command_adapter, "prepare_case"):
                    self.command_adapter.prepare_case(env_spec.baseline_config_path, dest)
                else:
                    CaseWorkspace(self.store.root, source_root=self.project_root).prepare_case(
                        env_spec.baseline_config_path, dest
                    )
            elif env_spec.template_id:
                from sphinxsim.templates import init_template
                init_template(env_spec.template_id, dest, overwrite=True)
            elif env_spec.generation_description:
                gen = self.command_adapter.generate(
                    env_spec.generation_description,
                    dest,
                    timeout=self.command_timeout,
                )
                if not gen.succeeded:
                    return self.fail(result, gen.stderr.strip() or "RL case generation failed.")
            if not dest.is_file():
                return self.fail(result, "Baseline JSON was not created for RL workflow.")
            if self.command_adapter is not None and hasattr(self.command_adapter, "validate"):
                val = self.command_adapter.validate(dest, timeout=self.command_timeout)
                if not val.succeeded:
                    return self.fail(result, val.stderr.strip() or "Baseline validation failed.")
            result.case_prepared = True
            self._save(result)
            return result
        except Exception as exc:
            return self.fail(result, str(exc))

    def preview_case(self, result: RLWorkflowResult) -> RLWorkflowResult:
        if result.status != CalibrationWorkflowStatus.RUNNING:
            raise ValueError("visual preflight requires a running workflow")
        if result.preview_status in {"accepted", "skipped"}:
            return result
        if self.preview_reviewer is None or self.step_simulator is not None:
            result.preview_status = "skipped"
            self._save(result)
            return result
        preview_dir = self._result_path(result.workflow_id).parent / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        screenshot = preview_dir / "attempt_001.png"
        rendered = self.command_adapter.preview(
            result.baseline_case_path,
            with_particles=True,
            off_screen=True,
            screenshot_path=screenshot,
            timeout=self.command_timeout,
        )
        if not rendered.succeeded or not screenshot.is_file():
            result.failure_kind = "preview_render_error"
            return self.fail(result, rendered.stderr.strip() or "Preview did not create a screenshot.")
        review = self.preview_reviewer.review(
            screenshot,
            result.baseline_case_path,
            attempt=1,
            request=result.user_prompt,
        )
        result.preview_attempts.append(
            {
                "attempt": 1,
                "screenshot_path": str(screenshot),
                "review": review.model_dump(mode="json"),
            }
        )
        if review.decision == PreviewDecision.REJECT:
            result.preview_status = "rejected"
            result.failure_kind = "preview_rejected"
            return self.fail(result, review.summary)
        result.preview_status = "accepted"
        self._save(result)
        return result

    def propose_next(self, result: RLWorkflowResult) -> dict[str, Any]:
        if result.status != CalibrationWorkflowStatus.RUNNING:
            return {"status": result.status.value, "candidate_params": None}
        defn = result.definition
        if (
            defn.target_return is not None
            and result.best_return is not None
            and result.best_return >= defn.target_return
        ):
            result.status = CalibrationWorkflowStatus.CONVERGED
            result.finished_at = utc_now()
            self._save(result)
            return {"status": "converged", "candidate_params": None}
        if len(result.episodes) >= defn.maximum_episodes:
            result.status = (
                CalibrationWorkflowStatus.CONVERGED
                if defn.target_return is None and result.episodes
                else CalibrationWorkflowStatus.EXHAUSTED
            )
            result.finished_at = utc_now()
            self._save(result)
            return {"status": result.status.value, "candidate_params": None}

        candidate_params: list[float] | None = None
        if result.cem_state is not None:
            cem = CrossEntropyMethodOptimizer.from_state_dict(result.cem_state)
            candidate_params = [float(x) for x in cem.ask()]
        return {
            "status": "next",
            "episode": len(result.episodes) + 1,
            "candidate_params": candidate_params,
        }

    def execute_episode(
        self,
        result: RLWorkflowResult,
        candidate_params: list[float] | None = None,
    ) -> EpisodeTrajectory:
        if result.status != CalibrationWorkflowStatus.RUNNING:
            raise ValueError("episode execution requires a running RL workflow")
        ep_num = len(result.episodes) + 1
        defn = result.definition
        env_spec = defn.env.model_copy(
            update={"baseline_config_path": result.baseline_case_path, "template_id": None, "generation_description": None}
        )
        rl_ws = self._result_path(result.workflow_id).parent / "rl_env"
        env = SPHinXsimEnv(
            env_spec,
            project_root=self.project_root,
            workspace=rl_ws,
            command_adapter=self.command_adapter,
            step_simulator=self.step_simulator,
        )
        env._episode_index = ep_num - 1
        try:
            obs, _ = env.reset(seed=defn.seed + ep_num)
            act_dim = len(env_spec.actions)
            obs_dim = len(env_spec.observations)
            horizon = env_spec.max_steps
            rand_policy = RandomPolicy(act_dim, seed=defn.seed + ep_num)
            zero_policy = ZeroPolicy(act_dim)
            linear_ctrl = (
                LinearFeedbackPolicy(obs_dim, act_dim, candidate_params)
                if defn.policy == "cem_linear" and candidate_params is not None
                else None
            )

            steps: list[StepRecord] = []
            ep_return = 0.0
            last_info: dict[str, Any] = {}
            for step_idx in range(horizon):
                if defn.policy == "random":
                    action = rand_policy.act(obs, step_idx)
                elif defn.policy == "zero":
                    action = zero_policy.act(obs, step_idx)
                elif defn.policy == "cem":
                    assert candidate_params is not None
                    start = step_idx * act_dim
                    action = np.asarray(
                        candidate_params[start : start + act_dim], dtype=np.float32
                    )
                else:
                    assert linear_ctrl is not None
                    action = linear_ctrl.act(obs, step_idx)

                obs, reward, terminated, truncated, info = env.step(action)
                if info.get("solver_failed"):
                    result.failure_kind = "solver_process_error"
                    raise ValueError(info.get("error") or "RL episode step simulation failed")
                ep_return += float(reward)
                last_info = info
                steps.append(
                    StepRecord(
                        step=step_idx + 1,
                        time=float(info["time"]),
                        normalized_action=list(info["normalized_action"]),
                        physical_actions=dict(info["physical_actions"]),
                        observations=dict(info["named_observations"]),
                        reward=float(reward),
                        terminated=bool(terminated),
                        truncated=bool(truncated),
                    )
                )
                if terminated or truncated:
                    break
            ep_case_str = str(env.active_case_path) if env.active_case_path else result.baseline_case_path
            ep_out_str = str(env.active_output_dir) if env.active_output_dir else None
        finally:
            env.close()

        if result.cem_state is not None and candidate_params is not None:
            cem = CrossEntropyMethodOptimizer.from_state_dict(result.cem_state)
            cem.tell(candidate_params, ep_return)
            result.cem_state = cem.to_state_dict()

        traj = EpisodeTrajectory(
            episode=ep_num,
            episode_return=float(ep_return),
            steps=steps,
            case_path=ep_case_str,
            output_dir=ep_out_str,
            policy_parameters=candidate_params,
        )
        result.episodes.append(traj)

        phys_actions = dict(steps[-1].physical_actions) if steps else {}
        primary_val = next(iter(phys_actions.values()), 0.0)
        target_ret = defn.target_return if defn.target_return is not None else 0.0
        abs_err = max(0.0, float(target_ret - ep_return)) if defn.target_return is not None else 0.0
        result.iterations.append(
            {
                "iteration": ep_num,
                "parameter_value": float(primary_val),
                "parameter_values": phys_actions,
                "task_id": f"{result.workflow_id}_ep_{ep_num:03d}",
                "case_path": traj.case_path or result.baseline_case_path,
                "output_dir": traj.output_dir,
                "run_id": f"ep_{ep_num:03d}",
                "analysis_id": f"rl_eval_{ep_num:03d}",
                "metric_name": "episode_return",
                "metric_value": float(ep_return),
                "absolute_error": abs_err,
                "objective_loss": float(-ep_return),
            }
        )

        if result.best_return is None or ep_return > result.best_return:
            result.best_episode = ep_num
            result.best_return = float(ep_return)
            result.best_physical_actions = phys_actions
            result.best_case_path = traj.case_path or result.baseline_case_path
            result.best_output_dir = traj.output_dir

        self._save(result)
        return traj

    def execute(
        self,
        user_prompt: str,
        *,
        workflow_id: str | None = None,
    ) -> RLWorkflowResult:
        result = self.draft_plan(user_prompt, workflow_id=workflow_id)
        result = self.prepare_case(result)
        if result.status == CalibrationWorkflowStatus.RUNNING:
            result = self.preview_case(result)
        try:
            while result.status == CalibrationWorkflowStatus.RUNNING:
                decision = self.propose_next(result)
                if decision["status"] != "next":
                    return result
                self.execute_episode(result, decision.get("candidate_params"))
            return result
        except Exception as exc:
            return self.fail(result, str(exc))

    def fail(self, result: RLWorkflowResult, message: str) -> RLWorkflowResult:
        result.status = CalibrationWorkflowStatus.FAILED
        result.error_message = message
        result.finished_at = utc_now()
        self._save(result)
        return result

    def cancel(self, result: RLWorkflowResult, message: str) -> RLWorkflowResult:
        result.status = CalibrationWorkflowStatus.CANCELLED
        result.error_message = message
        result.finished_at = utc_now()
        self._save(result)
        return result

    def _result_path(self, workflow_id: str) -> Path:
        return self.store.root / "workflows" / workflow_id / "workflow.json"

    def _save(self, result: RLWorkflowResult) -> Path:
        control = getattr(self.command_adapter, "control_dir", None)
        if control and (control / "cancel.request").exists():
            result.status = CalibrationWorkflowStatus.CANCELLED
            result.error_message = "The user cancelled the workflow."
            result.failure_kind = "cancelled"
            result.finished_at = utc_now()
        path = self._result_path(result.workflow_id)
        self.store._atomic_write(path, result.model_dump_json(indent=2))
        if control:
            from types import SimpleNamespace
            from .run_manager import RunManager
            RunManager(SimpleNamespace(workspace=control.parent.parent)).event(
                result.workflow_id,
                "workflow_state",
                workflow_kind="rl",
                status=result.status.value,
                iterations=len(result.episodes),
                best_return=result.best_return,
                case_prepared=result.case_prepared,
                plan_approved=result.plan_approved,
            )
        return path

    def load(self, workflow_id: str) -> RLWorkflowResult:
        return RLWorkflowResult.model_validate_json(
            self._result_path(workflow_id).read_text(encoding="utf-8")
        )


class RLGraphState(TypedDict, total=False):
    user_prompt: str
    workflow_id: str
    workflow_result: dict[str, Any]
    decision: dict[str, Any]
    approval: dict[str, Any]


def build_rl_graph(
    workflow: DeterministicRLWorkflow,
    *,
    checkpointer: Any = None,
    interrupt_after: list[str] | None = None,
    require_approval: bool = False,
) -> Any:
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    def _result(state: RLGraphState) -> RLWorkflowResult:
        return RLWorkflowResult.model_validate(state["workflow_result"])

    def draft_plan(state: RLGraphState) -> RLGraphState:
        if "workflow_result" in state:
            return {}
        res = workflow.draft_plan(state["user_prompt"], workflow_id=state["workflow_id"])
        return {"workflow_result": res.model_dump(mode="json")}

    def request_plan_approval(state: RLGraphState) -> RLGraphState:
        res = _result(state)
        defn = res.definition
        act0 = defn.env.actions[0]
        response = interrupt(
            {
                "action": "approve_rl_plan",
                "workflow_kind": "rl",
                "workflow_id": res.workflow_id,
                "case_name": defn.case_name,
                "policy": defn.policy,
                "execution_mode": defn.env.execution_mode,
                "max_steps": defn.env.max_steps,
                "maximum_simulations": defn.maximum_episodes,
                "parameter_name": act0.name,
                "parameter_bounds": [act0.lower_bound, act0.upper_bound],
                "parameter_unit": act0.unit,
                "actions": [
                    {"name": a.name, "bounds": [a.lower_bound, a.upper_bound], "unit": a.unit}
                    for a in defn.env.actions
                ],
                "observations": [o.name for o in defn.env.observations],
                "target_metric": "episode_return",
                "target_value": defn.target_return if defn.target_return is not None else 0.0,
                "message": "Approve the complete RL workflow Plan.",
            }
        )
        approved = response is True or (
            isinstance(response, dict)
            and (response.get("approved") is True or response.get("action") == "approve")
        )
        if approved:
            res = workflow.approve_plan(res)
        else:
            res = workflow.cancel(res, "The user rejected the RL Plan.")
        return {
            "workflow_result": res.model_dump(mode="json"),
            "approval": {"approved": approved},
        }

    def prepare_case(state: RLGraphState) -> RLGraphState:
        res = workflow.prepare_case(_result(state))
        return {"workflow_result": res.model_dump(mode="json")}

    def preview_case(state: RLGraphState) -> RLGraphState:
        res = workflow.preview_case(_result(state))
        return {"workflow_result": res.model_dump(mode="json")}

    def decide(state: RLGraphState) -> RLGraphState:
        res = _result(state)
        decision = workflow.propose_next(res)
        return {
            "workflow_result": res.model_dump(mode="json"),
            "decision": decision,
        }

    def execute_candidate(state: RLGraphState) -> RLGraphState:
        res = _result(state)
        decision = state.get("decision") or {}
        try:
            workflow.execute_episode(res, decision.get("candidate_params"))
        except Exception as exc:
            res = workflow.fail(res, str(exc))
        return {"workflow_result": res.model_dump(mode="json")}

    def route_after_draft(state: RLGraphState) -> str:
        if _result(state).status != CalibrationWorkflowStatus.RUNNING:
            return END
        return "request_plan_approval" if require_approval else "prepare_case"

    def route_after_approval(state: RLGraphState) -> str:
        return "prepare_case" if _result(state).status == CalibrationWorkflowStatus.RUNNING else END

    def route_after_prepare(state: RLGraphState) -> str:
        return "preview_case" if _result(state).status == CalibrationWorkflowStatus.RUNNING else END

    def route_after_preview(state: RLGraphState) -> str:
        return "decide" if _result(state).status == CalibrationWorkflowStatus.RUNNING else END

    def route_after_decide(state: RLGraphState) -> str:
        res = _result(state)
        decision = state.get("decision") or {}
        if res.status == CalibrationWorkflowStatus.RUNNING and decision.get("status") == "next":
            return "execute_candidate"
        return END

    def route_after_candidate(state: RLGraphState) -> str:
        return "decide" if _result(state).status == CalibrationWorkflowStatus.RUNNING else END

    builder = StateGraph(RLGraphState)
    builder.add_node("draft_plan", draft_plan)
    builder.add_node("request_plan_approval", request_plan_approval)
    builder.add_node("prepare_case", prepare_case)
    builder.add_node("preview_case", preview_case)
    builder.add_node("decide", decide)
    builder.add_node("execute_candidate", execute_candidate)
    builder.add_edge(START, "draft_plan")
    builder.add_conditional_edges("draft_plan", route_after_draft)
    builder.add_conditional_edges("request_plan_approval", route_after_approval)
    builder.add_conditional_edges("prepare_case", route_after_prepare)
    builder.add_conditional_edges("preview_case", route_after_preview)
    builder.add_conditional_edges("decide", route_after_decide)
    builder.add_conditional_edges("execute_candidate", route_after_candidate)
    return builder.compile(checkpointer=checkpointer, interrupt_after=interrupt_after)


@contextmanager
def open_sqlite_rl_graph(
    workflow: DeterministicRLWorkflow,
    database_path: str | Path,
    *,
    interrupt_after: list[str] | None = None,
    require_approval: bool = False,
):
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite import SqliteSaver

    path = Path(database_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)
    serializer = JsonPlusSerializer(allowed_msgpack_modules=[])
    checkpointer = SqliteSaver(connection, serde=serializer)
    try:
        yield build_rl_graph(
            workflow,
            checkpointer=checkpointer,
            interrupt_after=interrupt_after,
            require_approval=require_approval,
        )
    finally:
        connection.close()


def plan_summary_from_rl(result: RLWorkflowResult) -> CalibrationPlanSummary:
    defn = result.definition
    act0 = defn.env.actions[0]
    src_desc = (
        defn.env.generation_description
        or f"RL environment {defn.env.env_id} ({defn.env.execution_mode}, policy={defn.policy})"
    )
    return CalibrationPlanSummary(
        workflow_kind="rl",
        case_name=defn.case_name,
        generation_description=src_desc,
        body_name=defn.body_name,
        parameter_name=act0.name,
        parameter_bounds=(act0.lower_bound, act0.upper_bound),
        parameter_unit=act0.unit,
        parameters=[
            {"name": a.name, "bounds": [a.lower_bound, a.upper_bound], "unit": a.unit}
            for a in defn.env.actions
        ],
        objective_goal="maximize",
        target_metric="episode_return",
        target_value=defn.target_return if defn.target_return is not None else 0.0,
        target_tolerance=0.0,
        target_unit="return",
        maximum_simulations=defn.maximum_episodes,
    )


class RLAgentService:
    """Service adapter exposing the exact same start/approve/resume/cancel/status API."""

    def __init__(
        self,
        store: AgentTaskStore,
        database_path: str | Path,
        planner: RLPlanner,
        command_adapter: Any,
        *,
        project_root: str | Path | None = None,
        command_timeout: float | None = None,
        require_approval: bool = True,
        interrupt_after: list[str] | None = None,
        preview_reviewer: PreviewReviewer | None = None,
        step_simulator: Any = None,
    ) -> None:
        self.store = store
        self.database_path = Path(database_path).resolve()
        self.workflow = DeterministicRLWorkflow(
            store,
            planner,
            command_adapter,
            project_root=project_root,
            command_timeout=command_timeout,
            preview_reviewer=preview_reviewer,
            step_simulator=step_simulator,
        )
        self.require_approval = require_approval
        self.interrupt_after = interrupt_after

    def _config(self, workflow_id: str) -> dict[str, dict[str, str]]:
        if not workflow_id:
            raise AgentServiceError("workflow_id is required")
        return {"configurable": {"thread_id": workflow_id}}

    def _open_graph(self):
        return open_sqlite_rl_graph(
            self.workflow,
            self.database_path,
            interrupt_after=self.interrupt_after,
            require_approval=self.require_approval,
        )

    def start(self, user_prompt: str, *, workflow_id: str | None = None) -> AgentServiceStatus:
        identifier = workflow_id or f"rl_{uuid4().hex[:12]}"
        with self._open_graph() as graph:
            graph.invoke({"user_prompt": user_prompt, "workflow_id": identifier}, self._config(identifier))
            return self._status_from_graph(identifier, graph)

    def approve(self, workflow_id: str) -> AgentServiceStatus:
        from langgraph.types import Command

        with self._open_graph() as graph:
            config = self._config(workflow_id)
            snapshot = graph.get_state(config)
            if not snapshot.interrupts:
                raise AgentServiceError("workflow is not awaiting approval")
            graph.invoke(Command(resume={"action": "approve"}), config)
            return self._status_from_graph(workflow_id, graph)

    def resume(self, workflow_id: str) -> AgentServiceStatus:
        with self._open_graph() as graph:
            config = self._config(workflow_id)
            result = self._load(workflow_id)
            snapshot = graph.get_state(config)
            if snapshot.interrupts:
                raise AgentServiceError("workflow is awaiting approval; use approve or cancel")
            if result.status != CalibrationWorkflowStatus.RUNNING or not snapshot.next:
                return self._status(result, snapshot)
            graph.invoke(None, config)
            return self._status_from_graph(workflow_id, graph)

    def cancel(self, workflow_id: str) -> AgentServiceStatus:
        from langgraph.types import Command

        with self._open_graph() as graph:
            config = self._config(workflow_id)
            snapshot = graph.get_state(config)
            result = self._load(workflow_id)
            if snapshot.interrupts:
                graph.invoke(Command(resume={"action": "reject"}), config)
            elif result.status == CalibrationWorkflowStatus.RUNNING:
                result = self.workflow.cancel(result, "The user cancelled the workflow.")
                graph.update_state(config, {"workflow_result": result.model_dump(mode="json")})
            return self._status_from_graph(workflow_id, graph)

    def status(self, workflow_id: str) -> AgentServiceStatus:
        with self._open_graph() as graph:
            return self._status_from_graph(workflow_id, graph)

    def _status_from_graph(self, workflow_id: str, graph) -> AgentServiceStatus:
        return self._status(self._load(workflow_id), graph.get_state(self._config(workflow_id)))

    @staticmethod
    def _status(result: RLWorkflowResult, snapshot) -> AgentServiceStatus:
        approval_request = None
        if snapshot.interrupts:
            val = snapshot.interrupts[0].value
            if isinstance(val, dict):
                approval_request = val
        next_nodes = list(snapshot.next)
        if approval_request is not None:
            phase = "awaiting_plan_approval"
        elif result.status != CalibrationWorkflowStatus.RUNNING:
            phase = result.status.value
        elif not result.case_prepared:
            phase = "plan_drafted"
        else:
            phase = "rl_training"

        best_param = (
            next(iter(result.best_physical_actions.values()), None)
            if result.best_physical_actions
            else None
        )
        target_ret = result.definition.target_return
        best_err = (
            max(0.0, float(target_ret - result.best_return))
            if (target_ret is not None and result.best_return is not None)
            else (0.0 if result.best_return is not None else None)
        )
        return AgentServiceStatus(
            workflow_id=result.workflow_id,
            workflow_kind="rl",
            status=result.status,
            phase=phase,
            plan_summary=plan_summary_from_rl(result),
            plan_approved=result.plan_approved,
            approved_at=result.approved_at,
            case_prepared=result.case_prepared,
            preview_status=result.preview_status,
            awaiting_approval=approval_request is not None,
            approval_request=approval_request,
            next_nodes=next_nodes,
            current_node=next_nodes[0] if next_nodes else None,
            iteration_count=len(result.episodes),
            replan_count=len(result.replan_history),
            target_metric="episode_return",
            target_value=target_ret if target_ret is not None else 0.0,
            best_parameter_value=best_param,
            best_parameter_values=result.best_physical_actions,
            best_metric_value=result.best_return,
            best_absolute_error=best_err,
            best_objective_loss=-result.best_return if result.best_return is not None else None,
            error_message=result.error_message,
        )

    def _load(self, workflow_id: str) -> RLWorkflowResult:
        try:
            return self.workflow.load(workflow_id)
        except (OSError, ValueError) as exc:
            raise AgentServiceError(f"workflow not found: {workflow_id}") from exc
