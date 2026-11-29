"""Persisted runtime settings and factories for the AgentCAE CLI."""

from __future__ import annotations

from pathlib import Path
import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .mcp_execution import MCPExecutionClient
from sphinxsim.llm import (
    LLMProviderName,
    get_llm,
    get_llm_settings,
    normalize_llm_provider,
)
from sphinxsim.llm.structured_provider import create_structured_backend

from .capabilities import build_capability_registry
from .calibration_workflow import MockColumnCollapseCalibrationPlanner
from .analysis_plan import AnalysisPlan
from .preview_review import MockPreviewReviewer, ProviderPreviewReviewer
from .knowledge import build_default_knowledge_base
from .planner_context import PlannerContextBuilder
from .replanning import (
    MockReplanningClient,
    ProviderReplanningClient,
    StructuredReplanner,
)
from .service import AgentCAEAgentService, AgentServiceError
from .store import AgentTaskStore
from .structured_planner import (
    MockStructuredPlannerClient,
    ProviderStructuredPlannerClient,
    StructuredCalibrationPlanner,
)
from .tools import build_builtin_tool_registry


class AgentRuntimeSettings(BaseModel):
    """Settings required to reconstruct a workflow in a later process."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]+$")
    workflow_kind: Literal["auto", "calibration", "optimization", "sweep", "rl"] = "auto"
    planner_provider: LLMProviderName = "mock"
    replanner_provider: Literal[
        "none", "mock", "ollama", "openai", "nvidia_nim"
    ] = "mock"
    generation_provider: LLMProviderName = "mock"
    preview_provider: LLMProviderName = "mock"
    require_approval: bool = True
    command_timeout: float = Field(default=300.0, gt=0.0)
    analysis_plan: AnalysisPlan | None = None
    workflow_spec: dict[str, Any] | None = None

    @field_validator("planner_provider", "generation_provider", "preview_provider", mode="before")
    @classmethod
    def normalize_provider(cls, value):
        return normalize_llm_provider(value)

    @field_validator("replanner_provider", mode="before")
    @classmethod
    def normalize_replanner_provider(cls, value):
        return "none" if value == "none" else normalize_llm_provider(value)


def _resolve_mcp_root(project_root: Path, workspace: Path) -> Path:
    """Return a shared MCP root, falling back to *workspace* across Windows drives."""
    try:
        return Path(os.path.commonpath([project_root, workspace]))
    except ValueError:
        return workspace


class AgentRuntime:
    """Own one workspace's store, SQLite database, and runtime manifests."""

    def __init__(self, project_root: str | Path, workspace: str | Path) -> None:
        self.project_root = Path(project_root).resolve()
        workspace_path = Path(workspace)
        if not workspace_path.is_absolute():
            workspace_path = self.project_root / workspace_path
        self.workspace = workspace_path.resolve()
        self.store = AgentTaskStore(self.workspace / "store")
        self.database_path = self.workspace / "checkpoints.sqlite"

    def save_settings(self, settings: AgentRuntimeSettings) -> Path:
        path = self._settings_path(settings.workflow_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        AgentTaskStore._atomic_write(path, settings.model_dump_json(indent=2))
        return path

    def load_settings(self, workflow_id: str) -> AgentRuntimeSettings:
        path = self._settings_path(workflow_id)
        try:
            return AgentRuntimeSettings.model_validate_json(
                path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as exc:
            raise AgentServiceError(
                f"runtime settings not found for workflow: {workflow_id}"
            ) from exc

    def create_service(
        self,
        settings: AgentRuntimeSettings,
        *,
        starting: bool,
        execution_enabled: bool = True,
        prompt_hint: str = "",
    ):
        environment = {
            "SPHINXSIM_LLM_PROVIDER": settings.generation_provider,
        }
        if settings.generation_provider == "nvidia_nim":
            key = get_llm_settings("nvidia_nim")["api_key"]
            if not key:
                raise AgentServiceError(
                    "NVIDIA-compatible generation requires SPHINXSIM_LLM_API_KEY"
                )
        adapter = MCPExecutionClient(
            cwd=self.project_root,
            root=_resolve_mcp_root(self.project_root, self.workspace),
            environment=environment,
            default_timeout=settings.command_timeout,
            control_dir=self.workspace / "execution" / settings.workflow_id,
        )
        preview_reviewer = None
        if execution_enabled:
            preview_reviewer = (
                MockPreviewReviewer()
                if settings.preview_provider == "mock"
                else ProviderPreviewReviewer(get_llm(settings.preview_provider))
            )

        is_rl = settings.workflow_kind == "rl"
        if not is_rl and settings.workflow_spec is not None:
            is_rl = settings.workflow_spec.get("workflow_kind") == "rl" or "env" in settings.workflow_spec
        if not is_rl and not starting:
            wf_path = self.store.root / "workflows" / settings.workflow_id / "workflow.json"
            if wf_path.is_file():
                import json as _json
                try:
                    is_rl = _json.loads(wf_path.read_text(encoding="utf-8")).get("workflow_kind") == "rl"
                except Exception:
                    is_rl = False
        if not is_rl and starting and settings.workflow_kind == "auto" and prompt_hint:
            lowered = prompt_hint.lower()
            if any(k in lowered for k in ("gymnasium", "reinforcement learning", "rl workflow", "rl policy")):
                is_rl = True

        if is_rl:
            from .rl_workflow import (
                MockRLWorkflowPlanner,
                RLAgentService,
                RLWorkflowDefinition,
                StaticRLPlanner,
            )
            from .structured_planner import StructuredPlannerRequest

            if settings.workflow_spec is not None:
                rl_planner = StaticRLPlanner(settings.workflow_spec)
            elif not starting or settings.planner_provider == "mock":
                rl_planner = MockRLWorkflowPlanner()
            else:
                tools = build_builtin_tool_registry()
                capabilities = build_capability_registry(tools)
                ctx_builder = PlannerContextBuilder(
                    tools,
                    capabilities,
                    build_default_knowledge_base(self.project_root, tools, capabilities),
                )
                ctx_builder.native_mcp_tools = adapter.inventory()
                client = ProviderStructuredPlannerClient(
                    create_structured_backend(settings.planner_provider)
                )

                class _StructuredRLPlanner:
                    def plan(self, user_prompt: str) -> RLWorkflowDefinition:
                        ctx = ctx_builder.build(user_prompt)
                        req = StructuredPlannerRequest(
                            system_prompt="Plan a valid SPHinXsim RLWorkflowDefinition JSON object.",
                            user_prompt=ctx.user_prompt,
                            context=ctx,
                            output_schema=RLWorkflowDefinition.model_json_schema(),
                        )
                        return RLWorkflowDefinition.model_validate(client.complete_json(req))

                rl_planner = _StructuredRLPlanner()
            return RLAgentService(
                self.store,
                self.database_path,
                rl_planner,
                adapter,
                project_root=self.project_root,
                command_timeout=settings.command_timeout,
                require_approval=settings.require_approval,
                preview_reviewer=preview_reviewer,
            )

        tools = build_builtin_tool_registry()
        if settings.workflow_spec is not None:
            from .calibration_workflow import CalibrationWorkflowDefinition
            validated_def = CalibrationWorkflowDefinition.model_validate(settings.workflow_spec)
            validated_def.validate_tools(tools)

            class _StaticCalibrationPlanner:
                def plan(self, _prompt: str) -> CalibrationWorkflowDefinition:
                    return validated_def.model_copy(deep=True)

            planner = _StaticCalibrationPlanner()
        elif starting:
            capabilities = build_capability_registry(tools)
            context = PlannerContextBuilder(
                tools,
                capabilities,
                build_default_knowledge_base(
                    self.project_root,
                    tools,
                    capabilities,
                ),
            )
            context.native_mcp_tools = adapter.inventory()
            if settings.planner_provider == "mock":
                response = MockColumnCollapseCalibrationPlanner().plan(
                    "Build the deterministic mock calibration plan."
                )
                planner_client = MockStructuredPlannerClient(
                    response.model_dump(mode="json")
                )
            else:
                planner_client = ProviderStructuredPlannerClient(
                    create_structured_backend(settings.planner_provider)
                )
            planner = StructuredCalibrationPlanner(
                context,
                planner_client,
                tools,
            )
        else:
            planner = MockColumnCollapseCalibrationPlanner()

        if starting and settings.analysis_plan is not None and settings.workflow_spec is None:
            base_planner = planner
            selected = settings.analysis_plan
            class ConfiguredAnalysisPlanner:
                def plan(self, prompt):
                    from .calibration_workflow import CalibrationWorkflowDefinition
                    payload = base_planner.plan(prompt).model_dump(mode="json")
                    payload["analysis"] = None
                    payload["analysis_plan"] = selected.model_dump(mode="json")
                    payload["calibration"]["objective"].update(
                        tool_name="analyze_result", metric_name=selected.metric_name, unit=selected.unit)
                    return CalibrationWorkflowDefinition.model_validate(payload)
            planner = ConfiguredAnalysisPlanner()

        replanner = None
        if execution_enabled and settings.replanner_provider == "mock":
            replanner = StructuredReplanner(
                MockReplanningClient(
                    [
                        {
                            "action": "retry_candidate",
                            "reason": "Retry a transient deterministic tool failure.",
                        }
                    ]
                )
            )
        elif execution_enabled and settings.replanner_provider != "none":
            replanner = StructuredReplanner(
                ProviderReplanningClient(
                    create_structured_backend(settings.replanner_provider)
                )
            )

        return AgentCAEAgentService(
            self.store,
            self.database_path,
            planner,
            adapter,
            command_timeout=settings.command_timeout,
            require_approval=settings.require_approval,
            replanner=replanner,
            preview_reviewer=preview_reviewer,
        )

    def _settings_path(self, workflow_id: str) -> Path:
        if not workflow_id or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for character in workflow_id
        ):
            raise AgentServiceError(
                "workflow_id may contain only letters, digits, '_' and '-'"
            )
        return self.workspace / "runtime" / f"{workflow_id}.json"
