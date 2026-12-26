/**
 * @file    gas_pressure_load_builder.h
 * @brief   Uniform gas pressure on the free surface of a fluid body (2D, CPU only).
 * @details The gas cavity is flood-filled from the ports on a background grid. Each
 *          face between cavity and body adds p * length * normal to ForcePrior.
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
