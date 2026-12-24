#include "simulation_scaling.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <regex>

namespace SPH
{
//=================================================================================================//
bool ScalingConfig::is_number(const std::string &s) const
{
    return !s.empty() && std::all_of(s.begin(), s.end(), ::isdigit);
}
//=================================================================================================//
bool ScalingConfig::is_array_float(const json &arr) const
{
    if (!arr.is_array())
        return false;

    const int dim = static_cast<int>(Vecd::RowsAtCompileTime);
    if (static_cast<int>(arr.size()) != dim)
        return false;

    return std::all_of(arr.begin(), arr.end(), [](const json &value)
                       { return value.is_number_float(); });
}
//=================================================================================================//
Real ScalingConfig::resolve(const json &j, const std::string &path) const
{
    const json *current = resolveNode(j, path);

    if (current->is_number_float())
        return ABS(current->get<Real>());

    if (is_array_float(*current))
    {
        Vecd v = Vecd::Zero();
        for (int i = 0; i < Vecd::RowsAtCompileTime; ++i)
            v[i] = (*current)[i].get<Real>();
        return v.norm();
    }

    throw std::runtime_error(
        "Resolved value must be either a numeric scalar or a floating array with exactly " +
        std::to_string(Vecd::RowsAtCompileTime) + " entries");
}
//=================================================================================================//
const json *ScalingConfig::resolveNode(const json &j, const std::string &path) const
{
    const json *current = &j;

    size_t i = 0;
    while (i < path.size())
    {
        // extract next token (until '.' or end)
        size_t dot = path.find('.', i);
        std::string token = path.substr(i, dot - i);

        // CASE 1: array selector like name=value
        auto lb = token.find('[');
        auto rb = token.find(']');

        if (lb != std::string::npos && rb != std::string::npos)
        {
            std::string array_name = token.substr(0, lb);
            std::string condition = token.substr(lb + 1, rb - lb - 1);

            size_t eq = condition.find('=');
            if (eq == std::string::npos)
                throw std::runtime_error("Invalid selector: " + token);

            std::string key = condition.substr(0, eq);
            std::string value = condition.substr(eq + 1);

            // go into array
            auto it = current->find(array_name);
            if (it == current->end() || !it->is_array())
                throw std::runtime_error("Not an array: " + array_name);

            const json *found = find_in_array(*it, key, value);
            if (!found)
                throw std::runtime_error("No match in array: " + token);

            current = found;
        }

        // CASE 2: numeric index
        else if (current->is_array() && is_number(token))
        {
            size_t idx = std::stoul(token);
            if (idx >= current->size())
                throw std::runtime_error("Index out of range: " + token);

            current = &((*current)[idx]);
        }

        // CASE 3: normal object field
        else
        {
            if (!current->is_object())
                throw std::runtime_error("Not an object at: " + token);

            auto it = current->find(token);
            if (it == current->end())
                throw std::runtime_error("Missing key: " + token);

            current = &(*it);
        }

        if (dot == std::string::npos)
            break;
        i = dot + 1;
    }

    return current;
}
//=================================================================================================//
const json *ScalingConfig::find_in_array(
    const json &arr, const std::string &key, const std::string &value) const
{
    for (auto &el : arr)
    {
        if (!el.is_object())
            continue;

        auto it = el.find(key);
        if (it != el.end() && it->is_string() && it->get<std::string>() == value)
        {
            return &el;
        }
    }
    return nullptr;
}
//=================================================================================================//
UnitMetrics operator+(const UnitMetrics &a, const UnitMetrics &b)
{
    UnitMetrics r;
    for (int i = 0; i < 7; ++i)
        r[i] = a[i] + b[i];
    return r;
}
//=================================================================================================//
UnitMetrics operator-(const UnitMetrics &a, const UnitMetrics &b)
{
    UnitMetrics r;
    for (int i = 0; i < 7; ++i)
        r[i] = a[i] - b[i];
    return r;
}
//=================================================================================================//
bool operator==(const UnitMetrics &a, const UnitMetrics &b)
{
    for (int i = 0; i < 7; ++i)
        if (a[i] != b[i])
            return false;
    return true;
}
//=================================================================================================//
ScalingConfig::ScalingConfig(const json &config)
{
    bool user_scaling_provided = false;
    if (config.contains("characteristic_dimensions"))
    {
        if (config.at("characteristic_dimensions").size() < 2)
        {
            throw std::runtime_error(
                "ScalingConfig::ScalingConfig: At least two different characteristic dimensions must be provided.");
        }

        bool has_length_unit = false;
        for (const auto &cd : config.at("characteristic_dimensions"))
        {
            if (cd.at("name").get<std::string>() == "Length")
                has_length_unit = true;
            character_dims_.push_back(parseCharacteristicDimension(config, cd));
        }

        if (!has_length_unit)
        {
            throw std::runtime_error(
                "ScalingConfig::ScalingConfig: Length dimension must be provided.");
        }

        computeScaling();
        user_scaling_provided = true;
    }

    std::cout << "\n------------------------------------------------------------" << std::endl;
    if (user_scaling_provided)
    {
        std::cout << "Scaling derived from user-provided scaling configuration." << std::endl;
        std::cout << "Length: " << scaling_refs_[0] << ", Mass: " << scaling_refs_[1]
                  << ", Time: " << scaling_refs_[2] << ", Temperature: " << scaling_refs_[3] << std::endl;
        std::cout << "ElectricCurrent: " << scaling_refs_[4]
                  << ", AmountOfSubstance: " << scaling_refs_[5]
                  << ", LuminousIntensity: " << scaling_refs_[6] << std::endl;

        for (const auto &character_dim : character_dims_)
        {
            std::cout << "Characteristic Dimension hint: " << character_dim.hint_ << std::endl;
            std::cout << "Name: " << character_dim.name_ << ",  InputValue: " << character_dim.value_
                      << ", ScaledValue: " << character_dim.value_ / getScalingRef(character_dim.name_)
                      << std::endl;
        }
    }
    else
    {
        std::cout << "No user-provided scaling configuration found." << std::endl;
        std::cout << "Using default scaling (no scaling)." << std::endl;
    }
    std::cout << "------------------------------------------------------------" << std::endl;
}
//=================================================================================================//
bool ScalingConfig::isScalingEnabled() const
{
    return scaling_refs_.any();
}
//=================================================================================================//
std::optional<UnitMetrics> ScalingConfig::findUnitMetrics(const std::string &unit_name) const
{
    if (unit_name == "Dimensionless" || unit_name == "NormalDirection")
        return UnitMetrics{0, 0, 0, 0, 0, 0, 0};
    if (unit_name == "Length" || unit_name == "Position")
        return UnitMetrics{1, 0, 0, 0, 0, 0, 0};
#ifdef SPHINXSYS_2D
    if (unit_name == "Area")
        return UnitMetrics{1, 0, 0, 0, 0, 0, 0};
    if (unit_name == "VolumetricFlowRate")
        return UnitMetrics{2, 0, -1, 0, 0, 0, 0};
#else
    if (unit_name == "Area")
        return UnitMetrics{2, 0, 0, 0, 0, 0, 0};
    if (unit_name == "VolumetricFlowRate")
        return UnitMetrics{3, 0, -1, 0, 0, 0, 0};
#endif
    if (unit_name == "Mass")
        return UnitMetrics{0, 1, 0, 0, 0, 0, 0};
    if (unit_name == "Time")
        return UnitMetrics{0, 0, 1, 0, 0, 0, 0};
    if (unit_name == "Frequency")
        return UnitMetrics{0, 0, -1, 0, 0, 0, 0};
    if (unit_name == "Temperature")
        return UnitMetrics{0, 0, 0, 1, 0, 0, 0};
    if (unit_name == "ElectricCurrent")
        return UnitMetrics{0, 0, 0, 0, 1, 0, 0};
    if (unit_name == "AmountOfSubstance")
        return UnitMetrics{0, 0, 0, 0, 0, 1, 0};
    if (unit_name == "LuminousIntensity")
        return UnitMetrics{0, 0, 0, 0, 0, 0, 1};
    // for continuum mechanics
    if (unit_name == "Velocity" || unit_name == "Speed")
        return UnitMetrics{1, 0, -1, 0, 0, 0, 0};
    if (unit_name == "AngularVelocity")
        return UnitMetrics{0, 0, -1, 0, 0, 0, 0};
    if (unit_name == "Acceleration" || unit_name == "Gravity")
        return UnitMetrics{1, 0, -2, 0, 0, 0, 0};
    if (unit_name == "Density")
        return UnitMetrics{-3, 1, 0, 0, 0, 0, 0};
    if (unit_name == "Stress" || unit_name == "Pressure")
        return UnitMetrics{-1, 1, -2, 0, 0, 0, 0};
    if (unit_name == "Viscosity")
        return UnitMetrics{-1, 1, -1, 0, 0, 0, 0};
    if (unit_name == "Diffusivity")
        return UnitMetrics{2, 0, -1, 0, 0, 0, 0};
    if (unit_name == "ThermalConductivity")
        return UnitMetrics{1, 1, -3, -1, 0, 0, 0};
    if (unit_name == "VolumetricHeatCapacity")
        return UnitMetrics{-1, 1, -2, -1, 0, 0, 0};
    if (unit_name == "HeatTransferCoefficient")
        return UnitMetrics{0, 1, -3, -1, 0, 0, 0};
    if (unit_name == "Energy")
        return UnitMetrics{2, 1, -2, 0, 0, 0, 0};

    return std::nullopt;
}
//=================================================================================================//
UnitMetrics ScalingConfig::getUnitMetrics(std::string unit_name, bool is_required) const
{
    auto metrics = findUnitMetrics(unit_name);
    if (metrics)
        return *metrics;
    if (is_required)
    {
        throw std::runtime_error(
            "ScalingConfig::getUnitMetrics: not supported: '" + unit_name + "' found!");
    }
    return UnitMetrics{0, 0, 0, 0, 0, 0, 0};
}
//=================================================================================================//
bool ScalingConfig::hasScalingRef(const std::string &unit_name) const
{
    return findUnitMetrics(unit_name).has_value();
}
//=================================================================================================//
CharacteristicDimension ScalingConfig::parseCharacteristicDimension(
    const json &root_config, const json &config) const
{
    CharacteristicDimension character_dim;
    character_dim.value_ = config.at("value").get<Real>();
    if (character_dim.value_ < Eps)
    {
        throw std::runtime_error(
            "ScalingConfig::parseCharacteristicDimension: value of '" + character_dim.name_ +
            "' must be positive and sufficient.");
    }
    character_dim.name_ = config.at("name").get<std::string>();
    character_dim.unit_metrics_ = getUnitMetrics(character_dim.name_);
    if (!config.contains("hint"))
    {
        throw std::runtime_error(
            "ScalingConfig::parseCharacteristicDimension: hint is required for using '" +
            character_dim.name_ + "' for explicit intention.");
    }
    else
    {
        character_dim.hint_ = config.at("hint").get<std::string>();
        if (character_dim.hint_ == "externally_defined")
        {
            std::cout << "\n------------------------------------------------------------" << std::endl;
            std::cout << "Warning: hint for '" << character_dim.name_ << "' is externally defined. " << std::endl;
            std::cout << "Considering using a hint defined in the configuration file to avoid ambiguity." << std::endl;
            std::cout << "------------------------------------------------------------" << std::endl;

            return character_dim;
        }
        else
        {
            Real hint_value = resolve(root_config, character_dim.hint_);
            if (!isSameOrderOfMagnitude(character_dim.value_, hint_value))
            {
                throw std::runtime_error(
                    "ScalingConfig::parseCharacteristicDimension: value of '" + character_dim.name_ +
                    "' is not the same order of magnitude as its hint '" + character_dim.hint_ + "'.");
            }
        }
    }
    return character_dim;
}
//=================================================================================================//
void ScalingConfig::computeScaling()
{
    const int N = character_dims_.size();
    const int D = scaling_refs_.size(); // number of base dimensions

    Eigen::Matrix<Real, Eigen::Dynamic, Eigen::Dynamic> A(N, D);
    Eigen::Matrix<Real, Eigen::Dynamic, 1> y(N);

    for (int i = 0; i < N; ++i)
    {
        y(i) = std::log10(ABS(character_dims_[i].value_));

        for (int j = 0; j < D; ++j)
        {
            A(i, j) = character_dims_[i].unit_metrics_[j];
        }
    }

    // Solve least squares
    Eigen::Matrix<Real, Eigen::Dynamic, 1> scaling = A.colPivHouseholderQr().solve(y);

    for (int i = 0; i < D; ++i)
    {
        scaling_refs_[i] = std::pow(10.0, scaling(i));
    }
}
//=================================================================================================//
bool ScalingConfig::isSameOrderOfMagnitude(const Real a, const Real b) const
{
    if (a == 0 || b == 0)
        return a == b; // both must be zero to be considered the same order of magnitude

    Real log_a = std::log10(ABS(a));
    Real log_b = std::log10(ABS(b));
    return ABS(log_a - log_b) < 1.0; // within one order of magnitude
}
//=================================================================================================//
Real ScalingConfig::getScalingRef(const std::string &unit_name, bool is_required) const
{
    UnitMetrics unit_metrics = getUnitMetrics(unit_name, is_required);
    Real scaling_factor = 1.0;
    for (int i = 0; i < scaling_refs_.size(); ++i)
    {
        scaling_factor *= std::pow(scaling_refs_[i], unit_metrics[i]);
    }
    return scaling_factor;
}
//=================================================================================================//
Vecd ScalingConfig::jsonToVecd(const nlohmann::json &arr, const std::string &unit_name) const
{
    if (!is_array_float(arr))
    {
        throw std::runtime_error(
            "ScalingConfig::jsonToVecd: expected a numeric array with exactly " +
            std::to_string(Vecd::RowsAtCompileTime) + " entries.");
    }

    Vecd v = Vecd::Zero();
    Real scaling_ref = getScalingRef(unit_name);
    for (int i = 0; i < Vecd::RowsAtCompileTime; ++i)
        v[i] = arr[i].get<Real>() / scaling_ref;
    return v;
}
//=================================================================================================//
Vec2d ScalingConfig::jsonToVec2d(const nlohmann::json &arr, const std::string &unit_name) const
{
    if (static_cast<int>(arr.size()) != 2)
    {
        std::cout << "\n------------------------------------------------------------" << std::endl;
        std::cout << static_cast<int>(arr.size()) << std::endl;
        throw std::runtime_error(
            "ScalingConfig::jsonToVec2d: expected a numeric array with exactly 2 entries.");
    }

    Vec2d v = Vec2d::Zero();
    Real scaling_ref = getScalingRef(unit_name);
    for (int i = 0; i < 2; ++i)
        v[i] = arr[i].get<Real>() / scaling_ref;
    return v;
}
//=================================================================================================//
Real ScalingConfig::jsonToReal(const json &j, const std::string &unit_name) const
{
    Real value = j.get<Real>();
    Real scaling_ref = getScalingRef(unit_name);
    return value / scaling_ref;
}
//=================================================================================================//
Real ScalingConfig::jsonToAngel(const json &j) const
{
    if (j.is_number())
        return j.get<Real>() / getScalingRef("Dimensionless");

    if (!j.is_string())
        throw std::runtime_error(
            "ScalingConfig::jsonToAngel: expected a number or pi expression.");

    std::string text = j.get<std::string>();
    text.erase(std::remove_if(text.begin(), text.end(), [](unsigned char c)
                              { return std::isspace(c) != 0; }),
               text.end());

    std::transform(text.begin(), text.end(), text.begin(), [](unsigned char c)
                   { return static_cast<char>(std::tolower(c)); });
    size_t pi_position = text.find("π");
    if (pi_position != std::string::npos)
        text.replace(pi_position, 2, "pi");

    if (text.empty())
        throw std::runtime_error(
            "ScalingConfig::jsonToAngel: angle expression must not be empty.");

    static const std::regex pi_expression(
        R"(^([+-]?)(?:(\d+(?:\.\d*)?|\.\d+)\*?)?pi(?:/(\d+(?:\.\d*)?|\.\d+))?$)",
        std::regex::icase);
    std::smatch match;
    if (std::regex_match(text, match, pi_expression))
    {
        const Real pi = std::acos(Real(-1));
        Real sign = match[1].str() == "-" ? Real(-1) : Real(1);
        Real coefficient = match[2].matched ? std::stod(match[2].str()) : Real(1);
        Real divisor = match[3].matched ? std::stod(match[3].str()) : Real(1);
        if (divisor == Real(0))
            throw std::runtime_error(
                "ScalingConfig::jsonToAngel: divisor must not be zero.");
        return sign * coefficient * pi / divisor / getScalingRef("Dimensionless");
    }

    try
    {
        size_t consumed = 0;
        Real value = std::stod(text, &consumed);
        if (consumed != text.size() || !std::isfinite(value))
            throw std::runtime_error("invalid numeric angle");
        return value / getScalingRef("Dimensionless");
    }
    catch (const std::exception &)
    {
        throw std::runtime_error(
            "ScalingConfig::jsonToAngel: expected a finite number or pi expression.");
    }
}
//=================================================================================================//
#ifdef SPHINXSYS_2D
Transform ScalingConfig::jsonToTransform(const nlohmann::json &config) const
{
    Rotation rotation(jsonToAngel(config.at("rotation_angle")));
    Vec2d translation = jsonToVecd(config.at("translation"), "Length");
    return Transform(rotation, translation);
}
//=================================================================================================//
#else
Transform ScalingConfig::jsonToTransform(const nlohmann::json &config) const
{
    Rotation rotation(jsonToAngel(config.at("rotation_angle")),
                      jsonToVecd(config.at("rotation_axis"), "Dimensionless"));
    Vec3d translation = jsonToVecd(config.at("translation"), "Length");
    return Transform(rotation, translation);
}
#endif
//=================================================================================================//
} // namespace SPH
