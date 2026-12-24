"""Command-line interface for SPHinXsys.

Usage examples
--------------
Generate a config from a natural-language description::

    sphinxsim generate "water flowing through a pipe at 2 m/s"

Validate an existing JSON config file::

    sphinxsim validate path/to/config.json

Run a simulation from a JSON config file::

    sphinxsim run path/to/config.json
"""

from __future__ import annotations

import argparse
import copy
import glob
import io
import json
import os
import queue
import shlex
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path
from threading import Thread
from typing import Any, Tuple

if os.name == "posix":
    import termios

try:
    import readline
except ImportError:
    readline = None

# Set up sys.path FIRST, before any sphinxsim imports
def _find_project_root(start=None):
    start = start or str(Path(__file__).resolve().parent)
    current = start
    while current != os.path.dirname(current):  # Not at root
        if os.path.exists(os.path.join(current, "pyproject.toml")) and os.path.isfile(os.path.join(current, "sphinxsim", "cli.py")):
            return current
        current = os.path.dirname(current)
    return os.getcwd()

PROJECT_ROOT = _find_project_root()
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "build-integrated"))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "sphinxsim", "bindings", "native"))

from pydantic import ValidationError

from sphinxsim.bindings.loader import load_sphinxsys_core_nd
from sphinxsim.config.schemas import PhysicalCorrectionWarning, SimulationConfig
from sphinxsim.config.update_patch import UpdatePatch, apply_update_patch
from sphinxsim.json_editor import (
    _apply_payload_diff,
    _config_spatial_dim,
    _new_json_editor_list_item,
)
from sphinxsim.llm import get_llm
from sphinxsim.llm.common import LLMRepairWarning, dump_simulation_config_json
from sphinxsim.visualization.preview_runtime import (
    _ShellPreviewRuntime,
    _remove_temporary_file,
    _write_validated_config,
)

# Convert PROJECT_ROOT to Path after imports
PROJECT_ROOT = Path(PROJECT_ROOT)

__version__ = "0.1.0"  # Keep in sync with sphinxsim/__init__.py

# ---------------------------------------------------------------------------
# Shared helper
# ---------------------------------------------------------------------------


def _load_config(path: Path) -> Tuple[SimulationConfig | None, int]:
    """Load and validate a SimulationConfig from *path*.

    Returns ``(config, 0)`` on success or ``(None, 1)`` after printing an
    error message to stderr.
    """
    try:
        path = path.expanduser()
    except (OSError, RuntimeError) as exc:
        print(f"Invalid config file path {path}: {exc}", file=sys.stderr)
        return None, 1

    # Prefer user-provided relative paths from the current working directory.
    # Fall back to .build-temp only when the file exists there.
    if not path.is_absolute():
        cwd_path = Path.cwd() / path
        build_temp_path = PROJECT_ROOT / ".build-temp" / path
        try:
            use_build_temp = not cwd_path.exists() and build_temp_path.exists()
        except OSError:
            use_build_temp = False
        path = build_temp_path if use_build_temp else cwd_path

    try:
        exists = path.exists()
        is_dir = exists and path.is_dir()
    except OSError as exc:
        print(f"Invalid or inaccessible path {path}: {exc}", file=sys.stderr)
        return None, 1

    if not exists:
        print(f"File not found: {path}", file=sys.stderr)
        return None, 1
    if is_dir:
        print(f"Path is a directory, expected a JSON config file: {path}", file=sys.stderr)
        try:
            candidates = sorted(p.name for p in path.glob("*.json") if p.is_file())
        except OSError:
            candidates = []
        if candidates:
            shown = ", ".join(candidates[:5])
            more = f" (+{len(candidates) - 5} more)" if len(candidates) > 5 else ""
            print(f"Available JSON files in {path}: {shown}{more}", file=sys.stderr)
        return None, 1

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        from sphinxsim.runtime.physics import check_config
        normalized, _ = check_config(data)
        return SimulationConfig(**normalized), 0
    except UnicodeDecodeError as exc:
        print(f"Cannot decode config file {path} as UTF-8: {exc}", file=sys.stderr)
        return None, 1
    except OSError as exc:
        print(f"Cannot read config file {path}: {exc}", file=sys.stderr)
        return None, 1
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON: {exc}", file=sys.stderr)
        return None, 1
    except (ValidationError, ValueError, KeyError, TypeError) as exc:
        print(f"Config validation failed:\n{exc}", file=sys.stderr)
        return None, 1
    except Exception as exc:
        print(f"Unexpected error loading config {path}: {exc}", file=sys.stderr)
        return None, 1


def _read_shell_input(prompt: str, preview_runtime: _ShellPreviewRuntime) -> str:
    """Read shell input while servicing Qt events for a persistent preview."""
    if preview_runtime._shell_exit_requested:
        raise EOFError
    if (
        preview_runtime.plotter is None
        or not preview_runtime._using_background_plotter
    ):
        return input(prompt)

    result: queue.Queue[tuple[str | None, Exception | None]] = queue.Queue(maxsize=1)

    def read_input() -> None:
        try:
            result.put((input(prompt), None))
        except Exception as exc:
            result.put((None, exc))

    terminal_fd = None
    terminal_settings = None
    if os.name == "posix" and sys.stdin.isatty() and hasattr(sys.stdin, "fileno"):
        try:
            fd = sys.stdin.fileno()
        except io.UnsupportedOperation:
            fd = None
        if fd is not None and os.isatty(fd):
            terminal_fd = fd
            terminal_settings = termios.tcgetattr(fd)

    reader = Thread(target=read_input, daemon=True)
    reader.start()
    try:
        while True:
            if preview_runtime._shell_exit_requested:
                raise EOFError
            try:
                line, error = result.get(timeout=0.01)
            except queue.Empty:
                preview_runtime.pump_ui_events()
                continue
            if error is not None:
                raise error
            if line is None:
                raise RuntimeError("Shell input returned no command.")
            return line
    finally:
        if reader.is_alive() and terminal_fd is not None and terminal_settings is not None:
            # A blocked readline thread cannot restore the terminal when the GUI exits.
            termios.tcsetattr(terminal_fd, termios.TCSANOW, terminal_settings)


def _short_repr(value: Any, max_len: int = 80) -> str:
    text = repr(value)
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def _collect_change_lines(before: Any, after: Any, path: str = "") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        lines: list[str] = []
        keys = sorted(set(before.keys()) | set(after.keys()))
        for key in keys:
            key_path = f"{path}.{key}" if path else key
            if key not in before:
                lines.append(f"{key_path}: added {_short_repr(after[key])}")
                continue
            if key not in after:
                lines.append(f"{key_path}: removed")
                continue
            lines.extend(_collect_change_lines(before[key], after[key], key_path))
        return lines

    if isinstance(before, list) and isinstance(after, list):
        if before == after:
            return []
        return [f"{path or '<root>'}: list changed (size {len(before)} -> {len(after)})"]

    if before != after:
        return [f"{path or '<root>'}: {_short_repr(before)} -> {_short_repr(after)}"]
    return []


def _print_update_summary(before_cfg: SimulationConfig, after_cfg: SimulationConfig) -> None:
    before = before_cfg.model_dump(exclude_none=True)
    after = after_cfg.model_dump(exclude_none=True)
    changes = _collect_change_lines(before, after)
    if not changes:
        print("ℹ️ No effective changes were applied to the config.")
        return

    print("Changes applied:")
    for line in changes[:12]:
        print(f"  - {line}")
    if len(changes) > 12:
        print(f"  - ... and {len(changes) - 12} more changes")


# ---------------------------------------------------------------------------
# Sub-command handlers
# ---------------------------------------------------------------------------


def _generate_with_physical_correction_feedback(llm: Any, description: str) -> Any:
    """Generate a config and report deterministic corrections and LLM repairs."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", PhysicalCorrectionWarning)
        warnings.simplefilter("always", LLMRepairWarning)
        config = llm.generate(description)

    for warning in caught:
        if issubclass(warning.category, PhysicalCorrectionWarning):
            print(f"Physical correction applied: {warning.message}", file=sys.stderr)
        elif issubclass(warning.category, LLMRepairWarning):
            print(f"LLM repair applied: {warning.message}", file=sys.stderr)
        else:
            warnings.showwarning(
                warning.message,
                warning.category,
                warning.filename,
                warning.lineno,
            )
    return config


def cmd_generate(args: argparse.Namespace) -> int:
    """Generate a SimulationConfig from a natural-language *description*."""
    try:
        llm = get_llm()
        config = _generate_with_physical_correction_feedback(llm, args.description)
    except (ValueError, ValidationError) as exc:
        print(f"Error generating config: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Unexpected error generating config: {exc}", file=sys.stderr)
        return 1

    output = dump_simulation_config_json(config, indent=2)
    if args.output:
        output_path = Path(args.output)
        try:
            if output_path.parent and not output_path.parent.exists():
                output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(output)
        except OSError as exc:
            print(f"Error writing config to {output_path}: {exc}", file=sys.stderr)
            return 1
        print(f"Config written to {output_path}")
    else:
        print(output)
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    """Update an existing SimulationConfig from a natural-language instruction."""
    config_path = Path(args.config_file)
    config, rc = _load_config(config_path)
    if rc != 0:
        return rc
    assert config is not None

    try:
        llm = get_llm()
        if not hasattr(llm, "update"):
            print(
                "The selected LLM provider does not support config updates. "
                "Please use a provider implementing update().",
                file=sys.stderr,
            )
            return 1
        strict_mode = str(getattr(args, "strict", "true")).lower() != "false"
        if getattr(args, "patch_mode", False):
            if not hasattr(llm, "update_patch"):
                print(
                    "The selected LLM provider does not support patch-mode updates. "
                    "Please use a provider implementing update_patch().",
                    file=sys.stderr,
                )
                return 1
            patch_payload = llm.update_patch(config, args.description, strict=strict_mode)
            if isinstance(patch_payload, UpdatePatch):
                parsed_patch = patch_payload
            else:
                parsed_patch = UpdatePatch.model_validate(patch_payload)

            patch_result = apply_update_patch(
                config.model_dump(exclude_none=True), parsed_patch, strict=strict_mode
            )
            if patch_result.errors:
                print("Error applying update patch:", file=sys.stderr)
                for error in patch_result.errors:
                    print(f"  - {error}", file=sys.stderr)
                return 1

            try:
                updated_config = SimulationConfig.model_validate(patch_result.updated)
            except ValidationError as exc:
                print(f"Patched config validation failed:\n{exc}", file=sys.stderr)
                return 1

            print("Patch summary:")
            print(f"  Applied: {patch_result.applied}")
            print(f"  Changed: {patch_result.changed}")
            print(f"  Operations: {patch_result.summary}")
            print(f"  Diff stats: {patch_result.diff_stats}")
            if patch_result.warnings:
                print("  Warnings:")
                for warning in patch_result.warnings:
                    print(f"    - {warning}")

            if getattr(args, "dry_run", False):
                print("Dry run: no files were written.")
                print("Generated patch:")
                print(parsed_patch.model_dump_json(indent=2, exclude_none=True))
                return 0
        else:
            updated_config = llm.update(config, args.description)
    except (ValueError, ValidationError) as exc:
        print(f"Error updating config: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Unexpected error updating config: {exc}", file=sys.stderr)
        return 1

    output_path = Path(args.output) if args.output else config_path

    output = updated_config.model_dump_json(indent=2, exclude_none=True)
    try:
        if output_path.parent and not output_path.parent.exists():
            output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(output)
    except OSError as exc:
        print(f"Error writing updated config to {output_path}: {exc}", file=sys.stderr)
        return 1

    if args.output:
        print(f"Updated config written to {output_path}")
    else:
        print(f"Updated config in place: {output_path}")

    _print_update_summary(config, updated_config)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """Validate a JSON config file against the SimulationConfig schema."""
    config, rc = _load_config(Path(args.config_file))
    if rc != 0:
        return rc
    assert config is not None
    print(f"✅ Generated configuration:")
    print(f"   Simulation type: {config.simulation_type.value}")
    print(f"   Shapes: {len(config.geometries.shapes)}")
    print(f"   oriented boxes: {len(config.geometries.oriented_boxes)}")
    if config.geometries.system_domain is not None:
        print(f"   Domain lower bound: {config.geometries.system_domain.lower_bound}")
        print(f"   Domain upper bound: {config.geometries.system_domain.upper_bound}")
    if config.geometries.global_resolution is not None:
        print(f"   Global resolution: {config.geometries.global_resolution.model_dump(exclude_none=True)}")

    print(f"   Fluid bodies: {len(config.fluid_bodies)}")
    for body in config.fluid_bodies:
        print(
            "     - "
            f"{body.name}: "
            f"material={body.material.type.value}"
        )
    print(f"   Continuum bodies: {len(config.continuum_bodies)}")
    for body in config.continuum_bodies:
        print(
            "     - "
            f"{body.name}: "
            f"material={body.material.type.value}"
        )
    print(f"   Solid bodies: {len(config.solid_bodies)}")
    for body in config.solid_bodies:
        print(
            "     - "
            f"{body.name}: "
            f"material={body.material.type.value}"
        )
    if config.gravity is not None:
        print(f"   Gravity: {config.gravity}")
    print(f"   Observers: {len(config.observers)}")
    end_time = config.solver_parameters.end_time
    print(f"   End time: {end_time if end_time is not None else '(set by solver defaults)'}")
    
    # Validate config can round-trip through JSON
    config_json = config.model_dump_json(indent=2, exclude_none=True)
    print(f"\n📄 Configuration as JSON ({len(config_json)} bytes)")
    print(config_json[:200] + "..." if len(config_json) > 200 else config_json)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Run a simulation defined by a JSON config file."""
    config_path = Path(args.config_file)
    config, rc = _load_config(config_path)
    if rc != 0:
        return rc
    assert config is not None

    ndim = _config_spatial_dim(config)
    try:
        sph = load_sphinxsys_core_nd(ndim)
    except ImportError:
        print(f"❌ {ndim}D C++ extension not available", file=sys.stderr)
        print("\n🔧 Please build the C++ extension:", file=sys.stderr)
        print("   cd sphinxsim/sphinxsys", file=sys.stderr)
        print("   cmake --preset integrated-build", file=sys.stderr)
        print("   ninja -C ../../build-integrated", file=sys.stderr)
        return 1

    config_path = _resolve_preview_config_path(str(config_path)).resolve()

    # Write the Pydantic-validated config to a temp file before passing to C++.
    validated_config_path: Path | None = None
    config_written = False
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            delete=False,
            prefix=".sphinxsim_run_",
            dir=str(config_path.parent),
        ) as tmp_cfg:
            validated_config_path = Path(tmp_cfg.name)
            tmp_cfg.write(config.model_dump_json(indent=2, exclude_none=True))
        config_written = True
    except OSError as exc:
        print(f"Error writing validated config: {exc}", file=sys.stderr)
        return 1
    finally:
        if not config_written:
            _remove_temporary_file(validated_config_path, "validated run config")

    assert validated_config_path is not None
    trial_store = None
    trial_id: str | None = None

    def mark_trial_failed(error: BaseException) -> None:
        if trial_store is None or trial_id is None:
            return
        try:
            record = trial_store.record()
            if record is None or record.get("state") not in {"prepared", "running"}:
                return
            trial_store.transition(trial_id, "failed", error=str(error)[:500])
        except (OSError, RuntimeError, TypeError, ValueError) as state_error:
            print(f"❌ Could not record staged trial failure: {state_error}", file=sys.stderr)

    try:
        requested_output_dir = getattr(args, "output_dir", None)
        if requested_output_dir:
            output_dir = Path(requested_output_dir).resolve()
            from sphinxsim.runtime.trials import TrialStore

            prior_trial_store = TrialStore(
                getattr(args, "trial_root", None)
                or _workspace_root_for(config_path, getattr(args, "root", None))
            )
            prior_trial_store.invalidate(
                "A later foreground run used an explicit output directory"
            )
        else:
            from sphinxsim.runtime.trials import TrialStore

            trial_store = TrialStore(
                getattr(args, "trial_root", None)
                or _workspace_root_for(config_path, getattr(args, "root", None))
            )
            trial = trial_store.begin(
                config_path,
                preserve_restart=config.restart is not None,
            )
            trial_id = trial["trial_id"]
            output_dir = trial_store.output_root
        output_dir.mkdir(exist_ok=True, parents=True)
        if trial_store is not None and trial_id is not None:
            trial_store.transition(trial_id, "running")
        sim = sph.SPHSimulation(
            str(validated_config_path),
            str(output_dir),
            trial_store is not None,
        )
        print(f"Preview runtime config written to: {validated_config_path}")
        print(f"📁 Now, the output folder is changed to: {output_dir}")

        sim.buildGeometries()
        print("✅ Geometries built")
        sim.generateParticles()
        print("✅ Particles generated")
        sim.buildSimulation()
        print("✅ Simulation built")

        sim.initializeSimulation()
        print("✅ Simulation initialized")

        # Run simulation
        print("\n🚀 Running simulation...")
        sim.run()
        if trial_store is not None and trial_id is not None:
            trial_store.transition(trial_id, "succeeded")

        print("✅ Simulation completed successfully!")
        print(f"\n📊 Run summary:")
        configured_end_time = config.solver_parameters.end_time
        print(f"   End time: {configured_end_time if configured_end_time is not None else '(solver default)'}")
        if config.fluid_bodies:
            first_body_name = config.fluid_bodies[0].name
            print(f"   Fluid body: {first_body_name}")
        elif config.continuum_bodies:
            first_body_name = config.continuum_bodies[0].name
            print(f"   Continuum body: {first_body_name}")
        else:
            first_body_name = "simulation"
        print(f"   Run config: {config_path}")

        # Show output location
        # Keep output_dir unchanged: it is the actual root passed to SPHinXsys.
        print(f"\n📁 Simulation output saved to:")
        print(f"   {output_dir}")

        return 0

    except RuntimeError as e:
        mark_trial_failed(e)
        if "C++ extension" in str(e):
            print("❌ C++ extension not available")
            print("\n🔧 Please build the C++ extension:")
            print("   cd sphinxsim/sphinxsys")
            print("   cmake --preset integrated-build")
            print("   ninja -C ../../build-integrated")
            return 1
        else:
            raise

    except NotImplementedError as e:
        mark_trial_failed(e)
        print(f"❌ Feature not yet implemented: {e}")
        print("\n💡 Tip: Try a fluid-only simulation like:")
        print('   "water dam break for 1 second"')
        return 1

    except Exception as e:
        mark_trial_failed(e)
        print(f"❌ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        return 1

    finally:
        # Always clean up the validated temp config.
        _remove_temporary_file(validated_config_path, "validated run config")


def cmd_preview(args: argparse.Namespace) -> int:
    """Render an interactive geometry/BC preview (or Cycles render/bundle) of a JSON config file."""
    theme_arg = getattr(args, "theme", None)
    if theme_arg is not None:
        from sphinxsim.ui.theme import set_theme

        set_theme(theme_arg)
    renderer = str(getattr(args, "renderer", "vtk") or "vtk").strip().lower()
    save_bundle = getattr(args, "save_bundle", None)
    save_blend = getattr(args, "save_blend", None)
    screenshot_path = getattr(args, "screenshot", None)
    with_particles = getattr(args, "with_particles", False)
    use_cycles = renderer == "cycles" or save_bundle is not None or save_blend is not None

    config_path = Path(args.config_file)
    config, rc = _load_config(config_path)
    if rc != 0:
        return rc
    assert config is not None
    resolved_config_path = _resolve_preview_config_path(args.config_file)

    if use_cycles:
        if screenshot_path is None and save_bundle is None and save_blend is None:
            print(
                "❌ Cycles preview requires at least one output target: "
                "--screenshot FILE, --save-bundle DIR, or --save-blend FILE.",
                file=sys.stderr,
            )
            return 1
        from sphinxsim.visualization.cycles_runner import render_preview_with_cycles

        print(f"🖼  Building Blender Cycles preview for: {resolved_config_path}")
        try:
            rendered = render_preview_with_cycles(
                config,
                resolved_config_path,
                project_root=PROJECT_ROOT,
                screenshot_path=screenshot_path,
                save_bundle=save_bundle,
                save_blend=save_blend,
                with_particles=with_particles,
                samples=int(getattr(args, "samples", 64)),
                resolution=getattr(args, "resolution", None),
                fluid_surface=bool(getattr(args, "fluid_surface", False)),
                transparent_bg=bool(getattr(args, "transparent_bg", False)),
                apply_overlay=not bool(getattr(args, "no_overlay", False)),
                blender_executable=getattr(args, "blender", None),
            )
        except Exception as exc:
            print(f"❌ Cycles preview failed: {exc}", file=sys.stderr)
            return 1
        if rendered.get("bundle_dir"):
            print(f"📦 Cycles scene bundle saved to: {rendered['bundle_dir']}")
            print(f"   Render command: {rendered['render_command']}")
        if rendered.get("saved_blend"):
            print(f"🧱 Blender project saved to: {rendered['saved_blend']}")
        if rendered.get("file"):
            print(f"📸 Cycles render saved to: {rendered['file']}")
        return 0

    try:
        import pyvista  # noqa: F401
    except ImportError:
        print(
            "❌ PyVista is not installed.\n"
            "   Install it with:  pip install sphinxsim[visualization]",
            file=sys.stderr,
        )
        return 1

    from sphinxsim.visualization.preview import ConfigVisualizer

    off_screen = getattr(args, "off_screen", False)
    watch_mode = getattr(args, "watch", False)
    watch_output_dir = getattr(args, "watch_output_dir", None)
    from sphinxsim.runtime.trials import TrialStore

    workspace_root = _workspace_root_for(
        resolved_config_path,
        getattr(args, "trial_root", None)
        or getattr(args, "root", None),
    )
    trial_store = TrialStore(workspace_root)

    # Screenshot mode implies off-screen rendering.
    if screenshot_path:
        off_screen = True

    if watch_mode and not off_screen:
        runtime = _ShellPreviewRuntime()
        runtime._trial_store_factory = lambda _: TrialStore(workspace_root)
        rc = runtime.show_or_update(
            config,
            resolved_config_path=resolved_config_path,
            with_particles=with_particles,
        )
        if rc != 0:
            return rc
        out_dir = Path(watch_output_dir).resolve() if watch_output_dir else None
        runtime.start_file_watch(
            resolved_config_path,
            config=config,
            output_dir=out_dir,
            with_particles=with_particles,
        )
        print(f"👀 Watching {resolved_config_path} for changes...")
        if runtime._using_background_plotter and runtime.plotter is not None:
            try:
                from qtpy import QtWidgets

                app = QtWidgets.QApplication.instance()
                if app is not None:
                    return int(app.exec())
            except ImportError:
                pass
        return 0

    print(f"🖼  Building configuration preview for: {resolved_config_path}")
    print("   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.")
    if with_particles:
        print("   Particle generation overlay is enabled (--with-particles).")
        try:
            trial_store.begin(
                resolved_config_path,
                preserve_restart=config.restart is not None,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"❌ Could not prepare staged trial: {exc}", file=sys.stderr)
            return 1

    visualizer = ConfigVisualizer(
        config,
        PROJECT_ROOT,
        config_path=resolved_config_path,
        off_screen=off_screen,
        output_root=trial_store.output_root,
        keep_existing_output=with_particles,
    )
    try:
        visualizer.preview(
            screenshot_path=screenshot_path,
            with_particles=with_particles,
        )
        if visualizer.used_cpp_geometry:
            print("✅ Preview used C++ geometry (VTP meshes).")
        else:
            print("ℹ️ Preview used C++ bounds fallback (no VTP meshes produced).")
        if screenshot_path:
            print(f"📸 Screenshot saved to: {screenshot_path}")
    except ImportError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"❌ Preview failed: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1

    return 0


def _schema_explore_context() -> str:
    schema = json.dumps(SimulationConfig.model_json_schema(), indent=2)
    return (
        "You are helping a user understand the SPHinXsim simulator schema and capabilities. "
        "Answer clearly and concisely using the schema as the source of truth. "
        "When relevant, include practical command examples.\n\n"
        "CLI capabilities:\n"
        "- generate: create a config from natural language\n"
        "- update: revise an existing config with natural language\n"
        "- validate: schema-validate and summarize a config\n"
        "- run: execute simulation from validated config\n"
        "- shell: interactive mode for generate/update/validate/run\n\n"
        "SimulationConfig JSON schema:\n"
        f"{schema}"
    )


def cmd_explore(args: argparse.Namespace) -> int:
    """Answer schema/functionality questions using the configured LLM provider."""
    question = args.question.strip() if args.question else ""
    if not question:
        print("question must not be empty", file=sys.stderr)
        return 1

    try:
        llm = get_llm()
        if not hasattr(llm, "explore"):
            print(
                "The selected LLM provider does not support schema exploration.",
                file=sys.stderr,
            )
            return 1
        answer = llm.explore(question, context=_schema_explore_context())
    except Exception as exc:
        print(f"Error exploring schema: {exc}", file=sys.stderr)
        return 1

    print("Top-level SimulationConfig fields and guidance:")
    print(answer)
    return 0


def cmd_templates(args: argparse.Namespace) -> int:
    """List verified 2D and 3D reference templates."""
    from sphinxsim.templates import list_templates

    items = list_templates(PROJECT_ROOT)
    if not items:
        print("No reference templates found.", file=sys.stderr)
        return 1
    print(f"Available reference templates ({len(items)}):")
    for item in items:
        assets = f" [assets: {', '.join(item['assets'])}]" if item["assets"] else ""
        bodies = ", ".join(item["bodies"])
        print(
            f"  {item['id']:<28} {item['dimension']}D  {item['simulation_type']:<20} "
            f"bodies: {bodies}{assets}"
        )
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    """Initialize a configuration file from a verified reference template."""
    from sphinxsim.templates import init_template

    try:
        result = init_template(
            args.template,
            Path(args.config_file),
            project_root=PROJECT_ROOT,
            overwrite=bool(getattr(args, "overwrite", False)),
        )
    except (OSError, ValueError) as exc:
        print(f"Error initializing template: {exc}", file=sys.stderr)
        return 1

    print(
        f"✅ Initialized {result['template']} ({result['dimension']}D {result['simulation_type']}) "
        f"-> {result['config_file']}"
    )
    if result["assets"]:
        print(f"   Staged assets: {', '.join(result['assets'])}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Restore a configuration file atomically from its .bak backup."""
    from sphinxsim.operations import Operations

    config_path = _resolve_preview_config_path(args.config_file).resolve()
    if not config_path.is_file():
        print(f"File not found: {config_path}", file=sys.stderr)
        return 1
    root = _workspace_root_for(config_path, getattr(args, "root", None))
    try:
        ops = Operations(root)
        result = ops.call(
            "config_restore",
            {
                "config_file": config_path.relative_to(root).as_posix(),
                "dry_run": bool(getattr(args, "dry_run", False)),
            },
        )
    except (OSError, ValueError) as exc:
        print(f"Error restoring config: {exc}", file=sys.stderr)
        return 1

    action = "Dry run restore for" if result["dry_run"] else "✅ Restored"
    print(f"{action} {config_path} from {result['backup_file']}")
    if result["diff"]:
        print(result["diff"].rstrip())
    return 0


def cmd_results(args: argparse.Namespace) -> int:
    """Summarize saved outputs and optionally plot time series or render screenshots."""
    from sphinxsim.results import (
        AnalysisError,
        plot_dat_series,
        render_run_results,
        summarize_run_results,
    )

    config_path = _resolve_preview_config_path(args.config_file)
    output_dir = (
        Path(args.output_dir).resolve()
        if getattr(args, "output_dir", None)
        else _workspace_root_for(
            config_path,
            getattr(args, "root", None),
        )
        / ".sphinxsim"
        / "staging"
    )
    try:
        summary = summarize_run_results(config_path, output_dir)
        rendered = None
        plot_time_series = getattr(args, "plot_time_series", None)
        if plot_time_series is not None:
            plot_path = (
                output_dir / "time_series.png"
                if plot_time_series == "auto"
                else Path(plot_time_series).resolve()
            )
            summary["time_series_plot"] = plot_dat_series(summary["data_dir"], plot_path)
        has_render_target = any(
            getattr(args, attr, None) is not None
            for attr in ("screenshot", "sequence_dir", "video", "save_bundle", "save_blend")
        )
        if getattr(args, "renderer", "vtk") == "cycles" and not has_render_target:
            raise ValueError(
                "--renderer cycles requires --screenshot FILE, --sequence-dir DIR, --video FILE, --save-bundle DIR, or --save-blend FILE"
            )
        if has_render_target:
            rendered = render_run_results(
                config_path,
                output_dir,
                Path(args.screenshot) if getattr(args, "screenshot", None) else None,
                sequence_dir=getattr(args, "sequence_dir", None),
                video_path=getattr(args, "video", None),
                fps=float(getattr(args, "fps", 30.0)),
                ffmpeg_executable=getattr(args, "ffmpeg", None),
                color_by=getattr(args, "color_by", None),
                frame=getattr(args, "frame", None) or "latest",
                project_root=PROJECT_ROOT,
                renderer=getattr(args, "renderer", "vtk") or "vtk",
                samples=int(getattr(args, "samples", 64)),
                resolution=getattr(args, "resolution", None),
                fluid_surface=bool(getattr(args, "fluid_surface", False)),
                transparent_bg=bool(getattr(args, "transparent_bg", False)),
                apply_overlay=not bool(getattr(args, "no_overlay", False)),
                save_bundle=getattr(args, "save_bundle", None),
                save_blend=getattr(args, "save_blend", None),
                blender_executable=getattr(args, "blender", None),
            )
    except (AnalysisError, ImportError, OSError, ValueError, RuntimeError) as exc:
        print(f"Error inspecting results: {exc}", file=sys.stderr)
        return 1

    print(f"📊 Results summary for {summary['config_file']}")
    print(f"   Output directory: {summary['output_dir']}")
    print(f"   Quality state:    {summary['quality'].get('state', 'unknown')}")
    for body_name, info in summary["bodies"].items():
        line = (
            f"   - {body_name} ({info['kind']}): "
            f"{info['solver_frames']} solver frames, "
            f"{info['relaxation_frames']} relaxation frames"
        )
        if info.get("solver_frames"):
            line += f", t=[{info['first_time']:g}, {info['last_time']:g}]"
            if "particle_count" in info:
                line += f", N={info['particle_count']}"
            if info.get("bounds_min") is not None:
                line += f", bounds={info['bounds_min']}..{info['bounds_max']}"
        print(line)
        if info.get("fields"):
            print(f"       fields: {', '.join(info['fields'])}")
    if summary["time_series"]:
        print("   Time-series (.dat):")
        for ts in summary["time_series"]:
            cols = ", ".join(
                f"{col}=[min={vals['min']:g}, max={vals['max']:g}, final={vals['final']:g}]"
                for col, vals in ts["series"].items()
            )
            print(
                f"     - {ts['file']} ({ts['rows']} rows, "
                f"t=[{ts['start_time']:g}, {ts['end_time']:g}]): {cols}"
            )
    for finding in summary["quality"].get("findings", []):
        print(f"   ⚠️ [{finding.get('code')}] {finding.get('body', '')}: {finding.get('message')}")
    if rendered is not None:
        if rendered.get("bundle_dir"):
            print(f"📦 Cycles scene bundle saved to: {rendered['bundle_dir']}")
            if rendered.get("render_command"):
                print(f"   Render command: {rendered['render_command']}")
        if rendered.get("saved_blend"):
            print(f"🧱 Blender project saved to: {rendered['saved_blend']}")
        if rendered.get("video"):
            video = rendered["video"]
            renderer = rendered.get("renderer", "vtk").upper()
            print(f"🎬 {renderer} animation saved to: {video['file']} ({video['frames']} frames, {video['fps']:g} fps)")
        if rendered.get("rendered_files"):
            print(f"🖼  {rendered.get('renderer', 'Animation').upper()} sequence saved ({len(rendered['rendered_files'])} frames)")
        elif rendered.get("file") and not rendered.get("video"):
            label = "Cycles render" if rendered.get("renderer") == "cycles" else "Result screenshot"
            print(f"📸 {label} saved to: {rendered['file']}")
    if summary.get("time_series_plot"):
        print(f"📈 Time-series plot saved to: {summary['time_series_plot']['file']}")
    return 0


def _workspace_root_for(
    config_path: Path | None,
    explicit_root: str | Path | None = None,
) -> Path:
    if explicit_root is not None:
        return Path(explicit_root).resolve()
    cwd = Path.cwd().resolve()
    if config_path is not None:
        resolved = config_path.resolve()
        if not resolved.is_relative_to(cwd):
            return resolved.parent
    return cwd


def _run_agentic_turn(
    prompt: str,
    *,
    root: Path,
    config_path: Path | None = None,
    output_dir: Path | None = None,
    dry_run: bool = False,
    messages: list[dict[str, Any]] | None = None,
    prior_observations: list[dict[str, Any]] | None = None,
    as_json: bool = False,
    backend: Any | None = None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    from sphinxsim.llm import normalize_llm_provider
    from sphinxsim.llm.mcp_tools import InProcessOperationsClient, MCPToolConversation

    provider = normalize_llm_provider()
    llm = get_llm(provider)
    client = InProcessOperationsClient(root, read_only=dry_run)

    history = list(
        messages
        or [
            {
                "role": "system",
                "content": (
                    "You are the SPHinXsim CLI assistant. JSON configuration files on disk "
                    "are the single source of truth. Use the discovered SPHinXsim operations "
                    "to inspect templates/capabilities/docs, read or patch config.json, "
                    "validate inputs, submit/wait/inspect jobs, and summarize VTP/.dat results. "
                    "Report exact file paths and numerical evidence."
                ),
            }
        ]
    )
    history.append({"role": "user", "content": prompt})

    ctx_payload: dict[str, Any] = {
        "workspace_root": str(root),
        "dry_run": dry_run,
    }
    if config_path is not None and config_path.resolve().is_relative_to(root):
        rel_cfg = config_path.resolve().relative_to(root).as_posix()
        ctx_payload["active_config_file"] = rel_cfg
        if config_path.is_file():
            try:
                from sphinxsim.config.migrations import migrate_legacy_configuration
                from sphinxsim.runtime.physics import check_config

                normalized, _ = check_config(
                    migrate_legacy_configuration(json.loads(config_path.read_text(encoding="utf-8")))
                )
                SimulationConfig.model_validate(normalized)
                ctx_payload["active_config_valid"] = True
            except Exception as exc:
                ctx_payload["active_config_valid"] = False
                ctx_payload["active_config_error"] = f"{type(exc).__name__}: {exc}"
    if output_dir is not None and output_dir.resolve().is_relative_to(root):
        ctx_payload["active_output_dir"] = output_dir.resolve().relative_to(root).as_posix()
    last_job = root / ".sphinxsim" / "last-job.json"
    if last_job.is_file():
        try:
            ctx_payload["last_job_reference"] = json.loads(last_job.read_text(encoding="utf-8"))
        except Exception:
            pass

    step_stream = sys.stderr if as_json else sys.stdout

    def on_step(tool_name: str, tool_args: dict[str, Any], outcome: dict[str, Any]) -> None:
        status = "ok" if outcome.get("ok") else f"error: {outcome.get('error')}"
        compact_args = json.dumps(tool_args, ensure_ascii=False)
        if len(compact_args) > 80:
            compact_args = compact_args[:77] + "..."
        print(f"  [tool] {tool_name}({compact_args}) -> {status}", file=step_stream)

    conversation = MCPToolConversation(
        client,
        llm,
        provider,
        backend=backend,
        on_step=on_step,
    )
    answer = conversation.respond(
        history,
        context="Session context:\n" + json.dumps(ctx_payload, ensure_ascii=False),
        prior_observations=prior_observations,
    )
    history.append({"role": "assistant", "content": answer})
    return answer, history, conversation.last_observations


def cmd_ask(args: argparse.Namespace) -> int:
    """Run one agentic turn grounded on in-process SPHinXsim CLI operations."""
    prompt = (args.prompt or "").strip()
    if not prompt:
        print("prompt must not be empty", file=sys.stderr)
        return 1
    cfg_path = _resolve_preview_config_path(args.config) if getattr(args, "config", None) else None
    out_dir = Path(args.output_dir).resolve() if getattr(args, "output_dir", None) else None
    root = _workspace_root_for(cfg_path, getattr(args, "root", None))
    as_json = bool(getattr(args, "json", False))
    try:
        answer, _, observations = _run_agentic_turn(
            prompt,
            root=root,
            config_path=cfg_path,
            output_dir=out_dir,
            dry_run=bool(getattr(args, "dry_run", False)),
            as_json=as_json,
            backend=getattr(args, "_backend", None),
        )
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": {"message": str(exc)}}))
        else:
            print(f"Error in ask: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(
            json.dumps(
                {"ok": True, "data": {"answer": answer, "observations": observations}},
                ensure_ascii=False,
            )
        )
    else:
        print(answer)
    return 0


def _shell_resolve_config_path(config_file: str) -> Path:
    try:
        path = Path(config_file).expanduser()
    except (OSError, RuntimeError):
        path = Path(config_file)
    if path.is_absolute():
        return path

    # In shell mode, prefer paths relative to the current working directory.
    # Keep .build-temp fallback when the file (or target directory for generate)
    # exists there, while reporting cwd paths when a file is missing.
    cwd_path = Path.cwd() / path
    build_temp_path = PROJECT_ROOT / ".build-temp" / path
    try:
        if cwd_path.exists():
            return cwd_path
        if build_temp_path.exists():
            return build_temp_path
        if (
            path.parent != Path(".")
            and not cwd_path.parent.exists()
            and build_temp_path.parent.exists()
        ):
            return build_temp_path
    except OSError:
        pass
    return cwd_path


def _shell_auto_validate(config_path: Path) -> bool:
    cfg, rc = _load_config(config_path)
    if rc != 0 or cfg is None:
        print("❌ Auto-validation failed", file=sys.stderr)
        return False
    print(f"✅ Auto-validation passed: {config_path}")
    return True


_SHELL_COMMANDS = (
    "load",
    "templates",
    "init",
    "restore",
    "undo",
    "generate",
    "update",
    "validate",
    "run",
    "preview",
    "results",
    "plot",
    "capabilities",
    "compile",
    "geometry",
    "project",
    "job",
    "agent",
    "rl",
    "ask",
    "initialize-simulation",
    "continue-to-run",
    "replay",
    "explore",
    "help",
    "exit",
    "quit",
)


def _split_shell_command(text: str) -> list[str]:
    if sys.platform != "win32":
        return shlex.split(text)
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    return list(lexer)


def _shell_completion_matches(prefix: str, text: str) -> list[str]:
    try:
        words = _split_shell_command(prefix)
    except ValueError:
        words = prefix.split()

    if not words:
        commands = (
            [f"/{command}" for command in _SHELL_COMMANDS]
            if text.startswith("/")
            else _SHELL_COMMANDS
        )
        return [command for command in commands if command.startswith(text)]

    command = words[0].lstrip("/")
    if not (
        (command == "load" and len(words) == 1)
        or command == "generate"
        or (
            command in {"preview", "results", "plot"}
            and any(flag in words for flag in ("--screenshot", "-s", "--save-bundle", "--save-blend", "--output-dir"))
        )
    ):
        return []

    expanded_text = os.path.expanduser(text)
    matches = glob.glob(expanded_text + "*")
    results = []
    for match in matches:
        candidate = match
        if text.startswith("~"):
            relative = os.path.relpath(match, os.path.expanduser("~"))
            candidate = "~" if relative == "." else os.path.join("~", relative)
        if sys.platform == "win32" and "/" in text and "\\" not in text:
            candidate = candidate.replace("\\", "/")
        if os.path.isdir(match):
            candidate += "/"
        results.append(candidate)
    return sorted(results)


def _windows_shell_completion_matches(line: str) -> list[str]:
    start = 0
    quote = None
    token = []
    for index, char in enumerate(line):
        if quote:
            if char == quote:
                quote = None
            else:
                token.append(char)
        elif char in "\"'":
            quote = char
        elif char.isspace():
            start = index + 1
            token = []
        else:
            token.append(char)

    text = "".join(token)
    prefix = line[:start]
    matches = _shell_completion_matches(prefix, text)
    if not prefix:
        return matches

    quoted = quote or line[start:start + 1] in ("'", '"') or any(
        char.isspace() or char == "'" for match in matches for char in match
    )
    quote_char = line[start:start + 1]
    if quote_char not in ("'", '"') or any(quote_char in match for match in matches):
        quote_char = '"'
    results = []
    for match in matches:
        if match.endswith("/") and "\\" in text and "/" not in text:
            match = match[:-1] + "\\"
        if quoted:
            closing = "" if match.endswith(("/", "\\")) else quote_char
            match = quote_char + match + closing
        results.append(prefix + match)
    return results


def _shell_readline_completer(text: str, state: int) -> str | None:
    if readline is None:
        return None
    if sys.platform == "win32":
        matches = _windows_shell_completion_matches(text)
    else:
        matches = _shell_completion_matches(
            readline.get_line_buffer()[: readline.get_begidx()], text
        )
    return matches[state] if state < len(matches) else None


def _configure_shell_readline() -> None:
    if readline is None:
        print("Shell completion and history are unavailable: readline is not installed.", file=sys.stderr)
        return
    if sys.platform == "win32":
        # pyreadline3 does not recognize quoted delimiters; complete the whole line.
        readline.set_completer_delims("")
    else:
        delimiters = readline.get_completer_delims().replace("/", "")
        readline.set_completer_delims(delimiters)
    readline.set_completer(_shell_readline_completer)
    readline.parse_and_bind("tab: complete")


def _resolve_preview_config_path(config_file: str) -> Path:
    """Resolve preview config path using cwd-first then .build-temp fallback."""
    return _shell_resolve_config_path(config_file)




def cmd_shell(args: argparse.Namespace) -> int:
    """Interactive shell for load/generate/update/validate/run workflow."""
    if sys.stdin.isatty():
        _configure_shell_readline()
    provider = os.getenv("SPHINXSIM_LLM_PROVIDER", "mock")
    print("SPHinXsim interactive shell")
    print(f"LLM provider: {provider}")
    print(
            "Commands: load FILE, generate DESCRIPTION FILE, "
            "update [--patch-mode] [--dry-run] [--strict true|false] INSTRUCTION, "
            "validate, run [--with-animation], preview [--with-particles] [--screenshot FILE], "
                "plot [--output-dir DIR], initialize-simulation, continue-to-run, "
                "replay [--relaxation], explore QUESTION, exit"
    )
    print("Note: relative paths are resolved from the current directory first, then .build-temp/.")

    config_path: Path | None = None
    initial_config: SimulationConfig | None = None
    if getattr(args, "config_file", None):
        initial_cfg = _shell_resolve_config_path(str(args.config_file))
        cfg_obj, rc_init = _load_config(initial_cfg)
        if rc_init == 0 and cfg_obj is not None:
            config_path = initial_cfg
            initial_config = cfg_obj
            print(f"✅ Loaded config: {config_path}")
        else:
            print(
                f"⚠️ Starting shell without an active config (failed to load {initial_cfg}). "
                "Use 'load FILE' to load a configuration.",
                file=sys.stderr,
            )

    explicit_root = getattr(args, "root", None)
    active_output_dir: Path | None = None
    last_job_ref_file: Path | None = None
    agent_messages: list[dict[str, Any]] | None = None
    agent_observations: list[dict[str, Any]] = []
    shell_sim = None
    shell_rl_env: Any = None
    shell_rl_episode = 0

    def trial_store_for(config_file: Path):
        from sphinxsim.runtime.trials import TrialStore

        return TrialStore(_workspace_root_for(config_file, explicit_root))

    def staging_output_root(config_file: Path | None = None) -> Path:
        selected_config = config_file or config_path
        if selected_config is None:
            return PROJECT_ROOT / ".sphinxsim" / "staging"
        return trial_store_for(selected_config).output_root

    preview_runtime = _ShellPreviewRuntime()
    preview_runtime._trial_store_factory = trial_store_for
    investigation_context: dict[str, Any] = {}

    def _run_shell_investigation_action(action_key: str) -> None:
        if config_path is None:
            from qtpy import QtWidgets
            QtWidgets.QMessageBox.information(
                preview_runtime.plotter.app_window,
                "Investigation",
                "Load a configuration before using investigations.",
            )
            return

        from .desktop.investigation_ui import InvestigationController
        from .desktop.investigations import InvestigationStore
        from .desktop.session import Session

        config_file = config_path.resolve()
        workspace_root = _workspace_root_for(config_file, explicit_root)
        try:
            relative_entry = config_file.relative_to(workspace_root).as_posix()
        except ValueError:
            from qtpy import QtWidgets
            QtWidgets.QMessageBox.warning(
                preview_runtime.plotter.app_window,
                "Investigation",
                "The active configuration must be inside the selected workspace "
                "to create an isolated investigation run.",
            )
            return

        key = str(workspace_root)
        controller = investigation_context.get(key)
        if controller is None:
            store = InvestigationStore(workspace_root)
            session = Session(workspace_root, relative_entry, preview_runtime)
            controller = InvestigationController(session, store)
            investigation_context[key] = controller
        elif controller.session.entry != workspace_root / relative_entry:
            controller.session = Session(workspace_root, relative_entry, preview_runtime)
        controller.status_callback = lambda message: preview_runtime.set_workspace_status(
            "investigation", message
        )

        callbacks = {
            action_id: callback
            for action_id, _zh, _en, callback in controller.menu_actions(
                include_return_to_case=True
            )
        }
        callback = callbacks.get(action_key)
        if callback is None:
            raise ValueError(f"Unknown Investigation menu action: {action_key}")
        callback()

    def _sync_shell_config(new_path: Path) -> None:
        nonlocal active_output_dir, config_path, shell_sim
        resolved = Path(new_path).resolve()
        if config_path is not None and config_path.resolve() != resolved:
            active_output_dir = None
        config_path = resolved
        shell_sim = None

    preview_runtime._on_config_opened = _sync_shell_config
    preview_runtime._shell_investigation_action_callback = _run_shell_investigation_action

    def _can_open_interactive_workspace() -> bool:
        if not sys.stdin.isatty():
            return False
        if sys.platform.startswith("linux"):
            return bool(
                os.environ.get("DISPLAY")
                or os.environ.get("WAYLAND_DISPLAY")
                or os.environ.get("QT_QPA_PLATFORM")
            )
        return True

    if initial_config is not None and config_path is not None and sys.stdin.isatty():
        print(f"🖼  Building configuration preview for: {config_path}")
        preview_runtime.show_or_update(
            initial_config,
            resolved_config_path=config_path,
            with_particles=False,
        )
    elif _can_open_interactive_workspace():
        preview_runtime.open_workspace()

    def _close_shell_resources() -> None:
        nonlocal shell_rl_env
        if shell_rl_env is not None:
            try:
                shell_rl_env.close()
            except Exception:
                pass
            shell_rl_env = None
        preview_runtime.close()

    def _safe_cli_call(sub_argv: list[str]) -> int:
        try:
            return main(sub_argv)
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else 1
        except KeyboardInterrupt:
            print("\n⚠️ Command interrupted.", file=sys.stderr)
            return 130
        except Exception as exc:
            print(f"❌ Command failed: {exc}", file=sys.stderr)
            return 1

    while True:
        if preview_runtime._shell_exit_requested:
            _close_shell_resources()
            return 0
        try:
            line = _read_shell_input("sphinxsim> ", preview_runtime).strip()
        except (EOFError, KeyboardInterrupt):
            _close_shell_resources()
            print()
            return 0

        if not line:
            continue

        if line in {"exit", "quit"}:
            _close_shell_resources()
            return 0

        if line == "help":
            preview_runtime.discard_pending_simulation()
            print("Commands:")
            print("  templates [--json]              - List verified 2D/3D reference templates")
            print("  init TEMPLATE FILE [--overwrite]- Initialize config + assets from a template and load it")
            print("  restore [FILE] [--dry-run]      - Restore config from .bak backup (alias: undo)")
            print("  load FILE                       - Load an existing config file")
            print("  generate DESCRIPTION FILE       - Generate new config via LLM and save to FILE")
            print("  update INSTRUCTION              - Modify loaded config via LLM")
            print("  update --patch-mode INSTRUCTION - Apply operation-based patch update")
            print("  update --patch-mode --dry-run INSTRUCTION")
            print("                                 - Preview patch update without writing")
            print("  update --patch-mode --strict false INSTRUCTION")
            print("                                 - Patch update with non-strict behavior")
            print("  ask [--dry-run] PROMPT          - Multi-step agentic assistant over SPHinXsim CLI tools")
            print("  explore QUESTION                - Ask about schema")
            print("  validate                        - Reload and validate config from disk")
            print("  preview [--watch]               - Render geometry/BC preview (optional live disk watch)")
            print("  preview --with-particles        - Run particle generation and overlay particles")
            print("  preview --screenshot FILE [--renderer vtk|cycles] [--fluid-surface] [--save-bundle DIR]")
            print("                                 - Save screenshot or export/render Cycles scene")
            print("  initialize-simulation           - Build and initialize the retained particle preview")
            print("  continue-to-run")
            print("                                 - Run the initialized particle preview simulation")
            print("  replay [--relaxation]           - Open replay control bar and play simulation or relaxation snapshots")
            print("  run [--with-animation] [--output-dir DIR] [--detach]")
            print("                                 - Run config synchronously, with animation, or detached")
            print("  job <status|logs|wait|continue|cancel|results> [REF_JSON]")
            print("                                 - Inspect, wait on, or control a detached job (defaults to latest)")
            print("  results [--output-dir DIR] [--screenshot FILE] [--renderer vtk|cycles] [--sequence-dir DIR] [--video FILE] [--fps RATE] [--save-bundle DIR] [--color-by FIELD] [--frame FRAME] [--json]")
            print("                                 - Summarize VTP frames, .dat series, and quality checks")
            print("  plot [--output-dir DIR]         - Show recorded .dat series in a full-size preview tab")
            print("  capabilities / compile / geometry / project / agent ...")
            print("                                 - Direct access to native SPHinXsim CLI subcommands")
            print("  rl <init|info|check-env|reset|step|rollout|close> [--json]")
            print("                                 - Interactive Gymnasium RL environment & policy rollout")
            print("  exit                            - Exit shell")
            continue

        # Preserve raw prompt text (including quotes/JSON) for ask / /ask / ? commands.
        if (
            line == "ask"
            or line == "/ask"
            or line == "?"
            or line.startswith(("ask ", "/ask ", "? "))
        ):
            preview_runtime.discard_pending_simulation()
            raw_body = line.split(None, 1)[1].strip() if len(line.split(None, 1)) > 1 else ""
            ask_dry_run = False
            if raw_body.startswith("--dry-run "):
                ask_dry_run = True
                raw_body = raw_body[len("--dry-run "):].strip()
            if not raw_body:
                print("Usage: ask [--dry-run] PROMPT", file=sys.stderr)
                continue
            root = _workspace_root_for(config_path, explicit_root)
            try:
                answer, agent_messages, agent_observations = _run_agentic_turn(
                    raw_body,
                    root=root,
                    config_path=config_path,
                    output_dir=active_output_dir,
                    dry_run=ask_dry_run,
                    messages=agent_messages,
                    prior_observations=agent_observations,
                    backend=getattr(args, "_backend", None),
                )
                print(answer)
                # Auto-load newly created config if none was loaded yet.
                if config_path is None:
                    for obs in reversed(agent_observations):
                        try:
                            parsed_obs = json.loads(obs.get("result", "{}"))
                            rel_cfg = (parsed_obs.get("data") or {}).get("config_file")
                            if rel_cfg:
                                candidate = (root / rel_cfg).resolve()
                                if candidate.is_file():
                                    config_path = candidate
                                    print(f"✅ Loaded config: {config_path}")
                                    break
                        except Exception:
                            continue
                if preview_runtime._watch_config_path is not None:
                    preview_runtime.check_watched_files()
            except Exception as exc:
                print(f"Error in ask: {exc}", file=sys.stderr)
            continue

        try:
            translated_parts = _parse_shell_ai_cli_style(line)
            if translated_parts is not None:
                parts = translated_parts
            else:
                parts = _split_shell_command(line)
        except ValueError as exc:
            print(f"Invalid command syntax: {exc}", file=sys.stderr)
            continue

        if not parts:
            continue

        cmd = parts[0]

        # Relaxation replay also retains the simulation for later initialization.
        if cmd not in {"initialize-simulation", "continue-to-run"} and parts != ["replay", "--relaxation"]:
            preview_runtime.discard_pending_simulation()

        if cmd == "templates":
            _ = _safe_cli_call(["templates", *parts[1:]])
            continue

        if cmd == "init":
            overwrite = "--overwrite" in parts
            as_json = "--json" in parts
            positional = [tok for tok in parts[1:] if tok not in {"--overwrite", "--json"}]
            if len(positional) != 2:
                print("Usage: init TEMPLATE FILE [--overwrite] [--json]", file=sys.stderr)
                continue
            template_id, file_arg = positional
            raw_target = Path(file_arg)
            if raw_target.is_absolute():
                target_path = raw_target
            elif "pytest-temp" in file_arg and (PROJECT_ROOT / ".build-temp" / raw_target).parent.exists():
                target_path = PROJECT_ROOT / ".build-temp" / raw_target
            else:
                target_path = (Path.cwd() / raw_target).resolve()
            sub_args = ["init", template_id, str(target_path)]
            if overwrite:
                sub_args.append("--overwrite")
            if as_json:
                sub_args.extend(["--root", str(_workspace_root_for(target_path, explicit_root)), "--json"])
            if _safe_cli_call(sub_args) == 0 and target_path.is_file():
                config_path = target_path
                shell_sim = None
                if not as_json:
                    print(f"✅ Loaded config: {config_path}")
            continue

        if cmd in {"restore", "undo"}:
            pos = [tok for tok in parts[1:] if not tok.startswith("-")]
            flags = [tok for tok in parts[1:] if tok.startswith("-")]
            target_cfg = _shell_resolve_config_path(pos[0]) if pos else config_path
            if target_cfg is None:
                print("No config loaded. Run 'load FILE' or pass a config file.", file=sys.stderr)
                continue
            sub_args = ["restore", str(target_cfg.resolve()), *flags]
            if "--json" in flags and "--root" not in flags:
                sub_args.extend(["--root", str(_workspace_root_for(target_cfg, explicit_root))])
            if _safe_cli_call(sub_args) == 0 and preview_runtime._watch_config_path is not None:
                preview_runtime.check_watched_files()
            continue

        if cmd == "load":
            file_arg = " ".join(parts[1:]).strip() if len(parts) >= 2 else ""
            if not file_arg:
                print("Usage: load FILE", file=sys.stderr)
                if config_path is not None:
                    print(f"ℹ️ Keeping current config: {config_path}", file=sys.stderr)
                continue
            candidate_path = _shell_resolve_config_path(file_arg)
            cfg, rc = _load_config(candidate_path)
            if rc != 0 or cfg is None:
                print(f"Failed to load config from {candidate_path}", file=sys.stderr)
                if config_path is not None:
                    print(f"ℹ️ Keeping current config: {config_path}", file=sys.stderr)
                continue
            if preview_runtime.plotter is not None or sys.stdin.isatty():
                print(f"🖼  Building configuration preview for: {candidate_path}")
                preview_runtime.show_or_update(
                    cfg,
                    resolved_config_path=candidate_path,
                    with_particles=False,
                )
                if preview_runtime._preview_refresh_cancelled:
                    print("Load canceled; keeping the current config.", file=sys.stderr)
                    if config_path is not None:
                        print(f"ℹ️ Keeping current config: {config_path}", file=sys.stderr)
                    continue
            config_path = candidate_path
            print(f"✅ Loaded config: {config_path}")
            shell_sim = None
            continue

        if cmd == "generate":
            if len(parts) < 3:
                print("Usage: generate DESCRIPTION FILE", file=sys.stderr)
                continue
            # Last part is the file, rest is description
            file_arg = parts[-1]
            description = " ".join(parts[1:-1]).strip()
            if not description or not file_arg:
                print("Usage: generate DESCRIPTION FILE", file=sys.stderr)
                continue
            target_config_path = _shell_resolve_config_path(file_arg)
            try:
                llm = get_llm()
                config = _generate_with_physical_correction_feedback(llm, description)
                target_config_path.parent.mkdir(parents=True, exist_ok=True)
                target_config_path.write_text(
                    dump_simulation_config_json(config, indent=2),
                    encoding="utf-8",
                )
                config_path = target_config_path
                print(f"✅ Config generated and written to {config_path}")
                shell_sim = None
                _shell_auto_validate(config_path)
            except (ValueError, ValidationError) as exc:
                print(f"Error generating config: {exc}", file=sys.stderr)
            except OSError as exc:
                print(f"Error writing config: {exc}", file=sys.stderr)
            except Exception as exc:
                print(f"Unexpected error generating config: {exc}", file=sys.stderr)
            continue

        if cmd == "update":
            patch_mode = False
            dry_run = False
            strict = "true"
            parse_error = False
            idx = 1
            while idx < len(parts):
                token = parts[idx]
                if token == "--patch-mode":
                    patch_mode = True
                    idx += 1
                    continue
                if token == "--dry-run":
                    dry_run = True
                    idx += 1
                    continue
                if token == "--strict":
                    if idx + 1 >= len(parts) or parts[idx + 1] not in {"true", "false"}:
                        print("Usage: update [--patch-mode] [--dry-run] [--strict true|false] INSTRUCTION", file=sys.stderr)
                        parse_error = True
                        break
                    strict = parts[idx + 1]
                    idx += 2
                    continue
                break

            if parse_error:
                continue

            instruction = " ".join(parts[idx:]).strip()
            if not instruction:
                print("Usage: update [--patch-mode] [--dry-run] [--strict true|false] INSTRUCTION", file=sys.stderr)
                continue
            if config_path is None:
                print("No config loaded. Run 'load FILE' or 'generate' first.", file=sys.stderr)
                continue

            rc = cmd_update(
                argparse.Namespace(
                    config_file=str(config_path),
                    description=instruction,
                    output=None,
                    patch_mode=patch_mode,
                    dry_run=dry_run,
                    strict=strict,
                )
            )
            if rc == 0 and not dry_run:
                _shell_auto_validate(config_path)
                if preview_runtime._watch_config_path is not None:
                    preview_runtime.check_watched_files()
            continue

        if cmd == "explore":
            question = " ".join(parts[1:]).strip()
            if not question:
                print("Usage: explore QUESTION", file=sys.stderr)
                continue
            _ = cmd_explore(argparse.Namespace(question=question))
            continue

        if cmd == "validate":
            if config_path is None:
                print("No config loaded. Run 'load FILE' or 'generate' first.", file=sys.stderr)
                continue
            # Reload from disk to pick up external edits
            cfg, rc = _load_config(config_path)
            if rc != 0 or cfg is None:
                print(f"❌ Validation failed for {config_path}", file=sys.stderr)
                continue
            print(f"✅ Reloaded and validated config: {config_path}")
            # Show config summary
            _ = cmd_validate(argparse.Namespace(config_file=str(config_path)))
            continue

        if cmd == "preview":
            if config_path is None:
                print("No config loaded. Run 'load FILE' or 'generate' first.", file=sys.stderr)
                continue
            with_particles = "--with-particles" in parts
            watch_mode = "--watch" in parts

            def _opt_val(flag: str, short: str | None = None) -> str | None:
                for key in (flag, short) if short else (flag,):
                    if key in parts:
                        idx = parts.index(key)
                        if idx + 1 < len(parts):
                            return parts[idx + 1]
                return None

            watch_out = _opt_val("--watch-output-dir")
            screenshot_path = _opt_val("--screenshot", "-s")
            renderer_opt = (_opt_val("--renderer") or "vtk").strip().lower()
            save_bundle_opt = _opt_val("--save-bundle")
            save_blend_opt = _opt_val("--save-blend")
            try:
                samples_opt = int(_opt_val("--samples") or "64")
            except ValueError:
                print("Invalid --samples value: expected an integer.", file=sys.stderr)
                continue
            resolution_opt = _opt_val("--resolution")
            blender_opt = _opt_val("--blender")
            color_by_opt = _opt_val("--color-by")
            fluid_surface_opt = "--fluid-surface" in parts
            transparent_bg_opt = "--transparent-bg" in parts
            no_overlay_opt = "--no-overlay" in parts

            is_cycles_req = (
                renderer_opt == "cycles"
                or save_bundle_opt is not None
                or save_blend_opt is not None
            )
            if is_cycles_req and preview_runtime.plotter is not None and preview_runtime._last_config is not None:
                if screenshot_path is None and save_bundle_opt is None and save_blend_opt is None:
                    print(
                        "❌ Cycles preview requires --screenshot FILE, --save-bundle DIR, or --save-blend FILE.",
                        file=sys.stderr,
                    )
                    continue
                try:
                    rendered = preview_runtime.export_or_render_cycles(
                        screenshot_path=screenshot_path,
                        save_bundle=save_bundle_opt,
                        save_blend=save_blend_opt,
                        color_by=color_by_opt,
                        samples=samples_opt,
                        resolution=resolution_opt,
                        fluid_surface=fluid_surface_opt,
                        transparent_bg=transparent_bg_opt,
                        apply_overlay=not no_overlay_opt,
                        blender_executable=blender_opt,
                    )
                    if rendered.get("bundle_dir"):
                        print(f"📦 Cycles scene bundle saved to: {rendered['bundle_dir']}")
                        print(f"   Render command: {rendered['render_command']}")
                    if rendered.get("saved_blend"):
                        print(f"🧱 Blender project saved to: {rendered['saved_blend']}")
                    if rendered.get("file"):
                        print(f"📸 Cycles render saved to: {rendered['file']}")
                except Exception as exc:
                    print(f"❌ Cycles preview failed: {exc}", file=sys.stderr)
                continue

            if screenshot_path is not None or is_cycles_req:
                _ = cmd_preview(
                    argparse.Namespace(
                        config_file=str(config_path),
                        with_particles=with_particles,
                        off_screen=False,
                        screenshot=screenshot_path,
                        renderer=renderer_opt,
                        samples=samples_opt,
                        resolution=resolution_opt,
                        fluid_surface=fluid_surface_opt,
                        transparent_bg=transparent_bg_opt,
                        no_overlay=no_overlay_opt,
                        save_bundle=save_bundle_opt,
                        save_blend=save_blend_opt,
                        blender=blender_opt,
                    )
                )
                continue

            cfg, rc = _load_config(config_path)
            if rc != 0 or cfg is None:
                continue

            resolved_config_path = _resolve_preview_config_path(str(config_path))
            print(f"🖼  Building configuration preview for: {resolved_config_path}")
            print("   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.")
            if with_particles:
                print("   Particle generation overlay is enabled (--with-particles).")

            rc = preview_runtime.show_or_update(
                cfg,
                resolved_config_path=resolved_config_path,
                with_particles=with_particles,
            )
            if rc == 0:
                active_output_dir = staging_output_root(resolved_config_path)
                if watch_mode:
                    out_dir = (
                        Path(watch_out).resolve()
                        if watch_out
                        else active_output_dir
                    )
                    preview_runtime.start_file_watch(
                        resolved_config_path,
                        config=cfg,
                        output_dir=out_dir,
                        with_particles=with_particles,
                    )
                    print(f"👀 Watching {resolved_config_path} for disk updates.")
                else:
                    print("ℹ️ Preview window is persistent in shell mode; run `preview` again after edits.")
            continue

        if cmd == "initialize-simulation":
            if len(parts) != 1:
                print("Usage: initialize-simulation", file=sys.stderr)
                continue
            _ = preview_runtime.initialize_simulation()
            continue

        if cmd == "continue-to-run":
            if len(parts) != 1:
                print(
                    "Usage: continue-to-run",
                    file=sys.stderr,
                )
                continue
            _ = preview_runtime.continue_to_run()
            continue

        if cmd == "replay":
            if len(parts) == 1:
                _ = preview_runtime.replay_animation()
            elif parts == ["replay", "--relaxation"]:
                _ = preview_runtime.replay_animation(relaxation=True)
            else:
                print("Usage: replay [--relaxation]", file=sys.stderr)
                continue
            continue

        if cmd == "run":
            with_animation = "--with-animation" in parts
            detach_run = "--detach" in parts
            as_json = "--json" in parts
            custom_out_dir: str | None = None
            parse_ok = True
            idx = 1
            while idx < len(parts):
                tok = parts[idx]
                if tok in {"--with-animation", "--detach", "--json"}:
                    idx += 1
                elif tok == "--output-dir":
                    if idx + 1 >= len(parts):
                        parse_ok = False
                        break
                    custom_out_dir = parts[idx + 1]
                    idx += 2
                else:
                    parse_ok = False
                    break
            if not parse_ok or (with_animation and (detach_run or custom_out_dir is not None)):
                print("Usage: run [--with-animation] [--output-dir DIR] [--detach] [--json]", file=sys.stderr)
                continue
            if config_path is None:
                print("No config loaded. Run 'load FILE' or 'generate' first.", file=sys.stderr)
                continue

            cfg, rc = _load_config(config_path)
            if rc != 0 or cfg is None:
                print(f"❌ Validation failed for {config_path}", file=sys.stderr)
                continue

            if detach_run:
                from sphinxsim.operations import Operations
                from sphinxsim.runtime.export_vtp import atomic_json

                resolved_cfg = _resolve_preview_config_path(str(config_path)).resolve()
                root = _workspace_root_for(resolved_cfg, explicit_root)
                try:
                    ops = Operations(root)
                    rel_cfg = resolved_cfg.relative_to(root).as_posix()
                    project = ops.call("project_inspect", {"config_file": rel_cfg})
                    submitted = ops.call("submit", {"config_file": rel_cfg, "project": project, "kind": "run"})
                    ref_file = root / ".sphinxsim" / "last-job.json"
                    atomic_json(ref_file, submitted["reference"])
                    last_job_ref_file = ref_file
                    active_output_dir = ops.jobs.job_path(submitted["reference"]["job_id"])
                    if preview_runtime._watch_config_path is not None:
                        preview_runtime._watch_output_dir = active_output_dir
                    if as_json:
                        print(json.dumps({"ok": True, "data": submitted}))
                    else:
                        print(f"🚀 Detached job submitted: {submitted['reference']['job_id']} (state={submitted['state']})")
                        print(f"   Reference saved to: {ref_file}")
                except Exception as exc:
                    print(f"❌ Detached run failed: {exc}", file=sys.stderr)
                continue

            if with_animation:
                resolved_config_path = _resolve_preview_config_path(str(config_path))
                print(f"🖼  Building particle-animation preview for: {resolved_config_path}")
                print("   Building C++ geometry; bounds cache fallback will be used if VTP meshes are unavailable.")
                preview_rc = preview_runtime.show_or_update(
                    cfg,
                    resolved_config_path=resolved_config_path,
                    with_particles=True,
                    force=True,
                )
                if preview_rc == 0:
                    active_output_dir = staging_output_root(resolved_config_path)
                if preview_rc == 0 and preview_runtime.initialize_simulation() == 0:
                    _ = preview_runtime.continue_to_run()
                continue

            preview_runtime._animation_output_dir = None
            preview_runtime._animation_particle_body_names = set()
            preview_runtime._animation_particle_colours = {}
            preview_runtime._animation_config = None
            preview_runtime._animation_config_path = None
            preview_runtime._animation_run_completed = False
            output_dir = (
                Path(custom_out_dir).resolve()
                if custom_out_dir is not None
                else staging_output_root(config_path)
            )
            active_output_dir = output_dir
            if preview_runtime._watch_config_path is not None:
                preview_runtime._watch_output_dir = active_output_dir

            from sphinxsim.visualization.native_worker import is_native_binding_module

            ndim = _config_spatial_dim(cfg)
            mock_sph: Any | None = None
            if preview_runtime.plotter is None:
                try:
                    loaded_sph = load_sphinxsys_core_nd(ndim)
                except ImportError:
                    _ = cmd_run(
                        argparse.Namespace(
                            config_file=str(config_path),
                            output_dir=str(output_dir) if custom_out_dir else None,
                            trial_root=str(
                                _workspace_root_for(config_path, explicit_root)
                            ),
                        )
                    )
                    continue
                if not is_native_binding_module(loaded_sph):
                    mock_sph = loaded_sph

            if mock_sph is not None:
                try:
                    shell_sim = mock_sph.SPHSimulation(str(config_path))
                    output_dir.mkdir(exist_ok=True, parents=True)
                    shell_sim.resetOutputRoot(str(output_dir))
                    print(f"📁 Now, the output folder is changed to: {output_dir}")

                    shell_sim.buildGeometries()
                    print("✅ Geometries built")
                    shell_sim.generateParticles()
                    print("✅ Particles generated")
                    shell_sim.buildSimulation()
                    print("✅ Simulation built")
                    shell_sim.initializeSimulation()
                    print("✅ Simulation initialized")
                    print("\n🚀 Running simulation...")
                    shell_sim.run()
                    print("✅ Simulation completed successfully!")
                except Exception as exc:
                    print(f"❌ Run failed: {exc}", file=sys.stderr)
                continue

            # Run C++ simulation in an isolated subprocess so native exit(1)
            # or crashes cannot terminate sphinxsim shell (and to avoid C++
            # IOEnvironment state leakage across runs).
            resolved_config_path = _resolve_preview_config_path(str(config_path)).resolve()
            if preview_runtime.plotter is not None:
                print(
                    "ℹ️ Running simulation in isolated subprocess (persistent preview is active).",
                    flush=True,
                )
            process: subprocess.Popen[bytes] | None = None
            try:
                env = os.environ.copy()
                env.setdefault("PYTHONUNBUFFERED", "1")
                root_str = str(PROJECT_ROOT.resolve())
                existing_pp = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = (
                    f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
                )
                run_cmd = [sys.executable, "-m", "sphinxsim", "run", str(resolved_config_path)]
                if custom_out_dir is not None:
                    run_cmd.extend(["--output-dir", str(output_dir)])
                if config_path is not None:
                    run_cmd.extend(
                        [
                            "--trial-root",
                            str(_workspace_root_for(resolved_config_path, explicit_root)),
                        ]
                    )
                process = subprocess.Popen(
                    run_cmd,
                    cwd=str(resolved_config_path.parent),
                    env=env,
                )
                while True:
                    preview_runtime.pump_ui_events()
                    return_code = process.poll()
                    if return_code is not None:
                        break
                    if preview_runtime._shell_exit_requested:
                        process.terminate()
                        try:
                            process.wait(timeout=2.0)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        print("\n⚠️ Simulation interrupted.")
                        break
                    time.sleep(0.05)
                if return_code is not None and return_code != 0:
                    print(f"❌ Run failed with exit code {return_code}", file=sys.stderr)
            except KeyboardInterrupt:
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        process.kill()
                print("\n⚠️ Simulation interrupted.", file=sys.stderr)
            except Exception as exc:
                print(f"❌ Run failed: {exc}", file=sys.stderr)
            continue

        if cmd == "results":
            if config_path is None and not any(not tok.startswith("-") and tok.endswith(".json") for tok in parts[1:]):
                print("No config loaded. Run 'load FILE' or pass a config file.", file=sys.stderr)
                continue
            sub_args = ["results"]
            has_cfg = any(
                idx == 1 and not tok.startswith("-")
                for idx, tok in enumerate(parts[1:], start=1)
            )
            if not has_cfg and config_path is not None:
                sub_args.append(str(_resolve_preview_config_path(str(config_path)).resolve()))
            sub_args.extend(parts[1:])
            if "--output-dir" not in parts:
                default_out = active_output_dir or staging_output_root(config_path)
                sub_args.extend(["--output-dir", str(default_out)])
            if "--json" in parts and "--root" not in parts:
                try:
                    cfg_for_root = config_path or Path(sub_args[1])
                    out_idx = sub_args.index("--output-dir") + 1
                    if out_idx < len(sub_args):
                        out_path = Path(sub_args[out_idx]).resolve()
                        common = Path(os.path.commonpath([str(cfg_for_root.resolve().parent), str(out_path)]))
                        sub_args.extend(["--root", str(explicit_root or common)])
                except (IndexError, ValueError, OSError):
                    if explicit_root:
                        sub_args.extend(["--root", str(explicit_root)])
            _ = _safe_cli_call(sub_args)
            continue

        if cmd == "plot":
            output_dir = active_output_dir or staging_output_root(config_path)
            parse_ok = True
            idx = 1
            while idx < len(parts):
                if parts[idx] == "--output-dir" and idx + 1 < len(parts):
                    output_dir = Path(parts[idx + 1]).resolve()
                    idx += 2
                else:
                    parse_ok = False
                    break
            if not parse_ok:
                print("Usage: plot [--output-dir DIR]", file=sys.stderr)
                continue
            try:
                preview_runtime.show_time_series(output_dir)
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                print(f"❌ Could not display time-series plots: {exc}", file=sys.stderr)
            else:
                print(f"📈 Showing recorded time series from: {output_dir}")
            continue

        if cmd == "job":
            if len(parts) < 2:
                print("Usage: job <status|logs|wait|continue|cancel|results> [REF_JSON] [--timeout S] [--json]", file=sys.stderr)
                continue
            action = parts[1]
            rest = list(parts[2:])
            root = _workspace_root_for(config_path, explicit_root)
            # Identify positional ref file (ignoring flag values like --timeout 30)
            has_ref = False
            skip_next = False
            for tok in rest:
                if skip_next:
                    skip_next = False
                    continue
                if tok in {"--timeout", "--root"}:
                    skip_next = True
                    continue
                if not tok.startswith("-"):
                    has_ref = True
                    break
            if not has_ref:
                candidate_ref = last_job_ref_file or (root / ".sphinxsim" / "last-job.json")
                if not candidate_ref.is_file():
                    print("No job reference specified and no recent detached job found.", file=sys.stderr)
                    continue
                rest.insert(0, str(candidate_ref))
            if "--root" not in rest:
                rest.extend(["--root", str(root)])
            _ = _safe_cli_call(["job", action, *rest])
            continue

        if cmd in {"capabilities", "compile", "geometry", "project"}:
            sub_args = [cmd, *parts[1:]]
            if cmd == "project" and len(parts) == 1 and config_path is not None:
                root = _workspace_root_for(config_path, explicit_root)
                try:
                    rel = _resolve_preview_config_path(str(config_path)).resolve().relative_to(root).as_posix()
                    sub_args = ["project", rel, "--root", str(root)]
                except ValueError:
                    pass
            _ = _safe_cli_call(sub_args)
            continue

        if cmd == "agent":
            if len(parts) < 2:
                print(
                    "Usage: agent <start|status|approve|resume|cancel|report|promote|preview|extractor> ...",
                    file=sys.stderr,
                )
                continue
            if parts[1] == "preview":
                wf_args = [tok for tok in parts[2:] if not tok.startswith("-")]
                ws_dir = Path(PROJECT_ROOT / ".build-temp" / "agent")
                if "--workspace" in parts:
                    w_idx = parts.index("--workspace")
                    if w_idx + 1 < len(parts):
                        ws_dir = Path(parts[w_idx + 1]).resolve()
                if not wf_args:
                    print("Usage: agent [--workspace DIR] preview WORKFLOW_ID", file=sys.stderr)
                    continue
                try:
                    _ = preview_runtime.observe_agent_workflow(ws_dir, wf_args[0])
                    print(f"🖼  Preview window is following Agent workflow {wf_args[0]}.")
                except Exception as exc:
                    print(f"Error opening agent preview: {exc}", file=sys.stderr)
                continue
            sub_args = ["agent", *parts[1:]]
            # Allow `agent promote <workflow_id>` to default target to active config_path
            if "promote" in parts[1:]:
                p_idx = parts.index("promote")
                pos_after = [tok for tok in parts[p_idx + 1:] if not tok.startswith("-")]
                if len(pos_after) == 1 and config_path is not None:
                    sub_args.append(str(_resolve_preview_config_path(str(config_path)).resolve()))
            rc_agent = _safe_cli_call(sub_args)
            if rc_agent == 0 and "promote" in parts[1:] and preview_runtime._watch_config_path is not None:
                preview_runtime.check_watched_files()
            continue

        if cmd == "rl":
            if len(parts) < 2:
                print(
                    "Usage: rl <init|info|check-env|reset|step|rollout|close> [--json] ...",
                    file=sys.stderr,
                )
                continue
            rl_sub = parts[1].lower()
            as_json = "--json" in parts[2:]

            if rl_sub == "check-env":
                sub_args = ["rl", "check-env", *parts[2:]]
                if "--config" not in parts[2:] and config_path is not None:
                    sub_args.extend(["--config", str(_resolve_preview_config_path(str(config_path)).resolve())])
                _ = _safe_cli_call(sub_args)
                continue

            if rl_sub == "close":
                if shell_rl_env is not None:
                    shell_rl_env.close()
                    shell_rl_env = None
                shell_rl_episode = 0
                if as_json:
                    print(json.dumps({"ok": True, "data": {"closed": True}}))
                else:
                    print("🛑 RL environment closed.")
                continue

            if rl_sub == "init":
                backend_opt = "auto"
                ws_opt: str | None = None
                spec_pos: list[str] = []
                idx_r = 2
                parse_err = False
                while idx_r < len(parts):
                    tok = parts[idx_r]
                    if tok == "--json":
                        idx_r += 1
                    elif tok == "--backend" and idx_r + 1 < len(parts):
                        backend_opt = parts[idx_r + 1]
                        idx_r += 2
                    elif tok == "--workspace" and idx_r + 1 < len(parts):
                        ws_opt = parts[idx_r + 1]
                        idx_r += 2
                    elif tok.startswith("-"):
                        parse_err = True
                        break
                    else:
                        spec_pos.append(tok)
                        idx_r += 1
                if parse_err or len(spec_pos) > 1 or backend_opt not in {"mock", "native", "auto"}:
                    print(
                        "Usage: rl init [SPEC_JSON] [--backend mock|native|auto] [--workspace DIR] [--json]",
                        file=sys.stderr,
                    )
                    continue
                try:
                    from sphinxsim.rl import (
                        GymEnvSpec,
                        SPHinXsimGymEnv,
                        default_sloshing_suppression_env_spec,
                    )

                    if shell_rl_env is not None:
                        shell_rl_env.close()
                        shell_rl_env = None
                    root = _workspace_root_for(config_path, explicit_root)
                    rl_ws = Path(ws_opt).resolve() if ws_opt else (root / ".build-temp" / "shell_rl")
                    if spec_pos:
                        raw_spec = json.loads(_shell_resolve_config_path(spec_pos[0]).read_text(encoding="utf-8"))
                        if isinstance(raw_spec, dict) and "env" in raw_spec and raw_spec.get("workflow_kind") == "rl":
                            raw_spec = raw_spec["env"]
                        env_spec = GymEnvSpec.model_validate(raw_spec)
                    else:
                        env_spec = default_sloshing_suppression_env_spec()

                    cfg_for_env = (
                        _resolve_preview_config_path(str(config_path)).resolve()
                        if config_path is not None
                        else None
                    )
                    shell_rl_env = SPHinXsimGymEnv(
                        env_spec,
                        config_path=cfg_for_env,
                        backend=backend_opt,
                        work_root=rl_ws,
                    )
                    shell_rl_episode = 0
                    info_payload = {
                        "env_id": env_spec.env_id,
                        "fingerprint": env_spec.fingerprint,
                        "backend": backend_opt,
                        "workspace": str(rl_ws),
                        "action_dim": int(shell_rl_env.action_space.shape[0]),
                        "observation_dim": int(shell_rl_env.observation_space.shape[0]),
                        "actuators": [a.actuator_id for a in env_spec.actuators],
                        "observations": [o.channel_id for o in env_spec.observations],
                    }
                    if as_json:
                        print(json.dumps({"ok": True, "data": info_payload}))
                    else:
                        print(
                            f"🎮 Initialized Gymnasium Env '{env_spec.env_id}' "
                            f"(backend={backend_opt}, actuators={info_payload['actuators']}, "
                            f"observations={info_payload['observations']})"
                        )
                except Exception as exc:
                    print(f"❌ rl init failed: {exc}", file=sys.stderr)
                continue

            if rl_sub == "rollout":
                pos_rollout = [
                    tok
                    for i, tok in enumerate(parts[2:], start=2)
                    if not tok.startswith("-")
                    and parts[i - 1] not in {"--backend", "--output-dir", "--seed", "--episodes"}
                ]
                if pos_rollout:
                    _ = _safe_cli_call(["rl", "rollout", *parts[2:]])
                    continue
                if shell_rl_env is None:
                    print("Usage: rl rollout POLICY_DIR [...] or initialize an active env with 'rl init' for --zero rollout.", file=sys.stderr)
                    continue
                episodes_n = 1
                seed_n = 42
                out_dir_opt: str | None = None
                idx_r = 2
                while idx_r < len(parts):
                    tok = parts[idx_r]
                    if tok == "--episodes" and idx_r + 1 < len(parts):
                        episodes_n = int(parts[idx_r + 1])
                        idx_r += 2
                    elif tok == "--seed" and idx_r + 1 < len(parts):
                        seed_n = int(parts[idx_r + 1])
                        idx_r += 2
                    elif tok == "--output-dir" and idx_r + 1 < len(parts):
                        out_dir_opt = parts[idx_r + 1]
                        idx_r += 2
                    else:
                        idx_r += 1
                try:
                    from sphinxsim.rl.trainers import evaluate_passive_zero_policy

                    rec_dir = Path(out_dir_opt).resolve() if out_dir_opt else None
                    metrics = evaluate_passive_zero_policy(
                        shell_rl_env,
                        episodes=episodes_n,
                        seed=seed_n,
                        record_output_dir=rec_dir,
                    )
                    if rec_dir is not None:
                        active_output_dir = rec_dir
                        if preview_runtime._watch_config_path is not None:
                            preview_runtime._watch_output_dir = active_output_dir
                            preview_runtime.check_watched_files()
                    payload = {
                        "policy": "zero",
                        "episodes_run": metrics.episodes_run,
                        "mean_return": metrics.mean_return,
                        "episode_returns": list(metrics.episode_returns),
                        "output_dir": str(rec_dir) if rec_dir is not None else None,
                    }
                    if as_json:
                        print(json.dumps({"ok": True, "data": payload}))
                    else:
                        print(
                            f"🏆 Zero-policy rollout ({metrics.episodes_run} ep): "
                            f"mean_return={metrics.mean_return:.6g}"
                        )
                except Exception as exc:
                    print(f"❌ rl rollout failed: {exc}", file=sys.stderr)
                continue

            if shell_rl_env is None:
                print("No active RL environment. Run 'rl init' first.", file=sys.stderr)
                continue

            if rl_sub == "info":
                env_spec = shell_rl_env.spec_model
                payload = {
                    "env_id": env_spec.env_id,
                    "description": env_spec.description,
                    "fingerprint": env_spec.fingerprint,
                    "episode": env_spec.episode.model_dump(mode="json"),
                    "action_space": {
                        "shape": list(shell_rl_env.action_space.shape),
                        "channels": [a.model_dump(mode="json") for a in env_spec.actuators],
                    },
                    "observation_space": {
                        "shape": list(shell_rl_env.observation_space.shape),
                        "channels": [o.model_dump(mode="json") for o in env_spec.observations],
                    },
                    "reward": env_spec.reward.model_dump(mode="json"),
                }
                if as_json:
                    print(json.dumps({"ok": True, "data": payload}))
                else:
                    print(f"Environment: {env_spec.env_id} (fingerprint={env_spec.fingerprint[:12]})")
                    print(
                        f"  Horizon: max_steps={env_spec.episode.max_steps}, "
                        f"action_dt={env_spec.episode.action_dt:g}s"
                    )
                    print(
                        "  Actuators: "
                        + ", ".join(
                            f"{a.actuator_id} [{a.lower_bound:g}, {a.upper_bound:g}] {a.unit}"
                            for a in env_spec.actuators
                        )
                    )
                    print(
                        "  Observations: "
                        + ", ".join(f"{o.channel_id} ({o.kind.value})" for o in env_spec.observations)
                    )
                continue

            if rl_sub == "reset":
                seed_val: int | None = None
                out_dir_reset: str | None = None
                idx_r = 2
                while idx_r < len(parts):
                    tok = parts[idx_r]
                    if tok == "--seed" and idx_r + 1 < len(parts):
                        seed_val = int(parts[idx_r + 1])
                        idx_r += 2
                    elif tok == "--output-dir" and idx_r + 1 < len(parts):
                        out_dir_reset = parts[idx_r + 1]
                        idx_r += 2
                    else:
                        idx_r += 1
                try:
                    opts = (
                        {"record_output_dir": str(Path(out_dir_reset).resolve())}
                        if out_dir_reset
                        else None
                    )
                    obs, r_info = shell_rl_env.reset(seed=seed_val, options=opts)
                    shell_rl_episode += 1
                    if shell_rl_env._last_record_dir is not None:
                        active_output_dir = shell_rl_env._last_record_dir
                        if preview_runtime._watch_config_path is not None:
                            preview_runtime._watch_output_dir = active_output_dir
                            preview_runtime.check_watched_files()
                    data = {
                        "episode": shell_rl_episode,
                        "observation": [float(x) for x in obs],
                        "info": r_info,
                    }
                    if as_json:
                        print(json.dumps({"ok": True, "data": data}))
                    else:
                        print(
                            f"🔄 Episode {shell_rl_episode} reset -> "
                            f"obs={[round(float(x), 6) for x in obs]}"
                        )
                except Exception as exc:
                    print(f"❌ rl reset failed: {exc}", file=sys.stderr)
                continue

            if rl_sub == "step":
                use_random = "--random" in parts[2:]
                use_zero = "--zero" in parts[2:]
                num_tokens = [tok for tok in parts[2:] if tok not in {"--json", "--random", "--zero"}]
                try:
                    act_dim = int(shell_rl_env.action_space.shape[0])
                    if use_random:
                        act_vec = shell_rl_env.action_space.sample()
                    elif use_zero:
                        act_vec = [0.0] * act_dim
                    else:
                        if len(num_tokens) != act_dim:
                            print(
                                f"Usage: rl step <{act_dim} normalized values in [-1, 1]> | --random | --zero [--json]",
                                file=sys.stderr,
                            )
                            continue
                        act_vec = [float(tok) for tok in num_tokens]
                    obs, reward, terminated, truncated, s_info = shell_rl_env.step(act_vec)
                    if shell_rl_env._last_record_dir is not None:
                        active_output_dir = shell_rl_env._last_record_dir
                        if preview_runtime._watch_config_path is not None:
                            preview_runtime._watch_output_dir = active_output_dir
                            preview_runtime.check_watched_files()
                    data = {
                        "observation": [float(x) for x in obs],
                        "reward": reward,
                        "terminated": terminated,
                        "truncated": truncated,
                        "info": s_info,
                    }
                    if as_json:
                        print(json.dumps({"ok": True, "data": data}))
                    else:
                        print(
                            f"⏭  Step {s_info['step_count']} (t={s_info['physical_time']:g}s): "
                            f"reward={reward:.6g}, obs={[round(float(x), 6) for x in obs]}, "
                            f"terminated={terminated}, truncated={truncated}"
                        )
                        print(f"   physical_action={s_info['physical_action']}")
                except Exception as exc:
                    print(f"❌ rl step failed: {exc}", file=sys.stderr)
                continue

            print(
                f"Unknown rl subcommand: {rl_sub}. Expected init, info, check-env, reset, step, rollout, or close.",
                file=sys.stderr,
            )
            continue

        print(f"Unknown command: {cmd}. Type 'help' for commands.", file=sys.stderr)

# ---------------------------------------------------------------------------
# Standalone chatbot launcher
# ---------------------------------------------------------------------------


def cmd_chatbot(args: argparse.Namespace) -> int:
    """Launch the independent standalone Chainlit chatbot."""
    try:
        from sphinxsim.ui.chatbot.application import (
            ChatbotDependencyError,
            launch_chatbot,
        )
        kwargs: dict[str, Any] = {
            "host": args.host,
            "port": args.port,
            "headless": args.headless,
            "watch": args.watch,
        }
        theme = getattr(args, "theme", None)
        if theme is not None:
            kwargs["theme"] = theme
        return launch_chatbot(**kwargs)
    except (ImportError, ChatbotDependencyError) as exc:
        print(
            "The chatbot requires Chainlit. Install the chatbot extra and try "
            "again: pip install -e .[chatbot]",
            file=sys.stderr,
        )
        print(f"Import detail: {exc}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def cmd_workbench(args: argparse.Namespace) -> int:
    """Open the unified Qt/PyVista/Chainlit workbench."""
    try:
        import importlib.util
        if importlib.util.find_spec("chainlit") is None:
            raise ImportError("Install sphinxsim[chatbot,visualization] to use the workbench.")
        from sphinxsim.ui.workbench.window import launch_workbench
        return launch_workbench(
            PROJECT_ROOT,
            args.workspace,
            args.config_file,
            theme=getattr(args, "theme", None),
        )
    except (ImportError, ValueError, OSError) as exc:
        print(f"Workbench could not start: {exc}", file=sys.stderr)
        return 1

COMPLETION_SCRIPTS = {
    "bash": """_sphinxsim_completion() {
    local cur opts
    COMPREPLY=()
    cur="${COMP_WORDS[COMP_CWORD]}"
    opts="templates init restore generate validate update ask run results preview explore shell agent rl capabilities compile geometry project job desktop mcp --help --version --generate-completion"
    COMPREPLY=( $(compgen -W "${opts}" -- ${cur}) )
    return 0
}
complete -F _sphinxsim_completion sphinxsim""",

    "zsh": """#compdef sphinxsim
_sphinxsim() {
    local -a subcmds
    subcmds=(
        'templates:List verified 2D and 3D reference templates'
        'init:Initialize a JSON config and assets from a template'
        'restore:Atomically restore a JSON config from its .bak backup'
        'generate:Generate a simulation config from a natural-language description'
        'validate:Validate a JSON simulation config against the schema'
        'update:Update an existing simulation config from an instruction'
        'ask:Run an agentic turn over SPHinXsim CLI operations'
        'run:Run a simulation from a JSON config file'
        'results:Summarize VTP frames, .dat time series, and quality checks'
        'preview:Render an interactive geometry/BC preview of a JSON config file'
        'explore:Ask schema/functionality questions using LLM'
        'shell:Interactive shell for config workflow'
        'agent:Manage durable AgentCAE calibration workflows'
        'capabilities:Inspect schema and native routing evidence'
        'compile:Compile quantities into native configuration'
        'geometry:Generate verified CAD geometry'
        'project:Inspect project inputs'
        'job:Query or control an explicit job'
        'desktop:Serve or operate the native application'
        'mcp:Serve native operations over MCP stdio'
    )
    _describe 'sphinxsim commands' subcmds
}
_sphinxsim "$@" """,

    "fish": """complete -c sphinxsim -f -a "templates" -d "List reference templates"
complete -c sphinxsim -f -a "init" -d "Initialize config from template"
complete -c sphinxsim -f -a "restore" -d "Restore config from .bak backup"
complete -c sphinxsim -f -a "generate" -d "Generate simulation config"
complete -c sphinxsim -f -a "validate" -d "Validate JSON simulation config"
complete -c sphinxsim -f -a "update" -d "Update existing simulation config"
complete -c sphinxsim -f -a "ask" -d "Run agentic CLI turn"
complete -c sphinxsim -f -a "run" -d "Run simulation from JSON config"
complete -c sphinxsim -f -a "results" -d "Summarize simulation results"
complete -c sphinxsim -f -a "preview" -d "Render interactive geometry/BC preview"
complete -c sphinxsim -f -a "explore" -d "Ask schema/functionality questions"
complete -c sphinxsim -f -a "shell" -d "Interactive shell workflow"
complete -c sphinxsim -f -a "agent capabilities compile geometry project job desktop mcp" -d "Native application operations" """
}


class GenerateCompletionAction(argparse.Action):
    """Custom argparse action to print shell auto-completion scripts and exit."""
    def __call__(self, parser, namespace, values, option_string=None):
        shell = values.lower()
        if shell in COMPLETION_SCRIPTS:
            print(COMPLETION_SCRIPTS[shell].strip())
        parser.exit(0)

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sphinxsim",
        description="Python UI for the SPHinXsys multi-physics C++ library.",
    )
    parser.add_argument("--version", action="version", version=f"sphinxsim {__version__}")

    parser.add_argument(
        "--generate-completion",
        choices=["bash", "zsh", "fish"],
        action=GenerateCompletionAction,
        help="Generate shell auto-completion script for bash, zsh, or fish.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    workbench = subparsers.add_parser("workbench", help="Open JSON editor, Preview and Chainlit in one desktop window.")
    workbench.add_argument("config_file", nargs="?", type=Path, help="JSON to edit; defaults to a workspace copy of the column-collapse demo.")
    workbench.add_argument("--workspace", type=Path, default=PROJECT_ROOT / ".build-temp" / "workbench")
    workbench.add_argument("--theme", choices=("light", "dark"), default=None, help="Initial UI theme (defaults to SPHINXSIM_THEME or dark).")
    workbench.set_defaults(func=cmd_workbench)

    # templates
    tmpl = subparsers.add_parser(
        "templates",
        help="List verified 2D and 3D reference simulation templates.",
    )
    tmpl.set_defaults(func=cmd_templates)

    # init
    init_p = subparsers.add_parser(
        "init",
        help="Initialize a new JSON config (and referenced assets) from a verified template.",
    )
    init_p.add_argument("template", help="Template identifier (e.g. 2d/column_collapse or 3d/fuel_tank).")
    init_p.add_argument("config_file", help="Destination JSON configuration file path.")
    init_p.add_argument("--overwrite", action="store_true", help="Overwrite destination if it exists.")
    init_p.set_defaults(func=cmd_init)

    # restore
    rest_p = subparsers.add_parser(
        "restore",
        help="Restore a JSON config file atomically from its .bak backup.",
    )
    rest_p.add_argument("config_file", nargs="?", default="config.json", help="Path to JSON config file.")
    rest_p.add_argument("--dry-run", action="store_true", help="Preview restoration diff without writing.")
    rest_p.set_defaults(func=cmd_restore)

    def _add_cycles_render_options(target_parser: argparse.ArgumentParser) -> None:
        target_parser.add_argument(
            "--renderer",
            choices=["vtk", "cycles"],
            default="vtk",
            help="Off-screen rendering backend: 'vtk' (PyVista, default) or 'cycles' (Blender Cycles ray tracer).",
        )
        target_parser.add_argument(
            "--samples",
            type=int,
            default=64,
            help="Ray-tracing sample count per pixel for --renderer cycles (default: 64).",
        )
        target_parser.add_argument(
            "--resolution",
            default=None,
            metavar="WxH",
            help="Output image resolution for Cycles renders, e.g. 1920x1080 (default: 1600x900).",
        )
        target_parser.add_argument(
            "--fluid-surface",
            action="store_true",
            help="Reconstruct smooth refractive fluid meshes via Blender Geometry Nodes for fluid_bodies.",
        )
        target_parser.add_argument(
            "--transparent-bg",
            action="store_true",
            help="Render Cycles output with a transparent alpha background and ground shadow catcher.",
        )
        target_parser.add_argument(
            "--no-overlay",
            action="store_true",
            help="Omit the 2D scientific HUD (colorbar, timestamp, and legend) on Cycles PNG outputs.",
        )
        target_parser.add_argument(
            "--save-bundle",
            default=None,
            metavar="DIR",
            help="Export a portable Cycles Scene Bundle (scene.json + .bin buffers) to DIR without requiring Blender.",
        )
        target_parser.add_argument(
            "--save-blend",
            default=None,
            metavar="FILE",
            help="Save the constructed Blender project to FILE (.blend) via the Cycles worker.",
        )
        target_parser.add_argument(
            "--blender",
            default=None,
            metavar="PATH",
            help="Explicit Blender executable path (overrides SPHINXSIM_BLENDER_EXECUTABLE and PATH).",
        )

    # results
    res_p = subparsers.add_parser(
        "results",
        help="Summarize VTP frames, observer/energy .dat series, and quality checks for a run.",
    )
    res_p.add_argument("config_file", nargs="?", default="config.json", help="Path to JSON config file.")
    res_p.add_argument(
        "--output-dir",
        default=None,
        metavar="DIR",
        help="Simulation output root (defaults to the config workspace's .sphinxsim/staging).",
    )
    res_p.add_argument(
        "--screenshot",
        "-s",
        default=None,
        help="Render an off-screen PNG screenshot of the selected solver frames.",
    )
    res_p.add_argument(
        "--sequence-dir",
        default=None,
        metavar="DIR",
        help="Render all selected frames into DIR (implies --frame all; supports VTK or Cycles).",
    )
    res_p.add_argument(
        "--video",
        default=None,
        metavar="FILE",
        help="Render all frames and encode them into FILE with ffmpeg (implies --frame all; supports VTK or Cycles).",
    )
    res_p.add_argument(
        "--fps",
        type=float,
        default=30.0,
        metavar="RATE",
        help="Frames per second for --video (default: 30).",
    )
    res_p.add_argument(
        "--ffmpeg",
        default=None,
        metavar="PATH",
        help="Explicit ffmpeg executable for --video.",
    )
    res_p.add_argument(
        "--plot-time-series",
        nargs="?",
        const="auto",
        default=None,
        metavar="FILE",
        help="Plot recorded .dat series to a PNG (default: <output-dir>/time_series.png).",
    )
    res_p.add_argument(
        "--color-by",
        default=None,
        help="Point-data scalar or vector field name to color particles by when rendering.",
    )
    res_p.add_argument(
        "--frame",
        default="latest",
        help="Select 'latest' (default), 'first', 'all' (animation sequence), or a 0-based/negative frame index.",
    )
    _add_cycles_render_options(res_p)
    res_p.set_defaults(func=cmd_results)

    # ask
    ask_p = subparsers.add_parser(
        "ask",
        help="Run an agentic turn grounded on SPHinXsim CLI operations and JSON configs.",
    )
    ask_p.add_argument("prompt", help="Natural-language simulation or analysis request.")
    ask_p.add_argument("-c", "--config", default=None, help="Active JSON configuration file.")
    ask_p.add_argument("--output-dir", default=None, help="Active simulation output directory.")
    ask_p.add_argument("--root", default=None, help="Explicit workspace root.")
    ask_p.add_argument("--dry-run", action="store_true", help="Request dry-run previews without modifying files.")
    ask_p.add_argument("--json", action="store_true", help="Emit structured JSON output.")
    ask_p.set_defaults(func=cmd_ask)

    # generate
    gen = subparsers.add_parser(
        "generate",
        help="Generate a simulation config from a natural-language description.",
    )
    gen.add_argument("description", help="Natural-language simulation description.")
    gen.add_argument(
        "-o", "--output", metavar="FILE", default=None, help="Write JSON config to FILE instead of stdout."
    )
    gen.set_defaults(func=cmd_generate)

    # validate
    val = subparsers.add_parser(
        "validate", help="Validate a JSON simulation config against the schema."
    )
    val.add_argument("config_file", nargs='?', default="config.json", help="Path to JSON config file.")
    val.set_defaults(func=cmd_validate)

    # update
    upd = subparsers.add_parser(
        "update",
        help="Update an existing simulation config from a natural-language instruction.",
    )
    upd.add_argument("config_file", help="Path to an existing JSON config file.")
    upd.add_argument("description", help="Natural-language update instruction.")
    upd.add_argument(
        "-o",
        "--output",
        metavar="FILE",
        default=None,
        help="Write updated JSON to FILE instead of updating in place.",
    )
    upd.add_argument(
        "--patch-mode",
        action="store_true",
        help="Use operation-based patch updates (provider must support update_patch()).",
    )
    upd.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview patch-mode results without writing output file.",
    )
    upd.add_argument(
        "--strict",
        choices=["true", "false"],
        default="true",
        help="Strict patch application behavior for --patch-mode (default: true).",
    )
    upd.set_defaults(func=cmd_update)

    # run
    run = subparsers.add_parser("run", help="Run a simulation from a JSON config file.")
    run.add_argument("config_file", nargs='?', default="config.json", help="Path to JSON config file.")
    run.add_argument(
        "--output-dir",
        default=None,
        metavar="DIR",
        help="Write simulation artifacts under DIR instead of the workspace staging root.",
    )
    run.add_argument(
        "--trial-root",
        default=None,
        help=argparse.SUPPRESS,
    )
    run.set_defaults(func=cmd_run)

    # preview
    prev = subparsers.add_parser(
        "preview",
        help="Render an interactive geometry/BC preview of a JSON config file.",
    )
    prev.add_argument(
        "config_file",
        nargs="?",
        default="config.json",
        help="Path to JSON config file.",
    )
    prev.add_argument(
        "--with-particles",
        action="store_true",
        help="Also run particle generation and overlay the latest generated particles per body.",
    )
    prev.add_argument(
        "--trial-root",
        default=None,
        help=argparse.SUPPRESS,
    )
    prev.add_argument(
        "--off-screen",
        action="store_true",
        help="Render off-screen (no window). Useful for automated testing.",
    )
    prev.add_argument(
        "--screenshot",
        "-s",
        default=None,
        help="Save a screenshot to this file path instead of opening an interactive window.",
    )
    prev.add_argument(
        "--watch",
        action="store_true",
        help="Watch config.json (and --watch-output-dir) on disk and refresh automatically.",
    )
    prev.add_argument(
        "--watch-output-dir",
        default=None,
        metavar="DIR",
        help="Optional VTP output directory to stream into a --watch preview window.",
    )
    prev.add_argument(
        "--theme",
        choices=("light", "dark"),
        default=None,
        help="Initial UI theme (defaults to SPHINXSIM_THEME or dark).",
    )
    _add_cycles_render_options(prev)
    prev.set_defaults(func=cmd_preview)

    # explore
    exp = subparsers.add_parser(
        "explore",
        help="Ask schema/functionality questions using the configured LLM provider.",
    )
    exp.add_argument("question", help="Question about the simulator schema or functionality.")
    exp.set_defaults(func=cmd_explore)

    # shell
    shell = subparsers.add_parser(
        "shell",
        help="Interactive shell for config load/modify/validate workflow.",
    )
    shell.add_argument("config_file", nargs="?", default=None, help="Optional JSON config file to load on startup.")
    shell.add_argument("--root", default=None, help="Optional workspace root for structured operations.")
    shell.set_defaults(func=cmd_shell)

    from sphinxsim.agent_cli import configure_agent_parser
    configure_agent_parser(subparsers, PROJECT_ROOT)

    from sphinxsim.rl.cli import configure_rl_parser
    configure_rl_parser(subparsers, PROJECT_ROOT)

    from sphinxsim.commands import register
    register(subparsers)
    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _parse_shell_ai_cli_style(text: str) -> list[str] | None:
    """Translate slash-prefixed shell commands to the shell command parser.

    Examples:
        /generate water dam break simulation cfg.json -> ["generate", "water dam break simulation", "cfg.json"]
        /update simulate for 2 s -> ["update", "simulate for 2 s"]
    """
    if not text:
        return None

    stripped = text.strip()
    if not stripped.startswith("/"):
        return None

    parts = _split_shell_command(stripped)
    if not parts:
        return None

    command = parts[0][1:]
    valid_commands = {
        "load", "templates", "init", "restore", "undo", "generate", "validate", "update", "run",
        "preview", "results", "plot", "capabilities", "compile", "geometry", "project",
        "job", "agent", "rl", "ask", "initialize-simulation", "continue-to-run",
        "replay", "explore", "shell",
    }
    if command not in valid_commands:
        return None

    if command in {"generate", "update", "explore"}:
        if len(parts) < 2:
            return [command]
        if command == "generate":
            if len(parts) == 2:
                return [command, parts[1]]
            return [command, " ".join(parts[1:-1]), parts[-1]]
        if command == "update":
            return [command, " ".join(parts[1:])]
        return [command, " ".join(parts[1:])]

    return [command] + parts[1:]


def main(argv: list[str] | None = None, *, publish_json=None) -> int:
    """Entry point for the ``sphinxsim`` CLI."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if publish_json is not None:
        if not callable(publish_json) or not getattr(args, "request", None):
            parser.error("The trusted publisher hook requires a frozen --request execution")
        args.publish_json = publish_json
    if args.command in ("run", "preview") and not args.request and args.config_file is None:
        args.config_file = "config.json"
    structured = any(getattr(args, key, None) for key in ("json", "detach", "request", "root", "output", "submission_id"))
    policy_changed = any(getattr(args, key, default) != default for key, default in
                         (("lease_seconds", 600), ("refresh_seconds", 10), ("wall_seconds", 3600)))
    if args.command in ("validate", "run", "preview", "templates", "init", "restore", "results") and (structured or policy_changed):
        if args.command == "results" and getattr(args, "output_dir", None) is None:
            result_config = _resolve_preview_config_path(args.config_file)
            args.output_dir = str(
                _workspace_root_for(result_config, getattr(args, "root", None))
                / ".sphinxsim"
                / "staging"
            )
        from sphinxsim.commands import execute
        return execute(args)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
