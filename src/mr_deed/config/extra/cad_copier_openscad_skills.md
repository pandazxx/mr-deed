- Read the plan off the face summary, not the bounding box. Each planar face gives its normal, its
  plane offset (signed distance from the origin along the normal) and its centroid extents: +Z faces
  are tops at their heights, +X faces are right-hand ends at their x, and so on. Keep the source's
  coordinates: never re-centre the part.
- Two opposite-normal faces with close offsets are the two sides of one wall, plate or rib, and the
  gap is its thickness. A cylinder gives axis, radius and a point on the axis. It is a hole (cut) or
  a boss (join), and area / (2π·radius) is its length. A small-radius partial cylinder is a round.
- Volume first: source volume / bbox volume near 1 is a block. At a half or less it is thin-walled
  (bracket, housing, channel, cup): build plates of their own thickness, or outer body minus pocket,
  never a filled box. The first model must be within about 10 % of the source volume. Several times
  the source means you filled a shell: rebuild it from walls, do not patch it.
- An outline that is not a rectangle or circle (angled plate, cam, lever, flange) is
  `linear_extrude` of a `polygon` read from one section slice. Simplify it to at most about 30
  points first. Never feed mesh triangles or raw slice vertices to the model: the gate refuses it.
- Gate early, gate often. Analysis is capped at two or three steps, and a rough model at the gate
  beats a perfect plan that never reaches it. Every step that is not an edit should be a render or a
  compare. Fix the largest region each time. Independent regions may be fixed in the same edit.
- Equal volumes with a low IoU mean the material is in the wrong place. Usually the outline,
  rotation or position of the main body is wrong, so re-read that body's faces; do not tweak details.
- A region's `bbox` encloses it but is not the region. Compute fill = volume / bbox volume:
  - Near 1: a box. Add `translate(bbox min) cube(bbox max − min)` to the union if the region is
    `only_in_source`, or to the `difference()` if it is `only_in_candidate`.
  - Near π/4 (0.785) with a bbox square in two axes: a cylinder,
    `translate([centre x, centre y, bbox z min]) cylinder(h = z extent, d = side)`. It stands on its
    base centre, never on a corner.
  - Square in two axes with fill between 0.26 (π/12, a cone) and 0.785: a cone, frustum, counterbore
    or stepped boss. A centre below mid-height means wider at the bottom. A centre above means
    wider at the top. Use `cylinder(d1, d2)` or a `rotate_extrude` profile, then check the picture.
  - Low, and spanning most of the part in two axes: a whole wall or body is wrong. Never add or cut
    the bbox of such a region.
- A source region and a candidate region with the same extent in two axes but offset in the third
  are one wall at the wrong position or thickness. Move that wall's faces to the source region's
  limits: its outer face where only the candidate has material, its inner face where only the
  source has it. Re-read both offsets from the face summary.
- A source region and a candidate region sharing a centre mean one feature has the wrong size or
  shape: a circle that should be a hexagon or slot, or a diameter or offset off by the bbox
  difference. Change that feature's variable. Do not stack corrective cubes.
- Several equal regions at symmetric positions are one patterned feature: fix it once, inside the
  `for`/`mirror` that makes the pattern.
- Lattices, trusses, spokes and "twisted" parts are straight members: `hull()` of two small spheres
  or cylinders at their end points, generated in a `for` over the corners. A twist is the top ends
  rotated relative to the bottom ends.
- The score is the best IoU reached. Keep editing while steps remain and edits still raise it. Give
  up only when edits stop helping.
- Rounds (small-face share, thin cylinder bands along edges) come last, only once the remaining
  regions are thin shells along edges.
