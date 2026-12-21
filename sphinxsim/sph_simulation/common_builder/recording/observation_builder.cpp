#include "recording_builder.hpp"

#include "base_body.hpp"
#include "constraint_builder.h"
#include "elastic_solid.h"
#include "io_vtk_mesh_ck.h"
#include "observer_particles.h"
#include "predefined_bodies.h"
#include "sph_system.hpp"
#include "update_body_relation.hpp"

#ifdef SPHINXSYS_3D
#include "triangle_mesh_shape.h"
#endif

#include <nlohmann/json.hpp>

namespace SPH
{
//=================================================================================================//
std::string RecordingBuilder::getObserverRelationName(const ObserverConfig &observer_config)
{
    return observer_config.name_ + observer_config.observed_body_;
}
//=================================================================================================//
ObserverConfig RecordingBuilder::parseObserverConfig(const json &config)
{
    ObserverConfig observer_config;
    observer_config.name_ = config.at("name").get<std::string>();
    observer_config.observed_body_ = config.at("observed_body").get<std::string>();
    if (config.contains("type"))
    {
        observer_config.type_ = config.at("type").get<std::string>();
    }
    observer_config.observed_variable_ = parseVariableConfig(config.at("variable"));
    return observer_config;
}
//=================================================================================================//
void RecordingBuilder::addObserves(
    SPHSystem &sph_system, EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    for (const auto &ob : config)
    {
        ObserverConfig observer_config = parseObserverConfig(ob);
        std::string name = observer_config.name_;
        std::string observed_body_name = observer_config.observed_body_;
        auto &real_body = sph_system.getBodyByName<RealBody>(observed_body_name);
        if (observer_config.type_ == "Proxy")
        {
            if (!real_body.isMatterMaterial<Solid>())
                throw std::runtime_error(
                    "RecordingBuilder::addObserves: Proxy only for Solid Body");
        }
        else
        {
            if (real_body.isMatterMaterial<Solid>())
            {
                observer_config.type_ = "Lagrangian";
            }
        }
        config_manager.emplaceEntity<ObserverConfig>(name, observer_config);

        if (observer_config.type_ != "Proxy")
        {
            StdVec<Vecd> positions;
            for (const auto &p : ob.at("positions"))
            {
                positions.push_back(scaling_config.jsonToVecd(p, "Length"));
            }
            ObserverBody &observer_body = sph_system.addBody<ObserverBody>(name);
            observer_body.generateParticles<ObserverParticles>(positions);
            continue;
        }

#ifdef SPHINXSYS_3D

        ObserverBody &proxy_body = sph_system.addBody<ObserverBody>(name);
        proxy_body.generateParticles<ObserverParticles>(
            config_manager.getEntity<TriangleMeshShape>(observed_body_name));
#endif
    }
}
//=================================================================================================//
void RecordingBuilder::buildObservationIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    if (!config.contains("observers"))
        return;

    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();

    addObserves(sph_system, config_manager, config.at("observers"));

    StdVec<ObserverConfig *> observer_configs = config_manager.entitiesWith<ObserverConfig>();
    auto &elerian_config_dynamics = main_methods.addParticleDynamicsGroup();
    auto &lagrangian_config_dynamics = main_methods.addParticleDynamicsGroup();

    for (auto &observer_config : observer_configs)
    {
        ObserverBody &observer_body = sph_system.getBodyByName<ObserverBody>(observer_config->name_);
        RealBody &observed_body = sph_system.getBodyByName<RealBody>(observer_config->observed_body_);
        if (observer_config->type_ == "Eulerian")
        {
            auto &observer_relation = sph_system.addContactRelation(observer_body, observed_body);
            elerian_config_dynamics.add(&main_methods.addRelationDynamics(observer_relation));
        }
        else
        {
            auto &observer_relation = sph_system.addContactRelation(
                observer_body, observed_body, ConfigType::Lagrangian);
            lagrangian_config_dynamics.add(&main_methods.addRelationDynamics(observer_relation));
        }
    }

    auto &initialization_pipeline = sim.getInitializationPipeline();
    initialization_pipeline.insert_hook(
        InitializationHookPoint::InitialUpdateConfiguration, [&]()
        {
            lagrangian_config_dynamics.exec();
            elerian_config_dynamics.exec(); });

    auto &time_stepper = sim.getSPHSolver().getTimeStepper();
    auto &observer_io = addObserveRecorder(sph_system, config_manager, main_methods);
    initialization_pipeline.insert_hook(
        InitializationHookPoint::InitialObservation, [&]()
        { observer_io.writeToFile(time_stepper.getIterationStep()); });

    auto &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::Observation, [&]()
        {
            elerian_config_dynamics.exec();
            observer_io.writeToFile(time_stepper.getIterationStep()); });

#ifdef SPHINXSYS_3D
    RecordingBuilder::buildProxyRecorderIfPresent(sim, main_methods);
#endif
}
//=================================================================================================//
IODynamicsGroup &RecordingBuilder::addObserveRecorder(
    SPHSystem &sph_system, EntityManager &config_manager, MainMethods &main_methods)
{
    auto &observer_io = main_methods.addIODynamicsGroup(sph_system);
    StdVec<ObserverConfig *> observer_configs = config_manager.entitiesWith<ObserverConfig>();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    for (auto &observer_config : observer_configs)
    {
        if (observer_config->type_ == "Proxy")
            continue;

        std::string relation_name = getObserverRelationName(*observer_config);
        auto &observer_relation = sph_system.getRelationByName<
            Contact<Relation<ObserverBody, RealBody>>>(relation_name);

        observer_io.add(addObserveRecorderWithVariableConfig(
            scaling_config, observer_config->observed_variable_, main_methods, observer_relation));
    }
    return observer_io;
}
#ifdef SPHINXSYS_3D
//=================================================================================================//
void RecordingBuilder::buildProxyRecorderIfPresent(SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    StdVec<ObserverConfig *> observer_configs = config_manager.entitiesWith<ObserverConfig>();
    auto &proxy_dynamics = main_methods.addParticleDynamicsGroup();
    auto &proxy_recording = main_methods.addIODynamicsGroup(sph_system);

    for (auto &observer_config : observer_configs)
    {
        if (observer_config->type_ != "Proxy")
            continue;

        std::string relation_name = getObserverRelationName(*observer_config);
        auto &observer_relation = sph_system.getRelationByName<
            Contact<Relation<ObserverBody, RealBody>>>(relation_name);
        proxy_dynamics.add(&addProxyInterpolationWithVariableConfig(
            observer_config->observed_variable_, main_methods, observer_relation));

        auto &proxy_body = sph_system.getBodyByName<ObserverBody>(observer_config->name_);
        std::string observed_body_name = observer_config->observed_body_;
        proxy_recording.add(&main_methods.addBodyStateRecorder<BodyStatesRecordingToTriangleMeshVtpCK>(
            proxy_body, config_manager.getEntity<TriangleMeshShape>(observed_body_name)));

        if (config_manager.hasEntity<SimbodyConstraintConfig>(observed_body_name))
        {
            auto &sv_simbody_state = config_manager.getEntity<SingleVariable<SimbodyState>>(observed_body_name);
            proxy_dynamics.add(&main_methods.addInteractionDynamics<InterpolationPosition, SimbodyTransform>(
                observer_relation, SimbodyTransform(&sv_simbody_state)));
            continue;
        }

        auto &observed_body = sph_system.getBodyByName<RealBody>(observed_body_name);
        if (observed_body.isMatterMaterial<ElasticSolid>())
        {
            proxy_dynamics.add(&main_methods.addInteractionDynamics<InterpolationPosition, DeformationTransform>(
                observer_relation, DeformationTransform(observed_body.getBaseParticles())));
            continue;
        }
    }

    if (proxy_dynamics.hasDynamics())
    {
        auto &initialization_pipeline = sim.getInitializationPipeline();
        initialization_pipeline.insert_hook(
            InitializationHookPoint::InitialOtherStateRecording, [&]()
            { 
                proxy_dynamics.exec();
                proxy_recording.writeToFile(); });

        auto &simulation_pipeline = sim.getSimulationPipeline();
        simulation_pipeline.insert_hook(
            SimulationHookPoint::OtherStateRecording, [&]()
            { 
                proxy_dynamics.exec();
                proxy_recording.writeToFile(); });
    }
}
#endif
//=================================================================================================//
} // namespace SPH
