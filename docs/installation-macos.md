# macOS Installation

## Prerequisites

Install build tools via Homebrew:

```bash
brew update
brew install ninja autoconf automake autoconf-archive pkg-config
```

## Clone Repository & Install vcpkg

Keep `vcpkg` outside the repository folder (for example, `../vcpkg`):

```bash
git clone --recurse-submodules https://github.com/Xiangyu-Hu/SPHinXsim.git
cd SPHinXsim

git clone https://github.com/microsoft/vcpkg.git ../vcpkg
../vcpkg/bootstrap-vcpkg.sh
```

## Install C/C++ Dependencies

```bash
../vcpkg/vcpkg install --clean-after-build openblas[dynamic-arch] --allow-unsupported
../vcpkg/vcpkg install --clean-after-build \
  eigen3 \
  tbb \
  boost-program-options \
  boost-geometry \
  simbody \
  spdlog \
  gtest \
  pybind11 \
  nlohmann-json
```

## Build & Install

### Option A: Single-Step `pip install` (Recommended)

```bash
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
python3 -m pip install -v -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

To explicitly cap parallel C++ compile jobs (~2 GB RAM per job):

```bash
CMAKE_BUILD_PARALLEL_LEVEL=4 \
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake -D SPHINXSIM_BUILD_JOBS=4" \
python3 -m pip install -v -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

### Option B: Manual CMake Preset Build

```bash
cmake --preset integrated-build-release \
  -D CMAKE_TOOLCHAIN_FILE="$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
  -D Python3_EXECUTABLE="$(which python3)"
cmake --build --preset integrated-build-release --parallel "$(sysctl -n hw.logicalcpu)"

# Install Python layer without rebuilding C++
CMAKE_ARGS="-D SPHINXSIM_BUILD_NATIVE=OFF" \
python3 -m pip install -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

## Run Tests

```bash
# Python unit & example tests (mock LLM)
SPHINXSIM_LLM_PROVIDER=mock python3 -m pytest tests/ examples/ -v -k "not ollama"

# C++ simulation tests
ctest --test-dir build-integrated --output-on-failure -R "test_(2d|3d)_simulation$"
```

See [Installation Overview](installation.md) for optional Blender Cycles setup, shell completion, and extras details.
