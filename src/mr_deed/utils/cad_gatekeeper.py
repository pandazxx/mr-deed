"""Gatekeeper for the 3d-model copier (docs/design/3d_model_copier.md, workflow step 4).

Compares a candidate STL against the source STL with mesh booleans only, so the verdict does not
depend on the CAD kernel that produced the candidate: volumetric IoU, two-sided surface deviation
and the regions where only one of the two has material (volume, centre and bounding box), which
is what the agent needs to map a miss back to a feature.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh

from mr_deed import Tool


@dataclass
class GatekeeperConfig:
    iou_min: float = 0.995
    """Volumetric intersection over union the candidate must reach."""
    max_deviation_mm: float = 0.1
    """Largest allowed distance from a surface point of either mesh to the other mesh."""
    min_region_volume_mm3: float = 0.01
    """Difference pieces smaller than this are tessellation noise and are not reported."""
    samples: int = 20000
    """Surface points sampled on each mesh for the deviation."""
    max_regions: int = 10
    """Only the largest regions are reported (a fine tessellation can leave dozens of slivers)."""


def load_mesh(path: Path) -> trimesh.Trimesh:
    """Load a closed mesh; an open or non-manifold one has no volume and cannot be compared."""
    mesh = trimesh.load(path, force="mesh")
    if not mesh.is_watertight:
        raise ValueError(f"{path} is not a closed mesh (open edges or inconsistent winding)")
    return mesh


def _boolean(operation: str, a: trimesh.Trimesh, b: trimesh.Trimesh) -> trimesh.Trimesh:
    return getattr(trimesh.boolean, operation)([a, b], engine="manifold")


def regions(a: trimesh.Trimesh, b: trimesh.Trimesh, side: str, min_volume: float) -> list[dict]:
    """Connected pieces of a - b, largest first: where `a` has material and `b` has none."""
    pieces = _boolean("difference", a, b).split(only_watertight=False, repair=False, engine="scipy")
    return sorted(
        (
            {
                "side": side,
                "volume_mm3": round(float(piece.volume), 3),
                "center": np.round(piece.centroid, 3).tolist(),
                "bbox": np.round(piece.bounds, 3).tolist(),
            }
            for piece in pieces
            if piece.volume > min_volume
        ),
        key=lambda region: -region["volume_mm3"],
    )


def _distances(points: np.ndarray, mesh: trimesh.Trimesh) -> np.ndarray:
    # closest_point materializes every nearby triangle per point, all of them for a point far from the
    # mesh, so the batch size is bounded by points × faces (a 19k-face mesh took 4 GB in batches of 1000)
    chunks = max(1, -(-len(points) * len(mesh.faces) // 500_000))
    return np.concatenate([trimesh.proximity.closest_point(mesh, chunk)[1] for chunk in np.array_split(points, chunks)])


def deviation(a: trimesh.Trimesh, b: trimesh.Trimesh, samples: int) -> dict:
    """Two-sided surface deviation from `samples` points sampled on each mesh (fixed seed)."""
    a_to_b = _distances(trimesh.sample.sample_surface(a, samples, seed=0)[0], b)
    b_to_a = _distances(trimesh.sample.sample_surface(b, samples, seed=0)[0], a)
    return {
        "max_mm": round(float(max(a_to_b.max(), b_to_a.max())), 4),
        "mean_mm": round(float((a_to_b.mean() + b_to_a.mean()) / 2), 4),
    }


def compare(source: Path, candidate: Path, config: GatekeeperConfig = GatekeeperConfig()) -> dict:
    """Compare two closed STL files. `passed` is the verdict against `config`; the rest explains it."""
    a, b = load_mesh(source), load_mesh(candidate)
    iou = _boolean("intersection", a, b).volume / _boolean("union", a, b).volume
    surface = deviation(a, b, config.samples)
    all_regions = sorted(
        regions(a, b, "only_in_source", config.min_region_volume_mm3)
        + regions(b, a, "only_in_candidate", config.min_region_volume_mm3),
        key=lambda region: -region["volume_mm3"],
    )
    return {
        "passed": bool(iou >= config.iou_min and surface["max_mm"] <= config.max_deviation_mm),
        "iou": round(float(iou), 5),
        "deviation": surface,
        "volume_mm3": {"source": round(float(a.volume), 3), "candidate": round(float(b.volume), 3)},
        "regions": all_regions[: config.max_regions],
        "regions_omitted": max(len(all_regions) - config.max_regions, 0),
    }


def gatekeeper_tool(source: Path, config: GatekeeperConfig = GatekeeperConfig()) -> Tool:
    """Host tool that compares a candidate STL against the fixed `source`. The report is returned as
    JSON; `returncode` is 1 when the candidate does not pass, so the observation reads as a failure."""

    def handler(arguments: dict) -> dict:
        report = compare(source, Path(arguments["candidate"]), config)
        return {"output": json.dumps(report, indent=1), "returncode": 0 if report["passed"] else 1}

    return Tool(
        name="compare_models",
        description=(
            f"Compare a candidate STL against the source model {source.name}. Passes when the volumetric IoU is at "
            f"least {config.iou_min} and no surface point is further than {config.max_deviation_mm} mm from the "
            f"other mesh. The report lists the {config.max_regions} largest regions where only one model has "
            "material (side, volume, centre, bounding box), so you can tell which feature is wrong."
        ),
        parameters={
            "type": "object",
            "properties": {"candidate": {"type": "string", "description": "Path to the candidate STL file"}},
            "required": ["candidate"],
        },
        handler=handler,
    )
