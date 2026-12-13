# Native Agent & Desktop Execution

SPHinXsim uses the same `sphinxsim` CLI and `sphinxsim.operations` contract for both human operators and external autonomous agents. The official stdio MCP server exposes the exact same operations—no separate agent runtime, cloud control plane, or container image is required.

Related guides:

* [AI Ecosystem Overview](ai-overview.md)
* [MCP Server & Tool Reference](mcp.md)
* [AI Workbench](workbench.md)
* [AgentCAE Workflows & Calibration](agent-cae.md)
* [Gymnasium RL Workflows](agent-rl.md)
* Companion agent skill: [`.github/skills/sphinxsim/SKILL.md`](https://github.com/Xiangyu-Hu/SPHinXsim/blob/main/.github/skills/sphinxsim/SKILL.md) (install the full `sphinxsim` skill directory including `references/` through your client's skill mechanism; it guides experiment design and quality interpretation without granting access).

---

## Installation

Follow the [Installation Guide](installation.md) to build the compiled native bindings and install the required extras (`cad`, `mcp`, `results`, `rl`, `visualization`, `chatbot`, `dev`). On Windows, omit the `cad` extra (see [Windows Installation](installation-windows.md)).

* `cad` installs CadQuery/OCCT and mesh validation dependencies (`sphinxsim geometry`).
* `results` supplies VTK and mesh boolean support for headless result export and quality checks without Qt.
* `mcp` provides the official MCP Python SDK (also included in base `sphinxsim`).
* `visualization` supplies PyVista / PyVistaQt for interactive and off-screen rendering.

Detached local jobs use native process supervision on POSIX and Windows (Windows workers use hidden console processes and process-identity checks for cancellation). Remote desktops, GPU isolation, authentication gateways, and containers belong to the deployment owner.

---

## Configuration and action authority

* **Single source of truth**: Native snake_case JSON (`SimulationConfig`) defines *what* to simulate; explicit CLI/MCP operations define *what to do*.
* **Non-destructive inspection**: `validate`, `project`, `preview`, and `results` never rewrite your source JSON. `compile` returns a new native configuration with unit-conversion and normalization diagnostics for explicit review before applying.
* **Frozen project inventories**: File references resolve within the owner-selected `--root` workspace. A frozen project includes the entry JSON and the complete admitted resource inventory (sizes and SHA-256 hashes). Raw file hashes and normalized configuration identities have distinct scopes and must not be substituted for one another.
* **Structured machine output**: `--json` selects `{ "ok": true, "data": ... }` or structured JSON error output; native solver diagnostics go to stderr or bounded job logs.

---

## Configuration and CAD

```bash
sphinxsim capabilities --json
sphinxsim templates --json
sphinxsim init 2d/column_collapse project/config.json --root /workspace --json
sphinxsim validate project/config.json --root /workspace --json
sphinxsim compile specification.json -o reviewed-config.json --json
sphinxsim geometry recipe.json -o project/models/candidate --json
sphinxsim results project/config.json --output-dir project/run_01 --root /workspace --json
sphinxsim results project/config.json --output-dir project/run_01 \
  --save-bundle project/cycles_bundle --color-by Velocity --root /workspace --json
sphinxsim results project/config.json --output-dir project/run_01 \
  --plot-time-series project/time_series.png --root /workspace --json
```

`results_summary` can create the same time-series chart by setting
`plot_time_series` to a workspace-relative PNG path. It plots the `.dat` files
declared by the simulation configuration; no parallel chart configuration is
needed. Agent workflows can request this through the same results operation.

### Unit Compilation (`compile`)

`compile` accepts `{ "version": 1, "configuration": <native configuration> }` where explicitly supported quantities may use unit objects such as `"particle_spacing": { "value": 25, "unit": "mm" }`. Compilation emits standard native numeric JSON and rejects combining explicit quantity units with `characteristic_dimensions` scaling.

### Data-Only CAD (`geometry`)

```json
{
  "version": 1,
  "unit": "mm",
  "operations": [
    {"id": "body", "op": "box", "args": {"size": [2000, 1000, 800]}}
  ],
  "output": "body"
}
```

Query `capabilities.modeling` for supported sketches, extrusion, revolution, loft, sweep, booleans, and transforms. `geometry` accepts data only—never arbitrary Python or shell code—and outputs meter-based `model.stl`, `model.step`, `recipe.json`, and `cad-result.json` with bounds, volume, mesh checks, and SHA-256 hashes. CAD generation never defines materials, boundary conditions, or physical bodies; attach generated meshes explicitly in `SimulationConfig`.

For long CAD runs, `geometry recipe.json --detach --root /workspace --json` returns a job reference immediately (MCP `geometry` defaults to detached; pass `detach: false` with a workspace-relative `output` for synchronous execution).

---

## Persistent execution

```bash
sphinxsim project project/config.json --root /workspace --json
sphinxsim preview project/config.json --with-particles --detach --root /workspace --json
sphinxsim run project/config.json --detach --root /workspace --json
sphinxsim job status reference.json --root /workspace --json
sphinxsim job wait reference.json --timeout 120 --root /workspace --json
sphinxsim job continue reference.json --root /workspace --json
sphinxsim job results reference.json --root /workspace --json
sphinxsim restore project/config.json --root /workspace --json
```

* `--json` / `--detach` select headless job publication for `run` and `preview` (incompatible GUI/job option combinations are rejected explicitly).
* Save the returned `data.reference` object (`{"job_id": "<UUID>", "request_sha256": "<SHA-256>"}`) as `reference.json`. All subsequent `job` commands require that complete reference.
* MCP `submit` requires the reviewed inventory from `project_inspect` and rejects modified inputs before execution. Pass a stable `submission_id` (`--submission-id UUID`) for idempotent retries; reusing an ID with different inputs or policy is rejected.
* `preview --with-particles --detach` retains one frozen native particle instance until its lease expires (`--lease-seconds`, default `600`). `job continue` continues that retained instance idempotently once; expired leases require a fresh submission.
* Disconnecting or stopping an agent never cancels active calculations. Use `job cancel` to request cancellation via the live supervisor.

### External Scheduler Execution (`--request`)

An external scheduler can run an already-frozen execution request directly:

```bash
sphinxsim run --request request.json --output /execution --json
sphinxsim preview --request particle-request.json --output /execution --json
```

The working directory must contain `project/` matching the frozen inventory (`execution` schema in `sphinxsim/runtime/schemas/contracts-v1.json`). Trusted Python hosts can also call `sphinxsim.cli.main(argv, publish_json=callback)` for atomic custom envelope publication before manifests/statuses become visible.

---

## Native desktop

```bash
sphinxsim desktop serve project/config.json --root /workspace \
  --reference-file /workspace/.native-desktop.json --locale en --theme dark
```

* Starts the native Qt editor and simulation controls on an ephemeral loopback port; opening the window does not submit a computation.
* The owner-only `--reference-file` holds a short-lived authenticated connection token—treat it as a credential.
* CLI `sphinxsim desktop status request.json --desktop-reference ... --json` reads current state (`{}` is sufficient). Mutating commands (`apply`, `save`, `preview`, `particles`, `continue`, `cancel`, `result`, `edit`, `screenshot`, `stop`) must specify the observed `instance_id`, `version`, and `automation_id` (plus `expected_hash` for `apply`/`save`, and `submission_id` UUID for `preview`/`particles`).
* Human edits invalidate stale versions and preserve unsaved drafts on conflict. `desktop stop` fences only the named automation scope without canceling solver jobs or blocking human edits.

---

## Results and limits

Published manifests, buffers, and original VTP files are hash-verified before exposure. Only complete VTP snapshots are decoded, and incomplete runs remain inspectable with explicit partial status markers.

* `results_inspect` returns bounded summaries and verified resource references (`sphinxsim://jobs/{job_id}/artifacts/{name}`) rather than dumping entire particle arrays into model context.
* `results_summary` and `results_render` also support `renderer: "cycles"` (isolated `blender --background` subprocess) and `save_bundle` (portable `scene.json` + `.bin` Cycles bundle).
* Quality reports check finite values, time coverage, particle counts, domain bounds, and static solid penetration, explicitly stating tolerances and `not_evaluated` checks. Source routing, schema admission, successful execution, and physical accuracy remain distinct claims.

---

## Tests

```bash
# Linux and macOS
python -m pip install -e '.[dev,cad,mcp,results,visualization]'
pytest tests/ -v
ctest --test-dir build-integrated --output-on-failure -L simulation_class
```

Linux CI runs real OCCT, stdio MCP, native particle/continue/lease, J2 material-builder, and Xvfb Qt/VTK/PNG rendering tests (`SPHINXSIM_REQUIRE_NATIVE_TESTS=1`, `SPHINXSIM_DESKTOP_TESTS=1`). Windows, macOS, and Linux SYCL CI run the non-Xvfb test suites with `SPHINXSIM_LLM_PROVIDER=mock`. See [LLM Providers & Testing](llm-testing.md) for the complete test matrix.
