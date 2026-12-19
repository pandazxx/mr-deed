"""The face summary on faces shaped like SolidCraft's `model.faces` output: a faceted conversion of a
synthetic part (one planar face per triangle, as the kernel reports a converted mesh) plus hand-written
cylinder faces."""

import json
import os
import subprocess

import pytest

pytest.importorskip("trimesh")

from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.run.utilities.cad_faces import mesh_faces, summarize  # noqa: E402


def faceted(mesh) -> list[dict]:
    return [
        {"index": i, "area": float(area), "centroid": c.tolist(), "plane_normal": n.tolist(), "surface_type": "plane"}
        for i, (area, c, n) in enumerate(zip(mesh.area_faces, mesh.triangles_center, mesh.face_normals))
    ]


def test_planes_are_grouped_and_hole_facets_are_folded():
    plate = next(part for part in PARTS if part.name == "plate_with_holes")
    summary = summarize(faceted(plate.mesh()))
    top = next(line for line in summary.splitlines() if "normal [0.0, 0.0, 1.0] offset 8.0" in line)
    assert abs(float(top.split("area ")[1].split(" mm2")[0]) - 2286.9) < 1  # 60*40 minus four 6 mm holes, 64-gons
    assert "centroids within [" in top
    assert sum("plane normal" in line for line in summary.splitlines()) == 6  # the six faces of the plate
    assert "in planar faces below 0.5% of the total" in summary and "fillets" in summary


def test_cylinder_faces_merge_along_their_axis():
    faces = [
        {
            "area": 50.0,
            "surface_type": "cylinder",
            "cylinder": {"axis": [0, 0, 1], "radius": 3.0, "origin": [10, 10, 0]},
        },
        {
            "area": 50.0,
            "surface_type": "cylinder",
            "cylinder": {"axis": [0, 0, 1], "radius": 3.0, "origin": [10, 10, 8]},
        },
        {
            "area": 20.0,
            "surface_type": "cylinder",
            "cylinder": {"axis": [0, 0, 1], "radius": 3.0, "origin": [50, 30, 0]},
        },
        {"area": 5.0, "surface_type": "spline"},
    ]
    lines = summarize(faces).splitlines()
    assert lines[1] == "cylinder axis [0.0, 0.0, 1.0] radius 3.0 through [10.0, 10.0, 0.0]: area 100.0 mm2"
    assert lines[2].startswith("cylinder axis [0.0, 0.0, 1.0] radius 3.0 through [50.0, 30.0, 0.0]: area 20.0")
    assert lines[3] == "spline faces: area 5.0 mm2" and len(lines) == 4


@pytest.mark.parametrize(
    ("name", "planes", "cylinders"),
    [
        ("boss_plate", 7, {(6.0, (30.0, 20.0)), (2.5, (30.0, 20.0))}),
        ("flanged_shaft", 3, {(10.0, (0.0, 0.0)), (20.0, (0.0, 0.0))}),
        ("slot_plate", 8, {(4.0, (15.0, 15.0)), (4.0, (45.0, 15.0))}),
        ("hex_nut", 8, {(3.3, (0.0, 0.0))}),
    ],
)
def test_mesh_faces_find_the_planes_and_the_cylinders_of_a_facetted_part(name, planes, cylinders):
    """The 64-gon sides of a shaft are large facets, the arcs of a slot run into its flats, a hex nut's flats
    bend by 60 degrees: each must come out as the feature it is, with nothing left to fold."""
    faces = mesh_faces(next(part for part in PARTS if part.name == name).mesh())
    assert sum(face["surface_type"] == "plane" for face in faces) == planes
    found = {
        (round(face["cylinder"]["radius"], 2), tuple(round(c, 1) + 0.0 for c in face["cylinder"]["origin"][:2]))
        for face in faces
        if face["surface_type"] == "cylinder"
    }
    assert found == cylinders and all(
        face["cylinder"]["axis"] == [0.0, 0.0, 1.0] for face in faces if "cylinder" in face
    )
    assert "below" not in summarize(faces)


def test_cli_summarizes_an_stl_file_with_a_preflight_line(tmp_path):
    plate = next(part for part in PARTS if part.name == "plate_with_holes")
    result = subprocess.run(
        ["mini-extra", "cad-faces", str(plate.write(tmp_path))],
        capture_output=True,
        text=True,
        timeout=120,
        env=os.environ | {"MRDEED_SILENT_STARTUP": "1"},
    )
    first, second, *rest = result.stdout.splitlines()
    assert first.startswith("closed mesh, volume 18296.7 mm3") and "bbox [0.0, 0.0, 0.0]..[60.0, 40.0, 8.0]" in first
    assert second == "10 faces, total area 6777.1 mm2" and sum("cylinder axis" in line for line in rest) == 4


def test_cli_reads_the_json_out_of_a_run(tmp_path):
    plate = next(part for part in PARTS if part.name == "plate_with_holes")
    (tmp_path / "faces_out.json").write_text(json.dumps([{"body": "plate", "faces": faceted(plate.mesh())}]))
    result = subprocess.run(
        ["mini-extra", "cad-faces", str(tmp_path / "faces_out.json")],
        capture_output=True,
        text=True,
        timeout=120,
        env=os.environ | {"MRDEED_SILENT_STARTUP": "1"},  # no banner before the summary
    )
    assert result.returncode == 0 and result.stdout.startswith("1") and "plane normal" in result.stdout
