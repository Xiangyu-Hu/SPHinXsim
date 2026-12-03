#ifndef SPHINXSIM_GEOMETRY_SURFACE_H
#define SPHINXSIM_GEOMETRY_SURFACE_H

#include "geometry_builder.h"
#include <array>
#include <nlohmann/json.hpp>
#ifdef SPHINXSYS_2D
#include "multi_polygon_shape.h"
#else
#include "triangle_mesh_shape.h"
#endif

namespace SPH
{
// Local to one build: never reuse surfaces from a previous configuration.
class GeometrySurfaceExporter
{
  public:
    void add(Shape &shape, const json &config, const ScalingConfig &scaling,
             const SystemDomainConfig &domain);
    void publish();

  private:
#ifdef SPHINXSYS_2D
    std::map<std::string, MultiPolygon> surfaces_;
#else
    struct Surface
    {
        std::vector<Vec3d> points;
        std::vector<std::array<int, 3>> faces;
    };
    std::map<std::string, Surface> surfaces_;
    static Surface mesh(TriangleMeshShape &shape, const Transform &transform = Transform());
    static Surface combine(const Surface &left, const Surface &right, bool subtract);
    static void write(const Surface &surface, const fs::path &path, Real scale);
#endif
    json representations_ = json::object();
};
} // namespace SPH
#endif
