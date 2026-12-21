# Reinforcement Learning with SPHinXsim: 2D Sloshing Suppression

This tutorial shows how to connect a Gymnasium reinforcement-learning (RL) environment to a **native C++ SPH simulation** in SPHinXsim. Using the included 2D sloshing-suppression case, you will inspect the RL configuration, run a controlled episode, compare fixed control inputs, and perform a small Cross-Entropy Method (CEM) training experiment.

Tips:
    This is a **workflow and integration tutorial**, not a demonstration of a converged optimal controller. The example uses an existing sloshing-suppression configuration and the existing SPHinXsim RL runtime bridge. The short training experiment is intended to verify the end-to-end execution path.


## 1. Learning objectives
1. Locate the native SPH sloshing-suppression configuration and its Gymnasium environment specification.
2. Explain how actions and observations pass between Gymnasium and the C++ solver.
3. Run a 12-decision-step episode using the native solver.
4. Test a stationary baffle and prescribed velocity commands in opposite directions, and examine the resulting baffle motion.
5. Run a minimal CEM training experiment and compare its evaluation return to a passive baseline.


## 2. Simulation case and RL framework

The example simulation is located at: `project/simulation/2d_sloshing_suppression/config.json`, and defines a two-dimensional water tank containing a fluid body (WaterBody) and a controllable solid baffle (ActiveBaffle).

The size of water tank is 1.0 × 0.6 and the left bottom corner of the water tank is located in the point (0, 0), and the water body is located in the left bottom part of the water tank with an rectangular shape of 0.42 × 0.36.

The center of the active baffle is located in the point (0.56, 0.14) with an rectangular shape of 0.09 × 0.24. The active baffle is constrained to move only in a range of [-0.12, 0.22] in the x direction, that is, the center of the active baffle can only move in the area [0.44, 0.78] of the water tank in the x direction.

It also provides physical data sources, which comes from the wall pressure observer (WallPressureObserver),wave velocity observer (WaveVelocityObserver), and mechanical energy recording (FluidMechanicalEnergy). Those physical date sources are extracted to form six scalar observation channels in the RL environment, which will be described in details in Section 3.2.

In the example simulation, two observation channels are defined, which comprises 3 wall pressure observers located in (0.98, 0.04), (0.98, 0.14) and (0.02, 0.04), as well as 2 wave velocity observers located in (0.48, 0.06) and (0.78, 0.06). But in the RL environment, only the first wall pressure observer (0.98, 0.04) and wave velocity observer (0.48, 0.06) are selected. And the number of observation channels is limited in 64.

The RL environment is split across the `sphinxsim/rl` package:

| File | Responsibility |
| --- | --- |
| `specs.py` | Declarative, validated actuator, observation, reward and episode specifications; includes the default sloshing preset. |
| `env.py` | `SPHinXsimGymEnv`, Gymnasium-compatible `reset()` / `step()`, action normalization, observation extraction and reward calculation. |
| `backends.py` | `RolloutBackend` interface, real C++ `NativeSPHStepBackend`, and a faster deterministic mock backend. |
| `trainers.py` | CEM, NumPy PPO and optional Stable-Baselines3 trainers; evaluation, checkpoints and policy export. |
| `cli.py` | `sphinxsim rl check-env` and `sphinxsim rl rollout` commands. |
| `__init__.py` | Public API exports and Gymnasium environment registration. |

The primary data flow for each RL decision is:

Policy -> normalized action [-1, 1]
        -> SPHinXsimGymEnv.step(action)
        -> physical actuator command
        -> NativeSPHStepBackend.step(command, action_dt)
        -> C++ setControlAction() / stepByPhysical()
        -> C++ getObservationSnapshot()
        -> Gymnasium observation + reward + termination flags
        -> Policy / trainer

## 3. Sloshing-suppression RL specification

### 3.1 Action

The preset has one action channel, `baffle_vx`, that controls the horizontal kinematic velocity of `ActiveBaffle`.The property of the action is as follows:

| Property | Value |
| --- | --- |
| Action dimension | 1 |
| Gymnasium action range | `[-1, 1]` |
| Physical velocity range | `[-0.6, 0.6] m/s` |
| Maximum physical command change per decision | `0.4 m/s` |
| Control interval | `0.1 s` |

`env.py` maps normalized actions to physical velocity commands before applying the per-decision command-change limit. For example, a normalized action of `+0.5` corresponds `+0.3 m/s` in the symmetric range above, and `-0.5` corresponds `-0.3 m/s`.

The related codes are located in the function `actuators` in lines 393-403 of `SPHinXsim/sphinxsim/rl/env.py` and the parameters can be amended according to your requirements.

### 3.2 Observation

The environment exposes six normalized scalar observations, in this order:

| Index i | Channel | Source | Scale |
| --- | --- | --- | --- |
| 0 | `baffle_dx` | `ActiveBaffle` displacement in the x direction | `0.22 m` |
| 1 | `baffle_vx_obs` | `ActiveBaffle` velocity in the x direction | `0.6 m/s` |
| 2 | `right_wall_pressure` | `WallPressureObserver` probe  | `2500 Pa` |
| 3 | `mid_wave_vx` | `WaveVelocityObserver` probe in the x direction | `2.0 m/s` |
| 4 | `fluid_energy` | `FluidMechanicalEnergy` | `300 J` |
| 5 | `time_fraction` | Simulated time / episode horizon | `1` |

For these channels, the implementation computes `(raw_value [i] - offset) / scale` and clips the resulting observation according to its configured bounds, the value of offset is set as 0.

The related codes are located in the function `observations` in lines 405-453 of `SPHinXsim/sphinxsim/rl/env.py`, the function `extract_observations`  `SPHinXsim/sphinxsim/rl/env.py` in lines 334-346 of  `SPHinXsim/sphinxsim/rl/env.py`  and defination of offset value in lines 66 of `SPHinXsim/sphinxsim/rl/specs.py`, the parameters can be amended according to your requirements.

The default generic observation clip bounds are `[-10, 10]`, except `time_fraction`, which is clipped to `[0, 1]`.

The related codes are located in the defination of clip in lines 68 of `SPHinXsim/sphinxsim/rl/specs.py` and defination of clip of time_fraction in lines 450 of `SPHinXsim/sphinxsim/rl/specs.py`, the parameters can be amended according to your requirements.

### 3.3 Reward and episode

For this preset, the step reward penalizes five quantities:

r_t = -|E_{t}|/{300}
       -0.5 |P_{t}|/{2500}
       -0.05 (a_{t})^2
       -0.02 (a_t-a_{t-1})^2
       -50 (if the simulation is divergent)


wherein `E` is the recorded mechanical energy, `P` is the configured pressure probe value, and `a` is the normalized action. The terms use raw physical observation values by default.

The related codes are located in the function `reward` in lines 454-482 of `SPHinXsim/sphinxsim/rl/env.py` and the function `compute_reward` in lines 348-391 of `SPHinXsim/sphinxsim/rl/specs.py`, and the parameters can be amended according to your requirements.

Besides, the preset uses `12` steps at `action_dt = 0.1 s`, corresponding to approximately `1.2 s` of simulated physical time in one episode.

The related codes are located in the function `episode` in lines 483-487 of `SPHinXsim/sphinxsim/rl/env.py` and defination in lines 383-384 of `SPHinXsim/sphinxsim/rl/specs.py`, and the parameters can be amended according to your requirements.

## 4. Run a native SPH control episode

Save the following script as `testing_rl.py` anywhere convenient **outside generated build/output directories**; run it from your repository root.

```python
import gymnasium as gym
import numpy as np
import sphinxsim.rl  # Registers SPHinXsim Gymnasium environments

# Change this to 0.0, +0.5, or -0.5 for fixed-action comparisons.
FIXED_ACTION = 0.0

env = gym.make("SPHinXsim/SloshingSuppression2D-v0", backend="native")

try:
    obs, info = env.reset(seed=42, options={"randomize": False})
    print("Initial observation:", obs)

    episode_return = 0.0  # the initial episode return is set as 0
    for step in range(12):
        action = np.array([FIXED_ACTION], dtype=np.float32)
        obs, reward, terminated, truncated, info = env.step(action)
        episode_return += float(reward) # Add the current reward to the cumulative episode return.
        print(
            f"Step {step + 1:02d}: "   # Display the control step
            f"reward={reward:.6f}, obs={obs}, " # Display the reward and observation vector in each step
            f"physical_action={info['physical_action']}" # Display the physical actuator command after denormalization
        )
        if terminated or truncated:  # Stop if the environment terminates or reaches the configured maximum number of control steps.
            break

    print("Episode return:", episode_return)   # Display the cumulative reward of the fixed-action policy.
finally:
    env.close()  # Release the simulation backend and associated resources, even if an exception occurs during execution.
```

Run:

```bash
python testing_rl.py
```

Repeat with `FIXED_ACTION = 0.5` and `FIXED_ACTION = -0.5`. The first two observation values should reflect baffle displacement and velocity in the x direction and the two parameters can be calculated accoriding to the defination in section 3.2. For example, when `FIXED_ACTION = 0.5` is set, the obs=[0.12876214 0.5        0.         0.79922    0.89458466 0.08355682] in step 01 can be read, the baffle displacement is 0.12876214 ×  scale of displacement + offset = 0.12876214 × 0.22 m + 0 = 0.0283276708 m, and its velocity is 0.5 × scale of velocity + offset = 0.5 × 0.6 m/s +0 = 0.3 m/s. The velocity is consist with the definition of action in section 3.1, which shows that the action has applied to the baffle correctly.

In the native example, the baffle can stop moving after reaching its configured displacement constraints even while commands remain nonzero. For example, when `FIXED_ACTION = 0.5` is set, the obs=obs=[ 1.          0.          0.13808474 -0.03120967  0.4688418   1.        ] in step 12 can be read, the baffle displacement is 0.22 m and its velocity is 0 m/s. The displacement has reached the upper limit of baffle displacement and the baffle is stopped.



## 5. Rollout variability of example fixed-zero-action experiment

Six native SPH rollouts were performed using the same zero-action policy, random seed, and initial configuration by performing the file `testing_rl.py`. The resulting episode return/reward are [−11.564231	−12.288791 −11.988557 −11.548798	−11.681642	−11.973888] in the six rollouts, with a mean of −11.8410 and a sample standard deviation of 0.2923. The raw data are attached in the attachment.

After preliminary analysis, the wall-pressure term causes most of the reward fluctuation, while the fluid mechanical energy term varied over a narrower range.

When action `a` is set in 0, the expression of reward
r_t = -|E_{t}|/{300}
       -0.5 |P_{t}|/{2500}
       -0.05 (a_{t})^2
       -0.02 (a_t-a_{t-1})^2
       -50 (if the simulation is divergent)
can be simplified as
r_t = -|E_{t}|/{300}
       -0.5 |P_{t}|/{2500}
       -50 (if the simulation is divergent)

And the offset in the observation is also set as 0, so the observation value in the i-th index obs[i]=(raw_value [i] - offset) / scale can be simplified as obs[i]= raw_value[i]/ scale. Since the obs[2] = WallPressure P_{t}/{2500} and obs[4]= FluidMechanicalEnergy E_{t}/{300},  the reward can be converted as:
 r_t = -|obs[4]|
       -0.5 |obs[2]|
       -50 (if the simulation is divergent)
which means that FluidMechanicalEnergy term obs[4] has double contribution coefficient for the reward when compared to the wallpressure term obs[2].

The raw data of six rollouts in the 11th steps are as follows:
reward=-0.638923, obs=[0.         0.         0.07904497 0.04358758 0.5994003  0.91940933] for rollout =1;
reward=-1.341416, obs=[0.         0.         1.4856685  0.03752992 0.5985821  0.919166  ] for rollout =2;
reward=-1.045299, obs=[ 0.          0.         -0.8909684   0.04324714  0.5998152   0.9195378 ] for rollout =3;
reward=-0.603469, obs=[ 0.          0.         -0.00750837  0.04363122  0.59971434  0.9194331 ] for rollout =4;
reward=-0.740330, obs=[ 0.          0.         -0.28177306  0.04341402  0.59944373  0.9196181 ] for rollout =5;
reward=-1.032563, obs=[0.         0.         0.86848354 0.03761563 0.5983207  0.9193714 ] for rollout =6;

It can be seen that the wall-pressure term obs[2]= [0.07904497	1.4856685 -0.8909684 -0.00750837	-0.28177306	0.86848354] has a large fluctuation in the six rollouts, while the fluid mechanical energy term obs[4] = [0.5994003	0.5985821 0.5998152 0.59971434	0.59944373	0.5983207] varies in a narrow range.

These results indicate that the native simulation does not produce identical trajectories across repeated runs under the tested conditions. The underlying source of these differences has not yet been identified. Consequently, control policies should be evaluated over multiple rollouts rather than compared solely on the basis of individual episode returns, and average value,such as the average pressure in the surface of baffle, maybe used to reduce this fluctuation, so as to improve the training effect.

## 6. Minimal CEM training and evaluation

`trainers.py` provides a `CrossEntropyTrainer` and the `create_rl_trainer()` factory. CEM searches over parameters of a `tanh` policy and uses the returns of evaluated candidates to update its parameter distribution.

The following small experiment confirms that training can invoke the **native SPH backend** end to end. Four training episodes are not enough to demonstrate convergence.

Save as `train_sloshing_rl.py`:

```python
import gymnasium as gym
import sphinxsim.rl

from sphinxsim.rl.trainers import (
    RLAlgorithmSpec, # Define the RL algorithm and its training configuration.
    create_rl_trainer,# Construct the trainer selected by RLAlgorithmSpec.
    evaluate_passive_zero_policy, # Evaluate a reference policy that always applies zero action.
)

env = gym.make(
    "SPHinXsim/SloshingSuppression2D-v0", # Create the predefined 2D sloshing-suppression environment.
    backend="native", # The native backend advances the actual SPH simulation using the compiled C++ solver.
)

try:
    spec = RLAlgorithmSpec(
        algorithm="cem", # Configure the Cross-Entropy Method (CEM) trainer.
        seed=42, # Seed trainer sampling; this does not ensure identical SPH results.
        total_episodes=4, #intended total number of episodes is set as 4
        episodes_per_chunk=4, #each chunk runs 4 episodes
    )

    print("Evaluating zero-action baseline...", flush=True)   #Display the start of zero-action baseline
    baseline = evaluate_passive_zero_policy(env, episodes=1) # Run one complete episode by using the zero normalized action function defined in the rl/trainers.py
    print("Baseline return:", baseline.mean_return, flush=True) #Display the average episode return of the passive baseline, and since only one episode is evaluated, this equals its individual return.

    trainer = create_rl_trainer(env, spec) # Create a CEM trainer using the environment's observation/action dimensions.

    print("Starting policy training...", flush=True)   #Display the start of policy training
    metrics = trainer.train_chunk(env, episodes=4)  # Evaluate four candidate policy parameter vectors in four SPH episodes.

    print("Episodes completed:", metrics.episodes_run)  # Display the actual number of completed training episodes.
    print("Training returns:", metrics.episode_returns)   # Display the cumulative reward obtained by each candidate policy.
    print("Mean training return:", metrics.mean_return)    # Display the mean episode return across the four evaluated candidates.

    print("Evaluating trained policy...", flush=True) # Display the start of policy evaluation.
    evaluation = trainer.evaluate(env, episodes=1)  # Evaluate the best candidate stored in the CEM elite archive
    print("Evaluation return:", evaluation.mean_return)  # Display the evaluation episode return.

    trainer.save_checkpoint("Exercise/sloshing_checkpoint") # Save the CEM training state

finally:
    env.close()  # Close the Gymnasium environment and release native simulation resources.
```

Run:

```bash
python train_sloshing_rl.py
```

A recorded exploratory run produced:

| Measurement | Episode return |
| --- | ---: |
| Passive baseline (1 episode) | `−11.785654` |
| CEM candidate 1 | `−11.538785` |
| CEM candidate 2 | `−15.027985` |
| CEM candidate 3 | `−16.050235` |
| CEM candidate 4 | `−12.684651` |
| Mean training return | `−13.825414` |
| Post-training evaluation (1 episode) | `−12.458717` |

In this particular run, the highest training return was obtained by the first candidate, which used the initial zero-valued policy parameters and therefore produced zero actions. Consequently, the post-training evaluation also used the passive zero-action policy. The difference between its evaluation return and the passive baseline is consistent with the rollout variability observed in Section 5.


## 7. Adapting the framework to another SPH control problem

To adapt this workflow:

1. Create or select a `SimulationConfig` with suitable bodies, constraints, observers and recording sources.
2. Define a compatible `GymEnvSpec` with the required actuators, observations, reward terms and episode horizon.
3. Verify `GymEnvSpec.validate_against_config()` succeeds; use `SPHinXsim/Configured-v0` for custom configurations.
4. Confirm the native C++ bridge supports the requested *actuator mechanism* and the required observation keys. The current allow-listed actuator kinds are `kinematic_velocity` and `simbody_force`.
5. First validate a single `reset()` / `step()` episode, then conduct controlled baselines, and only then attempt longer policy training.

For example, a cylinder-wake control problem may require drag/lift observations or jet boundary forcing that are **not supplied automatically** by the sloshing preset. Such extensions require additional configuration and potentially C++ runtime-bridge development; they should not be assumed to work by changing only the reward formula.

## 8. Attachment
The raw data of six rollouts are as follows:
Rollout = 1:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.0179448  0.0011321  0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.684199, obs=[ 0.          0.         -5.9826894   0.0375426   0.6928545   0.66878575], physical_action=[0.0]
Step 09: reward=-0.771259, obs=[ 0.          0.         -0.10169382  0.03693513  0.7204121   0.7521358 ], physical_action=[0.0]
Step 10: reward=-0.641785, obs=[ 0.          0.         -0.05199604  0.00406705  0.61578697  0.8357362 ], physical_action=[0.0]
Step 11: reward=-0.638923, obs=[0.         0.         0.07904497 0.04358758 0.5994003  0.91940933], physical_action=[0.0]
Step 12: reward=-0.591088, obs=[ 0.          0.         -0.00506364  0.0276272   0.5885559   1.        ], physical_action=[0.0]
Episode return: -11.564231027369935

Rollout = 2:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.01794481 0.00113211 0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.685071, obs=[ 0.          0.         -5.9844503   0.03754264  0.6928461   0.66878575], physical_action=[0.0]
Step 09: reward=-0.775012, obs=[ 0.          0.         -0.10878942  0.03693493  0.7206169   0.75213933], physical_action=[0.0]
Step 10: reward=-0.643950, obs=[ 0.          0.         -0.05353316  0.00406065  0.61718374  0.83570504], physical_action=[0.0]
Step 11: reward=-1.341416, obs=[0.         0.         1.4856685  0.03752992 0.5985821  0.919166  ], physical_action=[0.0]
Step 12: reward=-0.606364, obs=[0.         0.         0.02292407 0.03261203 0.59490246 1.        ], physical_action=[0.0]
Episode return: -12.288791315851181

Rollout = 3:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.01794481 0.0011321  0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.684575, obs=[ 0.          0.         -5.9834485   0.03754262  0.6928509   0.66878575], physical_action=[0.0]
Step 09: reward=-0.772900, obs=[ 0.          0.         -0.10479604  0.03693505  0.72050214  0.75213736], physical_action=[0.0]
Step 10: reward=-0.642652, obs=[ 0.          0.         -0.05267186  0.00406448  0.6163164   0.8357235 ], physical_action=[0.0]
Step 11: reward=-1.045299, obs=[ 0.          0.         -0.8909684   0.04324714  0.5998152   0.9195378 ], physical_action=[0.0]
Step 12: reward=-0.606153, obs=[ 0.          0.         -0.03397487  0.02798231  0.5891653   1.        ], physical_action=[0.0]
Episode return: -11.988556995408748

Rollout = 4:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.0179448  0.0011321  0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.684389, obs=[ 0.          0.         -5.9830723   0.03754261  0.69285274  0.66878575], physical_action=[0.0]
Step 09: reward=-0.772092, obs=[ 0.          0.         -0.10326744  0.03693509  0.72045785  0.7521366 ], physical_action=[0.0]
Step 10: reward=-0.642213, obs=[ 0.          0.         -0.05234076  0.00406577  0.61604273  0.83573   ], physical_action=[0.0]
Step 11: reward=-0.603469, obs=[ 0.          0.         -0.00750837  0.04363122  0.59971434  0.9194331 ], physical_action=[0.0]
Step 12: reward=-0.609658, obs=[0.         0.         0.04219085 0.02750978 0.5885629  1.        ], physical_action=[0.0]
Episode return: -11.548797810020393

Rollout = 5:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.01794481 0.0011321  0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.684855, obs=[ 0.          0.         -5.9840126   0.03754263  0.6928482   0.66878575], physical_action=[0.0]
Step 09: reward=-0.774097, obs=[ 0.          0.         -0.10705988  0.03693498  0.7205673   0.7521385 ], physical_action=[0.0]
Step 10: reward=-0.643356, obs=[ 0.          0.         -0.0531567   0.00406236  0.6167778   0.8357133 ], physical_action=[0.0]
Step 11: reward=-0.740330, obs=[ 0.          0.         -0.28177306  0.04341402  0.59944373  0.9196181 ], physical_action=[0.0]
Step 12: reward=-0.602026, obs=[ 0.          0.         -0.02608744  0.02790332  0.5889826   1.        ], physical_action=[0.0]
Episode return: -11.681641827554994

Rollout = 6:
Step 01: reward=-0.892542, obs=[0.        0.        0.        0.7742717 0.892542  0.0835157], physical_action=[0.0]
Step 02: reward=-0.752828, obs=[0.         0.         0.         0.06301587 0.75282776 0.16700266], physical_action=[0.0]
Step 03: reward=-0.726824, obs=[0.         0.         0.         0.06086472 0.7268243  0.25054127], physical_action=[0.0]
Step 04: reward=-0.718809, obs=[0.         0.         0.         0.03476381 0.7188092  0.33401072], physical_action=[0.0]
Step 05: reward=-0.776473, obs=[ 0.          0.         -0.16167249  0.04801851  0.6956365   0.41792005], physical_action=[0.0]
Step 06: reward=-0.690964, obs=[ 0.          0.         -0.01895601  0.03553572  0.6814861   0.50148034], physical_action=[0.0]
Step 07: reward=-0.678537, obs=[0.         0.         0.01794482 0.00113211 0.66956484 0.5849993 ], physical_action=[0.0]
Step 08: reward=-3.685280, obs=[ 0.          0.         -5.9848714   0.03754264  0.6928441   0.66878575], physical_action=[0.0]
Step 09: reward=-0.775883, obs=[ 0.          0.         -0.11043752  0.03693489  0.7206638   0.75214016], physical_action=[0.0]
Step 10: reward=-0.644576, obs=[ 0.          0.         -0.05390631  0.00405965  0.6176233   0.8356964 ], physical_action=[0.0]
Step 11: reward=-1.032563, obs=[0.         0.         0.86848354 0.03761563 0.5983207  0.9193714 ], physical_action=[0.0]
Step 12: reward=-0.598609, obs=[0.         0.         0.01596673 0.03704124 0.5906258  1.        ], physical_action=[0.0]
Episode return: -11.97388790947157