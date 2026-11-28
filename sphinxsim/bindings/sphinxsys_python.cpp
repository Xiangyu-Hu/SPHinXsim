/**
 * @file sphinxsys_python.cpp
 * @brief Python bindings for SPHinXsys using pybind11
 * @details This file creates the _sphinxsys_core module that bridges
 *          Python and the SPHinXsys C++ library
 */
#include <pybind11/eigen.h> // For Eigen matrix/vector support
#include <pybind11/pybind11.h>

// Include SPHinXsys headers FIRST to ensure proper type definitions
#include "geometry_builder.h" // For geometry construction
#include "sph_simulation.h"   // High-level user API
#include "sphinxsys.h"        // Core SPH functionality - must be first
#ifdef SPHINXSIM_PROJECT
#include "sphinxsim_project.h"
#endif

// Include pybind11 headers AFTER SPHinXsys to avoid type conflicts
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

    // Note: Eigen types (Vec2d/Vec3d) are automatically converted to/from numpy
    // arrays by pybind11/eigen.h, so no manual binding needed for vectors

    // Bind the main SPHSimulation class
    py::class_<SPHSimulation>(m, "SPHSimulation")
        .def(py::init<const std::filesystem::path &>(), py::arg("config_path"),
             "Initialize SPHSimulation with path to JSON config file")
        .def("resetOutputRoot", &SPHSimulation::resetOutputRoot, py::arg("output_root"), py::arg("keep_existing") = false,
             "Override output/restart/reload root folder. Call before building simulation.")
        .def("buildGeometries", &SPHSimulation::buildGeometries,
             "Build geometries from JSON configuration file")
        .def("getShapeBounds", &SPHSimulation::getShapeBounds,
             "Return dict of shape_name -> (lower_bound, upper_bound) after buildGeometries()")
        .def("generateParticles", &SPHSimulation::generateParticles,
             "Generate particles for all bodies from configuration")
        .def("buildSimulation", &SPHSimulation::buildSimulation,
             "Build simulation (relations, dynamics, etc.) from JSON configuration")
        .def("initializeSimulation", &SPHSimulation::initializeSimulation,
             "Initialize executable simulation state after build and before run")
        .def("run", &SPHSimulation::run, py::call_guard<py::gil_scoped_release>(),
             "Run simulation until solver_parameters.end_time (requires initializeSimulation first)")
        .def("stepTo", &SPHSimulation::stepTo, py::arg("target_time"),
             "Advance simulation to target physical time")
        .def("stepBy", &SPHSimulation::stepBy, py::arg("interval"),
             "Advance simulation by interval in physical time")
#ifdef SPHINXSIM_PROJECT
        .def("getPhysicalTime", &getProjectPhysicalTime,
             "Return current physical simulation time")
        .def("setSimbodyForce", &setProjectSimbodyForce,
             py::arg("body_name"),
             py::arg("force") = std::vector<double>{0.0, 0.0, 0.0},
             py::arg("torque") = std::vector<double>{0.0, 0.0, 0.0},
             "Apply live 3D force and torque to a mobilized Simbody rigid body before stepBy()")
        .def("getSimbodyState", &getProjectSimbodyState, py::arg("body_name"),
             "Read live origin position, velocity, and angular velocity of a mobilized Simbody rigid body")
#endif
        ;

    // Bind geometry builder utilities
    py::class_<GeometryBuilder>(m, "GeometryBuilder")
        .def(py::init<const std::filesystem::path &>(), py::arg("config_path"),
             "Initialize GeometryBuilder with path to JSON config file")
        .def("resetInOutputRoot", &GeometryBuilder::resetInOutputRoot, py::arg("output_root"),
             "Override output/restart/reload root folder. Call before building geometries.")
        .def("buildGeometries", &GeometryBuilder::buildGeometries,
             "Build geometries from JSON configuration file")
        .def("getShapeBounds", &GeometryBuilder::getShapeBounds,
             "Return dict of shape_name -> (lower_bound, upper_bound) after buildGeometries()");

    // Module version info
    m.attr("__version__") = "0.1.0";
}
