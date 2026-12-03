/**
 * @file    rl_runtime_bridge.h
 * @brief   Step-level runtime actuation and in-memory observation bridge for
 *          SPHinXsim Gymnasium reinforcement-learning workflows.
 *          Isolated in project/extra_src per SPHinXsim's two-step C++ rule.
 */

#ifndef RL_RUNTIME_BRIDGE_H
#define RL_RUNTIME_BRIDGE_H

#include "base_simulation_builder.h"
#include "simulation_scaling.h"

#include <map>
#include <string>
#include <vector>

namespace SPH
{
class RealBody;
class SPHSimulation;

bool addExtraBodyConstraint(
    SPHSimulation &sim,
    MainMethods &main_methods,
    RealBody &real_body,
    const json &config);

void initializeRLRuntimeSensors(SPHSimulation &sim, const json &config);

void setRuntimeControlAction(
    SPHSimulation &sim,
    const std::string &body_name,
    const std::vector<double> &values,
    const std::string &mode = "velocity");

std::map<std::string, std::vector<double>> getRuntimeObservationSnapshot(SPHSimulation &sim);

} // namespace SPH

#endif // RL_RUNTIME_BRIDGE_H
