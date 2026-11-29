#include "fluid_interaction_builder.hpp"

namespace SPH
{
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addAcousticStep1stHalf(
    SPHSimulation &sim, MainMethods &main_methods)
{
    return addAcousticHalfStep<fluid_dynamics::AcousticStep1stHalf>(sim, main_methods);
}
//=================================================================================================//
BaseDynamics<void> &FluidDynamicsBuilder::addAcousticStep2ndHalf(
    SPHSimulation &sim, MainMethods &main_methods)
{
    return addAcousticHalfStep<fluid_dynamics::AcousticStep2ndHalf>(sim, main_methods);
}
//=================================================================================================//
} // namespace SPH
