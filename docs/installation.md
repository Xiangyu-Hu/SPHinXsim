# Installation Guide

Building SPHinXsim from source compiles the 2D and 3D SPHinXsys pybind11 native extensions (`_sphinxsys_core_2d` and `_sphinxsys_core_3d`) and installs the Python package and CLI.

## 1. Platform Setup

Choose your platform guide for system prerequisites, `vcpkg` C++ dependencies, and build commands:

* [Linux Installation](installation-linux.md)
* [Windows Installation](installation-windows.md)
* [macOS Installation](installation-macos.md)

## 2. Python Extras Matrix

Install only the extras you need—or install the full Linux/macOS stack at once:

| Extra | Purpose | Notes |
| --- | --- | --- |
| *(base)* | Core CLI, schemas, Pydantic validation, LangGraph, MCP SDK, PySide6 | Installed automatically with `pip install -e .` |
| `visualization` | `pyvista`, `pyvistaqt`, `matplotlib`, `vtk` | Required for `sphinxsim preview`, live Qt viewport, and VTK screenshots |
| `chatbot` | `chainlit` | Required for embedded Chat in `sphinxsim workbench` |
| `cad` | `cadquery`, `vtk`, `manifold3d` | Required for `sphinxsim geometry` (data-only CAD); omit on Windows |
| `results` | `vtk`, `manifold3d` | Headless VTP inspection and mesh checks without Qt/PyVista |
| `rl` | `gymnasium` | Required for `SPHinXsimGymEnv`, `sphinxsim rl`, and AgentCAE `rl` workflows |
| `rl-sb3` | `gymnasium`, `stable-baselines3` | Adds PyTorch / Stable-Baselines3 (`sb3_ppo`, `sb3_sac`) trainers |
| `mcp` | `mcp` | Official MCP stdio SDK (also included in base dependencies) |
| `dev` | `pytest` | Required to run the Python test suite |

On **Linux and macOS**, the full recommended editable install is:

```bash
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
python3 -m pip install -v -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

On **Windows**, omit `cad` to avoid CadQuery/CasADi runtime DLL conflicts with the native SPHinXsim bindings (see [Windows Installation](installation-windows.md)):

```powershell
$env:CMAKE_ARGS='-D CMAKE_TOOLCHAIN_FILE="' + "$pwd\..\vcpkg\scripts\buildsystems\vcpkg.cmake" + '" -D CMAKE_C_COMPILER=cl -D CMAKE_CXX_COMPILER=cl'
python -m pip install -v -e ".[dev,rl,visualization]"
```

!!! tip "Controlling parallel C++ jobs & memory"
    By default (`SPHINXSIM_BUILD_JOBS=AUTO`), Ninja caps parallel C++ compile jobs based on system RAM (~2 GB per job) to prevent out-of-memory kills. Pass `CMAKE_BUILD_PARALLEL_LEVEL=4` and `-D SPHINXSIM_BUILD_JOBS=4` inside `CMAKE_ARGS` to override this explicitly.

## 3. Manual CMake & SYCL Presets

[CMakePresets.json](https://github.com/Xiangyu-Hu/SPHinXsim/blob/main/CMakePresets.json) provides preconfigured Ninja presets from the repository root:

| Preset | Platform | Purpose |
| --- | --- | --- |
| `integrated-build-release` | Linux / macOS | Release C++ libraries + Python bindings (`build-integrated/`) |
| `integrated-build-debug` | Linux / macOS | Debug C++ build (`build-integrated-debug/`) |
| `integrated-build-release-windows` | Windows | Release MSVC build (`build-integrated/`) |
| `integrated-build-debug-windows` | Windows | Debug MSVC build (`build-integrated-debug/`) |
| `sycl-cpu-binding` | Linux (oneAPI) | Release bindings with SYCL CPU backend (`icx`/`icpx`) |
| `sycl-gpu-binding` | Linux (oneAPI) | Release bindings with SYCL CUDA GPU backend (`nvptx64-nvidia-cuda`) |

When building via a preset first (`SPHINXSIM_COPY_BINDINGS_AFTER_BUILD=ON` copies the compiled extensions into `sphinxsim/bindings/native/`), install the Python layer without rebuilding C++:

```bash
CMAKE_ARGS="-D SPHINXSIM_BUILD_NATIVE=OFF" python3 -m pip install -e ".[dev,visualization]"
```

## 4. Optional Tools & Shell Completion

### Animation Video Encoding

Install `ffmpeg` to encode VTK or Blender-rendered frame sequences into MP4 video:

```bash
# Ubuntu / Debian
sudo apt-get install -y ffmpeg

# macOS (Homebrew)
brew install ffmpeg

# Windows (winget)
winget install --id Gyan.FFmpeg -e
```

Ensure `ffmpeg` is on `PATH`, or use `--ffmpeg /path/to/ffmpeg`. For PNG-only output, use `--sequence-dir DIR`; that mode does not require `ffmpeg`.

### Blender Cycles (Ray-Traced Rendering)

To enable `--renderer cycles` and the interactive **Render ▾** menu:

* Install [Blender](https://www.blender.org/) 3.6 LTS or later and ensure `blender` is on `PATH` (or set `SPHINXSIM_BLENDER_EXECUTABLE=/path/to/blender`). Blender 5+ automatically uses a detected GPU in `AUTO` mode; set `SPHINXSIM_CYCLES_DEVICE=CPU` to force CPU rendering or `GPU` to force GPU probing.
* Exporting portable Cycles scene bundles (`--save-bundle DIR`) works out of the box with base `sphinxsim` and does not require Blender or PyVista on the compute host.

See [Visualization & Cycles](visualization.md) for details.

### CLI Shell Auto-Completion

```bash
# bash
echo 'eval "$(sphinxsim --generate-completion bash)"' >> ~/.bashrc
source ~/.bashrc

# zsh (ensure compinit is loaded)
echo 'autoload -Uz compinit && compinit' >> ~/.zshrc
echo 'eval "$(sphinxsim --generate-completion zsh)"' >> ~/.zshrc
source ~/.zshrc

# fish
echo 'sphinxsim --generate-completion fish | source' >> ~/.config/fish/config.fish
source ~/.config/fish/config.fish
```

Verify that completion generation works:

```bash
sphinxsim --generate-completion bash | head
```

## 5. Verify Installation

```bash
sphinxsim --help
sphinxsim capabilities --json
python3 -m pytest tests/ examples/ -v
```
