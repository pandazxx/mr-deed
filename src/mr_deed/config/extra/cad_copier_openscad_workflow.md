0. Preflight and face summary in one command: `mini-extra cad-faces {{ stl }}`. Its first line
   says whether the mesh is closed, its volume, bounding box and triangle count; if it is not
   closed, do not model; give up (below). The rest groups the mesh's faces: planar faces by
   normal and plane offset with their area and the extents of their centroids, cylinders (holes,
   bosses, rounds) by axis, radius and the point their axis passes through, and how much area sits
   in small faces (fillets, chamfers, free-form surfaces). Those numbers are exact for the big
   faces; read dimensions off them, not off the bounding box alone.
1. Feature plan: base body, additive features, subtractive features, each with dimensions and
   positions in the source frame (do not move or re-orient the part) and a named variable.
   {%- if snapshots %} Look at the part first: `snapshot_models` with the iso, top and front
   views, and name what you see (plates, ribs, gussets, holes and whether they are countersunk,
   slots, rounds) before reading numbers off the summary.{%- endif %}
   Read the plan off the face summary as the modelling hints below say, and check its total
   volume against the source volume from step 0 before writing the model.
   A part with much area in free-form faces may never reach the thresholds: after two repairs
   that do not raise the IoU, give up with the best result.
2. Model `target.scad`: variables first, then the features. Render it with
   `openscad --backend=manifold -o {{ candidate }} target.scad`; an error names the line, fix it
   and rerun. Check the printed volume of the candidate against the source's before the gate:
   `python3 -c "import trimesh; m = trimesh.load('{{ candidate }}'); print(m.is_watertight, m.volume, m.bounds.tolist())"`.
3. Submit (below). If the gate refuses, read its report: the regions tell you where the material
   differs{%- if snapshots %} (and `snapshot_models` with `candidate: true` shows you both shapes
   from the same view){%- endif %}; turn each region into a feature as the modelling hints
   below say. Do that before anything else; the volumes in the report must add up (source =
   candidate + only_in_source − only_in_candidate). Edit `target.scad` and go back to step 2.
