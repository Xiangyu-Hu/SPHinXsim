"""Gymnasium Reinforcement Learning environments, declarative contracts, and trainers for SPHinXsim."""

from .backends import (
    DeterministicWaveTankMockBackend,
    NativeSPHStepBackend,
    RolloutBackend,
)
from .env import SPHinXsimGymEnv, register_gymnasium_envs
from .specs import (
    ActuatorChannelSpec,
    ActuatorKind,
    EpisodeSpec,
    GymEnvSpec,
    ObservationChannelSpec,
    ObservationKind,
    RewardSpec,
    RewardTermKind,
    RewardTermSpec,
    default_sloshing_suppression_env_spec,
)
from .trainers import (
    ChunkTrainMetrics,
    CrossEntropyTrainer,
    ExportedPolicyRunner,
    NumPyPPOTrainer,
    PolicyEvalMetrics,
    RLAlgorithmSpec,
    RLTrainer,
    StableBaselines3Trainer,
    TanhMLPPolicy,
    create_rl_trainer,
    evaluate_passive_zero_policy,
    load_exported_policy,
)

register_gymnasium_envs()

__all__ = [
    "ActuatorChannelSpec",
    "ActuatorKind",
    "ChunkTrainMetrics",
    "CrossEntropyTrainer",
    "DeterministicWaveTankMockBackend",
    "EpisodeSpec",
    "ExportedPolicyRunner",
    "GymEnvSpec",
    "NativeSPHStepBackend",
    "NumPyPPOTrainer",
    "ObservationChannelSpec",
    "ObservationKind",
    "PolicyEvalMetrics",
    "RLAlgorithmSpec",
    "RLTrainer",
    "RewardSpec",
    "RewardTermKind",
    "RewardTermSpec",
    "RolloutBackend",
    "SPHinXsimGymEnv",
    "StableBaselines3Trainer",
    "TanhMLPPolicy",
    "create_rl_trainer",
    "default_sloshing_suppression_env_spec",
    "evaluate_passive_zero_policy",
    "load_exported_policy",
    "register_gymnasium_envs",
]
