#include "thermal_dynamics_builder.h"

#include "base_body.hpp"
#include "diffusion_dynamics.h"
#include "diffusion_dynamics_ck.hpp"
#include "diffusion_reaction.h"
#include "kernel_correction_ck.hpp"
#include "material_builder.h"
#include "particle_method_container.h"
#include "predefined_bodies.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"

#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
void ThermalDynamicsBuilder::addThermalProperties(
    EntityManager &config_manager, SPHBody &sph_body, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &sph_body_config = config_manager.getEntity<SPHBodyConfig>(sph_body.Name());
    sph_body_config.setHasDynamics();

    Real d_coeff_ref = scaling_config.jsonToReal(
        config.at("thermal_conductivity"), "ThermalConductivity");
    Real cv = scaling_config.jsonToReal(
        config.at("volumetric_heat_capacity"), "VolumetricHeatCapacity");

    auto &diffusion = sph_body.addMaterialProperty<IsotropicDiffusion>(
        "Temperature", "Temperature", d_coeff_ref, cv);
    config_manager.addEntity(sph_body.Name() + "ThermalDiffusion", &diffusion);

    auto &thermal_boundary_config = *config_manager.emplaceEntity<ThermalBoundaryConfig>(sph_body.Name());

    if (config.contains("contact_body"))
    {
        for (const auto &contact : config.at("contact_body"))
        {
            std::string contact_name = contact.at("body_name").get<std::string>();
            std::string boundary_type = contact.at("thermal_boundary").get<std::string>();

            if (boundary_type == "Dirichlet")
            {
                DirichletBoundaryConfig boundary_config;
                boundary_config.contact_name_ = contact_name;
                thermal_boundary_config.dirichlet_.push_back(boundary_config);
                continue;
            }

            if (boundary_type == "Neumann")
            {
                NeumannBoundaryConfig boundary_config;
                boundary_config.contact_name_ = contact_name;
                boundary_config.flux_ = scaling_config.jsonToReal(
                    contact.at("thermal_flux"), "ThermalFlux");
                thermal_boundary_config.neumann_.push_back(boundary_config);
                continue;
            }

            if (boundary_type == "Robin")
            {
                RobinBoundaryConfig boundary_config;
                boundary_config.contact_name_ = contact_name;
                boundary_config.transfer_coefficient_ = scaling_config.jsonToReal(
                    contact.at("thermal_conductivity"), "ThermalConductivity");
                thermal_boundary_config.robin_.push_back(boundary_config);
                continue;
            }

            throw std::runtime_error(
                "MaterialBuilder::addThermalProperties: unsupported thermal boundary type: " +
                boundary_type);
        }
    }
}
//=================================================================================================//
void ThermalDynamicsBuilder::buildThermalDynamicsIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &thermal_time_step = main_methods.addReduceDynamicsGroup<ReduceMin<Real>>();
    auto &all_runge_kutta_1st_stage = main_methods.addParticleDynamicsGroup();
    auto &all_runge_kutta_2nd_stage = main_methods.addParticleDynamicsGroup();

    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    for (const auto &fb_src : fluid_bodies_config)
    {
        std::string body_name = fb_src->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        if (config_manager.hasEntity<IsotropicDiffusion>(body_name + "ThermalDiffusion"))
        {
            auto &diffusion = config_manager.getEntity<IsotropicDiffusion>(body_name + "ThermalDiffusion");
            thermal_time_step.add(&main_methods.template addReturnDynamics<GetDiffusionTimeStepSize>(
                fluid_body, &diffusion));

            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);

            auto &runge_kutta_1st_stage =
                main_methods.template addInteractionDynamicsOneLevel<
                    DiffusionRelaxationCK, RungeKutta1stStage, IsotropicDiffusion, LinearCorrectionCK>(
                    inner_relation, &diffusion);
            auto &runge_kutta_2nd_stage =
                main_methods.template addInteractionDynamicsOneLevel<
                    DiffusionRelaxationCK, RungeKutta2ndStage, IsotropicDiffusion, LinearCorrectionCK>(
                    inner_relation, &diffusion);

            auto &boundary_config = config_manager.getEntity<ThermalBoundaryConfig>(body_name);
            for (const auto &dirichlet_config : boundary_config.dirichlet_)
            {
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<FluidBody, SolidBody>>>(body_name + dirichlet_config.contact_name_);

                runge_kutta_1st_stage.template addPostContactInteraction<
                    InteractionOnly, Dirichlet<IsotropicDiffusion>, LinearCorrectionCK>(
                    contact_relation, &diffusion);
                runge_kutta_2nd_stage.template addPostContactInteraction<
                    InteractionOnly, Dirichlet<IsotropicDiffusion>, LinearCorrectionCK>(
                    contact_relation, &diffusion);
            }

            for (const auto &neumann_config : boundary_config.neumann_)
            {
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<FluidBody, SolidBody>>>(body_name + neumann_config.contact_name_);

                runge_kutta_1st_stage.template addPostContactInteraction<
                    InteractionOnly, Neumann<IsotropicDiffusion>, LinearCorrectionCK>(
                    contact_relation, &diffusion);
                runge_kutta_2nd_stage.template addPostContactInteraction<
                    InteractionOnly, Neumann<IsotropicDiffusion>, LinearCorrectionCK>(
                    contact_relation, &diffusion);
            }

            for (const auto &robin_config : boundary_config.robin_)
            {
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<FluidBody, SolidBody>>>(body_name + robin_config.contact_name_);
                auto &contact_diffusion =
                    contact_relation.getContactBody().template getMaterialProperty<IsotropicDiffusion>();

                runge_kutta_1st_stage.template addPostContactInteraction<
                    InteractionOnly, Robin<IsotropicDiffusion, IsotropicDiffusion>, NoKernelCorrectionCK>(
                    contact_relation, &diffusion, &contact_diffusion, robin_config.transfer_coefficient_);
                runge_kutta_2nd_stage.template addPostContactInteraction<
                    InteractionOnly, Robin<IsotropicDiffusion, IsotropicDiffusion>, NoKernelCorrectionCK>(
                    contact_relation, &diffusion, &contact_diffusion, robin_config.transfer_coefficient_);
            }

            all_runge_kutta_1st_stage.add(&runge_kutta_1st_stage);
            all_runge_kutta_2nd_stage.add(&runge_kutta_2nd_stage);
        }
    }

    auto &runge_kutta = main_methods.addParticleDynamicsGroup();
    runge_kutta.add(&all_runge_kutta_1st_stage).add(&all_runge_kutta_2nd_stage);
    auto &time_stepper = sim.getSPHSolver().getTimeStepper();
    auto &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::CouplingSynchronization, [&]()
        { 
          Real dt = time_stepper.getGlobalTimeStepSize();
          time_stepper.integrateMatchedTimeInterval(runge_kutta, dt, thermal_time_step); });
}
//=================================================================================================//
} // namespace SPH
