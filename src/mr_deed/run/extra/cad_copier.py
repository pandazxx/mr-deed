"""cad-copier: rebuild an STL file as an editable parametric SolidCraft design (issue #19, milestone 2).

The agent drives `solidcraft-cli` through bash (config/extra/cad_copier.yaml gives it the workflow and the
script vocabulary). Every submission is checked by the host: the gatekeeper compares `<out_dir>/target.stl`
with the source and refuses a failing candidate with its report; see docs/design/3d_model_copier.md.
"""

import os
import shutil
from pathlib import Path

import typer

from mr_deed.agents import get_agent
from mr_deed.config import builtin_config_dir, get_config_from_spec
from mr_deed.environments import get_environment
from mr_deed.models import get_model
from mr_deed.models.utils.openai_multimodal import DEFAULT_MULTIMODAL_REGEX
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig, gatekeeper_tool
from mr_deed.utils.cad_snapshots import snapshot_tool
from mr_deed.utils.serialize import UNSET, recursive_merge

DEFAULT_CONFIG_FILE = builtin_config_dir / "extra" / "cad_copier.yaml"
DEFAULT_SKILLS_FILE = builtin_config_dir / "extra" / "cad_copier_skills.md"

app = typer.Typer(add_completion=False)


@app.command()
def main(
    stl: Path = typer.Option(..., "--stl", help="The STL file to reproduce", prompt=True),
    out_dir: Path = typer.Option(
        Path("cad_copier_out"), "-o", "--out-dir", help="Where the design, scripts, exports and trajectory go"
    ),
    model_name: str = typer.Option(
        os.getenv("MRDEED_MODEL_NAME"), "-m", "--model", help="Model name (defaults to MRDEED_MODEL_NAME env var)"
    ),
    config_spec: list[str] = typer.Option(
        [str(DEFAULT_CONFIG_FILE)], "-c", "--config", help="Path to config files, filenames, or key-value pairs"
    ),
    cost_limit: float | None = typer.Option(None, "-l", "--cost-limit", help="Cost limit. Set to 0 to disable."),
    iou_min: float = typer.Option(GatekeeperConfig.iou_min, help="Volumetric IoU the candidate must reach"),
    max_deviation_mm: float = typer.Option(
        GatekeeperConfig.max_deviation_mm, help="Largest allowed surface deviation in mm"
    ),
    snapshots: bool = typer.Option(
        True, help="Offer the snapshot_models tool (rendered views as images; needs a vision-capable model)"
    ),
    check_design: bool = typer.Option(
        True, help="Refuse candidates whose design holds mesh features (the imported source or its conversion)"
    ),
    skills: Path = typer.Option(
        DEFAULT_SKILLS_FILE, help="Modelling hints rendered into the system prompt (`{{ skills }}`; see issue #29)"
    ),
):
    """Returns the agent (its last message holds exit_status and submission)."""
    if (snapshots or check_design) and shutil.which("solidcraft-cli") is None:
        raise typer.BadParameter(
            "solidcraft-cli is not on PATH: the copier models in SolidCraft through it, and the pictures and the "
            "design check run it on this host. Install the release binary from "
            "https://github.com/tangency-labs/solidcraft/releases (solidcraft-cli-<version>-linux-x86_64.tar.gz, "
            "see the Dockerfile in docs/design/3d_model_copier.md) somewhere on PATH"
        )
    stl, out_dir = stl.resolve(), out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    config = recursive_merge(
        *[get_config_from_spec(spec) for spec in config_spec],
        {
            "agent": {
                "cost_limit": cost_limit if cost_limit is not None else UNSET,
                "output_path": out_dir / "cad_copier.traj.json",
            },
            "model": {
                "model_name": model_name or UNSET,
                "multimodal_regex": DEFAULT_MULTIMODAL_REGEX if snapshots else UNSET,
            },
            "environment": {"cwd": str(out_dir)},
        },
    )
    gatekeeper = GatekeeperConfig(iou_min=iou_min, max_deviation_mm=max_deviation_mm)
    candidate = out_dir / "target.stl"
    tools = [gatekeeper_tool(stl, gatekeeper)] + ([snapshot_tool(stl, candidate, out_dir)] if snapshots else [])
    agent = get_agent(
        get_model(config=config.get("model", {})),
        get_environment(config.get("environment", {}), default_type="local"),
        config.get("agent", {})
        | {
            "tools": tools,
            "source": stl,
            "candidate": candidate,
            "design": out_dir / "target.sc" if check_design else None,
            "gatekeeper": gatekeeper,
        },
        default_type="cad_copier",
    )
    result = agent.run(
        str(stl),
        stl=str(stl),
        out_dir=str(out_dir),
        candidate=str(candidate),
        iou_min=iou_min,
        max_deviation_mm=max_deviation_mm,
        snapshots=snapshots,
        skills=skills.read_text().strip(),
    )
    print(result.get("submission") or f"(no submission; exit_status={result.get('exit_status')})")
    return agent


if __name__ == "__main__":
    app()
