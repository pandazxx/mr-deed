"""Run the cad-copier on the synthetic parts (`mr_deed.run.benchmarks.utils.cad_parts`) and record pass
rate, steps and cost per part (docs/design/3d_model_copier.md, milestone 2). Each part gets its own
directory under the output directory with the source STL, the agent's files and its trajectory."""

import json
import os
from pathlib import Path

import typer

from mr_deed.run.benchmarks.utils.cad_parts import PARTS
from mr_deed.run.extra.cad_copier import DEFAULT_CONFIG_FILE
from mr_deed.run.extra.cad_copier import main as run_copier
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig

app = typer.Typer(add_completion=False)


@app.command()
def main(
    out_dir: Path = typer.Option(Path("cad_copier_bench"), "-o", "--out-dir", help="One subdirectory per part"),
    parts: list[str] = typer.Option([], "--part", help="Part names to run (default: every part)"),
    model_name: str = typer.Option(
        os.getenv("MRDEED_MODEL_NAME"), "-m", "--model", help="Model name (defaults to MRDEED_MODEL_NAME env var)"
    ),
    config_spec: list[str] = typer.Option(
        [str(DEFAULT_CONFIG_FILE)], "-c", "--config", help="Path to config files, filenames, or key-value pairs"
    ),
    cost_limit: float | None = typer.Option(None, "-l", "--cost-limit", help="Cost limit per part"),
    iou_min: float = typer.Option(GatekeeperConfig.iou_min, help="Volumetric IoU the candidate must reach"),
    max_deviation_mm: float = typer.Option(
        GatekeeperConfig.max_deviation_mm, help="Largest allowed surface deviation in mm"
    ),
) -> dict:
    if unknown := set(parts) - {part.name for part in PARTS}:
        raise typer.BadParameter(f"Unknown parts {sorted(unknown)}; available: {[part.name for part in PARTS]}")
    results = {}
    for part in [part for part in PARTS if not parts or part.name in parts]:
        part_dir = out_dir / part.name
        part_dir.mkdir(parents=True, exist_ok=True)
        agent = run_copier(
            stl=part.write(part_dir),
            out_dir=part_dir,
            model_name=model_name,
            config_spec=config_spec,
            cost_limit=cost_limit,
            iou_min=iou_min,
            max_deviation_mm=max_deviation_mm,
        )
        exit_status = agent.messages[-1].get("extra", {}).get("exit_status", "")
        # the agent cannot submit without a passing gate, so a submission is a pass
        results[part.name] = {
            "passed": exit_status == "Submitted",
            "exit_status": exit_status,
            "steps": agent.n_calls,
            "cost": agent.cost,
        }
        (out_dir / "results.json").write_text(json.dumps(results, indent=2))
    passed = sum(result["passed"] for result in results.values())
    print(json.dumps(results, indent=2))
    print(f"{passed}/{len(results)} parts passed, total cost {sum(r['cost'] for r in results.values()):.2f}")
    return results


if __name__ == "__main__":
    app()
