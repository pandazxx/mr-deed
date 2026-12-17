"""The GEPA adapter for the copier's modelling hints (issue #29): feedback from a recorded trajectory, the
score, rollouts with a deterministic task model configured through a config file (no patching), and one
small optimization end to end with a scripted reflection function."""

import json
from pathlib import Path

import pytest
import typer
import yaml

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")
gepa = pytest.importorskip("gepa")

from mr_deed.config import get_config_from_spec  # noqa: E402
from mr_deed.models import get_model  # noqa: E402
from mr_deed.models.test_models import make_toolcall_output  # noqa: E402
from mr_deed.run.benchmarks.cad_copier_gepa import (  # noqa: E402
    PASS_BONUS,
    REFLECTION_TEMPLATE,
    SKILLS,
    CadCopierAdapter,
    ReflectionLM,
    Task,
    datasets,
    feedback,
    gate_reports,
    main,
    score,
)
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.run.extra.cad_copier import DEFAULT_CONFIG_FILE  # noqa: E402
from mr_deed.utils.serialize import recursive_merge  # noqa: E402

FIXTURE = Path(__file__).parents[1] / "test_data" / "cad_copier_gave_up.traj.json"


def test_feedback_reads_gate_reports_nudges_pictures_and_give_up():
    trajectory = json.loads(FIXTURE.read_text())
    assert [report["iou"] for report in gate_reports(trajectory["messages"])] == [
        0.33877,
        0.24551,
        0.61629,
        0.457,
        0.61629,
    ]
    text = feedback(trajectory)
    assert "passed: False; best IoU: 0.61629" in text
    assert "steps: 43 of 60; gate checks: 5; pictures taken: 1" in text
    assert "design-check refusals (not a parametric rebuild): 0" in text
    assert '"side": "only_in_source", "volume_mm3": 1969.886' in text
    assert "give-up text: FAILED: 420879_bracket-32x16 is a free-form" in text
    assert len(feedback(trajectory, chars=200)) == 200


def test_score_puts_any_pass_above_any_failure():
    assert score(True, 0.995) == pytest.approx(0.995 + PASS_BONUS)
    assert score(True, 0.99) > score(False, 1.0) > score(False, 0.6) > score(False, 0.0) == 0.0


def call(command: str, i: int) -> dict:
    tool_call = {
        "id": f"call_{i}",
        "type": "function",
        "function": {"name": "bash", "arguments": json.dumps({"command": command})},
    }
    return make_toolcall_output(None, [tool_call], [{"name": "bash", "command": command, "tool_call_id": f"call_{i}"}])


def model_config(tmp_path) -> str:
    """Exports the default plate_with_holes and submits; if the gate refuses, gives up."""
    export = "python3 -c \"from mr_deed.run.benchmarks.utils.cad_parts import PARTS; PARTS[0].mesh(48).export('target.stl')\""
    submit = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nrebuilt\nEOF"
    give_up = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nFAILED: the holes do not match\nEOF"
    path = tmp_path / "model.yaml"
    outputs = [call(export, 0), call(submit, 1), call(give_up, 2)]
    path.write_text(
        yaml.safe_dump(
            {"model": {"model_class": "mr_deed.models.test_models.DeterministicToolcallModel", "outputs": outputs}}
        )
    )
    return str(path)


def adapter(tmp_path) -> CadCopierAdapter:
    return CadCopierAdapter(
        tmp_path / "gepa_out",
        {
            "model_name": "test-model",
            "config_spec": [str(DEFAULT_CONFIG_FILE), model_config(tmp_path)],
            "cost_limit": None,
            "iou_min": 0.995,
            "max_deviation_mm": 0.1,
            "snapshots": False,
            "check_design": False,
        },
    )


PASSING = Task("plate", part=PARTS[0])
FAILING = Task("plate_big_holes", part=PARTS[0], overrides={"d": 10}, runs=2)


def test_adapter_scores_rollouts_and_builds_reflective_records(tmp_path):
    copier = adapter(tmp_path)
    batch = copier.evaluate([PASSING, FAILING], {SKILLS: "- hint under test"}, capture_traces=True)
    assert batch.scores[0] > 1.0 and 0.5 < batch.scores[1] < 0.995
    assert [len(runs) for runs in batch.trajectories] == [1, 2] and copier.task_cost == 2 + 2 * 3
    rollouts = sorted((tmp_path / "gepa_out" / "rollouts").iterdir())
    assert [path.name for path in rollouts] == ["00000_plate", "00001_plate_big_holes", "00002_plate_big_holes"]
    system = json.loads((rollouts[0] / "cad_copier.traj.json").read_text())["messages"][0]["content"]
    assert "## Modelling hints\n\n- hint under test\n" in system and "literally a box to fix" not in system
    records = copier.make_reflective_dataset({SKILLS: "x"}, batch, [SKILLS])[SKILLS]
    assert len(records) == 3 and records[0]["Inputs"] == "the STL of a synthetic plate with holes"
    assert "passed: True" in records[0]["Feedback"] and "passed: False" in records[1]["Feedback"]
    assert "give-up text: FAILED: the holes do not match" in records[1]["Feedback"]
    assert '"side": "only_in_' in records[1]["Feedback"]


def test_gepa_evolves_the_block_end_to_end(tmp_path):
    prompts = []

    def reflect(prompt: str) -> str:
        prompts.append(prompt)
        return "```\n- a rewritten hint\n```"

    result = gepa.optimize(
        seed_candidate={SKILLS: "- the seed hint"},
        trainset=[FAILING, PASSING],
        valset=[PASSING],
        adapter=adapter(tmp_path),
        reflection_lm=reflect,
        max_metric_calls=4,
        acceptance_criterion="improvement_or_equal",  # the scripted task model scores every block alike
        reflection_minibatch_size=1,
        perfect_score=1 + PASS_BONUS,
        reflection_prompt_template=REFLECTION_TEMPLATE,
        run_dir=str(tmp_path / "gepa_out" / "gepa"),
    )
    assert result.candidates[0] == {SKILLS: "- the seed hint"} and {SKILLS: "- a rewritten hint"} in result.candidates
    assert "- the seed hint" in prompts[0] and "give-up text: FAILED" in prompts[0] and "Modelling hints" in prompts[0]
    skills = {path.read_text() for path in (tmp_path / "gepa_out" / "rollouts").glob("*/skills.md")}
    assert skills == {"- the seed hint", "- a rewritten hint"}


@pytest.mark.parametrize(
    ("preset", "name", "cost_tracking", "kwargs"),
    [
        ("gepa_ollama", "ollama_chat/qwen3.6:35b", "ignore_errors", {"num_ctx": 32768}),
        ("gepa_openai_compatible", "openai/local", "ignore_errors", {}),
        ("gepa_claude", "anthropic/claude-sonnet-5-5", "default", {"max_tokens": 16384}),
    ],
)
def test_provider_presets_configure_task_and_reflection_models(preset, name, cost_tracking, kwargs):
    copier = recursive_merge(get_config_from_spec(DEFAULT_CONFIG_FILE), get_config_from_spec(preset))
    task = get_model(name, copier["model"])
    reflection = ReflectionLM(**get_config_from_spec(preset)["model"] | {"model_name": name})
    for model in (task, reflection):
        assert (model.config.model_name, model.config.cost_tracking) == (name, cost_tracking)
        assert {k: model.config.model_kwargs[k] for k in kwargs} == kwargs
    assert task.config.model_kwargs["max_tokens"] == 16384


def test_cli_refuses_to_run_without_a_reflection_model():
    with pytest.raises(typer.BadParameter, match="reflection-model"):
        main(task_model="ollama_chat/qwen3.8:27b", reflection_model=None)


def test_datasets_keep_held_out_shapes_out_of_training_and_in_a_small_validation_set():
    train, val = datasets(0, 20, 3, ["open_box", "t_slot_rail"], None)
    assert len(train) == 20 and {task.part.name for task in train}.isdisjoint({"open_box", "t_slot_rail"})
    assert [task.part.name for task in val] == ["t_slot_rail", "open_box", "plate_with_holes"]
    assert {task.name for task in train}.isdisjoint(task.name for task in val)
