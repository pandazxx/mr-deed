import json

import pytest

pytest.importorskip("trimesh")
pytest.importorskip("manifold3d")

from mr_deed.agents.extra.cad_copier import CadCopierAgent  # noqa: E402
from mr_deed.environments.local import LocalEnvironment  # noqa: E402
from mr_deed.models.test_models import DeterministicToolcallModel, make_toolcall_output  # noqa: E402
from mr_deed.run.benchmarks.utils.cad_parts import PARTS  # noqa: E402
from mr_deed.utils.cad_gatekeeper import gatekeeper_tool  # noqa: E402
from tests.agents.test_default import toolcall_config  # noqa: E402, F401  (fixture)

SUBMIT = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\ndone\nEOF"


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
    """Source STL, a passing candidate (other tessellation) and a failing one (shifted holes)."""
    part = PARTS[0]
    for name in ("good", "bad"):
        (tmp_path / name).mkdir()
    return (
        part.write(tmp_path),
        str(part.write(tmp_path / "good", sections=48)),
        str(part.write(tmp_path / "bad", **part.faults["hole_shift"].overrides)),
    )


def observations(agent) -> list[str]:
    return [m["content"] for m in agent.messages if m.get("role") == "tool"]


def test_submission_waits_for_a_passing_gate(toolcall_config, plate):
    source, good, bad = plate
    agent = CadCopierAgent(
        tc_model(
            ("bash", {"command": SUBMIT}),
            ("compare_models", {"candidate": bad}),
            ("bash", {"command": SUBMIT}),
            ("compare_models", {"candidate": good}),
            ("bash", {"command": SUBMIT}),
        ),
        LocalEnvironment(),
        tools=[gatekeeper_tool(source)],
        **{**toolcall_config, "cost_limit": 10.0},  # each deterministic step costs 1.0
    )
    info = agent.run("copy the plate")
    assert (info["exit_status"], info["submission"], agent.n_calls) == ("Submitted", "done\n", 5)
    refused, failed, refused_again, passed, _ = observations(agent)
    assert "Submission refused" in refused and "Submission refused" in refused_again
    assert '"passed": false' in failed and "<returncode>1</returncode>" in failed
    assert '"passed": true' in passed and "<returncode>0</returncode>" in passed


def test_a_bash_command_after_the_pass_invalidates_it(toolcall_config, plate):
    source, good, _ = plate
    agent = CadCopierAgent(
        tc_model(
            ("compare_models", {"candidate": good}),
            ("bash", {"command": "echo tweak"}),
            ("bash", {"command": SUBMIT}),
            ("compare_models", {"candidate": good}),
            ("bash", {"command": SUBMIT}),
        ),
        LocalEnvironment(),
        tools=[gatekeeper_tool(source)],
        **{**toolcall_config, "cost_limit": 10.0},  # each deterministic step costs 1.0
    )
    assert (agent.run("copy the plate")["exit_status"], agent.n_calls, agent.passed) == ("Submitted", 5, True)
    assert "Submission refused" in observations(agent)[2]


def test_giving_up_is_accepted_without_a_pass_and_recorded_as_a_failure(toolcall_config, plate):
    """The gate must not trap an honest failure: a submission starting with FAILED goes through, any other
    unverified submission is still refused."""
    source, _, bad = plate
    give_up = "cat <<'EOF'\nCOMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\nFAILED: the boss never matched\nEOF"
    agent = CadCopierAgent(
        tc_model(
            ("compare_models", {"candidate": bad}),
            ("bash", {"command": SUBMIT}),
            ("bash", {"command": give_up}),
        ),
        LocalEnvironment(),
        tools=[gatekeeper_tool(source)],
        **{**toolcall_config, "cost_limit": 10.0},
    )
    info = agent.run("copy the plate")
    assert (info["exit_status"], info["submission"], agent.passed) == (
        "Submitted",
        "FAILED: the boss never matched\n",
        False,
    )
    assert "Submission refused" in observations(agent)[1] and "FAILED" in observations(agent)[1]
