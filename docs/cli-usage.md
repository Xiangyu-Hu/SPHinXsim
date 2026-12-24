# CLI & Shell Reference

SPHinXsim provides a unified `sphinxsim` (or `python -m sphinxsim`) command-line interface and interactive shell for template initialization, natural-language authoring, schema validation, CadQuery modeling, persistent solver execution, visualization, MCP serving, AgentCAE workflows, and Gymnasium RL.

Structured JSON output, persistent jobs, and external MCP clients share the exact same operations; see [Native Agent & Desktop Execution](agent-workflows.md) and [MCP Server & Tool Reference](mcp.md).

---

## Global Options

```bash
sphinxsim --version
sphinxsim --help
sphinxsim --generate-completion {bash|zsh|fish}
```

See [Installation Overview](installation.md#cli-shell-auto-completion) for shell auto-completion setup.

---

## Quick-Start Workflows

### 1. Template-First Workflow (Deterministic)

```bash
# Discover verified 2D/3D cases and initialize a local working copy + assets
sphinxsim templates
sphinxsim init 2d/column_collapse case.json --overwrite

# Validate, preview geometry, run, and inspect results
sphinxsim validate case.json
sphinxsim preview case.json --with-particles
sphinxsim run case.json --output-dir runs/run_01
sphinxsim results case.json --output-dir runs/run_01 --screenshot final.png --color-by Velocity
```

### 2. Interactive Shell (Recommended for Iteration)

```bash
sphinxsim shell
# Or load a configuration and open its preview immediately in an interactive terminal:
sphinxsim shell path/to/config.json --root /workspace
```

Example session:

```text
sphinxsim> init 2d/dambreak config.json
sphinxsim> preview --watch
sphinxsim> ask "set end_time to 2.0 s and validate"
sphinxsim> run --output-dir runs/dam_01
sphinxsim> results --output-dir runs/dam_01 --color-by Pressure
sphinxsim> plot
sphinxsim> undo
sphinxsim> exit
```

Key shell ergonomics:

* **Tab completion & history**: Press `Tab` for command and file path completion (including `~` and nested directories), and `Up`/`Down` for session history (`pyreadline3` provides this on Windows).
* **Slash shortcuts**: Prefix commands with `/` to pass multi-word descriptions without quotes, e.g. `/generate water dam break config.json`, `/update simulate for 2 s`, `/ask set end_time to 2 s`, `/explore what body types are supported?`.
* **Relative paths**: Resolved against the current working directory first, then `.build-temp/`.
* **Automatic reload**: `validate` always reloads the active file from disk. `preview --watch` polls `config.json` and automatically reloads the docked property tree and scene when external edits occur (unless you have unsaved local GUI edits).
* **No geometry lock**: Geometry edits are config-first—edit or `update` the JSON, then rerun `validate`, `preview`, or `run`.

---

## Direct CLI Command Reference

### Templates, Backup & Validation

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim templates [--json]` | List verified `2d/*`, `3d/*`, `examples/*`, and `project/*` simulation templates. |
| `sphinxsim init TEMPLATE FILE [--overwrite]` | Copy a verified template and stage referenced `.stl`/`.txt`/`.dat` assets under `assets/`. |
| `sphinxsim validate [FILE]` | Validate `config.json` (default) against `SimulationConfig` and `sphinxsim.runtime.physics`. |
| `sphinxsim restore [FILE] [--dry-run]` | Atomically swap `FILE` (`config.json` default) and `<FILE>.bak` (acts as undo/redo). |
| `sphinxsim project FILE --root DIR [--json]` | Inspect the explicit file inventory and SHA-256 hashes before job submission. |

### AI Authoring & Agentic Turns

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim ask "PROMPT" [-c FILE] [--output-dir DIR] [--root DIR] [--dry-run] [--json]` | Run a multi-step agentic turn over in-process SPHinXsim tools (`templates`, `template_init`, `config_read`, `config_patch`, `config_restore`, `search_docs`, `validate`, `geometry`, `submit`, `job_*`, `results_summary`). `--dry-run` enforces read-only mode. |
| `sphinxsim generate "DESC" [-o FILE]` | Generate a new validated `SimulationConfig` from natural language (writes to stdout unless `-o` is given). |
| `sphinxsim update FILE "INSTRUCTION" [-o FILE] [--patch-mode] [--dry-run] [--strict {true,false}]` | Modify an existing config via LLM rewrite or `--patch-mode` (`UpdatePatch`). |
| `sphinxsim explore "QUESTION"` | Ask the configured LLM questions about supported schemas, bodies, materials, and solver options. |

Provider selection (`mock`, `ollama`, `openai`, `nvidia_nim`) is controlled via `SPHINXSIM_LLM_PROVIDER` and `SPHINXSIM_LLM_*` environment variables. See [AI Ecosystem Overview](ai-overview.md) and [LLM Providers & Testing](llm-testing.md).

### Compilation & CAD Geometry

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim compile SPEC_FILE [-o FILE] [--json]` | Compile a `{ "version": 1, "configuration": ... }` specification with explicit physical units (e.g. `mm`) into native numeric JSON without modifying the source file. |
| `sphinxsim geometry RECIPE_FILE [-o DIR] [--detach] [--root DIR] [--json]` | Generate meter-based `model.stl`, `model.step`, `recipe.json`, and `cad-result.json` from a data-only CadQuery recipe (requires the `cad` extra). |

### Simulation Execution & Persistent Jobs

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim run [FILE] [--output-dir DIR]` | Validate, build C++ SPHinXsys components, and run synchronously. Default output root: `<workspace>/.sphinxsim/staging`. |
| `sphinxsim run FILE --detach [--root DIR] [--submission-id UUID] [--json]` | Submit a persistent detached background job (returns `reference` JSON with `job_id` and `request_sha256`). |
| `sphinxsim run --request REQ_JSON --output DIR` | Execute an already-frozen execution request under an external scheduler. |
| `sphinxsim job <status\|logs\|wait\|continue\|cancel\|results> REF_FILE [--timeout SEC] [--root DIR] [--json]` | Inspect, wait for (`--timeout 120` default), continue a leased particle instance, cancel, or read results for a detached job reference (`-` reads `REF_FILE` from stdin). |

### Preview & Results Inspection

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim preview [FILE] [options]` | Render an interactive 3D geometry/BC preview, watch disk edits, generate particles, or export screenshots / Cycles bundles. |
| `sphinxsim results [FILE] [--output-dir DIR] [options]` | Summarize VTP frames, `.dat` observer/energy time series, and quality checks; optionally plot recorded series, render VTK or Blender Cycles images/sequences, or export Cycles bundles. |

Common rendering options shared by `preview` and `results`:

* `--screenshot FILE` / `-s FILE`: Save an off-screen PNG (implies `--off-screen` on `preview`).
* `--renderer {vtk,cycles}`: Select PyVista/VTK (default) or Blender Cycles ray tracing.
* `--samples INT`: Cycles samples per pixel (default: `64`).
* `--resolution WxH`: Cycles image resolution (default: `1600x900`).
* `--fluid-surface`: Reconstruct smooth refractive fluid meshes via Blender Geometry Nodes.
* `--transparent-bg`: Render Cycles with transparent alpha background and ground shadow catcher.
* `--no-overlay`: Omit the 2D Qt scientific HUD (color bar, timestamp, legend) on Cycles PNGs.
* `--save-bundle DIR`: Export a portable Cycles Scene Bundle (`scene.json` + `.bin` buffers) without Blender.
* `--save-blend FILE`: Save the `.blend` file constructed by the Cycles worker.
* `--blender PATH`: Override Blender executable path (defaults to `SPHINXSIM_BLENDER_EXECUTABLE` or `PATH`).

Additional `preview` flags: `--with-particles`, `--off-screen`, `--watch`, `--watch-output-dir DIR`.

Additional `results` flags: `--color-by FIELD`, `--frame {latest,first,all,N}`, `--json`.
* `--plot-time-series [FILE]`: Plot every recognized recorded `.dat` file, with one subplot per file and separate lines for its columns. Without `FILE`, saves `time_series.png` in the output directory. Requires the `visualization` extra (`matplotlib`).

See [Visualization & Cycles](visualization.md) for full GUI and rendering details.

### Desktop, MCP, AgentCAE & Gymnasium RL

| Command | Summary & Key Options |
| --- | --- |
| `sphinxsim workbench [FILE] [--workspace DIR]` | Launch the desktop PySide6 window (PyVista Preview + JSON Editor + Chainlit Chat). See [AI Workbench](workbench.md). |
| `sphinxsim desktop serve FILE --reference-file REF [--locale {en,zh}] [--theme {light,dark}]` | Start the authenticated loopback native desktop server for external automation. |
| `sphinxsim desktop <status\|apply\|save\|preview\|particles\|run\|render\|continue\|cancel\|result\|edit\|screenshot\|stop> REQ --desktop-reference REF [--json]` | Send an observed-version command to a running native desktop instance. |
| `sphinxsim mcp --root DIR [--desktop-reference REF]` | Run the official stdio MCP server over `sphinxsim.operations.TOOLS`. See [MCP Server & Tool Reference](mcp.md). |
| `sphinxsim agent [--workspace DIR] <start\|status\|approve\|resume\|cancel\|report\|promote\|events\|execution\|results\|extractor> ...` | Manage durable AgentCAE calibration, optimization, sweep, and RL workflows. See [AgentCAE](agent-cae.md). |
| `sphinxsim rl <check-env\|rollout> ...` | Validate `GymEnvSpec` contracts (`check-env`) and replay promoted RL policy bundles (`rollout`). See [Gymnasium RL Workflows](agent-rl.md). |

Both the `sphinxsim shell` preview workspace and the separate native desktop
window started by `sphinxsim desktop serve` have three top-level menus:
**Simulation**, **Investigation**, and **Help**. In the shell workspace,
**Simulation** contains project/configuration open actions, Preview, Run
Simulation, Render, and view controls. In the native desktop window, it contains
the current editor's Preview, Run Simulation, Render, configuration, and view
actions.

**Investigation** provides New/Open, adding the saved current case as an isolated
run, run status and selection, result comparison, animation, time-series
comparison, and ZIP export. In **Manage runs**, selecting **Overlay matching
variables on shared axes** before **Time series** overlays same-named variables
from the selected runs; leave it unchecked for separate per-file plots. In the
run list, **Rename / alias** changes a run's display name in the run list,
comparisons, time-series legends, and archive manifest while preserving its ID.
**Delete selected** removes finished runs' frozen cases and investigation-local
results while retaining shared job data. Active runs must finish before
deletion; return to the current configuration first if viewing a historical
result. In the interactive shell, **Return to current
configuration** restores the editable case after viewing a frozen run. Use
Investigation actions after loading a config with `sphinxsim shell FILE` or the
`load FILE` command;
the config must be inside the selected workspace (the current directory by
default, or the directory passed with `--root`). Investigation data is stored in
`.sphinxsim/investigations/` beneath that workspace. If `.sphinxsim/staging/`
contains a successful foreground trial whose saved config and project assets
still match exactly, adding it freezes the case and moves its output into the
investigation without rerunning. A staged trial that is unfinished, failed, or
does not match is rejected. When no staged trial exists, the existing isolated
job workflow remains: freeze the case, submit it, and reuse a matching verified
completed job when available. Reusing a tracked job does not move or delete that
job. Exports include frozen cases, run records, and available raw and verified
results so they can be inspected without access to the original workspace.
The shell workspace's bottom status bar keeps a one-line summary of the loaded
configuration, preview/simulation state, and selected investigation. Creating or
opening an investigation updates its name and run count there; adding a run also
shows the newest run ID and its current submission state.

---

## Interactive Shell Command Reference

Inside `sphinxsim shell`, all direct commands above work against the currently loaded configuration (so `FILE` can be omitted for `validate`, `preview`, `run`, `results`, `restore`), plus the following shell-specific commands:

| Shell Command | Behavior |
| --- | --- |
| `load FILE` | Load and validate a configuration file; in an interactive terminal, immediately open or update its persistent preview and JSON editor. |
| `undo` | Alias for `restore` on the currently loaded file. |
| `run --detach` | Submit a detached job and save its reference to `.sphinxsim/last-job.json` (used as default by `job ...` in shell mode). |
| `run --with-animation` | Run particle generation (`preview --with-particles`), `initialize-simulation`, and `continue-to-run` with live 75 ms VTP polling. |
| `initialize-simulation` | Build and initialize the retained particle-preview simulation and display initial body snapshots. |
| `continue-to-run` | Run the initialized simulation while refreshing each body's latest complete VTP every 75 ms. |
| `replay` / `replay --relaxation` | Replay saved simulation snapshots (including partial output from a failed run) or `_ite_` particle-relaxation snapshots at up to 25 FPS in the persistent Qt window. The replay toolbar also lets you switch between available sequences. |
| `plot [--output-dir DIR]` | Show recorded observer and reduced-quantity `.dat` series in a full-size tab alongside the spatial preview. Defaults to the most recent shell run's output directory, or `<workspace>/.sphinxsim/staging`. |
| `agent preview` / `agent attach ID` | Open or attach the persistent Qt preview window to a durable AgentCAE workflow. |
| `rl <init\|info\|check-env\|reset\|step\|rollout\|close>` | Interactively inspect, reset, step, and roll out `SPHinXsimGymEnv` against the loaded config. |
| `help` / `exit` | List commands or exit the shell. |

In the shell workspace, **Simulation → View → Exit** or closing the workspace
window exits the shell and interrupts a foreground simulation. Detached jobs are
not cancelled, and the parent terminal's virtual environment remains active.

!!! note "Live animation & replay requirements"
    Persistent shell preview, live 75 ms snapshot updates (`continue-to-run`), and `replay` require the `visualization` extra (`pyvistaqt`) alongside base `PySide6`. If Qt playback is unavailable, simulations still run to completion with a warning.

---

## Practical Examples

### Example 1: Template, Watch, Agentic Edit, Run & Undo

```bash
sphinxsim shell
> templates
> init 2d/column_collapse case.json
> preview --watch
> ask --dry-run "Change end_time to 0.05 s"
> ask "Change end_time to 0.05 s and validate"
> run --output-dir runs/collapse_01
> results --output-dir runs/collapse_01 --json
> undo
> exit
```

### Example 2: Blender Cycles Rendering & Headless HPC Bundle Export

```bash
# Render analytical particle spheres on a workstation with Blender installed
sphinxsim results case.json --output-dir runs/collapse_01 \
  --renderer cycles --screenshot collapse_vel.png \
  --color-by Velocity --samples 128 --resolution 1920x1080

# Reconstruct a smooth refractive water mesh + save .blend project
sphinxsim results dambreak.json --output-dir runs/dambreak_01 \
  --renderer cycles --fluid-surface --transparent-bg \
  --screenshot water.png --save-blend dambreak.blend

# Export a portable Cycles scene bundle on a headless node (no Blender/PyVista needed)
sphinxsim results case.json --output-dir runs/collapse_01 \
  --save-bundle ./cycles_bundle --color-by Velocity
```

### Example 3: Continuum Dynamics (Soil Column Collapse)

```bash
sphinxsim validate tests/test_simulation/test_2d_simulation/cases/column_collapse/config.json
sphinxsim run tests/test_simulation/test_2d_simulation/cases/column_collapse/config.json --output-dir runs/soil
```

---

## Output Locations & Error Handling

* **Foreground trial output**: Preview-with-particles and the default foreground run share `<workspace>/.sphinxsim/staging/`. Starting a new particle trial clears its prior `output/`; restart/reload data is cleared unless the config requests restart. A successful foreground run can be added to an investigation without rerunning: the saved config and referenced assets must still exactly match the completed trial, and its `output/` is moved into the investigation. Preview-only, failed, or changed trials cannot be accepted.
* **Explicit and detached output**: `run --output-dir DIR` keeps using the requested output root and does not become an adoptable staged trial; it invalidates any earlier unaccepted staged trial. Detached jobs remain isolated and retain their existing job-reference workflow.
* **Shell scratch files**: `.build-temp/` under the workspace root.
* **Detached job reference (shell)**: `.sphinxsim/last-job.json`.
* **Config backups**: Validated `ask` (`config_patch`) and `agent promote` writes create `<config.json>.bak` for atomic rollback with `restore` / `undo`.

If a command fails:
1. **Validation failure**: Run `sphinxsim validate <file>` for exact schema and `sphinxsim.runtime.physics` admission diagnostics.
2. **Generation/update failure**: Check `SPHINXSIM_LLM_PROVIDER` and model settings in [LLM Providers & Testing](llm-testing.md), or use `sphinxsim init` from a verified template first and patch incrementally with `ask`.
3. **Execution failure**: Inspect `--output-dir` logs or `sphinxsim job logs <ref>` for detached jobs.
