"""Standalone CLI subcommands for inspecting and replaying SPHinXsim Gymnasium environments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import numpy as np

from .specs import GymEnvSpec, default_sloshing_suppression_env_spec
from .trainers import load_exported_policy


def configure_rl_parser(subparsers, project_root: Path) -> None:
    rl = subparsers.add_parser(
        "rl",
        help="Inspect, check, and replay Gymnasium RL environments and exported policies.",
    )
    rl.set_defaults(rl_project_root=str(project_root))
    commands = rl.add_subparsers(dest="rl_command", required=True)

    check = commands.add_parser(
        "check-env",
        help="Validate a GymEnvSpec against a config JSON and run Gymnasium check_env.",
    )
    check.add_argument("--spec", default=None, help="JSON file containing a GymEnvSpec (defaults to 2D sloshing preset).")
    check.add_argument("--config", default=None, help="SimulationConfig JSON file to cross-validate.")
    check.add_argument("--backend", choices=("mock", "native", "auto"), default="mock")
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=cmd_rl_check_env)

    rollout = commands.add_parser(
        "rollout",
        help="Replay an exported RL policy bundle (or zero baseline) and report episode return.",
    )
    rollout.add_argument("policy_dir", help="Promoted RL policy bundle directory.")
    rollout.add_argument("--backend", choices=("mock", "native", "auto"), default="auto")
    rollout.add_argument("--output-dir", default=None, help="Optional directory for recorded VTP frames.")
    rollout.add_argument("--seed", type=int, default=42)
    rollout.add_argument("--json", action="store_true")
    rollout.set_defaults(func=cmd_rl_rollout)


def cmd_rl_check_env(args: argparse.Namespace) -> int:
    try:
        from gymnasium.utils.env_checker import check_env
        from .env import SPHinXsimGymEnv

        spec = (
            GymEnvSpec.model_validate_json(Path(args.spec).read_text(encoding="utf-8"))
            if args.spec
            else default_sloshing_suppression_env_spec()
        )
        config_path = Path(args.config).resolve() if args.config else None
        if config_path is not None:
            spec.validate_against_config(
                json.loads(config_path.read_text(encoding="utf-8"))
            )
        env = SPHinXsimGymEnv(
            spec,
            config_path=config_path,
            backend=args.backend,
        )
        try:
            check_env(env, skip_render_check=False)
        finally:
            env.close()
        payload = {
            "ok": True,
            "env_id": spec.env_id,
            "fingerprint": spec.fingerprint,
            "action_dim": len(spec.actuators),
            "observation_dim": len(spec.observations),
            "backend": args.backend,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(
                f"RL environment {spec.env_id!r} passed Gymnasium check_env "
                f"(act_dim={payload['action_dim']}, obs_dim={payload['observation_dim']})."
            )
        return 0
    except Exception as exc:
        print(f"RL check-env failed: {exc}", file=sys.stderr)
        return 1


def cmd_rl_rollout(args: argparse.Namespace) -> int:
    try:
        from .env import SPHinXsimGymEnv

        bundle = Path(args.policy_dir).resolve()
        env_spec = GymEnvSpec.model_validate_json(
            (bundle / "env_spec.json").read_text(encoding="utf-8")
        )
        cfg_path = bundle / "config.json"
        policy = load_exported_policy(bundle)
        if policy.manifest.get("env_spec_fingerprint") != env_spec.fingerprint:
            raise ValueError("Policy bundle env_spec fingerprint mismatch.")

        env = SPHinXsimGymEnv(
            env_spec,
            config_path=cfg_path if cfg_path.is_file() else None,
            backend=args.backend,
            work_root=bundle / ".rollout_work",
        )
        try:
            opts = {"randomize": False}
            if args.output_dir:
                opts["record_output_dir"] = str(Path(args.output_dir).resolve())
            obs, info = env.reset(seed=args.seed, options=opts)
            total_return = 0.0
            steps = 0
            done = False
            while not done:
                act = policy.predict(obs, deterministic=True)
                obs, reward, terminated, truncated, info = env.step(act)
                total_return += float(reward)
                steps += 1
                done = bool(terminated or truncated)
        finally:
            env.close()

        result = {
            "ok": True,
            "env_id": env_spec.env_id,
            "algorithm": policy.manifest.get("algorithm"),
            "steps": steps,
            "episode_return": total_return,
            "diverged": bool(info.get("diverged", False)),
            "output_dir": str(Path(args.output_dir).resolve()) if args.output_dir else None,
        }
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(
                f"Rollout complete ({steps} steps): return={total_return:.6g} "
                f"(algorithm={result['algorithm']})"
            )
        return 0
    except Exception as exc:
        print(f"RL rollout failed: {exc}", file=sys.stderr)
        return 1
