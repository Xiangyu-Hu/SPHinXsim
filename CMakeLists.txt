# CMakeLists.txt for building SPHinXsim C++ libraries, Python extensions, and tests

cmake_minimum_required(VERSION 3.16)

option(SPHINXSIM_BUILD_NATIVE "Build C++ libraries and Python extension modules" ON)
option(SPHINXSIM_BUILD_SIMULATION_TESTS "Build and register simulation class C++ tests" ON)
option(SPHINXSIM_COPY_BINDINGS_AFTER_BUILD "Copy Python bindings to a stable folder after build" OFF)
option(SPHINXSIM_BUILD_PROJECT "Build with extra SPHinXsim Project" ON)
set(SPHINXSIM_BUILD_JOBS "AUTO" CACHE STRING
    "Max parallel C++ compile jobs for Ninja ('AUTO' caps by system RAM, '0' disables cap, or positive integer N)")

if(NOT SPHINXSIM_BUILD_NATIVE)
    project(sphinxsim_python_binding LANGUAGES NONE)
    message(STATUS "SPHinXsim: Skipping C++ build (SPHINXSIM_BUILD_NATIVE=OFF)")
    install(CODE "message(STATUS \"SPHinXsim: Native extension build skipped (SPHINXSIM_BUILD_NATIVE=OFF)\")")
    return()
endif()

# Auto-detect vcpkg toolchain file BEFORE project() so CMake applies it properly
if(NOT DEFINED CMAKE_TOOLCHAIN_FILE OR CMAKE_TOOLCHAIN_FILE STREQUAL "")
    if(DEFINED ENV{VCPKG_ROOT} AND EXISTS "$ENV{VCPKG_ROOT}/scripts/buildsystems/vcpkg.cmake")
        set(CMAKE_TOOLCHAIN_FILE "$ENV{VCPKG_ROOT}/scripts/buildsystems/vcpkg.cmake"
            CACHE FILEPATH "Vcpkg toolchain file")
    elseif(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../vcpkg/scripts/buildsystems/vcpkg.cmake")
        set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_SOURCE_DIR}/../vcpkg/scripts/buildsystems/vcpkg.cmake"
            CACHE FILEPATH "Vcpkg toolchain file")
    elseif(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/vcpkg/scripts/buildsystems/vcpkg.cmake")
        set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_SOURCE_DIR}/vcpkg/scripts/buildsystems/vcpkg.cmake"
            CACHE FILEPATH "Vcpkg toolchain file")
    elseif(DEFINED ENV{HOME} AND EXISTS "$ENV{HOME}/vcpkg/scripts/buildsystems/vcpkg.cmake")
        set(CMAKE_TOOLCHAIN_FILE "$ENV{HOME}/vcpkg/scripts/buildsystems/vcpkg.cmake"
            CACHE FILEPATH "Vcpkg toolchain file")
    endif()
endif()

project(sphinxsim_python_binding)

include(CTest)

set(SPHINXSIM_BINDINGS_OUTPUT_DIR "${CMAKE_SOURCE_DIR}/sphinxsim/bindings/native"
    CACHE PATH "Stable output directory for copied Python binding modules")

# Install extension modules into the package so wheel installers place them
# directly under site-packages/sphinxsim/bindings/native.
set(SPHINXSIM_PYTHON_INSTALL_DIR "sphinxsim/bindings/native"
    CACHE PATH "Install destination for Python extension modules")

# Set C++ standard
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Configure Ninja job pools to prevent out-of-memory compiler kills and honor SPHINXSIM_BUILD_JOBS
if(CMAKE_GENERATOR MATCHES "Ninja" AND NOT "${SPHINXSIM_BUILD_JOBS}" STREQUAL "0")
    set(_sphinxsim_compile_jobs 0)
    set(_sphinxsim_link_jobs 0)
    string(TOUPPER "${SPHINXSIM_BUILD_JOBS}" _sphinxsim_jobs_upper)

    if(SPHINXSIM_BUILD_JOBS MATCHES "^[1-9][0-9]*$")
        set(_sphinxsim_compile_jobs "${SPHINXSIM_BUILD_JOBS}")
        math(EXPR _sphinxsim_link_jobs "(${_sphinxsim_compile_jobs} + 1) / 2")
        message(STATUS "SPHinXsim: Limiting Ninja parallel C++ jobs to ${_sphinxsim_compile_jobs} compile / ${_sphinxsim_link_jobs} link (SPHINXSIM_BUILD_JOBS=${SPHINXSIM_BUILD_JOBS})")
    elseif(_sphinxsim_jobs_upper STREQUAL "AUTO")
        cmake_host_system_information(RESULT _sphinxsim_total_mem_mb QUERY TOTAL_PHYSICAL_MEMORY)
        cmake_host_system_information(RESULT _sphinxsim_logical_cores QUERY NUMBER_OF_LOGICAL_CORES)
        if(_sphinxsim_total_mem_mb GREATER 0 AND _sphinxsim_logical_cores GREATER 0)
            # Budget ~2048 MiB per C++ compile job and ~3072 MiB per link job.
            math(EXPR _mem_compile_cap "${_sphinxsim_total_mem_mb} / 2048")
            if(_mem_compile_cap LESS 1)
                set(_mem_compile_cap 1)
            endif()
            math(EXPR _mem_link_cap "${_sphinxsim_total_mem_mb} / 3072")
            if(_mem_link_cap LESS 1)
                set(_mem_link_cap 1)
            endif()
            math(EXPR _ninja_default_jobs "${_sphinxsim_logical_cores} + 2")
            if(_mem_compile_cap LESS _ninja_default_jobs)
                set(_sphinxsim_compile_jobs "${_mem_compile_cap}")
                set(_sphinxsim_link_jobs "${_mem_link_cap}")
                message(STATUS "SPHinXsim: Auto-capping Ninja parallel C++ jobs to ${_sphinxsim_compile_jobs} compile / ${_sphinxsim_link_jobs} link for ${_sphinxsim_total_mem_mb} MiB RAM (override with -DSPHINXSIM_BUILD_JOBS=<N>)")
            endif()
        endif()
    else()
        message(WARNING "SPHinXsim: Ignoring unrecognized SPHINXSIM_BUILD_JOBS='${SPHINXSIM_BUILD_JOBS}' (expected 'AUTO', '0', or positive integer)")
    endif()

    if(_sphinxsim_compile_jobs GREATER 0)
        if(_sphinxsim_link_jobs LESS 1)
            set(_sphinxsim_link_jobs 1)
        endif()
        set_property(GLOBAL PROPERTY JOB_POOLS
            "sphinxsim_compile_pool=${_sphinxsim_compile_jobs}"
            "sphinxsim_link_pool=${_sphinxsim_link_jobs}")
        set(CMAKE_JOB_POOL_COMPILE "sphinxsim_compile_pool")
        set(CMAKE_JOB_POOL_LINK "sphinxsim_link_pool")
    endif()
endif()

# Find required packages
find_package(Python3 COMPONENTS Interpreter Development REQUIRED)
find_package(pybind11 CONFIG REQUIRED)
find_package(nlohmann_json CONFIG REQUIRED)

if(SPHINXSIM_BUILD_SIMULATION_TESTS)
    if(DEFINED VCPKG_INSTALLED_DIR AND DEFINED VCPKG_TARGET_TRIPLET)
        set(_SPHINXSIM_VCPKG_GTEST_DIR "${VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/share/gtest")
        if(EXISTS "${_SPHINXSIM_VCPKG_GTEST_DIR}/GTestConfig.cmake")
            set(GTest_DIR "${_SPHINXSIM_VCPKG_GTEST_DIR}" CACHE PATH "Path to GTestConfig.cmake" FORCE)
            find_package(GTest CONFIG REQUIRED
                PATHS "${_SPHINXSIM_VCPKG_GTEST_DIR}"
                NO_DEFAULT_PATH)
        else()
            find_package(GTest CONFIG REQUIRED)
        endif()
    else()
        find_package(GTest CONFIG REQUIRED)
    endif()
    include(GoogleTest)
endif()

# Set SPHinXsys options to minimal for Python binding
set(SPHINXSYS_BUILD_TESTS OFF CACHE BOOL "Don't build tests")
set(SPHINXSYS_DEVELOPER_MODE ON CACHE BOOL "Enable developer mode")
set(SPHINXSYS_USE_SYCL OFF CACHE BOOL "Disable SYCL")
set(SPHINXSYS_2D ON CACHE BOOL "Build 2D library")
set(SPHINXSYS_3D ON CACHE BOOL "Build 3D library")

function(get_all_include_dirs result dir)
    file(GLOB_RECURSE children LIST_DIRECTORIES true CONFIGURE_DEPENDS "${dir}/*")

    set(dirs "${dir}")
    foreach(child ${children})
        if(IS_DIRECTORY "${child}")
            list(APPEND dirs "${child}")
        endif()
    endforeach()

    list(REMOVE_DUPLICATES dirs)
    set(${result} "${dirs}" PARENT_SCOPE)
endfunction()

# Collect headers and sources for sph_simulation library
file(GLOB_RECURSE SPH_SIMULATION_SOURCES CONFIGURE_DEPENDS sphinxsim/sph_simulation/*.cpp)
get_all_include_dirs(SPH_SIMULATION_INCLUDE_DIRS "${CMAKE_CURRENT_SOURCE_DIR}/sphinxsim/sph_simulation")

# Include SPHinXsys as subdirectory - this will build the sphinxsys libraries
add_subdirectory(sphinxsim/sphinxsys)

if(SPHINXSIM_BUILD_PROJECT)
    file(GLOB_RECURSE EXTRA_PROJECT_SOURCES CONFIGURE_DEPENDS project/extra_src/*.cpp)
    get_all_include_dirs(EXTRA_PROJECT_INCLUDE_DIRS "${CMAKE_CURRENT_SOURCE_DIR}/project/extra_src")
    set(SPHINXSIM_PROJECT ON CACHE BOOL "Build with extra SPHinXsim Project" FORCE)
else()
    set(SPHINXSIM_PROJECT OFF CACHE BOOL "Don't build with extra SPHinXsim Project" FORCE)
endif()

set(BIND_SOURCE_FILES sphinxsim/bindings/sphinxsys_python.cpp)

function(sphinxsim_add_dimension_targets dim_suffix dim_define)
    set(sim_target "sph_simulation_${dim_suffix}")
    set(py_target "_sphinxsys_core_${dim_suffix}")
    set(sphinxsys_target "sphinxsys_${dim_suffix}")

    add_library(${sim_target})
    set_target_properties(${sim_target} PROPERTIES POSITION_INDEPENDENT_CODE ON)

    target_include_directories(${sim_target} PUBLIC ${SPH_SIMULATION_INCLUDE_DIRS})
    target_sources(${sim_target} PRIVATE ${SPH_SIMULATION_SOURCES})
    target_compile_definitions(${sim_target} PUBLIC ${dim_define} VERSION_INFO="0.1.0")

    if(SPHINXSIM_BUILD_PROJECT)
        target_include_directories(${sim_target} PUBLIC ${EXTRA_PROJECT_INCLUDE_DIRS})
        target_sources(${sim_target} PRIVATE ${EXTRA_PROJECT_SOURCES})
        target_compile_definitions(${sim_target} PUBLIC SPHINXSIM_PROJECT)
    endif()

    target_link_libraries(${sim_target} PRIVATE nlohmann_json::nlohmann_json)
    target_link_libraries(${sim_target} PUBLIC ${sphinxsys_target})

    pybind11_add_module(${py_target} ${BIND_SOURCE_FILES})
    target_link_libraries(${py_target} PRIVATE ${sim_target})
    target_compile_features(${py_target} PRIVATE cxx_std_17)
    install(TARGETS ${py_target} DESTINATION ${SPHINXSIM_PYTHON_INSTALL_DIR})

    if(SPHINXSIM_COPY_BINDINGS_AFTER_BUILD)
        add_custom_command(TARGET ${py_target} POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E make_directory ${SPHINXSIM_BINDINGS_OUTPUT_DIR}
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                $<TARGET_FILE:${py_target}>
                ${SPHINXSIM_BINDINGS_OUTPUT_DIR}/
            COMMENT "Copying ${py_target} to ${SPHINXSIM_BINDINGS_OUTPUT_DIR}")
    endif()
endfunction()

if(SPHINXSYS_2D)
    sphinxsim_add_dimension_targets(2d SPHINXSYS_2D)
endif()

if(SPHINXSYS_3D)
    sphinxsim_add_dimension_targets(3d SPHINXSYS_3D)
endif()

if(SPHINXSIM_BUILD_SIMULATION_TESTS)
    add_subdirectory(tests/test_simulation)
endif()
