/**
 * @file    sphinxsim_project.h
 * @brief   SPHinXsim project extensions, including online RL control and state queries.
 * @author  Xiangyu Hu
 */

#ifndef SPHINXSIM_PROJECT_H
#define SPHINXSIM_PROJECT_H

#include "base_simulation_builder.h"
#include "simulation_scaling.h"

#include <map>
#include <string>
#include <vector>

namespace SPH
{
class EntityManager;
class SPHSimulation;

bool addExtraMaterial(
    EntityManager &config_manager, SPHBody &sph_body,
    const json &config, const std::string &type);

template <class InnerRelationType>
bool addExtraSolidRelaxation1stHalf(
    EntityManager &config_manager, ParticleDynamicsGroup &solid_relaxation_1st_half,
    MainMethods &main_methods, InnerRelationType &inner_relation);

#ifdef SPHINXSIM_PROJECT
double getProjectPhysicalTime(SPHSimulation &sim);

void setProjectSimbodyForce(
    SPHSimulation &sim,
    const std::string &body_name,
    const std::vector<double> &force,
    const std::vector<double> &torque);

std::map<std::string, double> getProjectSimbodyState(
    SPHSimulation &sim,
    const std::string &body_name);
#endif
} // namespace SPH

#endif // SPHINXSIM_PROJECT_H
