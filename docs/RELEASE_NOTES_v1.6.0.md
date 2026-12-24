# Battlezone Blender Toolkit v1.6.0

## Summary

Battlezone II and Combat Commander support: XSI import and export, MSH import, PAK
archives and the BZ2 texture formats, in the toolkit itself. This replaces the separate
`io_scene_bz2xsi` and `io_scene_bz2msh` add-ons with a clean-room rewrite that the toolkit
can ship under its GPL-3.0 licence.

## Added

- **File > Import > Battlezone II XSI / PAK (.xsi, .pak):** meshes, normals, UVs, vertex
  colours, materials with BZ2 override values as custom properties, lights, cameras, frame
  flag emulation, object animation, skinned armatures from `SI_FrameBasePoseMatrix` bind
  poses and envelope weights, layered Actions on Blender 4.4+ and 5.x.
- **File > Export > Battlezone II XSI (.xsi):** active collection or selected objects,
  meshes, UVs, materials, vertex colours, envelopes, animation, rest-pose skinned export,
  optional helper meshes for empties and bones.
- **File > Import > Battlezone II MSH / PAK (.msh, .pak):** global or local hierarchy
  modes, multi-file import into per-asset collections, Rotate Root Frames conversion,
  skinned meshes as an Armature with weights, animation clips as slotted Actions,
  BZ2R/BZCC `.material` maps (diffuse, specular, normal, emissive, team colour).
- **File > Import > Battlezone II PAK Extract (.pak):** one extractor for both formats.
- Softimage `.pic` decoding (optional PNG copies), `.dxtbz2` to `.dds` conversion and
  BC4/BC5 DDS decoding with normal-map Z reconstruction.
- **Pure-Python Ogre binary <-> XML converter (`bz98tools/ogretools/ogre_xml_codec.py`):**
  replaces the crash-prone `OgreXMLConverter.exe` (`0xC0000005`) as the default converter
  in `OgreImport.py` and `OgreExport.py` (with standalone CLI drop-in support and a fix
  for the pre-existing `keep_xml=True` skeleton export bug). Custom external converter
  paths remain supported.

Every option keeps the identifier, label, description and default of the original add-on.

## Differences from the original add-ons

- The operators have toolkit names (`import_scene.bztk_bz2_xsi`, `export_scene.bztk_bz2_xsi`,
  `import_scene.bztk_bz2_msh`, `import_scene.bztk_bz2_pak_extract`), so they can sit next
  to the old add-ons while you compare.
- The MSH PAK extractor filed files under the wrong folders (0-based folder numbers); it now
  uses the same 1-based rule as the XSI extractor.
- The PAK cache folder is `bz98tools/bz2_pak_cache` in the temp folder.
- Files that crashed the original importers now import: 11 XSI files that stopped with an
  index error in the mesh step, and 2 MSH files with an empty node name. Damaged
  input is skipped with a warning rather than aborting the import.
- The MSH "Vertex Colors" option still creates nothing, as in the original.

Full list: `docs/bz2_cleanroom/DEVIATIONS_*.md`.

## Testing

- `tests/bz2_parity/` runs the original add-ons and the new code on the same files in
  headless Blender 5.2.6 and compares the results: 184 XSI and 172 MSH files from public
  Battlezone repositories, 27 option profiles, 4,091 runs. 3,932 are identical, 35 differ
  by at most 1e-5 (float32 rounding, e.g. Euler keys at exactly ±π), 123 are files that
  crash the original and import with the new code, and 1 is the PAK folder fix above. No
  mismatches. MSH Action slots are compared as a set, because the original's own slot order
  changes from run to run.
- New bpy-free tests (`tests/test_bz2_*.py`) and Blender smoke tests
  (`tests/blender52_bz2_*.py`).
- Blender 4.5 code paths are in place but were not run.

## Credits

The original Blender plug-ins for these formats were written by frute94, with earlier mesh
and material fixes from ZerothDivision. See `docs/bz2_cleanroom/README.md` for how the
rewrite was done without their code.
