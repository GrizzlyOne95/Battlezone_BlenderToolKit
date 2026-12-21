# Clean-room build contract (BZ2 XSI + MSH inside Battlezone Blender Toolkit)

## Clean-room rule (applies to every implementer)
- Inputs you MAY use: /home/claude/cleanroom/spec/*.md, this file, /home/claude/cleanroom/DECISIONS.md,
  the toolkit repo /home/claude/battlezone_blendertoolkit, Blender's Python API (introspect bpy in
  /home/claude/bpyenv/bin/python, bpy 5.2.6), public Blender documentation, the sample asset files
  under /home/claude/samples, and parity reports under /home/claude/cleanroom/parity/ (black-box
  results only).
- You MUST NOT open, read, grep, import or copy anything under /home/claude/grizzlyone95/, nor fetch
  github.com/frute94/* or github.com/GrizzlyOne95/io_scene_bz2xsi / io_scene_bz2msh source in any way,
  nor any installed copy of those add-ons. If the spec is unclear, write the question into
  /home/claude/cleanroom/questions/<your-area>.md and choose the most reasonable behaviour.
- New files carry the toolkit's GPL header:
  ```
  # Battlezone Blender ToolKit
  # Copyright (C) 2026 "GrizzlyOne95" and contributors
  #
  # This file is part of Battlezone Blender ToolKit, which is distributed
  # under the terms of the GNU General Public License v3.0.
  # See the LICENSE file or <https://www.gnu.org/licenses/>.
  ```
- Do not commit, push or touch git state. Do not edit files outside your listed area unless stated.
- Target Blender 4.5 LTS and 5.2.x (the toolkit supports both). Use the layered/slotted Action API where
  available (4.4+), and keep code paths that do not crash on 4.5.

## Package layout (all new code lives in bz98tools/bz2/)
| File | Owner | Purpose |
|---|---|---|
| bz2/__init__.py | integrator (not you) | imports the *_ui modules and calls their register()/unregister() |
| bz2/pak.py | SHARED | PAK reader + extraction + cache dir |
| bz2/pic.py | SHARED | Softimage PIC decoder + PIC→Blender image helper |
| bz2/dxtbz2.py | SHARED | DXTBZ2→DDS conversion |
| bz2/bcn.py | SHARED | BC4/BC5 DDS decoder + "repair empty Blender image" helper |
| bz2/textures.py | SHARED | texture lookup (XSI rule set and MSH rule set) + `.material` parser |
| bz2/pak_ui.py | SHARED | the single "Extract PAK" operator + menu function |
| bz2/xsi_format.py | XSI | XSI tokenizer/parser/document model/writer (bpy-free) |
| bz2/xsi_import.py, bz2/xsi_export.py | XSI | Blender import/export |
| bz2/xsi_ui.py | XSI | import/export operators, dialogs, menu funcs, register/unregister |
| bz2/msh_format.py | MSH | binary MSH reader (bpy-free) |
| bz2/msh_import.py | MSH | Blender import |
| bz2/msh_ui.py | MSH | import operator, dialog, menu func, register/unregister |
| tests/test_bz2_*.py | each owner | bpy-free unittest files picked up by tests/run_tests.py (import via tests/_bootstrap.py) |
| tests/blender52_bz2_*.py | each owner | headless-Blender smoke tests runnable as `python tests/blender52_bz2_x.py` with bpy |

Format modules (pak, pic, dxtbz2, bcn parsing parts, textures lookup, xsi_format, msh_format) must import
without bpy so the bpy-free unittest suite can use them. numpy may be imported lazily (bcn).

## Shared API (SHARED implements exactly these names; XSI/MSH call only these)
```
pak.PakError(Exception)
pak.PakArchive(path)                      # opens + reads tables; raises PakError with spec messages
  .path, .entries -> list of entry objects with .archive_path (str, backslash-separated as spec), .size, .offset
  .list_paths(extension=None) -> list[str]           # filter like spec ('.xsi' / '.msh'), spec order
  .resolve(name) -> str | None                        # exact / case-insensitive / bare-name rules per spec
  .read(archive_path) -> bytes
  .extract_all(dest_dir, overwrite=False) -> int      # number of files written; 1-based dir rule (DECISIONS D-S1)
pak.default_cache_dir(pak_path) -> str              # toolkit-namespaced, see DECISIONS
pak.ensure_extracted(pak_path, cache_dir=None) -> str   # marker logic per spec; returns cache dir
pic.PicError(Exception)
pic.decode_pic(path_or_bytes) -> (width, height, has_alpha, rgba_bytes_bottom_up)
pic.load_pic_image(path, convert_to_png: bool) -> bpy.types.Image | None   # spec §5 behaviour, custom props
dxtbz2.convert_to_dds(src_path) -> str | None       # writes sibling .dds per spec, never overwrites existing
bcn.decode_dds(path_or_bytes) -> numpy float32 array (h,w,4) top-row-first | None for non-BC4/BC5
bcn.repair_image(image, path) -> bool               # spec §7.5 replacement of an empty Blender image
textures.find_texture_xsi(ref, search_dirs, recursive, cache) -> str | None
textures.find_texture_msh(ref, search_dirs, extensions, recursive) -> str | None
textures.xsi_search_dirs(...) / textures.msh_search_dirs(...)   # build the directory lists per spec §8.1
textures.parse_material_file(path) -> dict          # spec §8.4
pak_ui.register(), pak_ui.unregister(), pak_ui.menu_func_import(self, context)
```
If the spec makes a helper behave differently per add-on, add a keyword (e.g. `rules="xsi"|"msh"`)
rather than a second module, and document it in the module docstring.

## Operator identity in the toolkit
Keep every original option's property identifier, type, label, description, default and enum items
exactly (UI parity). Change only bl_idname / class names to the toolkit namespace:
- XSI import: `import_scene.bztk_bz2_xsi`, menu text "Battlezone II XSI / PAK (.xsi, .pak)"
- XSI export: `export_scene.bztk_bz2_xsi`, menu text "Battlezone II XSI (.xsi)"
- MSH import: `import_scene.bztk_bz2_msh`, menu text "Battlezone II MSH / PAK (.msh, .pak)"
- PAK extract (one operator for both): `import_scene.bztk_bz2_pak_extract`, menu text "Battlezone II PAK Extract (.pak)"
Class names: `BZTK_OT_bz2_xsi_import` etc. Each *_ui module exposes register(), unregister() and its
menu function(s); it must not touch TOPBAR menus of other modules.
