"""This file provides convenience functions for selecting models.
You can ignore this file completely if you explicitly set your model in your run script.
"""

import copy
import importlib
import os
import threading

from mr_deed import Model

# litellm loads a `.env` found from the cwd into os.environ at import time unless LITELLM_MODE is set.
# Outside litellm's proxy, LITELLM_MODE only gates that load; the CLI loads `.env` itself (see `mr_deed.run`).
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")


class GlobalModelStats:
    """Thread-safe process-wide model statistics with optional limits (`MRDEED_GLOBAL_COST_LIMIT`,
    `MRDEED_GLOBAL_CALL_LIMIT`). Per-agent limits (`AgentConfig.cost_limit`, `step_limit`) are enforced by
    each agent's own counters and never depend on other agents' spend."""

    def __init__(self):
        self._cost = 0.0
        self._n_calls = 0
        self._lock = threading.Lock()
        self.cost_limit = float(os.getenv("MRDEED_GLOBAL_COST_LIMIT", "0"))
        self.call_limit = int(os.getenv("MRDEED_GLOBAL_CALL_LIMIT", "0"))
        if (self.cost_limit > 0 or self.call_limit > 0) and not os.getenv("MRDEED_SILENT_STARTUP"):
            print(f"Global cost/call limit: ${self.cost_limit:.4f} / {self.call_limit}")

    def add(self, cost: float) -> None:
        """Add a model call with its cost, checking limits."""
        with self._lock:
            self._cost += cost
            self._n_calls += 1
            if 0 < self.cost_limit < self._cost or 0 < self.call_limit < self._n_calls + 1:
                raise RuntimeError(f"Global cost/call limit exceeded: ${self._cost:.4f} / {self._n_calls}")

    @property
    def cost(self) -> float:
        return self._cost

    @property
    def n_calls(self) -> int:
        return self._n_calls


GLOBAL_MODEL_STATS = GlobalModelStats()


def get_model(input_model_name: str | None = None, config: dict | None = None) -> Model:
    """Get an initialized model object from any kind of user input or settings."""
    resolved_model_name = get_model_name(input_model_name, config)
    if config is None:
        config = {}
    config = copy.deepcopy(config)
    config["model_name"] = resolved_model_name

    model_class = get_model_class(resolved_model_name, config.pop("model_class", ""))

    if (
        any(s in resolved_model_name.lower() for s in ["anthropic", "sonnet", "opus", "claude"])
        and "set_cache_control" not in config
    ):
        # Select cache control for Anthropic models by default
        config["set_cache_control"] = "default_end"

    return model_class(**config)


def get_model_name(input_model_name: str | None = None, config: dict | None = None) -> str:
    """Get a model name from any kind of user input or settings."""
    if config is None:
        config = {}
    if input_model_name:
        return input_model_name
    if from_config := config.get("model_name"):
        return from_config
    if from_env := os.getenv("MRDEED_MODEL_NAME"):
        return from_env
    raise ValueError("No default model set. Please run `mini-extra config setup` to set one.")


_MODEL_CLASS_MAPPING = {
    "litellm": "mr_deed.models.litellm_model.LitellmModel",
    "litellm_textbased": "mr_deed.models.litellm_textbased_model.LitellmTextbasedModel",
    "litellm_response": "mr_deed.models.litellm_response_model.LitellmResponseModel",
    "openrouter": "mr_deed.models.openrouter_model.OpenRouterModel",
    "openrouter_textbased": "mr_deed.models.openrouter_textbased_model.OpenRouterTextbasedModel",
    "openrouter_response": "mr_deed.models.openrouter_response_model.OpenRouterResponseModel",
    "portkey": "mr_deed.models.portkey_model.PortkeyModel",
    "portkey_response": "mr_deed.models.portkey_response_model.PortkeyResponseAPIModel",
    "requesty": "mr_deed.models.requesty_model.RequestyModel",
    "deterministic": "mr_deed.models.test_models.DeterministicModel",
}


def get_model_class(model_name: str, model_class: str = "") -> type:
    """Select the best model class.

    If a model_class is provided (as shortcut name, or as full import path,
    e.g., "anthropic" or "mr_deed.models.anthropic.AnthropicModel"),
    it takes precedence over the `model_name`.
    Otherwise, the model_name is used to select the best model class.
    """
    if model_class:
        full_path = _MODEL_CLASS_MAPPING.get(model_class, model_class)
        try:
            module_name, class_name = full_path.rsplit(".", 1)
            module = importlib.import_module(module_name)
            return getattr(module, class_name)
        except (ValueError, ImportError, AttributeError):
            msg = f"Unknown model class: {model_class} (resolved to {full_path}, available: {_MODEL_CLASS_MAPPING})"
            raise ValueError(msg)

    # Default to LitellmModel
    from mr_deed.models.litellm_model import LitellmModel

    return LitellmModel
