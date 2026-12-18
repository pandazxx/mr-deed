"""The Printables fetcher: the URL and filter rules on recorded API items (offline), and one real fetch
(slow, skipped when the API is unreachable)."""

import json
import socket

import pytest

trimesh = pytest.importorskip("trimesh")

from mr_deed.run.benchmarks.cad_copier import REAL_PARTS  # noqa: E402
from mr_deed.run.benchmarks.utils.printables import (  # noqa: E402
    CATEGORIES,
    FetchConfig,
    candidate_files,
    fetch,
    fetch_listed,
    mesh_info,
    sha256,
    slugify,
    stl_url,
)

# Recorded from the API on 2026-12-14: an upload with the old `/stls/` layout (fetchable) and a newer one
# whose preview lives elsewhere (not fetchable), plus a non-STL file.
OLD_LAYOUT = {
    "id": "2754312",
    "name": "socket wrench 10mm.stl",
    "fileSize": 201984,
    "filePreviewPath": "media/prints/653654/stls/5154035_7eb29a0a-26d2-4da6-9bd3-12e0cab1dffc_ce019d3d-696f-4aa7-9bab-3728fff742ae/socket-wrench-10mm_preview.png",
}
NEW_LAYOUT = {
    "id": "9",
    "name": "Broom Holder.stl",
    "fileSize": 150000,
    "filePreviewPath": "media/prints/84b57d25-2e53-4089-9b85-6eb1b4d60454/previews/7dc12af6.png",
}
SCAD = {"id": "1381126", "name": "butt_hinge_3.8.scad", "fileSize": 66659, "filePreviewPath": ""}
ITEM = {"stls": [SCAD, NEW_LAYOUT, {**OLD_LAYOUT, "fileSize": 9_000_000}, OLD_LAYOUT]}


def test_stl_url_sits_beside_the_preview_image():
    assert stl_url(OLD_LAYOUT) == (
        "https://files.printables.com/media/prints/653654/stls/"
        "5154035_7eb29a0a-26d2-4da6-9bd3-12e0cab1dffc_ce019d3d-696f-4aa7-9bab-3728fff742ae/socket-wrench-10mm.stl"
    )
    assert (stl_url(NEW_LAYOUT), stl_url(SCAD)) == ("", "")
    # the preview carries Printables' own slug, which need not match a slug of the file name
    renamed = {**OLD_LAYOUT, "name": "608 Bearing - loose.stl"}
    assert stl_url(renamed).endswith("/socket-wrench-10mm.stl")
    assert slugify("M10 washer.stl"[:-4]) == "m10-washer" and slugify(" Ümlaut  (v2).STL"[:-4]) == "mlaut-v2"


def test_candidate_files_keep_fetchable_stls_under_the_size_limit():
    assert candidate_files(ITEM, 4_000_000) == [OLD_LAYOUT]
    assert candidate_files(ITEM, 100_000) == []


def reachable() -> bool:
    try:
        socket.create_connection(("api.printables.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


@pytest.mark.slow
def test_fetch_downloads_closed_cc_models_with_attribution(tmp_path):
    if not reachable():
        pytest.skip("api.printables.com unreachable")
    kept = fetch(tmp_path, FetchConfig(categories=(CATEGORIES["mechanical-parts"], CATEGORIES["tools"]), count=1))
    assert [model["category"] for model in kept] == ["51", "49"] and kept[0]["id"] != kept[1]["id"]
    assert json.loads((tmp_path / "manifest.json").read_text()) == kept
    model = kept[0]
    assert model["license"].startswith("Creative Commons") and model["author"] and model["url"].startswith("https://")
    assert (model["closed"], (tmp_path / model["file"]).exists(), (tmp_path / "manifest.json").exists()) == (
        True,
        True,
        True,
    )
    assert model["faces"] > 0 and model["volume_mm3"] > 0


def test_fetch_listed_checks_files_against_their_sha256(tmp_path):
    (tmp_path / "a.stl").write_bytes(b"solid a")
    record = {
        "file": "a.stl",
        "stl_url": "https://unused.invalid/a.stl",
        "bytes": 7,
        "sha256": sha256(tmp_path / "a.stl"),
    }
    assert fetch_listed([record], tmp_path) == [tmp_path / "a.stl"]
    (tmp_path / "a.stl").write_bytes(b"solid b")
    with pytest.raises(ValueError, match="does not match the manifest's sha256"):
        fetch_listed([record], tmp_path)


@pytest.mark.slow
def test_the_real_part_set_downloads_as_recorded(tmp_path):
    if not reachable():
        pytest.skip("api.printables.com unreachable")
    smallest = min(json.loads(REAL_PARTS.read_text()), key=lambda record: record["bytes"])
    (path,) = fetch_listed([smallest], tmp_path / "parts")
    assert (
        path.stat().st_size == smallest["bytes"] and smallest["closed"] and smallest["license"].startswith("Creative")
    )


def test_mesh_info_reports_an_open_mesh_without_repairing_it(tmp_path):
    """trimesh's split repairs open pieces by default, which needs networkx and would change the mesh."""
    box = trimesh.creation.box((10, 10, 10))
    box.update_faces([i != 0 for i in range(len(box.faces))])
    box.export(tmp_path / "open.stl")
    info = mesh_info(tmp_path / "open.stl")
    assert (info["closed"], info["bodies"], info["faces"], info["volume_mm3"]) == (False, 1, 11, None)
