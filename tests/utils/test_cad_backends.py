"""The backends' design checks: what counts as a copy in each CAD language. The OpenSCAD check works on the
CSG tree `openscad` writes, so it is tested on recorded trees offline and on real files when openscad is there."""

import shutil

import pytest

from mr_deed.utils.cad_backends import BACKENDS, csg_problem, openscad_problem, solidcraft_problem

PLATE = """difference() {
\tcube(size = [60, 40, 8], center = false);
\tmultmatrix([[1, 0, 0, 8], [0, 1, 0, 8], [0, 0, 1, -1], [0, 0, 0, 1]]) {
\t\tcylinder($fn = 64, $fa = 12, $fs = 2, h = 10, r1 = 3, r2 = 3, center = false);
\t}
}
"""
WEDGE = "polyhedron(points = [[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], faces = [[0, 1, 2], [0, 3, 1]], convexity = 1);"
MESH = f"polyhedron(points = [{', '.join(f'[{i}, {i}, 0]' for i in range(80))}], faces = [[0, 1, 2]], convexity = 1);"
PROFILE = "rotate_extrude(angle = 360) {\n\tpolygon(points = [[8, 0], [15, 0], [15, 20], [8, 20]], paths = undef, convexity = 1);\n}"
TRACED = PROFILE.replace("[8, 0], [15, 0]", ", ".join(f"[{8 + i / 100}, {i / 10}]" for i in range(200)))


def test_the_csg_tree_tells_a_rebuild_from_a_copy():
    assert csg_problem(PLATE, "target.scad") == "" and csg_problem(PLATE + WEDGE, "target.scad") == ""
    assert "imports a file" in csg_problem('import(file = "source.stl", origin = [0, 0]);', "target.scad")
    assert "imports a file" in csg_problem(PLATE + 'surface(file = "map.png");', "target.scad")
    assert "polyhedron with 80 points is a traced mesh" in csg_problem(PLATE + MESH, "target.scad")
    assert csg_problem(PROFILE, "target.scad") == ""
    assert "polygon with 202 points is a traced mesh" in csg_problem(TRACED, "target.scad")
    assert (
        csg_problem("group();", "target.scad") == "target.scad has no features: the candidate must be rendered from it"
    )


def test_missing_designs_are_named_per_backend(tmp_path):
    assert solidcraft_problem(tmp_path / "target.sc").startswith("no design at") and "--save" in solidcraft_problem(
        tmp_path / "target.sc"
    )
    assert (
        openscad_problem(tmp_path / "target.scad")
        == f"no design at {tmp_path / 'target.scad'}: write your OpenSCAD model there"
    )
    assert set(BACKENDS) == {"solidcraft", "openscad"} and all(
        b.config.exists() and b.skills.exists() for b in BACKENDS.values()
    )


@pytest.mark.skipif(shutil.which("openscad") is None, reason="needs openscad")
def test_openscad_designs_are_evaluated_with_their_includes(tmp_path):
    (tmp_path / "lib.scad").write_text('module part() import("source.stl");\n')
    (tmp_path / "target.scad").write_text("include <lib.scad>\nL = 10;\ncube([L, L, L]);\npart();\n")
    assert "imports a file" in openscad_problem(tmp_path / "target.scad")
    (tmp_path / "target.scad").write_text("L = 10;\ncube([L, L, L]);\n")
    assert openscad_problem(tmp_path / "target.scad") == "" and (tmp_path / "target.csg").exists()
    (tmp_path / "target.scad").write_text("cube([10, 10, 10]\n")
    assert "cannot be evaluated" in openscad_problem(tmp_path / "target.scad")
