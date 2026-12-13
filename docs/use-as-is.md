# Use As Is

If your feasibility check is positive, build your project directly on the existing SPHinXsim workflow.

## Recommended path

1. Follow installation and environment setup in [Installation Overview](installation.md).
2. Use the `User Guide` section as your primary workflow map:
   - [CLI & Shell Reference](cli-usage.md)
   - [Visualization & Cycles](visualization.md)
   - [AI Ecosystem Overview](ai-overview.md)
   - [AI Workbench](workbench.md)
   - [AgentCAE Workflows & Calibration](agent-cae.md)
   - [Gymnasium RL Workflows](agent-rl.md)
   - [MCP Server & Tool Reference](mcp.md)
   - [JSON Tutorial Overview](learning/index.md)
3. Keep your simulation JSON under version control and validate before each run:

```bash
sphinxsim validate path/to/config.json
```

## Good practices for production projects

- Start from validated templates, then modify incrementally.
- Separate baseline configurations from experiment variants.
- Save reproducible run metadata together with outputs.
- Prefer small controlled changes over large one-shot edits.

When your project needs features that are not yet available, move to [Extend or Contribute](extend-or-contribute.md).
