#include "gas_pressure_load_builder.h"

#include "base_body.h"
#include "base_particles.hpp"
#include "simulation_scaling.h"
#include "sph_simulation.h"
#include "sph_system.hpp"

#include <algorithm>
#include <cmath>
#include <deque>
#include <iostream>
#include <limits>
#include <nlohmann/json.hpp>
#include <stdexcept>

namespace SPH
{
//=================================================================================================//
GasCavityPressureLoad::GasCavityPressureLoad(
    RealBody &loaded_body, const StdVec<RealBody *> &contact_bodies,
    const StdVec<Vecd> &ports, const StdVec<Real> &times, const StdVec<Real> &pressures,
    Real cell_size_ratio, Real cover_radius_ratio, SingleVariable<Real> &physical_time,
    int report_interval)
    : particles_(loaded_body.getBaseParticles()),
      dv_pos_(particles_.getVariableByName<Vecd>("Position")),
      dv_force_prior_(particles_.registerStateVariable<Vecd>("ForcePrior")),
      dv_gas_force_(particles_.registerStateVariable<Vecd>("GasPressureForce")),
      dv_previous_gas_force_(particles_.registerStateVariable<Vecd>("PreviousGasPressureForce")),
      ports_(ports), times_(times), pressures_(pressures),
      spacing_(loaded_body.getSPHAdaptation().ReferenceSpacing()),
      cell_size_(cell_size_ratio * spacing_), cover_radius_(cover_radius_ratio * spacing_),
      physical_time_(physical_time), report_interval_(report_interval)
{
    if (Vecd::RowsAtCompileTime != 2)
        throw std::runtime_error("gas_pressure_loads: only 2D is implemented.");
    if (times_.empty() || times_.size() != pressures_.size())
        throw std::runtime_error("gas_pressure_loads: pressure_history must be non-empty [time, pressure] pairs.");
    for (size_t k = 1; k < times_.size(); ++k)
        if (times_[k] < times_[k - 1])
            throw std::runtime_error("gas_pressure_loads: pressure_history times must be non-decreasing.");
    if (ports_.empty())
        throw std::runtime_error("gas_pressure_loads: at least one port is required.");
    if (cover_radius_ <= 0.5 * cell_size_)
        throw std::runtime_error("gas_pressure_loads: cover_radius_ratio must exceed half the cell_size_ratio.");

    particles_.addEvolvingVariable<Vecd>(dv_force_prior_);
    particles_.addEvolvingVariable<Vecd>(dv_previous_gas_force_);
    particles_.addVariableToWrite<Vecd>(dv_gas_force_);

    for (RealBody *body : contact_bodies)
    {
        BaseParticles &contact = body->getBaseParticles();
        contact_particles_.push_back(&contact);
        dv_contact_pos_.push_back(contact.getVariableByName<Vecd>("Position"));
    }
}
//=================================================================================================//
Real GasCavityPressureLoad::currentPressure() const
{
    Real t = physical_time_.getValue();
    if (t <= times_.front())
        return pressures_.front();
    if (t >= times_.back())
        return pressures_.back();
    size_t k = 1;
    while (times_[k] < t)
        ++k;
    Real span = times_[k] - times_[k - 1];
    Real w = span > 0.0 ? (t - times_[k - 1]) / span : 1.0;
    return (1.0 - w) * pressures_[k - 1] + w * pressures_[k];
}
//=================================================================================================//
void GasCavityPressureLoad::exec()
{
    const Real p = currentPressure();
    const size_t n = particles_.TotalRealParticles();
    Vecd *pos = dv_pos_->Data();
    Vecd *gas_force = dv_gas_force_->Data();
    Vecd *previous = dv_previous_gas_force_->Data();
    Vecd *force_prior = dv_force_prior_->Data();

    for (size_t i = 0; i != n; ++i)
        gas_force[i] = Vecd::Zero();

    size_t cavity_cells = 0, loaded_faces = 0;
    bool port_found = false;
    Vecd total_force = Vecd::Zero();

    if (p != 0.0)
    {
        // ---------------------------------------------------------------
        // Gather all points (loaded body first, then contact bodies).
        // ---------------------------------------------------------------
        struct Point
        {
            Vecd x;
            long index; // >= 0: loaded-body particle index, -1: contact particle
        };
        StdVec<Point> points;
        points.reserve(n);
        for (size_t i = 0; i != n; ++i)
            points.push_back({pos[i], static_cast<long>(i)});
        for (size_t b = 0; b != contact_particles_.size(); ++b)
        {
            const Vecd *cpos = dv_contact_pos_[b]->Data();
            const size_t m = contact_particles_[b]->TotalRealParticles();
            for (size_t j = 0; j != m; ++j)
                points.push_back({cpos[j], -1});
        }

        Vecd lo = Vecd::Constant(std::numeric_limits<Real>::max());
        Vecd hi = Vecd::Constant(std::numeric_limits<Real>::lowest());
        for (const Point &pt : points)
        {
            lo = lo.cwiseMin(pt.x);
            hi = hi.cwiseMax(pt.x);
        }
        for (const Vecd &port : ports_)
        {
            lo = lo.cwiseMin(port);
            hi = hi.cwiseMax(port);
        }
        const Real pad = cover_radius_ + 2.0 * cell_size_;
        lo -= Vecd::Constant(pad);
        hi += Vecd::Constant(pad);

        const long nx = static_cast<long>(std::ceil((hi[0] - lo[0]) / cell_size_)) + 1;
        const long ny = static_cast<long>(std::ceil((hi[1] - lo[1]) / cell_size_)) + 1;
        auto cell_of = [&](const Vecd &x, long &ci, long &cj)
        {
            ci = static_cast<long>(std::floor((x[0] - lo[0]) / cell_size_));
            cj = static_cast<long>(std::floor((x[1] - lo[1]) / cell_size_));
        };
        auto inside = [&](long ci, long cj)
        { return ci >= 0 && cj >= 0 && ci < nx && cj < ny; };
        auto center_of = [&](long ci, long cj)
        {
            Vecd c = Vecd::Zero();
            c[0] = lo[0] + (Real(ci) + 0.5) * cell_size_;
            c[1] = lo[1] + (Real(cj) + 0.5) * cell_size_;
            return c;
        };

        // ---------------------------------------------------------------
        // 1. Occupancy: a cell is matter if any particle covers its centre.
        // ---------------------------------------------------------------
        StdVec<unsigned char> occupied(static_cast<size_t>(nx * ny), 0);
        const long r = static_cast<long>(std::ceil(cover_radius_ / cell_size_));
        const Real cover2 = cover_radius_ * cover_radius_;
        for (const Point &pt : points)
        {
            long ci, cj;
            cell_of(pt.x, ci, cj);
            for (long di = -r; di <= r; ++di)
                for (long dj = -r; dj <= r; ++dj)
                {
                    long a = ci + di, b = cj + dj;
                    if (inside(a, b) && (center_of(a, b) - pt.x).squaredNorm() <= cover2)
                        occupied[a * ny + b] = 1;
                }
        }

        // ---------------------------------------------------------------
        // 2. Flood fill the blown cavity from the ports (4-connectivity).
        // ---------------------------------------------------------------
        StdVec<unsigned char> cavity(static_cast<size_t>(nx * ny), 0);
        std::deque<long> queue;
        for (const Vecd &port : ports_)
        {
            long ci, cj;
            cell_of(port, ci, cj);
            // the port may sit just inside a covered rim: search a small ring for void
            bool seeded = false;
            for (long ring = 0; ring <= r + 2 && !seeded; ++ring)
                for (long di = -ring; di <= ring && !seeded; ++di)
                    for (long dj = -ring; dj <= ring && !seeded; ++dj)
                    {
                        long a = ci + di, b = cj + dj;
                        if (inside(a, b) && !occupied[a * ny + b])
                        {
                            if (!cavity[a * ny + b])
                            {
                                cavity[a * ny + b] = 1;
                                queue.push_back(a * ny + b);
                            }
                            seeded = true;
                        }
                    }
            port_found = port_found || seeded;
        }
        const long di4[4] = {1, -1, 0, 0};
        const long dj4[4] = {0, 0, 1, -1};
        while (!queue.empty())
        {
            long c = queue.front();
            queue.pop_front();
            ++cavity_cells;
            long ci = c / ny, cj = c % ny;
            for (int d = 0; d != 4; ++d)
            {
                long a = ci + di4[d], b = cj + dj4[d];
                if (inside(a, b) && !occupied[a * ny + b] && !cavity[a * ny + b])
                {
                    cavity[a * ny + b] = 1;
                    queue.push_back(a * ny + b);
                }
            }
        }

        // ---------------------------------------------------------------
        // 3. Buckets for nearest-particle search (bucket size 2 dp).
        // ---------------------------------------------------------------
        const Real bucket = 2.0 * spacing_;
        const long bx = static_cast<long>(std::ceil((hi[0] - lo[0]) / bucket)) + 1;
        const long by = static_cast<long>(std::ceil((hi[1] - lo[1]) / bucket)) + 1;
        StdVec<long> head(static_cast<size_t>(bx * by), -1), next(points.size(), -1);
        for (size_t k = 0; k != points.size(); ++k)
        {
            long a = static_cast<long>(std::floor((points[k].x[0] - lo[0]) / bucket));
            long b = static_cast<long>(std::floor((points[k].x[1] - lo[1]) / bucket));
            next[k] = head[a * by + b];
            head[a * by + b] = static_cast<long>(k);
        }
        auto nearest = [&](const Vecd &x) -> long
        {
            long a0 = static_cast<long>(std::floor((x[0] - lo[0]) / bucket));
            long b0 = static_cast<long>(std::floor((x[1] - lo[1]) / bucket));
            long best = -1;
            Real best_d2 = std::numeric_limits<Real>::max();
            for (long a = a0 - 1; a <= a0 + 1; ++a)
                for (long b = b0 - 1; b <= b0 + 1; ++b)
                {
                    if (a < 0 || b < 0 || a >= bx || b >= by)
                        continue;
                    for (long k = head[a * by + b]; k != -1; k = next[k])
                    {
                        Real d2 = (points[k].x - x).squaredNorm();
                        if (d2 < best_d2)
                        {
                            best_d2 = d2;
                            best = k;
                        }
                    }
                }
            return best;
        };

        // ---------------------------------------------------------------
        // 4. Face tractions: p * face_length * n, n from gas into matter.
        // ---------------------------------------------------------------
        for (long ci = 0; ci != nx; ++ci)
            for (long cj = 0; cj != ny; ++cj)
            {
                if (!cavity[ci * ny + cj])
                    continue;
                for (int d = 0; d != 4; ++d)
                {
                    long a = ci + di4[d], b = cj + dj4[d];
                    if (!inside(a, b) || !occupied[a * ny + b])
                        continue;
                    Vecd normal = Vecd::Zero();
                    normal[0] = Real(di4[d]);
                    normal[1] = Real(dj4[d]);
                    Vecd face_center = center_of(ci, cj) + 0.5 * cell_size_ * normal;
                    long k = nearest(face_center);
                    if (k >= 0 && points[k].index >= 0)
                    {
                        Vecd f = p * cell_size_ * normal;
                        gas_force[points[k].index] += f;
                        total_force += f;
                        ++loaded_faces;
                    }
                }
            }
    }

    // incremental update of the force prior (same scheme as ForcePriorCK)
    for (size_t i = 0; i != n; ++i)
    {
        force_prior[i] += gas_force[i] - previous[i];
        previous[i] = gas_force[i];
    }

    if (report_interval_ > 0 && call_count_ % static_cast<size_t>(report_interval_) == 0)
    {
        std::cout << "GasPressureLoad: t = " << physical_time_.getValue()
                  << "  p_gas = " << p
                  << "  cavity_area = " << Real(cavity_cells) * cell_size_ * cell_size_
                  << "  loaded_faces = " << loaded_faces
                  << "  F = (" << total_force[0] << ", " << total_force[1] << ")";
        if (p != 0.0 && !port_found)
            std::cout << "  WARNING: no void cell found near the ports";
        std::cout << "\n";
    }
    ++call_count_;
}
//=================================================================================================//
void GasPressureLoadBuilder::buildGasPressureLoadsIfPresent(SPHSimulation &sim, const json &config)
{
    if (!config.contains("gas_pressure_loads"))
        return;

    SPHSystem &sph_system = sim.getSPHSystem();
    EntityManager &config_manager = sim.getConfigManager();
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");

    size_t count = 0;
    for (const auto &load_config : config.at("gas_pressure_loads"))
    {
        RealBody &body = sph_system.getBodyByName<RealBody>(load_config.at("body_name").get<std::string>());

        StdVec<RealBody *> contacts;
        if (load_config.contains("contact_bodies"))
            for (const auto &name : load_config.at("contact_bodies"))
                contacts.push_back(&sph_system.getBodyByName<RealBody>(name.get<std::string>()));

        StdVec<Vecd> ports;
        for (const auto &port : load_config.at("ports"))
            ports.push_back(scaling_config.jsonToVecd(port, "Length"));

        StdVec<Real> times, pressures;
        for (const auto &row : load_config.at("pressure_history"))
        {
            times.push_back(scaling_config.jsonToReal(row.at(0), "Time"));
            pressures.push_back(scaling_config.jsonToReal(row.at(1), "Pressure"));
        }

        Real cell_size_ratio = load_config.value("cell_size_ratio", 0.5);
        Real cover_radius_ratio = load_config.value("cover_radius_ratio", 0.9);
        int report_interval = load_config.value("report_interval", 100);

        GasCavityPressureLoad *load = config_manager.emplaceEntity<GasCavityPressureLoad>(
            "GasPressureLoad" + std::to_string(count++), body, contacts, ports, times, pressures,
            cell_size_ratio, cover_radius_ratio, sph_system.svPhysicalTime(), report_interval);

        sim.getInitializationPipeline().insert_hook(
            InitializationHookPoint::AfterInitialCondition, [load]()
            { load->exec(); });
        sim.getSimulationPipeline().insert_hook(
            SimulationHookPoint::AfterLinearCorrectionMatrix, [load]()
            { load->exec(); });
    }
}
//=================================================================================================//
} // namespace SPH
