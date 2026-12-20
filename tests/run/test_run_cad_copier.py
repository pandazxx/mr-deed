"""The cad-copier run script and benchmark, driven by a deterministic toolcall model configured through a
config file (`model_class`), so no SolidCraft and no patching is needed. The model only submits; the host
gate judges the STL already waiting at the candidate path."""

import json
import os
import random
import shutil
import subprocess
import sys

import pytest
import typer
import yaml

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

from mr_deed.models.test_models import make_toolcall_output  # noqa: E402
from mr_deed.run.benchmarks.cad_copier import main as bench  # noqa: E402
from mr_deed.run.benchmarks.utils.cad_parts import PARTS, random_set, sample, topology  # noqa: E402
from mr_deed.run.extra.cad_copier import DEFAULT_CONFIG_FILE, DEFAULT_SKILLS_FILE, main  # noqa: E402
from mr_deed.utils.cad_backends import BACKENDS  # noqa: E402

SUBMIT = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nrebuilt as target.sc\nEOF"


def model_config(tmp_path) -> str:
    """Config file for a DeterministicToolcallModel that submits right away."""
    call = {
        "id": "call_0",
        "type": "function",
        "function": {"name": "bash", "arguments": json.dumps({"command": SUBMIT})},
    }
    output = make_toolcall_output("done", [call], [{"name": "bash", "command": SUBMIT, "tool_call_id": "call_0"}])
    path = tmp_path / "model.yaml"
    path.write_text(
        yaml.safe_dump(
            {"model": {"model_class": "mr_deed.models.test_models.DeterministicToolcallModel", "outputs": [output]}}
        )
    )
    return str(path)


def export_candidate(part, out_dir):
    """What the agent would have exported: the part at another tessellation, at the gate's path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    part.mesh(sections=48).export(out_dir / "target.stl")


def test_run_script_rebuilds_and_submits(tmp_path):
    part = PARTS[0]
    export_candidate(part, tmp_path / "out")
    (tmp_path / "workflow.md").write_text(
        "0. Submit first: `solidcraft-cli eval {{ stl }}`{% if snapshots %}, look{% else %}, no pictures{% endif %}.\n"
    )
    agent = main(
        stl=part.write(tmp_path),
        out_dir=tmp_path / "out",
        model_name="test-model",
        backend="solidcraft",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
        skills=DEFAULT_SKILLS_FILE,
        workflow=(tmp_path / "workflow.md"),
    )
    exit_record = agent.messages[-1]["extra"]
    assert (exit_record["exit_status"], exit_record["submission"], agent.passed) == (
        "Submitted",
        "rebuilt as target.sc\n",
        True,
    )
    assert exit_record["gate"]["iou"] > 0.995
    system, instance = (m["content"] for m in agent.messages[:2])
    assert str(tmp_path / "out" / "target.stl") in system and "compare_models" in system and "0.995" in system
    assert f"## Modelling hints\n\n{DEFAULT_SKILLS_FILE.read_text().strip()}\n\n## SolidCraft" in system
    # the workflow is a template of its own: its variables and conditions render with the prompt's
    assert (
        f"## Workflow\n\n0. Submit first: `solidcraft-cli eval {part.write(tmp_path)}`, no pictures.\n\n## Modelling"
        in system
    )
    assert str(part.write(tmp_path)) in instance
    assert json.loads((tmp_path / "out" / "cad_copier.traj.json").read_text())["info"]["exit_status"] == "Submitted"


def test_the_openscad_backend_swaps_prompt_design_file_and_hints(tmp_path):
    """`--backend openscad` teaches OpenSCAD, reads `target.scad` and its own hints; `-c` merges on top. The
    design check runs openscad on this host, so without it the run script refuses to start."""
    part = PARTS[0]
    export_candidate(part, tmp_path / "out")
    run = lambda check_design: main(  # noqa: E731
        stl=part.write(tmp_path),
        out_dir=tmp_path / "out",
        model_name="test-model",
        backend="openscad",
        config_spec=[model_config(tmp_path), "agent.step_limit=1"],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=check_design,
        skills=None,
        workflow=None,
    )
    if shutil.which("openscad") is None:
        with pytest.raises(typer.BadParameter, match="openscad is not on PATH"):
            run(True)
    agent = run(shutil.which("openscad") is not None)
    system = agent.messages[0]["content"]
    assert "openscad --backend=manifold" in system and "target.scad" in system and "solidcraft" not in system.lower()
    assert (
        f"## Workflow\n\n0. Preflight and face summary in one command: `mini-extra cad-faces {part.write(tmp_path)}`"
        in system
    )
    assert BACKENDS["openscad"].skills.read_text().strip() in system and "snapshot_models" not in system
    assert (agent.design_check, agent.config.step_limit) == (BACKENDS["openscad"].check, 1)
    if agent.design:  # openscad on PATH: the check refuses the submission (no target.scad), the step limit ends the run
        assert agent.design == tmp_path / "out" / "target.scad"
        refused = next(m["content"] for m in agent.messages if m.get("role") == "tool")
        assert "no design at" in refused and "OpenSCAD" in refused
        assert agent.messages[-1]["extra"]["exit_status"] == "LimitsExceeded" and not agent.passed
    else:
        assert agent.messages[-1]["extra"]["exit_status"] == "Submitted" and agent.passed
    with pytest.raises(typer.BadParameter, match="Unknown backend"):
        main(
            stl=part.write(tmp_path),
            out_dir=tmp_path / "out",
            model_name="test-model",
            backend="freecad",
            config_spec=[],
            cost_limit=None,
            iou_min=0.995,
            max_deviation_mm=0.1,
            snapshots=False,
            check_design=True,
            skills=None,
            workflow=None,
        )


def test_benchmark_records_pass_rate_steps_and_cost(tmp_path):
    part = PARTS[0]
    export_candidate(part, tmp_path / "bench" / part.name)
    results = bench(
        out_dir=tmp_path / "bench",
        parts=[part.name],
        stl=[],
        printables=0,
        printables_category=[],
        fetch_only=False,
        real=False,
        random=0,
        seed=0,
        model_name="test-model",
        backend="solidcraft",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
        skills=DEFAULT_SKILLS_FILE,
        workflow=None,
    )
    assert json.loads((tmp_path / "bench" / "results.json").read_text()) == results
    assert results[part.name].pop("best_iou") > 0.995
    assert results == {part.name: {"passed": True, "exit_status": "Submitted", "steps": 1, "cost": 1.0}}
    assert (tmp_path / "bench" / part.name / f"{part.name}.stl").exists()


def test_benchmark_refuses_unknown_parts(tmp_path):
    with pytest.raises(typer.BadParameter, match="no_such_part"):
        bench(
            out_dir=tmp_path,
            parts=["no_such_part"],
            stl=[],
            printables=0,
            printables_category=[],
            fetch_only=False,
            real=False,
            random=0,
            seed=0,
            model_name="test-model",
            backend="solidcraft",
            config_spec=[],
            cost_limit=None,
            snapshots=False,
            check_design=False,
            skills=DEFAULT_SKILLS_FILE,
            workflow=None,
        )


def test_benchmark_runs_on_given_stl_files(tmp_path):
    """`--stl` replaces the synthetic parts: results are keyed by file stem and the files are used in place."""
    part = PARTS[0]
    source = part.write(tmp_path)
    export_candidate(part, tmp_path / "bench" / source.stem)
    results = bench(
        out_dir=tmp_path / "bench",
        parts=[],
        stl=[source],
        printables=0,
        printables_category=[],
        fetch_only=False,
        real=False,
        random=0,
        seed=0,
        model_name="test-model",
        backend="solidcraft",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
        skills=DEFAULT_SKILLS_FILE,
        workflow=None,
    )
    assert list(results) == [source.stem] and results[source.stem]["passed"]
    assert (tmp_path / "bench" / source.stem / "cad_copier.traj.json").exists()


def test_random_sets_are_seeded_and_keep_each_shape_intact():
    instances = random_set(3, 2 * len(PARTS))
    assert [(name, o) for name, _, o in instances] == [(name, o) for name, _, o in random_set(3, 2 * len(PARTS))]
    assert [o for *_, o in instances] != [o for *_, o in random_set(4, 2 * len(PARTS))]
    assert [part for _, part, _ in instances] == PARTS + PARTS
    for _, part, overrides in instances:
        assert topology(part.mesh(**overrides)) == topology(part.mesh()) and overrides != part.defaults
        assert all(value % 0.5 == 0 for value in overrides.values())


def test_benchmark_runs_random_dimensions_with_given_skills(tmp_path):
    """`--random` writes each sampled part as the source and records its dimensions; `--skills` reaches the prompt."""
    instances = random_set(7, 2, [PARTS[0]])
    for name, part, overrides in instances:
        (tmp_path / "bench" / name).mkdir(parents=True)
        part.mesh(48, **overrides).export(tmp_path / "bench" / name / "target.stl")
    (tmp_path / "skills.md").write_text("- hint under test\n")
    results = bench(
        out_dir=tmp_path / "bench",
        parts=[PARTS[0].name],
        stl=[],
        printables=0,
        printables_category=[],
        fetch_only=False,
        real=False,
        random=2,
        seed=7,
        model_name="test-model",
        backend="solidcraft",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
        skills=tmp_path / "skills.md",
        workflow=None,
    )
    assert {name: (r["passed"], r["dimensions"]) for name, r in results.items()} == {
        name: (True, overrides) for name, _, overrides in instances
    }
    trajectory = json.loads((tmp_path / "bench" / instances[0][0] / "cad_copier.traj.json").read_text())
    assert "## Modelling hints\n\n- hint under test\n\n" in trajectory["messages"][0]["content"]


def test_sampling_gives_up_with_a_clear_error_instead_of_hanging():
    with pytest.raises(ValueError, match="no draw of plate_with_holes kept its topology in 0 tries"):
        sample(PARTS[0], random.Random(0), tries=0)


def test_run_script_stops_early_without_solidcraft_cli(tmp_path):
    """Without solidcraft-cli the model spends its steps searching the disk for it; refuse to start instead."""
    stl = PARTS[0].write(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != "PATH"} | {"PATH": str(tmp_path)}
    command = [sys.executable, "-m", "mr_deed.run.extra.cad_copier", "--stl", str(stl), "-o", str(tmp_path / "out")]
    result = subprocess.run([*command, "-m", "test-model"], capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "solidcraft-cli is not on PATH" in result.stdout + result.stderr
    assert not (tmp_path / "out" / "cad_copier.traj.json").exists()
