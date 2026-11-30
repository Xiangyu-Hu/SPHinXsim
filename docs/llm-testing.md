# LLM Providers & Testing

SPHinXsim separates deterministic mock/offline testing from live LLM integration testing so CI remains 100% reproducible while local developers can target Ollama, OpenAI, or NVIDIA NIM.

---

## Provider Setup

All AI entry points (`generate`, `update`, `explore`, `ask`, `shell`, `workbench`, `agent`) resolve settings through `sphinxsim.llm.get_llm_settings()`.

### Supported Providers

| `SPHINXSIM_LLM_PROVIDER` | Aliases | Default Model | Default Base URL | API Key Env |
| --- | --- | --- | --- | --- |
| `mock` *(default)* | — | *(deterministic local)* | — | — |
| `ollama` | `local` | `qwen2.5:3b` | `http://localhost:11434` | *(none)* |
| `openai` | — | `gpt-4.1-mini` | *(OpenAI default)* | `SPHINXSIM_LLM_API_KEY` or `OPENAI_API_KEY` |
| `nvidia_nim` | `nvidia`, `nim` | `z-ai/glm-5.2` | `https://integrate.api.nvidia.com/v1` | `SPHINXSIM_LLM_API_KEY`, `NVIDIA_NIM_API_KEY`, or `NVIDIA_API_KEY` |

Shared overrides take precedence over provider-specific aliases:

* `SPHINXSIM_LLM_MODEL` (falls back to `OLLAMA_MODEL`, `OPENAI_MODEL`, `NVIDIA_NIM_MODEL`)
* `SPHINXSIM_LLM_BASE_URL` (falls back to `OLLAMA_BASE_URL`, `OPENAI_BASE_URL`, `NVIDIA_NIM_BASE_URL`)
* `SPHINXSIM_LLM_FALLBACK_MODELS` (comma-separated, for `nvidia_nim`; falls back to `NVIDIA_NIM_FALLBACK_MODELS`)
* `SPHINXSIM_LLM_TIMEOUT` (seconds, default `180`; falls back to `OLLAMA_TIMEOUT` for `ollama`)

### Quick Local Environment Scripts

The repository root provides sourceable setup scripts that configure `PYTHONPATH`, fallback `sphinxsim` launcher, `VCPKG_ROOT`, and LLM variables:

```bash
source setup-local-env-mock.sh        # Deterministic mock backend
source setup-local-env.sh             # Local Ollama (qwen2.5:3b at localhost:11434)
source setup-local-env-oneapi.sh      # OpenAI (gpt-4.1-mini; reads ~/.config/sphinxsim/openai_api_key)
source setup-local-env-nvidia-nim.sh  # NVIDIA NIM (z-ai/glm-5.2; reads ~/.config/sphinxsim/nvidia_nim_api_key)
```

For Ollama, start the server and pull a model first:

```bash
ollama serve
ollama pull qwen2.5:3b
```

*(Note: when running AgentCAE multimodal visual preflight with `ollama`, select a vision-capable model.)*

---

## LLM Test Matrix

| Test File | Scope | Local | CI |
| --- | --- | --- | --- |
| `tests/test_cli_templates_results.py` | `templates`, `init`, `results`, `preview --watch` | Deterministic (`mock`) | Deterministic (`mock`) |
| `tests/test_shell_agent.py` | Multi-turn `ask`, CLI/shell parity, detached jobs, `agent promote` | Deterministic (`mock` + scripted) | Deterministic (`mock`) |
| `tests/test_shell_agent_hardening.py` | `--dry-run` enforcement, broken-JSON `config_read` repair, `restore`, `job_wait`, `search_docs`, schema-repair retries, multimodal fallback | Deterministic (`mock` + adversarial) | Deterministic (`mock`) |
| `tests/test_llm.py`, `tests/test_llm_settings.py` | Schema context, config generation/update, env resolution | Mocked | Mocked |
| `tests/test_ollama_llm.py`, `tests/test_openai_llm.py`, `tests/test_nvidia_nim_llm.py` | Provider adapter unit tests | Mocked | Mocked |
| `tests/test_ollama_llm_integration.py` | Live Ollama inference | Runs when Ollama is reachable | Skipped |
| `examples/test_nlp_to_simulation.py` | End-to-end NLP-to-simulation example | Mocked + live Ollama when available | Mocked only |

### Running LLM Tests

```bash
# Deterministic LLM & agentic CLI suite (no external service needed)
SPHINXSIM_LLM_PROVIDER=mock python -m pytest \
  tests/test_llm.py tests/test_llm_settings.py \
  tests/test_ollama_llm.py tests/test_openai_llm.py tests/test_nvidia_nim_llm.py \
  tests/test_shell_agent.py tests/test_shell_agent_hardening.py -v

# Live Ollama integration test (requires local Ollama server)
python -m pytest tests/test_ollama_llm_integration.py -v

# End-to-end NLP example
python -m pytest examples/test_nlp_to_simulation.py -v
```

---

## AgentCAE, RL & Workbench Acceptance Tests

### Configuration, Extractor & Agent Lifecycle (Deterministic)

```bash
export SPHINXSIM_LLM_PROVIDER=mock

python -m pytest -q \
  tests/runtime/test_configuration.py \
  tests/runtime/test_agent_tools.py \
  tests/test_runout_analyzer.py \
  tests/test_extractor_planner.py \
  tests/test_local_knowledge.py \
  tests/test_planner_context.py \
  tests/test_mcp_tool_conversation.py \
  tests/test_mock_vertical_workflow.py \
  tests/test_deterministic_calibration_workflow.py \
  tests/test_agent_cae_product_acceptance.py \
  tests/test_agent_cli.py \
  tests/test_generalized_workflow.py \
  tests/test_generalized_workflows_and_rl.py \
  tests/test_rl_specs_and_env.py \
  tests/test_rl_trainers.py \
  tests/test_shell_and_mcp_rl.py \
  tests/test_agent_rl_cli.py
```

### Real C++ Solver Acceptance Tests

When the compiled 2D native extension (`_sphinxsys_core_2d`) is available:

```bash
# Real calibration convergence check (2D column-collapse runout_extension = 0.20 ± 0.005 m)
SPHINXSIM_LLM_PROVIDER=mock SPHINXSIM_RUN_REAL_CALIBRATION=1 \
  python -m pytest tests/test_real_calibration_workflow.py -q -k mock_llm

# Real 2D RL training & rollout check
SPHINXSIM_RUN_REAL_RL=1 python -m pytest tests/test_real_rl_workflow.py -v
```

### Desktop, Workbench & Rendering Tests

```bash
# Headless Workbench & Chat tests
SPHINXSIM_LLM_PROVIDER=mock python -m pytest \
  tests/test_workbench.py tests/test_chainlit_chatbot.py tests/test_agent_preview.py \
  -q -m "not integration"

# Real Qt/VTK/WebEngine desktop checks (use xvfb-run on headless Linux)
SPHINXSIM_LLM_PROVIDER=mock SPHINXSIM_DESKTOP_TESTS=1 SPHINXSIM_RUN_WORKBENCH_DESKTOP=1 \
  python -m pytest tests/test_workbench.py -q -k real_workbench_desktop
```
