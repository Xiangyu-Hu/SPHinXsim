#include "base_simulation_builder.hpp"

#include "base_body.hpp"
#include "base_body_part.hpp"
#include "base_particle_generator.hpp"
#include "base_particles.hpp"
#include "complex_geometry.h"
#include "elastic_solid.h"
#include "external_force.h"
#include "force_prior_ck.hpp"
#include "io_base_ck.hpp"
#include "material_builder.h"
#include "particle_generator_reserve.h"
#include "predefined_bodies.h"
#include "recording_builder.h"
#include "sph_simulation.h"
#include "sph_system.hpp"

namespace SPH
{
//=================================================================================================//
VariableConfig parseVariableConfig(const json &config)
{
    VariableConfig variable_config;
    if (config.contains("real_type"))
    {
        variable_config.type_ = "Real";
        variable_config.name_ = config.at("real_type").get<std::string>();
        return variable_config;
    }

    if (config.contains("vector_type"))
    {
        variable_config.type_ = "Vecd";
        variable_config.name_ = config.at("vector_type").get<std::string>();
        return variable_config;
    }

    throw std::runtime_error("parseVariableConfig not supported variable type.");
}
//=================================================================================================//
SimulationBuilder::SimulationBuilder() {}
//=================================================================================================//
SimulationBuilder::~SimulationBuilder() = default;
//=================================================================================================//
void SimulationBuilder::initializeAllBodyConfigs(EntityManager &config_manager)
{
    config_manager.emplaceEntity<SPHBodiesConfig>("FluidBodiesConfig");
    config_manager.emplaceEntity<SPHBodiesConfig>("ContinuumBodiesConfig");
    config_manager.emplaceEntity<SPHBodiesConfig>("SolidBodiesConfig");
}
//=================================================================================================//
void SimulationBuilder::buildFluidBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");

    for (const auto &fb : config)
    {
        const std::string name = fb.at("name").get<std::string>();
        SPHBodyConfig &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = fb.value("has_gravity", true);
        fluid_bodies_config.push_back(&body_config);

        Shape &fluid_shape = config_manager.getEntity<Shape>(name);
        auto &fluid_body = sph_system.addBody<FluidBody>(fluid_shape, name);
        MaterialBuilder::addMaterial(config_manager, fluid_body, fb.at("material"));

        if (fb.contains("surface_type"))
        {
            fluid_body.setSurfaceType(fb.at("surface_type").get<std::string>());
        }

        if (fb.contains("particle_reserve_factor"))
        {
            ParticleBuffer<ReserveSizeFactor> inlet_buffer(
                scaling_config.jsonToReal(fb.at("particle_reserve_factor"), "Dimensionless"));
            fluid_body.generateParticlesWithReserve<BaseParticles, Reload>(inlet_buffer, name);
        }
        else
        {
            fluid_body.generateParticles<BaseParticles, Reload>(name);
        }
    }
}
//=================================================================================================//
void SimulationBuilder::buildContinuumBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>("ContinuumBodiesConfig");

    for (const auto &cb : config)
    {
        const std::string name = cb.at("name").get<std::string>();
        SPHBodyConfig &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = cb.value("has_gravity", true);
        continuum_bodies_config.push_back(&body_config);

        Shape &shape = config_manager.getEntity<Shape>(name);
        auto &continuum_body = sph_system.addBody<RealBody>(shape, name);
        MaterialBuilder::addMaterial(config_manager, continuum_body, cb.at("material"));
        continuum_body.generateParticles<BaseParticles, Reload>(name);
    }
}
//=================================================================================================//
void SPHBodyConfig::setStatic()
{
    is_moving_ = false;
    has_dynamics_ = false;
    is_interactive_ = false;
}
//=================================================================================================//
void SPHBodyConfig::setDeformable()
{
    is_moving_ = true;
    has_dynamics_ = true;
    is_interactive_ = true;
}
//=================================================================================================//
void SPHBodyConfig::setHasDynamics()
{
    has_dynamics_ = true;
    is_interactive_ = true;
}
//=================================================================================================//
void SimulationBuilder::buildSolidBodies(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");

    for (const auto &sb : config)
    {
        const std::string name = sb.at("name").get<std::string>();
        auto &body_config = config_manager.getEntity<SPHBodyConfig>(name);
        body_config.has_gravity_ = sb.value("has_gravity", false);
        solid_bodies_config.push_back(&body_config);
        body_config.setStatic();

        if (sb.contains("is_moving"))
            body_config.is_moving_ = sb.at("is_moving").get<bool>();
        if (sb.contains("has_dynamics"))
            body_config.has_dynamics_ = sb.at("has_dynamics").get<bool>();
        if (sb.contains("is_interactive_"))
            body_config.is_interactive_ = sb.at("is_interactive").get<bool>();

        Shape &solid_shape = config_manager.getEntity<Shape>(name);
        auto &solid_body = sph_system.addBody<SolidBody>(solid_shape, name);
        solid_body.defineAdaptationRatios(body_config.h_spacing_ratio_, body_config.refinement_to_global_);
        MaterialBuilder::addMaterial(config_manager, solid_body, sb.at("material"));
        if (!config_manager.hasEntity<Solid>(name + "RigidBody"))
            body_config.setDeformable();

        BaseParticles &reload_particles = solid_body.generateParticles<BaseParticles, Reload>(name);
        reload_particles.reloadExtraVariable<Vecd>("NormalDirection");
        reload_particles.reloadExtraVariable<Real>("SignedDistance");
    }
}
//=================================================================================================//
void SimulationBuilder::parseSolverParameters(EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    config_manager.emplaceEntity<
        SolverCommonConfig>("SolverCommonConfig", parseSolverCommonConfig(scaling_config, config));
}
//=================================================================================================//
RestartConfig SimulationBuilder::parseRestartConfig(const json &config)
{
    RestartConfig restart_config;
    if (config.contains("save_interval"))
        restart_config.save_interval_ = config.at("save_interval").get<int>();
    restart_config.restore_step_ = config.at("restore_step").get<int>();
    if (config.contains("summary_enabled"))
        restart_config.summary_enabled_ = config.at("summary_enabled").get<bool>();
    return restart_config;
}
//=================================================================================================//
SolverCommonConfig SimulationBuilder::parseSolverCommonConfig(
    const ScalingConfig &scaling_config, const json &config)
{
    SolverCommonConfig solver_common_config;

    if (config.contains("end_time"))
        solver_common_config.end_time_ = scaling_config.jsonToReal(config.at("end_time"), "Time");

    if (config.contains("output_interval"))
        solver_common_config.output_interval_ = scaling_config.jsonToReal(config.at("output_interval"), "Time");
    else
        solver_common_config.output_interval_ = solver_common_config.end_time_ / 100.0; // default to 100 output frames

    if (config.contains("screen_interval"))
        solver_common_config.screen_interval_ = config.at("screen_interval").get<UnsignedInt>();

    if (config.contains("observation_interval"))
        solver_common_config.observation_interval_ = config.at("observation_interval").get<UnsignedInt>();

    return solver_common_config;
}
//=================================================================================================//
int SimulationBuilder::parseLoglevel(const json &config)
{
    std::string log_description = "info"; // default log level
    if (config.contains("log_level"))
    {
        log_description = config.at("log_level").get<std::string>();
        if (log_description == "trace")
            return 0;
        if (log_description == "debug")
            return 1;
        if (log_description == "info")
            return 2;
        if (log_description == "warning")
            return 3;
        if (log_description == "error")
            return 4;
        if (log_description == "critical")
            return 5;
        if (log_description == "off")
            return 6;

        throw std::runtime_error(
            "parseLoglevel: invalid log level description: " + log_description);
    }
    return 2; // default log level is info
}
//=================================================================================================//
void SimulationBuilder::parseScheduledEvents(SPHSimulation &sim, const json &config, bool &on_flag)
{
    auto &config_manager = sim.getConfigManager();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &time_stepper = sim.getSPHSolver().getTimeStepper();

    on_flag = false; // disable until switch_on_time
    Real switch_on_time = scaling_config.jsonToReal(config.at("switch_on_time"), "Time");
    time_stepper.getEventScheduler().schedule(
        switch_on_time, [&]()
        { on_flag = true; });

    if (config.contains("duration"))
    {
        Real duration = scaling_config.jsonToReal(config.at("duration"), "Time");
        Real switch_off_time = switch_on_time + duration;
        time_stepper.getEventScheduler().schedule(
            switch_off_time, [&]()
            { on_flag = false; });
    }
}
//=================================================================================================//
void SimulationBuilder::buildExternalForceIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    if (!config.contains("gravity"))
        return;

    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &gravity_config = *config_manager.emplaceEntity<GravityConfig>("GravityConfig");
    auto &gravity_force = main_methods.addParticleDynamicsGroup();

    const json &config_gravity = config.at("gravity");
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    gravity_config.gravity_ = Gravity(scaling_config.jsonToVecd(config_gravity, "Acceleration"));

    const auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    for (const auto *fb : fluid_bodies_config)
    {
        if (!fb->has_gravity_)
            continue;

        auto &fluid_body = sph_system.getBodyByName<FluidBody>(fb->name_);
        gravity_force.add(&main_methods.template addStateDynamics<GravityForceCK<Gravity>>(
            fluid_body, gravity_config.gravity_));
    }

    const auto &continuum_bodies_config = config_manager.getEntity<SPHBodiesConfig>("ContinuumBodiesConfig");
    for (const auto *cb : continuum_bodies_config)
    {
        if (!cb->has_gravity_)
            continue;

        auto &continuum_body = sph_system.getBodyByName<RealBody>(cb->name_);
        gravity_force.add(&main_methods.template addStateDynamics<GravityForceCK<Gravity>>(
            continuum_body, gravity_config.gravity_));
    }

    const auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");
    for (const auto *sb : solid_bodies_config)
    {
        if (!sb->has_gravity_)
            continue;

        auto &solid_body = sph_system.getBodyByName<SolidBody>(sb->name_);
        gravity_force.add(&main_methods.template addStateDynamics<GravityForceCK<Gravity>>(
            solid_body, gravity_config.gravity_));
    }

    if (gravity_force.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::AfterInitialCondition, [&]()
            { gravity_force.exec(); });
    }
}
//=================================================================================================//
void SimulationBuilder::buildInitialConditionIfPresent(
    SPHSimulation &sim, MainMethods &method_container, const json &config)
{
    if (config.contains("initial_conditions"))
    {
        auto &sph_system = sim.getSPHSystem();
        auto &config_manager = sim.getConfigManager();
        auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
        auto &initialization_pipeline = sim.getInitializationPipeline();

        auto &dynamics = method_container.addParticleDynamicsGroup();
        for (const auto &ic : config.at("initial_conditions"))
        {
            const std::string name = ic.at("body_name").get<std::string>();
            auto &real_body = sph_system.getBodyByName<RealBody>(name);
            for (const auto &assignment : ic.at("assignments"))
            {
                if (assignment.contains("region"))
                {
                    std::string region_name = assignment.at("region").get<std::string>();
                    auto &oriented_box = config_manager.getEntity<OrientedBox>(region_name);
                    auto &body_region = real_body.template addBodyPart<OrientedBoxByParticle>(oriented_box);
                    dynamics.add(&addVariableAssignment(method_container, body_region, scaling_config, assignment));
                }
                else
                {
                    dynamics.add(&addVariableAssignment(method_container, real_body, scaling_config, assignment));
                }
            }
        }

        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialCondition, [&]()
            { dynamics.exec(); });
    }
}
//=================================================================================================//
void SimulationBuilder::buildRestartFromFileIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    EntityManager &config_manager = sim.getConfigManager();
    SPHSystem &sph_system = sim.getSPHSystem();
    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();

    auto &restart_config = config_manager.getEntity<RestartConfig>("RestartConfig");
    sph_system.setRestartStep(restart_config.restore_step_);
    auto &restart_io = main_methods.template addIODynamics<RestartIOCK>(
        sph_system, restart_config.summary_enabled_);

    auto &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::ExtraOutput, [&]()
        { 
                if (time_stepper.getIterationStep() % restart_config.save_interval_ == 0)
                {
                    restart_io.writeToFile(time_stepper.getIterationStep());
                } });

    auto &initialization_pipeline = sim.getInitializationPipeline();
    if (restart_config.restore_step_ != 0)
    {
        initialization_pipeline.insert_hook(
            InitializationHookPoint::RestartFromFile, [&]()
            { 
                    time_stepper.setRestartStep(restart_config.restore_step_);
                    restart_io.readRestartFiles(restart_config.restore_step_); });
    }
}
//=================================================================================================//
void SimulationBuilder::buildStartupAccelerationIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    if (!config.contains("startup_acceleration"))
        return;

    // Both implementations use the same gravity force storage.
    if (config.contains("gravity"))
    {
        throw std::runtime_error(
            "Combining gravity and startup_acceleration is not supported.");
    }

    const auto &startup = config.at("startup_acceleration");
    auto &config_manager = sim.getConfigManager();
    auto &scaling_config =
        config_manager.getEntity<ScalingConfig>("ScalingConfig");

    const std::string body_name =
        startup.at("body_name").get<std::string>();

    Vecd target_velocity = scaling_config.jsonToVecd(
        startup.at("target_velocity"), "Speed");
    Real duration = scaling_config.jsonToReal(
        startup.at("duration"), "Time");

    if (!(duration > 0.0))
    {
        throw std::runtime_error(
            "Startup acceleration duration must be positive.");
    }

    auto &fluid_body =
        sim.getSPHSystem().getBodyByName<FluidBody>(body_name);

    auto &startup_force =
        main_methods.addStateDynamics<GravityForceCK<StartupAcceleration>>(
            fluid_body, StartupAcceleration(target_velocity, duration));

    auto *startup_force_ptr = &startup_force;

    sim.getInitializationPipeline().insert_hook(
        InitializationHookPoint::AfterInitialCondition,
        [startup_force_ptr]()
        {
            startup_force_ptr->exec();
        });

    sim.getSimulationPipeline().insert_hook(
        SimulationHookPoint::AfterLinearCorrectionMatrix,
        [startup_force_ptr]()
        {
            startup_force_ptr->exec();
        });
}
//=================================================================================================//
} // namespace SPH
