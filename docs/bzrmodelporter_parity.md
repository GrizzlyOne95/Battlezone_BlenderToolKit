# BZRModelPorter fork: parity with the Modding Toolbox porter

`bz98tools/bzrmodelporter/` is DivisionByZero's BZRModelPorter with this repo's
changes. The Battlezone 98 Modding Toolbox vendors the same porter with its own
patches (`battlezone/meshes/bzrmodelporter_PATCHES.md` there). Both tools now
port legacy VDF/SDF/GEO models the same way and expose the same options.

## Options (CLI `port_models.py`, `auto_port_bz98_to_ogre` option keys, Blender export panels)

| Option | CLI | Default | Behaviour |
|---|---|---|---|
| Exact | `--exact` / `exact` | off | Original porter, byte for byte: no normal correction, turret-cockpit detection, POV-lookup change, `.map` strip, missing-texture fallback, bone scale, walker stabiliser, PNG preference, headlights default; extra options below forced to their defaults. Crash fixes stay. |
| Bands | `--bands 0,4` / `bands` | VDF 0,4; SDF 0 | band = lod*4 + rep. Band 4 = cockpit; any other single band replaces band 0 as the model (8 = low-poly). |
| Material names | `--materialnames porter\|model\|texture` | `porter` | `<model>_BZBase_<tex>` + `<tex>_D`; `<model>_<tex>` for both; legacy `<tex>`. Cockpit materials get `_cockpit` in the last two. |
| Texture format | `--texformat dds\|png\|none` | `dds` | PNG is written without Pillow. |
| Normals | `--normals stored\|smooth\|flat` | `stored` | stored GEO normals, per-position averaged face normals, or per-face normals. |
| Normal mode | `--normalmode CORRECT\|NONE\|FLIP` | `CORRECT` | (already present) |
| Headlights | `--headlights` / `--no-headlights` | on unless `--exact` (CLI) | Blender export panels keep their explicit per-export checkbox. |
| Dry run / report | `--nowrite`, `--verbose` | | Prints a per-model report (person, cockpit, submeshes, warnings) and the files a dry run would write. `run_with_report()` returns it as a `PortReport`. |

Run without Blender: `python scripts/bzrmodelporter_cli.py [options] model.vdf`.

## Fixes now matching the toolbox

`.map` texture-name strip (`x.map` was looked up as `x.map.map`), eyepoint POV
lookup (first wins, warns on several), turret cockpit detection, 32-bit indices,
local animation slices and zero-frame animations, BWD2 `EXIT` chunk and SDFC
13/13 vs 14/12 death-name handling, texture-name/extension strip and missing-`.map`
flat-colour fallback in materials, `None` scope texture means `__scope`
(this changes the Blender export default: an empty scope texture field now checks for
`__scope`, as the porter's own default always did).

Bone scale: the fork's `bone.size = transform.compute_scale()` is kept, but the
result is clamped. An axis within 1e-3 of unit length is exactly 1, and an axis
shorter than 1e-4 (NULL slots, all-zero CR transforms) becomes 1, so a part can
never produce a scale-0 bone. Stock models therefore get scale 1 like the toolbox
(which never ports `compute_scale`); only genuinely non-unit transforms differ.
`--exact` writes scale 1 always.

## Only in this fork

Skip-unchanged output writes and resource index/profile report, Pillow-free
`.map`/PNG textures (PNG beside the model preferred over the `.map`),
`import_geo` palette lookup, walker cockpit stabiliser, Ogre-native
(`ogre_space`) serializers, Ogre mesh edge lists / raw chunks, typed exceptions,
BWD2 writer and authoring API, skeleton validation, once-per-batch BWD2 skip.

## Known differences from the toolbox

* Default (non-exact) DDS textures are uncompressed A8R8G8B8 (RGBA); the toolbox's
  Pillow output is 24-bit RGB for opaque sources. Pixels are identical.
* A mesh with no geometry at all omits the empty submesh name table (the original
  and `--exact` write it).
* `.material` files use `\n`; the original (and `--exact`) use the platform line ending.

## Equivalence check

Measured against the toolbox at `origin/main` (301124a) on 24 stock 1.5 VDF/SDF
(`unzfs_bzone`, moon.act): `--exact` on both sides gave 24/24 byte-identical;
defaults on both gave 23/24 identical (textures compared as pixels, materials
ignoring line endings), the one difference being the empty name table above.
