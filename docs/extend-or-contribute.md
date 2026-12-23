# Extend or Contribute

When your project requires capabilities beyond current behavior, choose one of two tracks.

## Track A: Issue-first (recommended)

Use this when you want alignment before implementation.

1. Open a clear issue describing the use case, expected behavior, and minimum viable acceptance criteria.
2. Attach a reduced reproducible configuration and any relevant logs/screenshots.
3. Propose scope boundaries: schema change, runtime behavior, visualization, agent tooling, or docs only.
4. Confirm maintainers' direction before writing larger code changes.

This path is best for substantial changes, API impacts, or ambiguous design trade-offs.

## Track B: Develop-first

Use this for small, low-risk improvements where behavior is well understood.

1. Implement a focused change with tests.
2. Keep public behavior and docs consistent.
3. Submit a pull request with rationale, validation evidence, and migration notes if needed.

This path is best for incremental fixes and isolated enhancements.

## What to include in a contribution

- Problem statement and why current behavior is insufficient.
- Scope of changes and non-goals.
- Tests or verification commands that demonstrate correctness.
- Documentation updates for any user-facing changes.

## C++ IOEnvironment unit tests

The `IOEnvironment` unit tests are part of the SPHinXsys C++ GoogleTest suite.
They exercise the filesystem behavior implemented in
`sphinxsim/sphinxsys/src/shared/io_system/io_environment.cpp` without starting
a simulation. The tests use a unique directory beneath the system temporary
directory for each test and remove it during teardown, so they do not depend on
or modify the caller's `input/`, `output/`, `restart/`, or `reload/` folders.

The test source is
`sphinxsim/sphinxsys/tests/unit_tests_src/shared/io_system/test_io_environment/test_io_environment.cpp`.
CMake discovers each GoogleTest case separately, so CTest can run an individual
case or the complete `IOEnvironmentTest` group.

### Behavior covered

| Test | Contract checked |
| --- | --- |
| `ConstructorCreatesConfiguredFolders` | Constructing an environment with restart/reload creation enabled creates the root and its `output/`, `restart/`, and `reload/` directories. The accessors return those configured paths. |
| `ExistingOutputIsMovedToBackup` | If the constructor finds a non-empty output directory while keeping existing data, it moves that directory to `output_backup/` and creates a fresh `output/`. |
| `RestartAndReloadFoldersAreCreatedOnDemand` | With constructor-time restart/reload creation disabled, those folders do not exist initially; requesting each folder creates it. |
| `RestartAndReloadResetRemoveOldFiles` | `resetForRestart()` and `reinitializeReloadFolder()` clear their respective directories and leave the directories available for subsequent writes. |
| `ResetOutputFolderSelectsNewPathAndHonorsKeepExisting` | Changing the output path with `keep_existing=true` preserves the old output, while switching away with `keep_existing=false` removes the folder being replaced. |
| `AppendOutputFolderRecreatesItsTarget` | Appending a suffix selects the suffixed output path; if that target already exists, its previous contents are removed and the directory is recreated. |
| `ResetInputFolderSelectsRequestedDirectoryAndClearsPreviousInput` | Resetting the input path removes the previous input directory, selects the requested directory, and creates it when absent. The test changes into a temporary working directory so it cannot remove an example's `./input/` data. |
| `ResetFolderMethodsCreateNewDirectories` | Resetting restart, reload, and input paths creates each new directory and exposes the new path through the corresponding accessor. |
| `InitEnvironmentReusesSingletonAndResetsOutputRoot` | The parameterized `IO::initEnvironment` overload returns the same global environment instance on repeated calls, changes the output root, applies the requested clean-output behavior, creates restart/reload directories, and is reflected by `IO::getEnvironment()`. |
| `LoggerCanSwitchBetweenFileAndNullSinks` | `IO::resetLogger` creates parent directories for a file sink, writes and flushes a message, then replaces the sink with a null sink while retaining the logger instance. |

These are filesystem and logger lifecycle regression tests, not checks of
simulation output contents or solver correctness. The singleton and logger
cases exercise process-global state within their test processes; CMake's
GoogleTest discovery registers the cases individually with CTest.

### Build and run only this suite

The C++ build requires the dependencies described in the platform-specific
installation guides, including CMake package configurations for Simbody,
Eigen, TBB, Boost, spdlog, and GoogleTest. Use the same dependency toolchain or
package prefix as the rest of your SPHinXsys build. For example, when using a
vcpkg installation, replace `/path/to/vcpkg` below with its actual path:

```bash
cmake -S sphinxsim/sphinxsys -B build-io-environment \
  -DCMAKE_TOOLCHAIN_FILE=/path/to/vcpkg/scripts/buildsystems/vcpkg.cmake \
  -DSPHINXSYS_BUILD_2D_EXAMPLES=OFF \
  -DSPHINXSYS_BUILD_3D_EXAMPLES=ON \
  -DSPHINXSYS_BUILD_OPTIMIZATION_EXAMPLES=OFF \
  -DSPHINXSYS_BUILD_EXTRA_SOURCE_AND_TESTS=OFF \
  -DSPHINXSYS_BUILD_MODULES=OFF \
  -DSPHINXSYS_BUILD_PYTHON_INTERFACE=OFF \
  -DSPHINXSYS_BUILD_USER_EXAMPLES=OFF \
  -DSPHINXSYS_BUILD_UNIT_TESTS=ON

cmake --build build-io-environment --target test_io_environment --parallel 4
ctest --test-dir build-io-environment --output-on-failure \
  -R '^IOEnvironmentTest\.'
```

The 3D build option must be enabled because the current unit-test CMake layout
adds the shared test directory under its 3D-build condition. Building the
specific `test_io_environment` target avoids building unrelated example
executables; CMake configuration still requires the normal SPHinXsys
dependencies. To run one case, use its discovered CTest name, for example:

```bash
ctest --test-dir build-io-environment --output-on-failure \
  -R '^IOEnvironmentTest\.ResetOutputFolderSelectsNewPathAndHonorsKeepExisting$'
```

To see all discovered case names without running them:

```bash
ctest --test-dir build-io-environment -N -R '^IOEnvironmentTest\.'
```

When changing `IOEnvironment`, update or add the corresponding behavior test
and run this focused suite before running broader C++ or Python test suites.

After release, consider adding your real-world outcome to [Community Projects](community-projects.md).
