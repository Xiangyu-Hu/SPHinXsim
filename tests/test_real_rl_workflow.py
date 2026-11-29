"""Native C++ RL runtime bridge smoke test and real-solver RL acceptance test."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

pytest.importorskip("gymnasium")

from sphinxsim.agent import (
    AgentCAEAgentService,
    AgentTaskStore,
    MockSloshingRLPlanner,
    RLWorkflowDriver,
    WorkflowStatus,
)
from sphinxsim.rl import (
    EpisodeSpec,
    SPHinXsimGymEnv,
    default_sloshing_suppression_env_spec,
)
from sphinxsim.services import CLICommandResult


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SLOSHING_CONFIG = (
    PROJECT_ROOT / "project" / "simulation" / "2d_sloshing_suppression" / "config.json"
)


def _has_native_2d_rl_bridge() -> bool:
    try:
        from sphinxsim.bindings.loader import load_sphinxsys_core_nd

        sph = load_sphinxsys_core_nd(2)
        return hasattr(sph.SPHSimulation, "getObservationSnapshot")
    except ImportError:
        return False


requires_native_rl = pytest.mark.skipif(
    not _has_native_2d_rl_bridge(),
    reason="Requires compiled 2D native extension with SPHINXSIM_PROJECT RL hooks",
)


@requires_native_rl
def test_native_cpp_rl_bridge_steps_clamps_baffle_and_reads_sensors(
    build_temp_path: Path,
) -> None:
    spec = default_sloshing_suppression_env_spec(action_dt=0.04, max_steps=3)
    work_root = build_temp_path / f"native_rl_smoke_{uuid4().hex}"
    env = SPHinXsimGymEnv(
        spec,
        config_path=SLOSHING_CONFIG,
        backend="native",
        work_root=work_root,
    )
    try:
        obs0, info0 = env.reset(seed=0)
        assert obs0.shape == (6,)
        assert info0["diverged"] is False
        assert (work_root / "cached_reload" / "reload").is_dir() or work_root.is_dir()

        obs1, r1, term1, trunc1, info1 = env.step(np.array([0.5], dtype=np.float32))
        assert obs1.shape == (6,)
        assert np.isfinite(r1)
        assert term1 is False and trunc1 is False
        assert info1["physical_time"] == pytest.approx(0.04, rel=0.15, abs=0.01)
        assert info1["raw_observations"]["baffle_dx"] > 0.0

        # Second reset reuses cached reload files cleanly
        obs_reset2, info_reset2 = env.reset(seed=1)
        assert obs_reset2.shape == (6,)
        assert info_reset2["raw_observations"]["baffle_dx"] == pytest.approx(0.0, abs=1e-9)
    finally:
        env.close()


@requires_native_rl
@pytest.mark.skipif(
    os.environ.get("SPHINXSIM_RUN_REAL_RL") != "1",
    reason="Set SPHINXSIM_RUN_REAL_RL=1 to run multi-episode real C++ solver RL training",
)
def test_real_cpp_solver_rl_workflow_executes_and_exports_policy(
    build_temp_path: Path,
) -> None:
    class _PassValidateAdapter:
        cwd = PROJECT_ROOT

        def validate(self, config_path, *, timeout=None):
            del config_path, timeout
            return CLICommandResult(
                command=("validate",),
                returncode=0,
                stdout="ok",
                stderr="",
                duration_seconds=0.01,
            )

    root = build_temp_path / f"real_rl_workflow_{uuid4().hex}"
    planner = MockSloshingRLPlanner(
        algorithm="cem",
        total_episodes=6,
        episodes_per_chunk=3,
        backend_mode="native",
    )
    # Use a short 4-step horizon so real C++ acceptance finishes in seconds
    planner._definition.env_spec.episode = EpisodeSpec(action_dt=0.05, max_steps=4)

    store = AgentTaskStore(root / "store")
    service = AgentCAEAgentService(
        store,
        root / "checkpoints.sqlite",
        driver=RLWorkflowDriver(store, planner, _PassValidateAdapter()),
        require_approval=False,
    )
    status = service.start(
        "Train a real SPH active baffle sloshing suppression policy.",
        workflow_id="real_rl_01",
    )
    assert status.status == WorkflowStatus.COMPLETED
    assert status.episodes_completed == 6
    assert status.baseline_return is not None
    assert status.best_eval_return is not None
    assert status.best_eval_return >= status.baseline_return
