# Gymnasium Reinforcement Learning Workflows

SPHinXsim exposes its multi-physics simulations as standard [Gymnasium](https://gymnasium.farama.org/) environments (`sphinxsim.rl`) and orchestrates durable closed-loop policy training, evaluation, checkpointing, live PyVista inspection, and policy bundle export as a first-class `rl` workflow family inside [AgentCAE](agent-cae.md).

---

## Safety & Determinism Boundaries

Like AgentCAE parameter studies, the RL stack keeps LLM reasoning strictly separated from numerical control:

1. **Schema-only environment & trainer contracts**: `GymEnvSpec`, `ActuatorChannelSpec`, `ObservationChannelSpec`, `RewardSpec`, `EpisodeSpec`, and `RLAlgorithmSpec` are strict Pydantic models (`extra="forbid"`). Reward functions are weighted sums over allow-listed terms plus an explicit `divergence_penalty` when solver states become non-finite.
2. **Pre-run config cross-validation**: `GymEnvSpec.validate_against_config()` verifies before execution that every actuator references a configured moving body (`kinematic_controlled` or `simbody`), every observer channel matches a declared `observers[]` entry and component index, and every energy channel matches an `energy_recording[]` entry.
3. **Chunked SQLite durability**: Training executes in bounded chunks (`episodes_per_chunk`). After each chunk, AgentCAE evaluates the deterministic policy, writes VTP frames for live `agent preview` inspection, saves trainer/RNG checkpoints, and records progress in `checkpoints.sqlite` and `workflow.json`. Interrupted workers resume from the last completed chunk without repeating earlier episodes.

---

## Installation

Install the lightweight `rl` extra (adds `gymnasium>=1.0`):

```bash
python -m pip install -e '.[dev,rl]'
```

To also enable PyTorch / Stable-Baselines3 deep RL trainers (`sb3_ppo`, `sb3_sac`), install `rl-sb3`:

```bash
python -m pip install -e '.[dev,rl-sb3]'
```

---

## Registered Gymnasium Environments

Importing `sphinxsim.rl` registers two standard Gymnasium environments:

* `SPHinXsim/Configured-v0`: Parameterized environment constructed from any `GymEnvSpec` + `SimulationConfig`.
* `SPHinXsim/SloshingSuppression2D-v0`: Showcase 2D active-baffle sloshing suppression benchmark (`project/simulation/2d_sloshing_suppression/config.json`).

```python
import gymnasium as gym
import sphinxsim.rl  # registers SPHinXsim/* environments

env = gym.make("SPHinXsim/SloshingSuppression2D-v0", backend="auto")
obs, info = env.reset(seed=42)
done = False
while not done:
    action = env.action_space.sample()
    obs, reward, terminated, truncated, info = env.step(action)
    done = terminated or truncated
env.close()
```

`backend` accepts `"auto"` (uses native compiled C++ bindings when available, falling back cleanly), `"native"`, or `"mock"` (fast deterministic physics surrogate for contract checks and CI).

---

## Declarative `GymEnvSpec` & `RLAlgorithmSpec` Reference

### Actuators (`ActuatorChannelSpec`)

| Field | Values / Meaning |
| --- | --- |
| `actuator_id` | Identifier matching `^[A-Za-z][A-Za-z0-9_]*$` |
| `kind` | `kinematic_velocity` or `simbody_force` |
| `body_name` | Target moving solid body in `SimulationConfig` |
| `component_index` | Control component index (`0..3`) |
| `lower_bound`, `upper_bound` | Finite action bounds (`upper_bound > lower_bound`) |
| `max_delta_per_step` | Optional slew-rate limit per control step |
| `unit` | Physical unit label (default `"m/s"`) |

### Observations (`ObservationChannelSpec`)

Supported `kind` values (`ObservationKind`):

* `body_displacement`
* `body_velocity`
* `body_bounds_min`
* `body_bounds_max`
* `body_max_speed`
* `observer_probe` (must match an entry in `observers[]`)
* `mechanical_energy` (must match an entry in `energy_recording[]`)
* `normalized_time` (`source_name` optional)

Each channel supports linear normalization (`offset`, `scale > 0`) and `clip_bounds` (default `(-10.0, 10.0)`).

### Rewards (`RewardSpec` & `RewardTermSpec`)

Supported `kind` values (`RewardTermKind`):

* Channel-based (require `channel_id`): `minimize_abs`, `minimize_l2`, `track_target_abs`, `track_target_l2`
* Action regularization: `action_l2_penalty`, `action_smoothness_penalty`

Plus `step_alive_bonus` (default `0.0`) and `divergence_penalty` (default `50.0`).

### Episodes (`EpisodeSpec`)

* `action_dt`: Physical time between control decisions (`> 0`).
* `max_steps`: Control steps per episode (`1..10000`).
* `warmup_time`: Optional pre-control simulation time (`>= 0`).
* `reset_velocity_jitter`: Optional reset randomization (`0.0..0.5`).

### Trainers (`RLAlgorithmSpec`)

| Algorithm (`algorithm`) | Trainer Backend | Extras Needed |
| --- | --- | --- |
| `cem` *(default)* | Pure-NumPy Cross-Entropy Method over `TanhMLPPolicy` | `rl` |
| `numpy_ppo` | Pure-NumPy Proximal Policy Optimization over `TanhMLPPolicy` | `rl` |
| `sb3_ppo` | Stable-Baselines3 PPO | `rl-sb3` |
| `sb3_sac` | Stable-Baselines3 SAC | `rl-sb3` |

Key hyperparameters: `seed` (`42`), `total_episodes` (`16`), `episodes_per_chunk` (`4`), `eval_episodes` (`1`), `target_return`, `hidden_sizes` (`(16,)`), `learning_rate` (`0.05`), `elite_fraction` (`0.35`), `initial_std` (`0.45`), `min_std` (`0.05`), `gamma` (`0.98`), `gae_lambda` (`0.95`), `clip_ratio` (`0.2`), `ppo_epochs` (`6`).

---

## CLI Validation & Policy Rollout

```bash
# Cross-validate a GymEnvSpec + SimulationConfig and run Gymnasium check_env
sphinxsim rl check-env \
  --config project/simulation/2d_sloshing_suppression/config.json \
  --backend mock \
  --json

# Replay a promoted policy bundle (or zero baseline) and record VTP frames
sphinxsim rl rollout .build-temp/best_slosh_policy \
  --backend auto \
  --output-dir .build-temp/slosh_eval_run \
  --seed 42 \
  --json
```

---

## Durable AgentCAE RL Lifecycle

Start, approve, inspect, report, and promote an RL workflow with the exact same `sphinxsim agent` commands used for calibration:

```bash
export SPHINXSIM_LLM_PROVIDER=mock

# Plan an RL workflow (auto-detected from prompt, or pass --workflow-kind rl / --spec-file)
sphinxsim agent --workspace .build-temp/agent start \
  "Train a Gymnasium reinforcement learning policy for 2D sloshing suppression." \
  --workflow-id slosh_rl_01 --json

# Inspect plan, approve chunked training, and generate the final report
sphinxsim agent --workspace .build-temp/agent status slosh_rl_01
sphinxsim agent --workspace .build-temp/agent approve slosh_rl_01
sphinxsim agent --workspace .build-temp/agent report slosh_rl_01 --json

# Promote the best trained policy bundle directory and run a standalone rollout
sphinxsim agent --workspace .build-temp/agent promote slosh_rl_01 .build-temp/best_slosh_policy --json
sphinxsim rl rollout .build-temp/best_slosh_policy --output-dir .build-temp/slosh_eval_run --json
```

---

## Interactive Shell & MCP RL Operations

Inside `sphinxsim shell`, you can interactively test and step `SPHinXsimGymEnv` against any loaded configuration:

```text
sphinxsim> load project/simulation/2d_sloshing_suppression/config.json
sphinxsim> rl init --backend mock
sphinxsim> rl info
sphinxsim> rl reset --seed 42
sphinxsim> rl step --zero
sphinxsim> rl step 0.25
sphinxsim> rl rollout --episodes 2 --seed 42
sphinxsim> rl close
```

External MCP clients also discover two RL tools in `sphinxsim.operations.TOOLS`:

* `rl_env_inspect` — validates a `GymEnvSpec` (and optional `config_file`) with Gymnasium `check_env`, returning action/observation/reward/episode contracts.
* `rl_policy_rollout` — deterministically replays a promoted RL policy bundle directory on `SPHinXsimGymEnv` and reports episode return.

To run the real 2D C++ RL acceptance test when `_sphinxsys_core_2d` is compiled:

```bash
SPHINXSIM_RUN_REAL_RL=1 python -m pytest tests/test_real_rl_workflow.py -v
```
