#include "particle_generation.hpp"

#include "base_body.hpp"
#include "base_body_part.hpp"
#include "base_particles.hpp"
#include "general_constraint_ck.hpp"
#include "geometric_dynamics.hpp"
#include "kernel_correction_ck.hpp"
#include "kernel_gradient_integral.hpp"
#include "level_set_shape.h"
#include "particle_method_container.h"
#include "relaxation_stepping_ck.h"
#include "sph_solver.h"
#include "sph_system.hpp"
#include "surface_correction.hpp"
#include "update_body_relation.hpp"
#include "update_cell_linked_list.hpp"

#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
ParticleDynamicsGroup &ParticleGeneration::randomizeParticlePositions(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, HostMethods &host_methods)
{
    auto &randomize_particle_position = host_methods.addParticleDynamicsGroup();
    for (const auto &relax_body_config : config_manager.entitiesWith<RelaxationBodyConfig>())
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
        randomize_particle_position.add(
            &host_methods.template addStateDynamics<RandomizeParticlePositionCK>(
                real_body, relax_body_config->randomization_));
    }
    return randomize_particle_position;
}
//=================================================================================================//
ParticleDynamicsGroup &ParticleGeneration::addDummyBodiesCellLinkedListDynamics(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, MainMethods &main_methods)
{
    ParticleDynamicsGroup &dummy_cell_linked_list = main_methods.addParticleDynamicsGroup();
    for (const auto &body_config : config_manager.entitiesWith<SPHBodyConfig>())
    {
        if (!config_manager.hasEntity<RelaxationBodyConfig>(body_config->name_))
        {
            RealBody &real_body = relaxation_system.getBodyByName<RealBody>(body_config->name_);
            dummy_cell_linked_list.add(&main_methods.addCellLinkedListDynamics(real_body));
        }
    }
    return dummy_cell_linked_list;
}
//=================================================================================================//
ParticleDynamicsGroup &ParticleGeneration::addConfigurationDynamics(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, MainMethods &main_methods)
{
    auto relax_bodies_config = config_manager.entitiesWith<RelaxationBodyConfig>();
    ParticleDynamicsGroup &configuration_update = main_methods.addParticleDynamicsGroup();
    for (const auto &relax_body_config : relax_bodies_config)
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
        configuration_update.add(&main_methods.addCellLinkedListDynamics(real_body));
    }

    for (const auto &relax_body_config : relax_bodies_config)
    {
        auto &inner_relation = relaxation_system.getRelationByName<
            Inner<Relation<RealBody>>>(relax_body_config->name_);

        configuration_update.add(&main_methods.addRelationDynamics(inner_relation));
        for (const auto &db_config : relax_body_config->dependent_bodies_)
        {
            auto &contact_relation = relaxation_system.getRelationByName<
                Contact<Relation<RealBody, RealBody>>>(relax_body_config->name_ + db_config);
            configuration_update.add(&main_methods.addRelationDynamics(contact_relation));
        }
    }
    return configuration_update;
}
//=================================================================================================//
void ParticleGeneration::addRelaxationResidue(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, MainMethods &main_methods)
{
    ParticleDynamicsGroup &residue_independent = main_methods.addParticleDynamicsGroup();
    ParticleDynamicsGroup &residue_dependent = main_methods.addParticleDynamicsGroup();
    ParticleDynamicsGroup &level_set_integral = main_methods.addParticleDynamicsGroup();

    for (const auto &relax_body_config : config_manager.entitiesWith<RelaxationBodyConfig>())
    {
        auto &inner_relation = relaxation_system.getRelationByName<
            Inner<Relation<RealBody>>>(relax_body_config->name_);

        if (relax_body_config->dependent_bodies_.empty())
        {
            residue_independent.add(&main_methods.template addInteractionDynamics<
                                    KernelGradientIntegral, NoKernelCorrectionCK>(inner_relation));
        }
        else
        {
            auto &residual_dynamics = main_methods.template addInteractionDynamics<
                KernelGradientIntegral, NoKernelCorrectionCK>(inner_relation);
            residue_dependent.add(&residual_dynamics);

            for (const auto &db_config : relax_body_config->dependent_bodies_)
            {
                auto &contact_relation = relaxation_system.getRelationByName<
                    Contact<Relation<RealBody, RealBody>>>(relax_body_config->name_ + db_config);
                residual_dynamics.template addPostContactInteraction<Boundary, NoKernelCorrectionCK>(contact_relation);
            }
        }

        if (relax_body_config->with_level_set_)
        {
            RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
            LevelSetShape &level_set_shape = config_manager.getEntity<LevelSetShape>(relax_body_config->name_);
            level_set_integral.add(&main_methods.template addStateDynamics<
                                    LevelsetKernelGradientIntegral>(real_body, level_set_shape));
        }
    }

    auto &iterative_stepper = sph_solver_ptr_->getIterativeStepper();
    relaxation_pipeline_.insert_hook(
        RelaxationHookPoint::RelaxationResidue, [&]()
        { 
            residue_independent.exec(); 
            if(iterative_stepper.getIterationStep() > 100) //delay 100 steps
            {
                residue_dependent.exec();
            }
            level_set_integral.exec(); });
}
//=================================================================================================//
BaseDynamics<Real> &ParticleGeneration::addRelaxationScaling(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, MainMethods &main_methods)
{
    auto &relaxation_scaling = main_methods.template addReduceDynamicsGroup<ReduceMin<Real>>();
    for (const auto &relax_body_config : config_manager.entitiesWith<RelaxationBodyConfig>())
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
        relaxation_scaling.add(&main_methods.template addReduceDynamics<RelaxationScalingCK>(real_body));
    }
    return relaxation_scaling;
}
//=================================================================================================//
ParticleDynamicsGroup &ParticleGeneration::addRelaxationPositionUpdate(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, MainMethods &main_methods)
{
    ParticleDynamicsGroup &position_update = main_methods.addParticleDynamicsGroup();
    for (const auto &relax_body_config : config_manager.entitiesWith<RelaxationBodyConfig>())
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
        position_update.add(&main_methods.template addStateDynamics<PositionRelaxationCK>(real_body));
        if (relax_body_config->with_level_set_)
        {
            LevelSetShape &level_set_shape = config_manager.getEntity<LevelSetShape>(relax_body_config->name_);
            auto *near_body_surface =
                config_manager.emplaceEntity<NearShapeSurface>(real_body.Name(), real_body, level_set_shape);
            position_update.add(&main_methods.template addStateDynamics<LevelsetBounding>(*near_body_surface));
        }
    }
    return position_update;
}
//=================================================================================================//
ParticleDynamicsGroup &ParticleGeneration::addBodyNormalDirection(
    RelaxationSystem &relaxation_system, EntityManager &config_manager, HostMethods &host_methods)
{
    ParticleDynamicsGroup &normal_direction_update = host_methods.addParticleDynamicsGroup();
    for (const auto &body_config : config_manager.entitiesWith<SPHBodyConfig>())
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(body_config->name_);
        if (body_config->is_solid_body_)
        {
            normal_direction_update.add(&host_methods.template addStateDynamics<NormalFromBodyShapeCK>(real_body));
            real_body.getBaseParticles().template addEvolvingVariable<Vecd>("NormalDirection");
            real_body.getBaseParticles().template addEvolvingVariable<Real>("SignedDistance");
        }
    }
    return normal_direction_update;
}
//=================================================================================================//
void ParticleGeneration::addRelaxationConstraintsIfPresent(
    RelaxationSystem &relaxation_system, EntityManager &config_manager,
    MainMethods &main_methods, const json &config)
{
    ParticleDynamicsGroup &relaxation_constraints = main_methods.addParticleDynamicsGroup();

    for (const auto &body_config : config_manager.entitiesWith<SPHBodyConfig>())
    {
        const std::string body_name = body_config->name_;
        if (!config_manager.hasEntity<RelaxationBodyConfig>(body_name))
            continue;

        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(body_name);
        StdVec<OrientedBox *> &blockers = config_manager.getEntity<StdVec<OrientedBox *>>(body_name + "Blockers");
        for (const auto &blocker : blockers)
        {
            auto &body_part = real_body.addBodyPart<OrientedBoxByParticle>(*blocker);
            relaxation_constraints.add(
                &main_methods.template addStateDynamics<OrientedBoxConstraint, CovariantVectorAxis>(
                    body_part, "KernelGradientIntegral", 0));

            auto &initial_constraint = main_methods.template addStateDynamics<FixConstraintCK>(body_part);
            relaxation_pipeline_.insert_hook(RelaxationHookPoint::Initialization, [&]()
                                             { initial_constraint.exec(); });
        }

        StdVec<Shape *> &inserts = config_manager.getEntity<StdVec<Shape *>>(body_name + "Inserts");
        for (const auto &insert : inserts)
        {
            auto &body_part = real_body.addBodyPart<BodyRegionByParticle>(*insert);
            relaxation_constraints.add(
                &main_methods.template addStateDynamics<FixConstraintCK>(body_part));
        }
    }

    if (config.contains("relaxation_constraints"))
    {
        for (const auto &rc : config.at("relaxation_constraints"))
        {
            const std::string body_name = rc.at("body_name").get<std::string>();
            RealBody &real_body = relaxation_system.getBodyByName<RealBody>(body_name);
            OrientedBox &constraint_region = config_manager.getEntity<
                OrientedBox>(rc.at("oriented_box").get<std::string>());
            auto &body_part = real_body.addBodyPart<OrientedBoxByParticle>(constraint_region);
            std::string type = rc.at("type").get<std::string>();
            if (type == "normal")
            {
                relaxation_constraints.add(
                    &main_methods.template addStateDynamics<OrientedBoxConstraint, CovariantVectorAxis>(
                        body_part, "KernelGradientIntegral", 0));

                auto &initial_constraint = main_methods.template addStateDynamics<FixConstraintCK>(body_part);
                relaxation_pipeline_.insert_hook(RelaxationHookPoint::Initialization, [&]()
                                                 { initial_constraint.exec(); });
            }
            else
            {
                relaxation_constraints.add(
                    &main_methods.template addStateDynamics<FixConstraintCK>(body_part));
            }
        }
    }

    relaxation_pipeline_.insert_hook(RelaxationHookPoint::Constraints, [&]()
                                     { relaxation_constraints.exec(); });
}
//=================================================================================================//
} // namespace SPH
