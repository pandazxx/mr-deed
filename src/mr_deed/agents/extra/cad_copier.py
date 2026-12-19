"""Agent for the 3d-model copier (docs/design/3d_model_copier.md): a `DefaultAgent` whose submission is
checked by the host. On every submission the gatekeeper (`mr_deed.utils.cad_gatekeeper.compare`) compares
the candidate STL at a fixed path with the source; a failing report comes back as the observation, so the
model gets exact feedback even if it never calls the `compare_models` tool itself. A submission whose first
line starts with FAILED is an honest give-up and is accepted as a failure.

Real parts make long repair loops, so the model's view of the conversation is kept bounded: every
observation is cut to `max_observation_chars`, and all but the most recent ones are shortened further.
"""

import json
import subprocess
from pathlib import Path

from jinja2 import StrictUndefined, Template

from mr_deed.agents.default import AgentConfig, DefaultAgent
from mr_deed.exceptions import Submitted
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig, compare

GATE_TOOL = "compare_models"
SNAPSHOT_TOOL = "snapshot_models"
PICTURE_TAG = "<MRDEED_MULTIMODAL_CONTENT>"


class CadCopierConfig(AgentConfig):
    gate_failed_template: str = (
        "Submission refused: the gatekeeper does not pass {{ candidate }}.\n{{ report }}\n"
        "Fix the design, export it to that path again and resubmit, or give up with a submission whose first "
        "line starts with FAILED."
    )
    """Observation returned for a submission whose candidate fails the gate; `report` is the gatekeeper's JSON."""
    give_up_prefix: str = "FAILED"
    """A submission starting with this is accepted without a passing gate and recorded as a failure."""
    max_observation_chars: int = 8000
    """Longer outputs are cut (head and tail kept): a real part's face list is megabytes and would end the
    conversation's context in one step."""
    recent_observations: int = 6
    """Observations older than this many are shortened to `elided_observation_chars` in the model's view (the
    trajectory keeps them whole), so a long repair loop does not fill the context window."""
    elided_observation_chars: int = 400
    nudge_after_steps: int = 6
    """Bash steps without a gate check (a `compare_models` call or a submission) after which every observation
    ends with a reminder to build and check: on real parts the model otherwise analyses for dozens of steps."""
    nudge_template: str = (
        "[{{ steps }} steps without a gate check: stop analysing, write rebuild.json with the main bodies only, "
        "run it and call compare_models on {{ candidate }} now]"
    )


class CadCopierAgent(DefaultAgent):
    def __init__(
        self,
        model,
        env,
        *,
        source: Path,
        candidate: Path,
        gatekeeper: GatekeeperConfig = GatekeeperConfig(),
        design: Path | None = None,
        config_class: type = CadCopierConfig,
        **kwargs,
    ):
        """`source` is the STL to reproduce and `candidate` the path the model must export its STL to. With
        `design`, the SolidCraft design the candidate is exported from, the gate also refuses candidates that
        are not a parametric rebuild (a re-export of the imported mesh or its conversion compares perfectly)."""
        super().__init__(model, env, config_class=config_class, **kwargs)
        self.source, self.candidate, self.gatekeeper = Path(source), Path(candidate), gatekeeper
        self.design = Path(design) if design else None
        self.passed = False
        """Whether the submission passed the gatekeeper (a FAILED give-up does not)."""
        self.best_iou = 0.0
        """The best IoU any gate report showed, for partial credit in benchmarks."""
        self.steps_since_gate = 0

    def gate(self) -> dict:
        if not self.candidate.exists():
            return {"passed": False, "error": f"no candidate STL at {self.candidate}"}
        if problem := self.design_problem():
            return {"passed": False, "error": problem}
        return self._noted(compare(self.source, self.candidate, self.gatekeeper))

    def design_problem(self) -> str:
        """Why the design the candidate comes from is not a rebuild: '' when it is, or when none is checked."""
        if self.design is None:
            return ""
        if not self.design.exists():
            return f"no design at {self.design}: save your rebuild script's design there (`--save`)"
        result = subprocess.run(
            ["solidcraft-cli", "eval", str(self.design), "--allow-errors"], capture_output=True, text=True
        )
        if result.returncode or not result.stdout.strip():
            return f"{self.design.name} cannot be evaluated: {result.stderr.strip()[:300]}"
        types = [feature["type"] for feature in json.loads(result.stdout)["timeline"]]
        if not types or any("Mesh" in kind for kind in types):
            return (
                f"{self.design.name} is not a parametric rebuild (features: {types or 'none'}): the candidate must "
                "come from your own box, cylinder, hole, sketch and extrude features, never from the imported mesh "
                "or its conversion"
            )
        return ""

    def _noted(self, report: dict) -> dict:
        self.best_iou = max(self.best_iou, report.get("iou", 0.0))
        self.steps_since_gate = 0
        return report

    def conversation(self) -> list[dict]:
        """The model's view: no earlier reasoning (it is re-sent otherwise and dominates a thinking model's
        context), and all but the recent turns shortened: observations (pictures included) to a stub, the
        bash commands of older tool calls to their first lines."""
        messages = [{k: v for k, v in m.items() if k != "reasoning_content"} for m in super().conversation()]
        turns = [i for i, m in enumerate(messages[2:], 2) if m.get("role") in ("tool", "user")]
        recent = self.config.recent_observations
        first_recent = turns[-recent] if len(turns) >= recent else 2  # fewer turns than the window: nothing is old
        cut = self.config.elided_observation_chars
        for i, m in enumerate(messages[2:first_recent], 2):
            if m.get("role") in ("tool", "user"):
                text = m["content"] if isinstance(m.get("content"), str) else "[picture]"
                if len(text) > cut or text == "[picture]":
                    messages[i] = m | {"content": f"{text[:cut]}\n[... older output shortened ...]"}
            elif m.get("role") == "assistant" and m.get("tool_calls"):
                messages[i] = m | {"tool_calls": [self._shortened(call, cut) for call in m["tool_calls"]]}
        return messages

    @staticmethod
    def _shortened(call: dict, cut: int) -> dict:
        arguments = json.loads(call["function"]["arguments"] or "{}")
        if len(command := arguments.get("command", "")) <= cut:
            return call
        shortened = json.dumps(arguments | {"command": f"{command[:cut]} ...[shortened]"})
        return call | {"function": call["function"] | {"arguments": shortened}}

    def execute_action(self, action: dict) -> dict:
        """A passing `compare_models` preview of the candidate itself completes the task: the deliverable is
        there and verified, so the model need not spend further turns (or fail to produce) a submission."""
        output = super().execute_action(action)
        limit = self.config.max_observation_chars
        if action.get("name") != SNAPSHOT_TOOL:  # only the snapshot tool returns pictures
            # a picture tag in any other output is text (the model printed a file that contains one), not an image
            output["output"] = (text := output["output"].replace(PICTURE_TAG, "<picture tag as text>"))
            if len(text) > limit:
                output["output"] = (
                    f"{text[: limit * 3 // 4]}\n[... {len(text) - limit} characters omitted: write long results to "
                    f"a file and inspect them with python3 or `mini-extra cad-faces` ...]\n{text[-limit // 4 :]}"
                )
        if action.get("name") == GATE_TOOL and output["returncode"] in (0, 1):
            report = json.loads(output["output"])
            ours = Path(action["arguments"]["candidate"]).resolve() == self.candidate.resolve()
            if ours and (problem := self.design_problem()):
                output["output"], output["returncode"] = f"{output['output']}\n[gate refused: {problem}]", 1
                return output
            self._noted(report)
            if report["passed"] and ours:
                self.passed = True
                extra = {"exit_status": "Submitted", "submission": output["output"], "gate": report}
                raise Submitted({"role": "exit", "content": output["output"], "extra": extra})
        if action.get("name", "bash") == "bash":
            self.steps_since_gate += 1
            if self.steps_since_gate >= self.config.nudge_after_steps:
                nudge = Template(self.config.nudge_template, undefined=StrictUndefined).render(
                    **self.get_template_vars(steps=self.steps_since_gate, candidate=str(self.candidate))
                )
                output["output"] = f"{output['output']}\n{nudge}"
        return output

    def execute_bash(self, action: dict) -> dict:
        try:
            return super().execute_bash(action)
        except Submitted as e:
            if e.messages[0]["extra"]["submission"].lstrip().startswith(self.config.give_up_prefix):
                raise
            report = self.gate()
            if report["passed"]:
                self.passed = True
                e.messages[0]["extra"]["gate"] = report
                raise
            template_vars = self.get_template_vars(candidate=str(self.candidate), report=json.dumps(report, indent=1))
            return {
                "output": Template(self.config.gate_failed_template, undefined=StrictUndefined).render(**template_vars),
                "returncode": 1,
                "exception_info": "",
            }
