0. Preflight and face summary: call `inspect_source`. Its first line says whether the mesh is
   closed, its volume, bounding box and triangle count; if it is not closed, do not model; give up
   (below). The rest is exact: it converts the mesh to a solid (saved as `reference.sc`, for the
   compare step below) and groups that solid's planar faces by normal and plane offset with their
   area and the extents of their centroids, lists cylinders by axis, radius and position, and says
   how much area sits in small faces (fillets, chamfers, facetted rounds). Do not print raw face
   lists yourself: a real part has thousands of tiny faces.
1. Feature plan: base body, additive features, subtractive features, each with dimensions and
   positions in the source frame (do not move or re-orient the part) and a named parameter.
   Read the plan off the face summary as the modelling hints below say, and check its total volume
   against the source volume from step 0 before writing the script.
   A part with much area in free-form faces may never reach the thresholds: after two repairs
   that do not raise the IoU, give up with the best result.
2. Rebuild script `rebuild.json`: `parameters.add` first, then the features, then the exports.
   Call `render_design`: it runs the script, saves `target.sc` and reports the candidate's volume
   and bounds. A failing step stops the script and names itself; fix the script and call it again.
3. Submit (below). If the gate refuses, read its report: the regions tell you where the material
   differs; turn each region into a feature as the modelling hints below say. Do that before
   anything else; the volumes in the report must add up (source = candidate + only_in_source −
   only_in_candidate).
   To see which faces of your design hold the difference, run on the reference design
   `{"commands": [{"command": "file.insert_step", "params": {"path": "target.step"}}, {"command": "inspect.compare", "params": {"a": "<reference body>", "b": "Target", "tolerance": 0.05}}]}`
   with `solidcraft-cli run compare.json --in reference.sc --results` (`faces_b` indexes the faces
   of Target). Edit `rebuild.json` and go back to step 2.
