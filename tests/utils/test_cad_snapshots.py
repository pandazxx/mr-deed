import shutil

import pytest

pytest.importorskip("trimesh")

from mr_deed.models.utils.openai_multimodal import DEFAULT_MULTIMODAL_REGEX, _expand_content_string  # noqa: E402
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.utils.cad_snapshots import image, render, snapshot_tool  # noqa: E402


def test_image_tag_expands_to_image_content(tmp_path):
    png = tmp_path / "pixel.png"
    png.write_bytes(bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 8)
    (part,) = _expand_content_string(content=image(png), pattern=DEFAULT_MULTIMODAL_REGEX)
    assert part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/png;base64,iVBORw0KGgo")


@pytest.mark.skipif(shutil.which("solidcraft-cli") is None, reason="needs solidcraft-cli")
def test_tool_renders_source_views_and_reports_a_missing_candidate(tmp_path):
    source = PARTS[0].write(tmp_path)
    assert render(source, tmp_path / "iso.png", "iso").read_bytes()[:8] == bytes.fromhex("89504e470d0a1a0a")
    tool = snapshot_tool(source, tmp_path / "target.stl", tmp_path)
    output = tool.handler({"views": ["iso", "top"], "candidate": True})["output"]
    assert output.count("<MRDEED_MULTIMODAL_CONTENT>") == 2 and "source, top view (source_top.png)" in output
    assert output.rstrip().endswith(f"candidate: no file at {tmp_path / 'target.stl'}")
    assert (tmp_path / "source_iso.png").stat().st_size > 1000
