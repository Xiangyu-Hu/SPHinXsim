"""Tests for Windows cross-drive MCP fallback, MCP RL operations, and interactive shell RL commands."""

from __future__ import annotations

import argparse
import io
import json
import math
import os
from pathlib import Path

import pytest

from sphinxsim.agent.mcp_execution import MCPExecutionClient
from sphinxsim.agent.runtime import _resolve_mcp_root


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SLOSHING_CONFIG = PROJECT_ROOT / "project" / "simulation" / "2d_sloshing_suppression" / "config.json"
COLUMN_COLLAPSE_CONFIG = (
    PROJECT_ROOT
    / "tests"
    / "test_simulation"
    / "test_2d_simulation"
    / "cases"
    / "column_collapse"
    / "config.json"
)


def test_resolve_mcp_root_and_prepare_case_cross_drive_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_cross_drive(paths):
        del paths
        raise ValueError("Paths don't have the same drive")

    monkeypatch.setattr(os.path, "commonpath", _raise_cross_drive)
    ws = tmp_path / "workspace"
    ws.mkdir()
    assert _resolve_mcp_root(PROJECT_ROOT, ws) == ws

    # COLUMN_COLLAPSE_CONFIG is outside `ws`, so MCPExecutionClient.relative() raises ValueError,
    # exercising the cross-drive CaseWorkspace fallback without spawning an MCP subprocess.
    client = MCPExecutionClient(cwd=PROJECT_ROOT, root=ws)

    def _forbid_mcp_call(*_args, **_kwargs):
        raise AssertionError("MCP call should not be invoked when cross-drive fallback triggers")

    monkeypatch.setattr(client, "call", _forbid_mcp_call)
    staged = ws / "cases" / "config.json"
    res = client.prepare_case(COLUMN_COLLAPSE_CONFIG, staged)
    assert Path(res) == staged
    assert staged.is_file()


def test_operations_apply_parameter_patches_and_rl_env_inspect(tmp_path: Path) -> None:
    pytest.importorskip("jsonschema")
    from sphinxsim.operations import Operations

    ops = Operations(tmp_path)
    staged_rel = "case/config.json"
    dest = tmp_path / staged_rel
    dest.parent.mkdir(parents=True)
    dest.write_text(SLOSHING_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")

    patched = ops.call(
        "apply_parameter_patches",
        {
            "config_file": staged_rel,
            "patches": [
                {
                    "name": "baffle_x",
                    "value": 0.62,
                    "patch_target": {
                        "path": "geometries.primitives",
                        "match": {"name": "BaffleBox"},
                        "field_path": "transform.translation",
                        "index": 0,
                    },
                }
            ],
        },
    )
    assert patched["config_file"] == staged_rel
    assert patched["applied_values"]["baffle_x"] == pytest.approx(0.62)

    inspected = ops.call(
        "rl_env_inspect",
        {
            "config_file": staged_rel,
            "backend": "mock",
        },
    )
    assert inspected["env_id"] == "sloshing_suppression_2d"
    assert inspected["action_space"]["shape"] == [1]
    assert inspected["observation_space"]["shape"] == [6]
    assert len(inspected["fingerprint"]) == 64

    # Also verify degree -> radian conversion through Operations
    col_rel = "soil/config.json"
    col_dest = tmp_path / col_rel
    col_dest.parent.mkdir(parents=True)
    col_dest.write_text(COLUMN_COLLAPSE_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    col_before = json.loads(col_dest.read_text(encoding="utf-8"))
    soil_name = col_before["continuum_bodies"][0]["name"]

    ops.call(
        "apply_parameter_patches",
        {
            "config_file": col_rel,
            "patches": [
                {
                    "name": "soil_friction",
                    "value": 28.0,
                    "patch_target": {
                        "path": "continuum_bodies",
                        "match": {"name": soil_name},
                        "field_path": "material.friction_angle",
                        "scale": math.pi / 180.0,
                    },
                }
            ],
        },
    )
    soil_doc = json.loads(col_dest.read_text(encoding="utf-8"))
    assert soil_doc["continuum_bodies"][0]["material"]["friction_angle"] == pytest.approx(math.radians(28.0))


def test_interactive_shell_rl_session_and_mcp_policy_rollout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pytest.importorskip("gymnasium")
    pytest.importorskip("jsonschema")
    pytest.importorskip("qtpy")
    from sphinxsim import cli
    from sphinxsim.operations import Operations
    from sphinxsim.rl import (
        CrossEntropyTrainer,
        RLAlgorithmSpec,
        SPHinXsimGymEnv,
        default_sloshing_suppression_env_spec,
    )

    cfg_copy = tmp_path / "sloshing.json"
    cfg_copy.write_text(SLOSHING_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")

    commands = iter(
        [
            f"load {cfg_copy}",
            "rl init --backend mock --json",
            "rl info --json",
            "rl reset --seed 7 --json",
            "rl step --zero --json",
            "rl step 0.25 --json",
            "rl rollout --episodes 1 --seed 7 --json",
            "rl close --json",
            "exit",
        ]
    )
    monkeypatch.setattr(cli, "_read_shell_input", lambda _prompt, _rt=None: next(commands))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))

    rc = cli.cmd_shell(argparse.Namespace(config_file=None, root=str(tmp_path)))
    assert rc == 0
    captured = capsys.readouterr()
    json_lines = [
        json.loads(line)
        for line in captured.out.splitlines()
        if line.strip().startswith("{") and line.strip().endswith("}")
    ]
    assert len(json_lines) == 7
    assert json_lines[0]["data"]["env_id"] == "sloshing_suppression_2d"
    assert json_lines[1]["data"]["action_space"]["shape"] == [1]
    assert json_lines[2]["data"]["episode"] == 1
    assert json_lines[3]["data"]["info"]["step_count"] == 1
    assert json_lines[4]["data"]["info"]["step_count"] == 2
    assert json_lines[5]["data"]["policy"] == "zero"
    assert json_lines[6]["data"]["closed"] is True

    # Export a policy bundle inside tmp_path and replay it via MCP rl_policy_rollout
    spec = default_sloshing_suppression_env_spec()
    env = SPHinXsimGymEnv(spec, config_path=cfg_copy, backend="mock", work_root=tmp_path / "work")
    try:
        trainer = CrossEntropyTrainer(
            int(env.observation_space.shape[0]),
            int(env.action_space.shape[0]),
            RLAlgorithmSpec(algorithm="cem", total_episodes=4, episodes_per_chunk=4, seed=11),
        )
        trainer.train_chunk(env, episodes=4)
        bundle_dir = tmp_path / "exported_policy"
        trainer.export_policy(bundle_dir, env_spec_fingerprint=spec.fingerprint)
        (bundle_dir / "env_spec.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        (bundle_dir / "config.json").write_text(cfg_copy.read_text(encoding="utf-8"), encoding="utf-8")
    finally:
        env.close()

    ops = Operations(tmp_path)
    rollout_res = ops.call(
        "rl_policy_rollout",
        {
            "policy_dir": "exported_policy",
            "backend": "mock",
            "seed": 11,
        },
    )
    assert rollout_res["env_id"] == "sloshing_suppression_2d"
    assert rollout_res["algorithm"] == "cem"
    assert rollout_res["steps"] == spec.episode.max_steps
    assert rollout_res["diverged"] is False
