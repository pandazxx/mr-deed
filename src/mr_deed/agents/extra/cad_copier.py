"""Agent for the 3d-model copier (docs/design/3d_model_copier.md): a `DefaultAgent` that refuses to submit
until the `compare_models` host tool (`mr_deed.utils.cad_gatekeeper.gatekeeper_tool`) has passed the candidate.

A pass is good for the very next bash command only, since any other command may change the candidate.
"""

from mr_deed.agents.default import AgentConfig, DefaultAgent
from mr_deed.exceptions import Submitted

GATE_TOOL = "compare_models"


class CadCopierConfig(AgentConfig):
    gate_failed_template: str = (
        "Submission refused: compare_models has not passed your candidate since your last bash command. "
        "Export the candidate STL, call compare_models on it, and submit as the very next action once it reports "
        '"passed": true.'
    )
    """Observation returned for a submission that the gatekeeper has not cleared."""


class CadCopierAgent(DefaultAgent):
    def __init__(self, model, env, *, config_class: type = CadCopierConfig, **kwargs):
        super().__init__(model, env, config_class=config_class, **kwargs)
        self.gate_passed = False

    def execute_action(self, action: dict) -> dict:
        output = super().execute_action(action)
        if action.get("name") == GATE_TOOL:
            self.gate_passed = output["returncode"] == 0
        return output

    def execute_bash(self, action: dict) -> dict:
        passed, self.gate_passed = self.gate_passed, False
        try:
            return super().execute_bash(action)
        except Submitted:
            if passed:
                raise
            return {
                "output": self._render_template(self.config.gate_failed_template),
                "returncode": 1,
                "exception_info": "",
            }
