#include "base_simulation_builder.hpp"

#include "base_body.hpp"
#include "base_body_part.hpp"
#include "base_particle_generator.hpp"
#include "base_particles.hpp"
#include "body_builder.h"
#include "constraint_builder.h"
#include "material_builder.h"
#include "particle_generator_reserve.h"
#include "predefined_bodies.h"
#include "sph_system.hpp"

namespace SPH
{
//=================================================================================================//
void BodyBuilder::buildFluidBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");

    for (const auto &fb : config)
    {
        const std::string name = fb.at("name").get<std::string>();
        SPHBodyConfig &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = fb.value("has_gravity", true);
        fluid_bodies_config.push_back(&body_config);

        Shape &fluid_shape = config_manager.getEntity<Shape>(name);
        auto &fluid_body = sph_system.addBody<FluidBody>(fluid_shape, name);
        MaterialBuilder::addMaterial(config_manager, fluid_body, fb.at("material"));

        if (fb.contains("surface_type"))
        {
            fluid_body.setSurfaceType(fb.at("surface_type").get<std::string>());
        }

        if (fb.contains("particle_reserve_factor"))
        {
            ParticleBuffer<ReserveSizeFactor> inlet_buffer(
                scaling_config.jsonToReal(fb.at("particle_reserve_factor"), "Dimensionless"));
            fluid_body.generateParticlesWithReserve<BaseParticles, Reload>(inlet_buffer, name);
        }
        else
        {
            fluid_body.generateParticles<BaseParticles, Reload>(name);
        }
    }
}
//=================================================================================================//
void BodyBuilder::buildContinuumBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>("ContinuumBodiesConfig");

    for (const auto &cb : config)
    {
        const std::string name = cb.at("name").get<std::string>();
        SPHBodyConfig &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = cb.value("has_gravity", true);
        continuum_bodies_config.push_back(&body_config);

        Shape &shape = config_manager.getEntity<Shape>(name);
        auto &continuum_body = sph_system.addBody<RealBody>(shape, name);
        MaterialBuilder::addMaterial(config_manager, continuum_body, cb.at("material"));

        if (cb.contains("constraints"))
        {
            auto &constraint_config = *config_manager.emplaceEntity<ConstraintConfig>(name);
            for (const auto &cs : cb.at("constraints"))
            {
                ConstraintBuilder::parseConstraint(config_manager, constraint_config, name, cs);
            }
        }

        continuum_body.generateParticles<BaseParticles, Reload>(name);
    }
}
//=================================================================================================//
void BodyBuilder::buildSolidBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");

    for (const auto &sb : config)
    {
        const std::string name = sb.at("name").get<std::string>();
        auto &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = sb.value("has_gravity", false);
        solid_bodies_config.push_back(&body_config);
        body_config.setStatic();

        if (sb.contains("is_moving"))
            body_config.is_moving_ = sb.at("is_moving").get<bool>();
        if (sb.contains("has_dynamics"))
            body_config.has_dynamics_ = sb.at("has_dynamics").get<bool>();
        if (sb.contains("is_interactive_"))
            body_config.is_interactive_ = sb.at("is_interactive").get<bool>();

        Shape &solid_shape = config_manager.getEntity<Shape>(name);
        auto &solid_body = sph_system.addBody<SolidBody>(solid_shape, name);
        solid_body.defineAdaptationRatios(body_config.h_spacing_ratio_, body_config.refinement_to_global_);
        MaterialBuilder::addMaterial(config_manager, solid_body, sb.at("material"));
        if (!config_manager.hasEntity<Solid>(name + "RigidBody"))
        {
            body_config.setDeformable();
            auto &elastic_body_config = *config_manager.emplaceEntity<ElasticBodyConfig>(name);
            elastic_body_config.name_ = name;
        }

        if (sb.contains("constraints"))
        {
            auto &constraint_config = *config_manager.emplaceEntity<ConstraintConfig>(name);
            for (const auto &cs : sb.at("constraints"))
            {
                ConstraintBuilder::parseConstraint(config_manager, constraint_config, name, cs);
            }
        }

        BaseParticles &reload_particles = solid_body.generateParticles<BaseParticles, Reload>(name);
        reload_particles.reloadExtraVariable<Vecd>("NormalDirection");
        reload_particles.reloadExtraVariable<Real>("SignedDistance");
    }
}
//=================================================================================================//
} // namespace SPH
