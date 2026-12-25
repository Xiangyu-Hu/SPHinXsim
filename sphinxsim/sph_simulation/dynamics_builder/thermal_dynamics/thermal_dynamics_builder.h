/* ------------------------------------------------------------------------- *
 *                                SPHinXsys                                  *
 * ------------------------------------------------------------------------- *
 * SPHinXsys (pronunciation: s'finksis) is an acronym from Smoothed Particle *
 * Hydrodynamics for industrial compleX systems. It provides C++ APIs for    *
 * physical accurate simulation and aims to model coupled industrial dynamic *
 * systems including fluid, solid, multi-body dynamics and beyond with SPH   *
 * (smoothed particle hydrodynamics), a meshless computational method using  *
 * particle discretization.                                                  *
 *                                                                           *
 * SPHinXsys is partially funded by German Research Foundation               *
 * (Deutsche Forschungsgemeinschaft) DFG HU1527/6-1, HU1527/10-1,            *
 *  HU1527/12-1 and HU1527/12-4.                                             *
 *                                                                           *
 * Portions copyright (c) 2017-2025 Technical University of Munich and       *
 * the authors' affiliations.                                                *
 *                                                                           *
 * Licensed under the Apache License, Version 2.0 (the "License"); you may   *
 * not use this file except in compliance with the License. You may obtain a *
 * copy of the License at http://www.apache.org/licenses/LICENSE-2.0.        *
 *                                                                           *
 * ------------------------------------------------------------------------- */
/**
 * @file    thermal_dynamics_builder.h
 * @brief   TBD.
 * @author  Xiangyu Hu
 */

#ifndef THERMAL_DYNAMICS_BUILDER_H
#define THERMAL_DYNAMICS_BUILDER_H

#include "base_simulation_builder.h"

namespace SPH
{
class RealBody;
struct DirichletBoundaryConfig
{
    std::string contact_name_;
};

struct NeumannBoundaryConfig
{
    std::string contact_name_;
    Real flux_;
};

struct RobinBoundaryConfig
{
    std::string contact_name_;
    Real transfer_coefficient_;
};

struct ThermalBoundaryConfig
{
    StdVec<DirichletBoundaryConfig> dirichlet_;
    StdVec<NeumannBoundaryConfig> neumann_;
    StdVec<RobinBoundaryConfig> robin_;
};

class ThermalDynamicsBuilder
{
  public:
    static void addThermalProperties(
        EntityManager &config_manager, SPHBody &sph_body, const json &config);
    static void buildThermalDynamicsIfPresent(SPHSimulation &sim, MainMethods &main_methods);

  private:
    template <class DiffusionDynamicsType, class DiffusionType, class ContactRelationType>
    static void buildThermalBoundaryCondition(
        const ThermalBoundaryConfig &boundary_config, DiffusionDynamicsType &diffusion_dynamics,
        DiffusionType &diffusion, ContactRelationType &contact_relation);
};
} // namespace SPH
#endif // THERMAL_DYNAMICS_BUILDER_H
