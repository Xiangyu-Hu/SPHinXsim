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