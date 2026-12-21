#ifndef RECORDING_BUILDER_HPP
#define RECORDING_BUILDER_HPP

#include "recording_builder.h"

#include "io_observation_ck.h"
#include "particle_method_container.h"
#include "sph_simulation.h"
#include "sph_solver.h"

namespace SPH
{
//=================================================================================================//
template <class ObserverRelationType>
BaseIO *RecordingBuilder::addObserveRecorderWithVariableConfig(
    const ScalingConfig &scaling_config, const VariableConfig &variable_config,
    MainMethods &main_methods, ObserverRelationType &observer_relation)
{
    if (variable_config.type_ == "Real")
    {
        auto &ob = main_methods.template addObserveRecorder<Real>(
            observer_relation, variable_config.name_);
        ob.getObservedVariable().setScalingRef(scaling_config.getScalingRef(variable_config.name_));
        return &ob;
    }

    if (variable_config.type_ == "Vecd")
    {
        auto &ob = main_methods.template addObserveRecorder<Vecd>(
            observer_relation, variable_config.name_);
        ob.getObservedVariable().setScalingRef(scaling_config.getScalingRef(variable_config.name_));
        return &ob;
    }

    throw std::runtime_error(
        "RecordingBuilder::addObserveRecorderWithVariableConfig: no supported variable type found!");
}
//=================================================================================================//
#ifdef SPHINXSYS_3D
template <class ObserverRelationType>
BaseDynamics<void> &RecordingBuilder::addProxyInterpolationWithVariableConfig(
    const VariableConfig &variable_config, MainMethods &main_methods,
    ObserverRelationType &observer_relation)
{
    if (variable_config.type_ == "Real")
    {
        auto &interp = main_methods.template addInteractionDynamics<
            Interpolation, Real>(observer_relation, variable_config.name_);
        interp.addInterpolatedQuantitiesToWrite();
        return interp;
    }

    if (variable_config.type_ == "Vecd")
    {
        auto &interp = main_methods.template addInteractionDynamics<
            Interpolation, Vecd>(observer_relation, variable_config.name_);
        interp.addInterpolatedQuantitiesToWrite();
        return interp;
    }

    throw std::runtime_error(
        "RecordingBuilder::addProxyInterpolationWithVariableConfig: no supported variable type found!");
}
#endif
//=================================================================================================//
} // namespace SPH
#endif // RECORDING_BUILDER_HPP
