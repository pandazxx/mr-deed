#!/usr/bin/env python3
"""Regenerate the cad-compare regression models and their recorded reports (cases.json).

The synthetic pairs come from `mr_deed.run.benchmarks.utils.cad_parts`. The `spike_*` files are
exports of real CAD tools and are kept as produced: `spike_source.stl` is a trimesh-made plate with a
boss and two holes, `spike_solidcraft.stl` its SolidCraft 0.63 faceted conversion re-tessellated with
a 0.1 mm chord, `spike_mitcad.stl` its Mitcad 0.88 faceted conversion exported again.

To add a regression case (for example the pair that exposed a bug), copy the two STL files here, add a
line to CASES with the verdict a human expects, and run this script: the numbers are recorded from the
current implementation and checked with tolerances by tests/utils/test_cad_compare_models.py.
"""

import json
from pathlib import Path

import trimesh

from mr_deed.run.benchmarks.utils.cad_parts import PARTS
from mr_deed.utils.cad_gatekeeper import compare

HERE = Path(__file__).parent
PART = {part.name: part for part in PARTS}

CASES = [  # name, source, candidate, expected verdict (None: the compare must refuse the files)
    ("plate_rebuild", "plate_with_holes.stl", "plate_with_holes_48.stl", True),
    ("plate_identical", "plate_with_holes.stl", "plate_with_holes.stl", True),
    ("plate_hole_shift", "plate_with_holes.stl", "plate_with_holes_hole_shift.stl", False),
    ("plate_hole_diameter", "plate_with_holes.stl", "plate_with_holes_hole_diameter.stl", False),
    ("boss_height", "boss_plate.stl", "boss_plate_boss_height.stl", False),
    ("bushing_bore", "bushing.stl", "bushing_bore_diameter.stl", False),
    ("stepped_block_rebuild", "stepped_block.stl", "stepped_block_48.stl", True),
    ("spike_solidcraft_export", "spike_source.stl", "spike_solidcraft.stl", True),
    ("spike_mitcad_export", "spike_source.stl", "spike_mitcad.stl", True),
    ("open_mesh", "plate_with_holes.stl", "open_box_missing_face.stl", None),
]


def write(part: str, suffix: str = "", **kwargs) -> None:
    PART[part].mesh(**kwargs).export(HERE / f"{part}{suffix}.stl")


def write_synthetic() -> None:
    for part in ("plate_with_holes", "stepped_block"):
        write(part)
        write(part, "_48", sections=48)
    for part, fault in (
        ("plate_with_holes", "hole_shift"),
        ("plate_with_holes", "hole_diameter"),
        ("boss_plate", "boss_height"),
        ("bushing", "bore_diameter"),
    ):
        write(part)
        write(part, f"_{fault}", **PART[part].faults[fault].overrides)
    open_box = trimesh.creation.box((10, 10, 10))
    open_box.update_faces([i != 0 for i in range(len(open_box.faces))])
    open_box.export(HERE / "open_box_missing_face.stl")


def expected(source: str, candidate: str, passed: bool | None) -> dict:
    if passed is None:
        return {"error": "not a closed mesh"}
    report = compare(HERE / source, HERE / candidate)
    assert report["passed"] is passed, f"{source} vs {candidate}: expected passed={passed}, got {report}"
    recorded = {"passed": passed, "iou": report["iou"], "deviation_max_mm": report["deviation"]["max_mm"]}
    return recorded if passed else recorded | {"regions": len(report["regions"])}


if __name__ == "__main__":
    write_synthetic()
    cases = [{"name": name, "source": s, "candidate": c} | expected(s, c, passed) for name, s, c, passed in CASES]
    (HERE / "cases.json").write_text(json.dumps(cases, indent=1) + "\n")
    print(json.dumps(cases, indent=1))
