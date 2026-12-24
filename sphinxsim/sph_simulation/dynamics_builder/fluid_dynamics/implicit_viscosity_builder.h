/**
 * @file    implicit_viscosity_builder.h
 * @brief   Implicit viscous step for very viscous fluid bodies, with an optional
 *          temperature-dependent viscosity mu(T) (Vogel-Fulcher-Tammann law).
 * @details Why: the standard viscous force (ViscousForceCK) is explicit and the
 *          fluid solver has no viscous time-step limit. The explicit step is stable
 *          only when nu * dt / h^2 is small; at low Reynolds number (e.g. Re = 0.1)
 *          with the acoustic time step this is violated by more than an order of
 *          magnitude and the run blows up within a few steps.
 *
 *          What: the same discrete viscous operator as ViscousForceCK (same
 *          lattice-normalised kernel gradient, no kernel-gradient correction matrix),
 *          but evaluated with the velocity at the end of the step (backward Euler).
 *          That gives one linear system for all particles of the body:
 *            m_i v_i + dt * [ sum_j w_ij (v_i - v_j) + sum_w w_iw v_i ] = m_i v_i*,
 *            w_ij = -2 |r_ij| mu_ij dW_ij V_i V_j / (r_ij^2 + 0.01 h^2) > 0,
 *            mu_ij = 2 mu_i mu_j / (mu_i + mu_j),
 *            w_iw = -4 |r_iw| mu_i dW_iw V_i V_w / (r_iw^2 + 0.01 h^2),
 *          where v* is the velocity after pressure and body forces, and w runs over
 *          static no-slip wall particles, as in ViscousForceCK<Contact<Wall>>.
 *          The matrix is symmetric and positive definite, so the system is solved by
 *          conjugate gradients with a diagonal preconditioner. The step is stable for
 *          any viscosity and any dt, and in slow steady flow it gives the same balance
 *          of forces as the explicit scheme.
 *
 *          Do not replace this by solving the pairs one after another (pairwise
 *          splitting). That is stable too, but momentum then travels only about one
 *          neighbour distance per step, which caps the viscosity that the flow feels at
 *          roughly 5 h^2 / dt, however large mu is.
 *
 *          mu(T): per-particle "Viscosity" = mu_ref * ratio(T), with
 *              log10 ratio = B / (T - T0) - B / (T_ref - T0)      (VFT),
 *          clamped to [1 / max_ratio, max_ratio] (T <= T0 gives max_ratio).
 *          mu_ref is the viscosity at T_ref (from Reynolds_number or viscosity),
 *          so the constant A of the VFT law cancels and is not needed.
 *          "Temperature" is a particle variable set once from the prescribed
 *          initial field (default value plus axis-aligned boxes). Nothing here
 *          changes it afterwards, but mu is recomputed from it every advection
 *          step, so a heat-transfer model that evolves "Temperature" later is
 *          picked up automatically.
 *
 *          The body must not also have a material "viscosity" (that would add
 *          the explicit viscous force on top). Host-memory implementation
 *          (CPU builds), multi-threaded. 2D and 3D.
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
    Real B = 0.0;          /**< VFT slope, temperature units */
    Real T0 = 0.0;         /**< VFT temperature */
    Real T_ref = 0.0;      /**< temperature at which mu = mu_ref */
    Real max_ratio = 1.0e6; /**< clamp of mu / mu_ref (and of mu_ref / mu) */
    Real T_default = 0.0;
    StdVec<TemperatureBox> boxes;
};

/** Kernel derivative dW/dr with the same tabulation and lattice-normalised factor that
 *  the solver's own neighbour loops use (Neighbor<...>::SmoothingKernel). */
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
    /** Set the prescribed initial temperature field and the viscosity. */
    void initialize();
    /** Particles moved: the matrix (and mu from T) must be rebuilt. */
    void markConfigurationChanged() { matrix_outdated_ = true; };
    /** One implicit viscous step of size dt (called between the acoustic half steps). */
    void exec(Real dt);

  private:
    BaseParticles &particles_;
    StdVec<BaseParticles *> wall_particles_;
    DiscreteVariable<Vecd> *dv_pos_, *dv_vel_;
    DiscreteVariable<Vecd> *dv_last_solution_; /**< velocity after the previous step, the starting guess */
    DiscreteVariable<Real> *dv_mass_, *dv_Vol_, *dv_temperature_, *dv_viscosity_;
    StdVec<DiscreteVariable<Vecd> *> dv_wall_pos_;
    StdVec<DiscreteVariable<Real> *> dv_wall_Vol_;
    SolverKernelGradient kernel_gradient_;
    Real cutoff_radius_, smoothing_length_sq_;
    Real mu_ref_;
    VFTViscosityLaw law_;
    Real tolerance_;

    /** Viscous coupling matrix, one row per particle (both triangles stored). */
    bool matrix_outdated_ = true;
    StdVec<size_t> row_begin_;
    StdVec<UnsignedInt> column_;
    StdVec<Real> weight_;   /**< w_ij */
    StdVec<Real> diagonal_; /**< sum_j w_ij + sum_w w_iw */

    StdVec<Vecd> residual_, direction_, product_; /**< conjugate gradient work arrays */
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
