"""Tests for built-in CEM and NumPy-PPO trainers, checkpoints, and policy export."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gymnasium")

from sphinxsim.rl import (
    RLAlgorithmSpec,
    SPHinXsimGymEnv,
    create_rl_trainer,
    default_sloshing_suppression_env_spec,
    evaluate_passive_zero_policy,
    load_exported_policy,
)


def test_cem_trainer_improves_over_passive_baseline_and_roundtrips_checkpoint(
    tmp_path: Path,
) -> None:
    spec = default_sloshing_suppression_env_spec()
    env = SPHinXsimGymEnv(spec, backend="mock")
    try:
        baseline = evaluate_passive_zero_policy(env, episodes=1, seed=42)
        algo = RLAlgorithmSpec(
            algorithm="cem",
            seed=42,
            total_episodes=16,
            episodes_per_chunk=8,
            eval_episodes=1,
        )
        trainer = create_rl_trainer(env, algo)
        trainer.train_chunk(env, episodes=8)
        ckpt_dir = trainer.save_checkpoint(tmp_path / "ckpt_1")

        # Fork two trainers from the same checkpoint and verify identical continuation
        restored_a = create_rl_trainer(env, algo)
        restored_b = create_rl_trainer(env, algo)
        restored_a.load_checkpoint(ckpt_dir)
        restored_b.load_checkpoint(ckpt_dir)

        metrics_a = restored_a.train_chunk(env, episodes=8)
        metrics_b = restored_b.train_chunk(env, episodes=8)
        assert metrics_a.episode_returns == pytest.approx(metrics_b.episode_returns)

        final_eval = restored_a.evaluate(env, episodes=1)
        assert final_eval.mean_return > baseline.mean_return

        export_dir = restored_a.export_policy(
            tmp_path / "exported",
            env_spec_fingerprint=spec.fingerprint,
        )
        runner = load_exported_policy(export_dir)
        obs, _ = env.reset(seed=42, options={"randomize": False})
        ep_ret = 0.0
        done = False
        while not done:
            obs, r, term, trunc, _ = env.step(runner.predict(obs))
            ep_ret += float(r)
            done = bool(term or trunc)
        assert ep_ret == pytest.approx(final_eval.mean_return)
    finally:
        env.close()


def test_numpy_ppo_trainer_runs_and_checkpoints_cleanly(tmp_path: Path) -> None:
    spec = default_sloshing_suppression_env_spec()
    env = SPHinXsimGymEnv(spec, backend="mock")
    try:
        algo = RLAlgorithmSpec(
            algorithm="numpy_ppo",
            seed=7,
            total_episodes=12,
            episodes_per_chunk=6,
            hidden_sizes=(8,),
        )
        trainer = create_rl_trainer(env, algo)
        chunk = trainer.train_chunk(env, episodes=6)
        assert chunk.episodes_run == 6
        ckpt = trainer.save_checkpoint(tmp_path / "ppo_ckpt")

        reloaded = create_rl_trainer(env, algo)
        reloaded.load_checkpoint(ckpt)
        assert reloaded.episodes_completed == 6
        eval_res = reloaded.evaluate(env, episodes=1)
        assert eval_res.episodes_run == 1

        bundle = reloaded.export_policy(
            tmp_path / "ppo_bundle",
            env_spec_fingerprint=spec.fingerprint,
        )
        runner = load_exported_policy(bundle)
        obs, _ = env.reset(seed=7)
        act = runner.predict(obs)
        assert act.shape == (1,)
    finally:
        env.close()
