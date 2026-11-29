# macOS Installation (macOS 13)

## Prerequisites

Install system tools:

```bash
brew update
brew install ninja autoconf automake autoconf-archive pkg-config
```

## Clone Repository

```bash
git clone --recurse-submodules https://github.com/<your-org>/SPHinXsim.git
cd SPHinXsim
```

## Install vcpkg

```bash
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

## Configure and Build

For a pip-first workflow, install directly from source (this builds C++ extensions via CMake):

```bash
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
python3 -m pip install -v -e ".[dev,visualization]"
```

By default (`SPHINXSIM_BUILD_JOBS=AUTO`), Ninja builds automatically cap parallel C++ compile jobs based on total RAM (~2 GB per job). To explicitly set the number of parallel C++ build processes during `pip install` (for example, `4` jobs):

```bash
CMAKE_BUILD_PARALLEL_LEVEL=4 \
CMAKE_ARGS="-D CMAKE_TOOLCHAIN_FILE=$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake -D SPHINXSIM_BUILD_JOBS=4" \
python3 -m pip install -v -e ".[dev,visualization]"
```

Optional manual CMake workflow:

```bash
cmake --preset integrated-build-release \
  -D CMAKE_TOOLCHAIN_FILE="$(pwd)/../vcpkg/scripts/buildsystems/vcpkg.cmake" \
  -D Python3_EXECUTABLE="$(which python3)"
cmake --build --preset integrated-build-release --parallel "$(sysctl -n hw.logicalcpu)"
```

To avoid insufficient memory in the manual workflow, pick `--parallel <N>` (roughly ~1.5–2 GB RAM per job):

```bash
cmake --build --preset integrated-build-release --parallel 4
```

When using the manual CMake preset workflow (`SPHINXSIM_COPY_BINDINGS_AFTER_BUILD=ON` copies `_sphinxsys_core_2d` / `_sphinxsys_core_3d` into `sphinxsim/bindings/native`), you can install the editable Python package without recompiling C++:

```bash
CMAKE_ARGS="-D SPHINXSIM_BUILD_NATIVE=OFF" python3 -m pip install -e ".[dev,visualization]"
```

## Run Tests

Install Python package with dev dependencies:

```bash
python -m pip install -e ".[dev]"
```

To enable geometry preview (`sphinxsim preview`), also install:

```bash
python -m pip install -e ".[visualization]"
```

Run Python tests:

```bash
python -m pytest tests/ examples/ -v
```

Run C++ simulation tests:

```bash
ctest --test-dir build-integrated --output-on-failure -R "test_(2d|3d)_simulation$"
```
