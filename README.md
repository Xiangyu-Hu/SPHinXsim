# ![SPHinXsim Logo](assets/images/logo.png) SPHinXsim

**Project status**  
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/mit)
[![Linux](https://img.shields.io/badge/os-Linux-green.svg)](https://shields.io/)
[![Windows](https://img.shields.io/badge/os-Windows-green.svg)](https://shields.io/)
[![macOS](https://img.shields.io/badge/os-macOs-green.svg)](https://shields.io/)
![ci workflow](https://github.com/Xiangyu-Hu/SPHinXsim/actions/workflows/ci.yml/badge.svg?event=push)
[![Heterogeneous Computing](https://img.shields.io/badge/Heterogeneous-Computing-orange)](https://shields.io/)
[![UI CLI Interface](https://img.shields.io/badge/UI-CLI_Interface-orange)](https://shields.io/)
[![AI Native](https://img.shields.io/badge/AI-native-green)](https://shields.io/)

SPHinXsim is the agent-ready multi-physics simulation platform for [SPHinXsys](https://github.com/Xiangyu-Hu/SPHinXsys). It provides a structured, JSON-first Python, desktop, CLI, and MCP interface for authoring, validating, visualizing, and running smoothed particle hydrodynamics (SPH) simulations—for both human engineers and autonomous AI workflows.

Documentation site: <https://xiangyu-hu.github.io/SPHinXsim/>

---

## Core Capabilities

* **JSON-first simulation authoring**: Strict Pydantic schemas (`SimulationConfig`) and shared native admission checks (`sphinxsim.runtime.physics`) keep `config.json` as the single source of truth across CLI, Workbench, MCP, and C++.
* **Native SPHinXsys C++ execution & SYCL**: Compiled 2D/3D pybind11 bindings (`_sphinxsys_core_2d`, `_sphinxsys_core_3d`) supporting fluid dynamics, continuum/plastic-continuum mechanics, rigid bodies, Simbody coupling, and CPU/GPU SYCL presets.
* **CAD geometry & verified templates**: Built-in `2d/*`, `3d/*`, and `project/*` simulation templates (`sphinxsim templates` / `init`) plus data-only CadQuery STEP/STL generation (`sphinxsim geometry`).
* **Interactive visualization & Blender Cycles**: Real-time Qt/PyVista geometry and particle preview (`--with-particles`, `--watch`, sphere splats, per-body clipping, field colormaps) alongside isolated ray-traced **Blender Cycles** rendering and portable HPC scene bundle export (`--renderer cycles`, `--save-bundle`).
* **Full AI & Agentic Stack**:
  * **Natural-language & agentic CLI**: Single-step `generate` / `update` / `explore` and multi-step `sphinxsim ask` grounded on native tools, `.bak` backups, and multimodal image review.
  * **Desktop AI Workbench**: PySide6 window combining a live PyVista viewport, searchable JSON property editor, and embedded Chainlit Chat with revision-bound `config_propose` diffs.
  * **External Agent MCP & Native Desktop**: Official stdio MCP server (`sphinxsim mcp`) and loopback native desktop controller (`sphinxsim desktop`) exposing 31 schema-validated operations.
  * **Durable AgentCAE & Gymnasium RL**: LangGraph + SQLite checkpointed workflows for `calibration`, `optimization`, `sweep`, and closed-loop `rl` (`SPHinXsimGymEnv`) with visual preflight, declarative VTP/`.dat` extractors, and bounded replanning.

---

## Quick Start

First build the native C++ dependencies and extensions by following the [Installation Guide](docs/installation.md) ([Linux](docs/installation-linux.md), [Windows](docs/installation-windows.md), [macOS](docs/installation-macos.md)).

### Install Python Extras

Choose the extras matching your workflow (on Linux and macOS):

```bash
# Full installation (CAD, MCP, headless results, RL, Workbench, visualization, tests)
python -m pip install -e '.[dev,cad,chatbot,mcp,results,rl,visualization]'
```

On Windows, omit `cad` to avoid CadQuery/CasADi DLL conflicts with the native bindings (see the [Windows guide](docs/installation-windows.md)):

```powershell
python -m pip install -e ".[dev,rl,visualization]"
```

Verify the CLI:

```bash
sphinxsim --help
sphinxsim capabilities --json
```

### 5-Minute Workflow

```bash
# 1. Start from a verified 2D/3D template
sphinxsim templates
sphinxsim init 2d/column_collapse project/config.json --overwrite

# 2. Validate, preview, and edit interactively
sphinxsim validate project/config.json
sphinxsim preview project/config.json --watch

# 3. Ask the CLI-grounded agent (or use sphinxsim shell / sphinxsim workbench)
sphinxsim ask "Set end_time to 0.2 s and validate the configuration" -c project/config.json

# 4. Run and inspect quantitative results + Cycles renders
sphinxsim run project/config.json --output-dir project/run_01
sphinxsim results project/config.json --output-dir project/run_01 --renderer cycles --screenshot render.png --color-by Velocity
```

Other entry points:

```bash
sphinxsim shell                       # Interactive prompt with live preview & RL controls
sphinxsim workbench                   # Desktop JSON Editor + PyVista Preview + Chainlit Chat
sphinxsim agent --help                # Durable AgentCAE calibration, optimization, sweep & RL
sphinxsim rl --help                   # Gymnasium environment checks & policy rollouts
sphinxsim mcp --root /workspace       # Official stdio MCP server for external AI agents
```

---

## Documentation

* [Documentation Home](docs/index.md)
* [Installation Guide](docs/installation.md)
* [CLI & Shell Reference](docs/cli-usage.md)
* [Visualization & Blender Cycles](docs/visualization.md)
* [Learning Tutorials & Templates](docs/learning/index.md)
* [AI Ecosystem Overview](docs/ai-overview.md) — [Workbench](docs/workbench.md), [AgentCAE](docs/agent-cae.md), [Gymnasium RL](docs/agent-rl.md), [Native Agent Execution](docs/agent-workflows.md), [MCP Reference](docs/mcp.md), [LLM Providers & Testing](docs/llm-testing.md)
* [Theoretical Background](docs/theoretical-background.md)

---

## Weekly Open Q&A Session

Join our **weekly online Q&A session** to discuss SPHinXsim, SPHinXsys, and related topics:

* **When:** Every Friday at 12:00 PM (Germany local time, CET/CEST)
* **Duration:** 30 minutes or longer
* **Where:** Online via Microsoft Teams ([Join Meeting](https://teams.microsoft.com/meet/364917695711033?p=beQ12Ie0Hxrll1W5ND))

Please post questions in advance on [GitHub Discussions](https://github.com/Xiangyu-Hu/SPHinXsim/discussions) (prioritized during the session; ~5–7 minutes per question). For in-depth bugs or feature proposals, open a GitHub issue.

---

## Community, Citation & Contributing

* **Users**: Report bugs, API/UX suggestions, and simulation feedback via GitHub Issues.
* **Academic users**: If SPHinXsim contributes to your research, please cite SPHinXsys / SPHinXsim in your publications. Contact <xiangyu.hu@tum.de> for academic collaboration or support.
* **C++ & Python contributors**: Fork the repository, develop incrementally with full tests (`pytest tests/ examples/ -v` and `ctest`), and open a pull request. New C++ simulation features follow the isolated two-step workflow under `project/` described in [project/README.md](project/README.md).
* **Developing with AI agents**: Follow incremental changes, build context from the architecture docs first, keep C++ extensions isolated in `project/`, and always run the full relevant test suite before submitting.
