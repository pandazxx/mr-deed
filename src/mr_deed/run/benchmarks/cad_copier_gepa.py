"""cad-copier-gepa: optimize the copier's modelling hints with GEPA (issue #29).

The candidate is the `{{ skills }}` block of the copier's system prompt (config/extra/cad_copier_skills.md is
the seed) and, with `--components skills --components workflow`, the `{{ workflow }}` steps too (cad_copier_workflow.md); a
proposed workflow that drops one of the host tools or brings in template syntax scores 0 without a rollout.
The host contract and every other template variable stay fixed. Each rollout runs
the copier on one part with the candidate and scores its best IoU plus a bonus for a pass. The reflection
model reads, per rollout, what the trajectory says went wrong: the last gate report, design-check refusals,
nudges, steps, pictures and the give-up text.

The intended training set is real parts: `--real-manifest` takes manifests written by the Printables fetcher
(`cad-copier-bench --printables N --printables-category ... --fetch-only`) and splits their models into
training and validation (never one model on both sides; models under a NoDerivatives licence stay out of
training). Synthetic parts with random dimensions (`--train`, `--val`) are the smoke-test configuration: the
models that matter already pass them. `--real-val` adds the fixed five-part set to validation. Validation
parts run twice each by default, since one run is as noisy as the gains. Everything lands in `--out-dir`:
`gepa/` is GEPA's resumable state, `rollouts/` one directory per copier run, `best_skills.md` and
`summary.json` the result.
"""

import importlib.metadata
import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

import gepa
import litellm
import typer
from gepa import EvaluationBatch
from jinja2 import StrictUndefined, Template

from mr_deed.agents.extra.cad_copier import CadCopierConfig
from mr_deed.config import get_config_from_spec
from mr_deed.models import GLOBAL_MODEL_STATS
from mr_deed.models.litellm_model import LitellmModel
from mr_deed.models.utils.retry import retry
from mr_deed.run.benchmarks.cad_copier import REAL_PARTS, summary
from mr_deed.run.benchmarks.utils.cad_parts import PARTS, Part, random_set
from mr_deed.run.benchmarks.utils.printables import fetch_listed
from mr_deed.run.extra.cad_copier import main as run_copier
from mr_deed.utils.cad_backends import BACKENDS
from mr_deed.utils.cad_gatekeeper import GatekeeperConfig
from mr_deed.utils.serialize import recursive_merge

logger = logging.getLogger("cad_copier_gepa")

SKILLS = "skills"
WORKFLOW = "workflow"
PASS_BONUS = 0.25
"""Added to the best IoU of a passing run, so a pass always beats the best failing IoU."""

_PREAMBLE = """An LLM agent rebuilds 3D parts from STL meshes as parametric CAD designs (a SolidCraft script or an
OpenSCAD model, depending on the backend). Its system prompt gives it the workflow (inspect the mesh, read a
face summary, write the design, export, submit to a gatekeeper that compares the result with the source and
reports IoU, deviation and the regions where material differs), the tool contract, the modelling vocabulary
and a section of modelling hints. {what} It currently reads:
```
<curr_param>
```

The rest of that prompt, fixed, for reference (do not rewrite it, do not repeat it; paths are placeholders):
```
<prompt>
```

Runs of the agent with it, each with what the trajectory shows went wrong (the agent sees only the
mesh, never the part's name or dimensions, and is never evaluated on the same part again):
```
<side_info>
```

{task} Return only the section's text within ``` blocks."""

REFLECTION_TEMPLATES = {
    SKILLS: _PREAMBLE.format(
        what='The section "Modelling hints" is what you improve.',
        task='Write a better "Modelling hints" section: short, concrete rules for turning face summaries and gate\n'
        "reports into the right features, generalized from these runs (no numbers of a particular part). Keep\n"
        "what works, fix what misled the agent, add what it lacked. Do not restate the workflow, the tool\n"
        "contract or the vocabulary, and stay under 40 lines.",
    ),
    WORKFLOW: _PREAMBLE.format(
        what='The numbered "Workflow" steps are what you improve.',
        task="Write better workflow steps: the order of the work, when to look at the part, when to submit a first\n"
        "candidate to get a gate report, how much analysis before writing, how many repairs before giving up,\n"
        "generalized from these runs (no numbers of a particular part). Keep the tool calls `inspect_source`,\n"
        "`render_design` and `compare_models` and the file names (they are the contract with the host; a workflow\n"
        "that drops one is rejected unrun), name files by their bare names (the task gives the real paths; never\n"
        "copy a `<...>` placeholder), do not restate the hints, the tool descriptions or the vocabulary, and stay\n"
        "under 40 lines.",
    ),
}
"""GEPA's reflection prompt per component; `<curr_param>` and `<side_info>` are GEPA's placeholders, `<prompt>`
is filled by `reflection_templates`."""

SECTIONS = {SKILLS: "<the current Modelling hints section>", WORKFLOW: "<the current Workflow section>"}


def reflection_templates(agent_config: dict, components: list[str]) -> dict[str, str]:
    """The reflection prompt per component, with the copier's system prompt rendered in (placeholders for the
    paths, pictures on, the gate's defaults) so the reflection model reads the tool contract, the vocabulary and
    the budget it must not restate, and sees where the section it rewrites sits."""
    config = CadCopierConfig(**agent_config)
    placeholders = {
        "stl": "<source>.stl",
        "out_dir": "<out_dir>",
        "candidate": "<out_dir>/target.stl",
        "snapshots": True,
        "iou_min": GatekeeperConfig.iou_min,
        "max_deviation_mm": GatekeeperConfig.max_deviation_mm,
    }
    templates = {}
    for component in components:
        sections = SECTIONS | {component: "<the section you are rewriting>"}
        prompt = Template(config.system_template, undefined=StrictUndefined).render(
            **config.model_dump(), **placeholders, **sections
        )
        templates[component] = REFLECTION_TEMPLATES[component].replace("<prompt>", prompt.strip())
    return templates


CONTRACT = ("inspect_source", "render_design")
"""The host tools a workflow must keep: without them the model has no face summary and no candidate."""


def workflow_problem(text: str) -> str:
    """Why a workflow cannot replace the backend's: '' when it can. The workflow is plain text (the prompt's
    template variables stay in the yaml and the tools) that keeps every host tool in play."""
    if "{{" in text or "{%" in text:
        return "the workflow is plain text: no template expressions"
    if dropped := [tool for tool in CONTRACT if tool not in text]:
        return f"the workflow dropped the tool(s) {dropped}"
    return ""


@dataclass
class Task:
    name: str
    stl: Path | None = None
    """A real part; otherwise `part` with `overrides` is written as the source."""
    part: Part | None = None
    overrides: dict = field(default_factory=dict)
    runs: int = 1
    """Runs averaged into the score: real parts are noisy."""

    def describe(self) -> str:
        return f"real part {self.name}" if self.stl else f"synthetic {self.part.name} with dimensions {self.overrides}"

    def shape(self) -> str:
        """What the reflection model may know of the part: never a real part's name, so learned hints cannot be
        keyed to it."""
        return "a real mechanical part" if self.stl else f"a synthetic {self.part.name.replace('_', ' ')}"


def score(passed: bool, best_iou: float) -> float:
    return best_iou + PASS_BONUS * passed


def text(message: dict) -> str:
    content = message.get("content") or ""
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)


def gate_reports(messages: list[dict]) -> list[dict]:
    """Every gatekeeper report in a trajectory: `compare_models` results, refused submissions and the report of
    a passing submission (kept on the exit message)."""
    reports = []
    for message in messages:
        if message.get("role") == "tool" and (start := text(message).find('{\n "passed"')) >= 0:
            reports.append(json.JSONDecoder().raw_decode(text(message)[start:])[0])
        if message.get("role") == "exit" and "gate" in message.get("extra", {}):
            reports.append(message["extra"]["gate"])
    return reports


def feedback(trajectory: dict, chars: int = 3000) -> str:
    """What a rollout tells the reflection model, cut to `chars`."""
    messages, info = trajectory["messages"], trajectory["info"]
    calls = [call["function"]["name"] for m in messages for call in m.get("tool_calls") or []]
    observations = [text(m) for m in messages if m.get("role") in ("tool", "user")]
    reports = gate_reports(messages)
    last = reports[-1] if reports else {}
    lines = [
        f"exit status: {info.get('exit_status')}; passed: {bool(last.get('passed'))}; "
        f"best IoU: {max((r.get('iou', 0.0) for r in reports), default=0.0)}",
        f"steps: {info['model_stats']['api_calls']} of {info['config']['agent'].get('step_limit')}; "
        f"gate checks: {len(reports)}; pictures taken: {calls.count('snapshot_models')}",
        f"nudges (too many steps without a gate check): {sum('without a gate check' in o for o in observations)}",
        f"design-check refusals (not a parametric rebuild): {sum('not a parametric rebuild' in o for o in observations)}",
    ]
    if last:
        compact = {k: last[k] for k in ("iou", "deviation", "volume_mm3", "error") if k in last}
        lines.append(f"last gate report: {json.dumps(compact)}")
        lines += [f"  region: {json.dumps(region)}" for region in last.get("regions", [])[:4]]
    else:
        lines.append("the gate was never reached: no candidate STL was checked")
    if (submission := (info.get("submission") or "").strip()).startswith("FAILED"):
        lines.append(f"give-up text: {' '.join(submission.split())[:600]}")
    return "\n".join(lines)[:chars]


@dataclass
class CadCopierAdapter:
    """GEPA adapter around the copier. `copier` holds the run script's options except the part and skills."""

    out_dir: Path
    copier: dict
    feedback_chars: int = 3000
    task_cost: float = 0.0
    propose_new_texts = None
    """GEPA's default proposer: the reflection model rewrites the block from the reflective dataset."""

    def __post_init__(self):
        rollouts = self.out_dir / "rollouts"
        self.n_rollouts = len(list(rollouts.iterdir())) if rollouts.exists() else 0
        self.resuming = (self.out_dir / "gepa" / "gepa_state.bin").exists()
        """Numbers the rollout directories; counted once so a resumed run continues the sequence."""

    def evaluate(self, batch: list[Task], candidate: dict[str, str], capture_traces: bool = False) -> EvaluationBatch:
        if skipped := self.problem(candidate) or self.seed_already_scored():
            # unrun: GEPA discards a proposal that scores below its parent, so no rollout is spent
            runs = [[{"name": task.name, "task": task.describe(), "score": 0.0, "problem": skipped}] for task in batch]
        else:
            runs = [[self.rollout(task, candidate) for _ in range(task.runs)] for task in batch]
        return EvaluationBatch(
            outputs=runs,
            scores=[mean(run["score"] for run in task_runs) for task_runs in runs],
            trajectories=runs if capture_traces else None,
        )

    def problem(self, candidate: dict[str, str]) -> str:
        return workflow_problem(candidate[WORKFLOW]) if WORKFLOW in candidate else ""

    def seed_already_scored(self) -> str:
        """GEPA scores the seed on the validation set before it loads a saved state, which then replaces the scores."""
        if not self.resuming:
            return ""
        self.resuming = False
        return "resumed: the saved GEPA state has the seed's validation scores"

    def rollout(self, task: Task, candidate: dict[str, str]) -> dict:
        rollout_dir = self.out_dir / "rollouts" / f"{self.n_rollouts:05d}_{task.name}"
        self.n_rollouts += 1
        rollout_dir.mkdir(parents=True)
        for component, text in candidate.items():
            (rollout_dir / f"{component}.md").write_text(text)
        started = time.monotonic()
        agent = run_copier(
            stl=task.stl or task.part.write(rollout_dir, **task.overrides),
            out_dir=rollout_dir,
            skills=rollout_dir / "skills.md" if SKILLS in candidate else None,
            workflow=rollout_dir / "workflow.md" if WORKFLOW in candidate else None,
            **self.copier,
        )
        self.task_cost += agent.cost
        record = {
            "name": task.name,
            "task": task.describe(),
            "shape": task.shape(),
            "dir": str(rollout_dir),
            "score": score(agent.passed, agent.best_iou),
        } | summary(agent)
        print(
            f"{rollout_dir.name}: {record['steps']} steps, best IoU {record['best_iou']:.3f}, score {record['score']:.3f},"
            f" {(time.monotonic() - started) / 60:.0f} min",
            flush=True,
        )
        return record

    def make_reflective_dataset(
        self, candidate: dict[str, str], eval_batch: EvaluationBatch, components_to_update: list[str]
    ) -> dict[str, list[dict]]:
        records = []
        for task_runs in eval_batch.trajectories:
            for run in task_runs:
                trajectory = json.loads((Path(run["dir"]) / "cad_copier.traj.json").read_text())
                submission = trajectory["info"].get("submission") or "(no submission)"
                report = f"score {run['score']:.3f} (best IoU, +{PASS_BONUS} for a pass)\n" + feedback(
                    trajectory, self.feedback_chars
                )
                # the agent's own words name the source file: keep the part anonymous
                records.append(
                    {
                        "Inputs": f"the STL of {run['shape']}",
                        "Generated Outputs": submission.replace(run["name"], "the part")[:600],
                        "Feedback": report.replace(run["name"], "the part"),
                    }
                )
        return {component: records for component in components_to_update}


class ReflectionLM(LitellmModel):
    """GEPA's `reflection_lm`: plain text in and out (no bash tool), with LitellmModel's config, retries and cost
    tracking, so a provider is configured the same way for the copier and the reflection. It relies on
    LitellmModel's `abort_exceptions` and `_calculate_cost`: change them together."""

    cost = 0.0

    def __call__(self, prompt: str | list[dict]) -> str:
        messages = [{"role": "user", "content": prompt}] if isinstance(prompt, str) else prompt
        for attempt in retry(logger=logger, abort_exceptions=self.abort_exceptions):
            with attempt:
                response = litellm.completion(
                    model=self.config.model_name, messages=messages, **self.config.model_kwargs
                )
        cost = self._calculate_cost(response)["cost"]
        GLOBAL_MODEL_STATS.add(cost)
        self.cost += cost
        return response.choices[0].message.content


def no_derivatives(record: dict) -> bool:
    """A licence without derivatives: a learned block or a rebuilt design would be one, so such a model is
    only ever validated on, never trained on."""
    return "NoDerivatives" in record["license"].replace(" ", "")


def split_real(records: list[dict], val_share: float, seed: int) -> tuple[list[dict], list[dict]]:
    """Split manifest records by model into training and validation; NoDerivatives models go to validation."""
    models = sorted({record["id"]: record for record in records}.values(), key=lambda record: record["id"])
    random.Random(seed).shuffle(models)
    trainable = [record for record in models if not no_derivatives(record)]
    n_train = round(len(trainable) * (1 - val_share))
    return trainable[:n_train], trainable[n_train:] + [record for record in models if no_derivatives(record)]


def datasets(
    seed: int,
    n_train: int,
    n_val: int,
    hold_out: list[str],
    val_runs: int = 2,
    real: tuple[list[dict], list[dict]] = ([], []),
    real_dir: Path = Path("real_parts"),
) -> tuple[list, list]:
    """Training: synthetic parts of every shape but the held-out ones, and the `real` training records.
    Validation: other synthetic parts, the held-out shapes first (a small validation set still tests them),
    and the `real` validation records, each run `val_runs` times."""
    train_parts = [part for part in PARTS if part.name not in hold_out]
    val_parts = [part for part in PARTS if part.name in hold_out] + train_parts
    train = [Task(name, part=part, overrides=o) for name, part, o in random_set(seed, n_train, train_parts)]
    val = [
        Task(name, part=part, overrides=o, runs=val_runs) for name, part, o in random_set(seed + 1, n_val, val_parts)
    ]
    if any(real):
        train += [Task(path.stem, stl=path) for path in fetch_listed(real[0], real_dir)]
        val += [Task(path.stem, stl=path, runs=val_runs) for path in fetch_listed(real[1], real_dir)]
    return train, val


def model_record(name: str, model_config: dict) -> dict:
    """Which model, provider and settings (`num_ctx`, `api_base`, ...) produced the numbers; never an API key."""
    kwargs = {k: v for k, v in model_config.get("model_kwargs", {}).items() if "key" not in k}
    return {"model": name, "provider": name.partition("/")[0], "model_kwargs": kwargs}


app = typer.Typer(add_completion=False)


@app.command()
def main(
    out_dir: Path = typer.Option(Path("cad_copier_gepa"), "-o", "--out-dir", help="State, rollouts and result"),
    task_model: str = typer.Option(
        os.getenv("MRDEED_GEPA_TASK_MODEL") or os.getenv("MRDEED_MODEL_NAME"),
        "--task-model",
        help="Model that runs the copier, e.g. ollama_chat/qwen3.8:27b, openai/<name>, anthropic/claude-sonnet-5-5",
    ),
    backend: str = typer.Option("solidcraft", help=f"The copier's CAD tool: {', '.join(BACKENDS)}"),
    task_config: list[str] = typer.Option(
        [], "--task-config", help="Config files or key=value pairs for the task model (e.g. gepa_ollama)"
    ),
    reflection_model: str = typer.Option(
        os.getenv("MRDEED_GEPA_REFLECTION_MODEL"), "--reflection-model", help="Model that rewrites the block"
    ),
    reflection_config: list[str] = typer.Option(
        [], "--reflection-config", help="Config files or key=value pairs for the reflection model"
    ),
    max_rollouts: int = typer.Option(150, help="Budget: part evaluations (GEPA metric calls)"),
    max_cost: float = typer.Option(0.0, help="Stop when the tracked spend of both models reaches this (0: no limit)"),
    n_train: int = typer.Option(20, "--train", help="Synthetic training parts (smoke tests; use 0 with real parts)"),
    n_val: int = typer.Option(12, "--val", help="Synthetic validation parts"),
    val_runs: int = typer.Option(2, help="Runs per validation part, averaged (one run is as noisy as the gains)"),
    hold_out: list[str] = typer.Option(["open_box", "t_slot_rail"], help="Shapes only in validation"),
    real_manifest: list[Path] = typer.Option(
        [], help="Fetcher manifests of real parts, split by model into training and validation"
    ),
    real_val_share: float = typer.Option(0.3, help="Share of the --real-manifest models used for validation"),
    real_val: bool = typer.Option(False, help="Add the fixed real-part set to validation"),
    seed: int = typer.Option(0),
    step_limit: int = typer.Option(30, help="Copier step limit per rollout"),
    minibatch: int = typer.Option(3, help="Rollouts the reflection model sees per proposal"),
    components: list[str] = typer.Option(
        [SKILLS],
        help=f"Sections of the prompt to optimize, in turn: {SKILLS} (modelling hints), {WORKFLOW} (the steps)",
    ),
    seed_skills: Path | None = typer.Option(None, help="The starting hints (default: the backend's)"),
    seed_workflow: Path | None = typer.Option(None, help="The starting workflow (default: the backend's)"),
    snapshots: bool = typer.Option(True, help="Offer pictures (needs a vision-capable task model)"),
) -> dict:
    if not task_model or not reflection_model:
        raise typer.BadParameter("Both --task-model and --reflection-model are needed (no fallback between them)")
    if unknown := set(hold_out) - {part.name for part in PARTS}:
        raise typer.BadParameter(f"Unknown parts {sorted(unknown)}")
    if backend not in BACKENDS:
        raise typer.BadParameter(f"Unknown backend {backend}; available: {list(BACKENDS)}")
    if unknown := set(components) - set(REFLECTION_TEMPLATES):
        raise typer.BadParameter(f"Unknown components {sorted(unknown)}; available: {list(REFLECTION_TEMPLATES)}")
    litellm.suppress_debug_info = True  # no "Give Feedback / Get Help" banner on every retried connection error
    seeds = {SKILLS: seed_skills or BACKENDS[backend].skills, WORKFLOW: seed_workflow or BACKENDS[backend].workflow}
    seed_candidate = {component: seeds[component].read_text().strip() for component in components}
    if WORKFLOW in seed_candidate and (problem := workflow_problem(seed_candidate[WORKFLOW])):
        raise typer.BadParameter(f"{seeds[WORKFLOW]}: {problem}")
    task_spec = [str(BACKENDS[backend].config), *task_config, f"agent.step_limit={step_limit}"]
    reflection_settings = recursive_merge(*[get_config_from_spec(spec) for spec in reflection_config]).get("model", {})
    reflection = ReflectionLM(**(reflection_settings | {"model_name": reflection_model}))
    # a wrong key or model name must fail here, not after the first minibatch: GEPA treats a failed reflection
    # as "no proposal" and would spend the parent's rollouts on every iteration
    print(f"reflection model {reflection_model} answered the probe: {reflection('Reply with the single word OK.')!r}")
    adapter = CadCopierAdapter(
        out_dir,
        {
            "model_name": task_model,
            "backend": backend,
            "config_spec": task_spec,
            "cost_limit": None,
            "iou_min": GatekeeperConfig.iou_min,
            "max_deviation_mm": GatekeeperConfig.max_deviation_mm,
            "snapshots": snapshots,
            "check_design": True,
        },
    )
    records = [record for manifest in real_manifest for record in json.loads(manifest.read_text())]
    real_train, real_validation = split_real(records, real_val_share, seed)
    if real_val:
        real_validation += json.loads(REAL_PARTS.read_text())
    real = real_train, real_validation
    train, val = datasets(seed, n_train, n_val, hold_out, val_runs, real, out_dir / "real_parts")
    result = gepa.optimize(
        seed_candidate=seed_candidate,
        trainset=train,
        valset=val,
        adapter=adapter,
        reflection_lm=reflection,
        max_metric_calls=max_rollouts,
        stop_callbacks=[lambda state: 0 < max_cost <= adapter.task_cost + reflection.cost],
        perfect_score=1 + PASS_BONUS,
        reflection_minibatch_size=minibatch,
        reflection_prompt_template=reflection_templates(
            recursive_merge(*[get_config_from_spec(spec) for spec in task_spec])["agent"], components
        ),
        run_dir=str(out_dir / "gepa"),
        seed=seed,
    )
    for component, text in result.best_candidate.items():
        (out_dir / f"best_{component}.md").write_text(text + "\n")
    task_settings = recursive_merge(*[get_config_from_spec(spec) for spec in task_spec]).get("model", {})
    record = {
        "gepa_version": importlib.metadata.version("gepa"),
        "backend": backend,
        "components": components,
        "task_model": model_record(task_model, task_settings),
        "reflection_model": model_record(reflection_model, reflection_settings),
        "cost_this_invocation": {"task": adapter.task_cost, "reflection": reflection.cost},
        "rollouts": result.total_metric_calls,
        "seed": seed,
        "train": [task.describe() for task in train],
        "val": [task.describe() for task in val],
        "best_idx": result.best_idx,
        "val_scores": result.val_aggregate_scores,
        "candidates": result.candidates,
    }
    (out_dir / "summary.json").write_text(json.dumps(record, indent=2))
    print(
        f"best val score {result.val_aggregate_scores[result.best_idx]:.3f} (seed: {result.val_aggregate_scores[0]:.3f})"
    )
    print(f"best {', '.join(components)}: {out_dir}/best_<component>.md")
    return record


if __name__ == "__main__":
    app()
