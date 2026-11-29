#ifndef FLUID_INTERACTION_BUILDER_HPP
#define FLUID_INTERACTION_BUILDER_HPP

#include "fluid_dynamics_builder.hpp"

#include "acoustic_step_1st_half.hpp"
#include "acoustic_step_2nd_half.hpp"
#include "force_on_structure.hpp"
#include "kernel_correction_ck.hpp"
#include "riemann_solver_ck.hpp"
#include "weakly_compressible_fluid.hpp"

namespace SPH
{
//=================================================================================================//
using namespace fluid_dynamics;
//=================================================================================================//
template <template <typename...> class AcousticHalfStepType>
BaseDynamics<void> &FluidDynamicsBuilder::addAcousticHalfStep(
    SPHSimulation &sim, MainMethods &main_methods)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    auto &fluid_solver_config = config_manager.getEntity<FluidSolverConfig>("FluidSolverConfig");
    auto &fluid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("FluidBodiesConfig");
    auto &acoustic_half_step = main_methods.addParticleDynamicsGroup();

    for (const auto &fb : fluid_bodies_config)
    {
        std::string body_name = fb->name_;
        auto &fluid_body = sph_system.getBodyByName<FluidBody>(body_name);
        auto &inner_relation = sph_system.getRelationByName<Inner<Relation<FluidBody>>>(body_name);

        if (fluid_body.template isMatterMaterial<WeaklyCompressibleFluid>())
        {
            if (fluid_solver_config.kernel_correction_ == "none")
            {
                acoustic_half_step.add(
                    &addAcousticHalfStepForOneBody<
                        AcousticHalfStepType, WeaklyCompressibleFluid, NoKernelCorrectionCK>(
                        sim, inner_relation, main_methods));
            }
            else
            {
                acoustic_half_step.add(
                    &addAcousticHalfStepForOneBody<
                        AcousticHalfStepType, WeaklyCompressibleFluid, LinearCorrectionCK>(
                        sim, inner_relation, main_methods));
            }
        }
        else
        {
            if (fluid_solver_config.kernel_correction_ == "none")
            {
                acoustic_half_step.add(
                    &addAcousticHalfStepForOneBody<
                        AcousticHalfStepType, WeaklyCompressibleMixture, NoKernelCorrectionCK>(
                        sim, inner_relation, main_methods));
            }
            else
            {
                acoustic_half_step.add(
                    &addAcousticHalfStepForOneBody<
                        AcousticHalfStepType, WeaklyCompressibleMixture, LinearCorrectionCK>(
                        sim, inner_relation, main_methods));
            }
        }
    }
    return acoustic_half_step;
}
//=================================================================================================//
template <template <typename...> class AcousticHalfStepType, class MatterMaterialType,
          class KernelCorrectionType, class InnerRelationType>
BaseDynamics<void> &FluidDynamicsBuilder::addAcousticHalfStepForOneBody(
    SPHSimulation &sim, InnerRelationType &inner_relation, MainMethods &main_methods)
{
    auto &fluid_body = inner_relation.getDynamicsIdentifier();
    using RiemannSolverType = RiemannSolver<MatterMaterialType, MatterMaterialType, TruncatedLinear>;

    if constexpr (std::is_base_of_v<AcousticStep2ndHalfTag, AcousticHalfStepType<>>)
    {
        auto &complex_dynamics = main_methods.template addInteractionDynamicsOneLevel<
            AcousticHalfStepType, RiemannSolverType, KernelCorrectionType>(inner_relation);

        addInteractionWithFluidBodies<RiemannSolverType, KernelCorrectionType>(
            sim, complex_dynamics, fluid_body);
        addInteractionWithSolidBodies<Wall, RiemannSolverType, KernelCorrectionType>(
            sim, complex_dynamics, fluid_body);
        addPressureForceOnSolidBodiesIfPresent<RiemannSolverType, KernelCorrectionType>(
            sim, complex_dynamics, fluid_body);

        return complex_dynamics;
    }
    else
    {
        auto &complex_dynamics = main_methods.template addInteractionDynamicsOneLevel<
            AcousticHalfStepType, RiemannSolverType, KernelCorrectionType>(inner_relation);

        addInteractionWithFluidBodies<RiemannSolverType, KernelCorrectionType>(
            sim, complex_dynamics, fluid_body);
        addInteractionWithSolidBodies<Wall, RiemannSolverType, KernelCorrectionType>(
            sim, complex_dynamics, fluid_body);

        return complex_dynamics;
    }
}
//=================================================================================================//
template <typename... Parameters, class Acoustic2ndHalfStepType, class FluidIdentifier>
void FluidDynamicsBuilder::addPressureForceOnSolidBodiesIfPresent(
    SPHSimulation &sim, Acoustic2ndHalfStepType &acoustic_2nd_half_step,
    FluidIdentifier &fluid_identifier)
{
    auto &sph_system = sim.getSPHSystem();
    auto &config_manager = sim.getConfigManager();
    std::string fluid_body_name = fluid_identifier.Name();
    auto &solid_bodies_config = config_manager.getEntity<SPHBodiesConfig>("SolidBodiesConfig");
    for (const auto &sb_tgt : solid_bodies_config)
    {
        if (sb_tgt->has_dynamics_)
        {
            std::string relation_name = sb_tgt->name_ + fluid_body_name;
            auto &contact_relation = sph_system.getRelationByName<
                Contact<Relation<SolidBody, FluidBody>>>(relation_name);
            acoustic_2nd_half_step.template addGeneralPostInteraction<
                FSI::PressureForceFromFluid, WithUpdate, Parameters...>(contact_relation);
        }
    }
}
//=================================================================================================//
} // namespace SPH
#endif // FLUID_INTERACTION_BUILDER_HPP
