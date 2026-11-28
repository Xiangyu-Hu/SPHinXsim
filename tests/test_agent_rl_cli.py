"""Subprocess CLI acceptance tests for AgentCAE RL workflows and `sphinxsim rl`."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

pytest.importorskip("gymnasium")


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SLOSHING_CONFIG = (
    PROJECT_ROOT / "project" / "simulation" / "2d_sloshing_suppression" / "config.json"
)


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["SPHINXSIM_LLM_PROVIDER"] = "mock"
    env.pop("SPHINXSIM_RUN_REAL_RL", None)
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, (str(PROJECT_ROOT), env.get("PYTHONPATH", "")))
    )
    return subprocess.run(
        [sys.executable, "-m", "sphinxsim", *arguments],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )


def test_rl_cli_check_env_and_agent_rl_lifecycle_to_promoted_rollout(
    build_temp_path: Path,
) -> None:
    checked = run_cli(
        "rl",
        "check-env",
        "--config",
        str(SLOSHING_CONFIG),
        "--backend",
        "mock",
        "--json",
    )
    assert checked.returncode == 0, checked.stderr
    check_payload = json.loads(checked.stdout)
    assert check_payload["ok"] is True
    assert check_payload["action_dim"] == 1
    assert check_payload["observation_dim"] == 6

    workspace = build_temp_path / f"cli_rl_{uuid4().hex}"
    common = ("agent", "--workspace", str(workspace))

    started = run_cli(
        *common,
        "start",
        "Train a Gymnasium reinforcement learning policy for sloshing suppression.",
        "--workflow-id",
        "rl_cli_01",
        "--no-approval",
        "--json",
    )
    assert started.returncode == 0, started.stderr
    start_status = json.loads(started.stdout)
    assert start_status["workflow_kind"] == "rl"
    assert start_status["status"] == "completed"
    assert start_status["best_eval_return"] > start_status["baseline_return"]

    inspected = run_cli(*common, "status", "rl_cli_01", "--json")
    assert inspected.returncode == 0, inspected.stderr
    assert json.loads(inspected.stdout) == start_status

    reported = run_cli(*common, "report", "rl_cli_01", "--json")
    assert reported.returncode == 0, reported.stderr
    report = json.loads(reported.stdout)
    assert report["workflow_kind"] == "rl"
    assert report["succeeded"] is True

    promoted_dir = build_temp_path / f"promoted_policy_{uuid4().hex}"
    promoted = run_cli(
        *common,
        "promote",
        "rl_cli_01",
        str(promoted_dir),
        "--json",
    )
    assert promoted.returncode == 0, promoted.stderr
    promote_payload = json.loads(promoted.stdout)
    assert promote_payload["workflow_kind"] == "rl"
    assert (promoted_dir / "policy_manifest.json").is_file()
    assert (promoted_dir / "env_spec.json").is_file()
    assert (promoted_dir / "config.json").is_file()

    rollout_vtp_dir = build_temp_path / f"rollout_vtp_{uuid4().hex}"
    replayed = run_cli(
        "rl",
        "rollout",
        str(promoted_dir),
        "--backend",
        "mock",
        "--output-dir",
        str(rollout_vtp_dir),
        "--json",
    )
    assert replayed.returncode == 0, replayed.stderr
    replay_payload = json.loads(replayed.stdout)
    assert replay_payload["ok"] is True
    assert replay_payload["episode_return"] > start_status["baseline_return"]
    assert list((rollout_vtp_dir / "output").glob("WaterBody_*.vtp"))
