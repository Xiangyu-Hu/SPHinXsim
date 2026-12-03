#include "fluid_dynamics_builder.hpp"

#include "density_regularization.hpp"
#include "fluid_time_step_ck.hpp"
#include "general_reduce_ck.hpp"
#include "kernel_correction_ck.hpp"
#include "weakly_compressible_fluid.hpp"

#include <cmath>
#include <iostream>

namespace SPH
{
//=================================================================================================//
using namespace fluid_dynamics;
//=================================================================================================//
template <class FluidType, class FluidBodyType>
BaseDynamics<void> &FluidDynamicsBuilder::addDensityRegularizationForOneBody(
    MainMethods &main_methods, FluidBodyType &fluid_body)
{
    const std::string &surface_type = fluid_body.getSurfaceType();

    if (surface_type == "confined")
    {
        return main_methods.template addStateDynamics<
            DensityRegularization, FluidType, Internal>(fluid_body);
    }

    if (surface_type == "free_surface")
    {
        return main_methods.template addStateDynamics<
            DensityRegularization, FluidType, FreeSurface>(fluid_body);
    }

    if (surface_type == "open_boundary")
    {
        return main_methods.template addStateDynamics<
            DensityRegularization, FluidType, Internal, ExcludeBufferParticles>(fluid_body);
    }

    if (surface_type == "free_stream")
    {
        return main_methods.template addStateDynamics<
            DensityRegularization, FluidType, FreeStream>(fluid_body);
    }

    throw std::runtime_error(
        "FluidDynamicsBuilder::addDensityRegularizationForOneBody: no supported surface type found!");
}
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
            Real lower_limit_value = lower_limit.first / average_value;
            Real upper_limit_value = upper_limit.first / average_value;
            if (lower_limit_value < 0.95 || upper_limit_value > 1.05 ||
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
} // namespace SPH
