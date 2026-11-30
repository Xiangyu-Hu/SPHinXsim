# Windows Installation (Visual Studio 2022)

## Prerequisites

Install:

* Visual Studio 2022 (**Desktop development with C++**)
* CMake
* Ninja
* Git
* Python 3 (Windows CI tests with Python 3.12)

Run commands from **x64 Native Tools Command Prompt for VS 2022** or **Developer PowerShell**. Using a fresh virtual environment avoids conflicts with globally installed packages.

## Clone Repository & Install vcpkg

Keep `vcpkg` outside the repository folder (for example, `..\vcpkg`):

```powershell
git clone --recurse-submodules https://github.com/Xiangyu-Hu/SPHinXsim.git
cd SPHinXsim

python -m venv .venv
.\.venv\Scripts\Activate.ps1

git clone https://github.com/microsoft/vcpkg.git ..\vcpkg
..\vcpkg\bootstrap-vcpkg.bat
```

## Install C/C++ Dependencies

```powershell
..\vcpkg\vcpkg.exe install --clean-after-build openblas[dynamic-arch] --allow-unsupported
..\vcpkg\vcpkg.exe install --clean-after-build `
  eigen3 `
  tbb `
  boost-program-options `
  boost-geometry `
  simbody `
  spdlog `
  gtest `
  pybind11 `
  nlohmann-json
```

## Build & Install

### Option A: Single-Step `pip install` (Recommended)

```powershell
$env:CMAKE_ARGS='-D CMAKE_TOOLCHAIN_FILE="' + "$pwd\..\vcpkg\scripts\buildsystems\vcpkg.cmake" + '" -D CMAKE_C_COMPILER=cl -D CMAKE_CXX_COMPILER=cl'
python -m pip install -v -e ".[dev,rl,visualization]"
```

To explicitly cap parallel C++ compile jobs (~2 GB RAM per job):

```powershell
$env:CMAKE_BUILD_PARALLEL_LEVEL="4"
$env:CMAKE_ARGS='-D CMAKE_TOOLCHAIN_FILE="' + "$pwd\..\vcpkg\scripts\buildsystems\vcpkg.cmake" + '" -D CMAKE_C_COMPILER=cl -D CMAKE_CXX_COMPILER=cl -D SPHINXSIM_BUILD_JOBS=4'
python -m pip install -v -e ".[dev,rl,visualization]"
```

!!! warning "Avoid the `cad` extra on Windows"
    Do not install the `cad` extra in the Windows runtime environment: `cadquery` and its CasADi dependency load runtime DLLs that conflict with the SPHinXsim native bindings on Windows. If `cadquery` is already present in your environment, use a clean venv or remove it with `python -m pip uninstall cadquery`.

!!! note "Windows long paths"
    If `vcpkg` or CMake hits path-length limits, enable Windows long paths following [Microsoft's guidance](https://learn.microsoft.com/en-us/answers/questions/6011933/how-to-fix-long-path-long-file-names-in-windows-11).

### Option B: Manual CMake Preset Build

```powershell
cmake --preset integrated-build-release-windows `
  -D CMAKE_TOOLCHAIN_FILE="$pwd\..\vcpkg\scripts\buildsystems\vcpkg.cmake" `
  -D Python3_EXECUTABLE="$(python -c "import sys; print(sys.executable)")"
cmake --build --preset integrated-build-release-windows --parallel 4

# Install Python layer without rebuilding C++
$env:CMAKE_ARGS="-D SPHINXSIM_BUILD_NATIVE=OFF"
python -m pip install -e ".[dev,rl,visualization]"
```

## Run Tests

```powershell
# Verify native binding import
python -c "from sphinxsim.bindings.loader import load_sphinxsys_core; print(load_sphinxsys_core().__name__)"

# Python unit & example tests (mock LLM)
$env:SPHINXSIM_LLM_PROVIDER = "mock"
python -m pytest tests/ examples/ -v -k "not ollama"

# C++ simulation tests
ctest --test-dir build-integrated --output-on-failure -R "test_(2d|3d)_simulation$"
```

## Troubleshooting

* If `cl` is not found, reopen an x64 VS 2022 Developer Shell and rerun configure.
* If the CMake cache becomes inconsistent, delete `build-integrated` and reconfigure.
