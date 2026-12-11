# Research Plan & Development Roadmap

## Overtopping–Piping Coupled Levee Breach: SPHinXsim Simulation and Reinforcement-Learning Design

**Author:** Xingshuo Yang (Northeastern University)  
**Prepared for:** Prof. Xiangyu Hu, Technical University of Munich  
**Status:** Draft — for online discussion  
**Date:** December 2026

---

## 1. Motivation

Earth levees/embankments are critical infrastructure for protecting polders
and low-lying regions from flooding. Under extreme weather, however, they are
prone to breach through two coupled mechanisms:

1. **Overtopping** — water flowing over the crest and eroding the downstream face.
2. **Piping** — seepage through the foundation that progressively erodes an
   internal channel until the levee collapses. **In the end, it still has to go through the overtopping**.

A breach of this kind can cause severe casualties and property loss, which makes
an intelligent disaster-prevention and mitigation plan urgently necessary. This
research proposes to:

- **Simulate the coupled overtopping–piping breach with SPHinXsim**, and
- **Then use reinforcement learning (RL) to make the breach evolution optimizable**
  — i.e. learn blocking (rescue) strategies that minimize the damage.

---

## 2. Scope and Uniqueness

The study explicitly considers scenarios that are rarely treated together in a
single benchmark:

- **Pipes in the foundation** (piping initiation channels),
- **Anti-seepage wall** cases, and
- **Mixed levee** (layered / composite) cases.

This combination — a coupled overtopping–piping breach, run through SPHinXsim and
**steered by an RL agent that optimizes pile-sinking blocking** — is the distinctive
contribution of the work.

---

## 3. Research Plan (from the proposal)

The research is organized around a closed control loop:

![Closed-loop reinforcement-learning design](images/rl-control-loop.png)

*The RL control loop: SPHinXsim simulation provides the environment and state maps
(`Map t₁ … t₄`); a neural-network agent forecasts breach evolution and outputs a
pile-sinking blocking action (pile spacing, burial depth, number of rows); the
environment returns a reward that closes the training loop.*

The **blocking plan** is parameterized by three design variables the agent controls:

- **Pile spacing**,
- **Number of rows of piles**, and
- **Burial depth** of the piles.

The reference blocking strategy is a **pile-sinking blocking test**, which is the
physical intervention the RL agent learns to optimize.

---

## 4. Reference Case: Current Status

The SPHinXsim side of this research is anchored by a concrete reference case — the
**dam overtopping with a breach notch** — described in
[`dam_full.stl`](../tests/test_simulation/kuiba/data/dam_full.stl).

A concise summary of where things stand:

| Aspect | Status |
|---|---|
| `fluid_dynamics` free-surface SPH | ✅ available |
| Rigid structural bodies (levee, foundation, walls) | ✅ available |
| `triangle_mesh` / STL import for a through-thickness notch | ✅ working, with manual mesh authoring |
| Coupled piping (foundation pipes) | ⬜ to be added |
| Anti-seepage wall / mixed levee cases | ⬜ to be added |
| Pile-sinking blocking model based on **Standard Model** (the most important) | ⬜ to be added |
| RL agent ↔ SPHinXsim interface | ⬜ to be developed |

The model views and scenario sketches for the case are shown below.

**Levee model views**

![Levee 3D numerical model](images/levee-3d-model.png)

*The 3D numerical model: trapezoidal levee body (grey) over a layered foundation,
with the surrounding computational domain boundary.*

![Levee side view](images/levee-side-view.png)

*Side view of the levee–foundation numerical model section.*

---

**Reference Craft by CAD**

![Seepage cross-section reference model](images/levee-seepage-cross-section.png)

*Standard Model: Homogeneous cohesive earth embankment body.*

![Anti-seepage wall case](images/levee-anti-seepage-wall.png)

*Case of anti-seepage wall.*

![Mixed levee case](images/levee-mixed-case.png)

*Case of mixed levee.*

---

**Simulation target**

![SPH–DEM breach simulation](images/levee-breach-sphdem.png)

*Simulation target: SPH–DEM coupled failure of a dam with a preset breach notch
(adapted from Su Z., Wang S., Li D., Sheng J., Wu W., 2024. SPH–DEM modeling of overtopping failure of earthfill dams. Acta Geotech., 2024, 19(2): 953-970. https://doi.org/10.1007/s11440-024-02258-3.).*

---

## 5. Development Roadmap

> Short, incremental, and reviewable in the two-step PR flow described in
> `project/README.md`. Each phase produces a runnable artefact.

### Phase 1 — Extend the physics to the coupled breach

- Add the **anti-seepage wall** and **mixed levee** configurations as named
  scenarios.

**Deliverable:** a set of runnable JSON scenarios covering piping + anti-seepage
wall + mixed levee.

### Phase 2 — Quantitative breach metrics

- Add breach metrics to make the breach **quantitative** rather than
  **qualitative**: breach width growth, outflow discharge, downstream water depth, initial velocity (maybe soil/earth/sandy should be considered, but this is difficult).
- Use these metrics as the **reward** signal for the RL loop.

**Deliverable:**the simulation that outputs breach metrics per time step.

### Phase 3 — RL interface and blocking action space

- Define the **action space** (pile spacing, number of rows, burial depth, can be added more).
- Define the **observation** (state maps `Map t_1 … t_4`, forecast).
- Define the **reward** (the increment of **breach metrics** decreases over time, or other algorithm).
- Build the agent ↔ SPHinXsim interface and run the first training loop.

**Deliverable:** a minimal end-to-end RL ↔ SPHinXsim training pipeline.

### Phase 4 — Evaluation and validation

- Scale tests will be conducted at *Northeastern University* and *Southeast University* to verify certain conditions.

---

## 6. Questions for the plan

- What is the appropriate **reward function** — breach width, outflow volume,
  downstream inundation area, or a combination?
- What RL algorithm (e.g. DQN, PPO, GRPO) is the best suit the
  pile-sinking blocking action space?
- Which scenario (piping, anti-seepage wall, mixed levee) should be the first
  validation target? Maybe the **standard piping** is the first.