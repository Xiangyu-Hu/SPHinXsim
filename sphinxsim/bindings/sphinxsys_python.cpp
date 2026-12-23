/**
 * @file sphinxsys_python.cpp
 * @brief Python bindings for SPHinXsys using pybind11
 * @details This file creates the _sphinxsys_core module that bridges
 *          Python and the SPHinXsys C++ library
 */
#include <pybind11/pybind11.h>

// Include SPHinXsim high-level API headers before pybind11 STL helpers
#include "geometry_builder.h" // For geometry construction
#include "io_environment.h"  // For releasing the process-global file logger
#include "sph_simulation.h"   // High-level user API

// Include pybind11 headers AFTER SPHinXsim headers to avoid type conflicts
#include <pybind11/stl.h>
#include <pybind11/stl/filesystem.h>

namespace py = pybind11;
using namespace SPH;

#ifdef SPHINXSYS_2D
#define MODULE_NAME _sphinxsys_core_2d
#else
#define MODULE_NAME _sphinxsys_core_3d
#endif

PYBIND11_MODULE(MODULE_NAME, m)
{
    m.doc() = "SPHinXsys Python bindings - High-level simulation API";
    m.def("releaseFileLogger", [] { IO::resetLogger({}, false); },
          "Release the process-global file logger sink");

    // Note: Eigen types (Vec2d/Vec3d) are automatically converted to/from numpy
    // arrays by pybind11/eigen.h, so no manual binding needed for vectors

    // Bind the main SPHSimulation class (module_local allows importing 2D and 3D in the same process)
    py::class_<SPHSimulation>(m, "SPHSimulation", py::module_local())
        .def(py::init<const std::filesystem::path &, const std::filesystem::path &, bool>(),
             py::arg("config_path"),
             py::arg("output_root"),
             py::arg("keep_existing") = true,
             "Initialize SPHSimulation with path to JSON config file and output root")
        .def("resetOutputRoot", &SPHSimulation::resetOutputRoot, py::arg("output_root"), py::arg("keep_existing") = false,
             "Override output/restart/reload root folder. Call before building simulation.")
        .def("buildGeometries", &SPHSimulation::buildGeometries,
             "Build geometries from JSON configuration file")
        .def("getShapeBounds", &SPHSimulation::getShapeBounds,
             "Return dict of shape_name -> (lower_bound, upper_bound) after buildGeometries()")
        .def("generateParticles", &SPHSimulation::generateParticles, py::arg("skip_relaxation") = false,
             "Generate particles for all bodies from configuration (optionally reusing existing reload files)")
        .def("buildSimulation", &SPHSimulation::buildSimulation,
             "Build simulation (relations, dynamics, etc.) from JSON configuration")
        .def("initializeSimulation", &SPHSimulation::initializeSimulation,
             "Initialize executable simulation state after build and before run")
        .def("run", &SPHSimulation::run, py::call_guard<py::gil_scoped_release>(),
             "Run simulation until solver_parameters.end_time (requires initializeSimulation first)")
        .def("stepTo", &SPHSimulation::stepTo, py::arg("target_time"),
             py::call_guard<py::gil_scoped_release>(),
             "Advance simulation to target physical time")
        .def("stepBy", &SPHSimulation::stepBy, py::arg("interval"),
             py::call_guard<py::gil_scoped_release>(),
             "Advance simulation by interval in physical time")
        .def("getPhysicalTime", &SPHSimulation::getPhysicalTime,
             "Return current simulation physical time in physical units")
#ifdef SPHINXSIM_PROJECT
        .def("stepByPhysical", &SPHSimulation::stepByPhysical, py::arg("physical_interval"),
             py::call_guard<py::gil_scoped_release>(),
             "Advance simulation by interval in unscaled physical seconds")
        .def("setControlAction", &SPHSimulation::setControlAction,
             py::arg("body_name"), py::arg("values"), py::arg("mode") = "velocity",
             "Set online RL control action (velocity or simbody_force) on a controlled body")
        .def("getObservationSnapshot", &SPHSimulation::getObservationSnapshot,
             "Return in-memory observation snapshot dictionary for RL environments")
#endif
        ;

    // Bind geometry builder utilities
    py::class_<GeometryBuilder>(m, "GeometryBuilder", py::module_local())
        .def(py::init<const std::filesystem::path &, const std::filesystem::path &>(),
             py::arg("config_path"),
             py::arg("output_root"),
             "Initialize GeometryBuilder with path to JSON config file and output root")
        .def("resetInOutputRoot", &GeometryBuilder::resetInOutputRoot, py::arg("output_root"),
             "Override output/restart/reload root folder. Call before building geometries.")
        .def("buildGeometries", &GeometryBuilder::buildGeometries,
             "Build geometries from JSON configuration file")
        .def("getShapeBounds", &GeometryBuilder::getShapeBounds,
             "Return dict of shape_name -> (lower_bound, upper_bound) after buildGeometries()");

    // Module version info
    m.attr("__version__") = "0.1.0";
}
