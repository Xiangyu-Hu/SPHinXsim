"""Isolated worker subprocess for native C++ SPHinXsys geometry and solver calls.

SPHinXsys C++ routines invoke ``exit(1)`` (or abort) on fatal configuration,
mesh, or solver errors. Running ``GeometryBuilder`` and ``SPHSimulation`` in a
child process prevents native exits or crashes from terminating ``sphinxsim shell``
or an interactive preview window.
"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType
from typing import Any, Callable


_NATIVE_SUFFIXES = {".pyd", ".so", ".dylib"}


def is_native_binding_module(mod: Any) -> bool:
    """Return True when *mod* is a compiled native C++ extension (not a test mock)."""
    if os.environ.get("SPHINXSIM_IN_NATIVE_WORKER") == "1":
        return False
    if not isinstance(mod, ModuleType):
        return False
    mod_file = getattr(mod, "__file__", None)
    if not mod_file:
        return False
    try:
        return Path(mod_file).suffix.lower() in _NATIVE_SUFFIXES
    except OSError:
        return False


def _deserialize_bounds(
    raw: dict[str, Any] | None,
) -> dict[str, tuple[list[float], list[float]]] | None:
    if raw is None or not isinstance(raw, dict):
        return None
    out: dict[str, tuple[list[float], list[float]]] = {}
    for name, pair in raw.items():
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            out[str(name)] = (
                [float(v) for v in pair[0]],
                [float(v) for v in pair[1]],
            )
    return out


class _NativeWorkerClient:
    """Manage a stateful native worker subprocess over stdin + atomic response files."""

    def __init__(self, *, project_root: Path, working_dir: Path) -> None:
        self._lock = threading.Lock()
        self._req_id = 0
        self._recent_lines: deque[str] = deque(maxlen=30)
        self._ipc_dir = Path(tempfile.mkdtemp(prefix="sphinxsim_worker_"))
        self._closed = False

        env = os.environ.copy()
        env["SPHINXSIM_IN_NATIVE_WORKER"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        root_str = str(Path(project_root).resolve())
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
        )

        cwd = str(working_dir) if working_dir.is_dir() else root_str
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "sphinxsim.visualization.native_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=cwd,
            env=env,
        )
        self._reader_thread = threading.Thread(target=self._drain_output, daemon=True)
        self._reader_thread.start()

    def _drain_output(self) -> None:
        stream = self._proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                stripped = line.rstrip("\r\n")
                if stripped:
                    self._recent_lines.append(stripped)
                sys.stdout.write(line)
                sys.stdout.flush()
        except Exception:
            pass

    def _format_crash_message(self, return_code: int) -> str:
        self._reader_thread.join(timeout=0.5)
        tail = [
            line
            for line in self._recent_lines
            if line.strip() and set(line.strip()) != {"-"}
        ][-8:]
        detail = "\n".join(tail)
        base = f"C++ simulator exited unexpectedly (exit code {return_code})"
        return f"{base}:\n{detail}" if detail else base

    def request(
        self,
        op: str,
        *,
        pump_fn: Callable[[], None] | None = None,
        **payload: Any,
    ) -> dict[str, Any]:
        with self._lock:
            if self._closed or self._proc.stdin is None:
                raise RuntimeError("C++ simulation worker is no longer running.")
            rc = self._proc.poll()
            if rc is not None:
                raise RuntimeError(self._format_crash_message(rc))

            self._req_id += 1
            response_file = self._ipc_dir / f"resp_{self._req_id}.json"
            self._recent_lines.clear()
            msg = json.dumps(
                {"op": op, "response_file": str(response_file), **payload}
            )
            try:
                self._proc.stdin.write(msg + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                rc = self._proc.poll()
                if rc is not None:
                    raise RuntimeError(self._format_crash_message(rc)) from exc
                raise RuntimeError(f"Failed to communicate with C++ worker: {exc}") from exc

            while True:
                if response_file.is_file():
                    try:
                        data = json.loads(response_file.read_text(encoding="utf-8"))
                    finally:
                        try:
                            response_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if not data.get("ok", False):
                        raise RuntimeError(data.get("error") or f"C++ operation '{op}' failed.")
                    return data

                rc = self._proc.poll()
                if rc is not None:
                    if response_file.is_file():
                        continue
                    raise RuntimeError(self._format_crash_message(rc))

                if pump_fn is not None:
                    pump_fn()
                time.sleep(0.015)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
            try:
                if proc.poll() is None and proc.stdin is not None:
                    try:
                        proc.stdin.write(json.dumps({"op": "shutdown"}) + "\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
            except Exception:
                pass
            finally:
                shutil.rmtree(self._ipc_dir, ignore_errors=True)


def run_geometry_builder_isolated(
    ndim: int,
    runtime_config_path: Path,
    vtp_output_dir: Path,
    project_root: Path,
    *,
    pump_fn: Callable[[], None] | None = None,
) -> dict[str, tuple[list[float], list[float]]] | None:
    """Build preview geometries in an isolated subprocess and return shape bounds."""
    client = _NativeWorkerClient(
        project_root=project_root,
        working_dir=runtime_config_path.parent,
    )
    try:
        resp = client.request(
            "build_geometries",
            ndim=int(ndim),
            config_path=str(runtime_config_path),
            output_dir=str(vtp_output_dir),
            pump_fn=pump_fn,
        )
        return _deserialize_bounds(resp.get("bounds"))
    finally:
        client.close()


class SubprocessSPHSimulation:
    """Out-of-process proxy matching the ``SPHSimulation`` lifecycle methods."""

    _is_subprocess_simulation = True

    def __init__(
        self,
        ndim: int,
        runtime_config_path: Path,
        vtp_output_dir: Path,
        project_root: Path,
        *,
        keep_existing: bool = False,
    ) -> None:
        self._ndim = int(ndim)
        self._runtime_config_path = Path(runtime_config_path)
        self._vtp_output_dir = Path(vtp_output_dir)
        self._project_root = Path(project_root)
        self._keep_existing = bool(keep_existing)
        self._client: _NativeWorkerClient | None = None

    def build_and_generate_particles(
        self,
    ) -> dict[str, tuple[list[float], list[float]]] | None:
        client = _NativeWorkerClient(
            project_root=self._project_root,
            working_dir=self._runtime_config_path.parent,
        )
        self._client = client
        try:
            resp = client.request(
                "generate_particles",
                ndim=self._ndim,
                config_path=str(self._runtime_config_path),
                output_dir=str(self._vtp_output_dir),
                keep_existing=self._keep_existing,
            )
            return _deserialize_bounds(resp.get("bounds"))
        except Exception:
            self.close()
            raise

    def buildSimulation(self) -> None:
        if self._client is None:
            raise RuntimeError("C++ simulation worker is not available.")
        try:
            self._client.request("build_simulation")
        except Exception:
            self.close()
            raise

    def initializeSimulation(self) -> None:
        if self._client is None:
            raise RuntimeError("C++ simulation worker is not available.")
        try:
            self._client.request("initialize_simulation")
        except Exception:
            self.close()
            raise

    def run(self) -> None:
        if self._client is None:
            raise RuntimeError("C++ simulation worker is not available.")
        try:
            self._client.request("run")
        finally:
            self.close()

    def close(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            client.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def _write_atomic_json(path: Path, payload: dict[str, Any]) -> None:
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp_path, path)


def _serialize_bounds(raw: Any) -> dict[str, list[list[float]]] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, list[list[float]]] = {}
    for name, pair in raw.items():
        lower, upper = pair
        out[str(name)] = [
            [float(v) for v in lower],
            [float(v) for v in upper],
        ]
    return out


def _worker_main() -> int:
    from sphinxsim.bindings.loader import load_sphinxsys_core_nd

    sim: Any | None = None
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError:
            continue

        op = cmd.get("op")
        if op == "shutdown":
            return 0

        response_file = Path(cmd["response_file"])
        try:
            if op == "build_geometries":
                sph = load_sphinxsys_core_nd(int(cmd["ndim"]))
                builder = sph.GeometryBuilder(
                    str(cmd["config_path"]), str(cmd["output_dir"])
                )
                builder.buildGeometries()
                try:
                    bounds = _serialize_bounds(builder.getShapeBounds())
                except Exception:
                    bounds = None
                _write_atomic_json(response_file, {"ok": True, "bounds": bounds})
            elif op == "generate_particles":
                sph = load_sphinxsys_core_nd(int(cmd["ndim"]))
                sim = sph.SPHSimulation(
                    str(cmd["config_path"]),
                    str(cmd["output_dir"]),
                    bool(cmd.get("keep_existing", False)),
                )
                sim.buildGeometries()
                sim.generateParticles()
                try:
                    bounds = _serialize_bounds(sim.getShapeBounds())
                except Exception:
                    bounds = None
                _write_atomic_json(response_file, {"ok": True, "bounds": bounds})
            elif op == "build_simulation":
                if sim is None:
                    raise RuntimeError("SPHSimulation has not been created.")
                sim.buildSimulation()
                _write_atomic_json(response_file, {"ok": True})
            elif op == "initialize_simulation":
                if sim is None:
                    raise RuntimeError("SPHSimulation has not been created.")
                sim.initializeSimulation()
                _write_atomic_json(response_file, {"ok": True})
            elif op == "run":
                if sim is None:
                    raise RuntimeError("SPHSimulation has not been created.")
                sim.run()
                _write_atomic_json(response_file, {"ok": True})
            else:
                _write_atomic_json(
                    response_file,
                    {"ok": False, "error": f"Unknown worker operation: {op}"},
                )
        except Exception as exc:
            _write_atomic_json(
                response_file,
                {"ok": False, "error": str(exc)},
            )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_worker_main())
