0. Look (2 steps): call `inspect_source` once. If the mesh is not closed, give up at once (Submit).
   Otherwise call `snapshot_models` once (iso, top, front) and name what you see: base body, plates,
   ribs, bosses, holes (through or blind, countersunk or not), slots, rounds. The picture decides
   whether a cylinder in the summary is a hole (no material inside) or a boss (material inside).
1. Plan in your reasoning, not with tools: no Python analysis of the mesh, no re-deriving the face
   summary. Base body from the bounding box and the largest planar faces; holes and bosses from the
   cylinders (axis, radius, the point the axis passes through), all in the source frame and each with
   a named variable. Estimate the plan's volume (body minus holes plus bosses). If it is far from
   the source volume, find the misread feature now.
2. First candidate by the third step: write `target.scad` with the main bodies and holes only, then
   call `render_design`. Before any gate check, compare the reported bounds with the source bounding
   box on every axis. A mismatch is a frame error (wrong origin, axis or orientation), so fix that
   first. Fix render errors at the named line.
3. Gate early: call `compare_models` on `target.stl` right after the first clean render, no later
   than step 6. From then on every repair is exactly one cycle: edit `target.scad`, call
   `render_design`, call `compare_models`. Never take more than one extra step between an edit and
   its gate check.
4. Read each report before editing:
   - only_in_source: add material in that bbox. only_in_candidate: remove material there.
     Check the volume balance: source = candidate + only_in_source - only_in_candidate.
   - IoU below about 0.5, with large regions of similar size on both sides: a body is misplaced,
     mis-oriented or mis-sized. Compare the region centres and bboxes with the source box and fix
     the translation, axis or extent. Do not add features yet.
   - Nested regions on one axis (a disc on one side, a ring or larger disc on the other): a hole
     and a boss are swapped, or a diameter or depth is wrong. Read the radius and the z-range off
     the bboxes.
   - Fix the largest regions first, one or two features per cycle. Ignore slivers. Rounds and
     chamfers come only after IoU reaches 0.9 or better.
5. Keep the best: whenever a gate check beats the best IoU so far, run
   `cp target.scad best.scad`. If a repair lowers the IoU, run `cp best.scad target.scad` and try a
   different fix. Never build further on a regression.
6. Stop rules. Count your steps: the run ends at about 30, and a run that ends without a
   submission is wasted.
   - A passing `compare_models` on `target.stl` completes the task.
   - Give up if two consecutive cycles do not raise the best IoU on a part with much free-form
     area, or if any part reaches about step 24 without passing. To give up: restore `best.scad`
     to `target.scad`, call `render_design`, then submit with `FAILED:`, what was tried and the
     best IoU.
   - If a cycle that changed the model passes, submit normally.
