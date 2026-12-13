#include "rl_runtime_bridge.h"

#include "base_body.hpp"
#include "base_particles.hpp"
#include "external_force.h"
#include "general_constraint_ck.hpp"
#include "general_reduce_ck.hpp"
#include "interpolation_dynamics.hpp"
#include "observer_particles.h"
#include "particle_method_container.h"
#include "predefined_bodies.h"
#include "recording_builder.h"
#include "simbody_system.h"
#include "sph_simulation.h"
#include "sph_solver.h"
#include "sph_system.hpp"
#include "update_body_relation.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <memory>
#include <nlohmann/json.hpp>
#include <stdexcept>

namespace SPH
{
//=================================================================================================//
struct RLProjectAccess
{
    static SPHSystem &sphSystem(SPHSimulation &sim) { return sim.getSPHSystem(); }
    static SPHSolver &sphSolver(SPHSimulation &sim) { return sim.getSPHSolver(); }
    static EntityManager &configManager(SPHSimulation &sim) { return sim.getConfigManager(); }
    static StagePipeline<SimulationHookPoint> &simulationPipeline(SPHSimulation &sim)
    {
        return sim.getSimulationPipeline();
    }
};
//=================================================================================================//
class KinematicControlledConstraintCK : public BaseLocalDynamics<RealBody>
{
  public:
    KinematicControlledConstraintCK(
        RealBody &body,
        const Vecd &initial_velocity,
        const Vecd &lower_offset_bound,
        const Vecd &upper_offset_bound,
        bool has_offset_bounds)
        : BaseLocalDynamics<RealBody>(body),
          dv_pos_(this->particles_->template getVariableByName<Vecd>("Position")),
          dv_pos0_(this->particles_->template registerStateVariableFrom<Vecd>(
              "InitialPosition", "Position")),
          dv_vel_(this->particles_->template registerStateVariable<Vecd>("Velocity")),
          dv_acc_(this->particles_->template registerStateVariable<Vecd>("Acceleration")),
          sv_displacement_(this->particles_->template addUniqueSingleVariable<Vecd>(
              body.Name() + "RLDisplacement", Vecd::Zero())),
          sv_velocity_(this->particles_->template addUniqueSingleVariable<Vecd>(
              body.Name() + "RLVelocity", initial_velocity)),
          sv_acceleration_(this->particles_->template addUniqueSingleVariable<Vecd>(
              body.Name() + "RLAcceleration", Vecd::Zero())),
          target_velocity_(initial_velocity),
          effective_velocity_(initial_velocity),
          displacement_(Vecd::Zero()),
          lower_offset_bound_(lower_offset_bound),
          upper_offset_bound_(upper_offset_bound),
          has_offset_bounds_(has_offset_bounds)
    {
        this->particles_->template addEvolvingVariable<Vecd>(dv_pos0_);
        this->particles_->template addEvolvingVariable<Vecd>("Velocity");
        this->particles_->template addEvolvingVariable<Vecd>("Acceleration");
    }

    virtual ~KinematicControlledConstraintCK() = default;

    void advanceToTime(Real current_scaled_time)
    {
        if (!time_initialized_)
        {
            last_scaled_time_ = current_scaled_time;
            time_initialized_ = true;
        }
        const Real dt = (std::max)(Real(0), current_scaled_time - last_scaled_time_);
        last_scaled_time_ = current_scaled_time;

        const Vecd prev_velocity = effective_velocity_;
        Vecd candidate = displacement_ + target_velocity_ * dt;
        Vecd eff_vel = target_velocity_;

        if (has_offset_bounds_)
        {
            for (int d = 0; d < Dimensions; ++d)
            {
                if (candidate[d] < lower_offset_bound_[d])
                {
                    candidate[d] = lower_offset_bound_[d];
                    if (eff_vel[d] < Real(0))
                        eff_vel[d] = Real(0);
                }
                else if (candidate[d] > upper_offset_bound_[d])
                {
                    candidate[d] = upper_offset_bound_[d];
                    if (eff_vel[d] > Real(0))
                        eff_vel[d] = Real(0);
                }
            }
        }

        const Vecd eff_acc = (dt > Eps) ? Vecd((eff_vel - prev_velocity) / dt) : Vecd::Zero();
        displacement_ = candidate;
        effective_velocity_ = eff_vel;

        sv_displacement_->setValue(displacement_);
        sv_velocity_->setValue(effective_velocity_);
        sv_acceleration_->setValue(eff_acc);
    }

    void setTargetVelocity(const Vecd &scaled_velocity) { target_velocity_ = scaled_velocity; }
    const Vecd &displacement() const { return displacement_; }
    const Vecd &effectiveVelocity() const { return effective_velocity_; }

    class UpdateKernel
    {
      public:
        template <class ExecutionPolicy, class EncloserType>
        UpdateKernel(const ExecutionPolicy &ex_policy, EncloserType &encloser)
            : pos_(encloser.dv_pos_->DelegatedData(ex_policy)),
              pos0_(encloser.dv_pos0_->DelegatedData(ex_policy)),
              vel_(encloser.dv_vel_->DelegatedData(ex_policy)),
              acc_(encloser.dv_acc_->DelegatedData(ex_policy)),
              disp_(encloser.sv_displacement_->DelegatedData(ex_policy)),
              eff_vel_(encloser.sv_velocity_->DelegatedData(ex_policy)),
              eff_acc_(encloser.sv_acceleration_->DelegatedData(ex_policy))
        {
        }

        void update(size_t index_i, Real = 0.0)
        {
            pos_[index_i] = pos0_[index_i] + (*disp_);
            vel_[index_i] = (*eff_vel_);
            acc_[index_i] = (*eff_acc_);
        }

      protected:
        Vecd *pos_, *pos0_, *vel_, *acc_;
        Vecd *disp_, *eff_vel_, *eff_acc_;
    };

  private:
    DiscreteVariable<Vecd> *dv_pos_, *dv_pos0_, *dv_vel_, *dv_acc_;
    SingleVariable<Vecd> *sv_displacement_, *sv_velocity_, *sv_acceleration_;
    Vecd target_velocity_;
    Vecd effective_velocity_;
    Vecd displacement_;
    Vecd lower_offset_bound_;
    Vecd upper_offset_bound_;
    bool has_offset_bounds_{false};
    bool time_initialized_{false};
    Real last_scaled_time_{0.0};
};
//=================================================================================================//
namespace
{
struct ObserverProbeHandle
{
    std::string observer_name;
    std::string variable_type; // "Real" or "Vecd"
    std::string variable_name;
    BaseDynamics<void> *relation_dynamics{nullptr};
    BaseDynamics<void> *interpolation_dynamics{nullptr};
    DiscreteVariable<Real> *dv_real{nullptr};
    DiscreteVariable<Vecd> *dv_vec{nullptr};
    Real scaling_ref{1.0};
    size_t num_points{0};
};

struct EnergyProbeHandle
{
    std::string entry_name;
    std::string body_name;
    BaseDynamics<Real> *reduce_dynamics{nullptr};
    Real energy_scaling_ref{1.0};
};

struct RLRuntimeRegistry
{
    std::map<std::string, KinematicControlledConstraintCK *> kinematic_actuators;
    std::vector<ObserverProbeHandle> observer_probes;
    std::vector<EnergyProbeHandle> energy_probes;
};

RLRuntimeRegistry &ensureRegistry(EntityManager &config_manager)
{
    if (!config_manager.hasEntity<RLRuntimeRegistry>("RLRuntimeRegistry"))
    {
        config_manager.emplaceEntity<RLRuntimeRegistry>("RLRuntimeRegistry");
    }
    return config_manager.getEntity<RLRuntimeRegistry>("RLRuntimeRegistry");
}

Vecd parseVecdFromJson(const ScalingConfig &scaling_config, const json &value, const std::string &quantity)
{
    return scaling_config.jsonToVecd(value, quantity);
}

std::vector<double> vecdToStdVector(const Vecd &vec, Real scale)
{
    std::vector<double> out(Dimensions, 0.0);
    for (int d = 0; d < Dimensions; ++d)
    {
        out[static_cast<size_t>(d)] = static_cast<double>(vec[d] * scale);
    }
    return out;
}
} // namespace
//=================================================================================================//
bool addExtraBodyConstraint(
    SPHSimulation &sim,
    MainMethods &main_methods,
    RealBody &real_body,
    const json &config)
{
    const std::string type = config.at("type").get<std::string>();
    if (type != "kinematic_controlled")
    {
        return false;
    }

    EntityManager &config_manager = RLProjectAccess::configManager(sim);
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    TimeStepper &time_stepper = RLProjectAccess::sphSolver(sim).getTimeStepper();
    auto &simulation_pipeline = RLProjectAccess::simulationPipeline(sim);

    Vecd initial_velocity = Vecd::Zero();
    if (config.contains("velocity") && !config.at("velocity").is_null())
    {
        initial_velocity = parseVecdFromJson(scaling_config, config.at("velocity"), "Velocity");
    }

    bool has_bounds = false;
    Vecd lower_bound = Vecd::Constant(-std::numeric_limits<Real>::infinity());
    Vecd upper_bound = Vecd::Constant(std::numeric_limits<Real>::infinity());
    if (config.contains("lower_offset_bound") && !config.at("lower_offset_bound").is_null())
    {
        lower_bound = parseVecdFromJson(scaling_config, config.at("lower_offset_bound"), "Length");
        has_bounds = true;
    }
    if (config.contains("upper_offset_bound") && !config.at("upper_offset_bound").is_null())
    {
        upper_bound = parseVecdFromJson(scaling_config, config.at("upper_offset_bound"), "Length");
        has_bounds = true;
    }

    auto &constraint_dyn = main_methods.template addStateDynamics<KinematicControlledConstraintCK>(
        real_body, initial_velocity, lower_bound, upper_bound, has_bounds);

    auto &registry = ensureRegistry(config_manager);
    registry.kinematic_actuators[real_body.Name()] = &constraint_dyn;

    simulation_pipeline.insert_hook(
        SimulationHookPoint::PositionConstraint,
        [&constraint_dyn, &time_stepper]()
        {
            constraint_dyn.advanceToTime(time_stepper.getPhysicalTime());
            constraint_dyn.exec();
        });

    return true;
}
//=================================================================================================//
void initializeRLRuntimeSensors(SPHSimulation &sim, const json &config)
{
    SPHSystem &sph_system = RLProjectAccess::sphSystem(sim);
    SPHSolver &sph_solver = RLProjectAccess::sphSolver(sim);
    EntityManager &config_manager = RLProjectAccess::configManager(sim);
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &main_methods = sph_solver.getMainMethodContainer();
    auto &registry = ensureRegistry(config_manager);

    if (config.contains("observers"))
    {
        for (const auto &ob : config.at("observers"))
        {
            const std::string obs_name = ob.at("name").get<std::string>();
            const std::string body_name = ob.at("observed_body").get<std::string>();
            const VariableConfig var_cfg = parseVariableConfig(ob.at("variable"));

            StdVec<Vecd> positions;
            if (ob.contains("positions"))
            {
                for (const auto &p : ob.at("positions"))
                {
                    positions.push_back(scaling_config.jsonToVecd(p, "Length"));
                }
            }
            if (positions.empty())
            {
                continue;
            }

            // Create a dedicated in-memory ObserverBody + ContactRelation so we never
            // double-register RelationDynamics on RecordingBuilder's file-IO relation.
            const std::string rl_obs_name = "__rl_probe_" + obs_name;
            ObserverBody &rl_observer_body = sph_system.addBody<ObserverBody>(rl_obs_name);
            rl_observer_body.generateParticles<ObserverParticles>(positions);
            RealBody &observed_body = sph_system.getBodyByName<RealBody>(body_name);
            auto &rl_observer_relation = sph_system.addContactRelation(
                rl_observer_body, observed_body);

            ObserverProbeHandle handle;
            handle.observer_name = obs_name;
            handle.variable_type = var_cfg.type_;
            handle.variable_name = var_cfg.name_;
            handle.relation_dynamics = &main_methods.addRelationDynamics(rl_observer_relation);
            handle.scaling_ref = scaling_config.getScalingRef(var_cfg.name_, false);
            handle.num_points = rl_observer_body.getBaseParticles().TotalRealParticles();

            if (var_cfg.type_ == "Real")
            {
                auto &interp = main_methods.template addInteractionDynamics<
                    Interpolation, Real>(rl_observer_relation, var_cfg.name_);
                handle.interpolation_dynamics = &interp;
                handle.dv_real = interp.dvInterpolatedQuantities();
            }
            else if (var_cfg.type_ == "Vecd")
            {
                auto &interp = main_methods.template addInteractionDynamics<
                    Interpolation, Vecd>(rl_observer_relation, var_cfg.name_);
                handle.interpolation_dynamics = &interp;
                handle.dv_vec = interp.dvInterpolatedQuantities();
            }
            registry.observer_probes.push_back(handle);
        }
    }

    if (config.contains("energy_recording"))
    {
        for (const auto &entry : config.at("energy_recording"))
        {
            const std::string name = entry.at("name").get<std::string>();
            const std::string body_name = entry.at("body").get<std::string>();
            const std::string quantity = entry.value("quantity", std::string("TotalMechanicalEnergy"));
            if (quantity != "TotalMechanicalEnergy")
            {
                continue;
            }
            RealBody &body = sph_system.getBodyByName<RealBody>(body_name);
            Gravity &gravity = config_manager.hasEntity<GravityConfig>("GravityConfig")
                                   ? config_manager.getEntity<GravityConfig>("GravityConfig").gravity_
                                   : config_manager.getEntity<Gravity>(name + "_Gravity");
            auto &reduce_dyn = main_methods.template addReduceDynamics<TotalMechanicalEnergyCK>(
                body, gravity);

            EnergyProbeHandle handle;
            handle.entry_name = name;
            handle.body_name = body_name;
            handle.reduce_dynamics = &reduce_dyn;
            handle.energy_scaling_ref = scaling_config.getScalingRef("Energy");
            registry.energy_probes.push_back(handle);
        }
    }
}
//=================================================================================================//
void setRuntimeControlAction(
    SPHSimulation &sim,
    const std::string &body_name,
    const std::vector<double> &values,
    const std::string &mode)
{
    EntityManager &config_manager = RLProjectAccess::configManager(sim);
    SPHSystem &sph_system = RLProjectAccess::sphSystem(sim);
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &registry = ensureRegistry(config_manager);

    if (mode == "velocity")
    {
        auto it = registry.kinematic_actuators.find(body_name);
        if (it == registry.kinematic_actuators.end())
        {
            throw std::runtime_error(
                "setRuntimeControlAction: body '" + body_name +
                "' has no kinematic_controlled constraint.");
        }
        if (static_cast<int>(values.size()) != Dimensions)
        {
            throw std::runtime_error(
                "setRuntimeControlAction(velocity): values dimension mismatch.");
        }
        const Real vel_scale = scaling_config.getScalingRef("Velocity");
        Vecd scaled_vel = Vecd::Zero();
        for (int d = 0; d < Dimensions; ++d)
        {
            const double v = values[static_cast<size_t>(d)];
            if (!std::isfinite(v))
            {
                throw std::runtime_error("setRuntimeControlAction: velocity must be finite.");
            }
            scaled_vel[d] = static_cast<Real>(v) / vel_scale;
        }
        it->second->setTargetVelocity(scaled_vel);
        return;
    }

    if (mode == "simbody_force")
    {
        if (values.size() < static_cast<size_t>(Dimensions))
        {
            throw std::runtime_error(
                "setRuntimeControlAction(simbody_force): expected force vector (+ optional torque).");
        }
        auto &simbody_system = sph_system.getSimbodySystem();
        const UnsignedInt body_idx = simbody_system.getBodyIndexByName(body_name);
        const Real mass_scale = scaling_config.getScalingRef("Mass");
        const Real length_scale = scaling_config.getScalingRef("Length");
        const Real time_scale = scaling_config.getScalingRef("Time");
        const Real force_scale = mass_scale * length_scale / (time_scale * time_scale);
        const Real torque_scale = force_scale * length_scale;

        Vec3d force = Vec3d::Zero();
        for (int d = 0; d < Dimensions; ++d)
        {
            const double f_val = values[static_cast<size_t>(d)];
            if (!std::isfinite(f_val))
            {
                throw std::runtime_error("setRuntimeControlAction: force must be finite.");
            }
            force[d] = static_cast<Real>(f_val) / force_scale;
        }
        Vec3d torque = Vec3d::Zero();
        if (values.size() >= static_cast<size_t>(Dimensions) + 1)
        {
            const double t_val = values[static_cast<size_t>(Dimensions)];
            if (!std::isfinite(t_val))
            {
                throw std::runtime_error("setRuntimeControlAction: torque must be finite.");
            }
            torque[2] = static_cast<Real>(t_val) / torque_scale;
        }
        simbody_system.updateForceOnBody(body_idx, TorqueAndForce(torque, force));
        return;
    }

    throw std::runtime_error("setRuntimeControlAction: unsupported control mode '" + mode + "'.");
}
//=================================================================================================//
std::map<std::string, std::vector<double>> getRuntimeObservationSnapshot(SPHSimulation &sim)
{
    SPHSystem &sph_system = RLProjectAccess::sphSystem(sim);
    SPHSolver &sph_solver = RLProjectAccess::sphSolver(sim);
    EntityManager &config_manager = RLProjectAccess::configManager(sim);
    auto &scaling_config = config_manager.getEntity<ScalingConfig>("ScalingConfig");
    auto &registry = ensureRegistry(config_manager);

    TimeStepper &time_stepper = sph_solver.getTimeStepper();
    const Real length_scale = scaling_config.getScalingRef("Length");
    const Real vel_scale = scaling_config.getScalingRef("Velocity");

    std::map<std::string, std::vector<double>> snapshot;
    snapshot["time"] = {static_cast<double>(time_stepper.getPhysicalTimeWithScalingRef())};
    snapshot["step"] = {static_cast<double>(time_stepper.getIterationStep())};

    bool all_finite = true;

    for (const auto &[body_name, actuator] : registry.kinematic_actuators)
    {
        snapshot["body:" + body_name + ":displacement"] =
            vecdToStdVector(actuator->displacement(), length_scale);
        snapshot["body:" + body_name + ":velocity"] =
            vecdToStdVector(actuator->effectiveVelocity(), vel_scale);
    }

    auto collectBodyBoundsAndSpeed = [&](const std::string &group_key)
    {
        if (!config_manager.hasEntity<SPHBodiesConfig>(group_key))
            return;
        for (const auto *body_cfg : config_manager.getEntity<SPHBodiesConfig>(group_key))
        {
            const std::string &bname = body_cfg->name_;
            RealBody &body = sph_system.getBodyByName<RealBody>(bname);
            BaseParticles &particles = body.getBaseParticles();
            const size_t n = particles.TotalRealParticles();
            auto *dv_pos = particles.getVariableByName<Vecd>("Position");
            auto *dv_vel = particles.getVariableByName<Vecd>("Velocity");
            dv_pos->prepareForOutput(MainExecutionPolicy{});
            dv_vel->prepareForOutput(MainExecutionPolicy{});
            Vecd *pos_data = dv_pos->Data();
            Vecd *vel_data = dv_vel->Data();

            Vecd bmin = Vecd::Constant(std::numeric_limits<Real>::infinity());
            Vecd bmax = Vecd::Constant(-std::numeric_limits<Real>::infinity());
            Real max_speed_sq = Real(0);

            for (size_t i = 0; i < n; ++i)
            {
                const Vecd &p = pos_data[i];
                const Vecd &v = vel_data[i];
                for (int d = 0; d < Dimensions; ++d)
                {
                    if (!std::isfinite(p[d]) || !std::isfinite(v[d]))
                    {
                        all_finite = false;
                    }
                    bmin[d] = (std::min)(bmin[d], p[d]);
                    bmax[d] = (std::max)(bmax[d], p[d]);
                }
                max_speed_sq = (std::max)(max_speed_sq, v.squaredNorm());
            }
            if (n > 0)
            {
                snapshot["body:" + bname + ":bounds_min"] = vecdToStdVector(bmin, length_scale);
                snapshot["body:" + bname + ":bounds_max"] = vecdToStdVector(bmax, length_scale);
                snapshot["body:" + bname + ":max_speed"] = {
                    static_cast<double>(std::sqrt(max_speed_sq) * vel_scale)};
            }
        }
    };
    collectBodyBoundsAndSpeed("FluidBodiesConfig");
    collectBodyBoundsAndSpeed("ContinuumBodiesConfig");

    for (auto &probe : registry.observer_probes)
    {
        probe.relation_dynamics->exec();
        probe.interpolation_dynamics->exec();
        std::vector<double> values;
        if (probe.variable_type == "Real" && probe.dv_real != nullptr)
        {
            probe.dv_real->prepareForOutput(MainExecutionPolicy{});
            Real *raw = probe.dv_real->Data();
            values.reserve(probe.num_points);
            for (size_t i = 0; i < probe.num_points; ++i)
            {
                const double val = static_cast<double>(raw[i] * probe.scaling_ref);
                if (!std::isfinite(val))
                    all_finite = false;
                values.push_back(val);
            }
        }
        else if (probe.variable_type == "Vecd" && probe.dv_vec != nullptr)
        {
            probe.dv_vec->prepareForOutput(MainExecutionPolicy{});
            Vecd *raw = probe.dv_vec->Data();
            values.reserve(probe.num_points * static_cast<size_t>(Dimensions));
            for (size_t i = 0; i < probe.num_points; ++i)
            {
                for (int d = 0; d < Dimensions; ++d)
                {
                    const double val = static_cast<double>(raw[i][d] * probe.scaling_ref);
                    if (!std::isfinite(val))
                        all_finite = false;
                    values.push_back(val);
                }
            }
        }
        snapshot["observer:" + probe.observer_name] = std::move(values);
    }

    for (auto &energy_probe : registry.energy_probes)
    {
        const double e_val = static_cast<double>(
            energy_probe.reduce_dynamics->exec() * energy_probe.energy_scaling_ref);
        if (!std::isfinite(e_val))
            all_finite = false;
        snapshot["energy:" + energy_probe.entry_name] = {e_val};
        snapshot["energy:" + energy_probe.body_name] = {e_val};
    }

    snapshot["finite"] = {all_finite ? 1.0 : 0.0};
    return snapshot;
}
//=================================================================================================//
} // namespace SPH
