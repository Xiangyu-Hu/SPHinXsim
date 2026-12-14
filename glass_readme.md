# Gas pressure loads for glass blowing (2D)

This branch (`glass/gas-pressure-load`) adds **`gas_pressure_loads`**, a way to blow a viscous
fluid body with gas **without simulating the gas**. I use it for the blowing stages of my 2D
blow-and-blow glass forming simulations: the counter blow in the blank mould and the final blow
in the blow mould. Nothing in it is glass specific.

## Physical model

For blowing air acting on a glass gob:

| | air | glass gob |
|---|---|---|
| viscosity | ~1e-5 Pa s | ~1e3 to 1e4 Pa s |
| density | ~0.5 kg/m^3 | ~2400 kg/m^3 |
| time scale | pressure equalises in ~60 µs | glass moves in ~0.1 to 1 s |

So the gas has no shear and no inertia worth modelling, and its pressure is uniform across the
cavity at every instant. Its only effect is a normal traction on the glass surface that touches
the cavity:

```
n · σ · n = −p_gas(t),    t · σ · n = 0
```

All other free surfaces stay at zero gauge pressure. Simulating air as an SPH phase doesn't work
here anyway: in weakly compressible SPH it can only carry pressure of order ρ_air c², which is far
too small to push viscous glass.

## How it works

Every time step:

1. **Occupancy grid.** A grid with spacing `cell_size_ratio · dp` is laid over all particles of
   the glass and the `contact_bodies`. A cell is matter if a particle is within
   `cover_radius_ratio · dp` of its centre.
2. **Cavity.** Empty cells are flood-filled (4-connected) from the `ports`. Only empty space
   connected to a port is gas. Other voids, such as the gap under the baffle, get no pressure.
3. **Forces.** Each gas/matter cell face gives `p_gas · face_length · n` (n points into the
   matter). The force goes to the nearest particle if it is glass; faces next to the mould are
   skipped. Summed over the cavity wall this is the discrete `−∮ p n ds`.
4. **Coupling.** The result is stored in `GasPressureForce` and added to the existing
   `ForcePrior` incrementally (new minus previous), so it adds on top of gravity. The acoustic
   step and the time-step criterion pick it up automatically.

The load is evaluated once after the initial condition, then every step after the linear
correction matrix. `p_gas(t)` is linear between table rows and constant outside them.

## Files

| file | change |
|---|---|
| `sphinxsim/sph_simulation/dynamics_builder/fluid_dynamics/gas_pressure_load_builder.h` / `.cpp` | **new**: `GasCavityPressureLoad` (the per-step load) and `GasPressureLoadBuilder` (JSON parsing, pipeline hooks) |
| `sphinxsim/sph_simulation/simulation_builder/fluid_simulation/fluid_simulation_builder.cpp` | include, and a call to the builder right after gravity is built |
| `sphinxsim/sph_simulation/sph_simulation.h` | `friend class GasPressureLoadBuilder;` |
| `sphinxsim/config/schemas.py` | `GasPressureLoadConfig`, the `gas_pressure_loads` field, and validation |

## Usage

The block from my counter-blow case (scaled units, L = g = ρ = 1):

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

| key | default | meaning |
|---|---|---|
| `body_name` | required | fluid body that is blown |
| `contact_bodies` | `[]` | bodies that bound the cavity (mould, plunger). They block the flood fill and get no force. |
| `ports` | required | 2D points inside the gas cavity where gas enters |
| `pressure_history` | required | `[[t, p_gauge], ...]`, non-decreasing times |
| `cell_size_ratio` | 0.5 | grid spacing / dp |
| `cover_radius_ratio` | 0.9 | matter radius / dp. Must be > 0.5 × `cell_size_ratio`, or gas leaks between particles. |
| `report_interval` | 100 | print a status line every N steps (0 = off) |

Ports, times and pressures use the normal unit scaling. The load needs a `fluid_dynamics` case
and a 2D build.

The log prints `GasPressureLoad: t, p_gas, cavity_area, loaded_faces, F` and warns if no
empty cell is found near the ports. `GasPressureForce` is written to the `.vtp` output;
colouring by it in ParaView shows where the gas acts.

## Tips for setting up a case

- **The cavity must be closed** by glass and contact bodies. If it opens to the outside, the gas
  leaks there. The supply channel itself doesn't need to be modelled.
- **Hold the cavity open until the blow.** At Re = 5 a small pocket collapses under gravity
  within ~0.2 time units. I start with a support pressure `ρ g h` (glass height above the
  pocket), hold it, then ramp to `p_gas`. With realistic viscosity this isn't needed.
- **Ramp the pressure** (I use 0.5 time units) and keep `p_gas` above the hydrostatic head.
- **Check the Mach number.** The blow accelerates the glass a lot. I use
  `max_velocity_factor` 5 (c = 50).

## Result and checks (counter blow, Re = 5, p_gas = 6)

- 7,200 glass particles, dp = 0.025, about 2 min per run.
- The bubble grows from the plunger pocket, reaches the baffle at t ≈ 2.8, and the parison is
  complete by t ≈ 4.5. It has a thick base and thinner side walls, and the cavity area grows
  from 0.15 to ~4.17.
- The net gas force ≈ p × the mould part of the cavity wall, as expected, and the glass pressure
  next to the bubble reads 5.6–5.8 for p = 6.
- c = 20 and c = 50 give the same velocity history (peak Mach 0.21 and 0.16), so compressibility
  does not control the result.

## Limitations

- 2D planar only, not axisymmetric and not 3D.
- The pressure is prescribed: no pV coupling for a sealed gas volume.
- Air trapped between the glass and the mould is ignored (assumed vented).
- Isothermal: late in the blow the neck glass is still displaced, because without cooling it
  doesn't stiffen.

## Building (Windows)

Build only the 2D module (`_sphinxsys_core_2d`, with `-DSPHINXSYS_3D=OFF`) using MSVC, Ninja and
vcpkg. Then copy the `.pyd` into `sphinxsim/bindings/native/`; deleting that folder falls back to
the installed module. Commit from Windows git, not WSL, to keep LF line endings.

## Next

1. Temperature-dependent viscosity η(T), first with a prescribed temperature field.
2. Heat transfer to the mould, so the neck stiffens physically.
3. Final blow in the blow mould with the same gas load.
