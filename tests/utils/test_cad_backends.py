"""The backends' design checks: what counts as a copy in each CAD language. The OpenSCAD check works on the
CSG tree `openscad` writes, so it is tested on recorded trees offline and on real files when openscad is there."""

import json
import shutil

import pytest

from mr_deed.run.benchmarks.utils.cad_parts import PARTS
from mr_deed.utils.cad_backends import (
    BACKENDS,
    csg_problem,
    inspect_tool,
    openscad_problem,
    render_tool,
    solidcraft_problem,
)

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


def test_inspect_source_reads_the_mesh_for_openscad(tmp_path):
    tool = inspect_tool(BACKENDS["openscad"], PARTS[0].write(tmp_path), tmp_path)
    output = tool.handler({})["output"]
    assert output.startswith(
        "closed mesh, volume 18296.7 mm3, bbox [0.0, 0.0, 0.0]..[60.0, 40.0, 8.0], 1052 triangles\n"
    )
    assert (
        "plane normal [0.0, 0.0, 1.0] offset 8.0: area 2287" in output
        and "cylinder axis [0.0, 0.0, 1.0] radius 3.0" in output
    )
    assert (tool.name, tool.parameters["properties"]) == ("inspect_source", {})


@pytest.mark.skipif(shutil.which("solidcraft-cli") is None, reason="needs solidcraft-cli")
def test_inspect_source_converts_the_mesh_for_solidcraft(tmp_path):
    output = inspect_tool(BACKENDS["solidcraft"], PARTS[0].write(tmp_path), tmp_path).handler({})["output"]
    assert output.startswith("closed mesh, volume 18296.7 mm3") and "reference solid: body `plate_with_holes`" in output
    assert "cylinder axis [0.0, 0.0, 1.0] radius 3.0 through [52.0, 8.0, 0.0]: area 150.8 mm2" in output
    assert (tmp_path / "reference.sc").exists() and (tmp_path / "faces_out.json").exists()


@pytest.mark.skipif(shutil.which("solidcraft-cli") is None, reason="needs solidcraft-cli")
def test_render_design_runs_the_script_and_reports_the_candidate_or_the_failing_step(tmp_path):
    tool = render_tool(BACKENDS["solidcraft"], tmp_path)
    box = {"command": "solid.box", "params": {"length": 60, "width": 40, "height": 8, "corner": [0, 0, 0]}}
    export = {"command": "file.export_stl", "params": {"path": str(tmp_path / "target.stl")}}
    (tmp_path / "rebuild.json").write_text(json.dumps({"commands": [box, export]}))
    result = tool.handler({})
    assert result.get("returncode", 0) == 0 and (tmp_path / "target.sc").exists()
    assert result["output"].endswith(
        f"candidate {tmp_path / 'target.stl'}: closed mesh, volume 19200.0 mm3, bbox [0.0, 0.0, 0.0]..[60.0, 40.0, 8.0], 94 triangles"
    )
    (tmp_path / "rebuild.json").write_text(json.dumps({"commands": [{"command": "solid.bogus", "params": {}}]}))
    result = tool.handler({})
    assert (
        result["returncode"] == 1
        and "step 1 (solid.bogus)" in result["output"]
        and "no candidate at" in result["output"]
    )
    assert not (tmp_path / "target.stl").exists()


@pytest.mark.skipif(shutil.which("openscad") is None, reason="needs openscad")
def test_render_design_renders_the_model_for_openscad(tmp_path):
    tool = render_tool(BACKENDS["openscad"], tmp_path)
    (tmp_path / "target.scad").write_text("cube([60, 40, 8]);\n")
    assert tool.handler({})["output"].endswith(
        "closed mesh, volume 19200.0 mm3, bbox [0.0, 0.0, 0.0]..[60.0, 40.0, 8.0], 12 triangles"
    )
    (tmp_path / "target.scad").write_text("cube([60, 40, 8]\n")
    result = tool.handler({})
    assert result["returncode"] == 1 and "Parser error" in result["output"] and not (tmp_path / "target.stl").exists()
