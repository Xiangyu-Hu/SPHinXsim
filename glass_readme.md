# Gas pressure loads for glass blowing (2D)

This branch (`glass/gas-pressure-load`) adds a way to blow a viscous fluid body with gas
**without simulating the gas**. I need it for my blow-and-blow glass container forming
simulations (blank mould: settle, counter blow; blow mould: final blow), but nothing in it is
glass specific. It works for any fluid body that is inflated by a gas cavity.

## Why the gas is not simulated

For gas acting on a gob or parison at forming conditions:

| | gas (air) | glass gob |
|---|---|---|
| viscosity | ~1e-5 Pa s | ~1e3 to 1e4 Pa s |
| density | ~0.5 kg/m^3 | ~2400 kg/m^3 |
| time scale | pressure equalises in L/c ~ 60 us | glass moves in ~0.1 to 1 s |

So the gas carries no shear, has no inertia worth mentioning, and its pressure is the same
everywhere in the cavity at every instant. Its only effect on the glass is the boundary condition

```
n . sigma . n = -p_gas(t)      (normal traction)
t . sigma . n = 0              (no shear)
```

on every glass surface that touches the gas cavity. Simulating air as an SPH phase doesn't work
here anyway. With the WCSPH sound speed it can only carry a pressure of about rho_air c^2,
which is far too small to push the glass.

## How it works

Each time step:

1. **Occupancy grid.** A temporary grid with spacing `cell_size_ratio * dp` is laid over the
   particles. A cell is "matter" if a particle of the loaded body or of any `contact_bodies`
   lies within `cover_radius_ratio * dp` of it. All other cells are empty.
2. **Cavity detection.** Empty cells are flood-filled (BFS) starting from the `ports`. Only
   empty space connected to a port counts as gas. Surfaces facing other voids, such as the gap
   to a vented mould wall or the outside, stay at zero gauge pressure. If a port sits inside
   matter, the nearest empty cell around it is used as the seed.
3. **Traction.** For every face between a gas cell and a matter cell the force
   `p_gas * face_length * n` (n pointing from gas into matter) is given to the nearest
   particle. Faces next to a contact body (the rigid mould) give no force. Summed over the cavity
   wall this is the discrete integral of `-p n ds`, so the net force equals p times the open
   port width. I used that as a check.
4. **Coupling.** The result is stored in `GasPressureForce` and added to the body's `ForcePrior`
   incrementally (new minus previous). That way it adds to gravity and any other prior forces
   instead of overwriting them. The acoustic step and the time-step criterion pick it up
   automatically.

`p_gas(t)` is a piecewise-linear table, and it is held constant before the first and after the
last entry.

## Files

New:

- `sphinxsim/sph_simulation/dynamics_builder/fluid_dynamics/gas_pressure_load_builder.h`
  - `GasCavityPressureLoad`: the per-step cavity detection and force assembly.
  - `GasPressureLoadBuilder`: reads the JSON block and hooks the load into the pipelines.
- `sphinxsim/sph_simulation/dynamics_builder/fluid_dynamics/gas_pressure_load_builder.cpp`:
  the implementation of both.

Modified:

- `sphinxsim/sph_simulation/simulation_builder/fluid_simulation/fluid_simulation_builder.cpp`:
  includes the header and calls `GasPressureLoadBuilder::buildGasPressureLoadsIfPresent`
  right after the external force (gravity) is built.
- `sphinxsim/sph_simulation/sph_simulation.h`: `friend class GasPressureLoadBuilder;` so the
  builder can reach the pipelines and config manager like the other builders do.
- `sphinxsim/config/schemas.py`: `GasPressureLoadConfig` and the `gas_pressure_loads` field
  of `SimulationConfig`, with cross-checks (fluid_dynamics only, `body_name` must be a fluid
  body, contact bodies must exist).

The load is evaluated once after the initial condition, and then every step at
`SimulationHookPoint::AfterLinearCorrectionMatrix`.

## Usage

Add a `gas_pressure_loads` list to a `fluid_dynamics` config. This is the block from my counter
blow case (scaled units, L = g = rho = 1):

```json
"gas_pressure_loads": [
  {
    "body_name": "GlassBody",
    "contact_bodies": ["BlankMould"],
    "ports": [[0.0, 0.275]],
    "pressure_history": [[0.0, 2.535], [0.5, 2.535], [1.0, 6.0]],
    "report_interval": 50
  }
]
```

| key | required | default | meaning |
|---|---|---|---|
| `body_name` | yes | | fluid body that receives the gas pressure |
| `contact_bodies` | no | `[]` | other bodies that bound the cavity (moulds, plungers). They block the flood fill but get no force. |
| `ports` | yes | | one or more 2D points where gas enters (inside or right next to the cavity) |
| `pressure_history` | yes | | `[[time, gauge pressure], ...]`, times non-decreasing, linear in between |
| `cell_size_ratio` | no | 0.5 | grid spacing / dp |
| `cover_radius_ratio` | no | 0.9 | a cell is matter if a particle is closer than this x dp. Must be > 0.5 x `cell_size_ratio`, or gas leaks between particles. |
| `report_interval` | no | 100 | print a status line every N steps (0 = off) |

Ports and times go through the usual unit scaling (`Length`, `Time`, `Pressure`), so the block
works in physical or scaled units like the rest of the config.

Every `report_interval` steps the run prints:

```
GasPressureLoad: t = ...  p_gas = ...  cavity_area = ...  loaded_faces = ...  F = (Fx, Fy)
```

`cavity_area` is the area of the connected gas region and `F` is the total applied force.
`WARNING: no void cell found near the ports` means the cavity has closed, for example the
pocket collapsed before the pressure came on.

`GasPressureForce` is written to the body's `.vtp` output. Colouring by it in ParaView shows
exactly which particles the gas is pushing.

## Things I learned while setting up cases

- **Keep the cavity open until the pressure arrives.** At Re = 5 the glass is very runny and
  a plunger pocket closes under gravity in about 0.2 time units. In the counter blow I hold a
  support pressure of about rho g h (glass height above the pocket) from t = 0 and then ramp
  to the blow pressure. With realistic viscosity this isn't needed (gravity collapse takes
  seconds there).
- **Check the Mach number.** The blow accelerates the glass a lot. With c = 20 the peak
  velocity reached Mach 0.21. I use `max_velocity_factor` 5 (c = 50), which gives the same
  velocity history, so the result doesn't depend on c.
- Run one case at a time on Windows. Parallel runs in the same folder failed with file-lock
  errors.

## Limitations

- **2D only.** A planar 2D domain (slab), not axisymmetric. The C++ throws if built in 3D.
- **Prescribed pressure.** The gas is assumed to be connected to the supply, so
  compression of a sealed gas volume (pV = const) is not modelled.
- **Trapped air ignored.** Air between the glass and the mould is assumed to vent away.
- **Smeared surface force.** The traction is spread over the outermost particle layer,
  about dp thick, as usual for SPH surface forces. It converges as dp decreases.
- **O(N) per step** in particles plus grid cells. That's fine for 2D cases of tens of
  thousands of particles.

## Building

Only the 2D module is needed. On Windows (MSVC + vcpkg) I configure with Ninja and build the
`_sphinxsys_core_2d` target with `-DSPHINXSYS_3D=OFF -DSPHINXSIM_BUILD_SIMULATION_TESTS=OFF`,
then copy the `.pyd` (and its DLLs) into `sphinxsim/bindings/native/`, where the loader looks
first. Deleting that folder falls back to the installed module.

## Next

- Temperature-dependent viscosity eta(T) (VFT), first with a prescribed temperature field,
  then with heat conduction and glass/mould heat transfer, so the neck ring glass stiffens
  physically.
- Final blow in the blow mould with the same gas load (port at the blowhead).
