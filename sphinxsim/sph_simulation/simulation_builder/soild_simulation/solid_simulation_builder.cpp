#include "solid_simulation_builder.h"

#include "body_builder.h"
#include "constraint_builder.h"
#include "io_base_ck.h"
#include "particle_method_container.h"
#include "recording_builder.h"
#include "solid_dynamics_builder.h"
#include "sph_simulation.h"
#include "sph_solver.h"

#include <iomanip>
#include <iostream>
#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
void SolidSimulationBuilder::buildSimulation(SPHSimulation &sim, const json &config)
{
    //----------------------------------------------------------------------
    //	Build up an SPHSystem and IO environment.
    //----------------------------------------------------------------------
    SPHSystem &sph_system = sim.defineSPHSystem(config);
    EntityManager &config_manager = sim.getConfigManager();
    SPHSolver &sph_solver = sim.defineSPHSolver(*this, config);
    //----------------------------------------------------------------------
    //	Creating bodies with inital shape, materials and particles.
    //----------------------------------------------------------------------
    BodyBuilder::buildSolidBodies(sph_system, config_manager, config.at("solid_bodies"));
    //----------------------------------------------------------------------
    // Define the main numerical methods used in the simulation.
    // Note that there may be data dependence on the sequence of constructions.
    // Generally, the configuration dynamics, such as update cell linked list,
    // update body relations, are defined first.
    //----------------------------------------------------------------------
    auto &main_methods = sph_solver.getMainMethodContainer();
    RecordingBuilder::createBodyStatesRecording(sph_system, main_methods);
    buildUpdateConfiguration(sim, main_methods, config);

    auto &linear_correction_matrix = SolidDynamicsBuilder::buildLinearCorrectionMatrix(sim, main_methods);
    auto &elastic_relaxation = SolidDynamicsBuilder::buildElasticRelaxation(sim, main_methods);
    //----------------------------------------------------------------------
    // Initial condition if present.
    //----------------------------------------------------------------------
    buildInitialConditionIfPresent(sim, main_methods, config);
    buildRestartFromFileIfPresent(sim, main_methods, config);
    //----------------------------------------------------------------------
    // Constraints carried at last due to possible third-party dependencies.
    //----------------------------------------------------------------------
    buildExternalForceIfPresent(sim, main_methods, config);
    RecordingBuilder::buildObservationIfPresent(sim, main_methods, config);
    //----------------------------------------------------------------------
    // Finalize state recording for visualization the simulation results,
    // including extra state variables and applying scaling
    //----------------------------------------------------------------------
    RecordingBuilder::finalizeBodyStatesRecording(sph_system, config_manager, config);
    RecordingBuilder::buildReducedQuantityRecordingIfPresent(sim, main_methods, config);
    auto &body_state_recorder = RecordingBuilder::getBodyStatesRecording(sph_system);
    //----------------------------------------------------------------------
    //	Define time-integration method, screen out uput and observation sample rate.
    //----------------------------------------------------------------------
    auto &elastic_time_step = SolidDynamicsBuilder::buildElasticAcousticTimeStep(sim, main_methods);
    auto &solver_common_config = config_manager.getEntity<SolverCommonConfig>("SolverCommonConfig");
    auto &time_stepper = sph_solver.getTimeStepper();
    auto &state_recording_trigger = time_stepper.addTriggerByInterval(solver_common_config.output_interval_);
    time_stepper.setScreeningInterval(solver_common_config.screen_interval_);
    //----------------------------------------------------------------------
    //	Define Preparation or initialization step for the time integration loop.
    //----------------------------------------------------------------------
    StagePipeline<InitializationHookPoint> &initialization_pipeline = sim.getInitializationPipeline();
    initialization_pipeline.main_steps.push_back(
        [&]()
        {
            initialization_pipeline.run_hooks(InitializationHookPoint::InitialUpdateConfiguration);

            initialization_pipeline.run_hooks(InitializationHookPoint::InitialCondition);
            initialization_pipeline.run_hooks(InitializationHookPoint::AfterInitialCondition);
            time_stepper.setInitialGlobalTimeStepSize(elastic_time_step.exec());

            initialization_pipeline.run_hooks(InitializationHookPoint::RestartFromFile);
            initialization_pipeline.run_hooks(InitializationHookPoint::UpdateConfigurationAfterRestart);
            linear_correction_matrix.exec();
            initialization_pipeline.run_hooks(InitializationHookPoint::UpdateStateAfterRestart);

            initialization_pipeline.run_hooks(InitializationHookPoint::InitialObservation);
            body_state_recorder.writeToFile();
        });
    //----------------------------------------------------------------------
    //	Define time-integration method.
    //  Here we use dual time stepping with acoustic and advection steps.
    //  The acoustic step is executed every physical time step, while the advection step is
    //  executed at a lower frequency determined by the advection time step.
    //----------------------------------------------------------------------
    StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.main_steps.push_back( // acoustic step
        [&]()
        {
            Real dt = time_stepper.incrementPhysicalTime(elastic_time_step);
            if (time_stepper.isGlobalTimeStepSizeTooSmall(dt))
            {
                std::cerr << "\nError: Global time step size is too small. Simulation terminated.\n";
                std::cerr << "\nPlease check the last body state after termination.\n";
                body_state_recorder.writeToFile();
                std::exit(EXIT_FAILURE);
            }

            simulation_pipeline.run_hooks(SimulationHookPoint::BeforeMainPhysicalTimeStep);
            elastic_relaxation.exec(dt);

            if (time_stepper.isFirstComputingStep() || time_stepper.isScreeningStep())
            {
                std::cout << std::fixed << std::setprecision(9)
                          << "N=" << time_stepper.getIterationStep()
                          << "  Time = " << time_stepper.getPhysicalTimeWithScalingRef()
                          << "  acoustic_dt = " << time_stepper.getGlobalTimeStepSizeWithScalingRef()
                          << "(scaled: " << time_stepper.getGlobalTimeStepSize() << ")"
                          << "\n";
            }

            if (time_stepper.isObservationStep())
            {
                simulation_pipeline.run_hooks(SimulationHookPoint::Observation);
            }

            if (state_recording_trigger())
            {
                body_state_recorder.writeToFile();
            }

            simulation_pipeline.run_hooks(SimulationHookPoint::ExtraOutput);
        });
}
//=================================================================================================//
} // namespace SPH
