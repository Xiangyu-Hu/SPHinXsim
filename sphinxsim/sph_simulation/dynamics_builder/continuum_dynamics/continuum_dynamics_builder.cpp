#include "continuum_dynamics_builder.h"

#include "base_body.hpp"
#include "constraint_builder.h"
#include "continuum_dynamics_variable_ck.hpp"
#include "density_regularization.hpp"
#include "fluid_time_step_ck.hpp"
#include "general_continuum.hpp"
#include "io_base_ck.hpp"
#include "kernel_correction_ck.hpp"
#include "particle_method_container.h"
#include "predefined_bodies.h"
#include "recording_builder.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"
#include "stress_diffusion_ck.hpp"
#include "weakly_compressible_fluid.hpp"

namespace SPH
{
//=================================================================================================//
BaseDynamics<void> &ContinuumDynamicsBuilder::addAdvectionStepSetup(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &advection_step_setup = main_methods.addParticleDynamicsGroup();

    for (const auto &cb : continuum_bodies_config)
    {
        auto &continuum_body = sph_system.getBodyByName<RealBody>(cb->name_);
        advection_step_setup.add(&main_methods.addStateDynamics<fluid_dynamics::AdvectionStepSetup>(
            continuum_body));
    }
    return advection_step_setup;
}
//=================================================================================================//
BaseDynamics<void> &ContinuumDynamicsBuilder::addUpdateParticlePosition(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &update_particle_position = main_methods.addParticleDynamicsGroup();

    for (const auto &cb : continuum_bodies_config)
    {
        auto &continuum_body = sph_system.getBodyByName<RealBody>(cb->name_);
        update_particle_position.add(
            &main_methods.addStateDynamics<fluid_dynamics::UpdateParticlePosition>(continuum_body));
    }
    return update_particle_position;
}
//=================================================================================================//
BaseDynamics<Real> &ContinuumDynamicsBuilder::addAdvectionTimeStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &advection_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();
    auto &continuum_solver_parameters = config_manager.getEntity<ContinuumSolverParameters>(
        "ContinuumSolverParameters");

    for (const auto &cb : continuum_bodies_config)
    {
        auto &continuum_body = sph_system.getBodyByName<RealBody>(cb->name_);
        advection_time_step.add(&main_methods.addReduceDynamics<fluid_dynamics::AdvectionTimeStepCK>(
            continuum_body, Real(1), continuum_solver_parameters.advection_cfl_));
    }
    return advection_time_step;
}
//=================================================================================================//
BaseDynamics<Real> &ContinuumDynamicsBuilder::addAcousticTimeStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &acoustic_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();
    auto &continuum_solver_parameters = config_manager.getEntity<ContinuumSolverParameters>(
        "ContinuumSolverParameters");

    for (const auto &cb : continuum_bodies_config)
    {
        auto &continuum_body = sph_system.getBodyByName<RealBody>(cb->name_);
        acoustic_time_step.add(
            &main_methods.addReduceDynamics<
                fluid_dynamics::AcousticTimeStepCK<WeaklyCompressibleFluid>>(
                continuum_body, continuum_solver_parameters.acoustic_cfl_));
    }
    return acoustic_time_step;
}
//=================================================================================================//
BaseDynamics<void> &ContinuumDynamicsBuilder::addLinearCorrectionMatrix(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &linear_correction_matrix = main_methods.addParticleDynamicsGroup();
    auto &continuum_solver_parameters = config_manager.getEntity<
        ContinuumSolverParameters>("ContinuumSolverParameters");

    for (const auto &cb : continuum_bodies_config)
    {
        std::string body_name = cb->name_;
        if (!config_manager.hasEntity<PlasticContinuum>(body_name + "PlasticContinuum"))
        {
            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<RealBody>>>(body_name);
            linear_correction_matrix.add(
                &main_methods.template addInteractionDynamicsWithUpdate<LinearCorrectionMatrix>(
                    inner_relation, continuum_solver_parameters.linear_correction_matrix_coeff_));
        }
    }
    return linear_correction_matrix;
}
//=================================================================================================//
void ContinuumDynamicsBuilder::buildDensityRegularizationIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &density_regularization = main_methods.addParticleDynamicsGroup();

    for (const auto &cb_src : continuum_bodies_config)
    {
        std::string body_name = cb_src->name_;
        if (!config_manager.hasEntity<PlasticContinuum>(body_name + "PlasticContinuum"))
        {
            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<RealBody>>>(body_name);
            density_regularization.add(
                &main_methods.template addInteractionDynamics<fluid_dynamics::CompressionSummation>(
                    inner_relation));
            auto &continuum_body = sph_system.getBodyByName<RealBody>(body_name);
            density_regularization.add(
                &main_methods.template addStateDynamics<
                    fluid_dynamics::DensityRegularization, WeaklyCompressibleFluid, fluid_dynamics::Failure>(
                    continuum_body));
        }
    }

    if (density_regularization.hasDynamics())
    {
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterUpdateConfiguration, [&]()
            { density_regularization.exec(); });
    }
}
//=================================================================================================//
void ContinuumDynamicsBuilder::buildStressDiffusionIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &stress_diffusion = main_methods.addParticleDynamicsGroup();

    for (const auto &cb_src : continuum_bodies_config)
    {
        std::string body_name = cb_src->name_;
        if (config_manager.hasEntity<PlasticContinuum>(body_name + "PlasticContinuum"))
        {
            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<RealBody>>>(body_name);
            stress_diffusion.add(
                &main_methods.template addInteractionDynamics<
                    continuum_dynamics::StressDiffusionCK>(inner_relation));

            auto &continuum_body = sph_system.getBodyByName<RealBody>(body_name);
            auto &body_state_recorder = RecordingBuilder::getBodyStatesRecording(sph_system, main_methods);
            body_state_recorder.template addDerivedVariableToWrite<
                continuum_dynamics::VerticalStressCK>(continuum_body);
            body_state_recorder.template addDerivedVariableToWrite<
                continuum_dynamics::AccDeviatoricPlasticStrainCK>(continuum_body);
        }
    }

    if (stress_diffusion.hasDynamics())
    {
        auto &time_stepper = sim.getSPHSolver().getTimeStepper();
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::BeforeMainPhysicalTimeStep, [&]()
            {   Real dt = time_stepper.getGlobalTimeStepSize();
                stress_diffusion.exec(dt); });
    }
}
//=================================================================================================//
void ContinuumDynamicsBuilder::buildConstraintsIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &constraints = main_methods.addParticleDynamicsGroup();

    for (const auto &cb : continuum_bodies_config)
    {
        std::string body_name = cb->name_;
        auto &continuum_body = sph_system.getBodyByName<RealBody>(body_name);
        auto &body_constraints = ConstraintBuilder::addFixedConstraintIfPresent(
            config_manager, main_methods, continuum_body);
        if (body_constraints.hasDynamics())
        {
            constraints.add(body_constraints);
        }
    }

    if (constraints.hasDynamics())
    {
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::BoundaryCondition, [&]()
            { constraints.exec(); });
    }
}
//=================================================================================================//
} // namespace SPH
