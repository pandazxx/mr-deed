# 3d-model copier: feasibility study (issue #19)

!!! abstract "Verdict"

    * **Feasible** for prismatic and turned mechanical parts (plates, brackets, housings, shafts:
      anything a human would model with sketch + extrude/revolve + holes + fillets). The whole
      headless chain was exercised in the agent container on 2026-12-13 (results below).
    * **Not feasible** for organic or scanned free-form meshes. The gatekeeper would never pass, so
      the agent must detect this early and give up with a clear message.
    * **Recommended backend: SolidCraft**, driven through `solidcraft-cli` JSON scripts from the
      agent's `bash` tool. Mitcad is a credible second backend behind the same workflow; FreeCAD is
      a consumer of the output (via STEP), not a modelling backend; Fusion 360 should be dropped.
    * **One correction to the issue's plan:** step 2 ("turn the mesh into model") must not be the
      deliverable, nor the source of truth for the comparison. SolidCraft's analytic mesh
      reconstruction produced a wrong solid on a trivial plate (see spike). The LLM-written
      parametric rebuild *is* the product; the faceted conversion is only a reference for feature
      extraction and in-CAD comparison.
    * Terminology: the issue says "mr-deed model". In this codebase a `Model` is a language-model
      interface; what #19 needs is a **run script + agent config + one host tool** (the gatekeeper).

## 1. Feasibility

### What the problem is

Recovering an editable CAD program from a triangle mesh is "mesh-to-CAD reverse engineering". The
current research systems all use the loop the issue sketches: generate a CAD program, execute it in
a real kernel, measure volumetric IoU / Chamfer distance against the target, edit, repeat:

- CADFit (ICML 2026) builds the program from parametric operations (extrude, revolve, fillet,
  chamfer, booleans), validates every step in a CAD kernel and prunes by IoU.
- StepCAD (arXiv 2610.03799) uses a state-conditioned policy plus IoU-guided tree search over
  local program edits.
- CADReasoner (CVPR 2026) is a vision-language model that iteratively rewrites a CadQuery program
  from the geometric discrepancy; its invalid-program rate fell from 16.2 % to 3.1 % over five
  iterations on the MCB dataset.

Those systems use trained policies; mr-deed replaces the policy with a general-purpose LLM and a
tool loop, which is exactly what mr-deed is for. The architecture in #19 is therefore sound. The
risk is not the loop, it is (a) whether off-the-shelf LLMs can author correct CAD scripts for real
parts and (b) whether the kernel-side tooling is good enough headless. The spike addresses (b)
and gives a cheap way to measure (a).

### Spike: the full chain, headless, in this container

Test part: a 60 × 40 × 8 mm plate, a Ø12 × 10 mm boss, two Ø6 through-holes (made with
`trimesh`, exported as binary STL, 788 triangles). The "candidate" rebuild deliberately places one
hole 2 mm off, to see whether the gatekeeper finds it.

| Step | Command (abridged) | Result |
|---|---|---|
| Install | `pip install solidcraft` (pure-Python wrapper; first run downloads the 152 MB `solidcraft-cli` 0.63.0) | works, ~20 s |
| Load STL | `solidcraft eval source.stl` | closed mesh body, volume 19 877.49 mm³, bbox 60×40×18, 788 mesh faces |
| Mesh → solid, analytic | `mesh.convert {method: reconstruct, tolerance: 0.05}` | **wrong**: 7 faces, volume 33 351 mm³, bbox grown by ~6 mm in X and Y |
| Mesh → solid, faceted | `mesh.convert {method: standard, tolerance: 0.05}` | correct: 10 faces (7 planes, 3 cylinders), volume 19 878.58 mm³ |
| Parametric rebuild | 8-step JSON script: 4 `parameters.add`, `solid.box`, `solid.cylinder join`, 2 × `solid.hole through` | 10 faces, volume 19 878.58 mm³; `--save target.sc --out target.stl/.step` |
| In-CAD gatekeeper | `file.insert_step target.step` + `inspect.compare {a: source, b: Target, tolerance: 0.05}` | "2 regions differ": 94.19 mm³ only in source, 94.19 mm³ only in Target, max deviation 2.003 mm, region centres at x≈53 and x≈49 (the two hole positions), `faces_b: [9]` names the offending hole face |
| External gatekeeper | `trimesh` + `manifold3d` booleans | IoU 0.9905; the same two 94 mm³ regions with centre and bbox; two-sided max deviation 1.998 mm |
| Editability | `solidcraft script target.sc` → 8-step script that re-evaluates to the same volume; `solidcraft eval target.sc --param hole_dia=8mm` | rebuilds with the new value (19 526.7 mm³) |
| Mitcad, same STL | `mitcad-cli import source.stl`, then `run` with `{"cmd": "add_feature", "def": {"type": "mesh_convert", "mode": "faceted", ...}}` plus an `expect` volume check, `export --bodies F2.b0` | closed solid, 199 faces (coplanar triangles merged, cylinders stay 64 facets), volume 19 877.49 mm³, IoU 1.0 against the source; `mode: analytic` refuses the part ("not a constant-section prism") instead of guessing |
| Cross-tool | Mitcad `import-solidcraft converted.sc` (history import) and `import converted.step`; FreeCAD imports the STEP | both imports give the right body; the `.sc` import warns that Mitcad 0.88 reads SolidCraft formats up to 63 and the file is format 90, so unknown features would become placeholders |

Takeaways:

- Everything the workflow needs exists headless in SolidCraft today: import, measurement, scripted
  modelling with named parameters, body comparison with localized regions, STL/STEP/.sc export,
  and a lossless design ↔ script round trip.
- SolidCraft's `inspect.compare` already does steps 7 and 8 of the issue (detect difference,
  localize it to faces of the candidate). When the comparison body came from the broken analytic
  conversion, the kernel boolean failed (SMLib tolerance tests) and the region volumes were
  "sampled" instead of exact, so the external mesh-based gatekeeper should be the **authority**
  and the in-CAD compare the **hint source**.
- The IoU ceiling is set by tessellation: the exact rebuild versus the source STL gives 0.9905
  against a theoretical 0.9906 for the shifted hole, i.e. the chord error of `--quality fine` costs
  about 1e-4. A pass threshold around IoU ≥ 0.995 and max deviation ≤ 0.1 mm (configurable) is
  realistic for small parts; scale the deviation tolerance with the part's bounding box.

### What limits feasibility

- **Feature recognition quality.** Faceted conversion kept the cylinders of a clean synthetic
  mesh; real STLs (slicer exports, Thingiverse) have coarser chords, fillets as facet bands and
  sometimes non-manifold edges. SolidCraft refuses open/non-manifold meshes unless
  `repair: true`; Mitcad has Repair Mesh with hole filling. Expect a preflight repair step and some
  parts that still fail there.
- **The reconstruct bug.** The analytic mode must be treated as untrusted until the upstream issue
  is fixed; the workflow below never depends on it.
- **Pose.** An STL has no datum. The agent rebuilds in the source frame; the gatekeeper must not
  silently re-align, or it will hide a translated feature. Offer rigid alignment only as an explicit
  option.
- **Cost.** SolidCraft's own measurements (docs/python-api.md, Nov 2026) put a small modelling task
  at 13–17 ¢ on Sonnet/Opus 5.5 via plain MCP, 3–6 ¢ via a scripted API. A copier run is several
  such tasks plus the repair loop, so a `cost_limit` of a few dollars per part is the right order
  of magnitude; the run script should expose it.
- **Fast-moving dependency.** SolidCraft 0.63.0 was released on 2026-12-13; Mitcad 0.88.0 on
  2026-12-12. Pin the CLI version in the Docker image and in `pyproject.toml`.

## 2. CAD tool advice

| | SolidCraft | Mitcad | FreeCAD | Fusion 360 |
|---|---|---|---|---|
| Headless on Linux | `solidcraft-cli` (tar.gz, deb, AppImage, `pip install solidcraft`); verified here | `mitcad-cli` inside a 404 MB AppImage; needs system OpenGL/glib libs but no display; verified in the image built from the sample Dockerfile | `freecadcmd` (apt/conda) | none; Windows/macOS GUI or cloud Automation API |
| Mesh import → solid | `mesh.convert` standard (faceted, keeps planes/cylinders) or reconstruct (buggy) | `mesh_convert` faceted (≤500 k tris; exact, but no cylinder recognition: 199 faces on the test part) or analytic (single straight extrusion only, ≤50 k tris; refused the stepped test part); the converter is adapted from SolidCraft's, so the reconstruct caveat may carry over; Segment Mesh + Fit Surface report fitted radii and deviation | `Part.Shape.makeShapeFromMesh` + `makeSolid`: faceted only, no recognition | n/a |
| Scripted modelling | JSON command list = the design's timeline; `run --param`, `eval`, `expect`, `--results`; Python API; MCP | JSON scripts with `expect` checks; MCP; macros | Python API (very capable, but FreeCAD's own scripting model, not JSON) | Python add-ins in GUI only |
| Compare bodies | `inspect.compare` (regions, volumes, faces), `inspect.interference`, `compare_picture` | `point_cloud_deviation`, `interference`, `diff --geometry` between designs | none built in | n/a |
| Export | STL (chord-controlled), STEP AP242, 3MF, OBJ, .sc | STL, STEP, BRep, 3MF, .mitcad | STEP, STL | n/a |
| Opens the others' output | FreeCAD `.FCStd` (in) | SolidCraft `.sc` **with history**, FreeCAD `.FCStd` with history, `.f3d` | STEP (no history) | — |
| Licence | MIT / Apache-2.0 | MIT (Qt, OCCT LGPL) | LGPL | proprietary |

**Recommendation.** Build on **SolidCraft** first:

1. The JSON script is simultaneously the thing the LLM writes, the thing `run` executes, the
   thing `script` regenerates from a saved design, and the artifact a human can diff. No glue
   format is needed.
2. One artifact (`target.sc`) satisfies two of the issue's three targets: SolidCraft natively and
   Mitcad with history; a STEP export covers FreeCAD.
3. Installation is a `pip install` with no system packages, so it fits the existing
   `LocalEnvironment` and `DockerEnvironment` without a custom image.
4. Measurement and comparison tooling is the richest of the four, and it is already designed for
   agents (`expect`, `delta`, `dry_run`, structured MCP results).

### OpenSCAD as a second backend (issue #30)

`mini-extra cad-copier --backend openscad` (and the same flag on `cad-copier-bench`) runs the same
agent, gate and pictures with OpenSCAD as the modelling tool: the system prompt
`config/extra/cad_copier_openscad.yaml` teaches the `.scad` vocabulary, the model is written to
`target.scad` and rendered with `openscad --backend=manifold -o target.stl`, and the design check
(`mr_deed.utils.cad_backends.openscad_problem`) refuses a copy. What a backend is, in code, is a
`Backend` record (config, default hints, design file name, design check); the agent takes the check
as a callable, so a third backend is a yaml and a function, not an `if`.

| | SolidCraft | OpenSCAD |
|---|---|---|
| What the model writes | a JSON command list in a vocabulary of its own | a `.scad` program: a language the models have read a lot of, with variables, loops and arithmetic |
| Deliverable | `target.sc` (history, opens in SolidCraft and Mitcad) + STEP | `target.scad`: plain text, `-D L=70` re-renders with a new value, no CAD application needed to edit or diff |
| B-rep / STEP | yes | no: meshes only (STL, 3MF, OBJ), so no STEP deliverable (FreeCAD can convert the mesh, without history) |
| Feature reading | `mesh.convert` + `model.faces` (kernel faces, exact), `inspect.compare` names the faces that differ | `mini-extra cad-faces part.stl`: the mesh's coplanar facets grouped as planes and the smooth facet runs fitted as cylinders (axis, radius, axis point), which gives the same summary without a kernel; the gate's regions and the pictures carry the repair |
| Rounds, chamfers, threads | `solid.fillet`, `solid.chamfer` on edges | `minkowski`, `offset`, `hull` constructions (or BOSL2, not shipped) |
| Copy to refuse | a `Mesh*` feature in the timeline | `import()`, `surface()`, or a `polyhedron()` with more than 50 points, checked on the CSG tree `openscad -o target.csg` writes (includes and variables resolved, no geometry evaluated, milliseconds) |
| Install | one static binary or `pip install solidcraft` | apt's 2021.01 lacks `--backend=manifold` (CGAL booleans take minutes on real parts); use a snapshot AppImage (the Dockerfile layer below) |
| Pictures | `solidcraft-cli snapshot` | the same: `snapshot_models` renders with SolidCraft whatever the backend, so an OpenSCAD-only image runs with `--no-snapshots` |

Where it stands: see milestone 6 below for the measurements against the SolidCraft numbers.

Keep **Mitcad** as the second CAD-kernel backend behind the same workflow: its reverse-engineering tools
(Segment Mesh, Fit Surface, Mesh Section) give better fitted-feature reports than SolidCraft's
`body_topology`, and its analytic conversion is honest about its scope. It needs the Docker image
below (OpenGL/glib libraries and an X server), so it is a follow-up, not the first milestone. Treat
**FreeCAD** as an output consumer only. Drop **Fusion 360**: no Linux build and no local headless
mode, so it cannot run inside a mr-deed environment at all.

## 3. Workflow advice

Revised from the ten steps in the issue. Three kinds of step, coloured in the chart: **grey** steps
are deterministic CLI/shell work the agent runs through `bash`; **orange** steps are the LLM's own
reasoning turns; **green** steps are host `Tool`s that run in the mr-deed process, outside the
environment, so their verdict cannot be faked by the model.

```mermaid
flowchart TD
    A[0 Preflight: eval STL, closed? units, bbox, triangles] -->|open mesh| A2[repair or fail fast]
    A --> B[1 Reference B-rep: mesh.convert standard; model.faces / body_topology; snapshots]
    B --> C[2 LLM: feature list with dimensions in source frame]
    C --> D[3 LLM: write rebuild.json with parameters.add + features]
    D --> D2[3b solidcraft run --save --out STL/STEP]
    D2 --> E[4 Gatekeeper tool: IoU, two-sided deviation, regions]
    E -->|pass| F[6 Submit tool: refuses unless the last gatekeeper call passed]
    E -->|fail| G[5 LLM: map regions to features via inspect.compare faces_b; timeline.edit or edit script]
    G --> D2

    classDef det fill:#e0e0e0,stroke:#616161,color:#212121
    classDef llm fill:#ffe0b2,stroke:#ef6c00,color:#212121
    classDef tool fill:#c8e6c9,stroke:#2e7d32,color:#212121
    class A,A2,B,D2 det
    class C,D,G llm
    class E,F tool
```

Legend: grey = deterministic (`bash` in the environment), orange = LLM turn, green = host tool.

0. **Preflight (deterministic).** `solidcraft eval source.stl`: require `closed: true`, record
   volume, bbox and triangle count. If open, try `mesh.convert {repair: true}` or a `trimesh`
   repair once, otherwise exit with a clear "mesh not closed" status. Too many triangles → reduce
   with `mesh.reduce` for the reference only, never for the gatekeeper.
1. **Reference B-rep (deterministic).** `mesh.convert {method: standard}` on the imported body,
   then `model.faces` (or MCP `body_topology faces=cylinders`): every plane normal, every cylinder
   axis, origin and radius, areas and centroids. This replaces "extract key features [LLM]" with
   kernel-measured features; the LLM only has to interpret them. Add `snapshot` images from a few
   views for multimodal models, and `mesh.section_stack` profiles for revolved or stepped parts.
2. **Feature plan (LLM).** A short list: base body, additive features, subtractive features,
   each with dimensions and positions in the source frame and a named parameter.
3. **Rebuild (LLM writes, CLI executes).** One JSON script, `parameters.add` first, then features,
   run with `--results` so each step's created/changed bodies come back, and `--save target.sc
   --out target.stl --quality fine` plus a STEP export. Encourage `expect` per stage (volume,
   bbox) so an obviously wrong step fails inside the kernel rather than at the gatekeeper.
4. **Gatekeeper (host tool, deterministic).** Inputs: source STL, candidate STL. Outputs: IoU via
   manifold booleans, two-sided max/mean surface deviation, and the connected components of
   `source − candidate` and `candidate − source` with volume, centre and bbox. Verdict against
   configurable thresholds. Implemented with `trimesh` + `manifold3d` as an optional extra
   (`mr-deed[cad]`); no CAD kernel involved, so it is independent of the backend and cannot be
   bypassed by a backend bug.
5. **Repair loop (LLM).** For each failing region, ask SolidCraft's `inspect.compare` which
   candidate faces hold it (`faces_b`), map those to timeline features, and fix with
   `timeline.edit` on the saved design or by editing the script and re-running. Bounded by the
   usual `step_limit` / `cost_limit`.
6. **Submit.** The submission handler refuses `COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT` unless the
   last gatekeeper call passed (the same nudge mechanism as `empty_submission`), and the
   deliverable is the saved design, the script, the STEP and the gatekeeper report.

### How it maps onto mr-deed

- `run/extra/cad_copier.py`: typer entry point taking `--stl`, `--out-dir`, thresholds and the
  usual model/cost options; builds the `DefaultAgent` with one host tool.
- `config/extra/cad_copier.yaml`: system prompt with the SolidCraft script vocabulary (the commands
  above, units are mm, Z up), the workflow, and the submission protocol; `environment.timeout`
  raised because `run` on a large mesh can take tens of seconds.
- `agents/utils/cad_gatekeeper.py` (or a `Tool` defined in the run script): ~40 lines of
  `trimesh`/`manifold3d`.
- Environment: `LocalEnvironment` with `pip install solidcraft`, or `DockerEnvironment` with the
  image below; a Mitcad variant is a second yaml, not new Python.

### Sample Docker image

One image with both CAD backends, the gatekeeper libraries and mr-deed, for `DockerEnvironment`
(`environment: {type: docker, image: mr-deed-cad}`) or for running the whole agent inside it.

```dockerfile
# Headless CAD toolchain for the 3d-model copier (issue #19):
# SolidCraft CLI, Mitcad CLI, the mesh gatekeeper libraries and mr-deed.
FROM python:3.11-slim-bookworm

ARG SOLIDCRAFT_VERSION=0.63.0
ARG MITCAD_VERSION=0.88.0
ARG OPENSCAD_SNAPSHOT=2026.12.17

ENV DEBIAN_FRONTEND=noninteractive \
    # software OpenGL for Mitcad renders; `solidcraft-cli snapshot` picks Mesa's lavapipe (Vulkan) itself
    LIBGL_ALWAYS_SOFTWARE=1 \
    MITCAD_NO_UPDATE_CHECK=1 \
    # the pip wrapper `solidcraft` must use the pinned CLI below, never download one at run time
    SOLIDCRAFT_CLI=/usr/local/bin/solidcraft-cli \
    SOLIDCRAFT_NO_DOWNLOAD=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git \
        # Mitcad's AppImage bundles Qt 6 and OCCT but takes these from the system (ldd of 0.88.0)
        libgl1 libegl1 libglx0 libopengl0 libglib2.0-0 libwayland-client0 libwayland-cursor0 \
        libx11-xcb1 libxkbcommon0 libfontconfig1 libdbus-1-3 \
        # software GPU: Mesa llvmpipe (OpenGL) and lavapipe (Vulkan, used by `solidcraft-cli snapshot`)
        libgl1-mesa-dri libvulkan1 mesa-vulkan-drivers \
        # the one library the OpenSCAD AppImage below leaves to the system (ldd of the 2026.12.17 snapshot)
        libharfbuzz0b \
    && rm -rf /var/lib/apt/lists/*

# SolidCraft CLI: one binary (needs only libc), checked against the release's SHA256SUMS.txt
RUN set -eux; cd /tmp; \
    base=https://github.com/tangency-labs/solidcraft/releases/download/v${SOLIDCRAFT_VERSION}; \
    tgz=solidcraft-cli-${SOLIDCRAFT_VERSION}-linux-x86_64.tar.gz; \
    curl -fsSLO "$base/$tgz"; curl -fsSLO "$base/SHA256SUMS.txt"; \
    grep " $tgz\$" SHA256SUMS.txt | sha256sum -c -; \
    tar -xzf "$tgz"; install -m755 solidcraft-cli-*/solidcraft-cli /usr/local/bin/solidcraft-cli; \
    rm -rf /tmp/solidcraft-cli-* /tmp/SHA256SUMS.txt

# Mitcad CLI: the AppImage is extracted (containers have no FUSE). mitcad-cli links Qt6Gui but
# runs without any display (verified: import, run, info, export with DISPLAY unset), so no xvfb.
RUN set -eux; cd /tmp; \
    curl -fsSL -o mitcad.AppImage \
        https://github.com/mitcad/Mitcad/releases/download/v${MITCAD_VERSION}/Mitcad-${MITCAD_VERSION}-x86_64.AppImage; \
    chmod +x mitcad.AppImage; cd /opt; /tmp/mitcad.AppImage --appimage-extract >/dev/null; \
    mv squashfs-root mitcad; rm /tmp/mitcad.AppImage; \
    ln -s /opt/mitcad/usr/bin/mitcad-cli /usr/local/bin/mitcad-cli

# OpenSCAD (issue #30, `cad-copier --backend openscad`): a development snapshot, because the copier
# renders with `--backend=manifold`, which the 2021.01 release in Debian's apt does not have. The
# AppImage is extracted like Mitcad's; its launcher needs no display for `-o file.stl` / `-o file.csg`.
RUN set -eux; cd /tmp; \
    curl -fsSL -o openscad.AppImage \
        https://files.openscad.org/snapshots/OpenSCAD-${OPENSCAD_SNAPSHOT}-x86_64.AppImage; \
    chmod +x openscad.AppImage; cd /opt; /tmp/openscad.AppImage --appimage-extract >/dev/null; \
    mv squashfs-root openscad; rm /tmp/openscad.AppImage; \
    ln -s /opt/openscad/AppRun /usr/local/bin/openscad

# Gatekeeper (trimesh + manifold3d booleans), the SolidCraft Python wrapper and mr-deed itself.
# `python -m pip` on purpose: a bare `pip` can resolve to a stale user-level shim on images that
# put ~/.local/bin on PATH. mr-deed is not on PyPI, so it comes from the GitHub tag.
ARG MRDEED_REF=v0.2.0
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir \
        "solidcraft==${SOLIDCRAFT_VERSION}" trimesh manifold3d numpy scipy rtree \
        "git+https://github.com/pandazxx/mr-deed.git@${MRDEED_REF}"

WORKDIR /work
RUN solidcraft-cli --version && mitcad-cli --version && openscad --version \
    && python -c "import trimesh, manifold3d, mr_deed"
```

On a base image whose pip is installed for a non-root user (a `~/.local` pip shim on the PATH),
pick one user for the whole Python layer and stay with it. Running that layer as root while the
shim belongs to another user fails with `cannot import name 'cli' from 'pip._internal.cli.main'`:
root's interpreter sees the shim but not that user's site-packages. Either install as root into
the system site-packages (the Dockerfile above, `python -m pip`, works from any user), or switch
first and install into the user's home, which is what such a base image expects:

```dockerfile
# apt, SolidCraft and Mitcad layers as above (root)
RUN mkdir -p /work && chown appuser:appuser /work
USER appuser
ENV PATH=/home/appuser/.local/bin:$PATH
RUN python -m pip install --no-cache-dir --user \
        "solidcraft==${SOLIDCRAFT_VERSION}" trimesh manifold3d numpy scipy rtree \
        "git+https://github.com/pandazxx/mr-deed.git@${MRDEED_REF}"
WORKDIR /work
```

The container must then run as that same user, since `--user` packages live in its home.

Verification status: the maintainer built an image from this file (with the per-user pip variant
below) and the agent container was recreated from it on 2026-12-13, so every tool was then run
there:

- SolidCraft layer: `solidcraft-cli` 0.63.0 and the `solidcraft` wrapper resolve to the pinned
  binary; `eval`, `run` with `mesh.convert`, `.sc`/STEP export and `snapshot` all work, the latter
  on Mesa's software Vulkan (`renderer: gpu-software`).
- Mitcad layer: `mitcad-cli` 0.88.0 runs with no display at all: `import`, `info --json`, `run`
  with an `add_feature` step, `export` to STL/STEP and `import-solidcraft`. An earlier draft
  wrapped it in `xvfb-run`; that was unnecessary and broke on a missing `xauth`.
- apt layer: the library list is the union of `not found` entries from `ldd` over the extracted
  bundle, and every package name exists in Debian bookworm.
- The AppImage adds about 1 GB extracted, so a SolidCraft-only variant (drop the Mitcad `RUN`) is
  the right default for milestones 1 to 3.
- OpenSCAD layer (added 2026-12-19): not built as an image yet. The same snapshot AppImage was
  extracted in the agent container as a user, where `ldd` named `libharfbuzz.so.0` as the only
  missing library (Debian's `libharfbuzz0b` package supplied it) and `openscad --backend=manifold -o`
  rendered STLs and `-o file.csg` wrote CSG trees with no display.

### Suggested milestones

1. **Gatekeeper + synthetic benchmark (no LLM).** Generate 10–20 prismatic parts with `trimesh`
   (plates with hole patterns, bosses, slots, steps, a revolved shaft), with known-wrong variants.
   Test that the gatekeeper passes exact rebuilds and localizes every injected error. This is
   where the repository's testing rules (pytest, no mocks) apply cleanly.
   *Done:* `mr_deed.utils.cad_gatekeeper` (`compare`, `gatekeeper_tool`), the twelve parts with
   sixteen faults in `mr_deed.run.benchmarks.utils.cad_parts`, `mini-extra cad-compare`, and the
   `cad` extra (`pip install 'mr-deed[cad]'`). The gatekeeper's own regression models live in
   `tests/test_data/cad_compare` (synthetic pairs plus real SolidCraft and Mitcad exports with
   recorded verdicts); `make_models.py` there says how to add the pair that exposed a bug.
2. **Agent end to end on the synthetic set.** Pass rate at threshold, steps and cost per part, on
   two or three models. This answers the open question (a) above with numbers.
   *Built:* `mini-extra cad-copier --stl part.stl` (run script `run/extra/cad_copier.py`, agent
   `agents/extra/cad_copier.py`, config `config/extra/cad_copier.yaml` with the workflow above and
   the SolidCraft script vocabulary) and `mini-extra cad-copier-bench` (every synthetic part,
   `results.json` with pass, steps and cost). The gate is enforced by the host on every submission:
   the agent compares `<out_dir>/target.stl` with the source and returns a failing report as the
   observation, so the model never has to call a tool to be judged (a local Qwen coder model never
   did, typing `compare_models` as a shell command instead); `compare_models` stays as an optional
   preview, and a submission starting with `FAILED` is an accepted give-up. `snapshot_models`
   (`utils/cad_snapshots.py`) renders the source and the candidate from standard views with
   SolidCraft's headless snapshot and returns the pictures as image content for vision-capable
   models (`--no-snapshots` for text-only ones); asked what it saw, `qwen3.6:35b` called the
   Printables bracket "a corner bracket with two flanges meeting at an angle, each with a countersunk
   hole", which no face summary conveys. Pictures alone did not help (the model analysed for 40 of
   60 steps and reached the gate once); three host-side measures made them usable: the model's view
   drops earlier reasoning and shortens old pictures and commands (context peak 16–37 k tokens
   instead of 62 k), a nudge after six bash steps without a gate check (3–5 gate iterations per
   part instead of one), and a design check that refuses a candidate exported from the imported
   mesh or its conversion (one run "passed" at IoU 1.0 that way). With all three, best IoU on the
   five Printables parts, pictures versus text-only: bearing 0.78 vs 0.88, bracket 0.69 vs 0.68,
   socket wrench 0.85 vs 0.60 (13 cylinder features), vise block 0.60 vs 0.53, arm mount 0.42 vs
   0.24: mean 0.67 vs 0.59, one run each, with run-to-run variance of the same order.
   The same setup with `qwen3.8:27b` (tools, vision, thinking; faster per step): synthetic stepped
   block and hole plate passed in 6 and 9 steps; real parts bearing 0.93, socket wrench 0.97 (an
   honest design: outer cylinder, hexagonal socket and square drive as sketch extrusions, a bore,
   four parameters), vise block 0.66, bracket 0.62 (gave up at step 43 with a correct diagnosis, a
   chevron bounded by 45° faces, but never tried a sketch-and-extrude of that profile), arm mount
   0.22: mean 0.68. Round and turned parts are now within reach of the thresholds; the remaining
   gap is profile features that the model does not reach for, which is a prompt and vocabulary
   question before it is a model question.
   The prescribed commands were walked by hand against SolidCraft 0.63. A first real run
   (qwen3-coder:30b on a local Ollama, a 10 k-triangle Printables bracket, 2026-12-14) taught two
   things: the gate must let an honest `FAILED:` report through, or the model loops on refused
   submissions until the step limit; and the agent process plus a `mesh.convert` of a 10 k-triangle
   mesh exceed a 1 GB container, so give the copier 2 GB or more and let it `mesh.reduce` first
   when a run is `Killed`. First numbers (local Ollama, 2026-12-14): `qwen3-coder:30b` failed the
   simplest part five times (best IoU 0.75; it also would not call the gate tool next to bash, hence
   the host-side gate), so a 30B coder model without thinking is below the floor. `qwen3.6:35b`
   (thinking) passed **all 12 synthetic parts** at IoU 0.998 to 1.0 in 6 to 29 steps each (stepped
   block 9, hole plate 6, boss plate 13, L-bracket 28, slot plate 22, bushing 8, flanged shaft 8, hex
   nut 29, pocket block 12, bolt-circle disc 18, open box 20, T-slot rail 27); the gate's difference
   regions drove every repair (L-bracket 0.49 → 1.0, slot plate 0.89 → 1.0, hex nut 0.83 → 1.0,
   T-slot 0.93 → 1.0). The T-slot rail first failed in a way worth knowing: it reached IoU 1.0 in a
   `compare_models` preview but every later answer was cut off (`finish_reason: length` after a few
   hundred tokens), which is Ollama's default context window filling up with the face list and
   scripts, not the output limit. Two consequences: a passing preview of the candidate now completes
   the run by itself, and Ollama runs need `-c model.model_kwargs.num_ctx=32768`. Real meshes are
   still to be measured (issue #25's fetcher provides them).
3. **Real meshes.** A handful of Thingiverse-style mechanical parts; expect repair-step failures
   and fillet bands; decide thresholds and the "give up" rule from the data.
   *Built (issue #25):* `mini-extra cad-copier-bench --printables N` fetches the N most-liked
   closed STLs of Printables' Mechanical Parts category (`run/benchmarks/utils/printables.py`:
   public GraphQL listing, files from Printables' file host next to their preview image, size
   checked against the API, Creative Commons licences only, `manifest.json` with author, URL and
   licence) and runs the copier on them; `--fetch-only` downloads without running, `--stl FILE...`
   runs on any STL files. MakerWorld offers no anonymous API (empty search, 403 pages), so it is
   not a source. Printables' own `getDownloadLink` mutation requires a Turnstile-verified session,
   so the fetcher does not count downloads for authors; attribution lives in the manifest.
   *First measurement (2026-12-15, qwen3.6:35b, 4 GB container, 64k context):* 0 of 5 passed at
   IoU 0.995; best IoU over 60 steps each: 608 bearing 0.88 (a turned part), corner bracket 0.68,
   socket wrench 0.60, vise block 0.53, arm mount 0.24. Getting there took three infrastructure fixes that
   synthetic parts never needed (the face summary, the observation cap, the bounded conversation
   view); with them the loop runs cleanly and the remaining limit is the model's geometric
   reasoning on rounded, compound parts. Read real-part results as `best_iou`, and consider a
   real-part threshold such as 0.95 for pass rates.
4. **Mitcad backend** behind the same yaml/tool contract, in the image above. `import`, `run`
   (`add_feature` / `mesh_convert`, `expect`), `info --json` and `export` are confirmed working
   headless; what remains is the script vocabulary for the system prompt (Mitcad's own
   `add_feature` definitions, documented in its `commands.md`).

5. **Prompt optimization with GEPA (issue #29).** Learn the modelling hints from trajectories
   instead of rewriting them by hand.
   *Built:* the hints are now their own block, `config/extra/cad_copier_skills.md`, rendered into
   the system prompt at `{{ skills }}` under "Modelling hints"; the workflow, the host contract and
   the script vocabulary stay in the yaml and are not optimized. `cad-copier` and
   `cad-copier-bench` take `--skills FILE`. `cad-copier-bench --random N --seed S` runs synthetic
   parts with random dimensions (`cad_parts.sample`: one overall scale and a ±15 % jitter per
   dimension, rounded to 0.5 mm, redrawn when the topology changes), and `--real` runs the fixed
   real-part set `config/extra/cad_copier_real_parts.json` (the five Printables parts above, each
   with its STL URL and sha256, so every run scores the same files).
   `mini-extra cad-copier-gepa` (`run/benchmarks/cad_copier_gepa.py`, `pip install 'mr-deed[gepa]'`)
   wraps the copier in a `GEPAAdapter`: a rollout scores best IoU + 0.25 for a pass, and the
   reflection model gets per rollout the last gate report with its regions, design-check refusals,
   nudges, steps, pictures and the give-up text. It never sees a real part's name: real parts are
   "a real mechanical part", and the file name is replaced in the agent's own give-up text.
   The Workflow steps are a second trainable section (`--components skills --components workflow`; the seeds
   are `config/extra/cad_copier_workflow.md` and the OpenSCAD counterpart, rendered at
   `{{ workflow }}`): the D4 and proof-of-concept blocks that won their minibatch were workflow
   changes written into the hints ("submit first, the gate report is the spec"), and the step-limit
   losses are workflow losses. To keep the trainable text free of paths, commands and template
   syntax, the backend's commands became two host tools (`cad_backends.py`): `inspect_source`
   (SolidCraft: `mesh.convert` to `reference.sc` and `model.faces`, reduced first when the convert
   is killed; OpenSCAD: the mesh summary) and `render_design` (runs `rebuild.json` and saves
   `target.sc`, or renders `target.scad`; reports the candidate's volume, bounds and path), and the
   picture advice moved next to the snapshot tool. A proposed workflow that drops one of the two
   tools or contains template syntax is rejected unrun (score 0, no rollout), and its reflection
   prompt asks for reordering, not rewriting. Every reflection prompt also carries the fixed rest of
   the system prompt (rendered with placeholder paths, the section under rewrite marked), since
   GEPA's default proposer otherwise shows the model only the section and the feedback. The default stays `skills` only, so runs remain
   comparable; the prompts themselves changed with the tools, so the OpenSCAD and SolidCraft
   numbers above predate them.
   **Training data.** The plan is real parts. Fetch a pool of 40–60 models across categories, then
   let `--real-manifest` split it by model (never one model on both sides) into training and
   validation (`--real-val-share`, default 0.3). Models under a NoDerivatives licence go to
   validation only, because a block learned from them, or a design rebuilt from them, would be a
   derivative (the vise block in the fixed set is one). Synthetic parts (`--train`, `--val`, with
   `--hold-out` shapes kept for validation and listed first) are the smoke-test configuration: the
   models that matter already pass them, so they give no signal. Use `--train 0` for a real-part
   run. Validation parts run twice each (`--val-runs 2`, `--val 12`), since one run is as noisy as
   the gains; `--real-val` adds the fixed five-part set. The task model and the reflection model
   are set independently, each a litellm name plus config files or `key=value` pairs
   (`--task-config`, `--reflection-config`), with presets for the three provider kinds:

   ```bash
   mini-extra cad-copier-bench -o pool --printables 20 --fetch-only \
     --printables-category mechanical-parts --printables-category tools --printables-category engineering
   mini-extra cad-copier-gepa -o gepa_run --real-manifest pool/printables/manifest.json --train 0 --val 0 \
     --task-model ollama_chat/qwen3.8:27b --task-config gepa_ollama \
     --reflection-model anthropic/claude-sonnet-5-5 --reflection-config gepa_claude \
     --step-limit 40 --max-rollouts 150 --max-cost 20
   # an OpenAI-compatible server (vLLM, llama.cpp, LM Studio, Ollama's /v1) for either model:
   #   --reflection-model openai/<served-name> --reflection-config gepa_openai_compatible \
   #   --reflection-config model.model_kwargs.api_base=http://<host>:<port>/v1
   ```

   The operator's manual for multi-day runs (every option, budget arithmetic, stop and resume,
   example commands) is `docs/usage/cad_copier_gepa.md`.
   `gepa_run/gepa` is GEPA's state (rerunning the same command resumes; a file `gepa.stop` there
   stops it gracefully), and `gepa_run/rollouts` holds one copier run per evaluation with the block
   it used. The results are `best_skills.md` and `summary.json`: the gepa version; models,
   providers and settings such as `num_ctx`, never keys; cost per model for the last invocation;
   and every candidate with its validation score. The reflection call is plain text through
   litellm with the same model config as the copier, so local and custom endpoints report $0
   (`cost_tracking: ignore_errors` in their presets) and `--max-cost` effectively limits the cloud
   model. The `gepa_ollama` preset sets `num_ctx` to 65536: on real parts the copier filled 32k
   tokens by step ~40.

   *First run (D4, 2026-12-17; all numbers in `cad_copier_gepa_run1.json` next to this file).*
   **This run was a pipeline shakedown, not progress on the milestone.** It trained a 9B model on
   synthetic parts; the milestone's gap is `qwen3.8:27b` on real parts, which this run does not
   touch (see the real-part rows below). What it validated: the adapter, the resume, the
   feedback, and the need for a larger validation set.
   Models: only those on the local Ollama server, the weakest usable one as the task model and the
   best as the reflection model. Task model `qwen3.5:9b` (9B, Q4_K_M). With the seed block and a
   30-step limit it passed 2 of the first 7 default parts; it fails by never reaching the gate
   (on the boss plate it rewrote `rebuild.json` a dozen times without running it, nudges
   ignored). Reflection model `qwen3.8:27b`, the dense 27B with the best real-part mean so far.
   `qwen3-coder:30b` (no thinking; below the floor earlier) and a community "uncensored" 9B were
   left out. The run: 20 random training parts (no open box, no T-slot rail), 6 validation parts,
   minibatch 3, 150 evaluations (156 copier runs), about 10.5 h on one Ollama server.
   GEPA proposed 16 blocks and accepted 9 on their minibatch. On validation (6 parts, one run
   each) none beat the seed: seed 0.623; accepted blocks 0.401, 0.182, 0.112, **0.416**, 0.027,
   0.252, 0.144, 0.304, 0.180. Most grew from 17 to 34–39 lines.
   Validation was too small to decide, as a held-out check of the seed against the best learned
   block (candidate 4) shows. Setup: `qwen3.5:9b`, 30 steps, 12 random parts with
   `--seed 100` covering every shape (the two held-out shapes included) plus the five real
   parts, one run each:

   | Part | Seed: IoU (steps) | Candidate 4: IoU (steps) |
   |---|---|---|
   | plate with holes | 0.000 (30) | **1.000 pass** (25) |
   | boss plate | 0.419 | 0.419 |
   | L-bracket | 0.183 | 0.240 |
   | stepped block | 0.000 | 0.763 |
   | slot plate | 0.916 | 0.880 |
   | flanged shaft | 0.090 | 0.999 (two separate bodies: fails on deviation, 5.5 mm) |
   | bushing | **0.997 pass** (21) | **0.997 pass** (21) |
   | hex nut | 0.000 | 0.152 |
   | pocket block | 0.000 | 0.615 |
   | bolt-circle disc | 0.000 | 0.000 |
   | T-slot rail (held out) | 0.000 | 0.862 |
   | open box (held out) | 0.310 | 0.319 |
   | **synthetic: passed / mean IoU / gate reached** | **1 / 0.243 / 6 of 12** | **2 / 0.604 / 11 of 12** |
   | socket wrench | 0.000 | 0.113 |
   | 608 bearing | 0.000 | 0.000 |
   | corner bracket | 0.000 | 0.000 |
   | vise block | 0.000 | 0.000 |
   | arm mount | 0.431 | 0.338 |
   | **real: mean IoU** | **0.086** | **0.090** |

   Candidate 4 (`cad_copier_gepa_run1_candidate4.md` next to this file) is a "submit early" block:
   after reading `model.faces`, write one primitive sized to the bounding box and get a gate
   report, then treat the regions as literal join/cut edits. That fixes the 9B model's main
   failure: it reached the gate on 11 of 12 synthetic parts against 6, and its mean IoU rose from
   0.24 to 0.60. It does not help on real parts at 30 steps (both ≈ 0.09). The block names
   actions that do not exist (`write_script`, `submit`); the model read them as "write the
   script, then check it". Because of those, it is kept here as a record of the run, not shipped as
   a config.
   The flanged shaft at IoU 0.999 that failed on a 5.5 mm deviation is not a stray triangle. The
   script made the flange and the shaft as two `operation: new` bodies, not a join. The exported
   STL is two closed bodies touching at z = 5.5 with internal faces, and 8 % of the candidate's
   surface samples lie 5.5 mm from the source surface. A percentile criterion would not change the
   verdict (the 99th percentile is 5.5 mm too). What the gate lacks is a message saying why.
   Conclusions:
   - The default stays the seed. A small-model block would need candidate 4's idea (one
     primitive, then a gate report) rewritten in the real actions, and a check on the stronger
     models, which already pass the synthetic set.
   - Six single-run validation parts are too few to rank blocks for a model this noisy: the
     ranking was reversed on held-out data. The defaults are now 12 validation parts at two runs
     each (`--val 12 --val-runs 2`).
   - The run exposed a bug: with `--val 6` the validation set only cycled through the first
     six shapes, so the held-out shapes were never validated. Fixed: held-out shapes now come
     first.
   - D5 (a second round on real parts) is conditional on the learned block raising the
     real-part mean above 0.68 with `qwen3.8:27b`. Not triggered: on real parts the 9B model
     scores about 0.09 either way.
   - The run the milestone needs is the one issue #29 describes: `qwen3.8:27b` as the task model,
     a pool of 40–60 fetched real parts split by model (`--real-manifest ... --train 0`), 12 or
     more validation parts at two runs each, and a reflection model stronger than the task model.

   *Second run (local models only, OpenSCAD backend; `cad_copier_gepa_poc_9b_openscad.json` next to
   this file, 2026-12-19).* The pipeline end to end with nothing but the Ollama server: task model
   `qwen3.5:9b`, reflection model `qwen3.8:27b`, six real parts from the pool split by model (wrench,
   nut, bracket, shaft for training; bearing and the NoDerivatives vise block for validation, one run
   each), 30-step limit, `--backend openscad`, 42 rollouts in 5 h 33 min (8 min per rollout against
   17 min for the 27B). It ran to completion, resumed nothing, and cost nothing. What it learned:
   nothing yet. The seed block scored 0.195 on the two validation parts; six proposals were made,
   two were accepted on their minibatch and both scored 0.0 on validation, so the best block is the
   seed. The proposals themselves are sensible ("submit early, the gate report is your next design
   spec", "position comes from plane offsets, size from centroid extents", "volume is your first
   check"), and the reflection model worked from real feedback: on the bracket the 9B spent entire
   runs on one OpenSCAD parser error (`base = cube(...)`, geometry assigned to a variable), which
   only a vocabulary rule would fix. What the run does show is the backend's effect on the small
   model: 29 of 42 rollouts reached the gate (the SolidCraft D4 run reached it on 6 of 12 synthetic
   parts and on no real part), and the best IoUs per part were nut 0.91, wrench 0.80, bracket 0.37,
   vise 0.29, bearing 0.10, shaft 0.07. Two single-run validation parts cannot rank blocks for a
   model this noisy (the same part swung from 0.0 to 0.91 between runs of the seed), which is the
   D4 conclusion again: validation needs 8 or more parts at two runs each, and that is where the
   budget of a real run has to go.

   *Third run (the week-long run of issue #29; `cad_copier_gepa_run3_27b_openscad.json` next to
   this file, 2026-12-22 to 2026-12-29).* The run the milestone asked for: task model `qwen3.8:27b`,
   reflection model Claude Opus 5.5, OpenSCAD backend, both sections trained, a 42-model Printables
   pool split 24 training / 18 validation parts at two runs each, 30-step limit, minibatch 3. 542
   rollouts (10 to 21 min each; the 27B re-processes its whole prompt every step) in 160 h; 29
   iterations, 10 proposals accepted on their minibatch and fully validated; the reflection calls of
   the resumed invocation cost $1.42. **Validation 0.398 (seed) → 0.578 (candidate 7).** The first
   accepted workflow alone (candidate 2, iteration 2) reached 0.565; the skills changes on top added
   the rest. Per part, seed → candidate 7: vase 0.00 → 0.92, slotted screw 0.41 → 0.87, bracket
   0.32 → 0.70, prop adaptor 0.39 → 0.67, vise block 0.33 → 0.60; losses on the gear 0.44 → 0.37 and
   the bearing ball 0.73 → 0.71; three parts (corner joint, lock-pick card, snap-fit card holder)
   stayed below 0.3 for every candidate, and three training parts (spacer, nozzle adaptor, bearing)
   scored about 1.0 for every candidate and taught nothing. Every validation part is won by some
   child on the Pareto front; candidate 7 wins 4 outright.
   What the texts converged on (both are now the OpenSCAD defaults,
   `config/extra/cad_copier_openscad_skills.md` and `_workflow.md`): a two-step look (`inspect_source`,
   one picture), a plan in the reasoning with no mesh analysis, the first render by step 3 and the
   first gate by step 6, then exactly one edit / render / compare cycle per repair, `best.scad`
   kept on every improvement and restored after a regression, and explicit give-up rules by step 24.
   The hints read the geometry off the face summary (two opposite-normal faces with close offsets
   are one wall and their gap its thickness; cylinder area / 2πr is its length), check the volume
   ratio before the first render, and turn gate regions into features by their fill ratio (≈ 1 a
   box, ≈ 0.785 a cylinder, 0.26–0.785 a cone or counterbore). The texts refer to a 30-step run
   because they were trained at `--step-limit 30`; the copier's own default is still 60 steps, at
   which they simply give up early.
   Lessons for the next round: three-task minibatches rejected 19 of 29 proposals and the two-run
   scores swing by 0.3 on single parts, so a larger minibatch is worth its rollouts; the seed of the
   next round is candidate 7 on a fresh split (`--seed-skills`, `--seed-workflow`, another `--seed`);
   the always-solved and never-solved parts should leave the pool. Operationally the run needed the
   fixes of PR #36 (bounded gate memory, the 8 GB cap on the model's own scripts, the startup probe
   of the reflection key, the resume without re-scoring the seed) and
   `systemd-run --user --scope -p OOMPolicy=continue`.

6. **OpenSCAD backend (issue #30).** The same agent, gate and pictures with OpenSCAD as the CAD
   tool (`--backend openscad`; the comparison with SolidCraft is in section 2 above).
   *Built:* `mr_deed.utils.cad_backends` (`Backend`, the two design checks), the switch on
   `cad-copier`, `cad-copier-bench` and `cad-copier-gepa`, `config/extra/cad_copier_openscad.yaml`
   and its hints, and `mini-extra cad-faces part.stl`, which groups a mesh's facets into planes and
   fits cylinders to its smooth facet runs so the model gets the same face summary without a kernel
   conversion.
   *Measured (2026-12-19, `qwen3.8:27b`, pictures, 64k context, OpenSCAD 2026.12.17 snapshot, one
   run each):* **all 12 synthetic parts passed, in 3 to 6 steps** (plate with holes 3, stepped block
   4, bushing 3, boss plate 4, L-bracket 3, slot plate 4, flanged shaft 3, hex nut 3, pocket block 3,
   bolt-circle disc 3, T-slot rail 6, open box 4; IoU 0.998 to 1.0), against 6 to 29 steps for the
   same workflow on the SolidCraft backend. Every run was face summary, one picture call,
   `target.scad`, render, gate: the model wrote idiomatic OpenSCAD on the first try (variables at the
   top, `for` loops over hole positions, `difference()` with cuts 1 mm longer), and a `-D` re-render
   with another value is the editability check. The step count is the backend's win: no reference
   conversion, no face-list export, no JSON vocabulary to get wrong.
   Real parts, same setup, 60 steps, the fixed five-part set (`cad_copier_openscad_real_parts.json`
   next to this file; the SolidCraft column is the `qwen3.8:27b` run of milestone 2):

   | Part | OpenSCAD best IoU (steps) | SolidCraft best IoU |
   |---|---|---|
   | 608 bearing | **0.970** (60) | 0.93 |
   | socket wrench | 0.797 (60); an earlier run 0.993 | 0.97 |
   | corner bracket | **0.749** (gave up at 44) | 0.62 |
   | vise block | **0.733** (60) | 0.66 |
   | arm mount | **0.469** (60) | 0.22 |
   | mean | **0.74** | 0.68 |

   Every design passed the copy check (the first bearing run had traced a 480-point cross-section
   off the mesh with trimesh into `rotate_extrude`, which is what made `polygon()` points count
   like `polyhedron()` points; the run in the table rebuilt the bearing as a 4-point annulus minus a
   10-point ball-groove profile, both revolved). The wrench's two runs, 0.993 and 0.797, show the
   run-to-run spread on real parts; a mean over one run per part is a rough number. None passed
   the thresholds, and four of five ended on the step limit rather than a give-up: the 27B spends
   most of its 60 steps on `trimesh` analysis in Python (31 to 51 of its bash steps per part) and
   ignores the nudges, so the budget text in the OpenSCAD prompt deserves the same tightening the
   SolidCraft one got, and the next prompt gain is the same as before: profile features (the
   bracket's gusset, the arm mount's rounded lugs) the model names in its give-up text but does not
   draw as a `polygon` extrusion.

## Appendix: spike scripts

Rebuild script (the hole at x=52 is the deliberate error; the correct value is 50):

```json
{"commands": [
  {"command": "parameters.add", "params": {"name": "plate_len", "value": "60 mm"}},
  {"command": "parameters.add", "params": {"name": "plate_wid", "value": "40 mm"}},
  {"command": "parameters.add", "params": {"name": "plate_thk", "value": "8 mm"}},
  {"command": "parameters.add", "params": {"name": "hole_dia", "value": "6 mm"}},
  {"command": "solid.box", "params": {"body_name": "Target", "corner": [0, 0, 0], "length": "plate_len", "width": "plate_wid", "height": "plate_thk"}},
  {"command": "solid.cylinder", "params": {"diameter": 12, "height": 10, "base": [30, 20, "plate_thk"], "operation": "join", "targets": ["Target"]}},
  {"command": "solid.hole", "params": {"position": [10, 10, "plate_thk"], "diameter": "hole_dia", "through": true}},
  {"command": "solid.hole", "params": {"position": [52, 30, "plate_thk"], "diameter": "hole_dia", "through": true}}
]}
```

```sh
solidcraft run rebuild.json --save target.sc --out target.stl --quality fine
solidcraft run convert_std.json --in source.stl --save converted_std.sc   # mesh.convert standard
solidcraft run compare.json --in converted_std.sc --results               # file.insert_step + inspect.compare
```

Gatekeeper core:

```python
import trimesh

a, b = trimesh.load("source.stl", force="mesh"), trimesh.load("target.stl", force="mesh")
iou = trimesh.boolean.intersection([a, b], engine="manifold").volume / trimesh.boolean.union([a, b], engine="manifold").volume
regions = [
    (side, part.volume, part.centroid, part.bounds)
    for side, diff in (("only_in_source", (a, b)), ("only_in_candidate", (b, a)))
    for part in trimesh.boolean.difference(diff, engine="manifold").split(only_watertight=False)
    if part.volume > 1e-3
]
```

## Sources

- SolidCraft: [repository](https://github.com/tangency-labs/solidcraft),
  [getting started / CLI](https://docs.solidcraft.io/guide/getting-started.html),
  [MCP and tools](https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md),
  [capabilities (mesh.convert)](https://github.com/tangency-labs/solidcraft/blob/main/docs/capabilities.md),
  [Python API and cost measurements](https://github.com/tangency-labs/solidcraft/blob/main/docs/python-api.md),
  [downloads](https://solidcraft.io/download/)
- Mitcad: [repository](https://github.com/mitcad/Mitcad),
  [user guide (Convert Mesh, mesh tools, command line)](https://github.com/mitcad/Mitcad/blob/main/docs/user-guide.md),
  [MCP server](https://github.com/mitcad/Mitcad/blob/main/docs/mcp.md)
- FreeCAD: [Part ShapeFromMesh](https://wiki.freecad.org/Part_ShapeFromMesh),
  [Mesh to Part](https://wiki.freecad.org/Mesh_to_Part),
  [STL to BRep tool for AI agents](https://dev.to/hram/stl-to-brep-a-freecad-tool-for-ai-agents-2nik)
- Fusion 360: [headless scripts forum thread](https://forums.autodesk.com/t5/fusion-api-and-scripts/is-there-a-way-to-run-scripts-plugins-in-f360-headless/td-p/9962552),
  [Automation API for Fusion](https://aps.autodesk.com/blog/get-started-automation-api-fusion)
- Research: [CADFit](https://arxiv.org/abs/2605.01171), [StepCAD](https://arxiv.org/abs/2610.03799),
  [CADReasoner](https://arxiv.org/abs/2603.29847), [CADENA](https://arxiv.org/abs/2608.00799),
  [P3D-Bench](https://arxiv.org/abs/2606.11152)
- Mesh metrics: [trimesh](https://pypi.org/project/trimesh/), manifold3d booleans via `trimesh.boolean`
