import os
import platform
import signal
import subprocess
import threading
from contextlib import suppress
from typing import Any

from pydantic import BaseModel

from mr_deed.exceptions import Submitted
from mr_deed.utils.serialize import recursive_merge


class LocalEnvironmentConfig(BaseModel):
    cwd: str = ""
    env: dict[str, str] = {}
    timeout: int = 30
    memory_limit_mb: int | None = None
    """Virtual-memory cap (`ulimit -v`) for each command and its children, so a runaway script fails alone
    with a MemoryError instead of bringing the host's OOM killer down on the agent."""


class LocalEnvironment:
    def __init__(self, *, config_class: type = LocalEnvironmentConfig, **kwargs):
        """This class executes bash commands directly on the local machine."""
        self.config = config_class(**kwargs)
        self._process: subprocess.Popen | None = None
        self._interrupt_pending = False
        self._lock = threading.Lock()

    def execute(self, action: dict, cwd: str = "", *, timeout: int | None = None) -> dict[str, Any]:
        """Execute a command in the local environment and return the result as a dict."""
        command = action.get("command", "")
        cwd = cwd or self.config.cwd or os.getcwd()
        try:
            result = self._run(command, cwd, os.environ | self.config.env, timeout or self.config.timeout)
            output = {"output": result.stdout, "returncode": result.returncode, "exception_info": ""}
        except Exception as e:
            raw_output = getattr(e, "output", None)
            raw_output = (
                raw_output.decode("utf-8", errors="replace") if isinstance(raw_output, bytes) else (raw_output or "")
            )
            output = {
                "output": raw_output,
                "returncode": -1,
                "exception_info": f"An error occurred while executing the command: {e}",
                "extra": {"exception_type": type(e).__name__, "exception": str(e)},
            }
        self._check_finished(output)
        return output

    def interrupt(self) -> None:
        """Kill the command currently executing; `execute` then returns the partial output with the kill signal's
        return code. Without a running command the interrupt stays pending and kills the next command as soon as it
        starts (see `reset_interrupt`). Safe to call from another thread (see `DefaultAgent.cancel`)."""
        with self._lock:
            if self._process is None:
                self._interrupt_pending = True
            else:
                with suppress(ProcessLookupError):  # the command finished in the meantime
                    _kill_process_group(self._process)

    def reset_interrupt(self) -> None:
        """Drop a pending interrupt (the agent calls this when a new run starts)."""
        with self._lock:
            self._interrupt_pending = False

    def _check_finished(self, output: dict):
        """Raises Submitted if the output indicates task completion."""
        lines = output.get("output", "").lstrip().splitlines(keepends=True)
        if lines and lines[0].strip() == "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT" and output["returncode"] == 0:
            submission = "".join(lines[1:])
            raise Submitted(
                {
                    "role": "exit",
                    "content": submission,
                    "extra": {"exit_status": "Submitted", "submission": submission},
                }
            )

    def get_template_vars(self, **kwargs) -> dict[str, Any]:
        return recursive_merge(self.config.model_dump(), platform.uname()._asdict(), os.environ, kwargs)

    def serialize(self) -> dict:
        return {
            "info": {
                "config": {
                    "environment": self.config.model_dump(mode="json"),
                    "environment_type": f"{self.__class__.__module__}.{self.__class__.__name__}",
                }
            }
        }

    def _run(self, command: str, cwd: str, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
        """Like subprocess.run, but kills the whole process group on timeout so no children are orphaned."""
        limit = f"ulimit -v {self.config.memory_limit_mb * 1024} && " if self.config.memory_limit_mb else ""
        with self._lock:  # spawn and register atomically, so an interrupt() can never fall between the two
            self._process = process = subprocess.Popen(
                limit + command,
                shell=True,
                text=True,
                cwd=cwd,
                env=env,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            )
            if self._interrupt_pending:
                self._interrupt_pending = False
                _kill_process_group(process)
        try:
            stdout, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_group(process)
            stdout, _ = process.communicate()
            raise subprocess.TimeoutExpired(command, timeout, output=stdout)
        finally:
            with self._lock:
                self._process = None
        return subprocess.CompletedProcess(command, process.returncode, stdout=stdout)


def _kill_process_group(process: subprocess.Popen) -> None:
    os.killpg(process.pid, signal.SIGKILL) if os.name == "posix" else process.kill()
