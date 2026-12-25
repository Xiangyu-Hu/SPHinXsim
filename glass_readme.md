# Glass blowing in SPHinXsim (2D)

This branch adds two config blocks to SPHinXsim for forming very viscous fluids with gas pressure.
I use them for 2D blow-and-blow glass container forming, but nothing in them is glass specific.

| config block | what it does | use it when |
|---|---|---|
| [`gas_pressure_loads`](#1-gas-pressure-loads) | blows a fluid body with a prescribed gas pressure, without simulating the gas | you want to inflate or push a fluid with gas |
| [`implicit_viscosities`](#2-implicit-viscosity) | implicit viscous step that is stable at any viscosity, optionally with temperature-dependent viscosity | Re is low (below roughly 3 in these examples), or viscosity depends on temperature |

**Contents:** [Quick start](#quick-start) · [Example cases](#example-cases) ·
[Gas pressure loads](#1-gas-pressure-loads) · [Implicit viscosity](#2-implicit-viscosity) ·
[How the viscosity solver works](#how-one-time-step-works) ·
[What changed since the first version](#what-changed-since-the-first-version) ·
[Set up your own case](#set-up-your-own-case) · [Checks](#checks) · [Limitations](#limitations) ·
[Troubleshooting](#troubleshooting) · [Changed files](#changed-files)

## Quick start

The commands are for Windows PowerShell. On Linux and macOS only the install step differs.

**1. Get the branch**

```powershell
git clone --branch feature/implicit-temperature-viscosity https://github.com/Shivesh-Dwivedi/SPHinXsim.git
cd SPHinXsim
```

**2. Build and install.** This branch contains new C++ code, so it has to be compiled. Follow the normal
[installation guide](docs/installation.md) from the virtual environment step onwards. No extra
dependencies are needed.

**3. Run an example**

```powershell
sphinxsim run examples/glass_counter_blow/counter_blow_Re5.json --output-dir out/Re5
```

**4. Look at the result**

```powershell
python examples/glass_counter_blow/make_pvd.py out/Re5
```

This writes `GlassBody.pvd` and `BlankMould.pvd` into `out/Re5/output`. In ParaView:

1. Open both `.pvd` files and click **Apply**.
2. Set *Representation* to **Point Gaussian** or **Points**.
3. Colour `GlassBody` by one of these fields and press **Play**:

| field | shows |
|---|---|
| `Velocity` | flow during the blow |
| `Pressure` | pressure in the glass |
| `GasPressureForce` | the particles the gas pushes on, which outlines the bubble |
| `Viscosity` | only with `implicit_viscosities`; use a log scale |
| `Temperature` | only with `temperature_dependence` |

## Example cases

All three are in [`examples/glass_counter_blow`](examples/glass_counter_blow). They model the counter
blow: settled glass in an upside-down blank mould is blown upwards from a small pocket in the neck
until it fills the mould.

| config | Re | blow pressure | viscosity | run time* |
|---|---|---|---|---|
| `counter_blow_Re5.json` | 5 | 6 | constant, standard explicit solver | about 3 min |
| `counter_blow_Re0.1.json` | 0.1 | 60 | constant, implicit | 7–8 min |
| `counter_blow_Re0.1_cold_finish.json` | 0.1 | 60 | neck glass at 800 °C, the rest at 1100 °C, implicit | 10–12 min |

\* With two cases running at the same time on an 8-thread CPU, about 7,200 glass particles.

Expected result: the bubble grows from the pocket, rises towards the top of the mould, and leaves a
hollow parison. With the cold finish, the neck glass stays in place and the bubble starts to grow later.

![Two identical runs of each Re 0.1 case: final shape, bubble growth and neck glass movement](examples/glass_counter_blow/expected_result_Re0.1.png)

*Two identical runs of each Re 0.1 case (iso = 1100 °C everywhere, 800C = cold finish). Blue: glass
surface loaded by the gas. Yellow: cold, stiff glass.*

> **At Re 0.1 the shape of the upper bubble is not repeatable.** The initial particle positions differ
> slightly from run to run, and small differences grow during the blow, most likely because the wall
> stretches fastest where it is already thinnest. Bubble growth and neck movement repeat well, but the
> wall thickness does not. In one of the two 1100 °C runs above, the bubble broke through to the mould
> wall. Compare averages over several runs, not the shape of a single run. The Re 5 runs all gave nearly
> the same shape.

The cases use scaled units with length L = 1, gravity g = 1 and density ρ = 1. That gives:

- time unit √(L/g), about 45 ms if L = 20 mm
- pressure unit ρgL, about 470 Pa for glass with L = 20 mm
- viscosity μ = 1/Re

## 1. Gas pressure loads

### Idea

Air is about 10⁸ times less viscous and 5000 times lighter than molten glass, and its pressure evens
out in microseconds while the glass moves over tenths of a second. So the gas can be replaced by one
uniform pressure acting on the glass surface that touches the cavity:

```
n · σ · n = −p_gas(t),    t · σ · n = 0
```

All other free surfaces stay at zero gauge pressure.

### Config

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
| `contact_bodies` | `[]` | bodies that bound the cavity (mould, plunger) |
| `ports` | required | points inside the gas cavity where gas enters |
| `pressure_history` | required | `[[time, gauge pressure], ...]`, linear in between, constant outside |
| `cell_size_ratio` | 0.5 | search grid spacing / particle spacing |
| `cover_radius_ratio` | 0.9 | particle radius on the search grid / particle spacing; must be > 0.5 × `cell_size_ratio` |
| `report_interval` | 100 | print a status line every N steps (0 = off) |

### How it works

Every time step:

1. The glass and contact bodies are drawn onto a fine grid.
2. The empty cells are flood-filled from the ports. Only empty space connected to a port is gas, so
   other gaps get no pressure.
3. Each grid face between gas and glass gives a force `p_gas · face length · n` to the nearest glass
   particle.
4. The force is added to gravity and the other body forces (`ForcePrior`).

## 2. Implicit viscosity

### Why it is needed

The standard viscous force is explicit: it is only stable for small time steps, and the fluid solver
does not limit the time step for viscosity. At Re = 0.1 the example is about 30 times past that limit
and stops after a few steps with `Global time step size is too small`.

This block uses the same viscous force formula, but with the velocities at the *end* of the time step
(backward Euler). All particles then depend on each other, which gives one system of linear equations
per time step:

```
(M + Δt·K) v_new = M v*
```

M holds the particle masses, K the viscous coupling between neighbouring particles and to the walls, and
v* is the velocity after pressure, gravity and gas forces. The system is solved with conjugate gradients,
starting from the previous solution, on all CPU threads. The step is stable for any viscosity and time
step. Walls are no-slip.

The log shows the solver effort every 5000 steps. The cases here need between about 3 and 60 iterations
per step:

```
ImplicitViscosity: body 'GlassBody'  solves = 5000  iterations per solve: mean 38, max 42
```

### Config, constant viscosity

```json
"implicit_viscosities": [
  { "body_name": "GlassBody", "Reynolds_number": 0.1, "wall_bodies": ["BlankMould"] }
]
```

**Remove `viscosity` from the material of that body**, otherwise the config is rejected.

| key | default | meaning |
|---|---|---|
| `body_name` | required | fluid body |
| `Reynolds_number` or `viscosity` | exactly one required | reference viscosity μ_ref; with `Reynolds_number`, μ_ref = ρ/Re in scaled units |
| `wall_bodies` | `[]` | no-slip walls; without this the fluid slips along the mould |
| `solver_tolerance` | 1e-4 | allowed relative error of the force balance in each step; smaller is slower |
| `temperature_dependence` | none | see below |

### Config, temperature-dependent viscosity

```json
"implicit_viscosities": [
  {
    "body_name": "GlassBody",
    "Reynolds_number": 0.1,
    "wall_bodies": ["BlankMould"],
    "temperature_dependence": {
      "law": "vogel_fulcher_tammann",
      "B": 4441.0,
      "T0": 271.0,
      "reference_temperature": 1100.0,
      "initial_temperature": {
        "default": 1100.0,
        "boxes": [
          { "lower_bound": [-0.5, -0.125], "upper_bound": [-0.2, 0.8], "temperature": 800.0 },
          { "lower_bound": [0.2, -0.125], "upper_bound": [0.5, 0.8], "temperature": 800.0 }
        ]
      }
    }
  }
]
```

The viscosity follows the Vogel-Fulcher-Tammann (VFT) law:

```
log10(μ / μ_ref) = B / (T − T0) − B / (T_ref − T0)
```

| key | default | meaning |
|---|---|---|
| `B`, `T0` | required | VFT constants of your glass. The VFT constant A cancels and is not needed. |
| `reference_temperature` | required | T_ref, the temperature at which μ = μ_ref |
| `max_viscosity_ratio` | 1e6 | limits μ/μ_ref to between 1/ratio and ratio |
| `initial_temperature.default` | required | temperature everywhere outside the boxes |
| `initial_temperature.boxes` | `[]` | regions with another temperature; later boxes override earlier ones |

With the typical soda-lime values above, glass at 900 °C is about 50 times and glass at 800 °C about
1100 times more viscous than at 1100 °C.

**The temperature is prescribed, not computed.** Each particle keeps its initial temperature and
carries it along. The viscosity is recalculated from `Temperature` after every advection step, so a
heat-transfer model can be added later without changing this part.

### How one time step works

The fluid solver uses two nested time steps: an advection step (0.0008 in the Re 0.1 examples), split into
about four shorter acoustic steps (0.0002). The implicit viscosity works in both:

| when | what happens | function in `implicit_viscosity_builder.cpp` |
|---|---|---|
| after each advection step | the viscosity of every particle is set from its temperature | `updateViscosity()` |
| after each advection step | the neighbours of every particle are found and their coupling factors w stored | `buildMatrix()` |
| in every acoustic step, once pressure, gravity and gas forces have changed the velocity | all new velocities are solved together | `solve()` |

The equation solved is the force balance of each particle i over one acoustic step:

```
m_i (v_i − v_i*) / Δt = − Σ_j w_ij (v_i − v_j) − Σ_k w_ik v_i

glass neighbours j:  w_ij = 2 μ_ij V_i V_j · r_ij |W'(r_ij)| / (r_ij² + 0.01 h²),   μ_ij = 2 μ_i μ_j / (μ_i + μ_j)
wall neighbours k:   w_ik = 4 μ_i  V_i V_k · r_ik |W'(r_ik)| / (r_ik² + 0.01 h²)
```

m is mass, V volume, r distance, W' the slope of the smoothing kernel and h the smoothing length. These are
the formulas of the standard explicit force (`ViscousForceCK`). The only difference is that the velocities on
the right are the unknown ones at the end of the step, not the known ones at the start.

Written for all particles at once, this is the system (M + Δt·K) v_new = M v* from above. Two particles
act on each other equally (w_ij = w_ji > 0), so the matrix is symmetric and positive definite, which is
what conjugate gradients need. The solver stops when the leftover force is below `solver_tolerance` times
the pressure and body forces of that step. It gives up after 1000 iterations and then prints a warning.

### What changed since the first version

The first version of `implicit_viscosities` (20 December 2026) was stable but applied far too little
viscosity at low Re. It was replaced on 22 December 2026, before it was committed. Any Re 0.1 result from
the first version is invalid.

**What the first version did.** It went through the neighbour pairs one after another, forwards and then
backwards, and solved each pair exactly as if the two particles were alone:

```
(v_i − v_j)_new = (v_i − v_j) / (1 + k/m_i + k/m_j),    k = w_ij Δt/2
```

This conserves momentum and can never add energy, so it never blows up. SPHinXsys uses the same idea in
`DampingPairwiseInner`.

**What was wrong.** For large k, the update just gives both particles their common mean velocity. Raising μ
further then changes nothing. Momentum passes from neighbour to neighbour, but only over a short distance per
time step, while in very stiff glass a whole region has to respond within one step. The viscosity the flow
feels therefore hits a ceiling of roughly 5 h²/Δt, whatever value is requested. The number that decides this
is ν Δt/h², with ν = μ/ρ. The channel test (see [Checks](#checks)) shows it directly:

| glass | ν Δt/h² | requested ν | felt ν, first version | felt ν, now |
|---|---|---|---|---|
| Re 5 | 0.04 | 0.2 | 0.2 | 0.2 |
| Re 0.1 at 1100 °C | 1.8 | 10 | 5.3 | 9.8 |
| Re 0.1 at 900 °C | 94 | 510 | 17 | 500 |
| Re 0.1 at 800 °C | 2000 | 10,900 | 20 | 10,700 to 11,200 |

Glass at 800 °C should be about 1100 times stiffer than at 1100 °C. In the first version it was only 4 times
stiffer.

**Why it was not noticed at first.** The first version was checked at Re 5 against the explicit solver. There
ν Δt/h² is below 0.1, and the error is about 2 % or less. It showed up in a resolution study at Re 0.1: with
finer particles the bubble grew faster and faster instead of settling to one answer. The time step shrinks
with h, so ν Δt/h² and the error grow as the particles get finer.

**What was changed.**

| | first version | now |
|---|---|---|
| solution | one pair at a time, forward and backward sweep | all particles together, conjugate gradients |
| largest viscosity the flow can feel | roughly 5 h²/Δt | no ceiling |
| accuracy control | none | `solver_tolerance` (new config key) |
| starting guess | not needed | velocity of the previous step, which saves iterations |
| CPU use | one thread | all threads |
| log | number of pairs | iterations per solve, warning if a solve does not converge |
| kernel slope W' | at first the raw kernel, 2.7 % off after an upstream update | same corrected table as `ViscousForceCK` |
| C++ class | `ImplicitPairwiseViscosity` | `ImplicitViscosity` |

Unchanged: the viscosity formulas, the no-slip walls, the VFT law, the prescribed temperatures, the point in
the time step where the viscosity acts, all other config keys, and `gas_pressure_loads`.

**Effect on the counter blow**, same settings, particle spacing 0.025:

| | first version (4 runs) | now (2 runs) |
|---|---|---|
| 1100 °C everywhere: time to cavity area 2 | 1.93 | 2.46 |
| 1100 °C everywhere: neck movement at that time | 0.146 to 0.155 | 0.137 to 0.138 |
| finish at 800 °C: time to cavity area 2 | 2.17 to 2.22 | 3.14 to 3.19 |
| finish at 800 °C: neck movement at that time | 0.060 to 0.062 | 0.0005 to 0.0006 |

The glass now resists the blow more, so the bubble grows more slowly, and an 800 °C neck really holds.
In exchange, the Re 0.1 runs take roughly 1.4 to 2 times as long.

**What to keep in mind.** Backward Euler is only first-order accurate in time. In slow flow, where viscosity
balances the pressure, this does not matter, and that is the case here. Very fast velocity changes in stiff
glass are damped within a few time steps, but not at exactly the right rate.

## Set up your own case

Copy the closest example and change these entries:

| to change | edit |
|---|---|
| mould and glass shape | `geometries` |
| resolution | `global_resolution.particle_spacing` |
| blow pressure and timing | `gas_pressure_loads[0].pressure_history` |
| where the gas enters | `gas_pressure_loads[0].ports` |
| viscosity | `Reynolds_number` |
| duration and number of frames | `solver_parameters.end_time`, `output_interval` |

Then check it before running:

```powershell
sphinxsim validate my_case.json
sphinxsim preview my_case.json
```

Tips:

- **Close the cavity.** It must be bounded by glass and `contact_bodies`, or the gas leaks out.
- **Ramp the pressure** (the examples use 0.5 time units) and keep it above ρgh of the glass on top.
- **At Re ≈ 5, hold the pocket open** with a support pressure of ρgh before the blow. Otherwise it
  collapses within about 0.2 time units. At Re 0.1 this is not needed.
- **At lower Re, raise the pressure.** The examples scale it up from 6 to 60.
- **Check the compression.** The glass is slightly compressible: compression ≈ p / (ρc²), with speed of
  sound c = 10 × `max_velocity_factor`. Raise the factor when you raise the pressure. The examples use
  5 for p = 6 and 10 for p = 60. They reach about 3.5 % and 1 to 2 % at the peak.

## Checks

Measured on upstream `main` at `e9dab46f` (22 December 2026) and repeated after each update, last on `e8971df0`
(25 December 2026). The time to cavity area 2 stays within about 4 %, and the SPHinXsim test suite passes. The
neck movement varies most at Re 5: 0.074 to 0.097 in five runs. At Re 0.1 it is 0.132 to 0.137, and with the
cold finish 0.0008 to 0.0009.

**Viscosity against an exact solution.** A fluid column slides down between two no-slip walls. Its exact
mean speed is known (gW²/(12ν) once steady, for wall distance W and kinematic viscosity ν = μ/ρ), so the
speed shows how much viscosity the flow really feels.

| ν | comparable to | felt / requested, implicit | felt / requested, standard explicit |
|---|---|---|---|
| 0.2 | Re 5 | 0.98* | 0.98* |
| 10 | Re 0.1 at 1100 °C | 0.98 | 0.98, with a 20 times smaller time step |
| 510 | Re 0.1 at 900 °C | 0.98 | not run, needs a far smaller time step |
| 10,900 | Re 0.1 at 800 °C | 0.98 to 1.02 | not run, needs a far smaller time step |

\* During the start-up, at half the test time. Later the open ends of the column deform and both solvers
drift to 0.93 together.

**Counter blow**, 7,208 glass particles with spacing 0.025. "Neck movement" is the average displacement of
the glass that starts in the finish (neck ring).

| case | time to cavity area 2 | final cavity area | neck movement | peak Mach number |
|---|---|---|---|---|
| Re 5, explicit | 2.39 | 4.17 | 0.088 | 0.16 |
| Re 5, implicit | 2.39 | 4.18 | 0.085 | 0.16 |
| Re 0.1, 1100 °C everywhere (2 runs) | 2.46 / 2.46 | 4.19 / 4.19 | 0.136 / 0.136 | 0.04 |
| Re 0.1, finish at 800 °C (2 runs) | 3.14 / 3.19 | 4.17 / 4.18 | 0.0008 / 0.0009 | 0.05 / 0.06 |

- **Implicit matches explicit** at Re 5, where both work: the bubble growth curves overlap.
- **A cold finish holds the neck**: at 800 °C it moves about 1 % as far as at 1100 °C.
- **The numerical settings matter little** for the two Re 0.1 cases. Particle spacings from 0.035 to 0.0167
  change the time to cavity area 2 by up to 4 %. A 4 times smaller time step, a 100 times smaller
  `solver_tolerance` or half the speed of sound change it by up to 2 %. Neck movement stays between 0.12
  and 0.14 at 1100 °C, and between 0.0008 and 0.0014 at 800 °C.
- **The gas force is right**: it equals gas pressure × area of the mould that closes the cavity.

## Limitations

- `gas_pressure_loads` is 2D only. The geometry is planar, not axisymmetric.
- The gas pressure is prescribed. A sealed gas volume does not lose pressure as it expands.
- Air trapped between glass and mould is ignored, as if the mould were perfectly vented.
- No heat transfer: temperatures are prescribed and glass does not cool at the mould.
- `wall_bodies` are treated as static.
- CPU only.
- At Re 0.1 the shape and wall thickness of the upper bubble vary from run to run, also with finer
  particles (see [Example cases](#example-cases)).
- Pressure noise in very stiff glass fades only over a time of about μ/(ρc²): 0.05 at 900 °C and 1.1 at
  800 °C in the examples. Don't trust the pressure field in cold glass before that.

## Troubleshooting

| problem | cause and fix |
|---|---|
| config rejected: `gas_pressure_loads` or `implicit_viscosities` not permitted | you are not on this branch |
| the log has no `GasPressureLoad:` or `ImplicitViscosity:` lines | the installed C++ module is older than the branch; build it again |
| `Global time step size is too small` | viscosity too high for the explicit solver; use `implicit_viscosities` |
| warning that no empty cell is found near the ports | the port lies inside glass or mould, or the pocket has collapsed |
| `solves did not reach solver_tolerance` in the log | the viscosity contrast is too large for the solver; lower `max_viscosity_ratio` or raise `solver_tolerance` |
| `UnicodeEncodeError` when saving the log to a file on Windows | run `$env:PYTHONUTF8 = "1"` first |

## Changed files

| file | change |
|---|---|
| `sphinxsim/sph_simulation/dynamics_builder/fluid_dynamics/gas_pressure_load_builder.h` / `.cpp` | new: gas pressure loads |
| `sphinxsim/sph_simulation/dynamics_builder/fluid_dynamics/implicit_viscosity_builder.h` / `.cpp` | new: implicit viscosity and VFT law |
| `sphinxsim/sph_simulation/simulation_builder/fluid_simulation/fluid_simulation_builder.cpp` | calls the two builders |
| `sphinxsim/sph_simulation/sph_simulation.h` | friend declarations for the two builders |
| `sphinxsim/config/schemas.py` | the two config blocks and their validation |
| `examples/glass_counter_blow/` | new: example cases, `make_pvd.py` and the result figure |

## Next steps

1. Heat transfer between glass and mould, so the neck cools and stiffens by itself.
2. Final blow in the blow mould, with the same gas load.
