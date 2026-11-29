# SPHinXsim Documentation

## Introduction

SPHinXsim is a Python and LLM-facing workflow for building, visualizing, validating, updating, and running SPH simulations on top of the SPHinXsys C++ library.

The project is designed around explicit simulation configuration rather than opaque prompt-only execution. A user can describe a scenario in natural language, generate a structured JSON config, revise that config with further instructions, validate it against strict schemas, and execute it through the SPHinXsys backend.

## What this repository provides

- A Python package, `sphinxsim`, with a CLI for config generation, update, visualization,  validation, and execution.
- Pydantic-based schemas for geometry, materials, particle generation, solver settings, observers, constraints, and recording options.
- LLM adapters with a local mock backend by default and API service based generation when configured.
- Native C++ bindings and simulation builders that bridge validated JSON configs to SPHinXsys runtime components.
- Tests and documentation covering schema rules, CLI behavior, and integrated simulation workflows.

## Core workflow

For a single desktop window with a JSON editor, PyVista Preview, and embedded
Chainlit chat, run `python -m sphinxsim workbench`. See
[Desktop Workbench](workbench.md) for configuration edits and Agent demonstrations.

SPHinXsim also includes two distinct AI-assisted workflows:

- **Workbench Chat** uses the configured LLM and discovered native MCP tools to
  discuss and propose changes to the open configuration. Review proposals in
  the JSON Editor before applying or saving them.
- **AgentCAE & RL** runs durable, bounded `calibration`, `optimization`, `sweep`,
  and Gymnasium `rl` (`SPHinXsim-v0`) workflows. It plans or loads candidate
  cases, asks for approval before execution by default, extracts VTP and `.dat`
  metrics, and records an auditable report. Start with
  `python -m sphinxsim agent --help` or `python -m sphinxsim rl --help`; see
  [AgentCAE & RL workflows](agent-cae.md) for setup and lifecycle instructions.

Both use the provider configured through `SPHINXSIM_LLM_PROVIDER`. The `mock`
provider is useful for deterministic local testing; it is not a natural-language
model. See [LLM testing](llm-testing.md) for provider setup.

The recommended user workflow is to use the **interactive shell**:

```bash
sphinxsim shell
```

Inside the shell, you can:

1. **Initialize from a verified template** (or load an existing file): `init 2d/column_collapse case.json` or `load config.json`
2. **Generate** a simulation config from natural language: `generate "water dam break" config.json`
3. **Preview with live disk watching**: `preview --watch`
4. **Ask the CLI-grounded agent** (or apply single-step updates): `ask "set end_time to 0.2 s and validate"` or `update "simulate for 2 s"`
5. **Explore** the simulator schema and capabilities: `explore what body types are supported?`
6. **Run** the validated simulation (synchronously or `--detach`): `run --output-dir run_01`
7. **Inspect quantitative results, `.dat` observers & high-quality renders**: `results --output-dir run_01` or `results --output-dir run_01 --renderer cycles -s render.png --color-by Velocity`
8. **Step or roll out Gymnasium RL environments interactively**: `rl init --preset dambreak_baffle`, `rl reset`, `rl step 0.2`, or `rl rollout --episodes 6 --policy cem`

In shell mode, you can also use slash-prefixed commands without quotes around the description, for example `/init 2d/dambreak config.json`, `/ask set end_time to 2 s`, or `/update simulate for 2 s`.
In shell mode, `validate` reloads the loaded file from disk so external edits are picked up immediately, and `preview --watch` automatically refreshes the open window when `config.json` changes on disk.
Geometry edits stay config-driven in shell mode: update the JSON, then rerun `preview` or `run` to rebuild from the current file.

Alternatively, you can use direct commands for non-interactive workflows:

- `sphinxsim templates` / `sphinxsim init` — List verified 2D/3D cases and initialize a new config with its assets
- `sphinxsim restore` — Atomically roll back (or redo) `config.json` from `<config.json>.bak` (`undo` in `shell`)
- `sphinxsim generate` — Create a config from description
- `sphinxsim update` — Modify an existing config
- `sphinxsim ask` — Run a multi-step agentic turn over SPHinXsim CLI operations (supports `--dry-run`)
- `sphinxsim explore` — Ask schema and functionality questions
- `sphinxsim validate` — Check config validity
- `sphinxsim run` / `sphinxsim job` — Execute a validated simulation (`--output-dir`, `--detach`, `job wait/status/logs/cancel/results`)
- `sphinxsim results` — Summarize VTP frames, `.dat` observer/energy series, quality checks, VTK screenshots, and ray-traced **Blender Cycles** renders or portable scene bundles (`--renderer cycles`, `--fluid-surface`, `--save-bundle`)
- `sphinxsim preview` — Render an interactive geometry/BC preview (`--watch`) or export/render pre-run setups with PyVista or Blender Cycles
- `sphinxsim workbench` — Open the desktop JSON Editor, Preview, and Chat
- `sphinxsim agent` — Manage durable AgentCAE (`calibration`, `optimization`, `sweep`) and `rl` workflows, and `promote` winning candidates back to `config.json`
- `sphinxsim rl` — Validate/inspect an `RLEnvSpec` (`rl info`) or run a bounded Gymnasium rollout (`rl rollout`)
- `sphinxsim --generate-completion {bash|zsh|fish}` — Print shell completion scripts

For detailed examples and all command options, see [CLI Usage](cli-usage.md).

## High-level architecture

- `sphinxsim/cli.py`:
  Command-line entry point for configuration, visualization, native execution,
  desktop Workbench, MCP, AgentCAE, and Gymnasium RL workflows. It resolves
  project-local paths, validates configs before execution, and routes runtime
  output into project-managed build directories.
- `sphinxsim/agent/`:
  Durable AgentCAE planning, approval, execution, multi-parameter search
  (`monotonic_bracket`, `coordinate_search`, `nelder_mead`, `grid_sweep`), VTP and
  `.dat` time-series analysis, persistence, and workflow orchestration. See
  [AgentCAE & RL workflows](agent-cae.md).
- `sphinxsim/rl/`:
  Standard Gymnasium environment (`SPHinXsimEnv` / `SPHinXsim-v0`) supporting
  both episodic config-patch and online `stepBy` execution, built-in presets,
  and deterministic Cross-Entropy Method (`cem` / `cem_linear`) rollout policies.
- `sphinxsim/ui/workbench/` and `sphinxsim/ui/chatbot/`:
  Desktop JSON editing, preview, and Chat integrations. See
  [AI Workbench](workbench.md).
- `sphinxsim/visualization/`:
  Interactive PyVista geometry/particle preview (`preview.py`, `preview_runtime.py`, `particle_visibility.py`) and isolated **Blender Cycles** ray-tracing & portable scene-bundle export (`cycles_export.py`, `blender_cycles_worker.py`, `cycles_runner.py`, `cycles_overlay.py`). See [Visualization](visualization.md).
- `sphinxsim/config/schemas.py`:
  Defines the top-level `SimulationConfig` and the typed config surface for system domains, global resolution, shapes, oriented boxes, particle generation, fluid bodies, continuum bodies, solid bodies, boundary conditions, observers, restart settings, body constraints, and extra state recording.
- `sphinxsim/llm/`:
  Provides LLM backends that translate natural-language prompts into schema-compliant configs and answer schema exploration questions. The default mock backend supports deterministic local testing, while OpenAI-compatible, NVIDIA, and Ollama backends use the shared `SPHINXSIM_LLM_PROVIDER`, `SPHINXSIM_LLM_MODEL`, `SPHINXSIM_LLM_BASE_URL`, and `SPHINXSIM_LLM_API_KEY` settings.
- `sphinxsim/sph_simulation/` and native bindings:
  Build and load SPHinXsys-backed simulation objects from validated JSON, including fluid and continuum-oriented workflows exposed through the Python package.

## Current capabilities

SPHinXsim currently supports a broader config surface than a basic fluid-only demo workflow:

- Fluid dynamics configurations with typed fluid materials, inflow boundary conditions, observers, and solver controls.
- Continuum dynamics configurations with continuum material models (including `plastic_continuum` for soil/granular cases) and dedicated continuum solver parameters.
- Solid boundary/body definitions required by the current validation and simulation builders.
- Config-driven geometry composition using domains, shapes, oriented boxes, transforms, and particle-generation settings.
- Incremental config editing through the CLI update command instead of regenerating cases from scratch.
- Schema exploration through the CLI explore command for questions about supported bodies, materials, and simulator behavior.
- LLM-assisted configuration proposals and native MCP tool discovery in the Workbench.
- Durable AgentCAE (`calibration`, `optimization`, `sweep`) and Gymnasium RL (`SPHinXsim-v0`) workflows with approval checkpoints, persisted runs, VTP/`.dat` result analysis, reports, and candidate promotion.

The repository remains config-first: natural-language generation is useful for initialization and revision, but the validated JSON artifact is the authoritative simulation input.

## Current direction

The codebase is positioned for richer multi-physics growth while staying strict about validation boundaries. In practice, that means expanding benchmark coverage, continuing to improve continuum and coupled workflows, and strengthening the path from prompt to executable, testable simulation assets.

## LLM test matrix

The repository now supports two LLM testing modes:

- Mocked tests are always safe for CI and run without any external service.
- Ollama integration tests run locally when Ollama is available and are skipped in CI.

See [LLM testing](llm-testing.md) for the exact test matrix, environment variables, and local commands.

## Why this project matters

SPHinXsys provides strong performance and physical modeling, but direct setup can be expensive for rapid iteration. SPHinXsim narrows that gap by combining:

- A structured Python interface for orchestration and validation.
- LLM-assisted config authoring and revision.
- Native execution against SPHinXsys kernels once the config is validated.

Together, these pieces provide a practical path from idea to executable simulation with clearer structure, stronger reproducibility, and lower onboarding friction.
