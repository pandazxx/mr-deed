"""The copier's modelling backends (docs/design/3d_model_copier.md, issue #30): the config that teaches the
model the backend's language, the design file the model must write, and the check that this design is a
parametric rebuild. The agent, the gatekeeper and the pictures are the same for every backend.

A copy is a design that holds the imported source mesh (or a solid converted from it) and re-exports it: it
compares perfectly and is worth nothing. Each check names its backend's ways of doing that.
"""

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mr_deed.config import builtin_config_dir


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
    contract: tuple[str, ...]
    """Commands a workflow must keep verbatim: they tie the design file and the candidate to `check` and the gate."""
    check: Callable[[Path], str]
    """Why the design at a path is not a parametric rebuild: '' when it is."""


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
        contract=("solidcraft-cli eval {{ stl }}", "solidcraft-cli run rebuild.json --save target.sc"),
        check=solidcraft_problem,
    ),
    "openscad": Backend(
        config=_extra / "cad_copier_openscad.yaml",
        skills=_extra / "cad_copier_openscad_skills.md",
        workflow=_extra / "cad_copier_openscad_workflow.md",
        design="target.scad",
        binary="openscad",
        contract=("mini-extra cad-faces {{ stl }}", "openscad --backend=manifold -o {{ candidate }} target.scad"),
        check=openscad_problem,
    ),
}
