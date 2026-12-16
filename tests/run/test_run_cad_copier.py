"""The cad-copier run script and benchmark, driven by a deterministic toolcall model configured through a
config file (`model_class`), so no SolidCraft and no patching is needed. The model only submits; the host
gate judges the STL already waiting at the candidate path."""

import json

import pytest
import typer
import yaml

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

from mr_deed.models.test_models import make_toolcall_output  # noqa: E402
from mr_deed.run.benchmarks.cad_copier import main as bench  # noqa: E402
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.run.extra.cad_copier import DEFAULT_CONFIG_FILE, main  # noqa: E402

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
    agent = main(
        stl=part.write(tmp_path),
        out_dir=tmp_path / "out",
        model_name="test-model",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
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
    assert str(part.write(tmp_path)) in instance
    assert json.loads((tmp_path / "out" / "cad_copier.traj.json").read_text())["info"]["exit_status"] == "Submitted"


def test_benchmark_records_pass_rate_steps_and_cost(tmp_path):
    part = PARTS[0]
    export_candidate(part, tmp_path / "bench" / part.name)
    results = bench(
        out_dir=tmp_path / "bench",
        parts=[part.name],
        stl=[],
        printables=0,
        fetch_only=False,
        model_name="test-model",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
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
            fetch_only=False,
            model_name="test-model",
            config_spec=[],
            cost_limit=None,
            snapshots=False,
            check_design=False,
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
        fetch_only=False,
        model_name="test-model",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
        snapshots=False,
        check_design=False,
    )
    assert list(results) == [source.stem] and results[source.stem]["passed"]
    assert (tmp_path / "bench" / source.stem / "cad_copier.traj.json").exists()
