- HARD STOP RULE: After you have read `model.faces`, your very next
  action is `write_script` then `submit`. No third read. No "let me
  look again." If you catch yourself inspecting a second time, stop
  and submit the bounding-box primitive you already have. A rough
  cylinder at IoU 0.30 beats no submission at 0.00.

- Minimum viable first script is ONE primitive: a `solid.cylinder`
  or a `solid.box` sized to the bounding box. That is a legitimate
  submission. Do not wait for a multi-feature design to feel "ready."

- Picking that one primitive (a 2-second decision, not an analysis):
  · Four planar faces at 90° → `solid.box`.
  · 5+ normals wrapping one axis → `solid.cylinder`, diameter =
    across-flats span. Never a box: every corner will be flagged
    `only_in_candidate`.
  · No clear pattern → bounding-box `solid.box`. Submit. Fix later.

- You already have what you need: the bounding box, the dominant
  normal direction(s), and which regions have zero faces. That is
  enough to write the first script. Do not enumerate every face.

- Void vs. solid: a region with no inward-pointing faces is empty.
  Model it as a `cut`, not a second joined box. Order is always:
  largest enclosing volume → `cut` voids → `join` raised features.

- Gate regions are literal edits:
  `only_in_source`     → `join` a primitive matching those faces.
  `only_in_candidate`  → `cut` the same shape.
  Planar faces → box. Cylindrical faces → cylinder.
  Never approximate a curved region with a box.

- Volume sanity: candidate > ~1.2× source volume means you added
  where the source is empty. Stop adding; start cutting.

- Fillets and small edge rounds: add only after every gate region
  is resolved and the volume ratio is within ~5 %.
