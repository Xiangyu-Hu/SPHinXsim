"""Execution backends powering SPHinXsimGymEnv (native C++ solver & deterministic mock)."""

from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
from typing import Any, Protocol

import numpy as np


class RolloutBackend(Protocol):
    """Step-level simulation backend consumed by SPHinXsimGymEnv."""

    dimension: int

    def prepare_once(self) -> None: ...

    def reset(
        self,
        *,
        seed: int | None = None,
        record_output_dir: Path | None = None,
    ) -> dict[str, list[float]]: ...

    def step(
        self,
        control_commands: dict[tuple[str, str], list[float]],
        action_dt: float,
    ) -> dict[str, list[float]]: ...

    def close(self) -> None: ...


class NativeSPHStepBackend:
    """In-process pybind11 SPHSimulation backend with cached particle reload resets."""

    def __init__(
        self,
        config_path: str | Path,
        work_root: str | Path,
    ) -> None:
        from sphinxsim.bindings.loader import load_sphinxsys_core_nd
        from sphinxsim.config.schemas import SimulationConfig
        from sphinxsim.runtime.physics import check_config

        self.config_path = Path(config_path).resolve()
        self.work_root = Path(work_root).resolve()
        self.work_root.mkdir(parents=True, exist_ok=True)

        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        normalized, _ = check_config(raw)
        self._validated_payload = normalized
        parsed = SimulationConfig.model_validate(normalized)
        dim = parsed._infer_spatial_dim()
        if dim not in (2, 3):
            raise ValueError("NativeSPHStepBackend requires a 2D or 3D configuration")
        self.dimension = int(dim)
        self._sph = load_sphinxsys_core_nd(self.dimension)
        self._cached_reload_root = self.work_root / "cached_reload"
        self._prepared = False
        self._sim: Any = None
        self._episode_counter = 0

    def prepare_once(self) -> None:
        if self._prepared and (self._cached_reload_root / "reload").is_dir():
            return
        if self._cached_reload_root.exists():
            shutil.rmtree(self._cached_reload_root)
        self._cached_reload_root.mkdir(parents=True, exist_ok=True)
        prep_cfg_path = self._cached_reload_root / "prep_config.json"
        payload = deepcopy(self._validated_payload)
        payload["log_level"] = "error"
        prep_cfg_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        sim = self._sph.SPHSimulation(
            str(prep_cfg_path), str(self._cached_reload_root), False
        )
        sim.buildGeometries()
        sim.generateParticles(False)
        del sim
        self._prepared = True

    def reset(
        self,
        *,
        seed: int | None = None,
        record_output_dir: Path | None = None,
    ) -> dict[str, list[float]]:
        del seed
        self.prepare_once()
        self._sim = None
        self._sph.releaseFileLogger()
        self._episode_counter += 1

        recording = record_output_dir is not None
        if record_output_dir is not None:
            ep_root = Path(record_output_dir).resolve()
        else:
            ep_root = self.work_root / "scratch_episode"

        if ep_root.exists():
            shutil.rmtree(ep_root)
        ep_root.mkdir(parents=True, exist_ok=True)

        src_reload = self._cached_reload_root / "reload"
        if src_reload.is_dir():
            shutil.copytree(src_reload, ep_root / "reload")

        ep_cfg = deepcopy(self._validated_payload)
        ep_cfg["log_level"] = "error"
        if not recording:
            end_time = float(ep_cfg.get("solver_parameters", {}).get("end_time") or 10.0)
            ep_cfg.setdefault("solver_parameters", {})["output_interval"] = max(
                end_time * 100.0, 1000.0
            )
            ep_cfg["solver_parameters"]["observation_interval"] = 1_000_000
            ep_cfg["solver_parameters"]["screen_interval"] = 1_000_000

        cfg_file = ep_root / "episode_config.json"
        cfg_file.write_text(json.dumps(ep_cfg, indent=2), encoding="utf-8")

        sim = self._sph.SPHSimulation(str(cfg_file), str(ep_root), True)
        sim.buildGeometries()
        sim.generateParticles(src_reload.is_dir())
        sim.buildSimulation()
        sim.initializeSimulation()
        if not hasattr(sim, "getObservationSnapshot"):
            raise RuntimeError(
                "Native SPHSimulation module was built without SPHINXSIM_PROJECT RL hooks."
            )
        self._sim = sim
        return dict(sim.getObservationSnapshot())

    def step(
        self,
        control_commands: dict[tuple[str, str], list[float]],
        action_dt: float,
    ) -> dict[str, list[float]]:
        if self._sim is None:
            raise RuntimeError("Call reset() before step().")
        for (body_name, mode), values in control_commands.items():
            self._sim.setControlAction(body_name, list(values), mode)
        self._sim.stepByPhysical(float(action_dt))
        return dict(self._sim.getObservationSnapshot())

    def close(self) -> None:
        self._sim = None
        self._sph.releaseFileLogger()


class DeterministicWaveTankMockBackend:
    """Fast physics-inspired 2D wave-baffle surrogate matching SPHinXsim sensor keys.

    Used by fast unit tests, ``check_env``, and ``SPHINXSIM_LLM_PROVIDER=mock``
    lifecycle tests when native C++ compilation is not invoked. When
    ``record_output_dir`` is supplied during evaluation rollouts, it also writes
    minimal valid ASCII VTP frames so ``ResultCatalog`` and ``agent preview`` can
    observe RL rollouts identically to native C++ runs.
    """

    dimension = 2

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        natural_freq: float = 4.2,
        passive_damping: float = 0.25,
        baffle_coupling: float = 1.35,
    ) -> None:
        self.config_path = Path(config_path).resolve() if config_path else None
        self.natural_freq = natural_freq
        self.passive_damping = passive_damping
        self.baffle_coupling = baffle_coupling
        self._time = 0.0
        self._step_idx = 0
        self._eta = 0.30
        self._eta_dot = 0.0
        self._baffle_dx = 0.0
        self._baffle_vx = 0.0
        self._record_dir: Path | None = None
        self._rng = np.random.default_rng(0)

    def prepare_once(self) -> None:
        return None

    def reset(
        self,
        *,
        seed: int | None = None,
        record_output_dir: Path | None = None,
    ) -> dict[str, list[float]]:
        if seed is not None:
            self._rng = np.random.default_rng(seed)
        self._time = 0.0
        self._step_idx = 0
        self._eta = 0.30
        self._eta_dot = -0.35
        self._baffle_dx = 0.0
        self._baffle_vx = 0.0
        self._record_dir = Path(record_output_dir).resolve() if record_output_dir else None
        if self._record_dir is not None:
            out = self._record_dir / "output"
            if self._record_dir.exists():
                shutil.rmtree(self._record_dir)
            out.mkdir(parents=True, exist_ok=True)
            self._write_vtp_frame(out)
        return self._snapshot()

    def step(
        self,
        control_commands: dict[tuple[str, str], list[float]],
        action_dt: float,
    ) -> dict[str, list[float]]:
        cmd_vx = 0.0
        for (body_name, mode), values in control_commands.items():
            if body_name == "ActiveBaffle" and mode == "velocity" and values:
                cmd_vx = float(values[0])
        if not math.isfinite(cmd_vx) or abs(cmd_vx) > 50.0:
            self._time += action_dt
            self._step_idx += 1
            snap = self._snapshot()
            snap["finite"] = [0.0]
            return snap

        substeps = 10
        dt = float(action_dt) / substeps
        w2 = self.natural_freq ** 2
        for _ in range(substeps):
            cand_dx = self._baffle_dx + cmd_vx * dt
            eff_vx = cmd_vx
            if cand_dx < -0.12:
                cand_dx = -0.12
                eff_vx = max(0.0, cmd_vx)
            elif cand_dx > 0.22:
                cand_dx = 0.22
                eff_vx = min(0.0, cmd_vx)
            self._baffle_dx = cand_dx
            self._baffle_vx = eff_vx

            # Moving baffle opposes wave velocity when eff_vx has the same sign as
            # eta_dot? Here eta_dot is surge velocity; opposing surge (eff_vx * eta_dot < 0
            # or absorbing drag -coupling * (eta_dot + eff_vx)) extracts wave energy!
            drag_force = -self.baffle_coupling * (self._eta_dot + 0.85 * eff_vx)
            eta_ddot = -w2 * self._eta - 2.0 * self.passive_damping * self._eta_dot + drag_force
            self._eta_dot += eta_ddot * dt
            self._eta += self._eta_dot * dt

        self._time += float(action_dt)
        self._step_idx += 1
        if self._record_dir is not None:
            self._write_vtp_frame(self._record_dir / "output")
        return self._snapshot()

    def _snapshot(self) -> dict[str, list[float]]:
        wave_energy = 120.0 * (
            0.5 * (self._eta_dot ** 2) + 0.5 * (self.natural_freq ** 2) * (self._eta ** 2)
        )
        right_p0 = max(0.0, 950.0 * max(0.0, -self._eta) + 520.0 * abs(self._eta_dot))
        right_p1 = 0.55 * right_p0
        left_p0 = max(0.0, 950.0 * max(0.0, self._eta) + 400.0 * abs(self._eta_dot))
        surge_vx = -self._eta_dot
        front_x = min(1.0, max(0.42, 0.70 - 0.8 * self._eta))
        crest_y = min(0.58, max(0.16, 0.22 + 0.35 * abs(self._eta)))
        return {
            "time": [self._time],
            "step": [float(self._step_idx * 20)],
            "finite": [1.0],
            "body:ActiveBaffle:displacement": [self._baffle_dx, 0.0],
            "body:ActiveBaffle:velocity": [self._baffle_vx, 0.0],
            "body:WaterBody:bounds_min": [0.0, 0.0],
            "body:WaterBody:bounds_max": [front_x, crest_y],
            "body:WaterBody:max_speed": [abs(surge_vx) + abs(self._baffle_vx)],
            "observer:WallPressureObserver": [right_p0, right_p1, left_p0],
            "observer:WaveVelocityObserver": [surge_vx, 0.0, 0.7 * surge_vx, 0.0],
            "energy:FluidMechanicalEnergy": [wave_energy],
            "energy:WaterBody": [wave_energy],
        }

    def _write_vtp_frame(self, output_dir: Path) -> None:
        front_x = min(0.98, max(0.42, 0.70 - 0.8 * self._eta))
        crest_y = min(0.55, max(0.16, 0.22 + 0.35 * abs(self._eta)))
        baffle_x = 0.56 + self._baffle_dx
        seq = f"{self._step_idx * 100:010d}"
        (output_dir / f"WaterBody_{seq}.vtp").write_text(
            f'''<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
  <PolyData>
    <FieldData><DataArray Name="TimeValue" format="ascii">{self._time:.6f}</DataArray></FieldData>
    <Piece Name="WaterBody" NumberOfPoints="4">
      <Points><DataArray Name="Position" NumberOfComponents="3" format="ascii">
        0.02 0.02 0.0  0.30 0.15 0.0  {front_x:.5f} 0.04 0.0  {0.5 * front_x:.5f} {crest_y:.5f} 0.0
      </DataArray></Points>
    </Piece>
  </PolyData>
</VTKFile>
''',
            encoding="utf-8",
        )
        (output_dir / f"ActiveBaffle_{seq}.vtp").write_text(
            f'''<?xml version="1.0"?>
<VTKFile type="PolyData" version="1.0" byte_order="LittleEndian">
  <PolyData>
    <FieldData><DataArray Name="TimeValue" format="ascii">{self._time:.6f}</DataArray></FieldData>
    <Piece Name="ActiveBaffle" NumberOfPoints="2">
      <Points><DataArray Name="Position" NumberOfComponents="3" format="ascii">
        {baffle_x:.5f} 0.04 0.0  {baffle_x:.5f} 0.24 0.0
      </DataArray></Points>
    </Piece>
  </PolyData>
</VTKFile>
''',
            encoding="utf-8",
        )

    def close(self) -> None:
        return None
