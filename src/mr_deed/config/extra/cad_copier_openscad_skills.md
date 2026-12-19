- Read the plan off the face summary, not off the bounding box: every planar face gives its normal,
  its plane offset (the signed distance of the plane from the origin along the normal) and the
  extents of its centroids, so the faces with normal +Z are the top surfaces at their heights, the
  faces with normal +X the right-hand ends at their x, and so on; a part made only of planar faces is
  a few `cube`s in a `union()` (or in a `difference()` for pockets) whose corners and sizes come
  straight from those offsets and extents. Each cylinder gives its axis, radius and a point on the
  axis: a hole (cut) or a boss (join); its area over 2π·radius is its length.
- On a real part, model the large faces first and treat the small-face share as rounds: fillets show
  up as thin cylinder bands of small radius along edges or as small faces along edges (add them last,
  if the gate's remaining regions are thin shells on edges).
- For a part of planar faces each gate region's `bbox` is literally a box to fix: an
  `only_in_source` region is material you are missing, so add `translate(bbox min) cube(bbox max −
  min)` to the union; an `only_in_candidate` region is material you must remove, the same cube in
  the `difference()`.
- A region whose bbox is square in two axes and whose faces are cylindrical is a round feature
  instead: `translate([centre x, centre y, bbox z min]) cylinder(h = bbox z extent, d = bbox side)`
  (the cylinder stands on its base centre, never on a corner).
