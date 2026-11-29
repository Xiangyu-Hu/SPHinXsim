# Gymnasium Reinforcement Learning Workflows

SPHinXsim exposes its multi-physics simulations as standard [Gymnasium](https://gymnasium.farama.org/)
environments (`sphinxsim.rl`) and orchestrates durable closed-loop policy training,
evaluation, checkpointing, live PyVista inspection, and policy export as a first-class
`rl` workflow family inside [AgentCAE](agent-cae.md).

## Safety and determinism boundaries

Like AgentCAE parameter calibration, the RL stack separates uncertain reasoning from
deterministic numerical execution:

1. **No arbitrary code execution**: `GymEnvSpec`, `ActuatorChannelSpec`,
   `ObservationChannelSpec`, `RewardSpec`, and `RLAlgorithmSpec` are strict Pydantic
   schemas (`extra="forbid"`). Reward functions are weighted sums over allow-listed
   terms (`minimize_abs`, `minimize_l2`, `track_target_abs`, `track_target_l2`,
   `action_l2_penalty`, `action_smoothness_penalty`) plus an explicit
   `divergence_penalty` if the solver state ever becomes non-finite.
2. **Configuration cross-validation**: Before any simulation runs,
   `GymEnvSpec.validate_against_config()` checks that every actuator references a
   configured moving body (`kinematic_controlled` or `simbody`), every observer
   channel matches a declared `observers[]` entry and component index, and every
   energy channel matches an `energy_recording[]` entry.
3. **Chunked SQLite durability**: Training runs in bounded chunks (`episodes_per_chunk`).
   After each chunk, AgentCAE evaluates the deterministic policy, writes VTP frames
   for live `agent preview` inspection, checkpoints policy and RNG state, and records
   progress in `checkpoints.sqlite` and `workflow.json`. Interrupted workers resume
   from the last completed chunk without repeating earlier episodes.

## Installation

Install the lightweight `rl` extra (which requires only `gymnasium>=1.0`):

```bash
python -m pip install -e '.[dev,rl]'
```

To also enable optional PyTorch / Stable-Baselines3 deep RL trainers (`sb3_ppo`,
`sb3_sac`), install `rl-sb3`:

```bash
python -m pip install -e '.[dev,rl-sb3]'
```

## Standalone Gymnasium usage

Importing `sphinxsim.rl` registers `SPHinXsim/Configured-v0` and the showcase
2D active-baffle sloshing benchmark `SPHinXsim/SloshingSuppression2D-v0`:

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

Validate any environment specification from the CLI:

```bash
sphinxsim rl check-env \
  --config project/simulation/2d_sloshing_suppression/config.json \
  --backend mock \
  --json
```

## Durable AgentCAE RL lifecycle

Start, inspect, approve, report, promote, and replay an RL workflow with the exact
same CLI commands used for calibration:

```bash
export SPHINXSIM_LLM_PROVIDER=mock

# Plan an RL workflow (auto-detected from prompt or selected via --workflow-kind rl)
sphinxsim agent --workspace .build-temp/agent start \
  "Train a Gymnasium reinforcement learning policy for 2D sloshing suppression." \
  --workflow-id slosh_rl_01 --json

# Review status, approve execution, and build the final report
sphinxsim agent --workspace .build-temp/agent status slosh_rl_01
sphinxsim agent --workspace .build-temp/agent approve slosh_rl_01
sphinxsim agent --workspace .build-temp/agent report slosh_rl_01 --json

# Promote the best trained policy bundle and replay a standalone rollout
sphinxsim agent --workspace .build-temp/agent promote slosh_rl_01 .build-temp/best_slosh_policy --json
sphinxsim rl rollout .build-temp/best_slosh_policy --output-dir .build-temp/slosh_eval_run --json
```

## Interactive shell & MCP RL operations

Inside `sphinxsim shell`, you can interactively initialize, inspect, reset, step,
and roll out Gymnasium environments backed by `SPHinXsimGymEnv`:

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

External MCP agents also discover `rl_env_inspect` (validating a `GymEnvSpec` and
optional `config_file` with Gymnasium `check_env`) and `rl_policy_rollout`
(replaying a promoted policy bundle directory deterministically).

To run the real 2D C++ solver RL acceptance test when `_sphinxsys_core_2d` is built:

```bash
SPHINXSIM_RUN_REAL_RL=1 pytest tests/test_real_rl_workflow.py -v
```
