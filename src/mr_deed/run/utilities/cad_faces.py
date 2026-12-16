"""Summarize a SolidCraft `model.faces` result for the copier. A real part converts to thousands of tiny
planar faces (a 10 k-triangle bracket gave 4 679, median area 0.04 mm²), so the raw list drowns the model.
Planar faces are grouped by normal and plane offset, cylinders by axis, radius and position; groups below a
share of the total area are folded into one line, since they are fillets, chamfers or facetted rounds.

Usage: `solidcraft-cli run faces.json --in reference.sc --results --json-out faces_out.json`, then
`mini-extra cad-faces faces_out.json`.
"""

import json
from collections import defaultdict
from pathlib import Path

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
    if (small := total - sum(big.values()) - sum(cylinders.values()) - sum(other.values())) > 0:
        lines.append(
            f"{small:.1f} mm2 ({small / total:.0%}) in planar faces below {min_fraction:.1%} of the total: "
            "fillets, chamfers or facetted round surfaces; model the faces above first"
        )
    return "\n".join(lines)


@app.command()
def main(
    faces_json: Path = typer.Argument(..., help="The --json-out of a script that ran model.faces"),
    min_area_fraction: float = typer.Option(0.005, help="Planar groups below this share of the area are folded"),
) -> None:
    result = json.loads(faces_json.read_text())
    faces = (result[0] if isinstance(result, list) else result)["faces"]
    print(summarize(faces, min_area_fraction))


if __name__ == "__main__":
    app()
