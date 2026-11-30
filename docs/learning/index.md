# Learning SPHinXsim & Template Catalog

SPHinXsim simulation configurations are JSON files validated against `SimulationConfig`. You can start any case from a verified reference template, inspect it in 3D with `sphinxsim preview`, modify parameters via the JSON Editor or AI tools, and run it with `sphinxsim run`.

---

## Step-by-Step Tutorials

1. **[Dambreak Flow](dambreak.md)** — Single-phase 2D & 3D free-surface flow, `characteristic_dimensions`, `bounding_box` / `multipolygon` / `complex_shape` geometries, observers, and `extra_state_recording`.
2. **[Two-Phase Dambreak Flow](two-phase-dambreak.md)** — Multi-phase air/water setup, reusable `primitives`, Reynolds-number viscosity, `confined` vs. `free_surface` handling, and `wall_bounding`.
3. **[Filling a Tank](filling-tank.md)** — Time-scheduled `emitter` boundary conditions, `oriented_boxes` regions, and `particle_reserve_factor`.
4. **[Milling (Continuum & Damage)](milling.md)** — `continuum_dynamics`, `j2_plasticity` with `ductile_damage`, `.dat` geometry import, level-set particle relaxation, `simbody` + `fixed` constraints, and `restart` checkpoints.

---

## Verified Reference Templates (`sphinxsim templates`)

List all validated templates in your checkout and instantiate any of them (along with staged `.stl` / `.dat` assets) using `sphinxsim init`:

```bash
sphinxsim templates
sphinxsim init 2d/column_collapse my_case/config.json
```

| Template ID | Dimension | Focus / Physics |
| --- | --- | --- |
| `2d/dambreak` | 2D | Free-surface weakly compressible fluid dambreak |
| `2d/two_phase_dambreak` | 2D | Air–water two-phase dambreak with `wall_bounding` |
| `2d/filling_tank` | 2D | Scheduled fluid emitter inflow into a container |
| `2d/submerged_cylinder` | 2D | Flow around a submerged cylinder |
| `2d/t_junction` | 2D | Internal channel flow through a T-junction |
| `2d/heat_transfer` | 2D | Thermal conduction / convection setup |
| `2d/multi_phase_mixing` | 2D | Multi-phase fluid mixing |
| `2d/column_collapse` | 2D | Plastic continuum granular soil collapse (`plastic_continuum`) |
| `2d/milling` | 2D | Continuum `j2_plasticity` + ductile damage + Simbody tool |
| `2d/disposer` | 2D | Mechanical disposer geometry & moving bodies |
| `3d/dambreak` | 3D | 3D free-surface dambreak with cylindrical emitter insert |
| `3d/fuel_tank` | 3D | 3D sloshing fuel tank |
| `3d/repose_angle` | 3D | 3D granular angle-of-repose continuum collapse |
| `3d/t_pipe` | 3D | 3D pipe flow using `t_pipe.stl` mesh |
| `examples/test_simulation_2d` | 2D | Minimal Python API example case |
| `project/2d_sloshing_suppression` | 2D | Active-baffle sloshing case for Gymnasium RL control |
