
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
