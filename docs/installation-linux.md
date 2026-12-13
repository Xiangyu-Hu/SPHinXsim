# Linux Installation

## Prerequisites

Install build tools, OpenGL/X11 development headers, and Qt XCB runtime libraries (Ubuntu/Debian):

```bash
sudo apt-get update
sudo apt-get install -y \
  apt-utils \
  build-essential \
  curl zip unzip tar \
  pkg-config git \
  ninja-build \
  autoconf automake autoconf-archive \
  libxmu-dev libxi-dev libgl-dev libxt-dev \
  libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xinerama0 libxcb-shape0 \
  ffmpeg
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

Use `-v` to observe CMake/Ninja compilation progress:

```bash
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
python3 -m pip install -v -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

To explicitly cap parallel C++ compile jobs (roughly ~2 GB RAM per job):

```bash
CMAKE_BUILD_PARALLEL_LEVEL=4 \
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake -D SPHINXSIM_BUILD_JOBS=4" \
python3 -m pip install -v -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

### Option B: Manual CMake Preset Build (CPU or SYCL)

```bash
# Standard CPU release build (use sycl-cpu-binding or sycl-gpu-binding for Intel oneAPI SYCL)
cmake --preset integrated-build-release \
  -D CMAKE_TOOLCHAIN_FILE="$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
  -D Python3_EXECUTABLE="$(which python3)"
cmake --build --preset integrated-build-release --parallel 4

# Install Python layer without rebuilding C++
CMAKE_ARGS="-D SPHINXSIM_BUILD_NATIVE=OFF" \
python3 -m pip install -e ".[dev,cad,chatbot,mcp,results,rl,visualization]"
```

## Run Tests

```bash
# Python unit & example tests (mock LLM)
SPHINXSIM_LLM_PROVIDER=mock python3 -m pytest tests/ examples/ -v

# C++ simulation tests (requires CTest targets built with SPHINXSIM_BUILD_SIMULATION_TESTS=ON)
ctest --test-dir build-integrated --output-on-failure -R "test_(2d|3d)_simulation$"
```

See [Installation Overview](installation.md) for optional Blender Cycles setup, shell completion, and extras details.
