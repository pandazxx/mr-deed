import json

import pytest

trimesh = pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig, compare, gatekeeper_tool, load_mesh  # noqa: E402

FAULTS = [(part, name) for part in PARTS for name in part.faults]


def write(part, tmp_path, subdir, **kwargs):
    (tmp_path / subdir).mkdir(exist_ok=True)
    return part.write(tmp_path / subdir, **kwargs)


@pytest.mark.parametrize("part", PARTS, ids=[part.name for part in PARTS])
def test_rebuild_with_another_tessellation_passes(part, tmp_path):
    """A correct rebuild never reproduces the source triangles: a CAD export tessellates round faces
    differently. That must still pass, with a volume match far inside the thresholds."""
    report = compare(write(part, tmp_path, "source"), write(part, tmp_path, "candidate", sections=48))
    assert (report["passed"], report["iou"] > 0.995, report["deviation"]["max_mm"] < 0.1) == (True, True, True)
    assert report["volume_mm3"]["candidate"] == pytest.approx(report["volume_mm3"]["source"], rel=0.005)


@pytest.mark.parametrize(("part", "fault"), FAULTS, ids=[f"{part.name}-{fault}" for part, fault in FAULTS])
def test_fault_is_rejected_and_localized(part, fault, tmp_path):
    """Every injected error fails the gate, and every reported region lies in the box the fault declares,
    so the agent can map the miss to the wrong feature."""
    overrides, (lo, hi) = part.faults[fault].overrides, part.faults[fault].where
    report = compare(write(part, tmp_path, "source"), write(part, tmp_path, "candidate", **overrides))
    assert not report["passed"]
    assert report["regions"]
    assert all(lo[i] <= region["center"][i] <= hi[i] for region in report["regions"] for i in range(3))
    assert report["regions"] == sorted(report["regions"], key=lambda region: -region["volume_mm3"])


def test_tool_reports_the_verdict_in_the_returncode(tmp_path):
    """The host tool returns the JSON report and signals a failed gate with returncode 1. The shifted hole
    keeps the IoU above the loosened threshold, so this is the deviation criterion doing the rejecting."""
    part = PARTS[0]
    tool = gatekeeper_tool(write(part, tmp_path, "source"), GatekeeperConfig(iou_min=0.9))
    good = tool.handler({"candidate": str(write(part, tmp_path, "good", sections=48))})
    bad = tool.handler({"candidate": str(write(part, tmp_path, "bad", **part.faults["hole_shift"].overrides))})
    assert (good["returncode"], json.loads(good["output"])["passed"]) == (0, True)
    assert (bad["returncode"], json.loads(bad["output"])["passed"]) == (1, False)
    assert json.loads(bad["output"])["iou"] > 0.9
    assert tool.name == "compare_models" and tool.parameters["required"] == ["candidate"]


def test_open_mesh_is_refused(tmp_path):
    mesh = trimesh.creation.box((10, 10, 10))
    mesh.update_faces([i != 0 for i in range(len(mesh.faces))])
    mesh.export(tmp_path / "open.stl")
    with pytest.raises(ValueError, match="not a closed mesh"):
        load_mesh(tmp_path / "open.stl")


def test_only_the_largest_regions_are_reported(tmp_path):
    """A fine tessellation leaves dozens of slivers; the agent should see the few regions that matter."""
    part = PARTS[0]
    report = compare(
        write(part, tmp_path, "source"),
        write(part, tmp_path, "candidate", **part.faults["hole_diameter"].overrides),
        GatekeeperConfig(max_regions=1),
    )
    assert (len(report["regions"]), report["regions_omitted"]) == (1, 3)
