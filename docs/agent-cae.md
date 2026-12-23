# AgentCAE Workflows & Calibration

AgentCAE is SPHinXsim's durable orchestration layer for iterative simulation studies. Built on LangGraph, SQLite checkpoints, Pydantic contracts, and the native MCP service, it plans bounded workflows, pauses for human approval before running C++ solvers (by default), executes candidates in isolated directories, extracts verified metrics, and writes an auditable report.

---

## Supported Workflow Families

`sphinxsim.agent.workflows.WorkflowRegistry` ships four registered workflow families:

| Family (`--workflow-kind`) | Purpose | Search Policies | Typical Target |
| --- | --- | --- | --- |
| `calibration` | Match a target simulation metric within an explicit tolerance | `monotonic_bracket`, `coordinate_search`, `nelder_mead`, `grid_sweep` | `runout_extension = 0.20 ± 0.005 m` |
| `optimization` | Minimize, maximize, or target a scalar metric over 1–N bounded parameters | `coordinate_search`, `nelder_mead`, `monotonic_bracket` | Minimize peak deflection or maximize mixing |
| `sweep` | Deterministic Cartesian grid evaluation across 1–N parameters | `grid_sweep` | Parameter study ranked by `objective_loss` |
| `rl` | Closed-loop Gymnasium feedback policy training, evaluation & bundle export | Chunked `cem`, `numpy_ppo`, `sb3_ppo`, `sb3_sac` | Maximize episode return (see [Gymnasium RL](agent-rl.md)) |

When `--workflow-kind auto` (default) is used, AgentCAE detects the family from your prompt or `--spec-file`.

---

## Architecture & Execution Lifecycle

```text
  prompt / --spec-file
          │
          ▼
   [draft_plan] ──► CalibrationWorkflowDefinition / RLWorkflowDefinition (Pydantic)
          │
          ▼
   [approval gate] ──► pauses in SQLite until `agent approve` (unless --no-approval)
          │
          ▼
   [prepare_case] ──► baseline from template_id, baseline_config_path, or LLM generate
          │
          ▼
  [visual_preflight] ──► multimodal PNG preview review (accept / max 1 revise / reject)
          │
          ▼
    ┌──► [decide] ──► BoundedSearchPolicy proposes next candidate(s)
    │       │
    │       ▼
    │    [execute] ──► isolated project + MCP submit/wait + deterministic extractor
    │       │
    │    (failure?) ──► [replan]: retry_candidate | revise_parameter_bounds | stop
    └───────┘
          │
          ▼
     [report] ──► persisted JSON report + `agent promote` winning config or policy
```

### Key Guardrails

* **Zero code execution**: Planners emit data-only JSON matching strict Pydantic schemas (`extra="forbid"`). Python expressions, imports, and shell commands are rejected.
* **Shared physics admission**: Baseline cases, parameter patches, and promoted configs all pass `sphinxsim.runtime.physics` admission checks before reaching the solver.
* **SQLite durability**: Checkpoints (`checkpoints.sqlite`) and execution events (`execution/events.sqlite`) let you inspect, cancel, resume, or attach a live preview from separate terminal processes without repeating finished C++ runs.
* **One active worker per workspace**: `RunManager` verifies process identity before stopping a worker and marks orphaned workers as interrupted for explicit `agent resume`.

---

## Durable CLI Lifecycle

Select an LLM provider (use `mock` for deterministic local testing, or configure `ollama`, `openai`, `nvidia_nim` as described in [AI Ecosystem Overview](ai-overview.md)):

```bash
export SPHINXSIM_LLM_PROVIDER=mock
```

### Start, Approve, Monitor, Report & Promote

```bash
# 1. Draft and checkpoint a workflow plan (pauses awaiting approval)
sphinxsim agent --workspace .build-temp/agent start \
  "Calibrate a 2D column-collapse runout extension to 0.2 m." \
  --workflow-id column_020 --json

# 2. Inspect the drafted plan and status
sphinxsim agent --workspace .build-temp/agent status column_020 --json

# 3. Approve execution (add --background to return immediately)
sphinxsim agent --workspace .build-temp/agent approve column_020 --json

# 4. Monitor live events, worker execution, or result frames
sphinxsim agent --workspace .build-temp/agent events column_020
sphinxsim agent --workspace .build-temp/agent execution column_020
sphinxsim agent --workspace .build-temp/agent results column_020

# 5. Build the final auditable report and promote the best config (writes .bak backup)
sphinxsim agent --workspace .build-temp/agent report column_020 --json
sphinxsim agent --workspace .build-temp/agent promote column_020 case.json --candidate best --json
```

Other lifecycle commands:

* `sphinxsim agent resume WORKFLOW_ID [--background] [--json]` — resume an interrupted or non-approval checkpoint.
* `sphinxsim agent cancel WORKFLOW_ID [--json]` — request cooperative cancellation of an active worker.
* `sphinxsim agent promote WORKFLOW_ID DEST --candidate N --dry-run` — inspect or promote a specific 1-based iteration/chunk instead of `best`.

### `agent start` Options

| Flag | Purpose |
| --- | --- |
| `--workflow-id ID` | Explicit workflow identifier (auto-generated if omitted). |
| `--workflow-kind / --kind {auto,calibration,optimization,sweep,rl}` | Select workflow family explicitly or auto-detect. |
| `--spec-file / --spec FILE` | Load an explicit `CalibrationWorkflowDefinition` or `RLWorkflowDefinition` JSON file. |
| `--analysis-plan FILE` | Attach an explicit builtin, declarative VTP, or `.dat` time-series `AnalysisPlan` JSON. |
| `--preview-provider {mock,ollama,openai,nvidia_nim}` | Override the multimodal reviewer for visual preflight (defaults to `SPHINXSIM_LLM_PROVIDER`). |
| `--timeout SEC` | Per-command execution timeout (default: `300.0`). |
| `--no-approval` | Skip the approval interrupt and begin execution immediately. |
| `--json` | Emit structured JSON output. |

---

## Defining Generalized Workflows (`--spec-file`)

Instead of relying solely on natural-language planning, you can supply a validated `CalibrationWorkflowDefinition` JSON file using either a verified `template_id`, an existing `baseline_config_path`, or a `generation_description`:

```json
{
  "workflow_kind": "optimization",
  "template_id": "2d/column_collapse",
  "case_name": "column_collapse_opt",
  "body_name": "GranularBody",
  "calibration": {
    "calibration_id": "friction_opt",
    "parameters": [
      {
        "name": "friction_angle_deg",
        "tool_name": "apply_parameter_patch",
        "input_field": "value",
        "lower_bound": 10.0,
        "upper_bound": 35.0,
        "unit": "deg",
        "grid_points": 5,
        "patch_target": {
          "path": "continuum_bodies",
          "match": {"name": "GranularBody"},
          "field_path": "material.friction_angle",
          "scale": 0.017453292519943295,
          "offset": 0.0
        }
      }
    ],
    "objective": {
      "tool_name": "analyze_result",
      "metric_name": "runout_extension",
      "goal": "target",
      "target_value": 0.2,
      "tolerance": 0.005,
      "unit": "m"
    },
    "search_policy": "coordinate_search",
    "maximum_iterations": 8
  },
  "analysis": {
    "metric": "runout",
    "body_name": "GranularBody",
    "time_selection": "final",
    "direction_vector": [1.0, 0.0],
    "initial_front_source": "geometry",
    "front_method": "maximum",
    "unit": "m"
  }
}
```

### `ParameterPatchTarget` Mapping

`apply_parameter_patch` (and MCP `apply_parameter_patches`) supports deterministic scalar and vector updates across any `SimulationConfig` field:

* `path`: Top-level or dot-separated path (e.g., `"continuum_bodies"` or `"solver_parameters.end_time"`).
* `match` + `field_path`: Select a list item by key/value (e.g., `{"name": "GranularBody"}`) and mutate a nested field inside it.
* `index`: Optional 0-based vector component index (e.g., modifying `velocity[0]`).
* `scale` & `offset`: Linear unit conversion applied as `storage_value = offset + scale * raw_value` (e.g., degrees to radians).

---

## Safe Result Extractors

AgentCAE supports three declarative analysis modes (`AnalysisPlan`):

1. **Built-in runout (`builtin`)**: Computes `initial_front`, `final_front`, and `runout_extension` (`final_front - initial_front`) by streaming ASCII VTP `Position` arrays and resolving inline or named `bounding_box` primitives.
2. **Declarative VTP Position (`declarative` / `DeclarativeExtractorSpec`)**: Extracts `minimum` or `maximum` over `Position` components (`0`, `1`, `2`) on a validated body from final ASCII VTP output.
3. **Time-Series `.dat` (`time_series` / `TimeSeriesExtractorSpec`)**: Extracts `initial`, `final`, `minimum`, `maximum`, `mean`, `abs_maximum`, or `l2` over a named header or 1-based column index of solver observer/energy `.dat` files matching `file_pattern`.

Every declarative extractor is persisted with a SHA-256 `fingerprint` so it can be recompiled and reused deterministically in later processes:

```bash
# Plan a declarative extractor from natural language + case schema
sphinxsim agent --workspace .build-temp/agent extractor plan \
  "Measure the final deposit height." \
  --config case.json \
  --response-file extractor-response.json --json

# List persisted extractors and run one against saved outputs
sphinxsim agent --workspace .build-temp/agent extractor list --json
sphinxsim agent --workspace .build-temp/agent extractor analyze \
  deposit_height case.json path/to/run-directory --json
```

*(When using a cloud LLM provider, `extractor plan` sends only the request text, body names, spatial dimension, allowed reductions, and output schema.)*

---

## Visual Preflight, Replanning & Live Preview

### Multimodal Visual Preflight

Before starting the first expensive solver iteration, AgentCAE renders an off-screen particle preview (`--with-particles`) and passes the PNG + validated config to `PreviewReviewer`:

* `accept`: Proceed to candidate execution.
* `revise`: Trigger at most **one** validated configuration regeneration pass before re-checking.
* `reject`: Halt early before wasting compute on defective geometry/particle setups.

For `ollama`, configure a vision-capable model when using visual preflight with real inference.

### Bounded Failure Replanning

If a candidate fails during preparation, execution, or analysis, `StructuredReplanner` returns one of three allow-listed `ReplanAction` values:

* `retry_candidate` — retry transient failures.
* `revise_parameter_bounds` — adjust `[lower_bound, upper_bound]` without altering the objective metric, target, tolerance, or units.
* `stop` — terminate cleanly with failure diagnostics.

### Live Desktop & Shell Observation

When `agent approve` or `agent resume` runs inside [AI Workbench](workbench.md) or via `agent attach <id>` + `agent preview` in `sphinxsim shell`:

* A single persistent PyVistaQt viewport follows new candidate runs automatically while keeping your camera framing intact.
* The **Agent results** menu switches between the live run, best candidate, and individual completed candidates.
* Closing the preview window never cancels the durable background worker; diagnostics are written to `execution/<workflow-id>/preview.log`.

---

## Workspace Persistence Layout

```text
workspace/
  checkpoints.sqlite                    # LangGraph state checkpoints
  runtime/<workflow-id>.json            # Live runtime status snapshot
  execution/events.sqlite               # Structured workflow event log
  execution/<workflow-id>/worker.json   # Active/last worker supervision record
  execution/<workflow-id>/preview.log   # Detached preview diagnostics
  execution/<workflow-id>/attempts/<attempt-id>/
    attempt.json, stdout.log, stderr.log
  store/workflows/<workflow-id>/workflow.json
  store/workflows/<workflow-id>/cases/
  store/<task-id>/                      # runs/run_001/job-reference.json -> <mcp_root>/.sphinxsim/jobs/<job-id>/
  extractors.json                       # Persisted declarative extractors + fingerprints
  reports/<workflow-id>.json            # Final auditable report
```

Do not edit or delete files inside an active Agent workspace manually. Use separate `--workspace` directories for concurrent independent workflows.

---

## Upstream Configuration Locations

AgentCAE, Workbench, CLI, and MCP enforce `sphinxsim.runtime.physics` admission checks. Use the current schema paths when authoring or patching configs:

* Surface handling: `fluid_bodies[].surface_type`
* Container inner box: `polygons[].inner_box` (inline bounds or named `bounding_box` primitive)
* Solid refinement: `particle_generation.bodies[].solid_body.refinement_to_global` (the legacy `adaptation_ratios` field is rejected as inactive)
* Relaxation level-set reference: `particle_generation.bodies[].relaxation.level_set.shape`

For test suites and acceptance commands, see [LLM Providers & Testing](llm-testing.md#agentcae-rl-workbench-acceptance-tests).
