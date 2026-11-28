#include "sphinxsim_project.h"

#include "base_body.hpp"
#include "simbody_system.h"
#include "sph_simulation.h"
#include "sphinxsys_entity.h"

#include <stdexcept>

namespace SPH
{
//=================================================================================================//
bool addExtraMaterial(EntityManager &config_manager, SPHBody &sph_body,
                      const json &config, const std::string &type)
{
    return false;
}
#ifdef SPHINXSIM_PROJECT
//=================================================================================================//
double getProjectPhysicalTime(SPHSimulation &sim)
{
    if (!sim.sph_solver_ptr_)
    {
        throw std::runtime_error("SPHSimulation::getPhysicalTime: solver is not built.");
    }
    return static_cast<double>(sim.getSPHSolver().getTimeStepper().getPhysicalTimeWithScalingRef());
}
//=================================================================================================//
void setProjectSimbodyForce(
    SPHSimulation &sim,
    const std::string &body_name,
    const std::vector<double> &force,
    const std::vector<double> &torque)
{
    if (!sim.sph_system_ptr_ || !sim.executable_simulation_state_ready_)
    {
        throw std::runtime_error(
            "SPHSimulation::setSimbodyForce: simulation must be initialized before live actuation.");
    }
    if (force.size() > 3 || torque.size() > 3)
    {
        throw std::runtime_error("SPHSimulation::setSimbodyForce: force and torque accept at most 3 components.");
    }
    auto &simbody_system = sim.getSPHSystem().getSimbodySystem();
    UnsignedInt body_idx = simbody_system.getBodyIndexByName(body_name);

    Vec3d force_vec = Vec3d::Zero();
    Vec3d torque_vec = Vec3d::Zero();
    for (size_t i = 0; i < force.size(); ++i)
        force_vec[static_cast<Eigen::Index>(i)] = static_cast<Real>(force[i]);
    for (size_t i = 0; i < torque.size(); ++i)
        torque_vec[static_cast<Eigen::Index>(i)] = static_cast<Real>(torque[i]);

    simbody_system.updateForceOnBody(body_idx, std::make_pair(torque_vec, force_vec));
}
//=================================================================================================//
std::map<std::string, double> getProjectSimbodyState(
    SPHSimulation &sim,
    const std::string &body_name)
{
    if (!sim.sph_system_ptr_ || !sim.executable_simulation_state_ready_)
    {
        throw std::runtime_error(
            "SPHSimulation::getSimbodyState: simulation must be initialized before reading live state.");
    }
    auto &simbody_system = sim.getSPHSystem().getSimbodySystem();
    UnsignedInt body_idx = simbody_system.getBodyIndexByName(body_name);
    Vec3d init_origin = simbody_system.getInitialSimbodyOriginLocation(body_idx);
    SimbodyState state = simbody_system.getSimbodyState(init_origin, body_idx);

    return {
        {"position_x", static_cast<double>(state.origin_location_[0])},
        {"position_y", static_cast<double>(state.origin_location_[1])},
        {"position_z", static_cast<double>(state.origin_location_[2])},
        {"velocity_x", static_cast<double>(state.origin_velocity_[0])},
        {"velocity_y", static_cast<double>(state.origin_velocity_[1])},
        {"velocity_z", static_cast<double>(state.origin_velocity_[2])},
        {"angular_velocity_z", static_cast<double>(state.angular_velocity_[2])},
    };
}
#endif
//=================================================================================================//
} // namespace SPH
