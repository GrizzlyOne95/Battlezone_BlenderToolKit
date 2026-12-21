# Clean-room specification: Battlezone II / Combat Commander `.msh` importer for Blender

Status: functional specification for an independent re-implementation.
Scope: the MSH parser, the Blender importer, the add-on registration/UI, the developer
validation tools and the tests of the existing `io_scene_bz2msh` extension (manifest
version 1.3.0). Out of scope (specified elsewhere): the PAK archive reader, the Softimage
PIC decoder, the BC4/BC5 DDS decoder and the generic DXTBZ2 container description. This
document only says how the MSH side *calls* them and what it does with their results.

Conventions used in this document

* "u8/u16/u32/i32/f32" are little-endian unsigned/signed integers and IEEE-754 single floats.
* Offsets in record tables are relative to the start of that record.
* "BZ2 space" means the raw coordinate system of the file (left-handed, Y up).
* "Blender space" means Blender's right-handed, Z-up world.
* Matrices in formulas are written in Blender's column-vector convention (`v' = M v`)
  unless explicitly said to be "row form" (the file's own convention, `v' = v M`).
* `P` is the 4x4 axis-swap matrix defined in section 6.1; `P3` is its upper-left 3x3.
* "MUST" items are parity requirements. "QUIRK" items describe behaviour of the original
  that parity tests can observe; each says whether the re-implementation should match it.
* Text in `code font` that is an identifier, label, description, file name or constant is an
  interface fact that must be reproduced exactly.

Contents

1. Package and registration facts
2. Operators, properties and panel layout
3. MSH binary format
4. Hierarchy (node stream) decoding
5. Recovery heuristics for non-standard node records and skinned payloads
6. Coordinate conversion
7. Import pipeline overview
8. Mesh construction (shared rules)
9. LOCAL mode (object hierarchy)
10. GLOBAL mode (single mesh)
11. Skinned blocks as Armature
12. Materials and textures
13. Animation import
14. PAK import flow and the PAK extractor operator
15. Error handling and user-facing messages
16. Developer tools (JSON dump, writer, decode validator)
17. Existing tests and what they verify
18. Parity checklist (observable properties to compare)
19. Known quirks, bugs and open research points
20. Licence, attribution and third-party findings
Appendix A. Render-flag constants
Appendix B. DXTBZ2 to DDS conversion as invoked by the importer
Appendix C. Glossary of record field names

---

## 1. Package and registration facts

### 1.1 Extension manifest (`blender_manifest.toml`)

| Key | Value |
|---|---|
| `schema_version` | `"1.0.0"` |
| `id` | `"io_scene_bz2msh"` |
| `version` | `"1.3.0"` |
| `name` | `"Battlezone II MSH Importer"` |
| `tagline` | `"Import Battlezone II MSH, PAK, animation, and texture data"` |
| `maintainer` | `"GrizzlyOne95"` |
| `type` | `"add-on"` |
| `website` | `"https://github.com/GrizzlyOne95/io_scene_bz2msh"` |
| `license` | `["SPDX:MIT"]` (historical; see section 20) |
| `blender_version_min` | `"4.5.0"` (no maximum) |
| `[permissions] files` | `"Access local MSH/PAK files and decode or cache texture images"` |
| `[build] paths` | the six runtime modules (`__init__.py`, BC decoder, MSH parser, PAK reader, importer, PIC decoder). Tests, docs and helper scripts are excluded. |

There is no legacy `bl_info` dictionary; CI fails if one appears. CI pins Blender 4.5.14 LTS,
runs `extension validate`, `extension build`, validates the built ZIP and checks that the ZIP
contains exactly the declared runtime files plus the manifest.

When the code is merged into the Battlezone Blender Toolkit as an all-in-one add-on, the
operator `bl_idname`s, labels and property identifiers listed below are the compatibility
surface (presets and scripts refer to them). Keep them unchanged unless the toolkit owner
decides otherwise.

### 1.2 Registration

* Two operator classes are registered: the MSH/PAK importer first, then the PAK extractor.
* One menu function is appended to `TOPBAR_MT_file_import`. It adds two entries, in this order:
  1. operator `import_scene.io_scene_bz2msh`, menu text `BZ2 MSH / PAK (.msh, .pak)`
  2. operator `import_scene.io_scene_bz2pak_extract_msh`, menu text `Battlezone II PAK Extractor (.pak)`
* Unregistration removes the menu function first, then unregisters the extractor, then the importer.
* Heavy modules (parser, importer, PAK reader) are imported lazily inside `execute()`/the enum
  callback, so registering the add-on does not import NumPy or parse anything.

---

## 2. Operators, properties and panel layout

### 2.1 MSH/PAK import operator

| Fact | Value |
|---|---|
| `bl_idname` | `import_scene.io_scene_bz2msh` |
| `bl_label` | `Import MSH` |
| Tooltip (class docstring) | `Import BZ2 MSH file` |
| `bl_options` | `{'UNDO', 'PRESET'}` |
| Base | Blender `ImportHelper` mixin (supplies `filepath` and the file-browser invoke) |
| `filename_ext` | `.msh` |
| `filter_glob` | StringProperty, default `*.msh;*.pak`, options `{'HIDDEN'}` |
| `directory` | StringProperty, subtype `DIR_PATH` (no name/description) |
| `files` | CollectionProperty, name `File Path`, type `OperatorFileListElement` (this enables multi-select in the file browser) |
| Class constant (not a property) | default texture-extension list `.pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2` |

User-facing properties (identifier, type, label, description, default):

| Identifier | Type | Label (`name`) | Description | Default | Notes |
|---|---|---|---|---|---|
| `pak_msh_path` | Enum (dynamic items) | `Archive Asset` | `MSH asset inside the selected PAK archive` | (first item) | items: see 2.1.1 |
| `pak_cache_dir` | String, subtype `DIR_PATH` | `PAK Cache` | `Optional directory used to cache extracted PAK contents` | `""` | |
| `import_collection` | Bool | `Create Collection` | `Import into collection` | `False` | |
| `import_mode` | Enum | `Import Mode` | `Each import mode has a compromise.` | `LOCAL` | items below |
| `data_from_faces` | Bool | `Data from faces` | `Import mesh data from loop indices instead of raw block data` | `False` | GLOBAL only |
| `import_mesh_normals` | Bool | `Normals` | `Import mesh normals` | `True` | |
| `import_mesh_vertcolor` | Bool | `Vertex Colors` | `Import mesh vertex colors` | `True` | no effect, see 19 |
| `import_mesh_materials` | Bool | `Materials` | `Import mesh face materials` | `True` | |
| `import_mesh_uvmap` | Bool | `UV Maps` | `Import mesh texture coordinates` | `True` | |
| `find_textures` | Bool | `Recursive Image Search` | `Search subdirectories for any associated images (Slow for big directories)` | `False` | |
| `find_textures_ext` | String | `Formats` | `Additional file extensions to check for` | `.pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2` | whitespace separated, order = priority |
| `auto_convert_dxtbz2` | Bool | `Auto-convert .dxtbz2` | `Automatically strip headers from .dxtbz2 files to create .dds files` | `True` | |
| `convert_pic_textures` | Bool | `Convert PIC to PNG` | `Decode Softimage PIC textures and save PNG copies next to the source images` | `True` | |
| `place_at_cursor` | Bool | `Place at Cursor` | `Imported objects are placed at cursor if enabled, otherwise at center` | `False` | |
| `rotate_for_yz` | Bool | `Rotate Root Frames` | `Rotate root frames so they match blender's world orientation` | `True` | |
| `import_skinned_armature` | Bool | `Skinned as Armature` | `Import skinned models (characters, walkers) as an Armature with a weighted mesh instead of rigid node objects` | `True` | |
| `import_animations` | Bool | `Import Animations` | `Import object transform animations from MSH (if present)` | `False` | |

No property has min/max limits (there are no numeric properties).

`import_mode` enum items (identifier, name, description), in this order:

| Identifier | Name | Description |
|---|---|---|
| `GLOBAL` | `Global Mesh` | `Import the global mesh` |
| `LOCAL` | `Local Meshes` | `Import local meshes (with object hierarchy)` |

#### 2.1.1 Dynamic items of `pak_msh_path`

Evaluated whenever Blender asks for the items (every redraw):

1. If the operator's `filepath` is empty, does not end in `.pak` (case-insensitive) or does not
   exist: a single item with identifier `""`, name `Select a .pak file`, description `""`.
2. Otherwise read the PAK table of contents with the PAK reader and list the archive paths
   whose name ends in `.msh` (case-insensitive), in archive order. Archive paths are the
   PAK reader's backslash-joined `directory\name` strings.
   * If none: single item (`""`, `No .msh assets in archive`, `""`).
   * Else one item per path: identifier = path, name = path, description `""`.
3. If reading the archive raises: single item (`""`, `PAK read failed: <exception text>`, `""`).

#### 2.1.2 Multi-file selection rule

The multi-select list is computed as: join `directory` with each `files[i].name` (in the
order of the `files` collection), keep only paths that are existing regular files, and use
the list only if it has **two or more** entries; otherwise the list is empty and the single
`filepath` is used.

#### 2.1.3 Panel layout (custom `draw`), top to bottom

1. Only when `filepath` ends with `.pak` (case-insensitive): a box containing a label
   `PAK Asset Selection` (icon `PACKAGE`), then `pak_msh_path`, then `pak_cache_dir`; then a
   separator.
2. `import_mode`, drawn expanded (two toggle buttons in one row).
3. Only when `import_mode == 'GLOBAL'`: `data_from_faces`.
4. If the multi-select list (2.1.2) is non-empty: a label
   `<N> files will be imported as collections.` (N = list length). Otherwise
   `import_collection` with icon `COLLECTION_NEW`.
5. Separator.
6. Box: label `Mesh Data` (icon `MESH_DATA`), then a column with
   `import_mesh_normals` (icon `NORMALS_VERTEX`), `import_mesh_vertcolor` (icon `GROUP_VCOL`),
   `import_mesh_materials` (icon `MATERIAL_DATA`), `import_mesh_uvmap` (icon `GROUP_UVS`).
7. Separator.
8. Box: label `Texture Settings` (icon `TEXTURE_DATA`), then a column that is **disabled
   (greyed) when `import_mesh_materials` is off**, containing `find_textures`
   (icon `TEXTURE_DATA`), `find_textures_ext`, `convert_pic_textures` (icon `FILE_IMAGE`),
   `auto_convert_dxtbz2` (icon `FILE_REFRESH`).
9. Separator.
10. Box: label `Animations` (icon `ACTION`), then a column with `import_animations`
    (icon `ACTION`) and `import_skinned_armature` (icon `ARMATURE_DATA`).
11. Separator.
12. `place_at_cursor` (icon `PIVOT_CURSOR`).
13. `rotate_for_yz` (icon `ORIENTATION_GLOBAL`).

#### 2.1.4 Execute

1. Collect all operator properties as keyword options, excluding `filter_glob`, `directory`,
   `pak_msh_path` and `pak_cache_dir` (note: `files` and `filepath` are included; `files` is
   passed through but never used).
2. Add option `multi_select` = the list from 2.1.2.
3. If `filepath` ends with `.pak` (case-insensitive): run the PAK flow (section 14.1), which
   replaces `filepath`, forces `find_textures = True` and adds `texture_search_root`.
4. Run the import (section 7) and return `{'FINISHED'}`.

### 2.2 PAK extractor operator

| Fact | Value |
|---|---|
| `bl_idname` | `import_scene.io_scene_bz2pak_extract_msh` |
| `bl_label` | `Extract PAK` |
| Tooltip | `Extract Battlezone II PAK archive` |
| `bl_options` | `{'PRESET'}` (no UNDO) |
| Base | `ImportHelper` |
| `filename_ext` | `.pak` |
| `filter_glob` | default `*.pak`, `{'HIDDEN'}` |
| `output_dir` | StringProperty, name `Output Directory`, description `Directory to extract the archive contents into`, subtype `DIR_PATH`, default `""` |

Panel: only `output_dir`. Behaviour: section 14.2. Single file only (no `files` collection).

---

## 3. MSH binary format

All data is little-endian, tightly packed (no alignment padding anywhere, including after
odd-length strings and after u16 arrays). There is no file-level checksum. The format is the
same for Battlezone II and Combat Commander as far as this importer is concerned: the parser
has no version-dependent branch and never inspects the version word. Differences between
games surface only as (a) optional records present or absent, (b) the BZ2R/BZCC
`.material`-file naming convention (section 12) and (c) node records or skinned payloads that
need the recovery heuristics of section 5.

### 3.1 String encoding ("length-prefixed name")

| Offset | Type | Meaning |
|---|---|---|
| 0 | u16 | `L` = byte length of the following string **including** its terminating NUL |
| 2 | u8[L] | string bytes |

Decoding rule (MUST): take the first `L-1` bytes (all bytes except the last one, whatever the
last byte is), decode as ASCII **dropping** any byte >= 0x80 (not replacing it). `L = 0` gives
the empty string and consumes only the 2 length bytes.

### 3.2 Common value records

| Record | Size | Layout |
|---|---|---|
| Vector3 | 12 | f32 x, f32 y, f32 z |
| UV | 8 | f32 u, f32 v |
| Colour (vertex colour) | 4 | u8 b, u8 g, u8 r, u8 a (BGRA byte order) |
| ColourValue (material colour) | 16 | f32 r, f32 g, f32 b, f32 a |
| Matrix | 64 | four rows of 4 f32: `right`, `up`, `front`, `posit` (row form) |
| Quaternion | 16 | f32 s (scalar/w), f32 x, f32 y, f32 z |
| Plane | 16 | four f32 `p0 p1 p2 p3`; geometric meaning (n_x, n_y, n_z, d), see 5.2 |
| Vertex (node vertex) | 32 | Vector3 position, Vector3 normal, UV uv |
| Face | 20 | u16 bucky (material) index, u16[3] position indices, u16[3] normal indices, u16[3] uv indices |
| AnimKey | 36 | f32 frame, u32 type, Quaternion (16), Vector3 (12) |
| WeightEntry | 6 | f32 weight, u16 node (state) index — packed, 6 bytes (not 8) |

Matrix semantics: the file matrix is a row-vector transform, i.e. `right`, `up`, `front` are
the local X, Y, Z axes and `posit` is the translation (fourth element of each row is normally
0,0,0,1). The equivalent column-vector matrix is its transpose; this document writes
`T(m)` for "the 4x4 whose columns are right, up, front, posit".

### 3.3 File header (44 bytes, offset 0)

| Offset | Type | Name | Use |
|---|---|---|---|
| 0 | u8[4] | file type tag | not validated |
| 4 | u32 | version id | not validated, not used |
| 8 | u32 | block count `B` | number of blocks that follow |
| 12 | u8[32] | unused | preserved by the developer writer only |

The blocks follow immediately. Block *k+1* starts right after the end-of-file marker that
terminated block *k*'s node stream (section 4), **not** at block *k*'s declared end (QUIRK,
section 19). Nearly all assets have `B = 1`.

### 3.4 Block

| Order | Field | Encoding |
|---|---|---|
| 1 | block key | u32 (unused) |
| 2 | block size `S` | u32. Let `block_end` = (offset after this field) + `S`. Used only to bound heuristic scans (sections 4–5). Primary reads are not bounded by it. |
| 3 | block name | length-prefixed name |
| 4 | bounding sphere | 80 bytes: f32 radius, Matrix (64), f32 width, f32 height, f32 breadth (unused by importer) |
| 5 | block header | 28 bytes: f32 dummy, f32 scale, u32 indexed, u32 move-anim, u32 old-pipe, u32 is-single-geometry, u32 **skinned** (only `skinned` is used: non-zero = skinned) |
| 6 | positions | u32 count, then count × Vector3 |
| 7 | normals | u32 count, then count × Vector3 |
| 8 | uvs | u32 count, then count × UV |
| 9 | vertex colours | u32 count, then count × Colour (unused by importer) |
| 10 | faces | u32 count, then count × Face |
| 11 | bucky descriptors | u32 count, then count × BuckyDescriptor (3.6) |
| 12 | vertex weights (`vert_to_state`) | u32 count `W`; then W lists, each: u32 `n`, then n × WeightEntry |
| 13 | block vertex groups | u32 count, then count × VertexGroup (3.7) |
| 14 | block indices | u32 count, then count × u16 |
| 15 | block planes | u32 count, then count × Plane (unused by importer) |
| 16 | state matrices | u32 count, then count × Matrix |
| 17 | block states | u32 count, then count × AnimKey (unused by importer) |
| 18 | animation clips | u32 count, then count × Clip (3.9) |
| 19 | either a skinned payload (section 5.3) **or** the root node record (3.8) | decided by peeking the next u32: equal to `0xF18F2BDE` → skinned payload |
| 20 | node stream | section 4, terminated by `0xE3BB47F1` |

Weight lists: list *i* belongs to block position *i* when `W` equals the number of block
positions; each entry names a node by its **state index** (3.8) and a weight.

### 3.5 Optional sub-records ("optionals")

Bucky descriptors and vertex groups (block-level and node-level) are each followed by up to
three optional records, probed **in this fixed order**:

1. Peek u32. If it is `0x9709513E` (MATERIAL), consume it and read a Material record;
   otherwise leave the stream where it was.
2. Peek u32. If it is `0x7951FC0B` (TEXTURE), consume it and read a Texture record;
   otherwise leave the stream.
3. Peek u32. If it is `0x9709513F` (END OF OPTIONALS), consume it; otherwise leave the stream.

Material record (after the tag):

| Order | Field | Encoding |
|---|---|---|
| 1 | name | length-prefixed name (may be empty; BZ2R/BZCC names usually end with `.material`) |
| 2 | diffuse | ColourValue |
| 3 | specular | ColourValue |
| 4 | specular power | f32 |
| 5 | emissive | ColourValue |
| 6 | ambient | ColourValue |

(68 bytes after the name.) Exporter-generated unnamed materials are conventionally named
`mat` + hexadecimal CRC of their colour inputs by other tools; this importer treats an empty
name as "unnamed".

Texture record (after the tag): length-prefixed name, u32 texture type, u32 mipmap count.
Only the name is used.

Because the probing order is fixed, a Texture record written before a Material record means
the Material is never recognised (the stream then desynchronises). This is not handled.

### 3.6 BuckyDescriptor (block material slot)

| Order | Field | Type |
|---|---|---|
| 1 | flags | u32 |
| 2 | index count | u32 |
| 3 | vertex count | u32 |
| 4 | optionals | 3.5 |

Note the order: index count **before** vertex count (different from VertexGroup).

### 3.7 VertexGroup

| Order | Field | Type |
|---|---|---|
| 1 | state index | u32 |
| 2 | vertex count | u32 |
| 3 | index count | u32 |
| 4 | plane index | u32 |
| 5 | optionals | 3.5 |

A vertex group describes a contiguous run of a vertex array and of an index array (see 9.2).

### 3.8 Node record ("mesh" record), standard layout

| Order | Field | Encoding |
|---|---|---|
| 1 | name | length-prefixed name. An empty decoded name is a read **failure** (triggers section 5). |
| 2 | state index | u32 — node id used by animation tracks, weight lists and state matrices |
| 3 | is-single-geometry | i32 (expected −1, 0 or 1; not used by the importer) |
| 4 | render flags | u32 (Appendix A; read but not used by the importer) |
| 5 | local matrix | Matrix (row form, relative to the parent node) |
| 6 | vertex colours | u32 count, count × Colour (unused by importer) |
| 7 | planes | u32 count, count × Plane |
| 8 | vertices | u32 count, count × Vertex (32 bytes) |
| 9 | vertex groups | u32 count, count × VertexGroup (with optionals) |
| 10 | indices | u32 count, count × u16 |

Read-failure conditions of the standard layout: an empty name. The original also fails (via
memory exhaustion) on absurd element counts and silently reads short data at physical end of
file; the re-implementation SHOULD treat "an array would extend past the end of the file" as
a read failure (this triggers the same recovery path and only differs from the original on
corrupt input).

### 3.9 Animation clip

| Order | Field | Encoding |
|---|---|---|
| 1 | clip name | length-prefixed name |
| 2 | clip type | u32 (unused) |
| 3 | max frame | f32 (unused) |
| 4 | end frame | f32 (unused) |
| 5 | clip states | u32 count, count × AnimKey (unused) |
| 6 | tracks | u32 count, count × Track |

Track:

| Order | Field | Encoding |
|---|---|---|
| 1 | target state index | u32 |
| 2 | max frame | f32 (unused) |
| 3 | keys | u32 count, count × AnimKey |

AnimKey fields:

* `frame` (f32): time in **frames**; used directly as Blender frame numbers (no fps scaling,
  fractional frames allowed).
* `type` (u32): `1` = position only, `2` = rotation only, `3` = position + rotation.
  Any other value contributes to neither channel (see 13.4 for a subtle exception).
* quaternion: stored as (s, x, y, z). The stored quaternion is the **conjugate** of the
  local rotation in Blender's column-vector convention (equivalently: it is the rotation in
  the file's row-vector convention). Rotation used = normalise(q) then conjugate; a
  zero-magnitude quaternion means identity.
* vector: local translation relative to the parent node.
* Keys give the node's transform **relative to its parent node**, absolute (not a delta from
  the rest pose).

### 3.10 Marker constants

| Constant | Value | Meaning |
|---|---|---|
| END OF OPTIONALS | `0x9709513F` | closes an optionals list (3.5) |
| MATERIAL | `0x9709513E` | material record follows |
| TEXTURE | `0x7951FC0B` | texture record follows |
| CHILD | `0xF74C51EE` | node record follows, first child of the open node |
| SIBLING | `0xB8990880` | node record follows, next child of the same parent |
| END | `0xA93EB864` | closes the currently open node |
| EOF | `0xE3BB47F1` | ends the node stream of a block |
| SKINNED SECTION | `0xF18F2BDE` | unknown skinned payload in place of the root node record |

---

## 4. Hierarchy (node stream) decoding

### 4.1 Encoding (as written by the game's exporter and by the developer writer)

Every node record is followed by its children and then closed by its own END:

```
ROOT  [CHILD n1 …subtree of n1… END [SIBLING n2 …subtree of n2… END]…]  END  EOF
```

Formally, writing a node emits: its record; if it has a first child, CHILD + (write first
child); then END; then, if it has a next sibling, SIBLING + (write next sibling). The root
record itself is not preceded by a marker. Example, root R with children A and B, A with child C:

```
R CHILD A CHILD C END END SIBLING B END END EOF
```

### 4.2 Decoding rules (MUST)

State: a stack of open nodes (initially `[root]`) and a flag "just opened" which is true if
the most recent event opened a node that has not yet been closed by END. Initially "just
opened" is **true** when the root was read from a node record and **false** when the root is
synthetic (skinned payload, section 5.3).

Repeat:

1. Skip any number of u32 words equal to `0` (padding), as long as at least 4 bytes remain
   before `block_end`.
2. Read a u32 marker.
3. CHILD or SIBLING:
   * If the marker is SIBLING **and** "just opened" is true **and** the stack holds more than
     one node, pop the stack first (a SIBLING directly after a node, without END, implicitly
     closes it).
   * The parent is the top of the stack. Read a node record at the current position using the
     recovery-aware reader (section 5.1). Its depth level = parent level + 1.
   * Append it as the parent's **last** child (children keep stream order). The first child
     is the parent's "first child"; each later child is the "next sibling" of the previous one.
   * Push it; set "just opened" = true.
4. END: pop if the stack holds more than one node (the root is never popped); set "just
   opened" = false.
5. EOF: stop. The block is finished; the file position is now just after this marker.
6. Any other value: fail with `Unhandled Mesh Block <hex> - Note that oldpoop is not supported.`
   where `<hex>` is the value in lowercase hexadecimal with a `0x` prefix and no zero padding
   (for example `0x1234abcd`).

Notes:

* A SIBLING read while only the root is on the stack (e.g. right after the root record, or
  after the root's END) makes a child of the root.
* Unbalanced END words never pop the root.
* Reaching physical end of file inside the stream: the original re-uses the previous marker
  value and may loop forever or misparse. The re-implementation MUST instead fail with a
  format error (deviation accepted; corrupt input only).

### 4.3 Traversal order used everywhere else ("walk order")

Pre-order depth-first: the root, then for each child in stream order that child followed by
its whole subtree. Every place in this spec that says "in walk order" means this order.

---

## 5. Recovery heuristics for non-standard node records and skinned payloads

Some assets (older or third-party exports) contain node records in layouts other than 3.8, and
some skinned assets contain an unknown payload instead of a root node record. The original
recovers with the heuristics below. They are part of observable behaviour (they decide which
nodes and triangles appear) and MUST be reproduced for parity.

### 5.1 Recovery-aware node reader

Given a start position and `block_end`:

1. Try the standard layout (3.8). On success return it.
2. On failure, rewind to the start and try **alternate layout 1**, then (rewinding again)
   **alternate layout 2** (5.2). Return the first that succeeds.
3. If both fail, rewind and read the name (u16 + bytes). If the raw name bytes do not pass the
   "printable name" test (5.4), re-raise the **original** standard-layout failure.
4. Otherwise produce a **placeholder node**: that name, then read state index (u32),
   is-single-geometry (i32), render flags (u32) and the local matrix (64 bytes) that follow; no
   geometry; marked "partial". Then search for the next node marker (5.5) starting at the
   current position: if found, seek to that marker's offset (so the marker itself is read next
   by the stream decoder); if not found, seek to `block_end − 4`.

### 5.2 Alternate node layouts

Both start with: name (u16 `L` + `L` bytes, which must pass the printable-name test, else the
layout fails), state index u32, is-single-geometry i32, render flags u32, local matrix (64).
Then:

| Alternate layout 1 | Alternate layout 2 |
|---|---|
| u32 `n1` (must be > 0 and `n1×32` must fit before `block_end`), n1 × Vertex — "auxiliary vertices", kept but unused | same |
| 3 × f32 unknown values | 2 × f32 unknown values |
| — | u32 `nc` (must be > 0 and `nc×4` must fit), nc × Colour (vertex colours, unused) |
| u32 `np` (`np×16` must fit; 0 allowed), np × Plane | same |
| u32 `n2` (must be > 0 and `n2×32` must fit), n2 × Vertex — the node's vertices | same |
| tail (below) | tail (below) |

"Must fit" means current position + bytes ≤ `block_end`. Any violation, an unprintable name or
any exception during the attempt makes that layout fail and rewinds to the start.

Tail (shared):

1. u32 group count, then that many VertexGroups with optionals (no bounds check).
2. `expected` = sum of the groups' index counts.
3. Loop while at least 4 bytes remain before `block_end`:
   * Peek the next u32. If it is CHILD, SIBLING, END or EOF, stop.
   * If `expected` is non-zero and the word equals `expected`: read it as an index count, read
     that many u16 indices, stop.
   * Otherwise consume the word as an unknown "tail word". If more than 8 tail words have been
     consumed, the layout **fails**.
4. If no indices were read and `expected > 0`, try to rebuild triangles from the planes (5.6).
5. The node is "partial" when it still has no indices and `expected > 0`.

### 5.3 Skinned payload in place of the root

When the u32 at item 19 of 3.4 is `0xF18F2BDE`:

1. Read six u32: the marker itself and five counts (labelled for diagnostics only as vertex
   count, face count, normal count, uv count, extra count). None of them is used to parse.
2. Search for the next node marker (5.5) from the position after those 24 bytes. If none is
   found, fail with `Unhandled skinned mesh payload with no recoverable hierarchy.`
3. Seek to the found marker offset (the bytes in between are skipped unparsed).
4. Create a **synthetic root node**: name = the block name, or `skinned_root` if the block name
   is empty; state index 0; is-single-geometry 0; render flags 0; identity local matrix; no
   geometry. Mark the block as having a synthetic root.
5. Decode the node stream (section 4) with "just opened" = false, so the found CHILD/SIBLING
   creates a child of the synthetic root.

### 5.4 Printable-name test

Raw name bytes (including the terminator) pass when: there are at least 2 bytes, the last
byte is 0, and every other byte is in the range 32..126 inclusive.

### 5.5 Next-node-marker search

From the current position up to `block_end`:

1. Consider every byte offset (not only 4-aligned) where the 4-byte little-endian CHILD value
   occurs, and every offset where the SIBLING value occurs.
2. A candidate at offset `o` is plausible when a "node header plausibility test" passes on the
   bytes starting at `o+4`:
   * a u16 `L` is readable and `1 < L < 256`;
   * the name bytes, plus 12 bytes, plus 64 bytes all lie before `block_end`;
   * the name bytes pass the printable-name test;
   * the i32 at (name end + 4) is −1, 0 or 1;
   * the 16 f32 at (name end + 12) are all finite with absolute value < 1e20.
3. For a plausible candidate, additionally attempt a full standard-layout read at `o+4`. The
   candidate is rejected **only** if that read succeeds and ends beyond `block_end`. (QUIRK: a
   read that raises does *not* reject the candidate.)
4. Return the accepted candidate with the smallest offset, together with which marker it was;
   none if there are no accepted candidates.

### 5.6 Triangle reconstruction from planes

Used only by the alternate layouts when indices are missing:

1. Positions are the node's (second) vertex array.
2. For each plane in file order, with `n = (p0, p1, p2)` and `d = p3`: candidate vertices are
   those with `|n·pos + d| ≤ 1e-5` (n is used as stored, not normalised).
3. Remove candidates whose position equals (every component within 1e-6) an earlier kept
   candidate.
4. Triangulate the remaining candidates:
   * fewer than 3: nothing;
   * exactly 3: one triangle in candidate order;
   * more: compute the centroid `c`; let `nh` = normalise(n) (a zero-length vector normalises
     to (0,0,1)); tangent `t` = normalise(nh × (1,0,0)) if `|nh_x| < 0.9`, else
     normalise(nh × (0,1,0)); bitangent `b = nh × t`. Sort candidates (stable) by
     `atan2((p−c)·b, (p−c)·t)` ascending, then emit a fan `(v0, vi, vi+1)` for i = 1…k−2.
5. Skip any triangle whose sorted vertex triple was already emitted (by any plane).
6. If at least one triangle results, the node's index list becomes the flattened triangles and
   the **first** vertex group's index count is set to the new index count (other groups keep
   their counts — QUIRK, section 19).

---

## 6. Coordinate conversion

### 6.1 The axis-swap matrix

```
P = | 1 0 0 0 |
    | 0 0 1 0 |
    | 0 1 0 0 |
    | 0 0 0 1 |
```

`P` swaps Y and Z. It is its own inverse; `det(P3) = −1`.

When `rotate_for_yz` (Rotate Root Frames) is **on**, `C4 = P`, `C3 = P3`. When **off**,
`C4 = I4`, `C3 = I3`.

### 6.2 What is converted (MUST)

| Data | Formula (on) | Off |
|---|---|---|
| Mesh positions | `p' = P3 p` | raw |
| Mesh corner normals | `n' = normalise(P3 n)` (a zero vector stays zero) | `normalise(n)` |
| Face winding | corners emitted in order (0, 2, 1) because `det(C3) < 0` | file order (0, 1, 2) |
| Node local matrices (object `matrix_basis`) | `M' = P · T(m) · P` | `T(m)` |
| Rigid animation translation keys | `t' = P3 t` | raw |
| Rigid animation rotation keys | `R' = P · R(conj(normalise(q))) · P`, converted to a unit quaternion (a zero-magnitude `q` gives identity) | `conj(normalise(q))` (zero → identity) |
| Armature bind / rest / pose data | conjugation by `C4` inside the formulas of section 11 and 13.3 | identity |
| UVs | never converted except the V flip of 8.4 | — |

The winding rule is derived from `det(C3)`: with the option off the original keeps file
order, so faces of left-handed source data face inward in Blender. Parity MUST match this
(it is observable via face normals).

---

## 7. Import pipeline overview

Entry point receives `filepath`, the option set and `multi_select`.

1. If `multi_select` is non-empty: for each path in order, run one import (step 2) with
   "as collection" = **true**, ignoring `import_collection`. A failure aborts the remaining files.
2. Otherwise run one import of `filepath` with "as collection" = `import_collection`.
3. Return `{'FINISHED'}`.

One import:

1. Parse the whole file (sections 3–5). A parse error aborts before anything is created.
2. Per-import state: a map from node state index to Blender object (shared by **all blocks**
   of the file), a list of created objects, and a material cache keyed by material name
   (12.1). These caches do not persist between imports, so a second import of the same asset
   creates new data-blocks (Blender suffixes names `.001`, …).
3. Texture search directory list, in this order (12.3):
   1. folder of the `.msh` file;
   2. `<folder>/bitmaps`;
   3. `<folder>/textures` (lower case);
   4. Blender's *Preferences → File Paths → Textures* directory string, if non-empty, used
      verbatim (Blender `//` relative prefixes are **not** resolved);
   5. if a `texture_search_root` option was given (PAK flow): that root, then `<root>/bitmaps`.
4. Target collection: if "as collection", create a new collection named the file's base name
   **including the extension** (e.g. `tank.msh`; Blender may suffix it) and link it under the
   scene's master collection; otherwise use the scene's master collection.
5. Geometry:
   * GLOBAL mode: build one object from the **first block only** (section 10).
   * LOCAL mode: for each block in file order: if it qualifies for armature import (11.1),
     build the armature (section 11); otherwise, if it has a root node, build the object
     hierarchy (section 9). The root object of each block is recorded as a "root object".
6. If `import_animations`: remember the set of actions that existed before, run rigid
   animation import (13.2), then armature animation import (13.3) for each armature in
   creation order, then set the interpolation of **every keyframe point of every action
   created by this import** to `LINEAR` (handles untouched).
7. If `place_at_cursor`: add the 3D cursor location to the `location` of every root object
   (GLOBAL: the single object; LOCAL: each block's root object or armature object).
8. Link every created object that is not yet in the target collection to it, in creation
   order. (Armature objects are linked earlier, during creation, because edit mode needs it.)

The scene frame range, frame rate, active object and selection are **not** changed (except
that armature creation temporarily changes the active object and restores it).

---

## 8. Mesh construction (shared rules)

Input: a data-block name, a list of BZ2-space positions, a list of triangles (index triples in
file order), and optionally per-corner normals, per-corner UVs (both 3 per triangle in the same
order) and a per-triangle material list (entries may be "none").

### 8.1 Triangle filtering

Drop every triangle that repeats a vertex index or references an index outside
`0 … len(positions)−1`, together with its 3 corner normals, 3 corner UVs and its material
entry. Several stock meshes contain such triangles.

### 8.2 Geometry

* Vertices: every position, converted by `C3`, in input order. Vertices unused by any
  triangle are **kept** (no welding, no removal, no merge-by-distance).
* Faces: each remaining triangle with corner order (0,2,1) when `det(C3) < 0`, else (0,1,2).
  Loops are therefore in that per-face order.
* Created with Blender's "from vertices/edges/faces" bulk constructor (edges derived from faces).
* Mesh data-block name: the given name (Blender may suffix it).

### 8.3 Materials on faces

For each face whose material entry is not "none": if no slot of the mesh holds a material with
that exact name, append the material as a new slot; set the face's material index to the slot
of that name. Slots therefore appear in order of first use by faces. Faces with "none" keep
index 0. Material slots are on the mesh data (not object-linked).

### 8.4 UVs (only if `import_mesh_uvmap` and UVs were supplied)

Create one UV layer with Blender's default name (`UVMap`). For each loop, in loop order
(after the winding reorder), set `(u, 1 − v)`.

### 8.5 Normals (only if `import_mesh_normals` and normals were supplied)

1. Mark all faces smooth.
2. Corner normals, reordered like the loops and converted per 6.2, are set as **custom split
   normals** when their count equals the loop count (always true here). (The original also has
   a per-vertex fallback when the count equals the vertex count; unreachable in practice.)
3. Any exception while doing this is swallowed silently (the mesh keeps whatever state it
   reached).

When normals are not imported, the smooth flag is never set (faces stay flat-shaded as created
by the bulk constructor) and no custom normals exist.

### 8.6 Vertex colours

None. No colour attribute is ever created, regardless of `import_mesh_vertcolor` (see 19).

---

## 9. LOCAL mode (object hierarchy)

### 9.1 Objects

For each node in walk order (recursively from the block root):

1. Object name = node name; object data = the node mesh (9.2) or **none** (an Empty with
   Blender's defaults: plain axes, size 1) when the node has no vertices.
2. Object transform: assign `matrix_local` = converted local matrix (6.2) **before** setting
   the parent, then set `parent` to the parent node's object (plain object parenting, parent
   inverse left as identity). Result: `matrix_basis` equals the converted node matrix
   (decomposed by Blender into location / rotation (Euler XYZ) / scale; shear is lost).
3. Register the object in the state-index map under the node's state index (a later node with
   the same state index replaces the earlier entry).

Objects are not linked to the collection until step 8 of section 7. Blender may suffix
duplicate names.

### 9.2 Node mesh

1. Positions: all of the node's vertex positions.
2. Walk the node's vertex groups in order, keeping a running vertex offset `vs` (starts 0) and
   index offset `is` (starts 0). For group `g`:
   * If `import_mesh_materials`, obtain the material for (group material record, group texture
     record) via 12.1 — this happens even if the group has zero indices, so such materials
     exist in `bpy.data` with zero users. Otherwise the material is "none".
   * For `i = is, is+3, …` while `i < is + index_count(g)`: triangle
     `(vs + idx[i], vs + idx[i+1], vs + idx[i+2])` with that material.
   * `vs += vertex_count(g)`, `is += index_count(g)`.
3. Corner normals and UVs are taken from the referenced node vertices (`normal`, `uv` fields).
4. Build per section 8 with data-block name = node name.

Reading an index beyond the end of the index array raises (QUIRK: the original aborts the whole
import; see 19).

### 9.3 Rigid fallback for skinned blocks

If a skinned block is imported with `import_skinned_armature` off, it is processed exactly as
any other block in LOCAL mode (node hierarchy; a synthetic root becomes an Empty with identity
transform). Its clips are then imported as rigid object animation.

---

## 10. GLOBAL mode (single mesh)

Only `blocks[0]` is imported (a file with zero blocks raises). One object, named the block
name, with identity transform, no parent.

Mesh source decision:

* If the block has faces **and** (`data_from_faces` is on **or** the block index list is
  empty): **face path**:
  * positions = block positions;
  * triangles = each face's three position indices, in face order;
  * corner normals (only if the block normal array is non-empty) = block normal array
    indexed by each face's three normal indices; an out-of-range normal/uv index raises before
    triangle filtering (QUIRK);
  * corner UVs (only if the block uv array is non-empty) = block uv array indexed by the face's
    uv indices;
  * materials (only if `import_mesh_materials` and the block has bucky descriptors): obtain
    one material per bucky descriptor in order (12.1; all are created even if unused); each
    face uses descriptor `min(bucky_index, descriptor_count − 1)`.
* Otherwise: **index path**: positions = block positions; walk the block vertex groups exactly
  as in 9.2 step 2 but over the block index array (vertex offset accumulates group vertex
  counts); **no normals, no UVs, no materials**.
* With no faces and no indices: a mesh with vertices only.

Data-block name = block name. Animations in GLOBAL mode: see 13.2 note.

---

## 11. Skinned blocks as Armature

### 11.1 Qualification

A block is imported as an armature when **all** hold: mode is LOCAL; `import_skinned_armature`
is on; block header `skinned ≠ 0`; the block has ≥ 1 position; ≥ 1 face; the number of weight
lists equals the number of block positions; ≥ 1 state matrix.

### 11.2 Bind matrices (model space, BZ2 space, column form)

Let `nodes` = all nodes in walk order, `parent(i)` = state index of the parent node of the node
whose state index is `i` (built from the tree; later duplicates override).

For each node with state index `i` in walk order:

* if `i < number of state matrices`: `B_i = (T(S_i))⁻¹`, where `S_i` is state matrix `i`
  (the state matrices store the inverse bind in row form). A singular matrix raises.
* otherwise: `B_i = B_parent(i) · T(m_i)` if the node has a parent, else `T(m_i)` (`m_i` =
  node local matrix).

### 11.3 Armature creation

1. Create armature data and an object, both named the block name; link the object to the target
   collection immediately; record it as created.
2. Make it the view layer's active object and enter Edit Mode.
3. For each node in walk order: create an edit bone named the node name (Blender may suffix
   it; the actual name is remembered per state index — "bone name of `i`"); set head (0,0,0),
   tail (0,0.1,0), then set its matrix to `rigid(C4 · B_i · C4)`, where `rigid(X)` keeps only
   translation and rotation of X (Blender-style decomposition into location, rotation, scale;
   rebuild `Translation · Rotation`). Remember the resulting head position.
4. Second pass in walk order: set each bone's parent to the bone of `parent(i)` if any
   (not connected). Bone length: distances from this bone's head to the heads of the node's
   direct children; ignore distances ≤ 1e-3; length = `max(0.02, min(distances))` if any
   remain, else `0.05` (the tail moves along the bone's own Y axis).
5. Return to Object Mode and restore the previously active object.

The armature object keeps an identity transform. Bone roll comes from the assigned matrix.

### 11.4 Skin mesh

1. Name `<block name>_skin` (object and mesh data).
2. Geometry from the block **face path** of section 10 (regardless of `data_from_faces`),
   built per section 8.
3. Object transform identity; parent = the armature object (plain object parenting, identity
   parent inverse — *not* an armature-type parent).
4. Vertex groups: for each block position `v` in order and each entry of its weight list in
   order: skip if the entry's state index has no bone or its weight ≤ 0; otherwise create (on
   first use) a vertex group named the bone name, and assign vertex `v` with that weight in
   REPLACE mode (a repeated bone for the same vertex keeps the last weight). Groups are
   therefore created in order of first use.
5. Add a modifier named `Armature` of type `ARMATURE` targeting the armature object (other
   modifier settings default).
6. For every state index that has a bone, map it to the armature object in the shared
   state-index map only if the index is not already mapped.
7. Remember (armature object, block, bone-name map, bind matrices `B`) for animation import.

---

## 12. Materials and textures

### 12.1 Material identity and cache (MUST)

Inputs: an optional material record and an optional texture record.

* If the material record exists and its name is non-empty: key = that name.
* Else if there is no material record: key = `Default`; if a texture record exists, append
  `_` + texture name.
* Else (material record with empty name): key = `Solid_rrggbb` where `rr gg bb` are the
  diffuse r, g, b each mapped `clamp(round(c × 255), 0, 255)` and written as two **lowercase**
  hex digits; if a texture record exists, append `_` + texture name.

If the key is already in this import's cache, return the cached material (QUIRK: a named
material reused with a different texture record keeps the first texture). Otherwise create a
new Blender material named the key (Blender may suffix it), cache it under the key and build it
as follows.

### 12.2 Material construction

1. Ensure it uses nodes (only set the node flag if the node tree is missing; on 4.5 a new
   material has a default tree with a Principled BSDF and Material Output).
2. Set the legacy blend mode to `HASHED` (in Blender 4.2+ this maps to the *Dithered* render
   method). Guard the assignment if the property no longer exists on a future version.
3. The BSDF is the first node of type Principled BSDF in the default tree.
4. If a material record exists:
   * `Base Color` default = (diffuse r, g, b, 1.0) — diffuse alpha ignored;
   * if any of emissive r, g, b is non-zero: the emission colour input (`Emission Color`, or
     `Emission` on older Blender) default = (er, eg, eb, 1.0) and `Emission Strength` = 1.0.
5. `Roughness` default = 0.5 (always).
6. Specular colour, specular power and ambient are not used.
7. Texture map table:
   * If the key ends with `.material` (case-insensitive): locate the `.material` file
     (12.4) by searching `join(<msh folder>, key)` with extension list `[".material"]` and
     recursion = `find_textures`. If it exists, parse it (12.5) into
     {diffuse, specular, normal, emissive, teamcolor}.
   * If a texture record exists and the table has no non-empty `diffuse`, set
     `diffuse` = texture name.
   * Iteration order: diffuse, specular, normal, emissive, teamcolor (or just diffuse).
8. For each non-empty map entry `(which, texname)`:
   1. Resolve the path (12.3). If the result does not exist, skip silently.
   2. Load the image (12.6). If none, skip.
   3. Add an Image Texture node with that image, label `<which>: <file base name of the
      resolved path>`, location (−600, y) with y: diffuse 300, specular 0, emissive −300,
      normal −600, teamcolor 600.
   4. Wire by kind:
      * `diffuse`: image `Color` → BSDF `Base Color` (alpha not connected).
      * `normal`: set the image's colour space to `Non-Color`; add a Normal Map node at
        (−300, −600), `Strength` = 1.0 (other settings default: tangent space, no UV map
        named); image `Color` → Normal Map `Color`; Normal Map `Normal` → BSDF `Normal`.
      * `specular`: image colour space `Non-Color`; image `Color` → BSDF `Specular Tint`
        (or `Specular` on older Blender, if present); add an Invert node at (−300, 0)
        (default factor 1); image `Alpha` → Invert `Color`; Invert `Color` → BSDF `Roughness`
        (alpha holds gloss; roughness = 1 − gloss).
      * `emissive`: image `Color` → emission colour input; `Emission Strength` = 1.0.
      * `teamcolor`: node created, **not linked** (kept for inspection / baking).
   Colour-space changes are made on the image data-block and therefore affect every material
   sharing that image.

### 12.3 Texture path resolution

Search primitive "find(name, directories, extensions, recursive)":

1. If `name` exists as given (relative names are tested against the **process working
   directory**), return it unchanged.
2. Split the base name of `name` into stem and original extension.
3. For each extension in the list order (outer loop), for each directory in list order
   (inner loop): look for `<dir>/<stem><ext>`; if `recursive`, walk the directory tree top-down
   (operating-system listing order) testing `<subdir>/<stem><ext>` in every subdirectory;
   otherwise test only the directory itself. Missing directories are skipped. Return the first
   existing regular file.
4. Otherwise return the bare `stem + original extension` (which normally does not exist).

Notes: the original extension is **not** tried first; only the configured list is searched.
With the default list a `.pic` beats a `.tga` of the same stem, and `.dds` beats `.dxtbz2`.
The list is `find_textures_ext` lower-cased (case-folded) and split on whitespace; an empty
string yields no extensions. "Base name" uses the host OS separator rules (a Windows-style
`bitmaps\x.tga` is not split on Linux).

Resolution for textures: `find(texname, search_dirs, ext_list, recursive=find_textures)`; if
the result does not exist and `find_textures` is on, repeat with recursion forced on (same
result in practice); return the result.

### 12.4 `.material` file location

`find(join(msh_folder, key), search_dirs, [".material"], recursive=find_textures)`. In the
PAK flow `find_textures` is forced on.

### 12.5 `.material` file syntax (BZ2R / BZCC)

* Read as text with the platform default encoding (undecodable bytes raise and abort the
  import — QUIRK).
* A section header is a line that, after optional leading whitespace, starts with `[` and
  contains `]`; the section name is the text between them (trailing text ignored).
* Lines are ignored until a header whose name equals `texture` case-insensitively. After it,
  every line of the form `<optional whitespace><word characters> <optional whitespace> =
  <optional whitespace><value>` defines a key (lower-cased) and value (rest of the line,
  stripped of surrounding whitespace, quotes and comments **not** removed). Parsing stops at the
  next section header.
* Recognised keys: `diffuse`, `specular`, `normal`, `emissive`, `teamcolor`; later duplicates
  win; other keys ignored. Values are texture file names resolved via 12.3.

### 12.6 Image loading

Given an existing resolved path:

1. Extension = lower-cased extension of the path.
2. If it is `.dxtbz2`, the file exists and `auto_convert_dxtbz2` is on: call the dxtbz2→dds
   converter (Appendix B). If it returns an existing path, continue with that path and
   extension `.dds`.
3. If the extension is `.pic` and the file exists: PIC flow (12.7).
4. Otherwise load with Blender's image utility in "place-holder allowed, reuse existing image
   with the same file path" mode.
5. If the extension is `.dds`, an image was returned, it is not packed, its size is (0, 0)
   (Blender could not decode it) and the file exists: BCn fallback:
   * call the BC4/BC5 decoder with the path. It returns a float32 array of shape
     (height, width, 4), rows top-to-bottom, RGBA in 0..1 (BC5: normal X, Y with Z rebuilt;
     BC4: grey), or "none" for other formats; it may raise OS or value errors.
   * On error print `BC4/BC5 decode failed for <path>: <error>` to the console and keep the
     original image. On "none" keep the original image.
   * Otherwise remember the failed image's name, delete it, create a new image of that name and
     size (no alpha, byte buffer), fill pixels with the rows flipped (Blender stores bottom row
     first), pack it, set custom property `bcn_source` = the DDS path, and use it.

### 12.7 Softimage PIC flow

Let `png` = the PIC path with its extension replaced by `.png`.

1. If `convert_pic_textures` and `png` exists and its modification time ≥ the PIC's: load
   `png` (no place-holder, reuse existing), set custom properties on the image:
   `softimage_pic_source` = PIC path, `softimage_pic_png` = png path,
   `softimage_pic_format` = `Softimage PIC`; return it.
2. If an image already in `bpy.data` has `softimage_pic_source` equal to this PIC path,
   return it.
3. Decode with the PIC decoder (returns width, height, has-alpha flag and an RGBA byte
   sequence already in Blender pixel order). Decoder errors propagate and abort the import.
4. Create an image named the PIC file's base name (with `.pic`), that size, alpha = has-alpha;
   alpha mode `CHANNEL_PACKED`; pixels = bytes / 255; set `softimage_pic_source` and
   `softimage_pic_format` (not `softimage_pic_png`).
5. If `convert_pic_textures`: save it as PNG to `png` (raw file path set, format PNG), delete
   the in-memory image, load `png` as in step 1 and set the three properties. Return that.

---

## 13. Animation import

Runs only when `import_animations` is on (section 7 step 6).

### 13.1 Track merging (applies to rigid and armature clips)

Group a clip's tracks by target state index, keeping groups in order of first appearance.

* A group with one track is used unchanged (keys in file order, original types).
* A group with several tracks (seen in a few assets that have two nodes with the same name,
  e.g. BZ2R pilots' two `handl` nodes) becomes one merged track with the group's index:
  * position channel: take the **last** track in file order that has at least one key of type
    1 or 3; copy its position-bearing keys with type forced to 1;
  * rotation channel: take the last track that has at least one key of type 2 or 3; copy its
    rotation-bearing keys with type forced to 2;
  * merged keys = position copies followed by rotation copies, then stably sorted by frame.
  Keys are never interleaved between tracks.

### 13.2 Rigid (object) animation

1. Rest values: for every object in the state-index map, decompose its current
   `matrix_basis` into location and rotation quaternion (scale ignored); remember them by object
   name.
2. For each block in file order that does **not** qualify for armature import (11.1 —
   note: in GLOBAL mode no block qualifies), for each clip in file order:
   1. Create an action named `<block name>|<clip name>` (block name, not object name) with
      fake user on.
   2. For each merged track: look up the object by target state index. If found:
      * create animation data if missing; set rotation mode `QUATERNION`; assign the action;
        create a new slot of id type `OBJECT` named the object's name and assign it;
      * for each key in track order: if it carries position, set `location` = converted
        translation (6.2) and insert a `location` keyframe at `frame`; if it carries rotation,
        set `rotation_quaternion` = converted rotation (6.2) and insert a `rotation_quaternion`
        keyframe at `frame`;
      * record the clip for this object if it is the object's first clip ever;
      * record which channels (location / rotation_quaternion) this clip keyed for this object
        (from key types 1/2/3);
      * track the clip start = minimum frame over **all** keys (any type) of found tracks.
   3. Remember (action, keyed-channels map, start; start = 0 if no keys).
   No hemisphere correction is applied between successive rotation keys.
3. "Animated objects" = every object keyed (even with an empty track) by any clip.
4. Rest keys: for every clip and every animated object, let `missing` = the channels among
   {location, rotation_quaternion} that this clip did not key for it. If non-empty: set rotation
   mode `QUATERNION`; assign this clip's action; reuse the action's slot whose display name
   equals the object name or create one; set `location` and `rotation_quaternion` to the rest
   values; insert keyframes for the missing channels (location first) at the clip's start frame.
5. Final assignment: every object that was animated by at least one clip gets the **first clip
   created by step 2** (across all blocks) assigned, with its slot whose display name equals the
   object name.

GLOBAL mode note: the object map is empty, so each clip of every block yields an empty action
(name `<block name>|<clip name>`, fake user, no slots, no keys) and nothing is assigned.

### 13.3 Armature (pose-bone) animation

For each remembered armature (11.4 step 7):

1. Rest-local matrices for each state index `i` with a bind: `R0_i = rigid(B_i)` for a node
   without parent, else `R0_i = rigid(B_parent(i)⁻¹ · B_i)` (BZ2 space).
2. For each clip in file order:
   1. Create action `<armature object name>|<clip name>` with fake user; create animation data
      if missing; assign it; create a slot of id type `OBJECT` named the armature object name
      and assign it.
   2. For each merged track whose state index has a bone:
      * pose bone rotation mode `QUATERNION`; mark the index "animated in this clip";
      * position keys list = (frame, raw translation) for keys of type 1/3, in track order;
        rotation keys list = (frame, conj(normalise(q))) for keys of type 2/3 (identity if
        |q| = 0), in track order; both in raw BZ2 space;
      * frames = sorted set of the frames of **all** keys in the track (any type);
      * for each frame `f`:
        * `t` = sample(position keys, f) with linear vector interpolation, or the translation
          of `R0_i` if there are no position keys;
        * `r` = sample(rotation keys, f) with spherical linear interpolation (shortest arc), or
          the rotation of `R0_i` if there are no rotation keys;
        * `A = Translation(t) · Rotation(r)`;
        * `Basis = (C4 · R0_i · C4)⁻¹ · (C4 · A · C4)`; decompose into location `L` and
          quaternion `Q` (scale discarded);
        * if this is not the first frame of the track and `dot(previous Q, Q) < 0` (previous = the
          value actually keyed at the previous frame, after any negation), negate `Q`;
        * set the pose bone's `location = L`, `rotation_quaternion = Q` and insert keyframes for
          both channels at `f`.
      * Sampling rule: if `f` ≤ first key's frame → first key's value; otherwise scan adjacent
        pairs **in list order** and use the first pair with `f0 ≤ f ≤ f1` (factor 0 if
        `f0 = f1`); if none, the last key's value.
   3. Every bone whose state index was not animated in this clip: rotation mode `QUATERNION`,
      `location = (0,0,0)`, `rotation_quaternion = (1,0,0,0)`, keyframes for both at frame
      **0** (not the clip start).
3. If at least one clip exists, assign the first clip (and its slot named after the armature
   object) to the armature.

Unkeyed channels of an animated bone hold the **bind-local** value derived from the state
matrices (open research point, 19).

### 13.4 Keyframe insertion details

* Keyframes are inserted through the property keyframing call, which honours the user's
  keyframing preferences (e.g. "only insert needed"). Parity tests MUST use factory settings.
* Quaternion keys create 4 F-curves (`rotation_quaternion[0..3]`), location 3. Pose bone
  curves use the bone data paths (`pose.bones["<name>"].location` etc.).
* After all clips are created, every keyframe point of every newly created action is set to
  `LINEAR` interpolation (iterate layered action → layers → strips → channel bags → F-curves on
  Blender 4.4+/5.x; fall back to a flat F-curve list on older API).
* Blender 4.5 Action Slots are used throughout (`slots.new(id_type='OBJECT', name=…)`,
  `animation_data.action_slot`). The same calls exist on Blender 5.x where actions are always
  layered; no version branch is needed beyond the F-curve iteration fallback. (Untested on 5.x
  in the original; see 19.)

---

## 14. PAK import flow and the PAK extractor operator

### 14.1 Import from a PAK (importer operator)

1. If `pak_msh_path` is empty: report error `Select an MSH asset inside the PAK archive` and
   return `{'CANCELLED'}`.
2. Cache directory = `pak_cache_dir` stripped of surrounding whitespace, or "none" if empty.
3. Call the PAK reader's "ensure extracted" with (PAK path, cache directory or none). It
   returns (archive, extraction root). Behaviour of the shared reader as relied on here:
   * default root when none is given: `<system temp dir>/io_scene_bz2xsi/pak_cache/<pak base
     name>_<size in bytes>_<integer mtime>`;
   * the **whole archive** is extracted (overwriting) unless a marker file
     `.io_scene_bz2xsi_pak_complete` in the root contains `<size>:<integer mtime>` of the
     current PAK.
4. Call the archive's "extract entry" for `pak_msh_path` into the root without overwrite
   (rewrites only if missing or of different size); it returns the extracted file path.
5. Import that path (section 7) with `find_textures` forced **on** and option
   `texture_search_root` = extraction root (adds root and `root/bitmaps` to the search list).

If the multi-select list is non-empty while a PAK is the active file, the multi-select list
wins (each selected file, including the PAK itself, is imported as an MSH) — QUIRK, 19.

### 14.2 PAK extractor operator

1. Output directory = `output_dir` stripped; if empty: `<PAK folder>/<PAK base name without
   extension>`.
2. Read the archive with the PAK reader and extract every entry into the output directory
   **with overwrite**.
3. Report info `Extracted <entry count> files to <output directory>` and return `{'FINISHED'}`.
Errors propagate as Blender operator errors.

---

## 15. Error handling and user-facing messages

| Situation | Behaviour |
|---|---|
| PAK chosen, no archive asset selected | `self.report({'ERROR'}, "Select an MSH asset inside the PAK archive")`, CANCELLED |
| PAK extraction finished | INFO `Extracted <n> files to <dir>` |
| Archive asset list | item labels `Select a .pak file`, `No .msh assets in archive`, `PAK read failed: <exc>` |
| Unknown node-stream marker | exception text `Unhandled Mesh Block 0x<hex> - Note that oldpoop is not supported.` |
| Skinned payload without findable node marker | exception text `Unhandled skinned mesh payload with no recoverable hierarchy.` |
| Empty node name with no recovery possible | parse failure (original: a dedicated exception type with no message) |
| BC4/BC5 decode error | console line `BC4/BC5 decode failed for <path>: <error>`; import continues |
| Missing texture / `.material` file | silently skipped (no report) |
| Custom-normal assignment error | silently swallowed |
| Any other exception (parse errors, singular bind matrix, index out of range, PIC decode error, `.material` decode error, GLOBAL import of a 0-block file) | propagates out of `execute()`; Blender shows the Python error; objects already created stay in the scene (undo available) and remaining multi-select files are not imported |

The re-implementation may convert propagated exceptions into `self.report({'ERROR'}, …)` +
`{'CANCELLED'}` as long as the message text is preserved; the scene side effects before the
failure point need not be reproduced.

---

## 16. Developer tools

### 16.1 JSON dump (command-line, parser module run as a script)

For each path argument: parse it and write `<path>.json` (i.e. `foo.msh.json`) next to it,
**only if that file does not already exist**, as tab-indented JSON with sorted keys. Top level:
`verID`, `blockCount`, `fileType` (4 tag bytes as ASCII, non-ASCII dropped), `notUsed` (32 bytes
as space-separated uppercase two-digit hex), `meshRoot` (list of blocks).

Block object keys: `name` {`string`, `length` = len+1}, `bigSphere` {`radius`, `matrix`,
`Width`, `Height`, `Breadth`}, `blockInfo` {`key`, `size`}, `vertices`, `normals` (each
{`x`,`y`,`z`}), `uvs` ({`u`,`v`}), `colors` ({`b`,`g`,`r`,`a`}), `faces` ({`buckyIndex`, `verts`,
`norms`, `uvs`}), `buckys` ({`flags`, `indexCount`, `vertCount`, optional `matBlock`,
`matTexture`}), `vertToState` ({`count`, `array` of {`weight`, `index`}}), `groups`
({`stateIndex`, `vertCount`, `indexCount`, `planeIndex`, optional `matBlock`, `matTexture`}),
`indices`, `planes` (keys `d`,`x`,`y`,`z` naming the four floats **in file order**, i.e. the
key `d` holds the first float), `stateMats` (each {`right`,`up`,`front`,`posit`}), `States`
(AnimKeys {`frame`, `type`, `quat` {`s`,`x`,`y`,`z`}, `vect`}), `animList` ({`name`, `type`,
`maxFrame`, `endFrame`, `animations` [{`index`, `maxFrame`, `keys`}], `states`}), `mesh` (root
node), optional `skinnedSection` ({`startOffset`, `marker`, `vertexCount`, `faceCount`,
`normalCount`, `uvCount`, `extraCount`, `hierarchyOffset`, `hierarchyMarker`}), plus the
block-header fields merged in: `dummy`, `scale`, `indexed`, `moveAnim`, `oldPipe`,
`isSingleGeometry`, `skinned`.

Material JSON: {`name`, `diffuse`, `specular`, `specularPower`, `emissive`, `ambient`};
texture JSON: {`name`, `mipMapCount`, `type`}.

Node object keys: `name`, `isSingleGeometry`, `renderFlags`, `stateIndex`, `objectMatrix`,
`localColors`, `localGroups`, `localIndices`, `localPlanes`, `localVertex` (each {`pos`, `norm`,
`uv`}), optional `altLocalVertex` + `altUnknown`, optional `altTail`, optional `child` (first
child, recursively) and `siblings` (a one-element list holding the next sibling, recursively),
optional `partialRead: true`.

This tool is not exposed in Blender. Re-implementing it is optional; if re-implemented, the key
names above are its interface.

### 16.2 Writer (developer API, not used by the importer)

Writes a parsed file back: header (block count updated to the number of blocks; other header
bytes as read), then per block: the block key/size **as read** (size not recomputed), name
(encoded UTF-8 + NUL, u16 length including NUL), sphere, block header, the arrays of 3.4 items
6–18 in the standard layout, the root node stream per 4.1, and EOF. Optionals: MATERIAL +
record if present, TEXTURE + record if present; END OF OPTIONALS is **never** written (for
compatibility with older viewers). Skinned payload bytes, auxiliary vertices, unknown values and
tail words of recovered nodes are not written (recovered nodes are written in standard layout;
a skinned block's synthetic root is written as a real node). Used by the original author for
hierarchy round-trip checks; optional for the re-implementation.

### 16.3 Decode validator (command line)

For each MSH path, report for **block 0**: root name, synthetic-root flag, skinned-payload flag,
node count, nodes with geometry, clip count, number of distinct state indices that are animated
and exist, nodes whose matrix has a non-finite value, duplicate state indices (index → list of
node names in walk order), and per clip the track target indices that match no node. Output
format (one block per file):

```
FILE <path>
  root=<name> synthetic_root=<bool> skinned_section=<bool>
  nodes=<n> geometry_nodes=<n> clips=<n> animated_nodes=<n>
  invalid_matrices=<n>
    [<names>]                      (only if any)
  duplicate_state_indices=<n>
    state <i>: [<names>]           (sorted by i, only if any)
  clips_with_missing_targets=<n>
    <clip>: [<sorted unique targets>]   (sorted by clip, only if any)
```

(A blank line precedes each `FILE` line.) Optional for the re-implementation.

---

## 17. Existing tests and what they verify

All Blender tests run headless (`blender -b --factory-startup -P <script> -- <args>`), reset
with factory settings (empty scene) per import, and call the importer's module-level load
function directly with an explicit option dictionary (so the re-implementation should expose an
equivalent callable: `load(operator=None, context, filepath=…, **options)` returning
`{'FINISHED'}`, tolerant of `operator=None`).

| Test | Purpose | Pass criterion |
|---|---|---|
| corpus smoke | every `.msh` under a folder imported twice: LOCAL with animations, GLOBAL without | no exception; prints counts of files, imports, failures, armatures, objects |
| object bounding boxes | LOCAL, no animation, no materials: per mesh object name, parent name, vertex count, world-space min/max rounded to 0.01 | manual comparison |
| probe | LOCAL/GLOBAL ± animation; evaluated (modifier-applied) world-space vertex count and bounding box; armature bone counts; first 20 action names | manual comparison |
| render overview | imports with textures (recursive search, dxtbz2 and PIC conversion on), optionally sets a named clip and frame on every animated object (action matched by name suffix `|<clip>`, slot by display name = object name), renders four orthographic views to a contact sheet | visual |
| material check | for every material whose name ends with `.material` and whose file is next to the MSH: every map in the file that exists (MSH folder, its `textures` subfolder, or an optional texture root) must have an Image Texture node whose label starts with `<map>:`, a non-empty image, and (except `teamcolor`) an outgoing link; counts `Solid_` materials and images with `bcn_source` | exit code 0 |
| skinned pose dump + independent check | dumps evaluated skin vertices for `clip:frame` pairs (action selected by suffix, first slot), then an independent NumPy skinning reference (below) compares | worst vertex error < 1 mm (1e-3 units) |

Independent skinning reference (the mathematical definition parity must satisfy):

* bind `B_i = (T(S_i))⁻¹`; local `L_i = B_i` (root) or `B_parent⁻¹ · B_i`;
* for each track in file order: if it has type-1/3 keys, replace the translation of `L_i` by
  the linearly sampled translation; if it has type-2/3 keys, replace the rotation part by the
  rotation matrix of the slerped (shortest arc) conjugate quaternion `(−x, −y, −z, s)`;
* world `W_i = W_parent · L_i`;
* skinned vertex `v' = Σ w · W_i · B_i⁻¹ · v` over the vertex's weight list;
* convert to Blender with `(x, z, y)` (Rotate Root Frames on).

The importer passes this check while using `rigid()` locals and Blender's armature deform
(which normalises by total weight), which is why rigid binds and unit weight sums are assumed.

Corpus note from the original documentation: hierarchy decoding was checked against 815 MSH
files from the BZ2R / Workshop corpus.

---

## 18. Parity checklist (observable properties to compare)

For each test asset and each relevant option combination (at least: LOCAL+anim, LOCAL
no-anim, GLOBAL, GLOBAL+data_from_faces, rotate on/off, skinned armature on/off, materials on/off,
normals on/off, UVs on/off, collection on/off, multi-select, PAK):

Scene structure
1. Set, names, types (MESH / EMPTY / ARMATURE) and creation order of objects; collection
   membership and collection names.
2. Parent of each object, parent type, `matrix_parent_inverse` (identity).
3. `matrix_basis` / `location`, rotation (mode and value), `scale` of each object (tolerance
   ~1e-5).
4. Root-object placement with `place_at_cursor`.

Mesh data
5. Mesh data-block names; vertex count and coordinates (in order); polygon count; each
   polygon's vertex index sequence (winding); edges.
6. Smooth flags; custom split normals per loop (compare evaluated corner normals).
7. UV layer count, name, per-loop UV values.
8. Material slot list (order and names) and per-polygon material index.
9. Absence of colour attributes.

Materials
10. Material names (including `Solid_rrggbb[_tex]`, `Default[_tex]`); blend/render method;
    Principled `Base Color`, `Roughness`, emission colour and strength defaults.
11. Image Texture nodes: count, labels, locations, image file paths; Normal Map and Invert
    nodes; every link (from node/socket → to node/socket); image colour spaces.
12. Images: names, sizes, packed state, custom properties `bcn_source`,
    `softimage_pic_source`, `softimage_pic_png`, `softimage_pic_format`; side-effect files
    (`.dds` next to `.dxtbz2`, `.png` next to `.pic`).

Armatures
13. Bone names, parents, head/tail/roll (or rest `matrix_local`), lengths, connect flags.
14. Skin object name, vertex-group names and order, per-vertex weights, modifier name/type/target.

Animation
15. Action names, fake-user flags, slot names / identifiers per action.
16. Active action and active slot per object / armature after import.
17. F-curve data paths and array indices per slot; keyframe frames and values; interpolation
    (`LINEAR`); keyframe count per curve.
18. Evaluated world-space mesh vertex positions (modifiers applied) at selected clip/frame
    pairs, including frames between keys and frames before the first key.

Other
19. Operator identifiers, labels, property identifiers/defaults/descriptions, menu entry texts,
    panel order; report messages.
20. PAK cache directory location and marker file; extracted file layout.

---

## 19. Known quirks, bugs and open research points

Each item: **match** = parity tests expect the original behaviour; **decide** = implementer /
toolkit owner chooses, document the choice; **deviate OK** = original behaviour is undefined or
crashes, safer behaviour is acceptable.

1. *Vertex colours option does nothing* — `import_mesh_vertcolor` is shown and passed, but no
   colour attribute is ever created; MSH vertex colours (block and node, BGRA u8) are parsed
   and discarded. **decide** (default: match; if implemented, make it a named color attribute
   on the point or corner domain and note the parity break).
2. *Unkeyed skinned channels* — for an animated bone, a channel without keys in a clip holds
   the bind-local value from the state matrices. Some assets carry a different posed transform
   in the node matrices; the game's true behaviour is unknown. **match**, keep as open research.
3. *Unanimated bones reset at frame 0* (not at the clip's first key frame); rigid rest keys are
   inserted at the clip start. **match**.
4. *Duplicate tracks for one node index* — last applicable track per channel wins (13.1).
   **match**.
5. *Frames of non-1/2/3 key types* — in armature clips they still produce sampled keyframes; in
   rigid clips they count toward the clip start but key nothing. **match**.
6. *Unsorted key lists* (single-track case) — sampling scans pairs in list order. **match**.
7. *No quaternion hemisphere fix in rigid clips* (armature clips have one). **match**.
8. *State-index map shared across blocks*; GLOBAL mode creates empty actions when
   animations are requested. **match**.
9. *Material cache keyed by name only* — the same named material with a different texture
   record reuses the first. **match**.
10. *Materials created for empty vertex groups / unused bucky descriptors* exist with zero
    users. **match** (they vanish on save/reload).
11. *Texture lookup checks the working directory first* for relative names, and searches only
    the configured extension list (original extension not prioritised); `textures` folder is
    lower-case; the Blender texture-directory preference string is used unresolved. **match**
    (except the working-directory check: **decide**, recommended to keep for parity).
12. *`.material` file read with the platform default encoding*; values keep inline comments.
    **match** for values; **deviate OK** for encoding (e.g. UTF-8 with replacement) — only
    affects files that make the original crash.
13. *Optionals order fixed* (MATERIAL, TEXTURE, END). **match**.
14. *Next-block start* — after a block's EOF marker, not at `block_end`. **match**.
15. *End of file inside the node stream* — original may loop forever. **deviate OK** (raise).
16. *Short reads at physical EOF* silently produce zeros in the original. **deviate OK**
    (raise → recovery path / error).
17. *Next-node-marker search accepts candidates whose trial read raises* (5.5 step 3). **match**.
18. *Plane reconstruction updates only the first vertex group's index count*; a recovered node
    with several groups whose later groups have indices then reads past the index array and
    the original aborts the whole import (index error). **decide** (recommended: match the
    first-group update but treat out-of-range reads as "no more triangles" instead of aborting;
    note as parity deviation on those assets only).
19. *Index ranges exceeding the index array* in 9.2/10 abort the import in the original.
    **deviate OK** (skip), but report it.
20. *Out-of-range face normal/uv indices* abort the face-path import before degenerate
    filtering. **deviate OK**.
21. *Singular state matrix* aborts. **deviate OK** (e.g. fall back to node-matrix chain), report it.
22. *Rotate Root Frames off keeps file winding* (inward-facing faces). **match**.
23. *`place_at_cursor` on an animated root*: the location offset is overridden by the action on
    evaluation. **match**.
24. *Multi-select with a PAK active* imports every selected file as MSH (including the PAK).
    **decide** (recommended: skip non-`.msh` entries; document).
25. *`files` option passed but unused; `data_from_faces` ignored in LOCAL mode; render flags,
    block sphere/header (except skinned), plane indices, texture type/mip count, specular,
    specular power, ambient, diffuse alpha, clip type/max/end frames, block and clip "states"
    all unused.* **match** (they must not influence results).
26. *Scene frame range/fps untouched* after importing clips. **match** (toolkit may add an
    opt-in later).
27. *Blender 5.x* — the original declares no maximum version and uses only APIs present in 4.5
    and (as far as known) 5.x: layered actions and slots, `normals_split_custom_set`,
    `blend_method` (deprecated alias since 4.2; its continued existence on 5.x is unverified),
    material node trees (always present on 5.x). It has not been tested on 5.x. **decide**:
    guard version-dependent attribute sets (`blend_method`, `use_nodes`) and keep behaviour on
    4.5 identical.
28. *Keyframing honours user preferences* (e.g. Only Insert Needed, default interpolation before
    the LINEAR pass). **match** under factory settings; **decide** whether to bypass preferences
    by writing F-curves directly (would be more robust; must produce identical curves under
    factory settings).
29. *Bone names and object names may get `.001` suffixes*; vertex groups follow the actual bone
    names. **match**.
30. *Placeholder nodes skip END markers* between the placeholder and the next CHILD/SIBLING,
    which can change the inferred tree on damaged assets. **match**.
31. *The DXTBZ2 converter reuses an existing `.dds`* next to the source without checking age,
    and writes into the source folder (or the PAK cache). **match**.
32. *PAK cache folder name uses `io_scene_bz2xsi`* (shared with the sibling XSI add-on) even
    for MSH imports. **match** (shared cache by design in the PAK reader).
33. *`rigid()` drops scale and shear* from binds, rest-locals and pose bases; object (non-bone)
    transforms keep scale. **match**.

---

## 20. Licence, attribution and third-party findings

* The repository is a fork of `https://github.com/frute94/io_scene_bz2msh`. The project's own
  provenance document states that the upstream history contains **no licence file or explicit
  licence grant**; the fork's manifest declares `SPDX:MIT` only historically and expressly does
  not treat it as a grant. Planned licence for the clean-room replacement: `GPL-3.0-or-later`.
* Attribution that the README asks to keep: original plugin by **frute94**; earlier local
  mesh/material import fixes credited to **ZerothDivision**; testing by **GrizzlyOne95**; this
  fork maintained by GrizzlyOne95. The clean-room README should keep these historical credits
  without claiming derived code.
* No source file carries a copyright header or SPDX tag. No third-party code is vendored. The
  BC4/BC5 decoder uses NumPy from Blender's bundled Python (no runtime `pip`).
* The render-flag constant table (Appendix A) is attributed in the original to a document named
  `renderflags.txt` (game/SDK documentation of unknown licence); these are factual format
  constants.
* DDS/DXGI header constants (Appendix B) are public Microsoft file-format facts.
* The PAK cache marker and folder names belong to the shared PAK reader (other spec).

---

## Appendix A. Render-flag constants (node record field 4)

Read but unused by the importer. Recorded for completeness (an exporter will need them). Suffix
notes in the original (`__e`, `__c`, `__2`, `__h`, `__g`) are node-name suffix conventions of the
BZ2 exporter that set these flags.

| Name | Value | Name | Value |
|---|---|---|---|
| DP_WAIT | 0x1 | RS_NOVTXCHECK | 0x2 |
| DP_DONOTCLIP | 0x4 | DP_DONOTUPDATEEXTENTS | 0x8 |
| DP_DONOTLIGHT (`__e`) | 0x10 | RS_DRAWTEXT | 0x20 |
| RS_NOALPHA | 0x40 | RS_RESERVED1 | 0x80 |
| RS_COLLIDABLE (`__c`) | 0x100 | RS_2SIDED (`__2`) | 0x200 |
| RS_HIDDEN (`__h`) | 0x400 | RS_NOFOG | 0x800 |
| RS_BLACKFOG | 0x1000 | RS_NOSORT | 0x2000 |
| RS_TEXMIRROR | 0x4000 | RS_TEXCLAMP | 0x8000 |
| RS_SRC_ZERO | 0x10000 | RS_SRC_ONE | 0x20000 |
| RS_SRC_SRCCOLOR | 0x30000 | RS_SRC_INVSRCCOLOR | 0x40000 |
| RS_SRC_SRCALPHA | 0x50000 | RS_SRC_INVSRCALPHA | 0x60000 |
| RS_SRC_DSTALPHA | 0x70000 | RS_SRC_INVDSTALPHA | 0x80000 |
| RS_SRC_DSTCOLOR | 0x90000 | RS_SRC_INVDSTCOLOR | 0xA0000 |
| RS_SRC_SRCALPHASAT | 0xB0000 | RS_DST_ZERO | 0x100000 |
| RS_DST_ONE (`__g`, reportedly ineffective in BZCC) | 0x200000 | RS_DST_SRCCOLOR | 0x300000 |
| RS_DST_INVSRCCOLOR | 0x400000 | RS_DST_SRCALPHA | 0x500000 |
| RS_DST_INVSRCALPHA | 0x600000 | RS_DST_DSTALPHA | 0x700000 |
| RS_DST_INVDSTALPHA | 0x800000 | RS_DST_DSTCOLOR | 0x900000 |
| RS_DST_INVDSTCOLOR | 0xA00000 | RS_DST_SRCALPHASAT | 0xB00000 |
| RS_RESERVED2 | 0x1000000 | RS_RESERVED3 | 0x2000000 |
| RS_RESERVED4 | 0x4000000 | RS_RESERVED5 | 0x8000000 |
| RS_TEX_DECAL | 0x10000000 | RS_TEX_MODULATE | 0x20000000 |
| RS_TEX_DECALALPHA | 0x30000000 | RS_TEX_MODULATEALPHA | 0x40000000 |
| RS_TEX_DECALMASK | 0x50000000 | RS_TEX_MODULATEMASK | 0x60000000 |
| RS_TEX_ADD | 0x80000000 | DP_MASK | 0x1D |
| RS_TEXBORDER | 0xC000 | RS_NOZWRITE | 0x80000000 (same value as RS_TEX_ADD) |
| RS_SRC_MASK | 0xF0000 | RS_DST_MASK | 0xF00000 |
| RS_TEX_MASK | 0xF0000000 | RS_BLEND_MASK | 0xF0FF0000 |
| RS_BLEND_DEF | 0x40650000 | RS_BLEND_GLOW | 0x40250000 |
| RS_SRC_NONE | 0x0 | RS_DST_NONE | 0x0 |
| RS_BLEND_STENCIL_INC | 0x40000000 | RS_BLEND_STENCIL_DEC | 0x40100000 |
| RS_BLEND_STENCIL_USE | 0x40010000 | RS_BLEND_NODRAW | 0x40210000 |

---

## Appendix B. DXTBZ2 to DDS conversion as invoked by the importer

This conversion lives in the MSH importer module of the original. It may duplicate the shared
DXTBZ2 specification; if the two disagree, reconcile against real files.

Input: path of an existing `.dxtbz2`. Output path: same path with the extension replaced by
`.dds`.

1. If the output already exists, return it without reading the input.
2. Read the source header (28 bytes): i32 signature, i32 DXT level, 4 × u8 (1×1 mip colour
   RGBA), i32 mip count, i32 base height, i32 base width; then one u32 "first mip size".
3. If height ≤ 0 or width ≤ 0: return "none" (no file written).
4. Alpha flag = (`first mip size` integer-divided by `height`) equals `height`.
5. Write: the 4 bytes `DDS `; a 124-byte DDS header with size 124, flags
   `0x1 | 0x2 | 0x4 | 0x1000` (= 0x1007), height, width, pitch 0, depth 0, mip count = source
   mip count, 11 reserved zero words, pixel format {size 32, flags 0x4 (FOURCC) plus 0x1 if
   alpha, FourCC `DX10`, other fields 0}, caps 0x1000, caps2..4 and reserved 0; then a 20-byte
   DX10 header with DXGI format 77 (BC3_UNORM) if alpha else 71 (BC1_UNORM), resource dimension
   3 (2-D texture), misc flag 0, array size 1, misc flags2 0; then every source byte after the
   32 bytes already read (the u32 size word is **not** copied).
6. Return the output path. Any exception during steps 2–5 returns "none" (a partially written
   `.dds` may remain).

---

## Appendix C. Glossary of record field names

Field names used in this document for records are descriptive and chosen for this spec, except
where they are JSON keys of the developer dump (16.1). The only identifiers that must be
reproduced verbatim are those marked as interface facts (operator ids, property identifiers,
labels, descriptions, custom-property keys `bcn_source`, `softimage_pic_source`,
`softimage_pic_png`, `softimage_pic_format`, the naming patterns `<block>|<clip>`,
`<armature object>|<clip>`, `<block>_skin`, `Solid_rrggbb`, `Default`, `skinned_root`,
`Armature` modifier name, `UVMap` default layer name, collection name = file base name, node
labels `<map>: <file>`, and the messages of section 15).
