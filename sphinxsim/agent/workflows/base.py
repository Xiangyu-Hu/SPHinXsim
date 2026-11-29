"""Core protocols and shared preflight helpers for generalized AgentCAE workflows."""

from __future__ import annotations

from enum import Enum
import hashlib
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..preview_review import PreviewDecision, PreviewReviewer
from ..store import AgentTaskStore
from sphinxsim.services import CLICommandResult, CLIInvocationError


class WorkflowStatus(str, Enum):
    """Unified lifecycle states across calibration, RL, and future CAE workflows."""

    RUNNING = "running"
    CONVERGED = "converged"
    COMPLETED = "completed"
    EXHAUSTED = "exhausted"
    CANCELLED = "cancelled"
    FAILED = "failed"


class WorkflowUnitStatus(str, Enum):
    """Outcome of proposing the next checkpointed execution unit."""

    NEXT = "next"
    CONVERGED = "converged"
    COMPLETED = "completed"
    EXHAUSTED = "exhausted"


class WorkflowUnitDecision(BaseModel):
    """One deterministic unit-level step decision persisted in LangGraph state."""

    model_config = ConfigDict(extra="forbid")

    status: WorkflowUnitStatus
    unit_index: int = Field(default=1, ge=1)
    candidate_value: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class WorkflowCapabilitySpec(BaseModel):
    """Machine-readable metadata advertised for one registered workflow family."""

    model_config = ConfigDict(extra="forbid")

    workflow_kind: str = Field(..., pattern=r"^[a-z][a-z0-9_]*$")
    description: str = Field(..., min_length=1)
    unit_label: str = Field(default="iterations", min_length=1)
    supports_approval: bool = True
    supports_visual_preflight: bool = True
    supports_replanning: bool = True
    supports_promote: bool = True
    details: dict[str, Any] = Field(default_factory=dict)


class WorkflowDriver(Protocol):
    """Pluggable workflow family orchestrated by DurableWorkflowGraph."""

    workflow_kind: str
    store: AgentTaskStore
    command_adapter: Any

    def draft_plan(
        self,
        user_prompt: str,
        *,
        workflow_id: str | None = None,
    ) -> Any: ...

    def load(self, workflow_id: str) -> Any: ...

    def dump_state(self, state: Any) -> dict[str, Any]: ...

    def load_state(self, raw: dict[str, Any]) -> Any: ...

    def status_value(self, state: Any) -> str: ...

    def build_approval_request(self, state: Any) -> dict[str, Any]: ...

    def approve_plan(self, state: Any) -> Any: ...

    def cancel(self, state: Any, message: str) -> Any: ...

    def fail(self, state: Any, message: str) -> Any: ...

    def prepare_case(self, state: Any) -> Any: ...

    def preview_case(self, state: Any) -> Any: ...

    def propose_next_unit(self, state: Any) -> WorkflowUnitDecision: ...

    def execute_unit(self, state: Any, decision: WorkflowUnitDecision) -> Any: ...

    def replan_unit(
        self,
        state: Any,
        graph_state: dict[str, Any],
        replan_count: int,
    ) -> tuple[Any, dict[str, Any], str, int]: ...

    def build_service_status(self, state: Any, snapshot: Any) -> Any: ...

    def build_report(self, state: Any, attempts: list[dict[str, Any]]) -> Any: ...

    def recover_interrupted(self, workflow_id: str) -> None: ...


class SharedCasePreflightMixin:
    """Reusable case preparation, visual preflight, logging, and event helpers."""

    store: AgentTaskStore
    command_adapter: Any
    command_timeout: float | None
    preview_reviewer: PreviewReviewer | None
    maximum_preview_attempts: int

    @staticmethod
    def config_fingerprint(config_path: str | Path) -> str:
        payload = json.loads(Path(config_path).read_text(encoding="utf-8"))
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def workflow_result_path(self, workflow_id: str) -> Path:
        return self.store.root / "workflows" / workflow_id / "workflow.json"

    def save_command_logs(
        self,
        workflow_id: str,
        name: str,
        command: CLICommandResult,
    ) -> None:
        directory = self.store.root / "workflows" / workflow_id / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name}.stdout.log").write_text(
            command.stdout,
            encoding="utf-8",
        )
        (directory / f"{name}.stderr.log").write_text(
            command.stderr,
            encoding="utf-8",
        )

    def cancellation_requested(self) -> bool:
        control = getattr(self.command_adapter, "control_dir", None)
        return bool(control and (Path(control) / "cancel.request").exists())

    def emit_workflow_event(self, workflow_id: str, **payload: Any) -> None:
        control = getattr(self.command_adapter, "control_dir", None)
        if not control:
            return
        from ..run_manager import RunManager

        RunManager(SimpleNamespace(workspace=Path(control).parent.parent)).event(
            workflow_id,
            "workflow_state",
            **payload,
        )

    def prepare_baseline_case(
        self,
        *,
        workflow_id: str,
        baseline_case_path: str | Path,
        source_config_path: str | Path | None,
        generation_description: str,
    ) -> tuple[bool, str | None]:
        """Populate and validate ``baseline_case_path`` from a template/file or generator."""
        destination = Path(baseline_case_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            if source_config_path is not None:
                src = Path(source_config_path)
                if not src.is_absolute():
                    cwd = getattr(self.command_adapter, "cwd", Path.cwd())
                    src = (Path(cwd) / src).resolve()
                if not src.is_file():
                    if str(source_config_path).replace("\\", "/").endswith(
                        "2d_sloshing_suppression/config.json"
                    ):
                        from sphinxsim.rl.specs import default_sloshing_suppression_config

                        destination.write_text(
                            json.dumps(default_sloshing_suppression_config(), indent=2) + "\n",
                            encoding="utf-8",
                        )
                    else:
                        return False, f"Source configuration file not found: {src}"
                else:
                    shutil.copyfile(src, destination)
            else:
                generated = self.command_adapter.generate(
                    generation_description,
                    destination,
                    timeout=self.command_timeout,
                )
                self.save_command_logs(workflow_id, "generate", generated)
                if not generated.succeeded:
                    return (
                        False,
                        generated.stderr.strip() or "SPHinXsim generate command failed.",
                    )
                if not destination.is_file():
                    return (
                        False,
                        "SPHinXsim generate command did not create the baseline JSON.",
                    )

            validated = self.command_adapter.validate(
                destination,
                timeout=self.command_timeout,
            )
            self.save_command_logs(workflow_id, "validate_generated", validated)
            if not validated.succeeded:
                return (
                    False,
                    validated.stderr.strip()
                    or "Generated configuration validation failed.",
                )
            return True, None
        except (CLIInvocationError, OSError, ValueError) as exc:
            return False, str(exc)

    def run_visual_preflight(
        self,
        *,
        workflow_id: str,
        baseline_case_path: str | Path,
        user_prompt: str,
        generation_description: str,
        preview_attempts: list[dict[str, Any]],
        on_attempt_recorded=None,
    ) -> tuple[str, str | None, str | None, str | None]:
        """Execute bounded off-screen visual review; returns (preview_status, fingerprint, failure_kind, error)."""
        if self.preview_reviewer is None:
            return (
                "skipped",
                self.config_fingerprint(baseline_case_path),
                None,
                None,
            )

        preview_dir = self.workflow_result_path(workflow_id).parent / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        max_attempts = getattr(self, "maximum_preview_attempts", 2)
        for attempt in range(len(preview_attempts) + 1, max_attempts + 1):
            screenshot = preview_dir / f"attempt_{attempt:03d}.png"
            rendered = self.command_adapter.preview(
                baseline_case_path,
                with_particles=True,
                off_screen=True,
                screenshot_path=screenshot,
                timeout=self.command_timeout,
            )
            self.save_command_logs(workflow_id, f"preview_{attempt:03d}", rendered)
            if not rendered.succeeded or not screenshot.is_file():
                return (
                    "rejected",
                    None,
                    "preview_render_error",
                    rendered.stderr.strip() or "Preview did not create a screenshot.",
                )
            try:
                review = self.preview_reviewer.review(
                    screenshot,
                    baseline_case_path,
                    attempt=attempt,
                    request=(
                        user_prompt
                        + "\nGenerated case intent: "
                        + generation_description
                    ),
                )
            except (OSError, ValueError) as exc:
                return (
                    "rejected",
                    None,
                    "preview_model_error",
                    f"Visual preflight failed: {exc}",
                )
            preview_attempts.append(
                {
                    "attempt": attempt,
                    "screenshot_path": str(screenshot),
                    "review": review.model_dump(mode="json"),
                }
            )
            if on_attempt_recorded is not None:
                on_attempt_recorded()
            if review.decision == PreviewDecision.ACCEPT:
                return (
                    "accepted",
                    self.config_fingerprint(baseline_case_path),
                    None,
                    None,
                )
            if review.decision == PreviewDecision.REJECT:
                return (
                    "rejected",
                    None,
                    "preview_rejected",
                    review.summary,
                )
            if attempt >= max_attempts:
                break
            updated = self.command_adapter.update(
                baseline_case_path,
                review.revision_instruction or "",
                output_path=baseline_case_path,
                timeout=self.command_timeout,
            )
            self.save_command_logs(
                workflow_id, f"preview_update_{attempt:03d}", updated
            )
            if not updated.succeeded:
                return (
                    "rejected",
                    None,
                    "preview_revision_error",
                    updated.stderr.strip() or "Preview revision failed.",
                )
            validated = self.command_adapter.validate(
                baseline_case_path,
                timeout=self.command_timeout,
            )
            if not validated.succeeded:
                return (
                    "rejected",
                    None,
                    "preview_revision_error",
                    validated.stderr.strip() or "Revised configuration is invalid.",
                )
        return (
            "rejected",
            None,
            "preview_attempts_exhausted",
            "Visual preflight exhausted its revision attempts.",
        )
