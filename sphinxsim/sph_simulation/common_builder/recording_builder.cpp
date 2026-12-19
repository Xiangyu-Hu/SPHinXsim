#include "recording_builder.hpp"

#include "base_body.hpp"
#include "base_body_part.h"
#include "base_particles.hpp"
#include "body_builder.h"
#include "constraint_builder.h"
#include "elastic_solid.h"
#include "external_force.h"
#include "general_reduce_ck.hpp"
#include "interpolation_dynamics.h"
#include "io_base.hpp"
#include "io_base_ck.hpp"
#include "io_vtk.hpp"
#include "io_vtk_mesh_ck.h"
#include "observer_particles.h"
#include "predefined_bodies.h"
#include "sph_simulation.h"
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
            config_manager.getEntity<TriangleMeshShape>(observer_config.observed_body_));
#endif
    }
}
//=================================================================================================//
void RecordingBuilder::addVariableToStateRecorder(
    BodyStatesRecording &state_recording, SPHBody &sph_body, const json &config)
{
    for (const auto &[type_key, _] : config.items())
    {
        if (type_key != "int_type" && type_key != "real_type" && type_key != "vector_type")
        {
            throw std::runtime_error(
                "RecordingBuilder::addVariableToStateRecorder unsupported variable type key: " +
                type_key + ". Supported keys are: int_type, real_type, vector_type.");
        }
    }

    if (config.contains("int_type"))
    {
        StdVec<std::string> int_variables = config.at("int_type").get<StdVec<std::string>>();
        for (const auto &int_var : int_variables)
        {
            state_recording.template addToWrite<int>(sph_body, int_var);
        }
    }

    if (config.contains("real_type"))
    {
        StdVec<std::string> real_variables = config.at("real_type").get<StdVec<std::string>>();
        for (const auto &real_var : real_variables)
        {
            state_recording.template addToWrite<Real>(sph_body, real_var);
        }
    }

    if (config.contains("vector_type"))
    {
        StdVec<std::string> vector_variables = config.at("vector_type").get<StdVec<std::string>>();
        for (const auto &vector_var : vector_variables)
        {
            state_recording.template addToWrite<Vecd>(sph_body, vector_var);
        }
    }
}
//=================================================================================================//
MainBodyStatesRecording &RecordingBuilder::buildBodyStatesRecording(
    SPHSystem &sph_system, MainMethods &main_methods, EntityManager &config_manager, const json &config)
{
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &state_recorder = getBodyStatesRecording(sph_system, main_methods);

    if (config.contains("extra_state_recording"))
    {
        for (auto &body : config.at("extra_state_recording"))
        {
            std::string body_name = body.at("name").get<std::string>();
            auto &real_body = sph_system.getBodyByName<RealBody>(body_name);
            for (auto &var : body.at("variables"))
            {
                addVariableToStateRecorder(state_recorder, real_body, var);
            }
        }
    }

    for (auto &body : state_recorder.getBodiesForRecording())
    {
        auto &base_particles = body->getBaseParticles();
        auto &variables_to_write = base_particles.VariablesToWrite();
        // For now, set scaling reference for variables to write, if any, according to their unit type.
        // Variables without registered scaling references will not be scaled,
        // as they are considered as temporary variables for debug purposes only.
        constexpr int type_index_Real = DataTypeIndex<Real>::value;
        for (DiscreteVariable<Real> *variable : std::get<type_index_Real>(variables_to_write))
        {
            variable->setScalingRef(scaling_config.getScalingRef(variable->Name(), false));
            if (scaling_config.hasScalingRef(variable->Name()))
                state_recorder.setVariableScalingReference(body->Name(), variable->Name(), variable->getScalingRef());
        }

        constexpr int type_index_Vecd = DataTypeIndex<Vecd>::value;
        for (DiscreteVariable<Vecd> *variable : std::get<type_index_Vecd>(variables_to_write))
        {
            variable->setScalingRef(scaling_config.getScalingRef(variable->Name(), false));
            if (scaling_config.hasScalingRef(variable->Name()))
                state_recorder.setVariableScalingReference(body->Name(), variable->Name(), variable->getScalingRef());
        }

        constexpr int type_index_Matd = DataTypeIndex<Matd>::value;
        for (DiscreteVariable<Matd> *variable : std::get<type_index_Matd>(variables_to_write))
        {
            variable->setScalingRef(scaling_config.getScalingRef(variable->Name(), false));
            if (scaling_config.hasScalingRef(variable->Name()))
                state_recorder.setVariableScalingReference(body->Name(), variable->Name(), variable->getScalingRef());
        }
    }

    return state_recorder;
}
//=================================================================================================//
MainBodyStatesRecording &RecordingBuilder::getBodyStatesRecording(
    SPHSystem &sph_system, MainMethods &main_methods)
{
    auto *body_states_recording = sph_system.getBodyStatesRecording(main_methods);
    return *dynamic_cast<MainBodyStatesRecording *>(body_states_recording);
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

    auto &observer_io = addObserveRecorder(sph_system, config_manager, main_methods);

    auto &time_stepper = sim.getSPHSolver().getTimeStepper();
    auto &initialization_pipeline = sim.getInitializationPipeline();
    initialization_pipeline.insert_hook(
        InitializationHookPoint::InitialObservation, [&]()
        {
                lagrangian_config_dynamics.exec();
                elerian_config_dynamics.exec();
                observer_io.writeToFile(time_stepper.getIterationStep()); });

    auto &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::Observation, [&]()
        {
                elerian_config_dynamics.exec();
                observer_io.writeToFile(time_stepper.getIterationStep()); });
}
//=================================================================================================//
template <class LocalReduceMethodType, typename... Args>
static auto &addReducedQuantityRecorder(
    MainMethods &main_methods, Real physical_scaling_ref,
    const std::string &recording_name, Args &&...args)
{
    auto &recorder = main_methods.template addIODynamics<
        ReducedQuantityRecording, LocalReduceMethodType>(
        std::forward<Args>(args)...);
    recorder.setPhysicalScalingRef(physical_scaling_ref);
    if (!recording_name.empty())
        recorder.setQuantityName(recording_name);
    return recorder;
}
//=================================================================================================//
void RecordingBuilder::buildReducedQuantityRecordingIfPresent(
    SPHSimulation &sim, MainMethods &main_methods, const json &config)
{
    const bool has_energy_recordings =
        config.contains("energy_recording") && !config.at("energy_recording").empty();
    const bool has_reduced_quantity_recordings =
        config.contains("reduced_quantity_recording") &&
        !config.at("reduced_quantity_recording").empty();
    if (!has_energy_recordings && !has_reduced_quantity_recordings)
    {
        return;
    }

    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &time_stepper = sim.getSPHSolver().getTimeStepper();

    auto &reduce_io = main_methods.addIODynamicsGroup(sph_system);
    auto get_mechanical_energy_gravity =
        [&](const json &entry, const std::string &name) -> Gravity &
    {
        if (config_manager.hasEntity<GravityConfig>("GravityConfig"))
            return config_manager.getEntity<GravityConfig>("GravityConfig").gravity_;

        Vecd gravity_vector = Vecd::Zero();
        if (entry.contains("gravity"))
            gravity_vector = scaling_config.jsonToVecd(entry.at("gravity"), "Acceleration");
        return *config_manager.emplaceEntity<Gravity>(name + "_Gravity", gravity_vector);
    };
    auto add_mechanical_energy = [&](
                                     const json &entry, const std::string &name,
                                     RealBody &body, bool use_recording_name)
    {
        auto &recorder = addReducedQuantityRecorder<TotalMechanicalEnergyCK>(
            main_methods, scaling_config.getScalingRef("Energy"),
            use_recording_name ? name : std::string{}, body,
            get_mechanical_energy_gravity(entry, name));
        reduce_io.add(&recorder);
    };

    if (has_energy_recordings)
    {
        for (const auto &entry : config.at("energy_recording"))
        {
            std::string name = entry.at("name").get<std::string>();
            std::string body_name = entry.at("body").get<std::string>();
            std::string quantity = entry.value("quantity", std::string("TotalMechanicalEnergy"));
            if (quantity != "TotalMechanicalEnergy")
                throw std::runtime_error(
                    "RecordingBuilder::buildReducedQuantityRecordingIfPresent: unsupported quantity: " + quantity);
            RealBody &body = sph_system.getBodyByName<RealBody>(body_name);
            add_mechanical_energy(entry, name, body, false);
        }
    }

    if (has_reduced_quantity_recordings)
    {
        for (const auto &entry : config.at("reduced_quantity_recording"))
        {
            std::string name = entry.at("name").get<std::string>();
            std::string body_name = entry.at("body").get<std::string>();
            std::string quantity = entry.at("quantity").get<std::string>();
            RealBody &body = sph_system.getBodyByName<RealBody>(body_name);

            if (quantity == "TotalKineticEnergy")
            {
                auto &recorder = addReducedQuantityRecorder<TotalKineticEnergyCK>(
                    main_methods, scaling_config.getScalingRef("Energy"), name, body);
                reduce_io.add(&recorder);
            }
            else if (quantity == "TotalMechanicalEnergy")
            {
                add_mechanical_energy(entry, name, body, true);
            }
            else if (
                quantity == "AverageReal" || quantity == "AverageVecd")
            {
                std::string variable = entry.at("variable").get<std::string>();
                Real variable_scaling_ref = scaling_config.getScalingRef(variable, false);
                auto add_average_recorder = [&](auto &identifier)
                {
                    using Identifier = std::decay_t<decltype(identifier)>;
                    if (quantity == "AverageReal")
                    {
                        auto &recorder =
                            addReducedQuantityRecorder<
                                QuantityAverage<Real, Identifier>>(
                                main_methods, variable_scaling_ref, name, identifier, variable);
                        reduce_io.add(&recorder);
                    }
                    else
                    {
                        auto &recorder =
                            addReducedQuantityRecorder<
                                QuantityAverage<Vecd, Identifier>>(
                                main_methods, variable_scaling_ref, name, identifier, variable);
                        reduce_io.add(&recorder);
                    }
                };

                const std::string target = entry.value("target", std::string("body"));
                if (target == "body")
                {
                    add_average_recorder(body);
                }
                else
                {
                    OrientedBox &oriented_box = config_manager.getEntity<OrientedBox>(
                        entry.at("oriented_box").get<std::string>());
                    if (target == "particle_region")
                    {
                        auto &body_part =
                            body.addBodyPart<OrientedBoxByParticle>(oriented_box);
                        add_average_recorder(body_part);
                    }
                    else if (target == "cell_region")
                    {
                        auto &body_part = body.addBodyPart<OrientedBoxByCell>(oriented_box);
                        add_average_recorder(body_part);
                    }
                    else
                    {
                        throw std::runtime_error(
                            "RecordingBuilder::buildReducedQuantityRecordingIfPresent: "
                            "unsupported target: " +
                            target);
                    }
                }
            }
            else if (quantity == "UpperFrontInAxisDirection")
            {
                const int axis = entry.value("axis", lastAxis);
                const Real position_scaling_ref = scaling_config.getScalingRef("Position");
                auto add_front_recorder = [&](auto &identifier)
                {
                    using Identifier = std::decay_t<decltype(identifier)>;
                    auto &recorder =
                        addReducedQuantityRecorder<
                            UpperFrontInAxisDirectionCK<Identifier>>(
                            main_methods, position_scaling_ref, name, identifier, name, axis);
                    reduce_io.add(&recorder);
                };

                const std::string target = entry.value("target", std::string("body"));
                if (target == "body")
                {
                    add_front_recorder(body);
                }
                else
                {
                    OrientedBox &oriented_box = config_manager.getEntity<OrientedBox>(
                        entry.at("oriented_box").get<std::string>());
                    if (target == "particle_region")
                    {
                        auto &body_part =
                            body.addBodyPart<OrientedBoxByParticle>(oriented_box);
                        add_front_recorder(body_part);
                    }
                    else if (target == "cell_region")
                    {
                        auto &body_part = body.addBodyPart<OrientedBoxByCell>(oriented_box);
                        add_front_recorder(body_part);
                    }
                    else
                    {
                        throw std::runtime_error(
                            "RecordingBuilder::buildReducedQuantityRecordingIfPresent: "
                            "unsupported target: " +
                            target);
                    }
                }
            }
            else
            {
                throw std::runtime_error(
                    "RecordingBuilder::buildReducedQuantityRecordingIfPresent: unsupported quantity: " + quantity);
            }
        }
    }

    auto &initialization_pipeline = sim.getInitializationPipeline();
    initialization_pipeline.insert_hook(
        InitializationHookPoint::InitialObservation, [&]()
        { reduce_io.writeToFile(time_stepper.getIterationStep()); });

    auto &simulation_pipeline = sim.getSimulationPipeline();
    simulation_pipeline.insert_hook(
        SimulationHookPoint::Observation, [&]()
        { reduce_io.writeToFile(time_stepper.getIterationStep()); });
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
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &proxy_dynamics = main_methods.addParticleDynamicsGroup();
    auto &proxy_recording = main_methods.addIODynamicsGroup(sph_system);

    for (auto &observer_config : observer_configs)
    {
        if (observer_config->type_ != "Proxy")
            continue;

        std::string relation_name = getObserverRelationName(*observer_config);
        std::string observed_body_name = observer_config->observed_body_;
        auto &observed_body = sph_system.getBodyByName<RealBody>(observed_body_name);
        auto &observer_relation = sph_system.getRelationByName<
            Contact<Relation<ObserverBody, RealBody>>>(relation_name);

        if (!config_manager.hasEntity<SimbodyConstraintConfig>(observed_body_name))
        {
            auto &sv_simbody_state = config_manager.getEntity<SingleVariable<SimbodyState>>(observed_body_name);
            proxy_dynamics.add(&main_methods.addInteractionDynamics<InterpolationPosition, SimbodyTransform>(
                observer_relation, SimbodyTransform(&sv_simbody_state)));
            continue;
        }

        if (observed_body.isMatterMaterial<ElasticSolid>())
        {
            proxy_dynamics.add(&main_methods.addInteractionDynamics<InterpolationPosition, DeformationTransform>(
                observer_relation, DeformationTransform(observed_body.getBaseParticles())));
            continue;
        }

        proxy_dynamics.add(&addProxyInterpolationWithVariableConfig(
            observer_config->observed_variable_, main_methods, observer_relation));

        proxy_recording.add(&main_methods.addBodyStateRecorder<BodyStatesRecordingToTriangleMeshVtpCK>(
            observed_body, config_manager.getEntity<TriangleMeshShape>(observed_body_name)));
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
