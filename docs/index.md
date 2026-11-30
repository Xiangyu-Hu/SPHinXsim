# SPHinXsim Documentation

SPHinXsim is an agent-ready simulation platform built on top of the [SPHinXsys](https://github.com/Xiangyu-Hu/SPHinXsys) C++ multi-physics library. It pairs strict, schema-validated JSON simulation specifications with compiled 2D/3D native bindings, interactive PyVista and Blender Cycles visualization, a desktop Workbench, an official MCP server, and durable AgentCAE and Gymnasium reinforcement-learning workflows.

## Design Philosophy

* **Explicit JSON as the single source of truth**: Natural-language generation, CLI/shell editing, Workbench diffs, and AgentCAE parameter sweeps all produce or patch a validated `SimulationConfig` JSON artifact before touching the solver.
* **Shared admission & execution boundaries**: CLI commands, MCP tools, the desktop Workbench, and AgentCAE planners validate inputs against the same Pydantic schemas and `sphinxsim.runtime.physics` checks.
* **Zero hidden side effects**: Inspection, validation, and dry runs never rewrite source configs or start solvers; persistent computations use frozen project inventories, explicit job references, and SQLite checkpoints.

## Choose Your Workflow

| Goal | Recommended Entry Point | Guide |
| --- | --- | --- |
| Build from source & install extras | `pip install -e ".[...]"` + `vcpkg` | [Installation](installation.md) |
| Run & inspect simulations from terminal | `sphinxsim init` / `shell` / `run` / `results` | [CLI & Shell Reference](cli-usage.md) |
| Preview geometry, particles, or ray-trace | `sphinxsim preview` / `results --renderer cycles` | [Visualization & Cycles](visualization.md) |
| Learn JSON setup step by step | `2d/*`, `3d/*`, and `project/*` cases | [Tutorials & Templates](learning/index.md) |
| Choose the right AI interface | `ask`, `workbench`, `mcp`, `agent`, `rl` | [AI Ecosystem Overview](ai-overview.md) |
| Edit visually with embedded AI Chat | `sphinxsim workbench` | [AI Workbench](workbench.md) |
| Run calibration, optimization, or sweeps | `sphinxsim agent start` | [AgentCAE](agent-cae.md) |
| Train closed-loop feedback control | `sphinxsim rl` / `agent start --workflow-kind rl` | [Gymnasium RL](agent-rl.md) |
| Connect Claude, Cursor, or custom agents | `sphinxsim mcp --root /workspace` | [MCP Tool Reference](mcp.md) |

## Repository Architecture

```text
sphinxsim/
├── config/          # Pydantic SimulationConfig schemas, migrations, UpdatePatch
├── runtime/         # Physics admission, frozen projects, job supervisor, VTP/quality checks
├── llm/             # Provider abstraction (mock, ollama, openai, nvidia_nim) & MCP tool loop
├── agent/           # LangGraph + SQLite AgentCAE orchestration, planners, extractors, workflows
├── rl/              # Gymnasium environments (SPHinXsimGymEnv) & chunked CEM / PPO / SB3 trainers
├── ui/              # Desktop Workbench (PySide6 + PyVistaQt + Chainlit Chat)
├── visualization/   # Interactive PyVista preview, JSON property tree, Blender Cycles export
├── bindings/        # Native pybind11 C++ loaders (_sphinxsys_core_2d / _3d)
├── sph_simulation/  # C++ simulation builders bridging JSON to SPHinXsys
├── cli.py           # Primary CLI, interactive shell, and ask command
├── commands.py      # Structured CLI (capabilities, compile, geometry, project, job, desktop, mcp)
└── operations.py    # Canonical 31-tool registry shared by CLI, ask, and stdio MCP
```

## Quick Example

```bash
# Initialize from a verified template, inspect, and run
sphinxsim init 2d/column_collapse case.json
sphinxsim validate case.json
sphinxsim preview case.json --with-particles
sphinxsim run case.json --output-dir runs/run_01
sphinxsim results case.json --output-dir runs/run_01 --screenshot final.png --color-by Velocity
```

For AI-assisted setup and orchestration, start with the [AI Ecosystem Overview](ai-overview.md) and [LLM Providers & Testing](llm-testing.md).
