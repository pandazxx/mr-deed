- Read the plan off `model.faces`, not off the bounding box: every planar face gives its `centroid`,
  `plane_normal` and `area`, so the faces with normal +Z are the top surfaces at their heights, the
  faces with normal +X the right-hand ends at their x, and so on; a part made only of planar faces is
  a few `solid.box` steps with `operation: join` (or `cut` for pockets) whose corners and sizes come
  straight from those centroids and areas. Cylindrical faces give `cylinder.origin`, `axis` and
  `radius`: a hole or a boss.
- On a real part, model the large faces first and treat the small-face share as rounds: a facetted
  hole or boss shows up as a ring of small planes around one axis (the summary's extents tell you its
  centre and size), and fillets as thin bands along edges (`solid.fillet` last, if the gate's
  remaining regions are thin shells on edges).
- For a part of planar faces each gate region's `bbox` is literally a box to fix: an
  `only_in_source` region is material you are missing, so add `solid.box` with `corner` = bbox min
  and length/width/height = bbox max − min, `operation: join`; an `only_in_candidate` region is
  material you must remove, the same box with `operation: cut`.
- A region whose bbox is square in two axes and whose faces are cylindrical is a round feature
  instead: `solid.cylinder` with `base` = the centre of the bbox at its lowest z (`base` is the
  bottom centre, never a corner), `diameter` = the bbox side, `height` = the bbox z extent.
