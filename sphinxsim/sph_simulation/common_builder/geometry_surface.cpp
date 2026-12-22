#include "geometry_surface.h"

#include "io_environment.h"

#include <algorithm>
#include <fstream>
#include <iostream>
#include <cmath>
#include <iomanip>
#include <numeric>
#include <queue>

namespace SPH
{
namespace
{
fs::path surfacePath(const std::string &name)
{
    return fs::path(IO::getEnvironment().OutputFolder()) / ("Shape" + name + ".vtp");
}

#ifdef SPHINXSYS_2D
void requireSeparated(const MultiPolygon &a, const MultiPolygon &b)
{
    using Line = bg::model::linestring<boost_point>;
    auto rings = [](const MultiPolygon &polygon)
    {
        std::vector<Line> lines;
        for (const auto &poly : polygon.getBoostMultiPoly())
        {
            lines.emplace_back(poly.outer().begin(), poly.outer().end());
            for (const auto &ring : poly.inners())
                lines.emplace_back(ring.begin(), ring.end());
        }
        return lines;
    };
    const auto al = rings(a), bl = rings(b);
    size_t work = 0;
    for (const auto &x : al)
        for (const auto &y : bl)
        {
            if (x.size() && y.size() > (2000000 - work) / x.size())
                throw std::runtime_error("Surface relation check exceeds its work budget");
            work += x.size() * y.size();
            if (bg::intersects(x, y))
                throw std::runtime_error("Intersecting or touching component boundaries are unsupported");
        }
}
#else
using Triangle = std::array<int, 3>;
struct Bounds
{
    Vec3d low = Vec3d::Constant(std::numeric_limits<Real>::max());
    Vec3d high = -low;
    void extend(const Vec3d &p)
    {
        low = low.cwiseMin(p);
        high = high.cwiseMax(p);
    }
    bool overlaps(const Bounds &b, Real tolerance) const
    {
        return (low.array() <= b.high.array() + tolerance).all() &&
               (b.low.array() <= high.array() + tolerance).all();
    }
};

// The SAT includes in-plane axes, so coplanar touching triangles are rejected too.
bool trianglesTouch(const std::array<Vec3d, 3> &a, const std::array<Vec3d, 3> &b, Real tolerance)
{
    std::array<Vec3d, 3> ae, be;
    for (int i = 0; i < 3; ++i)
    {
        ae[i] = a[(i + 1) % 3] - a[i];
        be[i] = b[(i + 1) % 3] - b[i];
    }
    Vec3d an = ae[0].cross(ae[1]), bn = be[0].cross(be[1]);
    auto separates = [&](const Vec3d &axis)
    {
        Real norm = axis.norm();
        if (norm <= std::numeric_limits<Real>::min())
            return false;
        Vec3d unit = axis / norm;
        Real amin = 0, amax = 0;
        Real bmin = (b[0] - a[0]).dot(unit), bmax = bmin;
        for (int i = 0; i < 3; ++i)
        {
            Real av = (a[i] - a[0]).dot(unit), bv = (b[i] - a[0]).dot(unit);
            amin = std::min(amin, av);
            amax = std::max(amax, av);
            bmin = std::min(bmin, bv);
            bmax = std::max(bmax, bv);
        }
        return amax < bmin - tolerance || bmax < amin - tolerance;
    };
    if (separates(an) || separates(bn))
        return false;
    for (const auto &e : ae)
    {
        if (separates(an.cross(e)))
            return false;
        for (const auto &f : be)
            if (separates(e.cross(f)))
                return false;
    }
    for (const auto &f : be)
        if (separates(bn.cross(f)))
            return false;
    return true;
}

// Median-split triangle bounds avoid an all-pairs intersection scan for STL input.
class SurfaceTree
{
    struct Node
    {
        Bounds bounds;
        size_t begin, end;
        int left = -1, right = -1;
    };
    const std::vector<Vec3d> &points_;
    const std::vector<Triangle> &faces_;
    std::vector<Bounds> bounds_;
    std::vector<size_t> order_;
    std::vector<Node> nodes_;
    int build(size_t begin, size_t end)
    {
        Node node;
        node.begin = begin;
        node.end = end;
        for (size_t i = begin; i < end; ++i)
        {
            node.bounds.extend(bounds_[order_[i]].low);
            node.bounds.extend(bounds_[order_[i]].high);
        }
        int index = static_cast<int>(nodes_.size());
        nodes_.push_back(node);
        if (end - begin > 8)
        {
            Eigen::Index axis;
            (node.bounds.high - node.bounds.low).maxCoeff(&axis);
            size_t middle = begin + (end - begin) / 2;
            std::nth_element(order_.begin() + begin, order_.begin() + middle, order_.begin() + end,
                             [&](size_t a, size_t b)
                             { return bounds_[a].low[axis] + bounds_[a].high[axis] < bounds_[b].low[axis] + bounds_[b].high[axis]; });
            int left = build(begin, middle), right = build(middle, end);
            nodes_[index].left = left;
            nodes_[index].right = right;
        }
        return index;
    }

  public:
    SurfaceTree(const std::vector<Vec3d> &points, const std::vector<Triangle> &faces)
        : points_(points), faces_(faces)
    {
        for (const auto &face : faces)
        {
            Bounds bounds;
            for (int v : face)
                bounds.extend(points[v]);
            bounds_.push_back(bounds);
        }
        order_.resize(faces.size());
        std::iota(order_.begin(), order_.end(), 0);
        if (!faces.empty())
            build(0, faces.size());
    }
    void requireSeparated(const SurfaceTree &other, Real tolerance) const
    {
        if (nodes_.empty() || other.nodes_.empty())
            return;
        size_t work = 0;
        std::vector<std::pair<int, int>> pending{{0, 0}};
        while (!pending.empty())
        {
            auto [ai, bi] = pending.back();
            pending.pop_back();
            if (++work > 2000000)
                throw std::runtime_error("Surface relation check exceeds its work budget");
            const auto &a = nodes_[ai];
            const auto &b = other.nodes_[bi];
            if (!a.bounds.overlaps(b.bounds, tolerance))
                continue;
            if (a.left >= 0)
            {
                pending.emplace_back(a.left, bi);
                pending.emplace_back(a.right, bi);
            }
            else if (b.left >= 0)
            {
                pending.emplace_back(ai, b.left);
                pending.emplace_back(ai, b.right);
            }
            else
            {
                for (size_t i = a.begin; i < a.end; ++i)
                    for (size_t j = b.begin; j < b.end; ++j)
                    {
                        if (++work > 2000000)
                            throw std::runtime_error("Surface relation check exceeds its work budget");
                        size_t af = order_[i], bf = other.order_[j];
                        if (!bounds_[af].overlaps(other.bounds_[bf], tolerance))
                            continue;
                        const auto &av = faces_[af];
                        const auto &bv = other.faces_[bf];
                        if (trianglesTouch({points_[av[0]], points_[av[1]], points_[av[2]]},
                                           {other.points_[bv[0]], other.points_[bv[1]], other.points_[bv[2]]}, tolerance))
                            throw std::runtime_error("Intersecting or touching component surfaces are unsupported; use disjoint or strictly contained shapes");
                    }
            }
        }
    }
};

std::vector<std::vector<size_t>> components(const std::vector<Vec3d> &points, const std::vector<Triangle> &faces)
{
    // STL commonly repeats vertices. Weld exact coordinates for topology checks only.
    std::map<std::array<Real, 3>, int> vertices;
    std::vector<int> ids;
    for (const auto &p : points)
    {
        if (!p.allFinite())
            throw std::runtime_error("Non-finite surface point");
        auto inserted = vertices.emplace(std::array<Real, 3>{p[0], p[1], p[2]}, static_cast<int>(vertices.size()));
        ids.push_back(inserted.first->second);
    }
    struct Edge
    {
        std::vector<size_t> faces;
        int orientation = 0;
    };
    std::map<std::pair<int, int>, Edge> edges;
    for (size_t i = 0; i < faces.size(); ++i)
    {
        const auto &face = faces[i];
        for (int v : face)
            if (v < 0 || static_cast<size_t>(v) >= points.size())
                throw std::runtime_error("Invalid surface index");
        if ((points[face[1]] - points[face[0]]).cross(points[face[2]] - points[face[0]]).norm() == 0)
            throw std::runtime_error("Degenerate surface triangle");
        for (int j = 0; j < 3; ++j)
        {
            int a = ids[face[j]], b = ids[face[(j + 1) % 3]];
            auto &edge = edges[std::minmax(a, b)];
            edge.faces.push_back(i);
            edge.orientation += a < b ? 1 : -1;
        }
    }
    std::vector<std::vector<size_t>> adjacency(faces.size());
    for (const auto &entry : edges)
    {
        const auto &edge = entry.second;
        if (edge.faces.size() != 2 || edge.orientation != 0)
            throw std::runtime_error("Surface must be closed, manifold and consistently oriented");
        adjacency[edge.faces[0]].push_back(edge.faces[1]);
        adjacency[edge.faces[1]].push_back(edge.faces[0]);
    }
    std::vector<std::vector<size_t>> result;
    std::vector<bool> visited(faces.size(), false);
    for (size_t i = 0; i < faces.size(); ++i)
    {
        if (visited[i])
            continue;
        result.push_back({});
        std::queue<size_t> pending;
        pending.push(i);
        visited[i] = true;
        while (!pending.empty())
        {
            size_t face = pending.front();
            pending.pop();
            result.back().push_back(face);
            for (size_t next : adjacency[face])
                if (!visited[next])
                {
                    visited[next] = true;
                    pending.push(next);
                }
        }
    }
    return result;
}

bool containsMesh(const std::vector<Vec3d> &points, const std::vector<Triangle> &faces, const Vec3d &point, size_t &work)
{
    // Oriented solid angle handles disconnected shells and inward cavity faces.
    double angle = 0;
    for (const auto &face : faces)
    {
        if (++work > 10000000)
            throw std::runtime_error("Surface containment check exceeds its work budget");
        Eigen::Vector3d a = (points[face[0]] - point).template cast<double>();
        Eigen::Vector3d b = (points[face[1]] - point).template cast<double>();
        Eigen::Vector3d c = (points[face[2]] - point).template cast<double>();
        angle += 2 * std::atan2(a.dot(b.cross(c)), a.norm() * b.norm() * c.norm() + a.dot(b) * c.norm() + b.dot(c) * a.norm() + c.dot(a) * b.norm());
    }
    double winding = angle / (4 * std::acos(-1.0));
    if (std::abs(winding) < 1e-4)
        return false;
    if (std::abs(winding - 1) < 1e-4)
        return true;
    throw std::runtime_error("Ambiguous surface containment or inconsistent shell orientation");
}
#endif
} // namespace

#ifndef SPHINXSYS_2D
GeometrySurfaceExporter::Surface GeometrySurfaceExporter::mesh(TriangleMeshShape &shape, const Transform &transform)
{
    Surface result;
    for (const auto &p : shape.getVertices())
        result.points.push_back(transform.shiftFrameStationToBase(Vec3d(p[0], p[1], p[2])));
    result.faces = shape.getFaces();
    if (result.faces.size() > 2000000 || result.points.size() > 6000000)
        throw std::runtime_error("Surface exceeds the mesh export budget");
    for (const auto &group : components(result.points, result.faces))
    {
        Real volume = 0;
        const Vec3d origin = result.points[result.faces[group.front()][0]];
        for (size_t i : group)
        {
            const auto &f = result.faces[i];
            volume += (result.points[f[0]] - origin).dot((result.points[f[1]] - origin).cross(result.points[f[2]] - origin));
        }
        if (!(volume > 0))
            throw std::runtime_error("Source surface must have outward oriented, nonzero-volume shells");
    }
    return result;
}

GeometrySurfaceExporter::Surface GeometrySurfaceExporter::combine(const Surface &left, const Surface &right, bool subtract)
{
    if (left.faces.size() + right.faces.size() > 2000000 ||
        left.points.size() + right.points.size() > 6000000)
        throw std::runtime_error("Composite exceeds the mesh export budget");
    auto lc = components(left.points, left.faces), rc = components(right.points, right.faces);
    Bounds bounds;
    for (const auto &p : left.points)
        bounds.extend(p);
    for (const auto &p : right.points)
        bounds.extend(p);
    Real tolerance = std::max(Real(1e-12), Real(64) * std::numeric_limits<Real>::epsilon() *
                                               std::max((bounds.high - bounds.low).norm(), std::max(bounds.low.norm(), bounds.high.norm())));
    SurfaceTree(left.points, left.faces).requireSeparated(SurfaceTree(right.points, right.faces), tolerance);
    Surface result;
    size_t work = 0;
    auto append = [&](const Surface &source, const std::vector<std::vector<size_t>> &groups, const Surface &other, bool from_right)
    {
        int offset = static_cast<int>(result.points.size());
        result.points.insert(result.points.end(), source.points.begin(), source.points.end());
        for (const auto &group : groups)
        {
            const auto &face = source.faces[group.front()];
            Vec3d probe = (source.points[face[0]] + source.points[face[1]] + source.points[face[2]]) / 3;
            bool inside = containsMesh(other.points, other.faces, probe, work);
            bool keep = from_right && subtract ? inside : !inside;
            if (!keep)
                continue;
            for (size_t i : group)
            {
                auto f = source.faces[i];
                for (int &v : f)
                    v += offset;
                if (from_right && subtract)
                    std::swap(f[1], f[2]);
                result.faces.push_back(f);
            }
        }
    };
    append(left, lc, right, false);
    append(right, rc, left, true);
    Surface compact;
    std::map<int, int> remap;
    for (auto face : result.faces)
    {
        for (int &index : face)
        {
            auto entry = remap.emplace(index, static_cast<int>(compact.points.size()));
            if (entry.second)
                compact.points.push_back(result.points[index]);
            index = entry.first->second;
        }
        compact.faces.push_back(face);
    }
    return compact;
}

void GeometrySurfaceExporter::write(const Surface &surface, const fs::path &path, Real scale)
{
    std::ofstream out(path);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out << std::setprecision(std::numeric_limits<Real>::max_digits10);
    out << "<?xml version=\"1.0\"?>\n<VTKFile type=\"PolyData\" version=\"1.0\" byte_order=\"LittleEndian\"><PolyData>\n"
        << "<Piece NumberOfPoints=\"" << surface.points.size() << "\" NumberOfPolys=\"" << surface.faces.size()
        << "\" NumberOfVerts=\"0\" NumberOfLines=\"0\" NumberOfStrips=\"0\"><Points>"
        << "<DataArray type=\"Float64\" NumberOfComponents=\"3\" format=\"ascii\">\n";
    for (const auto &p : surface.points)
        out << p[0] * scale << ' ' << p[1] * scale << ' ' << p[2] * scale << '\n';
    out << "</DataArray></Points><Polys><DataArray type=\"Int32\" Name=\"connectivity\" format=\"ascii\">\n";
    for (const auto &f : surface.faces)
        out << f[0] << ' ' << f[1] << ' ' << f[2] << '\n';
    out << "</DataArray><DataArray type=\"Int32\" Name=\"offsets\" format=\"ascii\">\n";
    for (size_t i = 1; i <= surface.faces.size(); ++i)
        out << i * 3 << '\n';
    out << "</DataArray></Polys></Piece></PolyData></VTKFile>\n";
    out.close();
}
#endif

void GeometrySurfaceExporter::add(Shape &shape, const json &config, const ScalingConfig &scaling, const SystemDomainConfig &domain)
{
    const std::string name = shape.Name(), type = config.at("type");
    const auto path = surfacePath(name);
    const auto temp = fs::path(path.string() + ".tmp");
    Real scale = scaling.getScalingRef("Length");
    if (type == "default")
    {
#ifdef SPHINXSYS_2D
        surfaces_[name] = MultiPolygon{};
#else
        surfaces_[name] = Surface{};
#endif
        representations_[name] = {{"representation", "implicit"}};
        return;
    }

    bool derived = type == "extrude_shape" || type == "complex_shape";
    if (derived)
        fs::remove(path); // A failed rebuild cannot leave a previous surface readable.
    try
    {
        if (type == "extrude_shape")
        {
            std::string original = config.at("original");
            if (representations_.at(original).at("representation") == "unsupported")
                throw std::runtime_error("Original surface is unavailable: " + original);
            Real thickness = config.at("thickness").is_number() ? scaling.jsonToReal(config.at("thickness"), "Length") * scale : 4 * domain.particle_spacing_ * scale;
            fs::copy_file(surfacePath(original), temp, fs::copy_options::overwrite_existing);
            fs::rename(temp, path);
            representations_[name] = {{"representation", "reference"}, {"original", original}, {"thickness", thickness}, {"message", "Original surface only; offset is applied during particle generation and relaxation"}};
            return;
        }
        if (type == "complex_shape")
        {
            std::string reference;
            for (const auto &child : config.at("sub_shapes"))
            {
                const auto &representation = representations_.at(child.get<std::string>()).at("representation");
                if (representation == "unsupported")
                    throw std::runtime_error("Composite depends on an unavailable surface: " + child.get<std::string>());
                if (representation == "reference")
                    reference = child.get<std::string>();
            }
            if (!reference.empty())
            {
                fs::copy_file(surfacePath(reference), temp, fs::copy_options::overwrite_existing);
                fs::rename(temp, path);
                representations_[name] = {{"representation", "reference"}, {"original", reference}, {"message", "Construction reference only; this composite depends on an offset not yet applied. Inspect generated particles for the actual geometry"}};
                return;
            }
#ifdef SPHINXSYS_2D
            MultiPolygon result;
            for (size_t i = 0; i < config.at("sub_shapes").size(); ++i)
            {
                const auto &operand = surfaces_.at(config.at("sub_shapes")[i].get<std::string>());
                requireSeparated(result, operand);
                result.addMultiPolygon(operand, GeometryBuilder::parseGeometricOp(config.at("operations")[i]));
            }
            surfaces_[name] = result;
            if (result.getBoostMultiPoly().empty())
            {
                representations_[name] = {{"representation", "actual"}, {"empty", true}};
                return;
            }
            // Reuse the native hole-aware triangulator and writer, without changing the solver Shape.
            MultiPolygonShape output(result, name);
            output.writeMultiPolygonShapeToVtp(scale, temp.string());
#else
            Surface result;
            for (size_t i = 0; i < config.at("sub_shapes").size(); ++i)
                result = combine(result, surfaces_.at(config.at("sub_shapes")[i].get<std::string>()), config.at("operations")[i] == "subtraction");
            surfaces_[name] = result;
            if (result.faces.empty())
            {
                representations_[name] = {{"representation", "actual"}, {"empty", true}};
                return;
            }
            write(result, temp, scale);
#endif
            fs::rename(temp, path);
        }
        else
        {
#ifdef SPHINXSYS_2D
            if (auto *box = dynamic_cast<GeometricShapeBox *>(&shape))
            {
                MultiPolygon polygon;
                polygon.addBox(box->getTransform(), box->HalfSize(), GeometricOps::add);
                surfaces_[name] = polygon;
            }
            else if (auto *polygon = dynamic_cast<MultiPolygonShape *>(&shape))
                surfaces_[name] = polygon->getMultiPolygon();
            else
                throw std::runtime_error("No polygon surface available");
#else
            if (auto *box = dynamic_cast<GeometricShapeBox *>(&shape))
            {
                TriangleMeshShapeBrick source(box->HalfSize(), 1, Vec3d::Zero());
                surfaces_[name] = mesh(source, box->getTransform());
            }
            else if (auto *cylinder = dynamic_cast<GeometricShapeCylinder *>(&shape))
            {
                TriangleMeshShapeCylinder source(Vec3d::UnitX(), cylinder->getRadius(), cylinder->getHalfLength(), 20, Vec3d::Zero());
                surfaces_[name] = mesh(source, cylinder->getTransform());
            }
            else if (auto *source = dynamic_cast<TriangleMeshShape *>(&shape))
                surfaces_[name] = mesh(*source);
            else
                throw std::runtime_error("No triangle surface available");
#endif
        }
        representations_[name] = {{"representation", "actual"}};
    }
    catch (const std::exception &error)
    {
        fs::remove(temp);
        if (derived)
            fs::remove(path);
        representations_[name] = {{"representation", "unsupported"}, {"message", error.what()}};
        std::cerr << "Surface preview for " << name << ": " << error.what() << std::endl;
    }
}

void GeometrySurfaceExporter::publish()
{
    auto path = fs::path(IO::getEnvironment().OutputFolder()) / "geometry-surfaces.json";
    auto temp = fs::path(path.string() + ".tmp");
    std::ofstream out(temp);
    out.exceptions(std::ios::failbit | std::ios::badbit);
    out << representations_.dump(2) << '\n';
    out.close();
    fs::rename(temp, path);
}
} // namespace SPH
