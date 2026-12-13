"""Tests for mr_deed.__init__ and the import-time behavior of the CLI package mr_deed.run."""

import os
import subprocess
import sys

import pytest


def test_startup_banner_survives_non_utf8_stdout(tmp_path):
    """Importing the CLI package must not crash when stdout can't encode the startup banner (e.g. Windows cp1252)."""
    env = {
        **os.environ,
        "PYTHONIOENCODING": "cp1252",
        "MRDEED_SILENT_STARTUP": "",
        "MRDEED_GLOBAL_CONFIG_DIR": str(tmp_path),
    }
    result = subprocess.run([sys.executable, "-c", "import mr_deed.run"], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr


def _import_and_print_env(tmp_path, module: str, var: str, extra_env: dict) -> str:
    env = {**os.environ, "MRDEED_SILENT_STARTUP": "1", "MRDEED_GLOBAL_CONFIG_DIR": str(tmp_path / "global")}
    env.pop(var, None)
    env.update(extra_env)
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}, os; print(os.environ.get({var!r}))"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_library_import_does_not_touch_the_environment(tmp_path):
    """Embedding hosts import the library; neither the cwd `.env` nor the global config file may leak into os.environ."""
    (tmp_path / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-local-dotenv\n")
    (tmp_path / "global").mkdir()
    (tmp_path / "global" / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-global-config\n")

    assert _import_and_print_env(tmp_path, "mr_deed", "MRDEED_TEST_DOTENV_PROBE", {}) == "None"
    assert _import_and_print_env(tmp_path, "mr_deed.agents.default", "MRDEED_TEST_DOTENV_PROBE", {}) == "None"


@pytest.mark.parametrize(
    "module",
    [
        "mr_deed.models.litellm_model",
        "mr_deed.models.litellm_textbased_model",
        "mr_deed.models.litellm_response_model",
    ],
)
def test_litellm_backed_model_import_does_not_load_dotenv(tmp_path, module):
    """litellm loads a cwd `.env` at import time; importing mr-deed's litellm-backed models must prevent that."""
    (tmp_path / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-local-dotenv\nOPENAI_API_KEY=from-local-dotenv\n")
    env = {
        k: v for k, v in os.environ.items() if k not in ("LITELLM_MODE", "MRDEED_TEST_DOTENV_PROBE", "OPENAI_API_KEY")
    }
    script = f"import {module}, os; print([os.environ.get(k) for k in ('MRDEED_TEST_DOTENV_PROBE', 'OPENAI_API_KEY', 'LITELLM_MODE')])"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "[None, None, 'PRODUCTION']"


def test_explicit_litellm_mode_is_respected(tmp_path):
    """Hosts that opt into litellm's DEV mode keep its dotenv loading."""
    (tmp_path / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-local-dotenv\n")
    probe = {"LITELLM_MODE": "DEV"}
    assert _import_and_print_env(tmp_path, "mr_deed.models.litellm_model", "MRDEED_TEST_DOTENV_PROBE", probe) == (
        "from-local-dotenv"
    )


def test_cli_package_loads_global_config_and_local_env_file(tmp_path):
    """The CLI entry points load the global config file and a project-local .env (e.g. copied from .env.example)."""
    (tmp_path / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-local-dotenv\n")
    (tmp_path / "global").mkdir()
    (tmp_path / "global" / ".env").write_text("MRDEED_TEST_GLOBAL_PROBE=from-global-config\n")

    assert _import_and_print_env(tmp_path, "mr_deed.run", "MRDEED_TEST_DOTENV_PROBE", {}) == "from-local-dotenv"
    assert _import_and_print_env(tmp_path, "mr_deed.run", "MRDEED_TEST_GLOBAL_PROBE", {}) == "from-global-config"


def test_local_env_file_does_not_override_the_shell_environment(tmp_path):
    """An already-exported env var must win over the project-local .env (python-dotenv's default behavior)."""
    (tmp_path / ".env").write_text("MRDEED_TEST_DOTENV_PROBE=from-local-dotenv\n")

    probe = {"MRDEED_TEST_DOTENV_PROBE": "from-shell"}
    assert _import_and_print_env(tmp_path, "mr_deed.run", "MRDEED_TEST_DOTENV_PROBE", probe) == "from-shell"
