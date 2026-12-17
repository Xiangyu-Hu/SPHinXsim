#include "solid_dynamics_builder.hpp"

#include "base_body.hpp"
#include "base_particles.hpp"
#include "body_builder.h"
#include "constraint_builder.h"
#include "kernel_correction_ck.hpp"
#include "material_builder.h"
#include "predefined_bodies.h"
#include "simbody_system.h"
#include "solid_constraint.hpp"
#include "sph_simulation.h"
#include "sph_system.hpp"
#include "structure_surface_motion.h"

namespace SPH
{
//=================================================================================================//
using namespace solid_dynamics;
//=================================================================================================//
ParticleDynamicsGroup &SolidDynamicsBuilder::buildLinearCorrectionMatrix(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto elastic_bodies_config = config_manager.entitiesWith<ElasticBodyConfig>();

    auto &elastic_correction_matrix = main_methods.addParticleDynamicsGroup();
    for (const auto &elastic_body_config : elastic_bodies_config)
    {
        std::string body_name = elastic_body_config->name_;
        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<SolidBody>>>(body_name);
        elastic_correction_matrix.add(
            &main_methods.addInteractionDynamics<LinearCorrectionMatrix, WithUpdate>(inner_relation));
    }
    return elastic_correction_matrix;
}
//=================================================================================================//
ParticleDynamicsGroup &SolidDynamicsBuilder::buildElasticRelaxation(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto elastic_bodies_config = config_manager.entitiesWith<ElasticBodyConfig>();

    auto &elastic_relaxation_1st_half = main_methods.addParticleDynamicsGroup();
    auto &constraints = main_methods.addParticleDynamicsGroup();
    auto &elastic_relaxation_2nd_half = main_methods.addParticleDynamicsGroup();
    for (const auto &elastic_body_config : elastic_bodies_config)
    {
        std::string body_name = elastic_body_config->name_;
        auto &inner_relation = sph_system.getRelationByName<
            Inner<Relation<SolidBody>>>(body_name);

        buildElasticRelaxation1stHalf(
            config_manager, elastic_relaxation_1st_half, main_methods, inner_relation);

        auto &solid_body = sph_system.getBodyByName<SolidBody>(body_name);
        auto &body_constraints = ConstraintBuilder::addFixedConstraintIfPresent(
            config_manager, main_methods, solid_body);
        if (body_constraints.hasDynamics())
        {
            constraints.add(body_constraints);
        }

        elastic_relaxation_2nd_half.add(
            &main_methods.template addInteractionDynamicsOneLevel<
                StructureIntegration2ndHalf>(inner_relation));
    }

    auto &solid_relaxation = main_methods.addParticleDynamicsGroup();
    solid_relaxation.add(&elastic_relaxation_1st_half);
    if (constraints.hasDynamics())
    {
        solid_relaxation.add(&constraints);
    }
    solid_relaxation.add(&elastic_relaxation_2nd_half);

    return solid_relaxation;
}
//=================================================================================================//

BaseDynamics<Real> &SolidDynamicsBuilder::buildElasticAcousticTimeStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto elastic_bodies_config = config_manager.entitiesWith<ElasticBodyConfig>();

    auto &elastic_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();
    for (const auto &elastic_body_config : elastic_bodies_config)
    {
        std::string body_name = elastic_body_config->name_;
        auto &solid_body = sph_system.getBodyByName<SolidBody>(body_name);
        if (solid_body.isMatterMaterial<ElasticSolid>())
        {
            elastic_time_step.add(&main_methods.addReduceDynamics<AcousticTimeStepCK>(solid_body));
        }
    }
    return elastic_time_step;
}
//=================================================================================================//
void SolidDynamicsBuilder::buildSolidsDynamicsIfPresentInFluid(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto elastic_bodies_config = config_manager.entitiesWith<ElasticBodyConfig>();
    if (elastic_bodies_config.empty())
        return;

    auto &elastic_correction_matrix = buildLinearCorrectionMatrix(sim, main_methods);
    auto &solid_relaxation = buildElasticRelaxation(sim, main_methods);
    auto &solid_time_step = buildElasticAcousticTimeStep(sim, main_methods);
    
    auto &initialize_displacement = main_methods.addParticleDynamicsGroup();
    auto &update_average_velocity = main_methods.addParticleDynamicsGroup();
    auto &elastic_normal_direction = main_methods.addParticleDynamicsGroup();
    for (const auto &elastic_body_config : elastic_bodies_config)
    {
        std::string body_name = elastic_body_config->name_;
        auto &solid_body = sph_system.getBodyByName<SolidBody>(body_name);

        initialize_displacement.add(
            &main_methods.addStateDynamics<
                FSI::InitializeDisplacementCK>(solid_body));

        update_average_velocity.add(
            &main_methods.addStateDynamics<
                FSI::UpdateAverageVelocityAndAccelerationCK>(solid_body));

        elastic_normal_direction.add(
            &main_methods.addStateDynamics<
                UpdateElasticNormalDirectionCK>(solid_body));
    }

    auto &initialization_pipeline = sim.getInitializationPipeline();
    initialization_pipeline.insert_hook(
        InitializationHookPoint::InitialCondition, [&]()
        { elastic_correction_matrix.exec(); });

    auto &simulation_pipeline = sim.getSimulationPipeline();
    auto &time_stepper = sim.getSPHSolver().getTimeStepper();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::CouplingSynchronization, [&]()
        {
                initialize_displacement.exec();
                Real dt = time_stepper.getGlobalTimeStepSize();
                time_stepper.integrateMatchedTimeInterval(solid_relaxation, dt, solid_time_step);
                update_average_velocity.exec(time_stepper.getGlobalTimeStepSize()); });

    simulation_pipeline.insert_hook(
        SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
        { elastic_normal_direction.exec(); });

    if (config_manager.getEntity<RestartConfig>("RestartConfig").restore_step_ != 0)
    {
        initialization_pipeline.insert_hook(
            InitializationHookPoint::UpdateStateAfterRestart, [&]()
            { elastic_normal_direction.exec(); });
    }
}
//=================================================================================================//
void SolidDynamicsBuilder::buildSimbodyConstraintsIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");

    bool has_simbody_constraint = false;
    for (const auto &solid_config : solid_bodies_config)
    {
        std::string body_name = solid_config->name_;
        if (config_manager.hasEntity<SimbodyConstraintConfig>(body_name))
            has_simbody_constraint = true;
    }

    if (!has_simbody_constraint)
    {
        return;
    }

    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();
    StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();

    auto &simbody_system = sph_system.getSimbodySystem();
    for (const auto &solid_config : solid_bodies_config)
    {
        std::string body_name = solid_config->name_;
        if (config_manager.hasEntity<SimbodyConstraintConfig>(body_name))
        {
            RealBody &real_body = sph_system.getBodyByName<RealBody>(body_name);
            ConstraintBuilder::buildSimbodyMobilizedBody(
                config_manager, simbody_system, real_body);
        }
    }
    simbody_system.initializeStateForIntegrator();
    simbody_system.checkInitialSimbodyState();

    auto &restart_config = config_manager.getEntity<RestartConfig>("RestartConfig");

    simulation_pipeline.insert_hook(
        SimulationHookPoint::ExtraOutput, [&]()
        { 
                        UnsignedInt iteration_step = time_stepper.getIterationStep();
                        if (iteration_step % restart_config.save_interval_ == 0)
                        {
                            simbody_system.writeStateToXml(iteration_step);
                        } });

    if (restart_config.restore_step_ != 0)
    {
        simbody_system.readStateFromXml(restart_config.restore_step_);
    }

    auto &simbody_constraints = main_methods.addParticleDynamicsGroup();
    StdVec<SolidBodyPartForSimbodyCK *> all_constrained_body_parts =
        config_manager.entitiesWith<SolidBodyPartForSimbodyCK>();
    for (auto &body_part : all_constrained_body_parts)
    {
        simbody_constraints.add(
            &main_methods.template addStateDynamics<
                solid_dynamics::ConstraintBodyPartBySimBodyCK>(*body_part, simbody_system));
    }

    simulation_pipeline.insert_hook(
        SimulationHookPoint::PositionConstraint, [&]()
        {
                // (A) move the mobilized body to the target state at the current physical time
                Real t_target = time_stepper.getPhysicalTime();
                if (t_target > simbody_system.getSimbodySystemTime())
                {
                    simbody_system.stepSimbodySystemTo(t_target);
                }
                // (B) carry out the constraint
                simbody_constraints.exec(); });
}
//=================================================================================================//
} // namespace SPH