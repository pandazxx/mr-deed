"""Synthetic benchmark parts for the 3d-model copier (docs/design/3d_model_copier.md, milestone 1).

Every part is a prismatic or turned mechanical shape built from boxes and cylinders with manifold
booleans, the kind of part the copier is meant to reproduce. `faults` are parameter overrides that
make a plausibly wrong rebuild (a shifted hole, a thinner wall); `where` is the box in which the
difference to the correct part lies, so a gatekeeper can be checked for localizing the error.
"""

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import cycle, islice
from pathlib import Path

import trimesh
from trimesh.transformations import translation_matrix

Box = list[list[float]]
"""[[xmin, ymin, zmin], [xmax, ymax, zmax]] in mm."""


@dataclass
class Fault:
    overrides: dict[str, float]
    where: Box


@dataclass
class Part:
    name: str
    build: Callable[..., trimesh.Trimesh]
    """Builds the mesh from keyword parameters; `sections` sets the tessellation of round faces."""
    defaults: dict[str, float]
    faults: dict[str, Fault] = field(default_factory=dict)

    def mesh(self, sections: int = 64, **overrides: float) -> trimesh.Trimesh:
        return self.build(sections=sections, **{**self.defaults, **overrides})

    def write(self, directory: Path, sections: int = 64, **overrides: float) -> Path:
        path = directory / f"{self.name}.stl"
        self.mesh(sections, **overrides).export(path)
        return path


def box(lx: float, ly: float, lz: float, x: float = 0, y: float = 0, z: float = 0) -> trimesh.Trimesh:
    """Axis-aligned box with its minimum corner at (x, y, z)."""
    return trimesh.creation.box((lx, ly, lz), transform=translation_matrix((x + lx / 2, y + ly / 2, z + lz / 2)))


def cylinder(d: float, h: float, x: float, y: float, z: float, sections: int) -> trimesh.Trimesh:
    """Z-axis cylinder whose bottom centre is at (x, y, z)."""
    return trimesh.creation.cylinder(d / 2, h, sections=sections, transform=translation_matrix((x, y, z + h / 2)))


def union(*meshes: trimesh.Trimesh) -> trimesh.Trimesh:
    return trimesh.boolean.union(list(meshes), engine="manifold")


def cut(body: trimesh.Trimesh, *tools: trimesh.Trimesh) -> trimesh.Trimesh:
    return trimesh.boolean.difference([body, *tools], engine="manifold")


def plate_with_holes(l, w, t, d, inset, dx, sections):
    holes = [cylinder(d, 3 * t, x, y, -t, sections) for x in (inset + dx, l - inset) for y in (inset, w - inset)]
    return cut(box(l, w, t), *holes)


def boss_plate(l, w, t, boss_d, boss_h, hole_d, sections):
    body = union(box(l, w, t), cylinder(boss_d, boss_h, l / 2, w / 2, t, sections))
    return cut(body, cylinder(hole_d, 3 * t + boss_h, l / 2, w / 2, -t, sections))


def l_bracket(l, w, h, t, hole_d, sections):
    body = union(box(l, w, t), box(t, w, h))
    return cut(body, cylinder(hole_d, 3 * t, l * 0.7, w / 2, -t, sections))


def stepped_block(l, w, h, step_l, step_h, sections):
    return union(box(l, w, h), box(step_l, w, step_h, 0, 0, h))


def slot_plate(l, w, t, slot_l, slot_w, sections):
    x0, y = (l - slot_l) / 2, w / 2
    slot = union(
        box(slot_l, slot_w, 3 * t, x0, y - slot_w / 2, -t),
        cylinder(slot_w, 3 * t, x0, y, -t, sections),
        cylinder(slot_w, 3 * t, x0 + slot_l, y, -t, sections),
    )
    return cut(box(l, w, t), slot)


def flanged_shaft(d, h, flange_d, flange_h, sections):
    return union(cylinder(d, h, 0, 0, 0, sections), cylinder(flange_d, flange_h, 0, 0, 0, sections))


def bushing(d, h, bore_d, sections):
    return cut(cylinder(d, h, 0, 0, 0, sections), cylinder(bore_d, 3 * h, 0, 0, -h, sections))


def hex_nut(width, h, bore_d, sections):
    return cut(cylinder(width / 0.866, h, 0, 0, 0, 6), cylinder(bore_d, 3 * h, 0, 0, -h, sections))


def pocket_block(l, w, h, pocket_depth, wall, sections):
    return cut(box(l, w, h), box(l - 2 * wall, w - 2 * wall, pocket_depth + h, wall, wall, h - pocket_depth))


def bolt_circle_disc(d, t, hole_d, pcd, n_holes, sections):
    holes = [
        cylinder(hole_d, 3 * t, pcd / 2 * math.cos(a), pcd / 2 * math.sin(a), -t, sections)
        for a in (2 * math.pi * i / 6 for i in range(int(n_holes)))
    ]
    return cut(cylinder(d, t, 0, 0, 0, sections), *holes)


def t_slot_rail(l, w, h, slot_w, slot_depth, sections):
    neck = box(l * 3, slot_w, slot_depth + h, -l, (w - slot_w) / 2, h - slot_depth)
    head = box(l * 3, 2 * slot_w, slot_depth / 2, -l, (w - 2 * slot_w) / 2, h - slot_depth)
    return cut(box(l, w, h), neck, head)


def open_box(l, w, h, wall, sections):
    return cut(box(l, w, h), box(l - 2 * wall, w - 2 * wall, 2 * h, wall, wall, wall))


PARTS = [
    Part(
        "plate_with_holes",
        plate_with_holes,
        {"l": 60, "w": 40, "t": 8, "d": 6, "inset": 8, "dx": 0},
        {
            "hole_shift": Fault({"dx": 2}, [[4, 4, 0], [14, 36, 8]]),
            "hole_diameter": Fault({"d": 8}, [[3, 3, 0], [57, 37, 8]]),
        },
    ),
    Part(
        "boss_plate",
        boss_plate,
        {"l": 60, "w": 40, "t": 8, "boss_d": 12, "boss_h": 10, "hole_d": 5},
        {
            "boss_height": Fault({"boss_h": 8}, [[23, 13, 15], [37, 27, 19]]),
            "boss_diameter": Fault({"boss_d": 14}, [[22, 12, 8], [38, 28, 18]]),
        },
    ),
    Part(
        "l_bracket",
        l_bracket,
        {"l": 60, "w": 40, "h": 40, "t": 5, "hole_d": 6},
        {"wall_thickness": Fault({"t": 6}, [[0, 0, 0], [60, 40, 40]])},
    ),
    Part(
        "stepped_block",
        stepped_block,
        {"l": 60, "w": 40, "h": 10, "step_l": 30, "step_h": 10},
        {"step_length": Fault({"step_l": 25}, [[24, 0, 10], [31, 40, 20]])},
    ),
    Part(
        "slot_plate",
        slot_plate,
        {"l": 60, "w": 30, "t": 6, "slot_l": 30, "slot_w": 8},
        {"slot_length": Fault({"slot_l": 36}, [[7, 10, 0], [53, 20, 6]])},
    ),
    Part(
        "flanged_shaft",
        flanged_shaft,
        {"d": 20, "h": 60, "flange_d": 40, "flange_h": 5},
        {"flange_diameter": Fault({"flange_d": 36}, [[-21, -21, 0], [21, 21, 5]])},
    ),
    Part(
        "bushing",
        bushing,
        {"d": 30, "h": 20, "bore_d": 16},
        {"bore_diameter": Fault({"bore_d": 18}, [[-10, -10, 0], [10, 10, 20]])},
    ),
    Part(
        "hex_nut",
        hex_nut,
        {"width": 13, "h": 6.5, "bore_d": 6.6},
        {"bore_diameter": Fault({"bore_d": 8}, [[-5, -5, 0], [5, 5, 6.5]])},
    ),
    Part(
        "pocket_block",
        pocket_block,
        {"l": 50, "w": 40, "h": 20, "pocket_depth": 12, "wall": 4},
        {"pocket_depth": Fault({"pocket_depth": 15}, [[3, 3, 4], [47, 37, 9]])},
    ),
    Part(
        "bolt_circle_disc",
        bolt_circle_disc,
        {"d": 80, "t": 6, "hole_d": 6.5, "pcd": 60, "n_holes": 6},
        {"missing_hole": Fault({"n_holes": 5}, [[10, -31, 0], [20, -21, 6]])},
    ),
    Part(
        "t_slot_rail",
        t_slot_rail,
        {"l": 80, "w": 30, "h": 15, "slot_w": 6, "slot_depth": 8},
        {"slot_width": Fault({"slot_w": 8}, [[0, 6, 7], [80, 24, 15]])},
    ),
    Part(
        "open_box",
        open_box,
        {"l": 50, "w": 40, "h": 30, "wall": 3},
        {"wall_thickness": Fault({"wall": 2}, [[0, 0, 0], [50, 40, 30]])},
    ),
]


COUNTS = {"n_holes"}
"""Parameters that are counts, not lengths: `sample` leaves them alone."""


def topology(mesh: trimesh.Trimesh) -> tuple:
    return (
        bool(mesh.is_watertight),
        int(mesh.euler_number),
        len(mesh.split(only_watertight=False, repair=False, engine="scipy")),
    )


def sample(
    part: Part, rng: random.Random, scale: tuple[float, float] = (0.6, 1.6), jitter: float = 0.15, tries: int = 100
) -> dict:
    """Random dimensions for `part` (training parts with no numbers to memorize): one overall scale and a
    jitter per dimension, rounded to 0.5 mm. A draw that changes the part's topology (a hole breaking out of
    its plate, a pocket cutting through its floor) is redrawn, up to `tries` times."""
    reference = topology(part.mesh())
    for _ in range(tries):
        s = rng.uniform(*scale)
        overrides = {
            k: v if k in COUNTS or v == 0 else max(0.5, round(2 * v * s * rng.uniform(1 - jitter, 1 + jitter)) / 2)
            for k, v in part.defaults.items()
        }
        if topology(part.mesh(**overrides)) == reference:
            return overrides
    raise ValueError(
        f"no draw of {part.name} kept its topology in {tries} tries: narrow scale {scale} or jitter {jitter}"
    )


def random_set(seed: int, n: int, parts: list[Part] = PARTS) -> list[tuple[str, Part, dict]]:
    """`n` sampled instances `(name, part, overrides)`, cycling through `parts`; the same seed gives the same set."""
    rng = random.Random(seed)
    return [(f"{part.name}_s{seed}_{i}", part, sample(part, rng)) for i, part in enumerate(islice(cycle(parts), n))]
