#!/usr/bin/env python3

"""This is the central entry point to the mini-extra script. Use subcommands
to invoke other command line utilities like running on benchmarks, editing config,
inspecting trajectories, etc.
"""

import sys
from importlib import import_module

from rich.console import Console

subcommands = [
    ("mr_deed.run.utilities.config", ["config"], "Manage the global config file"),
    ("mr_deed.run.utilities.inspector", ["inspect", "i", "inspector"], "Run inspector (browse trajectories)"),
    ("mr_deed.run.benchmarks.swebench", ["swebench"], "Evaluate on SWE-bench (batch mode)"),
    ("mr_deed.run.benchmarks.swebench_single", ["swebench-single"], "Evaluate on SWE-bench (single instance)"),
    ("mr_deed.run.benchmarks.programbench", ["programbench"], "Run on ProgramBench (batch mode)"),
    (
        "mr_deed.run.utilities.cad_compare",
        ["cad-compare"],
        "Compare a candidate STL against a source STL (copier gatekeeper)",
    ),
    (
        "mr_deed.run.utilities.cad_faces",
        ["cad-faces"],
        "Summarize the faces of an STL or of a SolidCraft model.faces result",
    ),
    ("mr_deed.run.extra.cad_copier", ["cad-copier"], "Rebuild an STL as a parametric SolidCraft or OpenSCAD design"),
    ("mr_deed.run.benchmarks.cad_copier", ["cad-copier-bench"], "Run the cad-copier on synthetic or real parts"),
    (
        "mr_deed.run.benchmarks.cad_copier_gepa",
        ["cad-copier-gepa"],
        "Optimize the cad-copier's modelling hints with GEPA (needs mr-deed[gepa])",
    ),
]


def get_docstring() -> str:
    lines = [
        "This is the [yellow]central entry point for all extra commands[/yellow] from mr-deed.",
        "",
        "Available sub-commands:",
        "",
    ]
    for _, aliases, description in subcommands:
        alias_text = " or ".join(f"[bold green]{alias}[/bold green]" for alias in aliases)
        lines.append(f"  {alias_text}: {description}")
    return "\n".join(lines)


def main():
    args = sys.argv[1:]

    if len(args) == 0 or len(args) == 1 and args[0] in ["-h", "--help"]:
        return Console().print(get_docstring())

    for module_path, aliases, _ in subcommands:
        if args[0] in aliases:
            return import_module(module_path).app(args[1:], prog_name=f"mini-extra {aliases[0]}")

    return Console().print(get_docstring())


if __name__ == "__main__":
    main()
