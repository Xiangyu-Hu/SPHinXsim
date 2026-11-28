"""Workflow routing and structured planning across AgentCAE workflow kinds."""

from __future__ import annotations

from typing import Any

from .registry import WorkflowRegistry


_RL_KEYWORDS: tuple[str, ...] = (
    "reinforcement learning",
    "gymnasium",
    "gym env",
    "train a policy",
    "train policy",
    "train an rl",
    "rl workflow",
    "rl agent",
    "policy gradient",
    "ppo",
    "cross-entropy method",
    "active baffle",
    "sloshing suppression",
    "suppress sloshing",
    "damp sloshing",
    "closed-loop control",
    "active control policy",
)


def resolve_workflow_kind(
    user_prompt: str,
    *,
    requested_kind: str = "auto",
    spec_payload: dict[str, Any] | None = None,
    registry: WorkflowRegistry | None = None,
) -> str:
    """Resolve and validate the target workflow kind from explicit args, spec JSON, or prompt."""
    normalized = (requested_kind or "auto").strip().lower()
    if spec_payload is not None and isinstance(spec_payload, dict):
        spec_kind = spec_payload.get("workflow_kind")
        if isinstance(spec_kind, str) and spec_kind.strip():
            inferred = spec_kind.strip().lower()
            if normalized not in {"auto", inferred}:
                raise ValueError(
                    f"requested workflow_kind {normalized!r} conflicts with spec_file "
                    f"workflow_kind {inferred!r}"
                )
            normalized = inferred

    if normalized == "auto":
        lowered = user_prompt.strip().lower()
        normalized = (
            "rl"
            if any(keyword in lowered for keyword in _RL_KEYWORDS)
            else "calibration"
        )

    if registry is not None and not registry.has(normalized):
        supported = ", ".join(registry.kinds())
        raise ValueError(
            f"unsupported workflow_kind {normalized!r}; supported kinds: {supported}"
        )
    return normalized
