# SPHinXsim AI Workbench

The Desktop Workbench (`sphinxsim workbench`) brings together three synchronized views in one PySide6 window:

* **Left pane**: Interactive PyVistaQt 3D Preview & live VTP particle canvas.
* **Right sidebar (peer tabs)**: **JSON Editor** (searchable **Setting / Value** property tree + **LLM diff** review) and **Chat** (embedded Chainlit assistant with native MCP tool discovery).

Drag the vertical splitter to resize the sidebar; switching between **JSON Editor** and **Chat** preserves unsaved edits, selection state, and conversation history.

---

## Starting the Workbench

Install the `chatbot` and `visualization` extras (`PySide6` and `qtpy` come with base `sphinxsim`):

```bash
python -m pip install -e ".[chatbot,visualization]"
```

Launch with the `mock` provider (for UI checks) or any configured LLM provider ([AI Ecosystem Overview](ai-overview.md#llm-provider-configuration)):

```bash
export SPHINXSIM_LLM_PROVIDER=mock
sphinxsim workbench
```

By default, Workbench opens an isolated workspace copy of the 2D column-collapse demo so it never modifies repository fixtures. To open a specific configuration:

```bash
sphinxsim workbench path/to/case.json --workspace .build-temp/workbench-demo
```

!!! note "Automatic legacy migration on load"
    Existing workspace configs using `container_box.inner_lower_bound` and `inner_upper_bound` open with an updated `inner_box` draft marked unsaved in **JSON Editor**. Review and click **Save + Preview** (`Ctrl+S`) to persist. Cases containing both forms or an incomplete pair require an explicit edit.

---

## Interactive Viewport & Particle Styling

The left canvas reuses `ConfigVisualizer`, live VTP loading, and `AgentPreviewObserver` with PyVistaQt's native Qt VTK interactor (drag to rotate, middle-drag to pan, scroll wheel to zoom, `R` to reset camera).

Right-click a body's **Particles** legend entry (without dragging) to access:

* **Show particles** visibility toggle (persists across incoming solver frames).
* **Representation**: **Points** or **Sphere splats**.
* **Transparency**: **Opaque (0%)** or **5% transparent**.
* **Clip particles**: Per-body interactive clip planes.
* **Threshold view...**: Filter that body to an inclusive range of a numeric scalar field; this composes with clipping and can be removed with **Clear threshold**.
* **Color by** (when solver VTP frames are present): Color by scalar fields or vector magnitudes, and right-click the color bar for **Color preset** and **Rescale** options.

Right-click a particle in the viewport to show its point-data values, including
`OriginalID` when available and its position. This picks the stored particle
directly without interpolation. The **Visibility** context menu is
context-sensitive: shape entries are hidden while particle snapshots are
displayed, and return when the geometry preview is restored. In the persistent
Qt preview, right-click an empty area of the view to open the menu for bodies,
auxiliary shapes, and regions.

See [Visualization & Blender Cycles](visualization.md#particle-legend-context-menu) for complete menu details.

---

## JSON Editing & AI Proposals

### Manual Tree Editing

* **Filter, expand/collapse, and edit** typed fields directly in the **Setting / Value** tree.
* Right-click rows for **Copy value**, **Paste value**, **Add/Remove property**, **Add / Add as**, **Duplicate**, **Remove**, and **Move up / Move down** (see [JSON editor menus](visualization.md#json-editor-menus)). In the viewport, left-click annotations or 3D items to reveal them in **JSON Editor → Properties**, and right-click gravity, oriented-box, or observer annotations or their 3D glyphs to view their settings and jump to **Edit in JSON editor**.
* **Validate** checks the draft without saving; **Preview draft** visualizes valid unsaved edits; **Save + Preview** (`Ctrl+S`) saves cleanly (preserving JSON layout, numeric spelling, and line endings) and rebuilds the scene.
* **Initial particles** enables particle generation on the next preview.
* **Run saved case** / **Stop case run** runs an isolated C++ process on a snapshot of the saved JSON under `<workspace>/manual_runs/`.

### Chat & Revision-Bound Proposals

Workbench embeds a local Chainlit child process via Qt WebEngine (startup logs go to `<workspace>/chat.log`; click **Reconnect chat** if needed).

* **Native MCP discovery**: Chat discovers tools from `sphinxsim.operations.TOOLS` (configuration, CAD, job control, results inspection, RL inspection). Real LLM providers call them automatically; in any mode (including `mock`), you can invoke tools explicitly with `/mcp <tool> <JSON arguments>`, e.g. `/mcp capabilities {}`.
* **Revision-bound config proposals**: Ask in natural language or send `/config change end time to 0.08 seconds`. The `workbench` (`status`, `propose`, `observe`) and `config_propose` tools return a validated proposal bound to the current draft revision.
* **Review before applying**: When a proposal arrives, a dot marks the **JSON Editor** tab without stealing focus. Switch to **JSON Editor → LLM diff**, inspect the diff, click **Apply proposal to draft**, and click **Save + Preview**. Proposals cannot silently overwrite newer manual edits, and externally modified files must be reopened before saving.

---

## Running AgentCAE Workflows in Workbench

Send AgentCAE commands directly in the embedded **Chat** tab:

```text
agent start Calibrate a 2D column-collapse runout extension to 0.2 m.
agent approve
```

* Approving starts the durable AgentCAE worker in the background, and the left viewport streams candidate VTP outputs automatically without opening a separate window.
* Use the **Agent results** selector to switch between live, best, and completed candidates; **Displayed run config** is read-only so inspecting results never overwrites your JSON draft.
* All registered workflow families (`calibration`, `optimization`, `sweep`, `rl`) are supported, along with `agent status`, `agent report`, `agent cancel`, `agent attach <workflow-id>`, `agent preview`, and the desktop **Attach** control.
* Closing the Workbench window stops the embedded Chat server and any active manual run (after confirmation), while approved durable AgentCAE workers continue running until completion or `agent cancel`.

---

## Tests

```bash
# Headless Workbench & Chat unit/mock tests
SPHINXSIM_LLM_PROVIDER=mock python -m pytest tests/test_workbench.py tests/test_chainlit_chatbot.py tests/test_agent_preview.py -q -m "not integration"

# Real desktop window + WebEngine + native 3D preview + short C++ & Agent smoke test
SPHINXSIM_LLM_PROVIDER=mock SPHINXSIM_RUN_WORKBENCH_DESKTOP=1 python -m pytest tests/test_workbench.py -q -k real_workbench_desktop
```
