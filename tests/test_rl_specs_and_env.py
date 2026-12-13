"""Unit tests for declarative GymEnvSpec safety contracts and SPHinXsimGymEnv."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
from pydantic import ValidationError
import pytest

gym = pytest.importorskip("gymnasium")
from gymnasium.utils.env_checker import check_env

from sphinxsim.rl import (
    SPHinXsimGymEnv,
    default_sloshing_suppression_env_spec,
)
from sphinxsim.rl.specs import GymEnvSpec


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SLOSHING_CONFIG = (
    PROJECT_ROOT / "project" / "simulation" / "2d_sloshing_suppression" / "config.json"
)


def test_sloshing_case_validates_against_default_gym_env_spec() -> None:
    spec = default_sloshing_suppression_env_spec()
    payload = json.loads(SLOSHING_CONFIG.read_text(encoding="utf-8"))
    spec.validate_against_config(payload)
    assert len(spec.fingerprint) == 64


def test_gym_env_spec_rejects_injected_code_and_unknown_channels() -> None:
    raw = default_sloshing_suppression_env_spec().model_dump(mode="json")
    raw["reward"]["python_code"] = "__import__('os').system('echo unsafe')"
    with pytest.raises(ValidationError, match="extra"):
        GymEnvSpec.model_validate(raw)

    bad_ref = default_sloshing_suppression_env_spec().model_dump(mode="json")
    bad_ref["reward"]["terms"][0]["channel_id"] = "non_existent_sensor"
    with pytest.raises(ValidationError, match="unknown observation channel"):
        GymEnvSpec.model_validate(bad_ref)


def test_gym_env_spec_cross_validation_catches_missing_actuator_or_observer() -> None:
    payload = json.loads(SLOSHING_CONFIG.read_text(encoding="utf-8"))

    bad_actuator = default_sloshing_suppression_env_spec().model_dump(mode="json")
    bad_actuator["actuators"][0]["body_name"] = "WallBoundary"
    spec_bad_act = GymEnvSpec.model_validate(bad_actuator)
    with pytest.raises(ValueError, match="kinematic_controlled"):
        spec_bad_act.validate_against_config(payload)

    bad_observer = default_sloshing_suppression_env_spec().model_dump(mode="json")
    bad_observer["observations"][2]["source_name"] = "MissingObserver"
    spec_bad_obs = GymEnvSpec.model_validate(bad_observer)
    with pytest.raises(ValueError, match="unknown observer"):
        spec_bad_obs.validate_against_config(payload)


def test_sphinxsim_gym_env_passes_gymnasium_check_env() -> None:
    env = SPHinXsimGymEnv(
        default_sloshing_suppression_env_spec(),
        config_path=SLOSHING_CONFIG,
        backend="mock",
        render_mode="rgb_array",
    )
    try:
        check_env(env, skip_render_check=False)
        frame = env.render()
        assert frame is not None and frame.shape == (120, 240, 3)
    finally:
        env.close()


def test_registered_gymnasium_make_and_deterministic_seeding(tmp_path: Path) -> None:
    env = gym.make("SPHinXsim/SloshingSuppression2D-v0", backend="mock")
    try:
        obs1, info1 = env.reset(seed=123, options={"record_output_dir": str(tmp_path / "ep1")})
        obs1_next, r1, term1, trunc1, _ = env.step(np.array([0.5], dtype=np.float32))

        obs2, _ = env.reset(seed=123)
        obs2_next, r2, term2, trunc2, _ = env.step(np.array([0.5], dtype=np.float32))

        assert np.allclose(obs1, obs2)
        assert np.allclose(obs1_next, obs2_next)
        assert r1 == pytest.approx(r2)
        assert term1 is False and trunc1 is False
        assert term2 is False and trunc2 is False
        assert info1["diverged"] is False
        assert list((tmp_path / "ep1" / "output").glob("WaterBody_*.vtp"))
    finally:
        env.close()


def test_env_handles_slew_rate_and_non_finite_backend_divergence() -> None:
    class DivergingBackend:
        dimension = 2

        def prepare_once(self) -> None:
            pass

        def reset(self, *, seed=None, record_output_dir=None):
            return {
                "time": [0.0],
                "step": [0.0],
                "finite": [1.0],
                "body:ActiveBaffle:displacement": [0.0, 0.0],
                "body:ActiveBaffle:velocity": [0.0, 0.0],
                "observer:WallPressureObserver": [10.0, 5.0, 0.0],
                "observer:WaveVelocityObserver": [0.1, 0.0, 0.1, 0.0],
                "energy:FluidMechanicalEnergy": [50.0],
            }

        def step(self, control_commands, action_dt):
            return {"time": [action_dt], "finite": [0.0]}

        def close(self) -> None:
            pass

    spec = default_sloshing_suppression_env_spec()
    env = SPHinXsimGymEnv(spec, backend=DivergingBackend())
    try:
        env.reset(seed=0)
        _, reward, terminated, truncated, info = env.step(np.array([1.0], dtype=np.float32))
        assert terminated is True
        assert truncated is False
        assert info["diverged"] is True
        assert reward == pytest.approx(-spec.reward.divergence_penalty)
    finally:
        env.close()


def test_cli_and_capabilities_work_when_gymnasium_is_absent() -> None:
    """Guard the wheel-smoke CI job where optional .[rl] (gymnasium) is not installed."""
    code = (
        "import json, os, sys; "
        f"sys.path.insert(0, {str(PROJECT_ROOT)!r}); "
        "sys.modules['gymnasium'] = None; "
        "import sphinxsim.agent; "
        "from sphinxsim.cli import main; "
        "assert main(['capabilities', '--json']) == 0"
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    constraint_names = {c["name"] for c in payload["data"]["capabilities"]["constraints"]}
    extra_constraint_names = {
        c["name"] for c in payload["data"]["capabilities"]["extra_constraints"]
    }
    assert {"fixed", "simbody"}.issubset(constraint_names)
    assert "kinematic_controlled" in extra_constraint_names
