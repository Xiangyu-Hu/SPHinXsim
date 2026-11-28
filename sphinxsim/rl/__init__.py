"""Standard Gymnasium RL environment and rollout tools for SPHinXsim."""

from ._compat import Box, Env, HAS_GYMNASIUM
from .env import SPHinXsimEnv, make_sphinxsim_env, register_gymnasium_envs
from .policies import (
    CrossEntropyMethodOptimizer,
    EpisodeTrajectory,
    LinearFeedbackPolicy,
    RLRolloutSummary,
    RandomPolicy,
    StepRecord,
    ZeroPolicy,
    run_rollout,
)
from .presets import (
    build_rl_preset_spec,
    infer_rl_spec_from_config,
    list_rl_presets,
)
from .spaces import (
    ActionChannelSpec,
    ObservationChannelSpec,
    RLEnvSpec,
    RewardTermKind,
    RewardTermSpec,
    TerminationRuleSpec,
    evaluate_reward_terms,
)

__all__ = [
    "ActionChannelSpec",
    "Box",
    "CrossEntropyMethodOptimizer",
    "Env",
    "EpisodeTrajectory",
    "HAS_GYMNASIUM",
    "LinearFeedbackPolicy",
    "ObservationChannelSpec",
    "RLEnvSpec",
    "RLRolloutSummary",
    "RandomPolicy",
    "RewardTermKind",
    "RewardTermSpec",
    "SPHinXsimEnv",
    "StepRecord",
    "TerminationRuleSpec",
    "ZeroPolicy",
    "build_rl_preset_spec",
    "evaluate_reward_terms",
    "infer_rl_spec_from_config",
    "list_rl_presets",
    "make_sphinxsim_env",
    "register_gymnasium_envs",
    "run_rollout",
]
