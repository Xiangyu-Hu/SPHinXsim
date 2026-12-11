/* ------------------------------------------------------------------------- *
 *                                SPHinXsim                                  *
 * ------------------------------------------------------------------------- *
 * SPDX-License-Identifier: MIT
 * ------------------------------------------------------------------------- */
/**
 * @file    solid_simulation_builder.h
 * @brief   TBD.
 * @author  Xiangyu Hu
 */

#ifndef SOLID_SIMULATION_BUILDER_H
#define SOLID_SIMULATION_BUILDER_H

#include "base_simulation_builder.h"
#include "solid_dynamics_builder.h"

namespace SPH
{
class EntityManager;
class ParticleDynamicsGroup;
template <class T>
class BaseDynamics;
class BodyStatesRecording;
class SPHBody;

class SolidSimulationBuilder : public SimulationBuilder
{
  public:
    void buildSimulation(SPHSimulation &sim, const json &config) override;
    virtual void parseSolverParameters(EntityManager &config_manager, const json &config) override;

  private:
    SoildSolverParameters parseSoildSolverParameters(
        const ScalingConfig &scaling_config, const json &config);
};
} // namespace SPH
#endif // SOLID_SIMULATION_BUILDER_H
