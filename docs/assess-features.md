# Assess Features

Use this page to answer: Can the simulator do this?

## 1. Define the target problem clearly

Write down:

- Physics domain: free-surface fluid, multi-phase flow, thermal, solid/continuum, or coupled cases.
- Geometry needs: primitive shapes, polygonal domains, imported STL/DAT assets.
- Boundary and loading needs: inflow/outflow, pressure, moving walls, gravity, constraints.
- Outputs you need: particle trajectories, scalar fields, screenshots, animations, or custom metrics.
- Compute expectations: 2D/3D scale, run-time budget, and iteration speed.

## 2. Compare requirements with current capabilities

Use these references:

- [AI Ecosystem Overview](ai-overview.md)
- [CLI & Shell Reference](cli-usage.md)
- [Visualization & Cycles](visualization.md)
- [MCP Server & Tool Reference](mcp.md)
- [Theoretical Background](theoretical-background.md)

## 3. Run a small proof-of-feasibility case

Start from a nearby template and adapt one variable at a time:

```bash
sphinxsim templates
sphinxsim init 2d/column_collapse feasibility.json
sphinxsim validate feasibility.json
sphinxsim preview feasibility.json --with-particles
sphinxsim run feasibility.json --output-dir runs/feasibility
```

Then evaluate:

- Physical behavior: does it represent the right regime and trends?
- Numerical stability: does it run without non-physical divergence?
- Output fitness: are required observables and plots available?
- Workflow fitness: can your team automate this through CLI/Workbench/agent flows?

## 4. Decide your path

- If the result is already good enough, continue with [Use As Is](use-as-is.md).
- If there are capability gaps, continue with [Extend or Contribute](extend-or-contribute.md).
