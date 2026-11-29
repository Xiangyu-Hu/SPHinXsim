#include "particle_generation.h"

#include "base_body.hpp"
#include "base_particle_generator.hpp"
#include "base_particles.hpp"
#include "geometry_builder.h"
#include "io_base_ck.hpp"
#include "level_set_shape.hpp"
#include "particle_generator_lattice.h"
#include "particle_method_container.h"
#include "recording_builder.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"

#include <iomanip>
#include <iostream>
#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
ParticleGeneration::ParticleGeneration(SPHSimulation &sim, const json &config)
{
    EntityManager &config_manager = sim.getConfigManager();
    defineGenerationAndRelaxationConfig(config_manager, config);
}
//=================================================================================================//
ParticleGeneration::~ParticleGeneration() = default;
//=================================================================================================//
void ParticleGeneration::defineGenerationAndRelaxationConfig(
    EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    for (const auto &bd : config.at("bodies"))
    {
        std::string body_name = bd.at("name").get<std::string>();
        SPHBodyConfig &sph_body_config = *config_manager.emplaceEntity<SPHBodyConfig>(body_name);
        sph_body_config.name_ = body_name;

        if (bd.contains("solid_body"))
        {
            sph_body_config.is_solid_body_ = true;
            sph_body_config.h_spacing_ratio_ = 1.15;

            auto sb_config = bd.at("solid_body");
            if (sb_config.contains("refinement_to_global"))
            {
                Real ratio = scaling_config.jsonToReal(sb_config.at("refinement_to_global"), "Dimensionless");
                sph_body_config.refinement_to_global_ = ratio;
            }
        }

        if (bd.contains("relaxation"))
        {
            config_manager.emplaceEntity<RelaxationBodyConfig>(
                body_name, parseRelaxationBodyConfig(config_manager, body_name, bd.at("relaxation")));
        }

        StdVec<OrientedBox *> &blockers = *config_manager.emplaceEntity<
            StdVec<OrientedBox *>>(body_name + "Blockers", StdVec<OrientedBox *>{});

        if (bd.contains("blockers"))
        {
            for (const auto &blocker : bd.at("blockers"))
            {
                blockers.push_back(&config_manager.getEntity<OrientedBox>(blocker.get<std::string>()));
            }
        }

        StdVec<Shape *> &inserts = *config_manager.emplaceEntity<
            StdVec<Shape *>>(body_name + "Inserts", StdVec<Shape *>{});

        if (bd.contains("box_shape_inserts"))
        {
            for (const auto &insert : bd.at("box_shape_inserts"))
            {
                inserts.push_back(&config_manager.getEntity<GeometricShapeBox>(insert.get<std::string>()));
            }
        }

#ifdef SPHINXSYS_3D
        if (bd.contains("cylinder_shape_inserts"))
        {
            for (const auto &insert : bd.at("cylinder_shape_inserts"))
            {
                inserts.push_back(&config_manager.getEntity<GeometricShapeCylinder>(insert.get<std::string>()));
            }
        }
#endif
    }
}
//=================================================================================================//
void ParticleGeneration::buildParticleGeneration(SPHSimulation &sim, const json &config)
{
    //----------------------------------------------------------------------
    //	Build up an SPHSystem and IO environment.
    //----------------------------------------------------------------------
    EntityManager &config_manager = sim.getConfigManager();
    RelaxationSystem &relaxation_system = defineRelaxationSystem(config_manager, config);
    //----------------------------------------------------------------------
    addAllBodies(relaxation_system, config_manager);
    defineBodyRelations(relaxation_system, config_manager);
    //----------------------------------------------------------------------
    // Define SPH solver with particle methods and execution policies.
    // Generally, the host methods should be able to run immediately.
    //----------------------------------------------------------------------
    SPHSolver &sph_solver = defineSPHSolver(relaxation_system, config);
    auto &host_methods = sph_solver.getHostMethodContainer();
    auto &randomize_particle_position = randomizeParticlePositions(relaxation_system, config_manager, host_methods);

    auto &main_methods = sph_solver.getMainMethodContainer();
    RecordingBuilder::createBodyStatesRecording(relaxation_system, main_methods);
    auto &body_update_configuration = addConfigurationDynamics(relaxation_system, config_manager, main_methods);
    addRelaxationResidue(relaxation_system, config_manager, main_methods);
    auto &relaxation_scaling = addRelaxationScaling(relaxation_system, config_manager, main_methods);
    auto &update_particle_position = addRelaxationPositionUpdate(relaxation_system, config_manager, main_methods);
    auto &dummy_cell_linked_list = addDummyBodiesCellLinkedListDynamics(relaxation_system, config_manager, main_methods);
    //----------------------------------------------------------------------
    //	Define simple file input and outputs functions.
    //----------------------------------------------------------------------
    RecordingBuilder::finalizeBodyStatesRecording(relaxation_system, config_manager, config);
    auto &write_particle_reload_files = main_methods.addIODynamics<ReloadParticleIOCK>(relaxation_system);
    auto &body_state_recorder = RecordingBuilder::getBodyStatesRecording(relaxation_system);
    //----------------------------------------------------------------------
    //	Define stepper method, screen output.
    //----------------------------------------------------------------------
    auto &iterative_stepper = sph_solver.getIterativeStepper();
    //----------------------------------------------------------------------
    //	Out initial particle distribution after setting up.
    //----------------------------------------------------------------------
    body_state_recorder.writeToFile(0);
    //----------------------------------------------------------------------
    //	Define particle relaxation simulation.
    //----------------------------------------------------------------------
    relaxation_pipeline_.main_steps.push_back(
        [&]()
        {
            randomize_particle_position.exec();
            relaxation_pipeline_.run_hooks(RelaxationHookPoint::Initialization);
            dummy_cell_linked_list.exec();

            while (iterative_stepper.getIterationStep() < relaxation_parameters_.total_iterations)
            {
                body_update_configuration.exec();

                relaxation_pipeline_.run_hooks(RelaxationHookPoint::RelaxationResidue);
                Real relaxation_step = relaxation_scaling.exec();
                relaxation_pipeline_.run_hooks(RelaxationHookPoint::Constraints);
                update_particle_position.exec(relaxation_step);

                UnsignedInt ite_p = iterative_stepper.incrementIterationStep();
                if (iterative_stepper.isScreeningStep())
                {
                    std::cout << std::fixed << std::setprecision(9)
                              << "Relaxation steps N = " << ite_p << "\n";
                    body_state_recorder.writeToFile(ite_p);
                }
            }

            std::cout << "\n---------------------------------------" << std::endl;
            std::cout << "The physics relaxation process finish !" << std::endl;
            std::cout << "---------------------------------------" << std::endl;
        });

    //----------------------------------------------------------------------
    // Define optional methods using hooking point in stage pipelines.
    //----------------------------------------------------------------------
    addRelaxationConstraintsIfPresent(relaxation_system, config_manager, main_methods, config);
    //----------------------------------------------------------------------
    //	Run on CPU after relaxation finished and output results.
    //----------------------------------------------------------------------
    auto &body_normal_direction = addBodyNormalDirection(
        relaxation_system, config_manager, host_methods);
    //----------------------------------------------------------------------
    // Define after relaxation steps using hooking point in stage pipelines.
    //----------------------------------------------------------------------
    reload_io_pipeline_.main_steps.push_back(
        [&]()
        {
            body_normal_direction.exec();
            write_particle_reload_files.writeToFile();

            std::cout << "\n---------------------------------------" << std::endl;
            std::cout << "The particle reload files ready !" << std::endl;
            std::cout << "---------------------------------------" << std::endl;
        });
}
//=================================================================================================//
void ParticleGeneration::runRelaxation(EntityManager &config_manager, bool skip_relaxation)
{
    if (skip_relaxation)
    {
        std::cout << "\n---------------------------------------" << std::endl;
        std::cout << "Restart resume detected: reusing existing particle reload "
                     "files, skipping (non-deterministic) particle relaxation."
                  << std::endl;
        std::cout << "---------------------------------------" << std::endl;
        return;
    }

    if (!config_manager.entitiesWith<RelaxationBodyConfig>().empty())
    {
        for (auto &step : relaxation_pipeline_.main_steps)
        {
            step();
        }
    }

    for (auto &step : reload_io_pipeline_.main_steps)
    {
        step();
    }
}
//=================================================================================================//
RelaxationSystem &ParticleGeneration::defineRelaxationSystem(
    EntityManager &config_manager, const json &config)
{
    auto &system_config = config_manager.getEntity<SystemDomainConfig>("SystemDomainConfig");
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    relaxation_system_ptr_ = std::make_unique<RelaxationSystem>(
        system_config.system_bounds_, system_config.particle_spacing_);
    relaxation_system_ptr_->writeSystemDomainShapeToVtp(scaling_config.getScalingRef("Length"));
    return *relaxation_system_ptr_.get();
}
//=================================================================================================//
SPHSolver &ParticleGeneration::defineSPHSolver(RelaxationSystem &relaxation_system, const json &config)
{
    if (config.contains("relaxation_parameters"))
    {
        relaxation_parameters_ = parseRelaxationParameters(config.at("relaxation_parameters"));
    }
    sph_solver_ptr_ = std::make_unique<SPHSolver>(relaxation_system);
    return *sph_solver_ptr_.get();
}
//=================================================================================================//
RelaxationParameters ParticleGeneration::parseRelaxationParameters(const json &config)
{
    RelaxationParameters parameters;
    if (config.contains("total_iterations"))
        parameters.total_iterations = config.at("total_iterations").get<UnsignedInt>();
    return parameters;
}
//=================================================================================================//
void ParticleGeneration::addAllBodies(
    RelaxationSystem &relaxation_system, EntityManager &config_manager)
{
    for (const auto &sph_body_config : config_manager.entitiesWith<SPHBodyConfig>())
    {
        std::string body_name = sph_body_config->name_;
        Shape &shape = config_manager.getEntity<Shape>(body_name);
        auto &real_body = relaxation_system.addBody<RealBody>(shape, body_name);
        real_body.defineAdaptationRatios(
            sph_body_config->h_spacing_ratio_, sph_body_config->refinement_to_global_);

        if (config_manager.hasEntity<RelaxationBodyConfig>(body_name))
        {
            auto &relax_body_config = config_manager.getEntity<RelaxationBodyConfig>(body_name);
            if (relax_body_config.with_level_set_ && relax_body_config.level_set_shape_.empty())
            {
                LevelSetShape &level_set_shape =
                    real_body.defineBodyLevelSetShape(par_ck, 2.0).writeLevelSet();
                config_manager.addEntity(body_name, &level_set_shape);
            }
            else if (relax_body_config.with_level_set_)
            {
                // Particles are still generated from the body shape; only the relaxation uses this level set.
                config_manager.emplaceEntity<LevelSetShape>(
                                  body_name, par_ck, relaxation_system, real_body.getSPHAdaptation(),
                                  config_manager.getEntity<Shape>(relax_body_config.level_set_shape_), 2.0)
                    ->writeLevelSet();
            }
        }

        StdVec<OrientedBox *> &blockers = config_manager.getEntity<StdVec<OrientedBox *>>(body_name + "Blockers");
        StdVec<Shape *> &inserts = config_manager.getEntity<StdVec<Shape *>>(body_name + "Inserts");
        real_body.generateParticles<BaseParticles, Lattice>(blockers, inserts);
    }
}
//=================================================================================================//
RelaxationBodyConfig ParticleGeneration::parseRelaxationBodyConfig(
    EntityManager &config_manager, std::string body_name, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    RelaxationBodyConfig relax_body_config;
    relax_body_config.name_ = body_name;

    if (config.contains("randomization"))
    {
        relax_body_config.randomization_ =
            scaling_config.jsonToReal(config.at("randomization"), "Dimensionless");
    }

    if (config.contains("level_set"))
    {
        relax_body_config.with_level_set_ = true;
        if (config.at("level_set").contains("shape"))
            relax_body_config.level_set_shape_ = config.at("level_set").at("shape").get<std::string>();
    }

    if (config.contains("dependent_bodies"))
    {
        relax_body_config.dependent_bodies_ = config.at("dependent_bodies").get<std::vector<std::string>>();
    }

    return relax_body_config;
}
//=================================================================================================//
void ParticleGeneration::defineBodyRelations(RelaxationSystem &relaxation_system, EntityManager &config_manager)
{
    for (const auto &relax_body_config : config_manager.entitiesWith<RelaxationBodyConfig>())
    {
        RealBody &real_body = relaxation_system.getBodyByName<RealBody>(relax_body_config->name_);
        relaxation_system.addInnerRelation(real_body);

        if (!relax_body_config->dependent_bodies_.empty())
        {
            for (const auto &dependent_body_name : relax_body_config->dependent_bodies_)
            {
                RealBody &dependent_body = relaxation_system.getBodyByName<RealBody>(dependent_body_name);
                relaxation_system.addContactRelation(real_body, dependent_body);
            }
        }
    }
}
//=================================================================================================//
} // namespace SPH
