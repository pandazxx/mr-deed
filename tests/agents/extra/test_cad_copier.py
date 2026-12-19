import json
import shutil

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

from mr_deed import Tool  # noqa: E402
from mr_deed.agents.extra.cad_copier import CadCopierAgent  # noqa: E402
from mr_deed.environments.local import LocalEnvironment  # noqa: E402
from mr_deed.models.test_models import DeterministicToolcallModel, make_toolcall_output  # noqa: E402
from mr_deed.models.utils.openai_multimodal import DEFAULT_MULTIMODAL_REGEX  # noqa: E402
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.utils.cad_gatekeeper import gatekeeper_tool  # noqa: E402
from tests.agents.test_default import toolcall_config  # noqa: E402, F401  (fixture)

SUBMIT = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\ndone\nEOF"
GIVE_UP = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nFAILED: the boss never matched\nEOF"


def tc_model(*steps: tuple[str, dict]) -> DeterministicToolcallModel:
    """One tool call per step: (tool name, arguments)."""
    outputs = []
    for i, (name, args) in enumerate(steps):
        call = {"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        action = {"name": name, "arguments": args, "tool_call_id": f"call_{i}"}
        outputs.append(make_toolcall_output(f"step {i}", [call], [action | args if name == "bash" else action]))
    return DeterministicToolcallModel(outputs=outputs)


@pytest.fixture
def plate(tmp_path):
    """Source STL, the candidate path the gate reads, a passing export (other tessellation) and a failing one."""
    part = PARTS[0]
    for name in ("out", "good", "bad"):
        (tmp_path / name).mkdir()
    return (
        part.write(tmp_path),
        tmp_path / "out" / "target.stl",
        part.write(tmp_path / "good", sections=48),
        part.write(tmp_path / "bad", **part.faults["hole_shift"].overrides),
    )


def make_agent(source, candidate, toolcall_config, *steps):
    return CadCopierAgent(
        tc_model(*steps),
        LocalEnvironment(),
        source=source,
        candidate=candidate,
        tools=[gatekeeper_tool(source)],
        **{**toolcall_config, "cost_limit": 10.0},  # each deterministic step costs 1.0
    )


def observations(agent) -> list[str]:
    return [m["content"] for m in agent.messages if m.get("role") == "tool"]


def test_every_submission_is_checked_against_the_candidate_file(toolcall_config, plate):
    """No candidate, a wrong candidate, a right candidate: the host decides, the model never has to call a tool."""
    source, candidate, good, bad = plate
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("bash", {"command": SUBMIT}),
        ("bash", {"command": f"cp {bad} {candidate}"}),
        ("bash", {"command": SUBMIT}),
        ("bash", {"command": f"cp {good} {candidate}"}),
        ("bash", {"command": SUBMIT}),
    )
    info = agent.run("copy the plate")
    assert (info["exit_status"], info["submission"], agent.n_calls, agent.passed) == ("Submitted", "done\n", 5, True)
    assert info["gate"]["passed"] and info["gate"]["iou"] > 0.995
    missing, _, wrong, _ = observations(agent)[:4]
    assert "Submission refused" in missing and "no candidate STL" in missing
    assert "Submission refused" in wrong and '"passed": false' in wrong and "only_in_" in wrong


def test_giving_up_is_accepted_and_recorded_as_a_failure(toolcall_config, plate):
    source, candidate, _, _ = plate
    agent = make_agent(source, candidate, toolcall_config, ("bash", {"command": GIVE_UP}))
    info = agent.run("copy the plate")
    assert (info["exit_status"], info["submission"], agent.passed) == (
        "Submitted",
        "FAILED: the boss never matched\n",
        False,
    )
    assert "gate" not in info


def test_the_tool_previews_but_does_not_replace_the_gate(toolcall_config, plate):
    """A passing compare_models call on some other file does not let a submission through."""
    source, candidate, good, _ = plate
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("compare_models", {"candidate": str(good)}),
        ("bash", {"command": SUBMIT}),
        ("bash", {"command": GIVE_UP}),
    )
    assert (agent.run("copy the plate")["exit_status"], agent.passed) == ("Submitted", False)
    preview, refused, _ = observations(agent)
    assert '"passed": true' in preview and "<returncode>0</returncode>" in preview
    assert "no candidate STL" in refused


def test_a_passing_preview_of_the_candidate_completes_the_run(toolcall_config, plate):
    """The deliverable is there and verified, so no separate submission turn is needed (a thinking model
    once reached IoU 1.0 and then ran out of context before it could submit)."""
    source, candidate, good, _ = plate
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("bash", {"command": f"cp {good} {candidate}"}),
        ("compare_models", {"candidate": str(candidate)}),
        ("bash", {"command": SUBMIT}),  # never reached
    )
    info = agent.run("copy the plate")
    assert (info["exit_status"], agent.passed, agent.n_calls, info["gate"]["passed"]) == ("Submitted", True, 2, True)
    assert '"iou"' in info["submission"] and '"passed": true' in observations(agent)[-1]


def test_long_observations_are_cut_but_keep_head_and_tail(toolcall_config, plate):
    source, candidate, _, _ = plate
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("bash", {"command": "python3 -c \"print('x' * 50000); print('THE END')\""}),
        ("bash", {"command": GIVE_UP}),
    )
    agent.run("copy the plate")
    long, _ = observations(agent)
    assert len(long) < 9000 and "characters omitted" in long and "THE END" in long


class _RecordingToolcallModel(DeterministicToolcallModel):
    def query(self, messages, **kwargs):
        self.last_messages = [dict(m) for m in messages]
        return super().query(messages, **kwargs)


def test_older_observations_are_shortened_only_in_the_models_view(toolcall_config, plate):
    source, candidate, _, bad = plate
    steps = [("bash", {"command": "python3 -c \"print('o' * 1500)\""})] * 4 + [
        ("compare_models", {"candidate": str(bad)}),
        ("bash", {"command": GIVE_UP}),
    ]
    agent = CadCopierAgent(
        _RecordingToolcallModel(outputs=tc_model(*steps).config.outputs),
        LocalEnvironment(),
        source=source,
        candidate=candidate,
        tools=[gatekeeper_tool(source)],
        **{**toolcall_config, "cost_limit": 10.0, "recent_observations": 2},
    )
    agent.run("copy the plate")
    seen = [m["content"] for m in agent.model.last_messages if m.get("role") == "tool"]
    assert [len(c) < 500 for c in seen] == [True, True, True, False, False]
    assert all("older output shortened" in c for c in seen[:3])
    assert all(len(c) > 1500 for c in observations(agent)[:4])  # the trajectory keeps them whole
    assert 0.9 < agent.best_iou < 0.995  # the shifted holes: partial credit, no pass


def test_snapshot_observations_are_not_cut(toolcall_config, plate):
    """A picture is one long base64 string; cutting it would leave the model a broken tag and no image."""
    source, candidate, _, _ = plate
    picture = Tool("snapshot_models", "fake", {"type": "object", "properties": {}}, lambda a: {"output": "x" * 50000})
    agent = CadCopierAgent(
        tc_model(("snapshot_models", {}), ("bash", {"command": GIVE_UP})),
        LocalEnvironment(),
        source=source,
        candidate=candidate,
        tools=[gatekeeper_tool(source), picture],
        **{**toolcall_config, "cost_limit": 10.0},
    )
    agent.run("copy the plate")
    assert len(observations(agent)[0]) > 50000 and "characters omitted" not in observations(agent)[0]


def test_the_models_view_drops_reasoning_and_shortens_old_commands_and_pictures(toolcall_config, plate):
    """Earlier reasoning is never re-sent; before the recent window, long bash commands become their first
    lines (still valid JSON arguments) and picture observations become a stub."""
    from mr_deed.models.utils.openai_multimodal import DEFAULT_MULTIMODAL_REGEX
    from mr_deed.utils.cad_snapshots import IMAGE_TAG

    source, candidate, _, _ = plate
    picture = Tool(
        "snapshot_models", "fake", {"type": "object", "properties": {}}, lambda a: {"output": IMAGE_TAG.format("AAAA")}
    )
    long_command = "echo " + "y" * 2000
    outputs = tc_model(
        ("snapshot_models", {}),
        ("bash", {"command": long_command}),
        ("bash", {"command": "echo short"}),
        ("bash", {"command": "echo short"}),
        ("bash", {"command": GIVE_UP}),
    ).config.outputs
    for output in outputs:
        output["reasoning_content"] = "thinking " * 50
    agent = CadCopierAgent(
        _RecordingToolcallModel(outputs=outputs, multimodal_regex=DEFAULT_MULTIMODAL_REGEX),
        LocalEnvironment(),
        source=source,
        candidate=candidate,
        tools=[gatekeeper_tool(source), picture],
        **{**toolcall_config, "cost_limit": 10.0, "recent_observations": 2},
    )
    agent.run("copy the plate")
    view = agent.model.last_messages
    assert all("reasoning_content" not in m for m in view) and any("reasoning_content" in m for m in agent.messages)
    tools_seen = [m for m in view if m.get("role") == "tool"]
    assert tools_seen[0]["content"].startswith("[picture]") and isinstance(agent.messages[3]["content"], list)
    old_call = next(
        m
        for m in view
        if m.get("role") == "assistant" and long_command[:50] in m["tool_calls"][0]["function"]["arguments"]
    )
    assert json.loads(old_call["tool_calls"][0]["function"]["arguments"])["command"].endswith("...[shortened]")
    assert tools_seen[-1]["content"] and "shortened" not in tools_seen[-1]["content"]


def test_bash_steps_without_a_gate_check_get_a_nudge_that_a_check_resets(toolcall_config, plate):
    source, candidate, _, bad = plate
    steps = [("bash", {"command": "echo analysing"})] * 3 + [("compare_models", {"candidate": str(bad)})]
    steps += [("bash", {"command": "echo analysing"})] * 2 + [("bash", {"command": GIVE_UP})]
    agent = make_agent(source, candidate, {**toolcall_config, "nudge_after_steps": 2}, *steps)
    agent.run("copy the plate")
    seen = observations(agent)
    assert ["steps without a gate check" in o for o in seen[:6]] == [False, True, True, False, False, True]
    assert "2 steps without a gate check" in seen[1] and str(candidate) in seen[1]


def test_a_candidate_from_a_missing_or_mesh_design_is_refused(toolcall_config, plate):
    """Re-exporting the converted source compares perfectly; the design check tells a copy from a rebuild."""
    source, candidate, good, _ = plate
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("bash", {"command": f"cp {good} {candidate}"}),
        ("bash", {"command": SUBMIT}),
        ("bash", {"command": GIVE_UP}),
    )
    agent.design = candidate.with_suffix(".sc")
    info = agent.run("copy the plate")
    assert (info["submission"].startswith("FAILED"), agent.passed, agent.best_iou) == (True, False, 0.0)
    assert "no design at" in observations(agent)[1]


@pytest.mark.skipif(shutil.which("solidcraft-cli") is None, reason="needs solidcraft-cli")
def test_the_design_check_passes_a_parametric_rebuild_and_refuses_a_conversion(toolcall_config, plate, tmp_path):
    import subprocess

    source, candidate, _, _ = plate
    (tmp_path / "rebuild.json").write_text(
        json.dumps(
            {
                "commands": [
                    {
                        "command": "solid.box",
                        "params": {"length": 60, "width": 40, "height": 8, "corner": [0, 0, 0], "body_name": "Target"},
                    },
                    *(
                        {"command": "solid.hole", "params": {"position": [x, y, 8], "diameter": 6}}
                        for x in (8, 52)
                        for y in (8, 32)
                    ),
                    {"command": "file.export_stl", "params": {"path": str(candidate)}},
                ]
            }
        )
    )
    subprocess.run(
        [
            "solidcraft-cli",
            "run",
            str(tmp_path / "rebuild.json"),
            "--save",
            str(tmp_path / "out" / "target.sc"),
            "--quiet",
        ],
        check=True,
    )
    (tmp_path / "convert.json").write_text(
        json.dumps(
            {
                "commands": [
                    {"command": "mesh.convert", "params": {"body": source.stem, "method": "standard"}},
                    {"command": "file.export_stl", "params": {"path": str(tmp_path / "copy.stl")}},
                ]
            }
        )
    )
    subprocess.run(
        [
            "solidcraft-cli",
            "run",
            str(tmp_path / "convert.json"),
            "--in",
            str(source),
            "--save",
            str(tmp_path / "copy.sc"),
            "--quiet",
        ],
        check=True,
    )
    agent = make_agent(source, candidate, toolcall_config, ("bash", {"command": SUBMIT}))
    agent.design = tmp_path / "out" / "target.sc"
    assert (agent.run("copy")["exit_status"], agent.passed) == ("Submitted", True)
    cheat = make_agent(
        source,
        tmp_path / "copy.stl",
        toolcall_config,
        ("compare_models", {"candidate": str(tmp_path / "copy.stl")}),
        ("bash", {"command": GIVE_UP}),
    )
    cheat.design = tmp_path / "copy.sc"
    cheat.run("copy")
    assert "not a parametric rebuild" in observations(cheat)[0] and "MeshConvertFeature" in observations(cheat)[0]
    assert (cheat.passed, cheat.best_iou) == (False, 0.0)


def test_a_picture_tag_printed_by_bash_stays_text(toolcall_config, plate):
    """A model that prints cad_snapshots.py (it did, looking for a missing solidcraft-cli) must not send its tag
    template to the model API as an image: Ollama refused the whole request with "illegal base64 data"."""
    source, candidate, good, _ = plate
    printed = "printf '<MRDEED_MULTIMODAL_CONTENT><CONTENT_TYPE>image_url</CONTENT_TYPE>\"data:image/png;base64,{}</MRDEED_MULTIMODAL_CONTENT>'"
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        ("bash", {"command": printed}),
        ("bash", {"command": f"cp {good} {candidate}"}),
        ("bash", {"command": SUBMIT}),
    )
    agent.model.config.multimodal_regex = DEFAULT_MULTIMODAL_REGEX
    assert agent.run("copy the plate")["exit_status"] == "Submitted"
    first = [m for m in agent.messages if m.get("role") == "tool"][0]["content"]
    assert (
        all(part["type"] == "text" for part in first)
        and "<picture tag as text><CONTENT_TYPE>image_url" in first[0]["text"]
    )


@pytest.mark.skipif(shutil.which("openscad") is None, reason="needs openscad")
def test_the_openscad_backend_passes_a_rebuild_and_refuses_an_import(toolcall_config, plate, tmp_path):
    """The whole OpenSCAD path: the model writes target.scad, renders it with openscad and submits; a model
    that imports the source compares perfectly and is refused by the design check."""
    from mr_deed.utils.cad_backends import openscad_problem

    source, candidate, _, _ = plate
    rebuild = (
        "$fa = 2; $fs = 0.3;\nL = 60; W = 40; T = 8; D = 6; inset = 8;\ndifference() {\n  cube([L, W, T]);\n"
        "  for (x = [inset, L - inset]) for (y = [inset, W - inset]) translate([x, y, -1]) cylinder(h = T + 2, d = D);\n}\n"
    )
    render = f"openscad --backend=manifold -o {candidate} {candidate.parent / 'target.scad'}"
    agent = make_agent(
        source,
        candidate,
        toolcall_config,
        (
            "bash",
            {"command": f"cat > {candidate.parent / 'target.scad'} <<'SCAD'\nimport(\"{source}\");\nSCAD\n{render}"},
        ),
        ("bash", {"command": SUBMIT}),
        ("bash", {"command": f"cat > {candidate.parent / 'target.scad'} <<'SCAD'\n{rebuild}SCAD\n{render}"}),
        ("bash", {"command": SUBMIT}),
    )
    agent.design, agent.design_check = candidate.parent / "target.scad", openscad_problem
    info = agent.run("copy the plate")
    assert (info["exit_status"], agent.passed, agent.n_calls) == ("Submitted", True, 4)
    refused = observations(agent)[1]
    assert "Submission refused" in refused and "imports a file" in refused and agent.best_iou > 0.99
    assert info["gate"]["passed"] and info["gate"]["iou"] > 0.995
