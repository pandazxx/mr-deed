"""Rendered views of STL files for the copier: pictures a multimodal model can look at where the face
summary only says "many small faces". Rendering is SolidCraft's headless `snapshot` (a software GPU is
enough); the pictures go into the observation as multimodal tags, which the model class expands into
image content when its `multimodal_regex` is set (see `mr_deed.models.utils.openai_multimodal`).
"""

import base64
import subprocess
from pathlib import Path

from mr_deed import Tool

VIEWS = ("iso", "top", "front", "right", "back", "bottom", "left")
IMAGE_TAG = (
    "<MRDEED_MULTIMODAL_CONTENT><CONTENT_TYPE>image_url</CONTENT_TYPE>"
    "data:image/png;base64,{}</MRDEED_MULTIMODAL_CONTENT>"
)


def render(stl: Path, png: Path, view: str, width: int = 640, height: int = 400) -> Path:
    command = ["solidcraft-cli", "snapshot", str(stl), "--out", str(png), "--view", view, "--no-grid", "--no-axes"]
    subprocess.run([*command, "--width", str(width), "--height", str(height)], check=True, capture_output=True)
    return png


def image(png: Path) -> str:
    return IMAGE_TAG.format(base64.b64encode(png.read_bytes()).decode())


def snapshot_tool(source: Path, candidate: Path, out_dir: Path) -> Tool:
    """Host tool that renders the source STL, and on request the candidate, from standard views."""

    def handler(arguments: dict) -> dict:
        models = {"source": source} | ({"candidate": candidate} if arguments.get("candidate") else {})
        lines = []
        for name, stl in models.items():
            if not stl.exists():
                lines.append(f"{name}: no file at {stl}")
                continue
            for view in arguments.get("views") or ["iso", "top", "front"]:
                png = render(stl, out_dir / f"{name}_{view}.png", view)
                lines.append(f"{name}, {view} view ({png.name}):\n{image(png)}")
        return {"output": "\n".join(lines)}

    return Tool(
        name="snapshot_models",
        description=(
            "Render the source part (and, with candidate: true, your current candidate) from standard views and "
            "show the pictures. Use it once after the face summary to see what the features are, and after a "
            "failed gate with candidate: true to compare the two shapes. Pictures are expensive: a few views, "
            "a few calls."
        ),
        parameters={
            "type": "object",
            "properties": {
                "views": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(VIEWS)},
                    "description": "Views to render (default: iso, top, front)",
                },
                "candidate": {"type": "boolean", "description": "Also render the current candidate STL"},
            },
        },
        handler=handler,
    )
