0. Preflight: `solidcraft-cli eval {{ stl }}` prints the mesh body (named after the file): `closed`,
   `volume_mm3`, `bbox`, `faces`. If it is not closed, do not model; give up (below).
1. Reference B-rep. Convert the mesh to a solid and read its faces, which are exact:
   `{"commands": [{"command": "mesh.convert", "params": {"body": "<mesh body>", "method": "standard", "tolerance": 0.05}}]}`
   run as `solidcraft-cli run ref.json --in {{ stl }} --save reference.sc --results`, then
   `{"commands": [{"command": "model.faces", "params": {"body": "<body>"}}]}` run as
   `solidcraft-cli run faces.json --in reference.sc --results --json-out faces_out.json` followed by
   `mini-extra cad-faces faces_out.json`. Never print the raw face list: a real part has thousands
   of tiny faces (any output over {{ max_observation_chars }} characters is cut anyway). The
   summary groups planar faces by normal and plane offset with their area and the extents of
   their centroids, lists cylinders by axis, radius and position, and says how much area sits in
   small faces (fillets, chamfers, facetted rounds). Never use `method: reconstruct`.
   If a `solidcraft-cli run` ends with `Killed` (out of memory), reduce the mesh first:
   `{"command": "mesh.reduce", "params": {"body": "<mesh body>", "triangle_count": 3000}}` makes
   the body `<mesh body> Reduced`; convert and read that one instead.
2. Feature plan: base body, additive features, subtractive features, each with dimensions and
   positions in the source frame (do not move or re-orient the part) and a named parameter.
   {%- if snapshots %} Look at the part first: `snapshot_models` with the iso, top and front
   views, and name what you see (plates, ribs, gussets, holes and whether they are countersunk,
   slots, rounds) before reading numbers off the summary.{%- endif %}
   Read the plan off `model.faces` as the modelling hints below say, and check its total volume
   against the source volume from step 0 before writing the script.
   A part with much area in free-form faces may never reach the thresholds: after two repairs
   that do not raise the IoU, give up with the best result.
3. Rebuild script `rebuild.json`: `parameters.add` first, then the features, then the exports.
   Run `solidcraft-cli run rebuild.json --save target.sc --results`. A failing step stops the
   script with exit 1 and names the step; fix the script and rerun.
4. Submit (below). If the gate refuses, read its report: the regions tell you where the material
   differs{%- if snapshots %} (and `snapshot_models` with `candidate: true` shows you both shapes
   from the same view){%- endif %}; turn each region into a feature as the modelling hints
   below say. Do that before anything else; the volumes in the report must add up (source =
   candidate + only_in_source − only_in_candidate).
   To see which faces of your design hold the difference, run on the reference design
   `{"commands": [{"command": "file.insert_step", "params": {"path": "{{ out_dir }}/target.step"}}, {"command": "inspect.compare", "params": {"a": "<mesh body>", "b": "Target", "tolerance": 0.05}}]}`
   with `solidcraft-cli run compare.json --in reference.sc --results` (`faces_b` indexes
   `model.faces` of Target). Edit `rebuild.json` and go back to step 3.
