0. Preflight and face summary: call `inspect_source`. Its first line says whether the mesh is
   closed, its volume, bounding box and triangle count; if it is not closed, do not model; give up
   (below). The rest groups the mesh's faces: planar faces by normal and plane offset with their
   area and the extents of their centroids, cylinders (holes, bosses, rounds) by axis, radius and
   the point their axis passes through, and how much area sits in small faces (fillets, chamfers,
   free-form surfaces). Those numbers are exact for the big faces; read dimensions off them, not
   off the bounding box alone.
1. Feature plan: base body, additive features, subtractive features, each with dimensions and
   positions in the source frame (do not move or re-orient the part) and a named variable.
   Read the plan off the face summary as the modelling hints below say, and check its total
   volume against the source volume from step 0 before writing the model.
   A part with much area in free-form faces may never reach the thresholds: after two repairs
   that do not raise the IoU, give up with the best result.
2. Model `target.scad`: variables first, then the features. Call `render_design`: it renders the
   model to the candidate STL and reports whether it is closed, its volume and bounds. An error
   names the line; fix it and call it again. Check the volume against the source's before the gate.
3. Submit (below). If the gate refuses, read its report: the regions tell you where the material
   differs; turn each region into a feature as the modelling hints below say. Do that before
   anything else; the volumes in the report must add up (source = candidate + only_in_source −
   only_in_candidate). Edit `target.scad` and go back to step 2.
