"""Summarize the faces of a part for the copier: a SolidCraft `model.faces` result, or an STL file read with
trimesh (for backends without a kernel face list, issue #30). A real part converts to thousands of tiny planar
faces (a 10 k-triangle bracket gave 4 679, median area 0.04 mm²), so the raw list drowns the model. Planar
faces are grouped by normal and plane offset, cylinders by axis, radius and position; groups below a share of
the total area are folded into one line, since they are fillets, chamfers or facetted rounds.

Usage: `mini-extra cad-faces part.stl`, or `solidcraft-cli run faces.json --in reference.sc --results
--json-out faces_out.json` followed by `mini-extra cad-faces faces_out.json`.
"""

import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import trimesh
import typer

app = typer.Typer(add_completion=False)


def _rounded(vector, digits: int) -> tuple:
    return tuple(round(x, digits) + 0.0 for x in vector)  # + 0.0 turns -0.0 into 0.0


def _cylinder_key(cylinder: dict) -> tuple:
    """Faces of one cylinder report origins anywhere along the axis: key by the axis, the radius and the
    origin's component perpendicular to the axis."""
    axis, origin = cylinder["axis"], cylinder["origin"]
    along = sum(a * o for a, o in zip(axis, origin))
    return _rounded(axis, 2), round(cylinder["radius"], 2), _rounded((o - along * a for a, o in zip(axis, origin)), 1)


def summarize(faces: list[dict], min_fraction: float = 0.005) -> str:
    total = sum(face["area"] for face in faces)
    planes, centroids, cylinders, other = defaultdict(float), defaultdict(list), defaultdict(float), defaultdict(float)
    for face in faces:
        if face["surface_type"] == "plane":
            normal = _rounded(face["plane_normal"], 2)
            key = (normal, round(sum(n * c for n, c in zip(normal, face["centroid"])), 1))
            planes[key] += face["area"]
            centroids[key].append(face["centroid"])
        elif face["surface_type"] == "cylinder":
            cylinders[_cylinder_key(face["cylinder"])] += face["area"]
        else:
            other[face["surface_type"]] += face["area"]
    big = {key: area for key, area in planes.items() if area >= min_fraction * total}
    lines = [f"{len(faces)} faces, total area {total:.1f} mm2"]
    for (normal, offset), area in sorted(big.items(), key=lambda item: -item[1]):
        points = centroids[(normal, offset)]
        low = [round(min(p[i] for p in points), 1) for i in range(3)]
        high = [round(max(p[i] for p in points), 1) for i in range(3)]
        lines.append(
            f"plane normal {list(normal)} offset {offset}: area {area:.1f} mm2, centroids within {low}..{high}"
        )
    for (axis, radius, position), area in sorted(cylinders.items(), key=lambda item: -item[1]):
        lines.append(f"cylinder axis {list(axis)} radius {radius} through {list(position)}: area {area:.1f} mm2")
    for surface, area in sorted(other.items(), key=lambda item: -item[1]):
        lines.append(f"{surface} faces: area {area:.1f} mm2")
    if (small := round(total - sum(big.values()) - sum(cylinders.values()) - sum(other.values()), 1)) > 0:
        lines.append(
            f"{small:.1f} mm2 ({small / total:.0%}) in planar faces below {min_fraction:.1%} of the total: "
            "fillets, chamfers or facetted round surfaces; model the faces above first"
        )
    return "\n".join(lines)


def mesh_faces(mesh: trimesh.Trimesh, min_fraction: float = 0.005, max_bend: float = 40) -> list[dict]:
    """Faces of a triangle mesh in the shape of `model.faces`. Triangles are joined across edges that bend by
    less than `max_bend` degrees; a coplanar patch is one plane and a patch that fits a cylinder (a facetted
    hole, boss or round) is one cylinder. Any other patch gives up its planar facets above `min_fraction` of
    the area as planes, largest first (the flats a round runs into), and its remainder is tried again; what
    never fits is left as single triangles for `summarize` to fold."""
    facets = [list(facet) for facet in mesh.facets]
    facets += [[i] for i in set(range(len(mesh.faces))) - set(np.concatenate(facets, dtype=int))]
    facet_of = np.empty(len(mesh.faces), dtype=int)
    for index, facet in enumerate(facets):
        facet_of[facet] = index
    big = {index for index, facet in enumerate(facets) if mesh.area_faces[facet].sum() >= min_fraction * mesh.area}
    smooth = mesh.face_adjacency[np.degrees(mesh.face_adjacency_angles) < max_bend]
    patches = trimesh.graph.connected_components(smooth, nodes=np.arange(len(mesh.faces)), min_len=1)
    return [face for patch in patches for face in _patch(mesh, patch, facets, facet_of, big, smooth)]


def _patch(mesh, patch: np.ndarray, facets: list, facet_of: np.ndarray, big: set, smooth: np.ndarray) -> list[dict]:
    """One plane when coplanar, one cylinder when it fits one; otherwise the largest planar facet is split off
    as a plane and the remainder tried again (a round runs smoothly into the flats it is tangent to)."""
    faces, todo = [], [patch]
    while todo:
        patch = todo.pop()
        if len(set(facet_of[patch])) == 1:
            faces.append(_plane(mesh, patch))
        elif cylinder := _cylinder(mesh, patch):
            faces.append(cylinder)
        elif not (planes := set(facet_of[patch]) & big):
            faces += [_plane(mesh, [i]) for i in patch]
        else:
            flat = max(planes, key=lambda index: mesh.area_faces[facets[index]].sum())
            faces.append(_plane(mesh, facets[flat]))
            rest = patch[facet_of[patch] != flat]
            edges = smooth[np.isin(smooth, rest).all(axis=1)]
            todo += trimesh.graph.connected_components(edges, nodes=rest, min_len=1)
    return faces


def _plane(mesh: trimesh.Trimesh, triangles: list[int]) -> dict:
    areas = mesh.area_faces[triangles]
    return {
        "surface_type": "plane",
        "area": float(areas.sum()),
        "plane_normal": mesh.face_normals[triangles[0]].tolist(),
        "centroid": (areas @ mesh.triangles_center[triangles] / areas.sum()).tolist(),
    }


def _cylinder(mesh: trimesh.Trimesh, triangles: np.ndarray) -> dict | None:
    """A cylinder fitted to the triangles: the axis is the direction every normal is perpendicular to, the
    circle a least-squares fit of the vertices seen along it; None when either does not hold."""
    if len(triangles) < 6:
        return None
    normals, areas = mesh.face_normals[triangles], mesh.area_faces[triangles]
    axis = np.linalg.eigh((normals * areas[:, None]).T @ normals)[1][:, 0]
    axis *= np.sign(axis[np.abs(axis).argmax()])
    if np.abs(normals @ axis).max() > 0.05:
        return None
    points = mesh.vertices[np.unique(mesh.faces[triangles])]
    u = np.cross(axis, [1, 0, 0] if abs(axis[0]) < 0.9 else [0, 1, 0])
    u, v = u / np.linalg.norm(u), np.cross(axis, u / np.linalg.norm(u))
    xy = np.c_[points @ u, points @ v]
    (cx, cy, c), *_ = np.linalg.lstsq(np.c_[2 * xy, np.ones(len(xy))], (xy**2).sum(axis=1), rcond=None)
    radius = math.sqrt(max(c + cx**2 + cy**2, 0))
    if radius == 0 or np.abs(np.linalg.norm(xy - (cx, cy), axis=1) - radius).max() > 0.02 * radius + 0.02:
        return None
    origin = cx * u + cy * v + (points @ axis).min() * axis
    return {
        "surface_type": "cylinder",
        "area": float(areas.sum()),
        "cylinder": {"axis": axis.tolist(), "radius": radius, "origin": origin.tolist()},
    }


def describe(stl: Path) -> str:
    """The preflight line: closed or not, volume, bounding box, triangle count."""
    mesh = trimesh.load(stl, force="mesh")
    low, high = np.round(mesh.bounds, 2).tolist()
    return (
        f"{'closed' if mesh.is_watertight else 'NOT closed'} mesh, volume {mesh.volume:.1f} mm3, "
        f"bbox {low}..{high}, {len(mesh.faces)} triangles"
    )


def inspect_stl(stl: Path, min_area_fraction: float = 0.005) -> str:
    """The preflight line and the face summary of an STL file, read with trimesh."""
    faces = mesh_faces(trimesh.load(stl, force="mesh"), min_area_fraction)
    return f"{describe(stl)}\n{summarize(faces, min_area_fraction)}"


@app.command()
def main(
    faces: Path = typer.Argument(..., help="An STL file, or the --json-out of a script that ran model.faces"),
    min_area_fraction: float = typer.Option(0.005, help="Planar groups below this share of the area are folded"),
) -> None:
    if faces.suffix.lower() == ".stl":
        print(inspect_stl(faces, min_area_fraction))
        return
    result = json.loads(faces.read_text())
    print(summarize((result[0] if isinstance(result, list) else result)["faces"], min_area_fraction))


if __name__ == "__main__":
    app()
