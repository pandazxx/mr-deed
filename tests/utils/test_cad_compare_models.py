"""Regression models for `mini-extra cad-compare`: fixed STL pairs (synthetic parts and real SolidCraft
and Mitcad exports) with recorded verdicts, so a change in the gatekeeper or in trimesh/manifold3d shows
up here before it reaches the agent. tests/test_data/cad_compare/make_models.py explains how to add a pair."""

import json
import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

DATA = Path(__file__).parent.parent / "test_data" / "cad_compare"
CASES = json.loads((DATA / "cases.json").read_text())


def cad_compare(case: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["mini-extra", "cad-compare", str(DATA / case["source"]), str(DATA / case["candidate"])],
        capture_output=True,
        text=True,
        timeout=300,
        env=os.environ | {"MRDEED_SILENT_STARTUP": "1"},
    )


@pytest.mark.parametrize("case", [case for case in CASES if "error" not in case], ids=lambda case: case["name"])
def test_cli_reproduces_the_recorded_verdict(case):
    result = cad_compare(case)
    report = json.loads(result.stdout)
    assert (result.returncode, report["passed"]) == (0 if case["passed"] else 1, case["passed"])
    assert report["iou"] == pytest.approx(case["iou"], abs=1e-3)
    assert report["deviation"]["max_mm"] == pytest.approx(case["deviation_max_mm"], abs=0.01)
    if case["passed"]:
        # a passing rebuild may still show tessellation slivers, but never a region worth a feature
        assert sum(region["volume_mm3"] for region in report["regions"]) < 0.01 * report["volume_mm3"]["source"]
    else:
        assert len(report["regions"]) == case["regions"]


@pytest.mark.parametrize("case", [case for case in CASES if "error" in case], ids=lambda case: case["name"])
def test_cli_refuses_open_meshes(case):
    result = cad_compare(case)
    assert (result.returncode, result.stdout) == (1, "")
    assert case["error"] in result.stderr
