"""The cad-copier run script and benchmark, driven by a deterministic toolcall model configured through a
config file (`model_class`), so no SolidCraft and no patching is needed."""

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


def model_config(tmp_path, candidate: str) -> str:
    """Config file for a DeterministicToolcallModel that compares `candidate` and then submits."""
    steps = [("compare_models", {"candidate": candidate}), ("bash", {"command": SUBMIT})]
    outputs = []
    for i, (name, args) in enumerate(steps):
        call = {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        action = {"name": name, "arguments": args, "tool_call_id": f"call_{i}"}
        outputs.append(make_toolcall_output(f"step {i}", [call], [action | args if name == "bash" else action]))
    path = tmp_path / "model.yaml"
    path.write_text(
        yaml.safe_dump(
            {"model": {"model_class": "mr_deed.models.test_models.DeterministicToolcallModel", "outputs": outputs}}
        )
    )
    return str(path)


def test_run_script_rebuilds_and_submits(tmp_path):
    part = PARTS[0]
    (tmp_path / "candidate").mkdir()
    agent = main(
        stl=part.write(tmp_path),
        out_dir=tmp_path / "out",
        model_name="test-model",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path, str(part.write(tmp_path / "candidate", 48)))],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
    )
    exit_record = agent.messages[-1]["extra"]
    assert (exit_record["exit_status"], exit_record["submission"]) == ("Submitted", "rebuilt as target.sc\n")
    system, instance = (m["content"] for m in agent.messages[:2])
    assert str(tmp_path / "out") in system and "compare_models" in system and "0.995" in system
    assert str(part.write(tmp_path)) in instance
    assert json.loads((tmp_path / "out" / "cad_copier.traj.json").read_text())["info"]["exit_status"] == "Submitted"


def test_benchmark_records_pass_rate_steps_and_cost(tmp_path):
    part = PARTS[0]
    (tmp_path / "candidate").mkdir()
    results = bench(
        out_dir=tmp_path / "bench",
        parts=[part.name],
        model_name="test-model",
        config_spec=[str(DEFAULT_CONFIG_FILE), model_config(tmp_path, str(part.write(tmp_path / "candidate", 48)))],
        cost_limit=10.0,
        iou_min=0.995,
        max_deviation_mm=0.1,
    )
    assert results == {part.name: {"passed": True, "exit_status": "Submitted", "steps": 2, "cost": 2.0}}
    assert json.loads((tmp_path / "bench" / "results.json").read_text()) == results
    assert (tmp_path / "bench" / part.name / f"{part.name}.stl").exists()


def test_benchmark_refuses_unknown_parts(tmp_path):
    with pytest.raises(typer.BadParameter, match="no_such_part"):
        bench(out_dir=tmp_path, parts=["no_such_part"], model_name="test-model", config_spec=[], cost_limit=None)
