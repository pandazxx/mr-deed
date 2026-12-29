"""The copier's modelling backends (docs/design/3d_model_copier.md, issue #30): the config that teaches the
model the backend's language, the design file the model must write, the check that this design is a
parametric rebuild, and the two host tools that drive the CAD tool for the model, `inspect_source` (preflight
and face summary of the source) and `render_design` (the candidate STL from the design), so the workflow
needs no paths or commands. The agent, the gatekeeper and the pictures are the same for every backend.

A copy is a design that holds the imported source mesh (or a solid converted from it) and re-exports it: it
compares perfectly and is worth nothing. Each check names its backend's ways of doing that.
"""

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mr_deed import Tool
from mr_deed.config import builtin_config_dir
from mr_deed.run.utilities.cad_faces import describe, inspect_stl, summarize


@dataclass(frozen=True)
class Backend:
    config: Path
    """The yaml with the system prompt: workflow and script vocabulary."""
    skills: Path
    """The default modelling hints rendered into that prompt (`{{ skills }}`, issue #29)."""
    workflow: Path
    """The default workflow steps of that prompt (`{{ workflow }}`), a template with the prompt's variables."""
    design: str
    """Name of the design file in the output directory that the candidate STL is exported from."""
    binary: str
    """The CAD tool's command, which the model runs in the environment and `check` runs on the host."""
    check: Callable[[Path], str]
    """Why the design at a path is not a parametric rebuild: '' when it is."""
    inspect: Callable[[Path, Path], dict]
    """`inspect_source`: the observation (output, returncode) for a source STL and the output directory."""
    render: Callable[[Path], dict]
    """`render_design`: the observation for the output directory, with the candidate at target.stl."""
    render_help: str
    """What `render_design` does with this backend, for the tool's description."""


def script(*commands: tuple[str, dict]) -> str:
    return json.dumps({"commands": [{"command": name, "params": params} for name, params in commands]})


def solidcraft(out_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["solidcraft-cli", *args], cwd=out_dir, capture_output=True, text=True)


def solidcraft_inspect(stl: Path, out_dir: Path) -> dict:
    """The reference B-rep: the mesh converted to a solid, saved as reference.sc for the compare step, and its
    exact faces summarized. A mesh too large to convert (the run is killed) is reduced first."""
    convert = ("mesh.convert", {"body": stl.stem, "method": "standard", "tolerance": 0.05})
    (out_dir / "ref.json").write_text(script(convert))
    run = solidcraft(out_dir, "run", "ref.json", "--in", str(stl), "--save", "reference.sc", "--results")
    if run.returncode:
        reduce = ("mesh.reduce", {"body": stl.stem, "triangle_count": 3000})
        (out_dir / "ref.json").write_text(script(reduce, (convert[0], convert[1] | {"body": f"{stl.stem} Reduced"})))
        run = solidcraft(out_dir, "run", "ref.json", "--in", str(stl), "--save", "reference.sc", "--results")
    if run.returncode:
        return {"output": f"the mesh could not be converted to a solid:\n{run.stderr.strip()[-1500:]}", "returncode": 1}
    body = json.loads(run.stdout)[-1]["created_bodies"][0]
    (out_dir / "faces.json").write_text(script(("model.faces", {"body": body})))
    run = solidcraft(out_dir, "run", "faces.json", "--in", "reference.sc", "--results", "--json-out", "faces_out.json")
    if run.returncode:
        return {"output": run.stderr.strip()[-1500:], "returncode": 1}
    faces = json.loads((out_dir / "faces_out.json").read_text())[0]["faces"]
    return {"output": f"{describe(stl)}\nreference solid: body `{body}` in reference.sc\n{summarize(faces)}"}


def openscad_inspect(stl: Path, out_dir: Path) -> dict:
    return {"output": inspect_stl(stl)}


def rendered(run: subprocess.CompletedProcess, candidate: Path) -> dict:
    """The CAD tool's output, then the candidate's preflight line and path (the model submits that path)."""
    output = (run.stdout + run.stderr).strip()[-2000:]
    if run.returncode or not candidate.exists():
        return {"output": f"{output}\nno candidate at {candidate}".strip(), "returncode": run.returncode or 1}
    return {"output": f"{output}\ncandidate {candidate}: {describe(candidate)}".strip()}


def solidcraft_render(out_dir: Path) -> dict:
    (out_dir / "target.stl").unlink(missing_ok=True)
    run = solidcraft(out_dir, "run", "rebuild.json", "--save", "target.sc", "--quiet")
    return rendered(run, out_dir / "target.stl")


def openscad_render(out_dir: Path) -> dict:
    (out_dir / "target.stl").unlink(missing_ok=True)
    run = subprocess.run(
        ["openscad", "--backend=manifold", "-o", "target.stl", "target.scad"],
        cwd=out_dir,
        capture_output=True,
        text=True,
    )
    return rendered(run, out_dir / "target.stl")


def inspect_tool(backend: Backend, stl: Path, out_dir: Path) -> Tool:
    return Tool(
        name="inspect_source",
        description=(
            f"Preflight and face summary of the source part {stl.name}: whether the mesh is closed, its volume and "
            "bounding box, then its faces grouped as planes (normal, plane offset, area, extents of the centroids), "
            "cylinders (axis, radius, a point on the axis) and the share of area in small faces (fillets, chamfers, "
            "free-form). Call it once, first; the numbers of the big faces are exact."
        ),
        parameters={"type": "object", "properties": {}},
        handler=lambda arguments: backend.inspect(stl, out_dir),
    )


def render_tool(backend: Backend, out_dir: Path) -> Tool:
    return Tool(
        name="render_design",
        description=(
            f"{backend.render_help} Returns the CAD tool's output (a failing step names itself), then whether the "
            "candidate STL is closed, its volume and bounding box, and its path for compare_models."
        ),
        parameters={"type": "object", "properties": {}},
        handler=lambda arguments: backend.render(out_dir),
    )


def solidcraft_problem(design: Path) -> str:
    if not design.exists():
        return f"no design at {design}: save your rebuild script's design there (`--save`)"
    result = subprocess.run(["solidcraft-cli", "eval", str(design), "--allow-errors"], capture_output=True, text=True)
    if result.returncode or not result.stdout.strip():
        return f"{design.name} cannot be evaluated: {result.stderr.strip()[:300]}"
    types = [feature["type"] for feature in json.loads(result.stdout)["timeline"]]
    if not types or any("Mesh" in kind for kind in types):
        return (
            f"{design.name} is not a parametric rebuild (features: {types or 'none'}): the candidate must come "
            "from your own box, cylinder, hole, sketch and extrude features, never from the imported mesh or its "
            "conversion"
        )
    return ""


def openscad_problem(design: Path) -> str:
    """The CSG export resolves every include, variable and loop without evaluating geometry (milliseconds), so
    an `import()` hidden in a library or a mesh pasted as a `polyhedron()` or `polygon()` shows up as such."""
    if not design.exists():
        return f"no design at {design}: write your OpenSCAD model there"
    csg = design.with_suffix(".csg")
    result = subprocess.run(["openscad", "-o", str(csg), str(design)], capture_output=True, text=True)
    if result.returncode:
        return f"{design.name} cannot be evaluated: {result.stderr.strip()[:300]}"
    return csg_problem(csg.read_text(), design.name)


def csg_problem(tree: str, name: str, max_traced_points: int = 50) -> str:
    """`tree` is OpenSCAD's CSG export of the design `name`. A profile or a solid with more than
    `max_traced_points` points was traced off the mesh (a cross-section fed to `rotate_extrude`, say), not drawn."""
    rebuild = (
        "the candidate must come from your own cube, cylinder, polygon, extrude and boolean features, never from "
        "the source mesh"
    )
    if re.search(r"\b(import|surface)\(", tree):
        return f"{name} is not a parametric rebuild: it imports a file; {rebuild}"
    traced = [
        (kind, block.count("["))
        for kind, block in re.findall(r"(polyhedron|polygon)\(points = \[(.*?)\], (?:faces|paths)", tree, re.S)
    ]
    if traced and max(points for _, points in traced) > max_traced_points:
        kind, points = max(traced, key=lambda item: item[1])
        return f"{name} is not a parametric rebuild: a {kind} with {points} points is a traced mesh; {rebuild}"
    if not re.search(r"\b(cube|cylinder|sphere|polyhedron|polygon|square|circle|text)\(", tree):
        return f"{name} has no features: the candidate must be rendered from it"
    return ""


_extra = builtin_config_dir / "extra"
BACKENDS = {
    "solidcraft": Backend(
        config=_extra / "cad_copier.yaml",
        skills=_extra / "cad_copier_skills.md",
        workflow=_extra / "cad_copier_workflow.md",
        design="target.sc",
        binary="solidcraft-cli",
        check=solidcraft_problem,
        inspect=solidcraft_inspect,
        render=solidcraft_render,
        render_help="Runs your rebuild.json with solidcraft-cli and saves the design as target.sc.",
    ),
    "openscad": Backend(
        config=_extra / "cad_copier_openscad.yaml",
        skills=_extra / "cad_copier_openscad_skills.md",
        workflow=_extra / "cad_copier_openscad_workflow.md",
        design="target.scad",
        binary="openscad",
        check=openscad_problem,
        inspect=openscad_inspect,
        render=openscad_render,
        render_help="Renders your target.scad to the candidate STL with openscad (manifold backend).",
    ),
}
