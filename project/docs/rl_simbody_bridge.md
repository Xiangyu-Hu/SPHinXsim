# Project Extension: Live Simbody Control Bridge & RL Benchmark

This document describes the `project/` components added for SPHinXsim's generalized
`AgentCAE` and `gymnasium` Reinforcement Learning (`SPHinXsim-v0`) workflow,
following the two-step project isolation rules in [../README.md](../README.md).

## 1. Isolated C++ `stepBy` Control & Observation Bridge (`project/extra_src/`)

Online closed-loop RL (`execution_mode: "step_by"`) retains an active
`SPHSimulation` instance across control intervals (`stepBy(control_dt)`). While
episodic RL (`execution_mode: "episodic"`) requires no C++ additions, online
rigid-body force/torque control and state readback are implemented behind
`#ifdef SPHINXSIM_PROJECT`:

- **`project/extra_src/sphinxsim_project.h`** and **`project/extra_src/sphinxsim_project.cpp`**:
  - `projectGetPhysicalTime(SPHSystem &sph_system)`: Reads the current `"PhysicalTime"`
    singular variable in seconds.
  - `projectSetSimbodyForce(SimbodySystem *simbody_system, const std::string &body_name, const std::vector<double> &force, const std::vector<double> &torque)`:
    Updates external spatial force and torque on a mobilized Simbody rigid body via
    `SimbodySystem::updateForceOnBody` on the live integrator state before the next
    `stepBy(dt)` advance.
  - `projectGetSimbodyState(SimbodySystem *simbody_system, const std::string &body_name)`:
    Reads live body translation (`position_x`, `position_y`, `position_z`), linear
    velocity (`velocity_x`, `velocity_y`, `velocity_z`), and planar/3D angular
    velocity (`angular_velocity_z` or `angular_velocity_x/y/z`) from the Simbody
    advanced state.
- **Minimal Core Hooks**:
  - `sphinxsim/sph_simulation/sph_simulation.h`: Declares thin forwarding methods
    `getPhysicalTime()`, `setSimbodyForce(...)`, and `getSimbodyState(...)` guarded
    by `#ifdef SPHINXSIM_PROJECT`.
  - `sphinxsim/bindings/sphinxsys_python.cpp`: Exposes those three methods to
    pybind11 on `SPHSimulation` only when `SPHINXSIM_PROJECT` is defined, ensuring
    standard CI builds without `SPHINXSIM_PROJECT` remain unaffected.

## 2. Fast 2D Benchmark Case (`project/simulation/2d_dambreak_baffle_rl/`)

- **Configuration**: `project/simulation/2d_dambreak_baffle_rl/dambreak_baffle_rl.json`
  (registered as template `project/2d_dambreak_baffle_rl`).
- **Physics**: 2D weakly compressible fluid (`WaterBody`) impacting a downstream
  wall equipped with `FluidObserver` pressure probes and an actuated rigid baffle
  gate (`BaffleGate`) with vertical translation constraint.
- **Supported Workflows**:
  - Multi-parameter `AgentCAE` optimization/sweep via `ParameterPatchTarget` on
    `body_constraints[body_name="BaffleGate"].velocity[1]` and `.dat` observer
    `TimeSeriesExtractorSpec`.
  - `SPHinXsimEnv` (`dambreak_baffle` preset) in both `episodic` config-patch mode
    and online `step_by` Simbody actuation mode.
