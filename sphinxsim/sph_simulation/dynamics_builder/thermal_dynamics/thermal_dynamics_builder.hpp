#ifndef THERMAL_DYNAMICS_BUILDER_HPP
#define THERMAL_DYNAMICS_BUILDER_HPP

#include "thermal_dynamics_builder.h"

#include "base_body.hpp"
#include "diffusion_dynamics_ck.hpp"
#include "kernel_correction_ck.hpp"
#include "material_builder.h"
#include "sph_simulation.h"

namespace SPH
{
//=================================================================================================//
template <class DiffusionDynamicsType, class DiffusionType, class ContactRelationType>
void ThermalDynamicsBuilder::buildThermalBoundaryCondition(
    const ThermalBoundaryConfig &boundary_config, DiffusionDynamicsType &diffusion_dynamics,
    DiffusionType &diffusion, ContactRelationType &contact_relation)
{
    if (boundary_config.boundary_type == "Dirichlet")
    {
        diffusion_dynamics.template addPostContactInteraction<
            InteractionOnly, Dirichlet<DiffusionType>, LinearCorrectionCK>(
            contact_relation, &diffusion);
        return;
    }

    if (boundary_config.boundary_type == "Neumann")
    {
        diffusion_dynamics.template addPostContactInteraction<
            InteractionOnly, Neumann<DiffusionType>, LinearCorrectionCK>(
            contact_relation, &diffusion);
        return;
    }

    if (boundary_config.boundary_type == "Robin")
    {
        auto &contact_diffusion =
            contact_relation.getContactBody().template getMaterialProperty<DiffusionType>();

        diffusion_dynamics.template addPostContactInteraction<
            InteractionOnly, Robin<DiffusionType, DiffusionType>, NoKernelCorrectionCK>(
            contact_relation, &diffusion, &contact_diffusion, boundary_config.heat_transfer_coefficient);
        return;
    }

    throw std::runtime_error(
        "Error: the boundary type is not supported in buildThermalBoundaryCondition.");
}
//=================================================================================================//
} // namespace SPH
#endif // THERMAL_DYNAMICS_BUILDER_HPP
