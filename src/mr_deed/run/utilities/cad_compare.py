"""Compare a candidate STL against a source STL with the 3d-model copier's gatekeeper
(`mr_deed.utils.cad_gatekeeper`) and print the report as JSON. Exits with 1 when the candidate fails."""

import json
from pathlib import Path

import typer

from mr_deed.utils.cad_gatekeeper import GatekeeperConfig, compare

app = typer.Typer(add_completion=False)


@app.command()
def main(
    source: Path = typer.Argument(..., help="The STL to reproduce"),
    candidate: Path = typer.Argument(..., help="The STL exported from the rebuilt CAD model"),
    iou_min: float = typer.Option(GatekeeperConfig.iou_min, help="Volumetric IoU the candidate must reach"),
    max_deviation_mm: float = typer.Option(
        GatekeeperConfig.max_deviation_mm, help="Largest allowed surface deviation in mm"
    ),
) -> None:
    report = compare(source, candidate, GatekeeperConfig(iou_min=iou_min, max_deviation_mm=max_deviation_mm))
    print(json.dumps(report, indent=1))
    raise typer.Exit(0 if report["passed"] else 1)


if __name__ == "__main__":
    app()
