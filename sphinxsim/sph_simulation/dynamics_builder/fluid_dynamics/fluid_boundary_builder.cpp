#include "fluid_dynamics_builder.hpp"

#include "base_body_part.hpp"
#include "bidirectional_boundary_ck.hpp"
#include "complex_geometry.h"
#include "diffusion_reaction.h"
#include "emitter_boundary_ck.hpp"
#include "fluid_boundary_state.hpp"
#include "fluid_mixture_state.h"
#include "free_stream_boundary.hpp"
#include "general_assignment.hpp"
#include "general_constraint_ck.hpp"
#include "general_reduce_ck.hpp"
#include "io_observation.h"
#include "kernel_correction_ck.hpp"
#include "material_builder.h"
#include "near_wall_boundary_ck.hpp"
#include "sph_simulation.h"
#include "weakly_compressible_fluid.hpp"

#include <iostream>
#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
using namespace fluid_dynamics;
//=================================================================================================//
template <class DynamicsIdentifier>
void FluidDynamicsBuilder::assignWeaklyCompressibleMultiSpecies(
    ParticleDynamicsGroup &particle_dynamics_group, DynamicsIdentifier &identifier,
    WeaklyCompressibleMultiSpecies &mixture, ScalingConfig &scaling_config,
    MainMethods &main_methods, const json &config)
{
    if (config.contains("mass_fractions"))
    {
        StdVec<Real> mass_fractions = MaterialBuilder::parseMixtureFractions(
            scaling_config, config.at("mass_fractions"));
        particle_dynamics_group.add(
            &main_methods.template addStateDynamics<
                VariableAssignment,
                ConstantMixtureFraction<WeaklyCompressibleMultiSpecies>>(
                identifier, mixture, mass_fractions));

        particle_dynamics_group.add(
            &main_methods.template addStateDynamics<
                VariableAssignment,
                UpdateReferenceDensity<WeaklyCompressibleMultiSpecies>>(
                identifier, mixture));
    }
}
//=================================================================================================//
template <class DynamicsIdentifier>
void FluidDynamicsBuilder::assignWeaklyCompressibleMultiPhase(
    ParticleDynamicsGroup &particle_dynamics_group, DynamicsIdentifier &identifier,
    WeaklyCompressibleMultiPhase &mixture, ScalingConfig &scaling_config,
    MainMethods &main_methods, const json &config)
{
    if (config.contains("multi_species_phases"))
    {
        for (const auto &phase : config.at("multi_species_phases"))
        {
            std::string phase_name = phase.at("phase_name").get<std::string>();
            auto &multi_species_phase = mixture.getMultiSpeciesPhaseByName(phase_name);
            StdVec<Real> mass_fractions = MaterialBuilder::parseMixtureFractions(
                scaling_config, phase.at("mass_fractions"));

            particle_dynamics_group.add(
                &main_methods.template addStateDynamics<
                    VariableAssignment,
                    ConstantMixtureFraction<WeaklyCompressibleMultiSpecies>>(
                    identifier, multi_species_phase, mass_fractions));
        }
    }

    if (config.contains("volume_fractions"))
    {
        StdVec<Real> volume_fractions = MaterialBuilder::parseMixtureFractions(
            scaling_config, config.at("volume_fractions"));
        particle_dynamics_group.add(
            &main_methods.template addStateDynamics<
                VariableAssignment,
                ConstantMixtureFraction<WeaklyCompressibleMultiPhase>>(
                identifier, mixture, volume_fractions));
        particle_dynamics_group.add(
            &main_methods.template addStateDynamics<
                VariableAssignment,
                UpdateReferenceDensity<WeaklyCompressibleMultiPhase>>(
                identifier, mixture));
    }
}
//=================================================================================================//
template <class DynamicsIdentifier>
void FluidDynamicsBuilder::assignSupplementaryConditions(
    DynamicsIdentifier &identifier, ParticleDynamicsGroup &particle_dynamics_group,
    EntityManager &config_manager, MainMethods &main_methods, const json &config)
{
    const std::string &body_name = identifier.getSPHBody().Name();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    if (config_manager.hasEntity<WeaklyCompressibleMultiPhase>(
            body_name + "WeaklyCompressibleMultiPhase"))
    {
        auto &mixture = config_manager.getEntity<WeaklyCompressibleMultiPhase>(
            body_name + "WeaklyCompressibleMultiPhase");
        assignWeaklyCompressibleMultiPhase(
            particle_dynamics_group, identifier,
            mixture, scaling_config, main_methods, config);
    }

    if (config_manager.hasEntity<WeaklyCompressibleMultiSpecies>(
            body_name + "WeaklyCompressibleMultiSpecies"))
    {
        auto &mixture = config_manager.getEntity<WeaklyCompressibleMultiSpecies>(
            body_name + "WeaklyCompressibleMultiSpecies");
        assignWeaklyCompressibleMultiSpecies(
            particle_dynamics_group, identifier,
            mixture, scaling_config, main_methods, config);
    }

    if (config_manager.hasEntity<IsotropicDiffusion>(
            body_name + "ThermalDiffusion"))
    {
        if (config.contains("temperature"))
        {
            Real temperature = scaling_config.jsonToReal(
                config.at("temperature"), "Temperature");
            particle_dynamics_group.add(
                &main_methods.template addStateDynamics<
                    VariableAssignment, ConstantValue<Real>>(
                    identifier, "Temperature", temperature));
        }
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::buildBoundaryConditionsIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    if (config.contains("fluid_boundary_conditions"))
    {
        for (const auto &bd : config.at("fluid_boundary_conditions"))
        {
            addBoundaryCondition(sim, main_methods, bd);
        }
    }
}
//=================================================================================================//
void FluidDynamicsBuilder::addBoundaryCondition(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    StagePipeline<InitializationHookPoint> &initialization_pipeline = sim.getInitializationPipeline();
    StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();
    EntityManager &config_manager = sim.getConfigManager();
    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &fluid_solver_config = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");

    const std::string body_name = config.at("body_name").get<std::string>();
    FluidBody &fluid_body = sim.getSPHSystem().getBodyByName<FluidBody>(body_name);
    const std::string type = config.at("type").get<std::string>();

    if (!config.contains("oriented_box"))
    {
        if (type == "wall_bounding")
        {
            auto &sph_system = sim.getSPHSystem();
            auto &bounding = main_methods.addParticleDynamicsGroup();
            auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");
            for (const auto &sb_tgt : solid_bodies_config)
            {
                std::string relation_name = fluid_body.Name() + sb_tgt->name_;
                auto &contact_relation = sph_system.getRelationByName<
                    Contact<Relation<FluidBody, SolidBody>>>(relation_name);
                bounding.add(&main_methods.template addInteractionDynamicsOneLevel<
                              BoundingFromWallCK>(contact_relation));
            }

            if (!bounding.hasDynamics())
            {
                return;
            }

            simulation_pipeline.insert_hook(
                SimulationHookPoint::PositionConstraint, [&]()
                { bounding.exec(); });

            return;
        }

        throw std::runtime_error(
            "FluidDynamicsBuilder::buildBoundaryConditionsIfPresent: unsupported: " + type);
    }

    const std::string oriented_box_name = config.at("oriented_box").get<std::string>();
    OrientedBox &oriented_box = config_manager.getEntity<OrientedBox>(oriented_box_name);

    if (type == "emitter")
    { // must be oriented box for emitter
        auto &emitter = fluid_body.addBodyPart<OrientedBoxByParticle>(oriented_box);
        auto &emitter_config = *config_manager.emplaceEntity<EmitterConfig>(
            "EmitterConfig" + oriented_box_name);
        auto &inflow_condition = main_methods.addParticleDynamicsGroup();
        inflow_condition.add(&main_methods.template addStateDynamics<
                              EmitterInflowConditionCK, ConstantInflowSpeed>(
            emitter, scaling_config.jsonToReal(config.at("inflow_speed"), "Speed")));
        auto &cancel_tvf = main_methods.template addStateDynamics<ConstantConstraintCK, Vecd>(
            emitter, "KernelGradientIntegral", Vecd::Zero());
        auto &fix_constraint = main_methods.template addStateDynamics<
            FixConstraintCK>(emitter);
        auto &injection = main_methods.template addStateDynamics<
            EmitterInflowInjectionCK>(emitter);

        if (config.contains("on_schedule"))
        {
            SimulationBuilder::parseScheduledEvents(
                sim, config.at("on_schedule"), emitter_config.emitter_on_);
        }

        assignSupplementaryConditions(
            emitter, inflow_condition, config_manager, main_methods, config);

        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialCondition, [&]()
            { if(emitter_config.emitter_on_)
                  inflow_condition.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::BoundaryCondition, [&]()
            { if(emitter_config.emitter_on_)
                  inflow_condition.exec(); });

        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialAfterKernelGradientIntegral, [&]()
            { cancel_tvf.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterKernelGradientIntegral, [&]()
            { cancel_tvf.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::PositionConstraint, [&]()
            { if(!emitter_config.emitter_on_)
                    fix_constraint.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleCreation, [&]()
            { if(emitter_config.emitter_on_)
                injection.exec(); });

        return;
    }

    if (type == "bi_directional")
    {
        if (fluid_body.getSurfaceType() != "open_boundary")
        {
            std::cout << "\n------------------------------------------------------------" << std::endl;
            std::cout << "FluidDynamicsBuilder::buildBoundaryConditionsIfPresent:" << std::endl;
            std::cout << "surface_type: " << fluid_body.getSurfaceType() << std::endl;
            std::cout << "Error: bi_directional condition at OrientBox '" << oriented_box_name
                      << "' only works for open boundary flow!" << std::endl;
            std::cout << "------------------------------------------------------------" << std::endl;
        }

        auto &oriented_box_by_cell = fluid_body.addBodyPart<OrientedBoxByCell>(oriented_box);
        auto &bi_directional_bd = createBiDirectionBoundary(
            sim, oriented_box_by_cell, main_methods, config);

        auto &supplementary_conditions = main_methods.addParticleDynamicsGroup();
        assignSupplementaryConditions(
            oriented_box_by_cell, supplementary_conditions,
            config_manager, main_methods, config);

        // applied to initialization
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialCondition, [&]()
            { bi_directional_bd.tagBufferParticles(); });

        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialCondition, [&]()
            { supplementary_conditions.exec(); });

        auto &surface_particle_count = main_methods.template addReduceDynamics<
            QuantityReduce, ReduceSum<int>, SimpleEvaluation<DirectValue<int>>>(oriented_box_by_cell, "Indicator");

        initialization_pipeline.insert_hook(
            InitializationHookPoint::PreSimulationSanityCheck, [&]()
            { 
                if (surface_particle_count.exec() == 0)
                {
                    std::cout << "\n------------------------------------------------------------" << std::endl;
                    std::cout << "FluidDynamicsBuilder::buildBoundaryConditionsIfPresent:" << std::endl;
                    std::cout << "Error: no surface particles for bi_directional boundary at OrientBox '" 
                              << oriented_box_name << "' !" << std::endl;
                    std::cout << "------------------------------------------------------------" << std::endl;
                    exit(1);
                } });
        // applied to simulation
        simulation_pipeline.insert_hook(
            SimulationHookPoint::BoundaryCondition, [&]()
            {   
                Real dt = time_stepper.getGlobalTimeStepSize();
                bi_directional_bd.applyBoundaryCondition(dt);
                supplementary_conditions.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleCreation, [&]()
            { bi_directional_bd.injectParticles(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleDeletionTagging, [&]()
            { bi_directional_bd.indicateOutFlowParticles(); });
        fluid_solver_config.particle_deletion_ = true; // enable particle deletion

        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterUpdateConfiguration, [&]()
            { bi_directional_bd.tagBufferParticles(); });

        return;
    }

    if (type == "free_stream")
    {
        // Emitter strip injects particles; buffer sponge imposes the inflow ramp and pins the
        // shift of freshly injected particles; disposer marks outflow particles for deletion.
        OrientedBox &buffer_box = config_manager.getEntity<OrientedBox>(config.at("buffer_box").get<std::string>());
        OrientedBox &disposer_box = config_manager.getEntity<OrientedBox>(config.at("disposer_box").get<std::string>());

        auto &emitter = fluid_body.addBodyPart<OrientedBoxByParticle>(oriented_box);
        auto &buffer = fluid_body.addBodyPart<OrientedBoxByCell>(buffer_box);
        auto &disposer = fluid_body.addBodyPart<OrientedBoxByCell>(disposer_box);

        Real target_speed = scaling_config.jsonToReal(config.at("target_speed"), "Speed");
        Real t_ref = scaling_config.jsonToReal(config.at("t_ref"), "Time");
        StartupToConstantInflowSpeed inflow_speed(target_speed, t_ref);

        auto &injection = main_methods.template addStateDynamics<EmitterInflowInjectionCK>(emitter);
        auto &inflow_condition = main_methods.template addStateDynamics<EmitterInflowConditionCK, StartupToConstantInflowSpeed>(buffer, inflow_speed);
        auto &free_stream_condition = main_methods.template addStateDynamics<FreeStreamCondition<StartupToConstantInflowSpeed>>(fluid_body, inflow_speed);
        auto &disposer_indication = main_methods.template addStateDynamics<WithinDisposerIndication>(disposer);
        auto &shift_pin = main_methods.template addStateDynamics<ConstantConstraintCK, Vecd>(buffer, "Displacement", Vecd::Zero());

        fluid_solver_config.particle_deletion_ = true;

        simulation_pipeline.insert_hook(
            SimulationHookPoint::BoundaryCondition, [&]()
            { free_stream_condition.exec(); inflow_condition.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleCreation, [&]()
            { injection.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleDeletionTagging, [&]()
            { disposer_indication.exec(); });

        simulation_pipeline.insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [&]()
            { shift_pin.exec(); });

        return;
    }
    if (type == "disposer")
    {
        auto &disposer = fluid_body.addBodyPart<OrientedBoxByCell>(oriented_box);
        auto &disposer_indication = main_methods.template addStateDynamics<WithinDisposerIndication>(disposer);

        fluid_solver_config.particle_deletion_ = true;

        simulation_pipeline.insert_hook(
            SimulationHookPoint::ParticleDeletionTagging, [&]()
            { disposer_indication.exec(); });

        return;
    }
    throw std::runtime_error(
        "FluidDynamicsBuilder::buildBoundaryConditionsIfPresent: unsupported: " + type);
}
//=================================================================================================//
AbstractBidirectionalBoundary &FluidDynamicsBuilder::createBiDirectionBoundary(
    SPHSimulation &sim, OrientedBoxByCell &oriented_box_by_cell,
    MainMethods &main_methods, const json &config)
{
    EntityManager &config_manager = sim.getConfigManager();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    if (config.contains("pressure"))
    {
        SPHBody &sph_body = oriented_box_by_cell.getSPHBody();
        std::string body_name = sph_body.Name();
        if (config_manager.hasEntity<WeaklyCompressibleFluid>(body_name + "WeaklyCompressibleFluid"))
        {
            auto &bi_directional_bd = main_methods.template addGeneralDynamics<
                BidirectionalBoundaryCK, LinearCorrectionCK, PressurePrescribed<WeaklyCompressibleFluid>>(
                oriented_box_by_cell, scaling_config.jsonToReal(config.at("pressure"), "Pressure"));
            return bi_directional_bd;
        }

        if (sph_body.isMatterMaterial<WeaklyCompressibleMixture>())
        {
            auto &bi_directional_bd = main_methods.template addGeneralDynamics<
                BidirectionalBoundaryCK, LinearCorrectionCK, PressurePrescribed<WeaklyCompressibleMixture>>(
                oriented_box_by_cell, scaling_config.jsonToReal(config.at("pressure"), "Pressure"));
            return bi_directional_bd;
        }
    }

    if (config.contains("velocity"))
    {
        StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();
        auto &measure_average_pressure = main_methods.addReduceDynamics<
            BufferAxisAverageCK<Real>>(oriented_box_by_cell, "Pressure");

        simulation_pipeline.insert_hook(
            SimulationHookPoint::PrepareBoundaryCondition, [&]()
            { measure_average_pressure.exec(); });

        // record the averages as measured for the boundary condition at the latest acoustic step
        SPHSystem &sph_system = sim.getSPHSystem();
        SingleVariable<Real> *sv_average_pressure = measure_average_pressure.svSingleVariable();
        sv_average_pressure->setScalingRef(scaling_config.getScalingRef("Pressure"));
        auto &average_pressure_recording = *config_manager.emplaceEntity<SingleVariableRecording<Real>>(
            sv_average_pressure->Name() + "Recording", sph_system, sv_average_pressure);

        simulation_pipeline.insert_hook(
            SimulationHookPoint::Observation, [&]()
            { average_pressure_recording.writeToFile(); });

        return createVelocityBiDirectionBoundary(
            oriented_box_by_cell, config_manager, main_methods, config);
    }

    if (config.contains("flow_rate"))
    {
        StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();
        auto &measure_average_velocity = main_methods.addReduceDynamics<
            BufferAxisAverageCK<Vecd>>(oriented_box_by_cell, "Velocity");
        auto &measure_average_pressure = main_methods.addReduceDynamics<
            BufferAxisAverageCK<Real>>(oriented_box_by_cell, "Pressure");

        simulation_pipeline.insert_hook(
            SimulationHookPoint::PrepareBoundaryCondition, [&]()
            { measure_average_velocity.exec(); measure_average_pressure.exec(); });

        // record the averages as measured for the boundary condition at the latest acoustic step
        SPHSystem &sph_system = sim.getSPHSystem();
        SingleVariable<Real> *sv_average_velocity = measure_average_velocity.svSingleVariable();
        SingleVariable<Real> *sv_average_pressure = measure_average_pressure.svSingleVariable();
        sv_average_velocity->setScalingRef(scaling_config.getScalingRef("Velocity"));
        sv_average_pressure->setScalingRef(scaling_config.getScalingRef("Pressure"));
        auto &average_velocity_recording = *config_manager.emplaceEntity<SingleVariableRecording<Real>>(
            sv_average_velocity->Name() + "Recording", sph_system, sv_average_velocity);
        auto &average_pressure_recording = *config_manager.emplaceEntity<SingleVariableRecording<Real>>(
            sv_average_pressure->Name() + "Recording", sph_system, sv_average_pressure);

        simulation_pipeline.insert_hook(
            SimulationHookPoint::Observation, [&]()
            { average_velocity_recording.writeToFile(); average_pressure_recording.writeToFile(); });

        return createFlowRateBiDirectionBoundary(
            oriented_box_by_cell, config_manager, main_methods, config);
    }

    throw std::runtime_error(
        "FluidDynamicsBuilder::createBiDirectionBoundary: unsupported boundary condition type");
}
//=================================================================================================//
class ParabolicInflowVelocityPrescribed
    : public VelocityPrescribed<WeaklyCompressibleFluid>
{
    using BaseCondition = VelocityPrescribed<WeaklyCompressibleFluid>;

  public:
    ParabolicInflowVelocityPrescribed(
        BaseParticles *particles, OrientedBoxByCell &oriented_box_by_cell,
        Real channel_height, Real max_speed, Real startup_time, Real relaxation_rate)
        : BaseCondition(particles),
          channel_height_(channel_height),
          max_speed_(max_speed),
          sv_buffer_pressure_average_(particles->getSingleVariableByName<Real>(
              "BufferAxisPressureAverage" + oriented_box_by_cell.PartIDName())),
          startup_time_(startup_time),
          relaxation_rate_(relaxation_rate)
    {
    }

    class ComputingKernel : public BaseCondition::ComputingKernel
    {
      public:
        template <class ExecutionPolicy>
        ComputingKernel(const ExecutionPolicy &ex_policy,
                        ParabolicInflowVelocityPrescribed &encloser)
            : BaseCondition::ComputingKernel(ex_policy, encloser),
              channel_height_(encloser.channel_height_),
              max_speed_(encloser.max_speed_),
              buffer_pressure_average_(
                  encloser.sv_buffer_pressure_average_->DelegatedData(ex_policy)),
              startup_time_(encloser.startup_time_),
              relaxation_rate_(encloser.relaxation_rate_)
        {
        }

        Real getPressure(const Real &input_pressure, Real time)
        {
            return *buffer_pressure_average_;
        }

        Real getAxisVelocity(
            const Vecd &input_position,
            const Real &input_axis_velocity,
            Real time)
        {
            Real y = input_position[1];
            Real eta = 2.0 * y / channel_height_;

            Real steady_velocity = max_speed_ * (1.0 - eta * eta);
            Real startup_factor =
                1.0 - math::exp(-time / startup_time_);

            Real target_velocity = steady_velocity * startup_factor;
            if (relaxation_rate_ == 1.0)
                return target_velocity;
            return input_axis_velocity +
                   relaxation_rate_ * (target_velocity - input_axis_velocity);
        }

      private:
        Real channel_height_;
        Real max_speed_;
        Real *buffer_pressure_average_;
        Real startup_time_;
        Real relaxation_rate_;
    };

  private:
    Real channel_height_;
    Real max_speed_;
    SingleVariable<Real> *sv_buffer_pressure_average_;
    Real startup_time_;
    Real relaxation_rate_;
};
//=================================================================================================//
AbstractBidirectionalBoundary &
FluidDynamicsBuilder::createVelocityBiDirectionBoundary(
    OrientedBoxByCell &oriented_box_by_cell,
    EntityManager &config_manager,
    MainMethods &main_methods,
    const json &config)
{
    auto &scaling_config =
        config_manager.getEntity<ScalingConfig>("ScalingConfig");

    SPHBody &sph_body = oriented_box_by_cell.getSPHBody();
    const std::string body_name = sph_body.Name();

    if (!config_manager.hasEntity<WeaklyCompressibleFluid>(
            body_name + "WeaklyCompressibleFluid"))
    {
        throw std::runtime_error(
            "Velocity boundary requires WeaklyCompressibleFluid.");
    }

    const auto &velocity = config.at("velocity");
    Real relaxation_rate = velocity.value("relaxation_rate", Real(1.0));
    if (!(relaxation_rate >= 0.0 && relaxation_rate <= 1.0))
    {
        throw std::runtime_error(
            "Velocity boundary relaxation_rate must be in [0, 1].");
    }

    if (velocity.at("profile").get<std::string>() != "parabolic")
    {
        throw std::runtime_error(
            "Velocity boundary currently supports only a parabolic profile.");
    }

    Real channel_height = scaling_config.jsonToReal(
        velocity.at("channel_height"), "Length");
    Real max_speed = scaling_config.jsonToReal(
        velocity.at("max_speed"), "Speed");

    const auto &startup = velocity.at("startup");

    if (startup.at("type").get<std::string>() != "exponential")
    {
        throw std::runtime_error(
            "Velocity boundary currently supports only exponential startup.");
    }

    Real startup_time = scaling_config.jsonToReal(
        startup.at("time_constant"), "Time");

    if (!(channel_height > 0.0) || !(startup_time > 0.0))
    {
        throw std::runtime_error(
            "Channel height and startup time must be positive.");
    }

    auto &boundary = main_methods.template addGeneralDynamics<
        BidirectionalBoundaryCK,
        LinearCorrectionCK,
        ParabolicInflowVelocityPrescribed>(
        oriented_box_by_cell, channel_height, max_speed, startup_time, relaxation_rate);

    return boundary;
}
//=================================================================================================//
template <class FluidType>
class AverageVelocityPrescribed
    : public VelocityPrescribed<FluidType>
{
    using BaseCondition = VelocityPrescribed<FluidType>;

  public:
    AverageVelocityPrescribed(
        BaseParticles *particles, OrientedBoxByCell &oriented_box_by_cell,
        Real target_average_velocity, Real startup_time, Real relaxation_rate)
        : BaseCondition(particles),
          target_average_velocity_(target_average_velocity),
          sv_buffer_axis_velocity_average_(particles->getSingleVariableByName<Real>(
              "BufferAxisVelocityAverage" + oriented_box_by_cell.PartIDName())),
          sv_buffer_pressure_average_(particles->getSingleVariableByName<Real>(
              "BufferAxisPressureAverage" + oriented_box_by_cell.PartIDName())),
          startup_time_(startup_time),
          relaxation_rate_(relaxation_rate)
    {
    }

    class ComputingKernel : public BaseCondition::ComputingKernel
    {
      public:
        template <class ExecutionPolicy>
        ComputingKernel(const ExecutionPolicy &ex_policy,
                        AverageVelocityPrescribed &encloser)
            : BaseCondition::ComputingKernel(ex_policy, encloser),
              target_average_velocity_(encloser.target_average_velocity_),
              buffer_axis_velocity_average_(
                  encloser.sv_buffer_axis_velocity_average_->DelegatedData(ex_policy)),
              buffer_pressure_average_(
                  encloser.sv_buffer_pressure_average_->DelegatedData(ex_policy)),
              startup_time_(encloser.startup_time_),
              relaxation_rate_(encloser.relaxation_rate_)
        {
        }

        Real getPressure(const Real &input_pressure, Real time)
        {
            return *buffer_pressure_average_;
        }

        Real getAxisVelocity(
            const Vecd &input_position,
            const Real &input_axis_velocity,
            Real time)
        {
            Real startup_factor =
                (startup_time_ > Real(0) && time < startup_time_)
                    ? 0.5 * (1.0 - math::cos(Pi * time / startup_time_))
                    : Real(1);
            Real target_average_velocity_startup = target_average_velocity_ * startup_factor;
            Real difference = (target_average_velocity_startup - *buffer_axis_velocity_average_);
            Real minimum_increment = target_average_velocity_ * 0.01;
            return input_axis_velocity +
                   SGN(difference) * SMAX(ABS(difference * relaxation_rate_), minimum_increment);
        }

      private:
        Real target_average_velocity_;
        Real *buffer_axis_velocity_average_;
        Real *buffer_pressure_average_;
        Real startup_time_;
        Real relaxation_rate_;
    };

  private:
    Real target_average_velocity_;
    SingleVariable<Real> *sv_buffer_axis_velocity_average_;
    SingleVariable<Real> *sv_buffer_pressure_average_;
    Real startup_time_;
    Real relaxation_rate_;
};
//=================================================================================================//
AbstractBidirectionalBoundary &
FluidDynamicsBuilder::createFlowRateBiDirectionBoundary(
    OrientedBoxByCell &oriented_box_by_cell,
    EntityManager &config_manager,
    MainMethods &main_methods,
    const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    SPHBody &sph_body = oriented_box_by_cell.getSPHBody();
    std::string body_name = sph_body.Name();
    std::string oriented_box_name = config.at("oriented_box").get<std::string>();
    Real flow_rate = scaling_config.jsonToReal(config.at("flow_rate"), "VolumetricFlowRate");
    if (!config.contains("cross_section_area"))
    {
        throw std::runtime_error(
            "FluidDynamicsBuilder::createFlowRateBiDirectionBoundary: flow_rate at OrientedBox '" +
            oriented_box_name + "' requires cross_section_area.");
    }
    Real cross_section_area = scaling_config.jsonToReal(config.at("cross_section_area"), "Area");
    if (cross_section_area <= Real(0))
    {
        throw std::runtime_error(
            "FluidDynamicsBuilder::createFlowRateBiDirectionBoundary: cross_section_area at OrientedBox '" +
            oriented_box_name + "' must be positive.");
    }
    Real target_average_velocity = flow_rate / cross_section_area;
    Real startup_time = Real(0);
    if (config.contains("startup_time"))
    {
        startup_time = scaling_config.jsonToReal(config.at("startup_time"), "Time");
        if (!(startup_time > Real(0)))
        {
            throw std::runtime_error(
                "FluidDynamicsBuilder::createFlowRateBiDirectionBoundary: startup_time at OrientedBox '" +
                oriented_box_name + "' must be positive.");
        }
    }

    if (config_manager.hasEntity<WeaklyCompressibleFluid>(body_name + "WeaklyCompressibleFluid"))
    {
        auto &boundary = main_methods.template addGeneralDynamics<
            BidirectionalBoundaryCK,
            LinearCorrectionCK,
            AverageVelocityPrescribed<WeaklyCompressibleFluid>>(
            oriented_box_by_cell, target_average_velocity, startup_time, 0.001);
        return boundary;
    }

    if (sph_body.isMatterMaterial<WeaklyCompressibleMixture>())
    {
        auto &boundary = main_methods.template addGeneralDynamics<
            BidirectionalBoundaryCK,
            LinearCorrectionCK,
            AverageVelocityPrescribed<WeaklyCompressibleMixture>>(
            oriented_box_by_cell, target_average_velocity, startup_time, 0.001);
        return boundary;
    }

    throw std::runtime_error(
        "FluidDynamicsBuilder::createFlowRateBiDirectionBoundary: flow_rate at OrientedBox '" +
        oriented_box_name + "' requires a weakly compressible fluid or mixture material.");
}
//=================================================================================================//
} // namespace SPH