# AI Ecosystem Overview

SPHinXsim integrates LLMs, structured tool calling, visual inspection, and deterministic optimization/control without giving models unconstrained shell or solver access. Every AI workflow operates over the same Pydantic `SimulationConfig` schemas, `sphinxsim.runtime.physics` admission checks, and `sphinxsim.operations.TOOLS` registry.

---

## Choosing an AI Workflow

| Layer | Entry Point | Best For | Execution Model |
| --- | --- | --- | --- |
| **Single-step authoring** | `sphinxsim generate`, `update`, `explore` | Quick initial drafts, one-shot config edits, schema Q&A | Synchronous single LLM call + schema validation |
| **Agentic CLI & shell** | `sphinxsim ask` (or `/ask` in `shell`) | Multi-step config repair, template init, job submission, result summaries | Bounded in-process tool loop (`max_steps=8`) with `--dry-run`, `.bak` backups, and image attachments |
| **Desktop AI Workbench** | `sphinxsim workbench` | Interactive visual editing + chat proposals + live PyVista/Agent monitoring | PySide6 + PyVistaQt + Chainlit Chat with revision-bound `config_propose` diffs |
| **External Agents (MCP)** | `sphinxsim mcp --root DIR` (+ `desktop serve`) | Integrating Claude, Cursor, Codex, or custom agents | Official stdio MCP server exposing 31 schema-validated tools & verified artifact resources |
| **Durable AgentCAE & RL** | `sphinxsim agent`, `sphinxsim rl` | Autonomous parameter calibration, optimization, grid sweeps, and closed-loop RL control | LangGraph + SQLite checkpoints, approval gates, visual preflight, declarative extractors, and bounded replanning |

---

## Shared Safety & Determinism Boundaries

Across all five layers, SPHinXsim separates **probabilistic reasoning** from **deterministic execution**:

1. **JSON-first truth**: Validation, preview, and execution never silently rewrite your source `config.json`. Mutating patches (`config_patch`, `agent promote`) write an atomic `<config.json>.bak` backup so `sphinxsim restore` / `undo` can roll back cleanly.
2. **Admission & schema enforcement**: `SimulationConfig`, `UpdatePatch`, `CalibrationWorkflowDefinition`, `RLWorkflowDefinition`, `GymEnvSpec`, and `DeclarativeExtractorSpec` / `TimeSeriesExtractorSpec` all enforce strict Pydantic validation (`extra="forbid"` where applicable). No arbitrary Python expressions or shell commands are accepted.
3. **Explicit job references & frozen projects**: Long-running C++ computations run on frozen project inventories identified by `{ "job_id", "request_sha256" }`. Disconnecting from MCP or closing the desktop does not cancel running solver jobs.
4. **Bounded observation context**: Large VTP and STL assets stay on disk; tools return compact summaries, verified hashes, or `sphinxsim://jobs/{job_id}/artifacts/{name}` resource URIs (1 MiB cap per read).

---

## Agentic CLI & Shell (`sphinxsim ask`)

`sphinxsim ask` (implemented in `sphinxsim.llm.mcp_tools`) runs a multi-step `MCPToolConversation` loop over `InProcessOperationsClient`, exposing the same schemas and guards as the MCP server:

```bash
# Multi-step edit + validation with automatic .bak backup
sphinxsim ask "Initialize 2d/column_collapse into case.json, set end_time to 0.2 s, and validate"

# Code-enforced read-only preview (blocks mutating tools, forces dry_run=True on config_patch/restore)
sphinxsim ask --dry-run "Preview increasing particle_spacing to 0.05" -c case.json

# Explicit deterministic tool invocation (works even with SPHINXSIM_LLM_PROVIDER=mock)
sphinxsim ask "/mcp templates {}" --json
```

Built-in reliability behaviors:

* **Broken-JSON recovery**: Pass `-c broken.json` even when the file has syntax or schema errors; `config_read` returns the raw text and diagnostics so the agent can repair it with `config_patch`.
* **Automatic schema-repair retries**: Malformed or schema-invalid tool calls are automatically retried (`max_retries_per_step=2`) with JSON Schema feedback.
* **Multimodal image forwarding**: Inline base64 blobs are stripped from text observations to protect context size, while rendered PNGs from `results_render` or `results_summary` are attached as `ChatAttachment` images for vision-capable models (gracefully falling back to text-only on `mock` or text-only models).
* **Offline documentation search**: The `search_docs` tool indexes SPHinXsim tutorials, CLI/MCP docs, tool contracts, and template metadata so the agent can look up exact field names locally.

---

## LLM Provider Configuration

All AI workflows (`generate`, `update`, `explore`, `ask`, `workbench`, and `agent`) share `sphinxsim.llm.get_llm_settings()`.

### Canonical Environment Variables

| Variable | Description | Default |
| --- | --- | --- |
| `SPHINXSIM_LLM_PROVIDER` | `mock`, `ollama`, `openai`, or `nvidia_nim` (aliases: `local`→`ollama`, `nvidia`/`nim`→`nvidia_nim`) | `mock` |
| `SPHINXSIM_LLM_MODEL` | Model identifier for the selected provider | `qwen2.5:3b` (`ollama`), `gpt-4.1-mini` (`openai`), `z-ai/glm-5.2` (`nvidia_nim`) |
| `SPHINXSIM_LLM_BASE_URL` | OpenAI-compatible or Ollama endpoint URL | `http://localhost:11434` (`ollama`), `https://integrate.api.nvidia.com/v1` (`nvidia_nim`) |
| `SPHINXSIM_LLM_API_KEY` | API key for `openai` or `nvidia_nim` | *(none)* |
| `SPHINXSIM_LLM_FALLBACK_MODELS` | Comma-separated fallback models (`nvidia_nim`) | *(empty)* |
| `SPHINXSIM_LLM_TIMEOUT` | Request timeout in seconds | `180` |

Provider-specific legacy aliases (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL`, `NVIDIA_NIM_API_KEY`, `NVIDIA_API_KEY`, `NVIDIA_NIM_MODEL`, `NVIDIA_NIM_BASE_URL`, `NVIDIA_NIM_FALLBACK_MODELS`) are also supported as fallbacks.

### Repository Environment Scripts

For convenience, the repository root includes ready-to-source shell scripts:

* `setup-local-env-mock.sh` (`SPHINXSIM_LLM_PROVIDER=mock`)
* `setup-local-env.sh` (`SPHINXSIM_LLM_PROVIDER=ollama`, `qwen2.5:3b`)
* `setup-local-env-oneapi.sh` (`SPHINXSIM_LLM_PROVIDER=openai`, `gpt-4.1-mini`)
* `setup-local-env-nvidia-nim.sh` (`SPHINXSIM_LLM_PROVIDER=nvidia_nim`, `z-ai/glm-5.2` + fallbacks)

See [LLM Providers & Testing](llm-testing.md) for full provider examples and test commands.

---

## Next Steps

* **Interactive GUI + Chat**: [AI Workbench](workbench.md)
* **Calibration, Optimization & Sweeps**: [AgentCAE Workflows & Calibration](agent-cae.md)
* **Closed-Loop Feedback Control**: [Gymnasium RL Workflows](agent-rl.md)
* **External MCP Clients & Native Desktop**: [MCP Server & Tool Reference](mcp.md) and [Native Agent & Desktop Execution](agent-workflows.md)
