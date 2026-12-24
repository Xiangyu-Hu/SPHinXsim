#include "implicit_viscosity_builder.h"

#include "adaptation.h"
#include "base_body.h"
#include "base_kernel.h"
#include "base_particles.hpp"
#include "cell_linked_list.h" // particle_iterators.h needs its ConcurrentVec
#include "particle_iterators.h"
#include "simulation_scaling.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"
#include "viscosity.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <functional>
#include <iostream>
#include <limits>
#include <nlohmann/json.hpp>
#include <stdexcept>

namespace SPH
{
namespace
{
constexpr size_t max_iterations = 1000;
constexpr size_t report_interval = 5000; // solves

/** Linked cells for finding all points within one cell size of a position. */
class LinkedCells
{
  public:
    LinkedCells(const Vecd &lower, const Vecd &upper, Real cell_size, const Vecd *points, size_t n)
        : lower_(lower), cell_size_(cell_size), next_(n, none)
    {
        size_t total = 1;
        for (int d = 0; d != dim; ++d)
        {
            size_[d] = static_cast<long>(std::ceil((upper[d] - lower[d]) / cell_size)) + 1;
            total *= static_cast<size_t>(size_[d]);
        }
        head_.assign(total, none);
        for (size_t i = 0; i != n; ++i)
        {
            Cell c = cellOf(points[i]);
            if (!inside(c)) // e.g. wall particles far away from the fluid
                continue;
            size_t key = index(c);
            next_[i] = head_[key];
            head_[key] = static_cast<long>(i);
        }
    };

    template <class Function>
    void forEachCandidate(const Vecd &position, const Function &function) const
    {
        const Cell center = cellOf(position);
        int stencil = 1;
        for (int d = 0; d != dim; ++d)
            stencil *= 3;
        for (int s = 0; s != stencil; ++s)
        {
            Cell c = center;
            for (int d = 0, rest = s; d != dim; ++d, rest /= 3)
                c[d] += rest % 3 - 1;
            if (!inside(c))
                continue;
            for (long j = head_[index(c)]; j != none; j = next_[j])
                function(static_cast<size_t>(j));
        }
    };

  private:
    static constexpr int dim = Vecd::RowsAtCompileTime;
    static constexpr long none = -1;
    using Cell = std::array<long, dim>;
    Vecd lower_;
    Real cell_size_;
    Cell size_;
    StdVec<long> head_, next_;

    Cell cellOf(const Vecd &x) const
    {
        Cell c;
        for (int d = 0; d != dim; ++d)
            c[d] = static_cast<long>(std::floor((x[d] - lower_[d]) / cell_size_));
        return c;
    };
    bool inside(const Cell &c) const
    {
        for (int d = 0; d != dim; ++d)
            if (c[d] < 0 || c[d] >= size_[d])
                return false;
        return true;
    };
    size_t index(const Cell &c) const
    {
        size_t key = 0;
        for (int d = 0; d != dim; ++d)
            key = key * static_cast<size_t>(size_[d]) + static_cast<size_t>(c[d]);
        return key;
    };
};
} // namespace
//=================================================================================================//
SolverKernelGradient::SolverKernelGradient(SPHAdaptation &adaptation)
    : KernelTabulatedCK(*adaptation.getKernel(), adaptation.SmoothingLengthSpacingRatio()),
      h_(adaptation.ReferenceSmoothingLength()),
      factor_(Vecd::RowsAtCompileTime == 2 ? factor_dW_2D_ / std::pow(h_, 3)
                                           : factor_dW_3D_ / std::pow(h_, 4)) {}
//=================================================================================================//
ImplicitViscosity::ImplicitViscosity(
    RealBody &body, const StdVec<RealBody *> &wall_bodies, Real mu_ref,
    const VFTViscosityLaw &law, Real tolerance)
    : particles_(body.getBaseParticles()),
      dv_pos_(particles_.getVariableByName<Vecd>("Position")),
      dv_vel_(particles_.getVariableByName<Vecd>("Velocity")),
      dv_last_solution_(particles_.registerStateVariable<Vecd>("VelocityAfterViscosity")),
      dv_mass_(particles_.getVariableByName<Real>("Mass")),
      dv_Vol_(particles_.getVariableByName<Real>("VolumetricMeasure")),
      dv_temperature_(nullptr),
      dv_viscosity_(particles_.registerStateVariable<Real>("Viscosity", mu_ref)),
      kernel_gradient_(body.getSPHAdaptation()),
      cutoff_radius_(kernel_gradient_.CutOffRadius()),
      smoothing_length_sq_(std::pow(body.getSPHAdaptation().ReferenceSmoothingLength(), 2)),
      mu_ref_(mu_ref), law_(law), tolerance_(tolerance)
{
    if (mu_ref_ <= 0.0)
        throw std::runtime_error("implicit_viscosities: the reference viscosity must be positive.");
    if (tolerance_ <= 0.0 || tolerance_ >= 1.0)
        throw std::runtime_error("implicit_viscosities: solver_tolerance must be between 0 and 1.");

    particles_.addEvolvingVariable<Vecd>(dv_last_solution_); // keeps its order when particles are sorted
    particles_.addEvolvingVariable<Real>(dv_viscosity_);
    particles_.addVariableToWrite<Real>(dv_viscosity_);

    if (law_.enabled)
    {
        if (law_.T_ref <= law_.T0)
            throw std::runtime_error("implicit_viscosities: reference_temperature must exceed T0.");
        if (law_.max_ratio < 1.0)
            throw std::runtime_error("implicit_viscosities: max_viscosity_ratio must be >= 1.");
        dv_temperature_ = particles_.registerStateVariable<Real>("Temperature", law_.T_default);
        particles_.addEvolvingVariable<Real>(dv_temperature_);
        particles_.addVariableToWrite<Real>(dv_temperature_);
    }

    for (RealBody *wall : wall_bodies)
    {
        BaseParticles &wp = wall->getBaseParticles();
        wall_particles_.push_back(&wp);
        dv_wall_pos_.push_back(wp.getVariableByName<Vecd>("Position"));
        dv_wall_Vol_.push_back(wp.getVariableByName<Real>("VolumetricMeasure"));
    }
}
//=================================================================================================//
Real ImplicitViscosity::viscosityRatio(Real temperature) const
{
    if (!law_.enabled)
        return 1.0;
    if (temperature <= law_.T0)
        return law_.max_ratio;
    Real log10_ratio = law_.B / (temperature - law_.T0) - law_.B / (law_.T_ref - law_.T0);
    Real max_log = std::log10(law_.max_ratio);
    log10_ratio = std::min(std::max(log10_ratio, -max_log), max_log);
    return std::pow(Real(10), log10_ratio);
}
//=================================================================================================//
void ImplicitViscosity::initialize()
{
    const size_t n = particles_.TotalRealParticles();
    if (law_.enabled)
    {
        const Vecd *pos = dv_pos_->Data();
        Real *temperature = dv_temperature_->Data();
        for (size_t i = 0; i != n; ++i)
        {
            Real t = law_.T_default;
            for (const TemperatureBox &box : law_.boxes) // later boxes override earlier ones
            {
                bool inside = true;
                for (int d = 0; d != Vecd::RowsAtCompileTime; ++d)
                    inside = inside && pos[i][d] >= box.lower_bound[d] && pos[i][d] <= box.upper_bound[d];
                if (inside)
                    t = box.temperature;
            }
            temperature[i] = t;
        }
    }
    updateViscosity();
    std::copy_n(dv_vel_->Data(), n, dv_last_solution_->Data());

    const Real *mu = dv_viscosity_->Data();
    Real mu_min = std::numeric_limits<Real>::max(), mu_max = 0.0;
    for (size_t i = 0; i != n; ++i)
    {
        mu_min = std::min(mu_min, mu[i]);
        mu_max = std::max(mu_max, mu[i]);
    }
    std::cout << "\n------------------------------------------------------------\n"
              << "ImplicitViscosity: body '" << particles_.getBodyName() << "'  mu_ref = " << mu_ref_
              << "  mu range = [" << mu_min << ", " << mu_max << "]"
              << (law_.enabled ? "  (VFT temperature dependence)" : "  (constant)")
              << "\n------------------------------------------------------------" << std::endl;
}
//=================================================================================================//
void ImplicitViscosity::updateViscosity()
{
    const size_t n = particles_.TotalRealParticles();
    Real *mu = dv_viscosity_->Data();
    if (!law_.enabled)
    {
        for (size_t i = 0; i != n; ++i)
            mu[i] = mu_ref_;
        return;
    }
    const Real *temperature = dv_temperature_->Data();
    for (size_t i = 0; i != n; ++i)
        mu[i] = mu_ref_ * viscosityRatio(temperature[i]);
}
//=================================================================================================//
void ImplicitViscosity::buildMatrix()
{
    const size_t n = particles_.TotalRealParticles();
    const Vecd *pos = dv_pos_->Data();
    const Real *Vol = dv_Vol_->Data();
    const Real *mu = dv_viscosity_->Data();

    Vecd lower = Vecd::Constant(std::numeric_limits<Real>::max());
    Vecd upper = Vecd::Constant(std::numeric_limits<Real>::lowest());
    for (size_t i = 0; i != n; ++i)
    {
        lower = lower.cwiseMin(pos[i]);
        upper = upper.cwiseMax(pos[i]);
    }
    lower -= Vecd::Constant(cutoff_radius_); // wall neighbours lie at most this far outside
    upper += Vecd::Constant(cutoff_radius_);

    const Real cutoff_sq = cutoff_radius_ * cutoff_radius_;
    auto is_neighbor = [&](Real r2)
    { return r2 < cutoff_sq && r2 > TinyReal; };
    auto pair_weight = [&](Real r2) // -|r| dW / (r^2 + 0.01 h^2) >= 0
    {
        Real r = std::sqrt(r2);
        return std::max(-r * kernel_gradient_(r) / (r2 + Real(0.01) * smoothing_length_sq_), Real(0));
    };

    const LinkedCells cells(lower, upper, cutoff_radius_, pos, n);
    row_begin_.assign(n + 1, 0);
    particle_for(ParallelPolicy(), IndexRange(0, n), [&](size_t i)
                 {
        size_t count = 0;
        cells.forEachCandidate(pos[i], [&](size_t j)
                               { count += is_neighbor((pos[i] - pos[j]).squaredNorm()); });
        row_begin_[i + 1] = count; });
    for (size_t i = 0; i != n; ++i)
        row_begin_[i + 1] += row_begin_[i];

    column_.resize(row_begin_[n]);
    weight_.resize(row_begin_[n]);
    diagonal_.assign(n, 0.0);
    particle_for(ParallelPolicy(), IndexRange(0, n), [&](size_t i)
                 {
        size_t entry = row_begin_[i];
        cells.forEachCandidate(pos[i], [&](size_t j)
                               {
            Real r2 = (pos[i] - pos[j]).squaredNorm();
            if (!is_neighbor(r2))
                return;
            Real mu_ij = 2.0 * (mu[i] * mu[j]) / (mu[i] + mu[j]);
            Real w = 2.0 * mu_ij * pair_weight(r2) * (Vol[i] * Vol[j]); // symmetric in i and j
            column_[entry] = static_cast<UnsignedInt>(j);
            weight_[entry++] = w;
            diagonal_[i] += w; }); });

    for (size_t b = 0; b != wall_particles_.size(); ++b)
    {
        const Vecd *wall_pos = dv_wall_pos_[b]->Data();
        const Real *wall_Vol = dv_wall_Vol_[b]->Data();
        const LinkedCells wall_cells(lower, upper, cutoff_radius_, wall_pos, wall_particles_[b]->TotalRealParticles());
        particle_for(ParallelPolicy(), IndexRange(0, n), [&](size_t i)
                     { wall_cells.forEachCandidate(pos[i], [&](size_t k)
                                                   {
            Real r2 = (pos[i] - wall_pos[k]).squaredNorm();
            if (is_neighbor(r2))
                diagonal_[i] += 4.0 * mu[i] * pair_weight(r2) * Vol[i] * wall_Vol[k]; }); });
    }
}
//=================================================================================================//
size_t ImplicitViscosity::solve(Real dt)
{
    // Conjugate gradients for A x = m v*, with A = diag(m) + dt K and K the viscous coupling matrix.
    const size_t n = particles_.TotalRealParticles();
    const IndexRange all(0, n);
    const Real *mass = dv_mass_->Data();
    Vecd *vel = dv_vel_->Data();         // v* on entry, the solution on exit
    Vecd *x = dv_last_solution_->Data(); // the flow changes little per step: start from the previous solution
    residual_.resize(n);
    direction_.resize(n);
    product_.resize(n);

    auto sum = [&](const auto &term) // over all particles
    { return particle_reduce(ParallelPolicy(), all, Real(0), std::plus<Real>(), term); };
    auto diagonal = [&](size_t i)
    { return mass[i] + dt * diagonal_[i]; };
    auto apply = [&](const auto &u, size_t i) -> Vecd // row i of A u
    {
        Vecd coupled = Vecd::Zero();
        for (size_t entry = row_begin_[i]; entry != row_begin_[i + 1]; ++entry)
            coupled += weight_[entry] * u[column_[entry]];
        return diagonal(i) * u[i] - dt * coupled;
    };

    // The residual is a leftover force impulse. Compare it with the impulse of pressure and body
    // forces in this step, m (v* - v_last), so that tolerance_ is the relative error of the force balance.
    const Real impulse_sq = sum([&](size_t i)
                                { return (mass[i] * (vel[i] - x[i])).squaredNorm(); });
    const Real round_off_sq = sum([&](size_t i)
                                  { return (diagonal(i) * x[i]).squaredNorm(); }) *
                              std::pow(Real(10) * std::numeric_limits<Real>::epsilon(), 2);
    const Real target_sq = std::max(tolerance_ * tolerance_ * impulse_sq, round_off_sq);

    particle_for(ParallelPolicy(), all, [&](size_t i)
                 {
        residual_[i] = mass[i] * vel[i] - apply(x, i);
        direction_[i] = residual_[i] / diagonal(i); });
    Real residual_sq = sum([&](size_t i)
                           { return residual_[i].squaredNorm(); });
    Real rz = sum([&](size_t i)
                  { return residual_[i].squaredNorm() / diagonal(i); });

    size_t iterations = 0;
    while (residual_sq > target_sq && iterations != max_iterations)
    {
        particle_for(ParallelPolicy(), all, [&](size_t i)
                     { product_[i] = apply(direction_, i); });
        const Real alpha = rz / sum([&](size_t i)
                                    { return direction_[i].dot(product_[i]); });
        particle_for(ParallelPolicy(), all, [&](size_t i)
                     {
            x[i] += alpha * direction_[i];
            residual_[i] -= alpha * product_[i]; });
        residual_sq = sum([&](size_t i)
                          { return residual_[i].squaredNorm(); });
        const Real rz_new = sum([&](size_t i)
                                { return residual_[i].squaredNorm() / diagonal(i); });
        const Real beta = rz_new / rz;
        rz = rz_new;
        particle_for(ParallelPolicy(), all, [&](size_t i)
                     { direction_[i] = residual_[i] / diagonal(i) + beta * direction_[i]; });
        ++iterations;
    }
    not_converged_ += residual_sq > target_sq;

    particle_for(ParallelPolicy(), all, [&](size_t i)
                 { vel[i] = x[i]; });
    return iterations;
}
//=================================================================================================//
void ImplicitViscosity::report(size_t iterations)
{
    ++solve_count_;
    interval_iterations_ += iterations;
    interval_max_ = std::max(interval_max_, iterations);
    if (solve_count_ % report_interval != 0)
        return;
    std::cout << "ImplicitViscosity: body '" << particles_.getBodyName() << "'  solves = " << solve_count_
              << "  iterations per solve: mean " << interval_iterations_ / report_interval
              << ", max " << interval_max_;
    if (not_converged_ != 0)
        std::cout << "  WARNING: " << not_converged_ << " solves did not reach solver_tolerance";
    std::cout << std::endl;
    interval_iterations_ = interval_max_ = not_converged_ = 0;
}
//=================================================================================================//
void ImplicitViscosity::exec(Real dt)
{
    if (matrix_outdated_)
    {
        updateViscosity();
        buildMatrix();
        matrix_outdated_ = false;
    }
    report(solve(dt));
}
//=================================================================================================//
void ImplicitViscosityBuilder::buildImplicitViscositiesIfPresent(SPHSimulation &sim, const json &config)
{
    if (!config.contains("implicit_viscosities"))
        return;

    SPHSystem &sph_system = sim.getSPHSystem();
    EntityManager &config_manager = sim.getConfigManager();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    TimeStepper &time_stepper = sim.getSPHSolver().getTimeStepper();

    size_t count = 0;
    for (const auto &entry : config.at("implicit_viscosities"))
    {
        const std::string body_name = entry.at("body_name").get<std::string>();
        if (config_manager.hasEntity<Viscosity>(body_name + "Viscosity"))
            throw std::runtime_error(
                "implicit_viscosities: body '" + body_name +
                "' also has a material viscosity; remove it (the explicit viscous force would be added twice).");

        RealBody &body = sph_system.getBodyByName<RealBody>(body_name);
        Real density = body.getMatterMaterial().ReferenceDensity();

        Real mu_ref = 0.0;
        if (entry.contains("Reynolds_number"))
            mu_ref = density / scaling_config.jsonToReal(entry.at("Reynolds_number"), "Dimensionless");
        else
            mu_ref = scaling_config.jsonToReal(entry.at("viscosity"), "Viscosity");

        StdVec<RealBody *> walls;
        if (entry.contains("wall_bodies"))
            for (const auto &name : entry.at("wall_bodies"))
                walls.push_back(&sph_system.getBodyByName<RealBody>(name.get<std::string>()));

        VFTViscosityLaw law;
        if (entry.contains("temperature_dependence"))
        {
            const auto &td = entry.at("temperature_dependence");
            law.enabled = true;
            law.B = scaling_config.jsonToReal(td.at("B"), "Temperature");
            law.T0 = scaling_config.jsonToReal(td.at("T0"), "Temperature");
            law.T_ref = scaling_config.jsonToReal(td.at("reference_temperature"), "Temperature");
            if (td.contains("max_viscosity_ratio"))
                law.max_ratio = scaling_config.jsonToReal(td.at("max_viscosity_ratio"), "Dimensionless");
            const auto &field = td.at("initial_temperature");
            law.T_default = scaling_config.jsonToReal(field.at("default"), "Temperature");
            if (field.contains("boxes"))
                for (const auto &box : field.at("boxes"))
                    law.boxes.push_back({scaling_config.jsonToVecd(box.at("lower_bound"), "Length"),
                                         scaling_config.jsonToVecd(box.at("upper_bound"), "Length"),
                                         scaling_config.jsonToReal(box.at("temperature"), "Temperature")});
        }

        Real tolerance = entry.contains("solver_tolerance")
                             ? scaling_config.jsonToReal(entry.at("solver_tolerance"), "Dimensionless")
                             : 1.0e-4;

        ImplicitViscosity *viscosity = config_manager.emplaceEntity<ImplicitViscosity>(
            "ImplicitViscosity" + std::to_string(count++), body, walls, mu_ref, law, tolerance);

        sim.getInitializationPipeline().insert_hook(
            InitializationHookPoint::AfterInitialCondition, [viscosity]()
            { viscosity->initialize(); });
        // particles move only in the advection step: rebuild the matrix and mu(T) after it
        sim.getSimulationPipeline().insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [viscosity]()
            { viscosity->markConfigurationChanged(); });
        // between the acoustic half steps: velocity already holds pressure and prior forces
        sim.getSimulationPipeline().insert_hook(
            SimulationHookPoint::BoundaryCondition, [viscosity, &time_stepper]()
            { viscosity->exec(time_stepper.getGlobalTimeStepSize()); });
    }
}
//=================================================================================================//
} // namespace SPH
