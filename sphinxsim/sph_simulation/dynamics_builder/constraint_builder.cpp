#include "constraint_builder.h"

#include "base_body.hpp"
#include "base_body_part.hpp"
#include "general_constraint_ck.hpp"
#include "geometry_builder.h"
#include "particle_method_container.h"
#include "recording_builder.h"
#include "simbody_system.h"
#include "solid_constraint.hpp"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"
#ifdef SPHINXSIM_PROJECT
#include "sphinxsim_project.h"
#endif

#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
void ConstraintBuilder::parseConstraint(
    EntityManager &config_manager, ConstraintConfig &constraint_config,
    const std::string &body_name, const json &config)
{
    auto &sph_body_config = config_manager.getEntity<SPHBodyConfig>(body_name);
    if (sph_body_config.is_moving_ == false)
    {
        throw std::runtime_error(
            "ConstraintBuilder::parseConstraint: constrained body must be moving: " + body_name);
    };

    const std::string type = config.at("type").get<std::string>();

    if (type == "fixed")
    {
        std::string region_name =
            config.contains("region") ? config.at("region").get<std::string>() : body_name;
        constraint_config.fixed_.push_back(region_name);
        config_manager.emplaceEntity<FixedConstraintConfig>(region_name);
        return;
    }

    if (type == "simbody")
    {
        std::string shape_name =
            !config.contains("shape") ? body_name : config.at("shape").get<std::string>();
        constraint_config.simbody_.push_back(shape_name);
        auto &constraint = *config_manager.emplaceEntity<SimbodyConstraintConfig>(shape_name);
        constraint.mobilized_body_type_ =
            parseMobilizedBody(config_manager, shape_name, config);
        return;
    }

    throw std::runtime_error(
        "ConstraintBuilder::parseConstraint: unsupported: " + type);
}
//=================================================================================================//
std::string ConstraintBuilder::parseMobilizedBody(
    EntityManager &config_manager, const std::string &shape_name, const json &config)
{
    std::string mobilized_body_type = config.at("mobilized_body").get<std::string>();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    if (mobilized_body_type == "planar")
    {
        auto &mobilized_body_config =
            *config_manager.emplaceEntity<MobilizedBodyPlanarConfig>(shape_name);
        mobilized_body_config.angular_velocity_ =
            2.0 * Pi * scaling_config.jsonToReal(config.at("angular_velocity"), "AngularVelocity");
        mobilized_body_config.velocity_ = scaling_config.jsonToVec2d(config.at("velocity"), "Velocity");
        return mobilized_body_type;
    }

    if (mobilized_body_type == "pin")
    {
        auto &mobilized_body_config =
            *config_manager.emplaceEntity<MobilizedBodyPinConfig>(shape_name);
        mobilized_body_config.angular_velocity_ =
            2.0 * Pi * scaling_config.jsonToReal(config.at("angular_velocity"), "AngularVelocity");
        return mobilized_body_type;
    }

    throw std::runtime_error(
        "ConstraintBuilder::parseMobilizedBody:simbody unsupported mobilized body type: " + mobilized_body_type);
}
//=================================================================================================//
ParticleDynamicsGroup &ConstraintBuilder::addFixedConstraintIfPresent(
    EntityManager &config_manager, MainMethods &main_methods, RealBody &real_body)
{
    auto &dynamics_group = main_methods.addParticleDynamicsGroup();

    std::string body_name = real_body.Name();
    if (!config_manager.hasEntity<ConstraintConfig>(body_name))
    {
        return dynamics_group;
    }

    auto &constraint_config = config_manager.getEntity<ConstraintConfig>(body_name);
    for (const auto &cs : constraint_config.fixed_)
    {
        if (cs != body_name)
        {
            auto &oriented_box = config_manager.getEntity<OrientedBox>(cs);
            auto &body_part = real_body.template addBodyPart<OrientedBoxByParticle>(oriented_box);
            dynamics_group.add(&main_methods.template addStateDynamics<FixConstraintCK>(body_part));
        }
        else
        {
            dynamics_group.add(&main_methods.template addStateDynamics<FixConstraintCK>(real_body));
        }
    }

    return dynamics_group;
}
//=================================================================================================//
void ConstraintBuilder::buildSimbodyMobilizedBody(
    EntityManager &config_manager, SimbodySystem &simbody_system, RealBody &real_body)
{
    std::string body_name = real_body.Name();
    auto &constraint_config = config_manager.getEntity<ConstraintConfig>(body_name);
    for (const auto &cs : constraint_config.simbody_)
    {
        Shape &shape = config_manager.getEntity<Shape>(cs);
        SolidBodyPartForSimbodyCK &body_part = real_body.addBodyPart<SolidBodyPartForSimbodyCK>(shape);
        config_manager.addEntity<SolidBodyPartForSimbodyCK>(cs, &body_part);

        std::string simbody_name = simbody_system.createRigidBody(body_part);
        std::string mobilized_body_type =
            config_manager.getEntity<SimbodyConstraintConfig>(cs).mobilized_body_type_;

        if (mobilized_body_type == "planar")
        {
            simbody_system.createMobilizedBody(simbody_name, "Ground", "Planar");
            auto &planar_config = config_manager.getEntity<MobilizedBodyPlanarConfig>(cs);
            simbody_system.setUForMobilizedPlanar(
                simbody_name, planar_config.velocity_, planar_config.angular_velocity_);
            continue;
        }

        if (mobilized_body_type == "pin")
        {
            simbody_system.createMobilizedBody(simbody_name, "Ground", "Pin");
            auto &pin_config = config_manager.getEntity<MobilizedBodyPinConfig>(cs);
            simbody_system.setUForMobilizedPin(simbody_name, pin_config.angular_velocity_);
            continue;
        }

        throw std::runtime_error(
            "ConstraintBuilder::buildSimbodyMobilizedBody: unsupported mobilized body type: " + mobilized_body_type);
    }
}
//=================================================================================================//
void ConstraintBuilder::buildConstraintsIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    if (!config.contains("body_constraints"))
        return;

    SPHSystem &sph_system = sim.getSPHSystem();
    for (const auto &constraint_config : config.at("body_constraints"))
    {
        const std::string body_name = constraint_config.at("body_name").get<std::string>();
        RealBody &real_body = sph_system.getBodyByName<RealBody>(body_name);
        addConstraint(sim, main_methods, real_body, constraint_config);
    }
}
//=================================================================================================//
void ConstraintBuilder::addConstraint(
    SPHSimulation &sim, MainMethods &main_methods, RealBody &real_body, const json &config)
{
    auto &sph_system = sim.getSPHSystem();
    EntityManager &config_manager = sim.getConfigManager();
    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();
    StagePipeline<SimulationHookPoint> &simulation_pipeline = sim.getSimulationPipeline();

    auto &sph_body_config = config_manager.getEntity<SPHBodyConfig>(real_body.Name());
    if (sph_body_config.is_moving_ == false)
    {
        throw std::runtime_error(
            "ConstraintBuilder::ConstraintBuilder: constrained body must be moving: " + real_body.Name());
    };

    const std::string type = config.at("type").get<std::string>();

    if (type == "fixed")
    {
        auto &constraint = main_methods.addParticleDynamicsGroup();
        if (config.contains("region"))
        {
            auto &oriented_box = config_manager.getEntity<OrientedBox>(config.at("region").get<std::string>());
            auto &body_part = real_body.template addBodyPart<OrientedBoxByParticle>(oriented_box);
            constraint.add(&main_methods.template addStateDynamics<FixConstraintCK>(body_part));
        }
        else
        {
            constraint.add(&main_methods.template addStateDynamics<FixConstraintCK>(real_body));
        }

        simulation_pipeline.insert_hook(
            SimulationHookPoint::BoundaryCondition, [&]()
            { constraint.exec(); });
        return;
    }

    if (type == "simbody")
    {
        auto &simbody_system = sph_system.getSimbodySystem();
        Shape &shape = config_manager.getEntity<Shape>(real_body.Name());
        SolidBodyPartForSimbodyCK &body_part = real_body.addBodyPart<SolidBodyPartForSimbodyCK>(shape);
        parseSimbodyMobilizedBody(config_manager, simbody_system, body_part, config);
        simbody_system.initializeStateForIntegrator();
        simbody_system.checkInitialSimbodyState(shape.Name());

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

        auto &constraint = main_methods.template addStateDynamics<
            solid_dynamics::ConstraintBodyPartBySimBodyCK>(body_part, simbody_system);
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
                constraint.exec(); });
        return;
    }

#ifdef SPHINXSIM_PROJECT
    if (addExtraBodyConstraint(sim, main_methods, real_body, config))
    {
        return;
    }
#endif

    throw std::runtime_error(
        "ConstraintBuilder::ConstraintBuilder: unsupported: " + type);
}
//=================================================================================================//
void ConstraintBuilder::parseSimbodyMobilizedBody(
    EntityManager &config_manager, SimbodySystem &simbody_system,
    SolidBodyPartForSimbodyCK &body_part, const json &config)
{
    const std::string &mobilized_body_type = config.at("mobilized_body").get<std::string>();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    std::string simbody_name = simbody_system.createRigidBody(body_part);

    if (mobilized_body_type == "planar")
    {
        simbody_system.createMobilizedBody(simbody_name, "Ground", "Planar");
        Real omega_z = 2.0 * Pi * scaling_config.jsonToReal(config.at("angular_velocity"), "AngularVelocity");
        Vec2d velocity = scaling_config.jsonToVec2d(config.at("velocity"), "Velocity");
        simbody_system.setUForMobilizedPlanar(simbody_name, velocity, omega_z);
        return;
    }

    if (mobilized_body_type == "pin")
    {
        simbody_system.createMobilizedBody(simbody_name, "Ground", "Pin");
        Real omega_z = 2.0 * Pi * scaling_config.jsonToReal(config.at("angular_velocity"), "AngularVelocity");
        simbody_system.setUForMobilizedPin(simbody_name, omega_z);
        return;
    }

    throw std::runtime_error(
        "ConstraintBuilder::addConstraint:simbody unsupported mobilized body type: " + mobilized_body_type);
}
//=================================================================================================//
} // namespace SPH
