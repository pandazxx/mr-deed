# Training the 3D-model copier's hints

!!! abstract "Overview"

    * `mini-extra cad-copier-gepa` learns the copier's "Modelling hints" block with
      [GEPA](https://github.com/gepa-ai/gepa) (issue #29): a *task model* runs the copier on parts,
      a *reflection model* reads what went wrong and rewrites the block, and a validation set decides
      which block wins.
    * This page is the operator's manual for runs that take days: every option, the budget
      arithmetic, how to stop and resume, and ready-to-copy commands.
    * The design, the measurements and the reasoning behind the defaults are in
      `docs/design/3d_model_copier.md` (milestone 5).

## Prerequisites

```bash
pip install 'mr-deed[gepa]'     # gepa>=0.1.4 on top of the copier's trimesh/manifold3d
mini-extra cad-copier-gepa --help
```

The copier runs on the host, so the CAD tools must be on `PATH` there: `solidcraft-cli` always (it
renders the pictures and, for the default backend, the design check), and `openscad` for
`--backend openscad` (a snapshot build with `--backend=manifold`; apt's 2021.01 is too slow on real
parts). The run script refuses to start without them; `just doctor` reports both. The nix dev shell
provides `openscad` (`pkgs.openscad-unstable`), and the Dockerfile in the design document installs both. Model access is configured per model with presets from `config/extra`:

| Preset | For | Needs |
|---|---|---|
| `gepa_ollama` | `ollama_chat/<model>` | `OLLAMA_API_BASE` or `model.model_kwargs.api_base=http://<host>:11434`; sets `num_ctx` 65536 |
| `gepa_claude` | `anthropic/claude-opus-5-5` and the other Claude models | `ANTHROPIC_API_KEY` in the environment (never on the command line); sets `max_tokens` |
| `gepa_openai_compatible` | `openai/<served-name>` on vLLM, llama.cpp, LM Studio, a gateway | `model.model_kwargs.api_base=http://<host>:<port>/v1` and `OPENAI_API_KEY` (any non-empty value for servers without auth) |

The two local presets set `cost_tracking: ignore_errors`, so local models report $0 and
`--max-cost` only ever counts the cloud model.

## Smoke test (minutes)

Synthetic parts with random dimensions need no download and no key. This checks the install, the
CAD tool, the model connection and the output layout before a long run is started:

```bash
mini-extra cad-copier-gepa -o smoke --train 3 --val 2 --val-runs 1 --max-rollouts 8 --step-limit 20 \
  --task-model ollama_chat/qwen3.8:27b --task-config gepa_ollama \
  --task-config model.model_kwargs.api_base=http://ollama.lan:11434 \
  --reflection-model ollama_chat/qwen3.8:27b --reflection-config gepa_ollama \
  --reflection-config model.model_kwargs.api_base=http://ollama.lan:11434
```

Synthetic parts are only a smoke test: the models worth training already pass them, so a real run
uses `--train 0 --val 0` and real parts.

## Building the real-part pool

The training data is real parts from Printables (issue #25). Fetch a pool once, then let the
optimizer split it:

```bash
mini-extra cad-copier-bench -o pool --printables 14 --fetch-only \
  --printables-category mechanical-parts --printables-category tools --printables-category engineering
```

This downloads up to 14 of the most-liked models per category (closed single STLs under 4 MB with
a Creative Commons licence; `pool/printables/skipped.json` says why others were left out) and writes
`pool/printables/manifest.json` with model, author, URL, licence, sha256 and mesh statistics. Only
the manifest matters afterwards: a training run re-downloads the listed files into
`<out-dir>/real_parts` and checks every sha256, so each run scores the same files.

`--real-manifest` (repeatable) splits the manifest's models into training and validation by
*model*, never one model on both sides. Models under a NoDerivatives licence are only ever
validated on (a learned block, or a rebuilt design, would be a derivative). `--real-val-share`
(default 0.3) and `--seed` fix the split; `--real-val` adds the fixed five-part set
(`config/extra/cad_copier_real_parts.json`) to validation on top.

Sizing the pool. Validation is what makes the result trustworthy, and it is the expensive part:
every accepted block is run on every validation part `--val-runs` times. The proof-of-concept runs
with two and six validation parts could not rank blocks at all (the same part swung from 0.0 to
0.91 between two runs of the same block). Plan for 12 or more validation parts at two runs each.

| Pool (`--printables N` × 3 categories) | Train / validation at `--real-val-share 0.3` | Rollouts per full validation (`--val-runs 2`) | Fits |
|---|---|---|---|
| 7 × 3 ≈ 20 models | 14 / 6 | 12 | a 2–3 day check of the pipeline |
| 14 × 3 ≈ 40 models | 28 / 12 | 24 | one week on one 27B server |
| 20 × 3 ≈ 60 models | 42 / 18 | 36 | two weeks, or a week with a faster task model |

## The command and its options

```bash
mini-extra cad-copier-gepa -o RUN_DIR --real-manifest pool/printables/manifest.json --train 0 --val 0 \
  --task-model MODEL [--task-config PRESET|key=value ...] \
  --reflection-model MODEL [--reflection-config PRESET|key=value ...] \
  [--backend solidcraft|openscad] [--step-limit N] [--max-rollouts N] [--max-cost USD] ...
```

| Option | Default | Meaning |
|---|---|---|
| `-o`, `--out-dir` | `cad_copier_gepa` | Everything lands here: GEPA's state, one directory per rollout, the result. Rerunning with the same directory resumes. |
| `--task-model` | `MRDEED_GEPA_TASK_MODEL`, else `MRDEED_MODEL_NAME` | The litellm name of the model that runs the copier (`ollama_chat/qwen3.8:27b`, `anthropic/claude-opus-5-5`, `openai/<name>`). |
| `--task-config` | none | Config files, preset names or `key=value` pairs merged on top of the backend's copier config, in order. Repeatable. |
| `--reflection-model` | `MRDEED_GEPA_REFLECTION_MODEL` | The model that rewrites the block from the rollouts' feedback. Stronger than the task model, or the run only confirms the seed. |
| `--reflection-config` | none | Same as `--task-config`, for the reflection model. Repeatable. |
| `--backend` | `solidcraft` | The CAD tool the copier writes for; chooses the system prompt, the design file and the seed hints. The learned block is backend-specific. |
| `--max-rollouts` | 150 | The budget in GEPA metric calls, counted across resumes (see below). |
| `--max-cost` | 0 (off) | Stop once the tracked spend of both models reaches this many dollars. Only cloud models count. |
| `--train`, `--val` | 20, 12 | Synthetic parts with random dimensions. `0` and `0` for a real-part run. |
| `--hold-out` | `open_box`, `t_slot_rail` | Synthetic shapes kept out of training (listed first in validation). Irrelevant with `--train 0 --val 0`. |
| `--val-runs` | 2 | Copier runs per validation part, averaged. One run is as noisy as the gains. |
| `--real-manifest` | none | Fetcher manifests, split by model into training and validation. Repeatable. |
| `--real-val-share` | 0.3 | Share of the manifest's trainable models used for validation. |
| `--real-val` | off | Add the fixed five-part set to validation. |
| `--seed` | 0 | Seeds the split, the synthetic dimensions and GEPA. |
| `--step-limit` | 30 | Copier steps per rollout. 30 is enough for a verdict on most parts; the copier's own default of 60 roughly doubles the time per rollout. |
| `--minibatch` | 3 | Rollouts the reflection model sees per proposal. |
| `--components` | `skills` | Prompt sections to optimize, in turn: `skills` (the Modelling hints) and `workflow` (the numbered steps). See below. |
| `--seed-skills` | the backend's hints | The starting hints; pass a previous run's `best_skills.md` to continue from it. |
| `--seed-workflow` | the backend's workflow | The starting workflow (`best_workflow.md` of a previous run). Checked against the contract before the run starts. |
| `--snapshots` / `--no-snapshots` | on | Offer the picture tool. Needs a vision-capable task model (`qwen3.8:27b` and the Claude models are). |

A key never goes on the command line: `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` are read from the
environment, and `summary.json` records model settings without keys.

## Training the workflow too

The hints say *what* to build from a face summary and a gate report; the Workflow section says *in
which order* to work: preflight, pictures, plan, script, submit, repair. Earlier runs showed GEPA
smuggling workflow changes into the hints ("write one primitive, submit, treat the gate report as
the spec") while the fixed Workflow still said "plan everything first", and the costliest failures
are workflow-level (steps burnt on analysis, a script rewritten a dozen times without being run).
`--components skills --components workflow` makes the steps a second candidate: GEPA alternates between the two
sections, each proposal rewrites one of them, and both are reported in `summary.json`
(`candidates` holds the pair) and as `best_skills.md` plus `best_workflow.md`.

The workflow is plain text. Everything that used to need a path or a command in the steps is a
host tool now: `inspect_source` (preflight and face summary of the source; SolidCraft converts the
mesh and reads the exact faces, OpenSCAD groups the mesh's facets) and `render_design` (runs
`rebuild.json` or renders `target.scad` and reports the candidate's volume, bounds and path). The
prompt's template variables stay in the yaml and in the tool descriptions, and the picture advice
lives with the snapshot tool, so the steps only say when to call what. A proposal that drops
`inspect_source` or `render_design`, or brings template syntax into the text, is **rejected
unrun**: it scores 0 without a rollout, so a careless reflection model costs minutes, not hours.
The reflection prompt tells it to keep the tool calls and file names and change the order, the
conditions and the advice, and it carries the rest of the system prompt (tools, vocabulary, Submit,
Budget, rendered once with placeholder paths and the section under rewrite marked), so the model
reads what it must not restate instead of guessing it. That costs about 2,500 tokens per reflection
call.

Alternating halves the proposals each section gets, so the first week-long run on a new model
stays `--components skills` for comparability with the measurements so far; the OpenSCAD backend
with a small task model is where the workflow proposals should pay first. A learned workflow is
used like the hints: `cad-copier --workflow run/best_workflow.md` (also on `cad-copier-bench`).

## Budget arithmetic

A *rollout* is one copier run on one part. GEPA's budget, `--max-rollouts`, counts *metric calls*,
and one metric call is one task, so a validation task with `--val-runs 2` is two rollouts. The run
spends them like this:

1. The seed block on the whole validation set first (`validation parts` metric calls).
2. Per proposal: the parent block on `--minibatch` training parts (the reflection model reads these
   trajectories), then the proposed block on the same parts. Six rollouts at `--minibatch 3`.
3. A proposal that beats its parent on the minibatch is run on the whole validation set
   (`validation parts × --val-runs` rollouts). The others are discarded.

Time per rollout, measured on one Ollama server with pictures and a 30-step limit:

| Task model | Per rollout | Rollouts per day |
|---|---|---|
| `qwen3.8:27b` | about 17 min | about 85 |
| `qwen3.5:9b` | about 8 min | about 180 |

So on the 27B, a 40-model pool (28 / 12) costs about 7 h per validated block and about 1.7 h per
discarded proposal. A week is roughly 25 proposals, half to two thirds of them validated. Set
`--max-rollouts` above what the clock allows (400 for a week on the 27B) and let the clock stop the
run, as below; the number is a safety cap, not the schedule.

Rollouts are sequential: one run uses one model server. Two runs with different `--seed` values on
two servers are the way to use more hardware.

The reflection model is cheap in comparison: one call per proposal, about 30 per week. With
`anthropic/claude-opus-5-5` ($4 input, $20 output per million tokens) the proof-of-concept run
spent $0.20 on three proposals, so a week is a few dollars; `--max-cost 20` is a generous guard.
A cloud *task* model is a different matter: a rollout with pictures and 30–60 steps sends a long
conversation many times. Measure one part before committing a week:

```bash
mini-extra cad-copier-bench -o probe --stl pool/printables/<one-file>.stl -m anthropic/claude-opus-5-5 -c gepa_claude
cat probe/results.json   # cost and steps of that part
```

## Stopping, resuming, running unattended

GEPA saves its state in `RUN_DIR/gepa` after every iteration (a proposal with its evaluations). Three ways to stop:

- Graceful: `touch RUN_DIR/gepa/gepa.stop`. The current evaluation finishes, the result is written.
  Delete the file before resuming.
- Hard: `timeout` or a kill. The rollout in flight is lost; everything before it is saved.
- Budget: `--max-rollouts` or `--max-cost` reached.

Rerunning the *same command* with the same `-o` resumes: GEPA reloads its candidates and scores,
the rollout directories keep counting up, and `--max-rollouts` is compared with the total across
resumes (raise it to continue a finished run). GEPA scores the seed on the validation set before
it reads the saved state; the adapter answers that pass from the state without rollouts, so a
resume costs only the iteration that was in flight. `summary.json` is rewritten at every end and its
`cost_this_invocation` covers only the last invocation. Keep the pool manifest, the seed and the
model options unchanged between resumes; a different `--seed` or manifest is a different split and
belongs in a new directory.

A week-long run belongs in a script, detached from the terminal, with the graceful stop scheduled
before a hard one:

```bash
#!/bin/bash
# week-long run: graceful stop after 6 d 20 h, hard stop at 7 d
cd ~/training && export MRDEED_SILENT_STARTUP=1   # ANTHROPIC_API_KEY exported in the login shell
(sleep $((6*86400 + 20*3600)); mkdir -p run/gepa; touch run/gepa/gepa.stop) &
timeout $((7*86400)) mini-extra cad-copier-gepa -o run ... > run.log 2>&1
echo "exit $?" >> run.log
```

```bash
chmod +x week.sh && setsid nohup ./week.sh > /dev/null 2>&1 &
tail -f ~/training/run.log                              # progress
ls ~/training/run/rollouts | wc -l                      # rollouts so far
tail -3 ~/training/run/gepa/run_log.txt                 # GEPA's last events
```

If the host is a container, keep `RUN_DIR` on a volume: a rebuild wipes `/tmp`.

## Example runs

Every example assumes a pool at `pool/printables/manifest.json`, the Ollama server at
`ollama.lan` and, for Claude, `ANTHROPIC_API_KEY` exported. Replace `-o` per run.

**Local task model, Claude as the reflection model (the week-long default).** The 27B does the
rollouts for free; Claude Opus 5.5 writes the proposals. SolidCraft backend, 40-model pool, 12
validation parts at two runs each:

```bash
mini-extra cad-copier-gepa -o run_sc_27b \
  --real-manifest pool/printables/manifest.json --real-val-share 0.3 --train 0 --val 0 --val-runs 2 \
  --task-model ollama_chat/qwen3.8:27b --task-config gepa_ollama \
  --task-config model.model_kwargs.api_base=http://ollama.lan:11434 \
  --reflection-model anthropic/claude-opus-5-5 --reflection-config gepa_claude \
  --step-limit 30 --max-rollouts 400 --max-cost 20 --minibatch 3 --seed 0
```

**The same on the OpenSCAD backend.** The 27B scored higher on every real part with OpenSCAD
(mean best IoU 0.74 against 0.68), and the 9B reached the gate in 29 of 42 rollouts against none
on SolidCraft, so for small task models this is the better starting point. The learned block is
backend-specific; do not seed one backend with the other's block. The OpenSCAD seeds are themselves
the result of this command run for a week (2026-12-22, validation 0.398 → 0.578 over 18 parts;
`docs/design/cad_copier_gepa_run3_27b_openscad.json`), so a new OpenSCAD run continues from them.

```bash
mini-extra cad-copier-gepa -o run_scad_27b --backend openscad \
  --real-manifest pool/printables/manifest.json --real-val-share 0.3 --train 0 --val 0 --val-runs 2 \
  --task-model ollama_chat/qwen3.8:27b --task-config gepa_ollama \
  --task-config model.model_kwargs.api_base=http://ollama.lan:11434 \
  --reflection-model anthropic/claude-opus-5-5 --reflection-config gepa_claude \
  --step-limit 30 --max-rollouts 400 --max-cost 20 --seed 0
```

**Training-part counts.** The pool size sets both sides of the split; three sizes and what they
buy:

```bash
# 20-model pool (14 / 6): a 2–3 day check that the pipeline learns anything on this model
mini-extra cad-copier-bench -o pool20 --printables 7 --fetch-only \
  --printables-category mechanical-parts --printables-category tools --printables-category engineering
mini-extra cad-copier-gepa -o run20 --real-manifest pool20/printables/manifest.json --train 0 --val 0 \
  --max-rollouts 150 ...

# 40-model pool (28 / 12): the week-long run above
mini-extra cad-copier-bench -o pool40 --printables 14 --fetch-only ...
mini-extra cad-copier-gepa -o run40 --real-manifest pool40/printables/manifest.json --train 0 --val 0 \
  --max-rollouts 400 ...

# 60-model pool (42 / 18, 36 rollouts per validation): two weeks on the 27B, or one week at --val-runs 1
mini-extra cad-copier-bench -o pool60 --printables 20 --fetch-only ...
mini-extra cad-copier-gepa -o run60 --real-manifest pool60/printables/manifest.json --train 0 --val 0 \
  --max-rollouts 800 ...
```

Two manifests can be combined (`--real-manifest a.json --real-manifest b.json`), and
`--real-val-share 0.25` moves parts from validation to training when the pool is large.

**Everything local.** No key, no cost: the 9B as the task model (8 min per rollout) and the 27B as
the reflection model. This is the configuration of the proof of concept; it needs the larger
validation set to produce a ranking.

```bash
mini-extra cad-copier-gepa -o run_local --backend openscad \
  --real-manifest pool/printables/manifest.json --train 0 --val 0 --val-runs 2 \
  --task-model ollama_chat/qwen3.5:9b --task-config gepa_ollama \
  --task-config model.model_kwargs.api_base=http://ollama.lan:11434 \
  --reflection-model ollama_chat/qwen3.8:27b --reflection-config gepa_ollama \
  --reflection-config model.model_kwargs.api_base=http://ollama.lan:11434 \
  --step-limit 30 --max-rollouts 800 --seed 0
```

**Claude as the task model.** Probe the cost first (above). Then the same command with the task
model swapped and `--max-cost` as the real budget:

```bash
mini-extra cad-copier-gepa -o run_claude \
  --real-manifest pool/printables/manifest.json --train 0 --val 0 --val-runs 2 \
  --task-model anthropic/claude-opus-5-5 --task-config gepa_claude \
  --reflection-model anthropic/claude-opus-5-5 --reflection-config gepa_claude \
  --step-limit 30 --max-rollouts 400 --max-cost 200 --seed 0
```

**An OpenAI-compatible server for either model** (vLLM, llama.cpp, LM Studio, Ollama's `/v1`):

```bash
  --reflection-model openai/<served-name> --reflection-config gepa_openai_compatible \
  --reflection-config model.model_kwargs.api_base=http://<host>:<port>/v1
```

**Continuing from a learned block.** A second round starts from the first round's result, on a
fresh split so the new validation parts are unseen:

```bash
mini-extra cad-copier-gepa -o run_round2 --seed-skills run_sc_27b/best_skills.md \
  --seed-workflow run_sc_27b/best_workflow.md --seed 1 ...
```

Copy the two files out of the run directory first if the next run writes to the same `-o`. A
larger `--minibatch` (5) is worth its extra rollouts in a second round: with 3 the week-long run
rejected 19 of 29 proposals, several of them on noise, since two-run scores of one part swing by
0.3. Drop from the pool the parts every candidate solved (score ≈ 1.0) and the parts none did
(≈ 0.0): they cost rollouts and move no ranking.

## Reading the result

| Path in `RUN_DIR` | Holds |
|---|---|
| `best_skills.md`, `best_workflow.md` | The winning text per trained component. Pass them to the copier with `--skills` / `--workflow` (`cad-copier`, `cad-copier-bench`). |
| `summary.json` | gepa version, backend, both models with their settings (no keys), cost of the last invocation, `components`, rollouts, the split (`train`, `val` as descriptions), `val_scores` per candidate, `best_idx`, every candidate (a dict of component texts). |
| `gepa/` | GEPA's state (`gepa_state.bin`, `candidates.json`, `run_log.txt`, `candidate_tree.html`). Resumable. |
| `rollouts/NNNNN_<part>/` | One copier run: `skills.md` (and `workflow.md`) it used, `cad_copier.traj.json`, the design, the exported STL, pictures. |
| `real_parts/` | The downloaded pool files. |

A score is the rollout's best IoU plus 0.25 for a pass, averaged over `--val-runs`; `val_scores[0]`
is the seed. The reflection model never sees a real part's name ("a real mechanical part"), so a
block cannot be keyed to the pool. Before shipping a block, confirm it on parts outside the run:

```bash
mini-extra cad-copier-bench -o check_seed --real -m ollama_chat/qwen3.8:27b \
  -c gepa_ollama -c model.model_kwargs.api_base=http://ollama.lan:11434
mini-extra cad-copier-bench -o check_best --real --skills run_sc_27b/best_skills.md -m ollama_chat/qwen3.8:27b \
  -c gepa_ollama -c model.model_kwargs.api_base=http://ollama.lan:11434
```

(`--real` is the fixed five-part set; `--real-val` keeps it out of training, so it is an honest
hold-out. `--backend openscad` applies here too.) The milestone's bar is the real-part mean of the
27B: 0.68 with SolidCraft and 0.74 with OpenSCAD at the time of writing.

## Pitfalls seen so far

- **Context length.** Ollama's default context is far too small for a copier run; `gepa_ollama`
  sets 65536. Without it the model forgets the task half-way and every rollout scores 0.
- **Pictures need a vision model.** `--no-snapshots` for text-only task models.
- **Validation size.** Six parts at one run each ranked blocks in the wrong order on held-out data.
  Twelve at two runs is the floor, not a luxury.
- **A stronger reflection model than the task model.** With equals, proposals restate the seed.
- **`--max-rollouts` counts tasks, not rollouts.** With `--val-runs 2`, the validation set costs
  twice its size in copier runs; size the budget from the arithmetic above.
- **Cost tracking.** Local presets report $0, so `--max-cost` guards only the cloud model. A cloud
  task model needs a probe first.
- **The task model's own scripts.** The copier lets the model run shell commands, and a 27B once
  probed a mesh with a point grid and `contains()` until the process held 15 GB; the host's OOM
  killer took it, and systemd's default `OOMPolicy=stop` then stopped the whole tmux pane, GEPA
  included. The copier configs cap each command at `environment.memory_limit_mb: 8192` (a
  `ulimit -v`), so such a script fails alone with a MemoryError. Lower it on small hosts; for a
  second line of defence run the script as `systemd-run --user --scope -p OOMPolicy=continue
  -p MemoryMax=12G training/week.sh`.
- **Containers.** A rebuild loses `/tmp` and anything not on a volume, including the OpenSCAD
  install if it is not in the image.
