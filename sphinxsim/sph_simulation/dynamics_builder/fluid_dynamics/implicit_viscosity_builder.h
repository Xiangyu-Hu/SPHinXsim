/**
 * @file    implicit_viscosity_builder.h
 * @brief   Implicit viscous step, optionally with temperature-dependent viscosity.
 * @details Solves (M + dt K) v = M v* with conjugate gradients, K being the operator
 *          of ViscousForceCK. The body must not have a material viscosity as well.
 */
#ifndef IMPLICIT_VISCOSITY_BUILDER_H
#define IMPLICIT_VISCOSITY_BUILDER_H

#include "base_simulation_builder.h"
#include "kernel_tabulated_ck.h"

#include <string>
#include <vector>

namespace SPH
{
class RealBody;
class BaseParticles;
class SPHAdaptation;
template <typename DataType>
class DiscreteVariable;

struct TemperatureBox
{
    Vecd lower_bound;
    Vecd upper_bound;
    Real temperature;
};

struct VFTViscosityLaw
{
    bool enabled = false;
    Real B = 0.0;
    Real T0 = 0.0;
    Real T_ref = 0.0;       // mu = mu_ref here
    Real max_ratio = 1.0e6; // limit of mu / mu_ref
    Real T_default = 0.0;
    StdVec<TemperatureBox> boxes;
};

/** dW/dr as in Neighbor<...>::SmoothingKernel. */
class SolverKernelGradient : public KernelTabulatedCK
{
  public:
    explicit SolverKernelGradient(SPHAdaptation &adaptation);
    Real CutOffRadius() const { return kernel_size_ * h_; };
    Real operator()(Real r) const { return factor_ * normalized_dW(r / h_); };

  private:
    Real h_, factor_;
};

class ImplicitViscosity
{
  public:
    ImplicitViscosity(RealBody &body, const StdVec<RealBody *> &wall_bodies,
                      Real mu_ref, const VFTViscosityLaw &law, Real tolerance);
    void initialize();
    void markConfigurationChanged() { matrix_outdated_ = true; };
    void exec(Real dt);

  private:
    BaseParticles &particles_;
    StdVec<BaseParticles *> wall_particles_;
    DiscreteVariable<Vecd> *dv_pos_, *dv_vel_;
    DiscreteVariable<Vecd> *dv_last_solution_; // initial guess
    DiscreteVariable<Real> *dv_mass_, *dv_Vol_, *dv_temperature_, *dv_viscosity_;
    StdVec<DiscreteVariable<Vecd> *> dv_wall_pos_;
    StdVec<DiscreteVariable<Real> *> dv_wall_Vol_;
    SolverKernelGradient kernel_gradient_;
    Real cutoff_radius_, smoothing_length_sq_;
    Real mu_ref_;
    VFTViscosityLaw law_;
    Real tolerance_;

    // matrix K in compressed row format
    bool matrix_outdated_ = true;
    StdVec<size_t> row_begin_;
    StdVec<UnsignedInt> column_;
    StdVec<Real> weight_;
    StdVec<Real> diagonal_;

    StdVec<Vecd> residual_, direction_, product_;
    size_t solve_count_ = 0, interval_iterations_ = 0, interval_max_ = 0, not_converged_ = 0;

    Real viscosityRatio(Real temperature) const;
    void updateViscosity();
    void buildMatrix();
    size_t solve(Real dt);
    void report(size_t iterations);
};

class ImplicitViscosityBuilder
{
  public:
    static void buildImplicitViscositiesIfPresent(SPHSimulation &sim, const json &config);
};
} // namespace SPH
#endif // IMPLICIT_VISCOSITY_BUILDER_H
