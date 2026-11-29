"""Durable Gymnasium Reinforcement Learning workflow driver for AgentCAE."""

from __future__ import annotations

from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sphinxsim.rl.specs import (
    ActuatorKind,
    GymEnvSpec,
    ObservationKind,
    RewardTermKind,
    default_sloshing_suppression_env_spec,
)
from sphinxsim.rl.trainers import (
    RLAlgorithmSpec,
    create_rl_trainer,
    evaluate_passive_zero_policy,
)

from ..models import utc_now
from ..planner_context import PlannerContextBuilder
from ..preview_review import PreviewReviewer
from ..replanning import ReplanAction
from ..store import AgentTaskStore
from ..structured_planner import (
    StructuredPlannerClient,
    StructuredPlannerRequest,
    StructuredPlanningError,
)
from .base import (
    SharedCasePreflightMixin,
    WorkflowCapabilitySpec,
    WorkflowStatus,
    WorkflowUnitDecision,
    WorkflowUnitStatus,
)


RL_WORKFLOW_CAPABILITY = WorkflowCapabilitySpec(
    workflow_kind="rl",
    description=(
        "Closed-loop Gymnasium reinforcement-learning workflow that trains, "
        "checkpoints, evaluates, and exports feedback control policies on "
        "SPHinXsim physics simulations."
    ),
    unit_label="chunks",
    supports_approval=True,
    supports_visual_preflight=True,
    supports_replanning=True,
    supports_promote=True,
    details={
        "gymnasium_env_ids": [
            "SPHinXsim/Configured-v0",
            "SPHinXsim/SloshingSuppression2D-v0",
        ],
        "algorithms": ["cem", "numpy_ppo", "sb3_ppo", "sb3_sac"],
        "actuator_kinds": [item.value for item in ActuatorKind],
        "observation_kinds": [item.value for item in ObservationKind],
        "reward_term_kinds": [item.value for item in RewardTermKind],
    },
)

RL_PLANNER_SYSTEM_PROMPT = (
    "You are the RL workflow planning component of SPHinXsim AgentCAE. Return "
    "exactly one JSON object matching the supplied RLWorkflowDefinition schema. "
    "Use only allow-listed actuator kinds, observation kinds, reward term kinds, "
    "and RL algorithms. Never output Python code, shell commands, or arbitrary expressions."
)


class RLWorkflowDefinition(BaseModel):
    """Validated planner or spec-file contract for one Gymnasium RL workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_kind: Literal["rl"] = "rl"
    case_name: str = Field(
        default="2d_sloshing_suppression",
        min_length=1,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    source_config_path: str | None = (
        "project/simulation/2d_sloshing_suppression/config.json"
    )
    generation_description: str = Field(..., min_length=1)
    body_name: str = Field(default="WaterBody", min_length=1)
    env_spec: GymEnvSpec
    training: RLAlgorithmSpec = Field(default_factory=RLAlgorithmSpec)
    backend_mode: Literal["auto", "mock", "native"] = "auto"


class RLPlanSummary(BaseModel):
    """User-facing scientific contract summary for an RL workflow."""

    model_config = ConfigDict(extra="forbid")

    case_name: str
    generation_description: str
    body_name: str
    env_id: str
    algorithm: str
    actuator_names: list[str]
    observation_dim: int = Field(..., ge=1)
    action_dim: int = Field(..., ge=1)
    action_dt: float = Field(..., gt=0.0)
    max_steps_per_episode: int = Field(..., ge=1)
    total_episodes: int = Field(..., ge=1)
    episodes_per_chunk: int = Field(..., ge=1)
    target_return: float | None = None

    @classmethod
    def from_definition(cls, definition: RLWorkflowDefinition) -> "RLPlanSummary":
        return cls(
            case_name=definition.case_name,
            generation_description=definition.generation_description,
            body_name=definition.body_name,
            env_id=definition.env_spec.env_id,
            algorithm=definition.training.algorithm,
            actuator_names=[act.actuator_id for act in definition.env_spec.actuators],
            observation_dim=len(definition.env_spec.observations),
            action_dim=len(definition.env_spec.actuators),
            action_dt=definition.env_spec.episode.action_dt,
            max_steps_per_episode=definition.env_spec.episode.max_steps,
            total_episodes=definition.training.total_episodes,
            episodes_per_chunk=definition.training.episodes_per_chunk,
            target_return=definition.training.target_return,
        )


class RLChunkIteration(BaseModel):
    """Auditable persisted summary of one checkpointed RL training/eval chunk."""

    model_config = ConfigDict(extra="forbid")

    iteration: int = Field(..., ge=1)
    episodes_completed: int = Field(..., ge=1)
    train_mean_return: float
    eval_mean_return: float
    improvement_vs_baseline: float
    task_id: str
    case_path: str
    run_id: str
    eval_output_dir: str
    checkpoint_dir: str


class RLWorkflowResult(BaseModel):
    """Persisted truth of a Gymnasium RL workflow across restarts."""

    model_config = ConfigDict(extra="forbid")

    workflow_kind: Literal["rl"] = "rl"
    workflow_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]+$")
    user_prompt: str
    definition: RLWorkflowDefinition
    status: WorkflowStatus
    baseline_case_path: str
    case_prepared: bool = False
    preview_status: str = "pending"
    preview_fingerprint: str | None = None
    preview_attempts: list[dict[str, Any]] = Field(default_factory=list)
    plan_approved: bool = False
    approved_at: datetime | None = None
    baseline_return: float | None = None
    baseline_output_dir: str | None = None
    best_eval_return: float | None = None
    best_iteration: int | None = None
    best_policy_dir: str | None = None
    iterations: list[RLChunkIteration] = Field(default_factory=list)
    replan_history: list[dict[str, Any]] = Field(default_factory=list)
    failure_kind: str | None = None
    error_message: str | None = None
    started_at: datetime
    finished_at: datetime | None = None

    @property
    def succeeded(self) -> bool:
        return self.status in {WorkflowStatus.CONVERGED, WorkflowStatus.COMPLETED}

    @property
    def episodes_completed(self) -> int:
        return self.iterations[-1].episodes_completed if self.iterations else 0


class RLPlanner(Protocol):
    def plan(self, user_prompt: str) -> RLWorkflowDefinition: ...


class MockSloshingRLPlanner:
    """Deterministic RL planner for local evaluation and CI without external LLMs."""

    def __init__(
        self,
        *,
        algorithm: Literal["cem", "numpy_ppo"] = "cem",
        total_episodes: int = 12,
        episodes_per_chunk: int = 4,
        target_return: float | None = None,
        backend_mode: Literal["auto", "mock", "native"] | None = None,
    ) -> None:
        resolved_backend = backend_mode or (
            "native" if os.environ.get("SPHINXSIM_RUN_REAL_RL") == "1" else "mock"
        )
        self._definition = RLWorkflowDefinition(
            case_name="2d_sloshing_suppression",
            source_config_path="project/simulation/2d_sloshing_suppression/config.json",
            generation_description=(
                "Prepare a 2D tank sloshing simulation with a horizontally controlled "
                "rigid ActiveBaffle, wall pressure probes, and mechanical energy recording."
            ),
            body_name="WaterBody",
            env_spec=default_sloshing_suppression_env_spec(),
            training=RLAlgorithmSpec(
                algorithm=algorithm,
                seed=42,
                total_episodes=total_episodes,
                episodes_per_chunk=episodes_per_chunk,
                eval_episodes=1,
                target_return=target_return,
            ),
            backend_mode=resolved_backend,
        )

    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
        if not isinstance(user_prompt, str) or not user_prompt.strip():
            raise ValueError("user_prompt must not be empty")
        lowered = user_prompt.lower()
        planned = self._definition.model_copy(deep=True)
        if "ppo" in lowered:
            planned.training = planned.training.model_copy(update={"algorithm": "numpy_ppo"})
        return planned


class SpecFileRLPlanner:
    """Load an explicit RLWorkflowDefinition from user-supplied JSON."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._definition = RLWorkflowDefinition.model_validate(payload)

    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
        del user_prompt
        return self._definition.model_copy(deep=True)


class StructuredRLPlanner:
    """Structured-output LLM planner validated against RLWorkflowDefinition."""

    def __init__(
        self,
        context_builder: PlannerContextBuilder,
        client: StructuredPlannerClient,
    ) -> None:
        self.context_builder = context_builder
        self.client = client

    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
        context = self.context_builder.build(user_prompt)
        request = StructuredPlannerRequest(
            system_prompt=RL_PLANNER_SYSTEM_PROMPT,
            user_prompt=context.user_prompt,
            context=context,
            output_schema=RLWorkflowDefinition.model_json_schema(),
        )
        raw = self.client.complete_json(request)
        if not isinstance(raw, dict):
            raise StructuredPlanningError("structured RL planner must return a JSON object")
        try:
            return RLWorkflowDefinition.model_validate(raw)
        except ValidationError as exc:
            raise StructuredPlanningError(
                f"structured RL planner returned an invalid RLWorkflowDefinition: {exc}"
            ) from exc


class RLWorkflowDriver(SharedCasePreflightMixin):
    """Execute Gymnasium RL workflows inside AgentCAE's durable SQLite graph."""

    workflow_kind = "rl"

    def __init__(
        self,
        store: AgentTaskStore,
        planner: RLPlanner,
        command_adapter: Any,
        *,
        command_timeout: float | None = None,
        preview_reviewer: PreviewReviewer | None = None,
        maximum_preview_attempts: int = 2,
    ) -> None:
        self.store = store
        self.planner = planner
        self.command_adapter = command_adapter
        self.command_timeout = command_timeout
        self.preview_reviewer = preview_reviewer
        self.maximum_preview_attempts = maximum_preview_attempts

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
        if self.workflow_result_path(identifier).exists():
            raise ValueError(f"RL workflow already exists: {identifier}")

        baseline = (
            self.store.root
            / "workflows"
            / identifier
            / "cases"
            / f"{definition.case_name}_baseline.json"
        ).resolve()
        state = RLWorkflowResult(
            workflow_id=identifier,
            user_prompt=user_prompt,
            definition=definition,
            status=WorkflowStatus.RUNNING,
            baseline_case_path=str(baseline),
            started_at=utc_now(),
        )
        self._save(state)
        return state

    def load(self, workflow_id: str) -> RLWorkflowResult:
        return RLWorkflowResult.model_validate_json(
            self.workflow_result_path(workflow_id).read_text(encoding="utf-8")
        )

    @staticmethod
    def dump_state(state: RLWorkflowResult) -> dict[str, Any]:
        return state.model_dump(mode="json")

    @staticmethod
    def load_state(raw: dict[str, Any]) -> RLWorkflowResult:
        return RLWorkflowResult.model_validate(raw)

    @staticmethod
    def status_value(state: RLWorkflowResult) -> str:
        return state.status.value

    @staticmethod
    def build_approval_request(state: RLWorkflowResult) -> dict[str, Any]:
        summary = RLPlanSummary.from_definition(state.definition)
        return {
            "action": "approve_rl_plan",
            "workflow_kind": "rl",
            "workflow_id": state.workflow_id,
            "case_name": summary.case_name,
            "env_id": summary.env_id,
            "algorithm": summary.algorithm,
            "actuator_names": summary.actuator_names,
            "observation_dim": summary.observation_dim,
            "action_dim": summary.action_dim,
            "action_dt": summary.action_dt,
            "max_steps_per_episode": summary.max_steps_per_episode,
            "total_episodes": summary.total_episodes,
            "episodes_per_chunk": summary.episodes_per_chunk,
            "target_return": summary.target_return,
            "message": "Approve the complete Gymnasium RL training Plan.",
        }

    def approve_plan(self, state: RLWorkflowResult) -> RLWorkflowResult:
        if state.status != WorkflowStatus.RUNNING:
            raise ValueError("Plan approval requires a running workflow")
        if state.case_prepared:
            raise ValueError("Plan approval must happen before case preparation")
        state.plan_approved = True
        state.approved_at = utc_now()
        self._save(state)
        return state

    def cancel(self, state: RLWorkflowResult, message: str) -> RLWorkflowResult:
        state.status = WorkflowStatus.CANCELLED
        state.error_message = message
        state.finished_at = utc_now()
        self._save(state)
        return state

    def fail(self, state: RLWorkflowResult, message: str) -> RLWorkflowResult:
        state.status = WorkflowStatus.FAILED
        state.error_message = message
        state.finished_at = utc_now()
        self._save(state)
        return state

    def prepare_case(self, state: RLWorkflowResult) -> RLWorkflowResult:
        if state.status != WorkflowStatus.RUNNING:
            raise ValueError("case preparation requires a running workflow")
        if state.case_prepared:
            return state
        ok, err = self.prepare_baseline_case(
            workflow_id=state.workflow_id,
            baseline_case_path=state.baseline_case_path,
            source_config_path=state.definition.source_config_path,
            generation_description=state.definition.generation_description,
        )
        if not ok:
            state.failure_kind = "case_preparation_error"
            return self.fail(state, err or "RL baseline case preparation failed.")

        try:
            payload = json.loads(
                Path(state.baseline_case_path).read_text(encoding="utf-8")
            )
            state.definition.env_spec.validate_against_config(payload)
        except (OSError, ValueError) as exc:
            state.failure_kind = "env_spec_validation_error"
            return self.fail(state, f"GymEnvSpec validation against case failed: {exc}")

        state.case_prepared = True
        self._save(state)
        return state

    def preview_case(self, state: RLWorkflowResult) -> RLWorkflowResult:
        if state.status != WorkflowStatus.RUNNING:
            raise ValueError("visual preflight requires a running workflow")
        if not state.case_prepared:
            raise ValueError("visual preflight requires a prepared case")
        if state.preview_status in {"accepted", "skipped"}:
            return state
        # Skip native off-screen particle preview when running pure mock backend without a reviewer
        if state.definition.backend_mode == "mock" and self.preview_reviewer is None:
            state.preview_status = "skipped"
            state.preview_fingerprint = self.config_fingerprint(state.baseline_case_path)
            self._save(state)
            return state
        if state.definition.backend_mode == "mock" and not hasattr(
            self.command_adapter, "preview"
        ):
            state.preview_status = "skipped"
            state.preview_fingerprint = self.config_fingerprint(state.baseline_case_path)
            self._save(state)
            return state

        status, fp, fkind, err = self.run_visual_preflight(
            workflow_id=state.workflow_id,
            baseline_case_path=state.baseline_case_path,
            user_prompt=state.user_prompt,
            generation_description=state.definition.generation_description,
            preview_attempts=state.preview_attempts,
            on_attempt_recorded=lambda: self._save(state),
        )
        if err is not None:
            # In mock RL mode without compiled bindings/VTK, gracefully skip preview if render unavailable
            if state.definition.backend_mode == "mock" and fkind == "preview_render_error":
                state.preview_status = "skipped"
                state.preview_fingerprint = self.config_fingerprint(
                    state.baseline_case_path
                )
                self._save(state)
                return state
            state.preview_status = status
            state.failure_kind = fkind
            return self.fail(state, err)

        state.preview_status = status
        state.preview_fingerprint = fp
        self._save(state)
        return state

    def propose_next_unit(self, state: RLWorkflowResult) -> WorkflowUnitDecision:
        if state.status != WorkflowStatus.RUNNING:
            raise ValueError("next RL unit decision requires a running workflow")
        training = state.definition.training
        if (
            training.target_return is not None
            and state.best_eval_return is not None
            and state.best_eval_return >= training.target_return
        ):
            state.status = WorkflowStatus.CONVERGED
            state.finished_at = utc_now()
            self._save(state)
            return WorkflowUnitDecision(
                status=WorkflowUnitStatus.CONVERGED,
                unit_index=len(state.iterations) + 1,
                reason="Target evaluation return achieved.",
            )

        completed = state.episodes_completed
        if completed >= training.total_episodes:
            if training.target_return is not None:
                state.status = WorkflowStatus.EXHAUSTED
                reason = "Episode budget reached before meeting target_return."
                unit_status = WorkflowUnitStatus.EXHAUSTED
            else:
                state.status = WorkflowStatus.COMPLETED
                reason = "Completed configured RL training episode budget."
                unit_status = WorkflowUnitStatus.COMPLETED
            state.finished_at = utc_now()
            self._save(state)
            return WorkflowUnitDecision(
                status=unit_status,
                unit_index=len(state.iterations) + 1,
                reason=reason,
            )

        chunk_episodes = min(
            training.episodes_per_chunk,
            training.total_episodes - completed,
        )
        chunk_idx = len(state.iterations) + 1
        return WorkflowUnitDecision(
            status=WorkflowUnitStatus.NEXT,
            unit_index=chunk_idx,
            payload={"chunk_index": chunk_idx, "episodes": chunk_episodes},
            reason=f"Train RL chunk {chunk_idx} for {chunk_episodes} episode(s).",
        )

    def execute_unit(
        self,
        state: RLWorkflowResult,
        decision: WorkflowUnitDecision,
    ) -> RLWorkflowResult:
        if state.status != WorkflowStatus.RUNNING:
            raise ValueError("RL chunk execution requires a running workflow")

        chunk_index = int(decision.payload.get("chunk_index", len(state.iterations) + 1))
        chunk_episodes = int(
            decision.payload.get(
                "episodes", state.definition.training.episodes_per_chunk
            )
        )
        workflow_dir = self.workflow_result_path(state.workflow_id).parent
        env_work_dir = workflow_dir / "env_work"

        from sphinxsim.rl.env import SPHinXsimGymEnv

        env = SPHinXsimGymEnv(
            state.definition.env_spec,
            config_path=state.baseline_case_path,
            backend=state.definition.backend_mode,
            work_root=env_work_dir,
        )
        try:
            trainer = create_rl_trainer(env, state.definition.training)
            if state.iterations:
                trainer.load_checkpoint(state.iterations[-1].checkpoint_dir)

            if state.baseline_return is None:
                baseline_dir = workflow_dir / "runs" / "baseline_zero"
                baseline_eval = evaluate_passive_zero_policy(
                    env,
                    episodes=state.definition.training.eval_episodes,
                    seed=state.definition.training.seed,
                    record_output_dir=baseline_dir,
                )
                state.baseline_return = float(baseline_eval.mean_return)
                state.baseline_output_dir = str(baseline_dir)
                self._save(state)

            train_metrics = trainer.train_chunk(
                env,
                episodes=chunk_episodes,
                should_cancel=self.cancellation_requested,
            )
            if self.cancellation_requested():
                return self.cancel(state, "The user cancelled the workflow.")

            task_id = f"{state.workflow_id}_epoch_{chunk_index:03d}"
            run_id = "run_001"
            eval_dir = self.store.run_directory(task_id, run_id)
            task_case_dir = self.store.root / task_id / "cases"
            task_case_dir.mkdir(parents=True, exist_ok=True)
            epoch_case_path = task_case_dir / Path(state.baseline_case_path).name
            shutil.copyfile(state.baseline_case_path, epoch_case_path)

            started_iso = utc_now().isoformat()
            eval_metrics = trainer.evaluate(
                env,
                episodes=state.definition.training.eval_episodes,
                record_output_dir=eval_dir,
            )
            finished_iso = utc_now().isoformat()
            self._record_attempt_for_preview(
                chunk_index=chunk_index,
                config_path=epoch_case_path,
                output_dir=eval_dir,
                started_at=started_iso,
                finished_at=finished_iso,
            )

            ckpt_dir = workflow_dir / "checkpoints" / f"chunk_{chunk_index:03d}"
            trainer.save_checkpoint(ckpt_dir)

            assert state.baseline_return is not None
            eval_ret = float(eval_metrics.mean_return)
            if not math.isfinite(eval_ret):
                state.failure_kind = "non_finite_return"
                raise ValueError("RL evaluation produced a non-finite return")

            improvement = eval_ret - state.baseline_return
            record = RLChunkIteration(
                iteration=chunk_index,
                episodes_completed=trainer.episodes_completed,
                train_mean_return=float(train_metrics.mean_return),
                eval_mean_return=eval_ret,
                improvement_vs_baseline=improvement,
                task_id=task_id,
                case_path=str(epoch_case_path),
                run_id=run_id,
                eval_output_dir=str(eval_dir),
                checkpoint_dir=str(ckpt_dir),
            )
            state.iterations.append(record)

            if state.best_eval_return is None or eval_ret >= state.best_eval_return:
                state.best_eval_return = eval_ret
                state.best_iteration = chunk_index
                best_dir = workflow_dir / "best_policy"
                self._export_policy_bundle(
                    trainer,
                    state,
                    best_dir,
                    iteration=chunk_index,
                    eval_return=eval_ret,
                )
                state.best_policy_dir = str(best_dir)

            # Also save per-epoch bundle so `promote --candidate <k>` works deterministically
            self._export_policy_bundle(
                trainer,
                state,
                ckpt_dir / "exported_policy",
                iteration=chunk_index,
                eval_return=eval_ret,
            )
            self._save(state)
            return state
        finally:
            env.close()

    def replan_unit(
        self,
        state: RLWorkflowResult,
        graph_state: dict[str, Any],
        replan_count: int,
    ) -> tuple[RLWorkflowResult, dict[str, Any], str, int]:
        failed_node = str(graph_state.get("failed_node", "unit"))
        has_decision = isinstance(graph_state.get("decision"), dict)
        if failed_node != "execute_candidate" or not has_decision:
            decision = {
                "action": ReplanAction.STOP.value,
                "reason": (
                    f"RL failure at {failed_node} cannot be retried as a chunk execution unit."
                ),
            }
            state.replan_history.append(decision)
            self._save(state)
            return state, decision, ReplanAction.STOP.value, replan_count
        if replan_count >= 1:
            decision = {
                "action": ReplanAction.STOP.value,
                "reason": "RL replanning retry limit reached.",
            }
            state.replan_history.append(decision)
            self._save(state)
            return state, decision, ReplanAction.STOP.value, replan_count
        decision = {
            "action": ReplanAction.RETRY_CANDIDATE.value,
            "reason": f"Retry transient RL failure at {failed_node}.",
        }
        state.replan_history.append(decision)
        state.status = WorkflowStatus.RUNNING
        state.error_message = None
        state.finished_at = None
        self._save(state)
        return state, decision, ReplanAction.RETRY_CANDIDATE.value, replan_count + 1

    def build_service_status(self, state: RLWorkflowResult, snapshot: Any):
        from ..service import AgentServiceStatus

        approval_request = None
        if snapshot.interrupts:
            val = snapshot.interrupts[0].value
            if isinstance(val, dict):
                approval_request = val
        next_nodes = list(snapshot.next)
        if approval_request is not None:
            phase = "awaiting_plan_approval"
        elif state.status != WorkflowStatus.RUNNING:
            phase = state.status.value
        elif not state.case_prepared:
            phase = "plan_drafted"
        else:
            phase = "training_rl"

        summary = RLPlanSummary.from_definition(state.definition)
        return AgentServiceStatus(
            workflow_id=state.workflow_id,
            workflow_kind="rl",
            status=state.status,
            phase=phase,
            plan_summary=None,
            rl_summary=summary,
            plan_approved=state.plan_approved,
            approved_at=state.approved_at,
            case_prepared=state.case_prepared,
            preview_status=state.preview_status,
            awaiting_approval=approval_request is not None,
            approval_request=approval_request,
            next_nodes=next_nodes,
            current_node=next_nodes[0] if next_nodes else None,
            iteration_count=len(state.iterations),
            replan_count=len(state.replan_history),
            episodes_completed=state.episodes_completed,
            total_episodes=summary.total_episodes,
            baseline_return=state.baseline_return,
            best_eval_return=state.best_eval_return,
            error_message=state.error_message,
        )

    def build_report(
        self,
        state: RLWorkflowResult,
        attempts: list[dict[str, Any]],
    ):
        from ..facade import AgentCAEReport

        report = AgentCAEReport.from_rl_workflow(state)
        report.execution_attempts = attempts
        return report

    def recover_interrupted(self, workflow_id: str) -> None:
        del workflow_id
        # Each RL chunk saves checkpoints atomically after completion; interrupted
        # chunks simply re-execute from the previous chunk's saved checkpoint.
        return None

    @staticmethod
    def _export_policy_bundle(
        trainer: Any,
        state: RLWorkflowResult,
        destination: Path,
        *,
        iteration: int,
        eval_return: float,
    ) -> None:
        destination.mkdir(parents=True, exist_ok=True)
        trainer.export_policy(
            destination,
            env_spec_fingerprint=state.definition.env_spec.fingerprint,
        )
        shutil.copyfile(state.baseline_case_path, destination / "config.json")
        AgentTaskStore._atomic_write(
            destination / "env_spec.json",
            state.definition.env_spec.model_dump_json(indent=2),
        )
        AgentTaskStore._atomic_write(
            destination / "bundle_summary.json",
            json.dumps(
                {
                    "workflow_id": state.workflow_id,
                    "iteration": iteration,
                    "episodes_completed": trainer.episodes_completed,
                    "eval_mean_return": eval_return,
                    "baseline_return": state.baseline_return,
                    "improvement_vs_baseline": (
                        None
                        if state.baseline_return is None
                        else eval_return - state.baseline_return
                    ),
                },
                indent=2,
            ),
        )

    def _record_attempt_for_preview(
        self,
        *,
        chunk_index: int,
        config_path: Path,
        output_dir: Path,
        started_at: str,
        finished_at: str,
    ) -> None:
        control = getattr(self.command_adapter, "control_dir", None)
        if not control:
            return
        attempt_dir = Path(control) / "attempts" / f"rl_eval_{chunk_index:03d}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "operation": "run",
            "status": "completed",
            "config_path": str(config_path),
            "output_dir": str(output_dir),
            "started_at": started_at,
            "finished_at": finished_at,
        }
        AgentTaskStore._atomic_write(
            attempt_dir / "attempt.json",
            json.dumps(payload, indent=2),
        )

    def _save(self, state: RLWorkflowResult) -> Path:
        if self.cancellation_requested():
            state.status = WorkflowStatus.CANCELLED
            state.error_message = "The user cancelled the workflow."
            state.failure_kind = "cancelled"
            state.finished_at = utc_now()
        path = self.workflow_result_path(state.workflow_id)
        self.store._atomic_write(path, state.model_dump_json(indent=2))
        self.emit_workflow_event(
            state.workflow_id,
            workflow_kind="rl",
            status=state.status.value,
            iterations=len(state.iterations),
            episodes_completed=state.episodes_completed,
            best_eval_return=state.best_eval_return,
            case_prepared=state.case_prepared,
            plan_approved=state.plan_approved,
            failure_kind=state.failure_kind,
        )
        return path
