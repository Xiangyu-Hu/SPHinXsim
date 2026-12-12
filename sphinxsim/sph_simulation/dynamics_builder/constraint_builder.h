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
 * @file    constraint_builder.h
 * @brief   TBD.
 * @author  Xiangyu Hu
 */

#ifndef CONSTRAINT_BUILDER_H
#define CONSTRAINT_BUILDER_H

#include "base_simulation_builder.h"

namespace SPH
{
class RealBody;
class SolidBodyPartForSimbodyCK;
class SimbodySystem;

struct MobilizedBodyPlanarConfig
{
    Vec2d velocity_;
    Real angular_velocity_;
};

struct MobilizedBodyPinConfig
{
    Real angular_velocity_;
};

struct FixedConstraintConfig
{
};

struct ConstraintConfig
{
    StdVec<std::string> fixed_;
    StdVec<std::string> simbody_;
};

struct SimbodyConstraintConfig
{
    std::string mobilized_body_type_;
};

class ConstraintBuilder
{
  public:
    static void parseConstraint(
        EntityManager &config_manager, ConstraintConfig &constraint_config,
        const std::string &body_name, const json &config);
    static void buildConstraintsIfPresent(SPHSimulation &sim, MainMethods &main_methods, const json &config);
    static ParticleDynamicsGroup &addFixedConstraintIfPresent(
        EntityManager &config_manager, MainMethods &main_methods, RealBody &real_body);
    static void buildSimbodyMobilizedBody(
        EntityManager &config_manager, SimbodySystem &simbody_system, RealBody &real_body);

  private:
    static void addConstraint(SPHSimulation &sim, MainMethods &main_methods, RealBody &real_body, const json &config);
    static std::string parseMobilizedBody(
        EntityManager &config_manager, const std::string &shape_name, const json &config);

    static void parseSimbodyMobilizedBody(
        EntityManager &config_manager, SimbodySystem &simbody_system,
        SolidBodyPartForSimbodyCK &body_part, const json &config);

    static void addConstraintWithSimbody(
        SPHSimulation &sim, MainMethods &main_methods, RealBody &real_body, const json &config);
};
} // namespace SPH
#endif // CONSTRAINT_BUILDER_H
