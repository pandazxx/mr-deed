"""Agent for the 3d-model copier (docs/design/3d_model_copier.md): a `DefaultAgent` whose submission is
checked by the host. On every submission the gatekeeper (`mr_deed.utils.cad_gatekeeper.compare`) compares
the candidate STL at a fixed path with the source; a failing report comes back as the observation, so the
model gets exact feedback even if it never calls the `compare_models` tool itself. A submission whose first
line starts with FAILED is an honest give-up and is accepted as a failure.

Real parts make long repair loops, so the model's view of the conversation is kept bounded: every
observation is cut to `max_observation_chars`, and all but the most recent ones are shortened further.
"""

import json
from pathlib import Path

from jinja2 import StrictUndefined, Template

from mr_deed.agents.default import AgentConfig, DefaultAgent
from mr_deed.exceptions import Submitted
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig, compare

GATE_TOOL = "compare_models"
SNAPSHOT_TOOL = "snapshot_models"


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


class CadCopierAgent(DefaultAgent):
    def __init__(
        self,
        model,
        env,
        *,
        source: Path,
        candidate: Path,
        gatekeeper: GatekeeperConfig = GatekeeperConfig(),
        config_class: type = CadCopierConfig,
        **kwargs,
    ):
        """`source` is the STL to reproduce and `candidate` the path the model must export its STL to."""
        super().__init__(model, env, config_class=config_class, **kwargs)
        self.source, self.candidate, self.gatekeeper = Path(source), Path(candidate), gatekeeper
        self.passed = False
        """Whether the submission passed the gatekeeper (a FAILED give-up does not)."""
        self.best_iou = 0.0
        """The best IoU any gate report showed, for partial credit in benchmarks."""

    def gate(self) -> dict:
        if not self.candidate.exists():
            return {"passed": False, "error": f"no candidate STL at {self.candidate}"}
        return self._noted(compare(self.source, self.candidate, self.gatekeeper))

    def _noted(self, report: dict) -> dict:
        self.best_iou = max(self.best_iou, report.get("iou", 0.0))
        return report

    def conversation(self) -> list[dict]:
        messages = super().conversation()
        observations = [i for i, m in enumerate(messages[2:], 2) if m.get("role") in ("tool", "user")]
        for i in observations[: -self.config.recent_observations or None]:
            if (
                isinstance(content := messages[i].get("content"), str)
                and len(content) > self.config.elided_observation_chars
            ):
                messages[i] = messages[i] | {
                    "content": f"{content[: self.config.elided_observation_chars]}\n[... older output shortened ...]"
                }
        return messages

    def execute_action(self, action: dict) -> dict:
        """A passing `compare_models` preview of the candidate itself completes the task: the deliverable is
        there and verified, so the model need not spend further turns (or fail to produce) a submission."""
        output = super().execute_action(action)
        limit = self.config.max_observation_chars
        if action.get("name") != SNAPSHOT_TOOL and len(text := output["output"]) > limit:  # pictures are not text
            output["output"] = (
                f"{text[: limit * 3 // 4]}\n[... {len(text) - limit} characters omitted: write long results to a "
                f"file and inspect them with python3 or `mini-extra cad-faces` ...]\n{text[-limit // 4 :]}"
            )
        if action.get("name") == GATE_TOOL and output["returncode"] in (0, 1):
            report = self._noted(json.loads(output["output"]))
            if report["passed"] and Path(action["arguments"]["candidate"]).resolve() == self.candidate.resolve():
                self.passed = True
                extra = {"exit_status": "Submitted", "submission": output["output"], "gate": report}
                raise Submitted({"role": "exit", "content": output["output"], "extra": extra})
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
