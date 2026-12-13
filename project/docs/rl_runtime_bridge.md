# RL Runtime Actuation & In-Memory Observation Bridge

Following the two-step C++ workflow in [project/README.md](../README.md), all step-level
reinforcement-learning actuation and fast in-memory sensor readout live in
`project/extra_src/` behind `#ifdef SPHINXSIM_PROJECT`, with zero modifications to
`sphinxsim/sphinxsys/`.

## Components

1. **`KinematicControlledConstraintCK` (`project/extra_src/rl_runtime_bridge.cpp`)**
   - Activated by `"type": "kinematic_controlled"` in top-level `extra_constraints[]`
     on a moving `rigid_body` solid body. The body's name is supplied with `body_name`.
   - Integrates runtime target velocity commands at `SimulationHookPoint::PositionConstraint`
     while enforcing optional `lower_offset_bound` and `upper_offset_bound` corridors so
     exploratory RL policies cannot drive internal baffles into container walls.
   - Updates `Position`, `Velocity`, and `Acceleration` via `SingleVariable<Vecd>`
     delegated pointers (compatible with both host CPU and SYCL execution policies).

2. **`Simbody` Force/Torque Actuation**
   - Supports `"mode": "simbody_force"` in `setControlAction(...)` by calling
     `SimbodySystem::updateForceOnBody(...)`, which updates `integ_.updAdvancedState()`
     live between `stepByPhysical` intervals.

3. **In-Memory Sensor Readout (`getObservationSnapshot()`)**
   - Evaluates configured `observers[]` (`Interpolation`) and `energy_recording[]`
     (`TotalMechanicalEnergyCK`) directly in memory and returns scaled physical values
     plus body bounds and numerical finiteness (`"finite"`) as a pure C++ STL
     `std::map<std::string, std::vector<double>>`.

4. **Fast Episode Resets via Reload Reuse**
   - `SPHSimulation::generateParticles(bool skip_relaxation = false)` forwards
     `skip_relaxation` to `ParticleGeneration::runRelaxation(config_manager_, skip_relaxation)`
     so `NativeSPHStepBackend` computes relaxed `reload/` particles once per workflow
     and reuses them across all subsequent `env.reset()` calls.

5. **Showcase Case (`project/simulation/2d_sloshing_suppression/config.json`)**
   - 2D weakly-compressible fluid tank (`WaterBody`, `WallBoundary`) with a horizontally
     actuated `ActiveBaffle`, `WallPressureObserver`, `WaveVelocityObserver`, and
     `FluidMechanicalEnergy` recording.
