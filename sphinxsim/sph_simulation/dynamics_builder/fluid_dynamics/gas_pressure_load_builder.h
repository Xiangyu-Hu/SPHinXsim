/**
 * @file    gas_pressure_load_builder.h
 * @brief   Uniform gas-pressure traction on the free surface of a fluid body
 *          that faces a gas cavity connected to an inlet port.
 * @details Implements the free-surface condition n.sigma.n = -p_gas(t),
 *          t.sigma.n = 0 (gas pressure assumed spatially uniform inside the
 *          blown cavity, zero elsewhere). The gas is not modelled with particles.
 *
 *          Each advection step:
 *          1. the domain is rasterised on a fine grid; cells covered by any
 *             particle of the loaded body or of the contact (wall) bodies are
 *             "occupied", the rest are "void";
 *          2. the blown cavity is the set of void cells flood-filled from the
 *             port positions (gas only reaches where it is connected to the inlet,
 *             so the vented side of the glass stays at zero pressure);
 *          3. every face between a cavity cell and an occupied cell carries the
 *             force p_gas(t) * face_length * n (n pointing from gas into matter),
 *             assigned to the nearest particle; only loaded-body particles keep it.
 *          The resulting force is added to "ForcePrior" incrementally
 *          (same current/previous scheme as ForcePriorCK), and written to
 *          "GasPressureForce" for output.
 *          For a closed cavity the forces sum to the exact p * (area vector),
 *          so the net load is consistent with the continuous traction.
 *          Host-memory implementation (CPU builds only). 2D only at present.
 */
#ifndef GAS_PRESSURE_LOAD_BUILDER_H
#define GAS_PRESSURE_LOAD_BUILDER_H

#include "base_simulation_builder.h"

#include <string>
#include <vector>

namespace SPH
{
class RealBody;
class BaseParticles;
template <typename DataType>
class DiscreteVariable;
template <typename DataType>
class SingleVariable;

class GasCavityPressureLoad
{
  public:
    GasCavityPressureLoad(RealBody &loaded_body, const StdVec<RealBody *> &contact_bodies,
                          const StdVec<Vecd> &ports, const StdVec<Real> &times,
                          const StdVec<Real> &pressures, Real cell_size_ratio,
                          Real cover_radius_ratio, SingleVariable<Real> &physical_time,
                          int report_interval);
    void exec();
    Real currentPressure() const;

  private:
    BaseParticles &particles_;
    StdVec<BaseParticles *> contact_particles_;
    DiscreteVariable<Vecd> *dv_pos_, *dv_force_prior_, *dv_gas_force_, *dv_previous_gas_force_;
    StdVec<DiscreteVariable<Vecd> *> dv_contact_pos_;
    StdVec<Vecd> ports_;
    StdVec<Real> times_, pressures_;
    Real spacing_, cell_size_, cover_radius_;
    SingleVariable<Real> &physical_time_;
    int report_interval_;
    size_t call_count_ = 0;
};

class GasPressureLoadBuilder
{
  public:
    static void buildGasPressureLoadsIfPresent(SPHSimulation &sim, const json &config);
};
} // namespace SPH
#endif // GAS_PRESSURE_LOAD_BUILDER_H
