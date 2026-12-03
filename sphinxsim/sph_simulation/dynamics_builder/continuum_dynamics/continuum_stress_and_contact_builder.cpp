#include "continuum_dynamics_builder.h"

#include "base_body.hpp"
#include "force_prior_ck.hpp"
#include "general_continuum.hpp"
#include "general_gradient.hpp"
#include "particle_method_container.h"
#include "predefined_bodies.h"
#include "repulsion_factor.hpp"
#include "repulsion_force.hpp"
#include "shear_integration.hpp"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"

namespace SPH
{
//=================================================================================================//
void ContinuumDynamicsBuilder::buildShearForceIntegrationIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &continuum_shear_force = main_methods.addParticleDynamicsGroup();

    for (const auto &cb : continuum_bodies_config)
    {
        std::string body_name = cb->name_;
        if (!config_manager.hasEntity<PlasticContinuum>(body_name + "PlasticContinuum"))
        {
            auto &inner_relation = sph_system.getRelationByName<Inner<Relation<RealBody>>>(body_name);
            continuum_shear_force.add(&main_methods.template addInteractionDynamics<
                                       LinearGradient, Vecd>(inner_relation, "Velocity"));

            auto &continuum_solver_parameters = config_manager.getEntity<
                ContinuumSolverParameters>("ContinuumSolverParameters");

            if (config_manager.hasEntity<J2Plasticity>(body_name + "J2Plasticity"))
            {
                continuum_shear_force
                    .add(&main_methods.template addInteractionDynamicsOneLevel<
                          continuum_dynamics::InelasticShearIntegration, J2Plasticity>(
                        inner_relation, continuum_solver_parameters.hourglass_factor_,
                        continuum_solver_parameters.shear_stress_damping_));
            }
        }
    }

    if (continuum_shear_force.hasDynamics())
    {
        auto &time_stepper = sim.getSPHSolver().getTimeStepper();
        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::BeforeMainPhysicalTimeStep, [&]()
            {   Real dt = time_stepper.getGlobalTimeStepSize(); 
                continuum_shear_force.exec(dt); });
    }
}
//=================================================================================================//
void ContinuumDynamicsBuilder::buildContactRepulsionIfPresent(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>(
        "ContinuumBodiesConfig");
    auto &contact_repulsion_factor = main_methods.addParticleDynamicsGroup();
    auto &contact_repulsion_force = main_methods.addParticleDynamicsGroup();
    auto &continuum_solver_parameters = config_manager.getEntity<
        ContinuumSolverParameters>("ContinuumSolverParameters");

    for (const auto &cb_src : continuum_bodies_config)
    {
        std::string body_name = cb_src->name_;
        if (!config_manager.hasEntity<PlasticContinuum>(body_name + "PlasticContinuum"))
        {
            for (const auto &cb_tgt : continuum_bodies_config)
            {
                std::string tgt_body_name = cb_tgt->name_;
                if (body_name != tgt_body_name &&
                    !config_manager.hasEntity<PlasticContinuum>(tgt_body_name + "PlasticContinuum"))
                {
                    std::string relation_name = body_name + tgt_body_name;
                    auto &contact_relation =
                        sph_system.getRelationByName<Contact<Relation<RealBody, RealBody>>>(relation_name);
                    contact_repulsion_factor.add(
                        &main_methods.template addInteractionDynamics<solid_dynamics::RepulsionFactor>(
                            contact_relation));
                    contact_repulsion_force.add(
                        &main_methods.template addInteractionDynamicsWithUpdate<solid_dynamics::RepulsionForceCK>(
                            contact_relation, continuum_solver_parameters.contact_numerical_damping_));
                }
            }

            auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");
            for (const auto &sb_tgt : solid_bodies_config)
            {
                std::string relation_name = body_name + sb_tgt->name_;
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<RealBody, SolidBody>>>(relation_name);
                contact_repulsion_factor.add(
                    &main_methods.template addInteractionDynamics<solid_dynamics::RepulsionFactor>(
                        contact_relation));
                contact_repulsion_force.add(
                    &main_methods.template addInteractionDynamicsWithUpdate<
                        solid_dynamics::RepulsionForceCK, Wall>(
                        contact_relation, continuum_solver_parameters.contact_numerical_damping_));
            }
        }
    }

    if (contact_repulsion_factor.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialAfterLinearCorrectionMatrix, [&]()
            { contact_repulsion_factor.exec(); });

        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::BeforeMainPhysicalTimeStep, [&]()
            { contact_repulsion_force.exec(); });
        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
            { contact_repulsion_factor.exec(); });
    }
}
//=================================================================================================//
} // namespace SPH
