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
    REFLECTION_TEMPLATES,
    SKILLS,
    WORKFLOW,
    CadCopierAdapter,
    ReflectionLM,
    Task,
    datasets,
    feedback,
    gate_reports,
    main,
    reflection_templates,
    score,
    split_real,
    workflow_problem,
)
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.run.extra.cad_copier import DEFAULT_CONFIG_FILE  # noqa: E402
from mr_deed.utils.cad_backends import BACKENDS  # noqa: E402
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
    give_up = (
        "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nFAILED: the holes of 777_secret-bracket do not match\nEOF"
    )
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
            "backend": "solidcraft",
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
    # the deterministic task model costs 1.0 per step: 2 steps for the pass, 3 for each give-up
    assert [len(runs) for runs in batch.trajectories] == [1, 2] and copier.task_cost == 2 + 2 * 3
    rollouts = sorted((tmp_path / "gepa_out" / "rollouts").iterdir())
    assert [path.name for path in rollouts] == ["00000_plate", "00001_plate_big_holes", "00002_plate_big_holes"]
    system = json.loads((rollouts[0] / "cad_copier.traj.json").read_text())["messages"][0]["content"]
    assert "## Modelling hints\n\n- hint under test\n" in system and "literally a box to fix" not in system
    records = copier.make_reflective_dataset({SKILLS: "x"}, batch, [SKILLS])[SKILLS]
    assert len(records) == 3 and records[0]["Inputs"] == "the STL of a synthetic plate with holes"
    assert "passed: True" in records[0]["Feedback"] and "passed: False" in records[1]["Feedback"]
    assert "give-up text: FAILED: the holes of 777_secret-bracket do not match" in records[1]["Feedback"]
    assert '"side": "only_in_' in records[1]["Feedback"]


SEED_WORKFLOW = BACKENDS["solidcraft"].workflow.read_text().strip()


def test_gepa_evolves_hints_and_workflow_in_turn(tmp_path):
    """Round robin over the two components; the workflow proposal drops a command and is rejected unrun."""
    prompts = []

    def reflect(prompt: str) -> str:
        prompts.append(prompt)
        rewritten = "- a rewritten hint" if "Modelling hints" in prompt else "1. Submit first, no preflight."
        return f"```\n{rewritten}\n```"

    settings = dict(
        seed_candidate={SKILLS: "- the seed hint", WORKFLOW: SEED_WORKFLOW},
        trainset=[FAILING, PASSING],
        valset=[PASSING],
        reflection_lm=reflect,
        max_metric_calls=6,
        acceptance_criterion="improvement_or_equal",  # the scripted task model scores every block alike
        reflection_minibatch_size=1,
        perfect_score=1 + PASS_BONUS,
        reflection_prompt_template=reflection_templates(
            get_config_from_spec(DEFAULT_CONFIG_FILE)["agent"], [SKILLS, WORKFLOW]
        ),
        run_dir=str(tmp_path / "gepa_out" / "gepa"),
    )
    result = gepa.optimize(adapter=adapter(tmp_path), **settings)
    assert result.candidates[0] == {SKILLS: "- the seed hint", WORKFLOW: SEED_WORKFLOW}
    assert {SKILLS: "- a rewritten hint", WORKFLOW: SEED_WORKFLOW} in result.candidates
    assert not any(c[WORKFLOW] == "1. Submit first, no preflight." for c in result.candidates)
    assert "- the seed hint" in prompts[0] and "give-up text: FAILED" in prompts[0] and "Modelling hints" in prompts[0]
    assert any("Workflow" in p and "call `inspect_source`" in p for p in prompts)
    # the fixed prompt travels with every reflection: the tool contract and the budget, the section marked
    assert all("## Budget" in p and "<the section you are rewriting>" in p and "{{" not in p for p in prompts)
    rollouts = tmp_path / "gepa_out" / "rollouts"
    assert {path.read_text() for path in rollouts.glob("*/skills.md")} == {"- the seed hint", "- a rewritten hint"}
    assert {path.read_text() for path in rollouts.glob("*/workflow.md")} == {SEED_WORKFLOW}
    # resuming: GEPA scores the seed on the validation set again before it loads the state; no rollout is spent
    n_rollouts = len(list(rollouts.iterdir()))
    resumed = gepa.optimize(adapter=adapter(tmp_path), **settings)
    assert resumed.candidates == result.candidates and len(list(rollouts.iterdir())) == n_rollouts


def test_a_workflow_that_breaks_the_contract_scores_zero_without_a_rollout(tmp_path):
    assert all(workflow_problem(backend.workflow.read_text()) == "" for backend in BACKENDS.values())
    assert (
        workflow_problem("1. Call `inspect_source` on {{ stl }}")
        == "the workflow is plain text: no template expressions"
    )
    dropped = workflow_problem(SEED_WORKFLOW.replace("render_design", "the renderer"))
    assert dropped == "the workflow dropped the tool(s) ['render_design']"
    copier = adapter(tmp_path)
    batch = copier.evaluate([PASSING, FAILING], {SKILLS: "- hint", WORKFLOW: "1. Submit."}, capture_traces=True)
    assert batch.scores == [0.0, 0.0] and batch.trajectories[0][0]["problem"].startswith("the workflow dropped")
    assert copier.task_cost == 0 and copier.n_rollouts == 0 and not (tmp_path / "gepa_out" / "rollouts").exists()
    (tmp_path / "bad.md").write_text("1. Submit.")
    with pytest.raises(typer.BadParameter, match="dropped the tool"):
        main(
            task_model="test-model",
            reflection_model="test-model",
            hold_out=[],
            backend="solidcraft",
            components=[SKILLS, WORKFLOW],
            seed_skills=None,
            seed_workflow=tmp_path / "bad.md",
        )


@pytest.mark.parametrize(
    ("preset", "name", "cost_tracking", "kwargs"),
    [
        ("gepa_ollama", "ollama_chat/qwen3.6:35b", "ignore_errors", {"num_ctx": 65536}),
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
    train, val = datasets(0, 20, 3, ["open_box", "t_slot_rail"], val_runs=2)
    assert len(train) == 20 and {task.part.name for task in train}.isdisjoint({"open_box", "t_slot_rail"})
    assert [task.part.name for task in val] == ["t_slot_rail", "open_box", "plate_with_holes"]
    assert {task.name for task in train}.isdisjoint(task.name for task in val)

    assert [task.runs for task in val] == [2, 2, 2] and {task.runs for task in train} == {1}


def manifest(n: int) -> list[dict]:
    return [{"id": str(i), "license": "Creative Commons — Attribution", "file": f"{i}.stl"} for i in range(n)]


def test_real_parts_split_by_model_and_keep_no_derivatives_out_of_training():
    no_derivatives = {"id": "99", "license": "Creative Commons — Attribution  — Noncommercial  —  NoDerivatives"}
    records = manifest(10) + manifest(10) + [no_derivatives]  # a model listed twice is still one model
    train, val = split_real(records, 0.3, seed=0)
    assert (len(train), len(val)) == (7, 4) and val[-1] == no_derivatives
    assert {r["id"] for r in train}.isdisjoint(r["id"] for r in val)
    assert (train, val) == split_real(records, 0.3, seed=0) and train != split_real(records, 0.3, seed=1)[0]


def test_real_parts_stay_anonymous_for_the_reflection_model(tmp_path):
    """The agent names the source file in its give-up text; the reflection model must not learn the part's name."""
    part = Task("777_secret-bracket", stl=PARTS[0].write(tmp_path, d=10))
    batch = adapter(tmp_path).evaluate([part], {SKILLS: "- hint"}, capture_traces=True)
    (record,) = adapter(tmp_path).make_reflective_dataset({SKILLS: "x"}, batch, [SKILLS])[SKILLS]
    assert record["Inputs"] == "the STL of a real mechanical part"
    assert "777" not in json.dumps(record) and "FAILED: the holes of the part do not match" in record["Feedback"]


def test_reflection_templates_render_the_fixed_prompt_with_placeholders():
    templates = reflection_templates(get_config_from_spec(DEFAULT_CONFIG_FILE)["agent"], [SKILLS, WORKFLOW])
    for template in templates.values():
        assert template.count("<curr_param>") == 1 and template.count("<side_info>") == 1 and "<prompt>" not in template
        assert "`<out_dir>/target.stl` with the source `<source>.stl`" in template and "{{" not in template
        assert "- `render_design`:" in template and "- `snapshot_models`:" in template and "## Budget" in template
    assert (
        "## Workflow\n\n<the section you are rewriting>\n\n## Modelling hints\n\n<the current Modelling hints section>"
        in templates[WORKFLOW]
    )
    assert (
        "## Modelling hints\n\n<the section you are rewriting>" in templates[SKILLS]
        and "<the current Workflow section>" in templates[SKILLS]
    )
    assert REFLECTION_TEMPLATES[SKILLS].count("<prompt>") == 1
