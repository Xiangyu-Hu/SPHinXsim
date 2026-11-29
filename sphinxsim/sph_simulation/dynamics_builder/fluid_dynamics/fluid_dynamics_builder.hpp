#ifndef FLUID_DYNAMICS_BUILDER_HPP
#define FLUID_DYNAMICS_BUILDER_HPP

#include "fluid_dynamics_builder.h"

#include "base_body.hpp"
#include "particle_method_container.h"
#include "predefined_bodies.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"

namespace SPH
{
//=================================================================================================//
template <typename... Parameters, class MainInteractionType, class FluidIdentifier>
void FluidDynamicsBuilder::addInteractionWithFluidBodies(
    SPHSimulation &sim, MainInteractionType &main_interaction, FluidIdentifier &fluid_identifier)
{
    auto &config_manager = sim.getConfigManager();
    auto &sph_system = sim.getSPHSystem();
    std::string src_name = fluid_identifier.Name();

    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    for (const auto &fb_tgt : fluid_bodies_config)
    {
        if (src_name != fb_tgt->name_)
        {
            std::string relation_name = src_name + fb_tgt->name_;
            auto &contact_relation = sph_system.getRelationByName<
                Contact<Relation<FluidIdentifier, FluidBody>>>(relation_name);
            main_interaction.template addPostContactInteraction<Parameters...>(contact_relation);
        }
    }
}
//=================================================================================================//
template <typename... Parameters, class MainInteractionType, class FluidIdentifier>
void FluidDynamicsBuilder::addInteractionWithSolidBodies(
    SPHSimulation &sim, MainInteractionType &main_interaction, FluidIdentifier &fluid_identifier)
{
    auto &config_manager = sim.getConfigManager();
    auto &sph_system = sim.getSPHSystem();

    auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");
    for (const auto &sb_tgt : solid_bodies_config)
    {
        std::string relation_name = fluid_identifier.Name() + sb_tgt->name_;
        auto &contact_relation = sph_system.getRelationByName<
            Contact<Relation<FluidIdentifier, SolidBody>>>(relation_name);
        main_interaction.template addPostContactInteraction<Parameters...>(contact_relation);
    }
}
//=================================================================================================//
} // namespace SPH
#endif // FLUID_DYNAMICS_BUILDER_HPP
