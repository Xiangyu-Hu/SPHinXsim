#include "fluid_dynamics_builder.hpp"

#include "bidirectional_boundary_ck.hpp"
#include "fluid_time_step_ck.hpp"
#include "general_reduce_ck.hpp"
#include "kernel_gradient_integral.hpp"
#include "particle_sort_ck.hpp"
#include "sph_simulation.h"
#include "subscale_buoyancy.hpp"
#include "surface_indication_ck.hpp"
#include "transport_velocity_correction_ck.hpp"
#include "viscosity.h"
#include "viscous_force.hpp"

#include <cmath>
#include <iostream>

namespace SPH
{
//=================================================================================================//
using namespace fluid_dynamics;
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addAdvectionStepSetup(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &advection_step_setup = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(fb->name_);
        advection_step_setup.add(&main_methods.addStateDynamics<AdvectionStepSetup>(
            fluid_body));
    }
    return advection_step_setup;
}
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addUpdateParticlePosition(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &update_particle_position = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(fb->name_);
        update_particle_position.add(
            &main_methods.addStateDynamics<UpdateParticlePosition>(fluid_body));
    }
    return update_particle_position;
}
//=================================================================================================//
BaseDynamics<Real> &FluidDynamicsBuilder::addAdvectionTimeStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &advection_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();
    auto &fluid_solver_parameters = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        advection_time_step.add(&main_methods.addReduceDynamics<AdvectionTimeStepCK>(
            fluid_body, fluid_solver_parameters.max_velocity_factor_,
            fluid_solver_parameters.advection_cfl_));
    }
    return advection_time_step;
}
//=================================================================================================//
BaseDynamics<Real> &FluidDynamicsBuilder::addAcousticTimeStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &acoustic_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();

    for (const auto &fb : fluid_bodies_config)
    {
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(fb->name_);
        acoustic_time_step.add(&addAcousticTimeStepForOneBody(sim, fluid_body, main_methods));
    }
    return acoustic_time_step;
}
//=================================================================================================//
BaseDynamics<Real> &FluidDynamicsBuilder::addAcousticTimeStepForOneBody(
    SPHSimulation &sim, FluidBody &fluid_body, MainMethods &main_methods)
{
    auto &config_manager = sim.getConfigManager();
    auto &fluid_solver_config = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");

    if (fluid_body.isMatterMaterial<WeaklyCompressibleFluid>())
    {
        return main_methods.addReduceDynamics<
            AcousticTimeStepCK<WeaklyCompressibleFluid>>(
            fluid_body, fluid_solver_config.acoustic_cfl_);
    }

    if (fluid_body.isMatterMaterial<WeaklyCompressibleMixture>())
    {
        return main_methods.addReduceDynamics<
            AcousticTimeStepCK<WeaklyCompressibleMixture>>(
            fluid_body, fluid_solver_config.acoustic_cfl_);
    }

    throw std::runtime_error(
        "FluidDynamicsBuilder::addAcousticTimeStepForOneBody: no supported material type found!");
}
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addLinearCorrectionMatrix(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");

    auto &all_linear_correction_matrix = main_methods.addParticleDynamicsGroup();
    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
        auto &linear_correction_matrix = main_methods.template addInteractionDynamicsWithUpdate<
            LinearCorrectionMatrix>(inner_relation, 0.5);
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        addInteractionWithFluidBodies(sim, linear_correction_matrix, fluid_body);
        addInteractionWithSolidBodies(sim, linear_correction_matrix, fluid_body);
        all_linear_correction_matrix.add(&linear_correction_matrix);

        if (fluid_body.getSurfaceType() == "open_boundary")
        {
            all_linear_correction_matrix.add(
                &main_methods.addStateDynamics<LinearCorrectionMatrixScope, BulkParticles>(fluid_body));
        }
    }
    return all_linear_correction_matrix;
}
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addDensityRegularization(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &density_regularization = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
        auto &density_summation = main_methods.template addInteractionDynamics<
            CompressionSummation>(inner_relation);
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);

        if (fluid_body.getSurfaceType() != "free_surface")
        {
            addInteractionWithFluidBodies(sim, density_summation, fluid_body);
        }
        addInteractionWithSolidBodies(sim, density_summation, fluid_body);
        density_regularization.add(&density_summation);

        if (fluid_body.isMatterMaterial<WeaklyCompressibleFluid>())
        {
            density_regularization.add(&addDensityRegularizationForOneBody<WeaklyCompressibleFluid>(
                main_methods, fluid_body));
        }
        else
        {
            density_regularization.add(&addDensityRegularizationForOneBody<WeaklyCompressibleMixture>(
                main_methods, fluid_body));
        }

        auto &average_compression = main_methods.template addReduceDynamics<AverageCompression>(fluid_body);
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::AfterInitialCondition, [&]()
            { 
            density_regularization.exec();
            Real average_value = average_compression.exec();
            std::cout << "\n------------------------------------------------------------" << std::endl;
            std::cout << "FluidDynamicsBuilder::addDensityRegularization : " 
                      << "Initial average compression of FluidBody '" << fluid_body.Name() 
                      << "' is " << average_value << std::endl; 
            std::cout << "------------------------------------------------------------" << std::endl; });

        auto &minimum_compression =
            main_methods.template addReduceDynamics<
                QuantityReduce, IndexedMin, SimpleEvaluation<IndexedValue<Real>>>(
                fluid_body, "Compression");
        auto &maximum_compression =
            main_methods.template addReduceDynamics<
                QuantityReduce, IndexedMax, SimpleEvaluation<IndexedValue<Real>>>(
                fluid_body, "Compression");

        initialization_pipeline.insert_hook(
            InitializationHookPoint::PreSimulationSanityCheck, [&]()
            {
            // Compression is only written by the regularization, which the main
            // initialization step runs later, so compute it here on the initial particles.
            Real average_value = average_compression.exec();
            auto lower_limit = minimum_compression.exec();
            auto upper_limit = maximum_compression.exec();
            Real lower_limit_value = lower_limit.first/ average_value;
            Real upper_limit_value = upper_limit.first / average_value;
            if (lower_limit_value  < 0.95 || upper_limit_value > 1.05 ||
                std::isnan(lower_limit.first) || std::isnan(upper_limit.first))
            {
                std::cout << "\n------------------------------------------------------------" << std::endl;
                std::cout << "Error: Compression is out of range!" << std::endl;
                std::cout << "Lower limit: " << lower_limit_value << " at particle " << lower_limit.second << std::endl;
                std::cout << "Upper limit: " << upper_limit_value << " at particle " << upper_limit.second << std::endl;
                std::cout << "The possible issues are the following:" << std::endl;
                std::cout << "- Too large: overlapped bodies" << std::endl;
                std::cout << "- Too small: insufficient resolution due to thin layer" << std::endl;
                std::cout << "------------------------------------------------------------" << std::endl;
                exit(1);
            } });
    }

    return density_regularization;
}
//=================================================================================================//
void FluidDynamicsBuilder::buildViscousForceIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &is_viscosity_dominance = main_methods.addReduceDynamicsGroup<ReduceOR>();
    auto &all_viscous_force = main_methods.addParticleDynamicsGroup();
    auto &fluid_solver_parameters = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        if (config_manager.hasEntity<Viscosity>(body_name + "Viscosity"))
        {
            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
            auto &viscous_force = main_methods.addInteractionDynamicsWithUpdate<
                ViscousForceCK, Viscosity, NoKernelCorrectionCK>(inner_relation);
            auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
            addInteractionWithFluidBodies<Viscosity, NoKernelCorrectionCK>(
                sim, viscous_force, fluid_body);
            addInteractionWithSolidBodies<Wall, Viscosity, NoKernelCorrectionCK>(
                sim, viscous_force, fluid_body);
            all_viscous_force.add(&viscous_force);

            addViscousForceOnSolidBodiesIfPresent<
                Viscosity, NoKernelCorrectionCK>(sim, viscous_force, fb);
            is_viscosity_dominance.add(
                &main_methods.template addReturnDynamics<ViscousDominance>(
                    fluid_body, fluid_solver_parameters.max_velocity_factor_));
        }
    }

    if (all_viscous_force.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialAfterLinearCorrectionMatrix, [&]()
            { all_viscous_force.exec(); });

        auto &simulation_pipeline = sim.getSimulationPipeline();
        if (is_viscosity_dominance.exec())
        {
            std::cout << "\n------------------------------------------------------------" << std::endl;
            std::cout << "Warning: Viscous force is dominant over advection!" << std::endl;
            std::cout << "The particle spacing may be unnecessarily small for viscous flow." << std::endl;
            std::cout << "------------------------------------------------------------" << std::endl;

            simulation_pipeline.insert_hook(
                SimulationHookPoint::BeforeMainPhysicalTimeStep, [&]()
                { all_viscous_force.exec(); });
        }
        else
        {
            simulation_pipeline.insert_hook(
                SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
                { all_viscous_force.exec(); });
        }
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::addSubscaleBuoyancyIfPresent(SPHSimulation &sim, MainMethods &main_methods)
{
    auto &config_manager = sim.getConfigManager();
    if (!config_manager.hasEntity<GravityConfig>("GravityConfig"))
        return; // No gravity, no subscale buoyancy

    auto gravity = config_manager.getEntity<GravityConfig>("GravityConfig").gravity_;
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &all_subscale_buoyancy = main_methods.addParticleDynamicsGroup();

    auto &sph_system = sim.getSPHSystem();
    for (const auto &fb_src : fluid_bodies_config)
    {
        std::string body_name = fb_src->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        Real rho_src = fluid_body.getMatterMaterial().ReferenceDensity();

        bool has_subscale_buoyancy = false;
        StdVec<bool> has_subscale_buoyancy_vec(fluid_bodies_config.size(), false);
        for (UnsignedInt i = 0; i < fluid_bodies_config.size(); ++i)
        {
            std::string body_name_tgt = fluid_bodies_config[i]->name_;
            auto &fluid_body_tgt = sph_system.getBodyByName<FluidBody>(body_name_tgt);
            Real rho_tgt = fluid_body_tgt.getMatterMaterial().ReferenceDensity();
            if (rho_tgt > 10.0 * rho_src)
            {
                has_subscale_buoyancy_vec[i] = true;
                has_subscale_buoyancy = true;
            }
        }
        if (!has_subscale_buoyancy)
            continue; // No subscale buoyancy for this fluid body

        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
        all_subscale_buoyancy.add(
            &main_methods.template addInteractionDynamics<IsolationFactor>(inner_relation));

        for (UnsignedInt i = 0; i < fluid_bodies_config.size(); ++i)
        {
            std::string body_name_tgt = fluid_bodies_config[i]->name_;
            if (has_subscale_buoyancy_vec[i])
            {
                std::string relation_name = fluid_bodies_config[i]->name_ + body_name;
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<FluidBody, FluidBody>>>(relation_name);
                all_subscale_buoyancy.add( // force is added to the denser fluid body
                    &main_methods.addInteractionDynamicsWithUpdate<SubscaleBuoyancy>(
                        contact_relation, gravity, 0.3));
            }
        }
    }

    if (all_subscale_buoyancy.hasDynamics())
    {
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
            { all_subscale_buoyancy.exec(); });
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::buildSurfaceIndicationIfOpenBoundary(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &all_surface_indication = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        std::string surface_type = fluid_body.getSurfaceType();
        if (surface_type != "open_boundary" && surface_type != "free_stream")
        {
            return;
        }

        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
        auto &fluid_surface_indication = main_methods.addInteractionDynamicsWithUpdate<
            FreeSurfaceIndicationCK>(inner_relation);
        addInteractionWithFluidBodies(sim, fluid_surface_indication, fluid_body);
        addInteractionWithSolidBodies(sim, fluid_surface_indication, fluid_body);
        all_surface_indication.add(&fluid_surface_indication);
    }

    if (all_surface_indication.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialCondition, [&]()
            { all_surface_indication.exec(); });
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterUpdateConfiguration, [&]()
            { all_surface_indication.exec(); });

        if (config_manager.getEntity<RestartConfig>("RestartConfig").restore_step_ != 0)
        {
            initialization_pipeline.insert_hook(
                InitializationHookPoint::UpdateStateAfterRestart, [&]()
                { all_surface_indication.exec(); });
        }
    }
}
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addTransportVelocityCorrection(
    MainMethods &main_methods, FluidBody &fluid_body)
{
    std::string surface_type = fluid_body.getSurfaceType();
    if (surface_type == "open_boundary")
    {
        return main_methods.addStateDynamics<TransportVelocityCorrectionCK, TruncatedLinear, BulkParticles>(fluid_body);
    }

    if (surface_type == "free_stream")
    {
        return main_methods.addStateDynamics<TransportVelocityCorrectionCK, NoLimiter, BulkParticles>(fluid_body);
    }

    return main_methods.addStateDynamics<TransportVelocityCorrectionCK, TruncatedLinear>(fluid_body);
}
//=================================================================================================//
void FluidDynamicsBuilder::buildTransportVelocityFormulationIfNotFreeSurface(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &all_kernel_gradient_integral = main_methods.addParticleDynamicsGroup();
    auto &all_transport_velocity_correction = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        if (fluid_body.getSurfaceType() == "free_surface" && fluid_bodies_config.size() == 1)
        {
            return;
        }

        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);
        auto &kernel_gradient_integral = main_methods.addInteractionDynamics<
            KernelGradientIntegral, LinearCorrectionCK>(inner_relation);
        addInteractionWithFluidBodies<Boundary, LinearCorrectionCK>(
            sim, kernel_gradient_integral, fluid_body);
        addInteractionWithSolidBodies<Boundary, LinearCorrectionCK>(
            sim, kernel_gradient_integral, fluid_body);
        all_kernel_gradient_integral.add(&kernel_gradient_integral);

        all_transport_velocity_correction.add(
            &addTransportVelocityCorrection(main_methods, fluid_body));
    }

    if (all_kernel_gradient_integral.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialAfterLinearCorrectionMatrix, [&]()
            {   all_kernel_gradient_integral.exec();
                initialization_pipeline.run_hooks(InitializationHookPoint::InitialAfterKernelGradientIntegral);
                all_transport_velocity_correction.exec(); });
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
            {   all_kernel_gradient_integral.exec();
                simulation_pipeline.run_hooks(SimulationHookPoint::AfterKernelGradientIntegral);
                all_transport_velocity_correction.exec(); });
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::buildParticleDeletionIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &config_manager = sim.getConfigManager();
    auto &fluid_solver_config = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");
    if (!fluid_solver_config.particle_deletion_)
        return;

    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &sph_system = sim.getSPHSystem();
    auto &all_particle_deletion = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        all_particle_deletion.add(&main_methods.template addStateDynamics<
                                   OutflowParticleDeletion>(fluid_body));
    }

    if (all_particle_deletion.hasDynamics())
    {
        StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleDeletion, [&]()
            { all_particle_deletion.exec(); });
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::buildParticleSortIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{

    auto &config_manager = sim.getConfigManager();
    auto &fluid_solver_config = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");
    if (!fluid_solver_config.particle_sorting_)
        return;

    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &sph_system = sim.getSPHSystem();
    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();
    auto &all_particle_sort = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        all_particle_sort.add(&main_methods.addSortDynamics(fluid_body));
    }

    if (all_particle_sort.hasDynamics())
    {
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleSort, [&]()
            {
                if (time_stepper.getIterationStep() % fluid_solver_config.sort_frequency_ == 0)
                {
                    all_particle_sort.exec();
                } });
    }
}

//=================================================================================================//
} // namespace SPH
