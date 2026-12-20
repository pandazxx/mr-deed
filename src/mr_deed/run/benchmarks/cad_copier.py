"""Run the cad-copier on a set of STL files and record pass rate, steps and cost per part
(docs/design/3d_model_copier.md, milestones 2 and 3). The set is the synthetic parts
(`mr_deed.run.benchmarks.utils.cad_parts`), STL files given with `--stl`, or popular mechanical models
fetched from printables.com with `--printables` (`mr_deed.run.benchmarks.utils.printables`), the fixed real-part
set with `--real`, or synthetic parts with random dimensions with `--random`. Each part gets
its own directory under the output directory with the source STL, the agent's files and its trajectory."""

import json
import os
from functools import partial
from pathlib import Path

import typer

from mr_deed.config import builtin_config_dir
from mr_deed.run.benchmarks.utils.cad_parts import PARTS, random_set
from mr_deed.run.benchmarks.utils.printables import CATEGORIES, FetchConfig, fetch, fetch_listed
from mr_deed.run.extra.cad_copier import main as run_copier
from mr_deed.utils.cad_backends import BACKENDS
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig

REAL_PARTS = builtin_config_dir / "extra" / "cad_copier_real_parts.json"
"""The fixed real-part set (Printables models, checked by sha256), for numbers comparable across runs."""

app = typer.Typer(add_completion=False)


@app.command()
def main(
    out_dir: Path = typer.Option(Path("cad_copier_bench"), "-o", "--out-dir", help="One subdirectory per part"),
    parts: list[str] = typer.Option([], "--part", help="Synthetic part names to run (default: every part)"),
    stl: list[Path] = typer.Option([], "--stl", help="STL files to run instead of the synthetic parts"),
    printables: int = typer.Option(
        0, "--printables", help="Fetch this many popular Printables models per category (into <out-dir>/printables)"
    ),
    printables_category: list[str] = typer.Option(
        ["mechanical-parts"], help=f"Printables categories for --printables: {', '.join(CATEGORIES)} or an id"
    ),
    fetch_only: bool = typer.Option(False, "--fetch-only", help="With --printables: download and stop"),
    real: bool = typer.Option(False, "--real", help="Run the fixed real-part set (into <out-dir>/real_parts)"),
    random: int = typer.Option(0, "--random", help="Run this many synthetic parts with random dimensions"),
    seed: int = typer.Option(0, help="With --random: the seed of the dimensions"),
    model_name: str = typer.Option(
        os.getenv("MRDEED_MODEL_NAME"), "-m", "--model", help="Model name (defaults to MRDEED_MODEL_NAME env var)"
    ),
    backend: str = typer.Option("solidcraft", help=f"The CAD tool the model writes for: {', '.join(BACKENDS)}"),
    config_spec: list[str] = typer.Option(
        [], "-c", "--config", help="Config files, filenames or key-value pairs, merged on top of the backend's config"
    ),
    cost_limit: float | None = typer.Option(None, "-l", "--cost-limit", help="Cost limit per part"),
    iou_min: float = typer.Option(GatekeeperConfig.iou_min, help="Volumetric IoU the candidate must reach"),
    max_deviation_mm: float = typer.Option(
        GatekeeperConfig.max_deviation_mm, help="Largest allowed surface deviation in mm"
    ),
    snapshots: bool = typer.Option(True, help="Offer the snapshot_models tool (needs a vision-capable model)"),
    check_design: bool = typer.Option(True, help="Refuse candidates not built from parametric features"),
    skills: Path | None = typer.Option(None, help="Modelling hints for the system prompt (default: the backend's)"),
    workflow: Path | None = typer.Option(None, help="Workflow steps for the system prompt (default: the backend's)"),
) -> dict:
    if unknown := set(parts) - {part.name for part in PARTS}:
        raise typer.BadParameter(f"Unknown parts {sorted(unknown)}; available: {[part.name for part in PARTS]}")
    if printables:
        categories = tuple(CATEGORIES.get(category, category) for category in printables_category)
        fetched = fetch(out_dir / "printables", FetchConfig(categories=categories, count=printables))
        stl = [*stl, *(out_dir / "printables" / model["file"] for model in fetched)]
        if fetch_only:
            return {}
    if real:
        stl = [*stl, *fetch_listed(json.loads(REAL_PARTS.read_text()), out_dir / "real_parts")]
    chosen = [part for part in PARTS if not parts or part.name in parts]
    instances = [] if stl else random_set(seed, random, chosen) if random else [(p.name, p, {}) for p in chosen]
    # each job's source STL given the job's directory: a file used in place, or a synthetic part written there
    sources = {path.stem: lambda _, path=path: path for path in stl} | {
        name: partial(part.write, **overrides) for name, part, overrides in instances
    }
    dimensions = {name: overrides for name, _, overrides in instances if overrides}
    results = {}
    for name, source in sources.items():
        part_dir = out_dir / name
        part_dir.mkdir(parents=True, exist_ok=True)
        agent = run_copier(
            stl=source(part_dir),
            out_dir=part_dir,
            model_name=model_name,
            backend=backend,
            config_spec=config_spec,
            cost_limit=cost_limit,
            iou_min=iou_min,
            max_deviation_mm=max_deviation_mm,
            snapshots=snapshots,
            check_design=check_design,
            skills=skills,
            workflow=workflow,
        )
        results[name] = summary(agent) | ({"dimensions": dimensions[name]} if name in dimensions else {})
        (out_dir / "results.json").write_text(json.dumps(results, indent=2))
    passed = sum(result["passed"] for result in results.values())
    print(json.dumps(results, indent=2))
    print(f"{passed}/{len(results)} parts passed, total cost {sum(r['cost'] for r in results.values()):.2f}")
    return results


def summary(agent) -> dict:
    return {
        "passed": agent.passed,
        "best_iou": agent.best_iou,
        "exit_status": agent.messages[-1].get("extra", {}).get("exit_status", ""),
        "steps": agent.n_calls,
        "cost": agent.cost,
    }


if __name__ == "__main__":
    app()
