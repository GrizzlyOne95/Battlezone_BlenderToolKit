# XSI clean-room deviations (one line each: id - original - new - why)

- D-01 - operator ids `import_scene.io_scene_bz2xsi` / `export_scene.io_scene_bz2xsi`, menu texts `BZ2 XSI / PAK (.xsi, .pak)` / `BZ2 XSI (.xsi)` - `import_scene.bztk_bz2_xsi` / `export_scene.bztk_bz2_xsi`, menu texts `Battlezone II XSI / PAK (.xsi, .pak)` / `Battlezone II XSI (.xsi)`, classes `BZTK_OT_bz2_xsi_import/export`; extract entry comes from pak_ui - CONTRACT.md toolkit namespace.
- D-09 - frame without a transform matrix makes the importer fail (attribute error) - treated as identity (object at parent origin; bind/pose fall back to identity) - crash fix, spec recommendation. Writer still omits the matrix.
- D-10 - material index beyond the material list aborts the import (IndexError) - face gets a default material and `<pos>:Invalid Material Index <n> In Mesh Material List` is printed - crash fix, spec recommendation. Negative in-range indices keep Python list semantics like the original.
- D-12 - `{` with no type word crashes (type error) - skipped as an unknown block (`Unknown Block None In ...`) - crash fix, spec recommendation.
- D-21 - legacy (<4.4) Action path raises on a second key block of the same type - reuses the existing F-Curve and fills it exactly like the 4.4+ path (see PAR-1) - crash fix, spec recommendation. (4.4+/5.x behaviour unchanged.)
- D-22 - exporter reads a point-domain `Col` attribute by loop index (wrong colours / IndexError) - each loop reads its vertex's colour - spec recommendation.
- D-27 - file read with the platform encoding only (UnicodeDecodeError on non-ASCII bytes under UTF-8 locales) - platform encoding first, Latin-1 fallback on decode error; writing unchanged (platform encoding and line endings) - crash fix, spec recommendation.
- D-34 - "Multiple armature modifiers" warning may print twice per mesh - printed once - "Either"; console only.
- D-35 - `pak_cache_dir` used as typed (a `//` path is not expanded) - a value starting with `//` is expanded with `bpy.path.abspath` when the .blend is saved - spec recommendation. (The PAK extract operator's `output_dir` belongs to pak_ui.)
- IMP-1 - more per-face material entries than polygons abort (IndexError) - extra entries ignored - crash fix.
- IMP-2 - more UV / colour face indices than mesh corners abort (IndexError); a UV/colour face index pointing past the vector list aborts - extra assignments ignored; an out-of-range vector index leaves that corner at Blender's default - crash fix.
- IMP-3 - an empty (zero-key) key block inside skeleton/object sampling would index an empty list - empty blocks are ignored when sampling animated matrices (object Action still created, no F-Curves) - crash fix (no corpus file has one).
- IMP-4 - singular bind / rest matrices raise ValueError on inversion - `inverted_safe()` - crash fix (identical for invertible matrices).
- IMP-5 - deselect/select of objects that are not in the view layer raises RuntimeError - such objects are skipped - crash fix.
- IMP-6 - starting the import while another object is in Edit Mode would fail the armature Edit Mode switch - the importer first returns to Object Mode when an armature is built - crash fix.
- IMP-7 - `int(float('inf'))` in an intish read raises a raw OverflowError - reported as the parse error `Expected int_float, got 'inf'` - consistent error type.
- EXP-1 - polygon material index beyond the slot list aborts the export (IndexError) - clamped to the last slot (what Blender itself draws) - crash fix.
- EXP-2 - envelopes were read from the evaluated object remembered during the walk - the evaluated object is fetched again at envelope time (same depsgraph, same vertex order) - avoids a stale evaluated pointer after view-layer updates; same output.

## Parity notes (black-box findings that refine the spec; not deviations)

- PAR-1 (spec 18.3/18.4 "second block appends") - observed original: after `keyframe_points.add(n)` the n keys are written to points 0..n-1, so a second key block for an existing F-Curve overwrites the first points and the appended points stay at (0, 0) with the default interpolation; `update()` merges them into one key at frame 0. Seen on re-import of exported files where an object frame and a bone frame share a name (two `Animation anim-<name>` blocks). New code reproduces it (`xsi_import.add_fcurves`, smoke scenario `scenario_duplicate_animation`).
- PAR-2 (spec 22.3 exporter quaternion) - observed original output equals `local.to_3x3().transposed().to_quaternion()` (no explicit normalise before the transpose); normalising first changes the 6th decimal and the sign of near-zero components and picks the other sign for w = 0 keys. New code matches byte for byte on the corpus.
- PAR-3 (spec 18.1 sample()) - linear (location/Euler) interpolation between keys is done with mathutils `Vector.lerp` (single precision); double-precision interpolation changed the 6th decimal of re-exported keys on in-between frames.

## Known remaining difference

- REM-1 - `quat_anims_to_euler` + `remove_negative_rotations` (profiles all_on, anims_euler; 4 corpus files: bvcons_IDLE, bvcons_Cons, fvghoul_skel, fvghoul_morph) - for keys whose Euler angle is exactly +-pi (w = 0 half-turns) the original stores 3.14159274 where the new code stores 3.14159250 (or the reverse): one float32 ulp (2.4e-7 rad), from the sign of a zero matrix element deciding atan2(+-0, -1) before the modulo. Rotations are equivalent; the parity dump shows it only as 1e-5 rounding flips (within tolerance). Tried 3x3/4x4, conjugate/inverse, canonical-quaternion and compatible-Euler variants; none reproduces the original's choice for all keys, so it is left as is.

## Review fixes (after the parity runs)

- REV-1 - exporting while an object is in Edit Mode wrote the frame without its mesh, or raised with a generative modifier - the exporter switches to Object Mode first, so the mesh is exported as shown - found by code review; not covered by the corpus.
- REV-2 - importing while another object is in Edit Mode left that object in Edit Mode with its edits unsaved - the importer switches to Object Mode first - found by code review.
- REV-3 - a PAK read error during import surfaced as a raw Python traceback - reported as `PAK read failed: <error>` and the import is cancelled (also in the MSH importer).
