# Clean-Room Specification: Battlezone II XSI Import/Export for Blender

Status: specification for an independent re-implementation. Written from the behaviour of the
`io_scene_bz2xsi` add-on (v1.0.11, runtime identical to v1.0.10) as observed in its source, its
documentation, its test suite and by running it in Blender 5.2.6 on synthetic files.

This document contains no source code from the original. Everything is described in prose, tables,
grammar notation and mathematics. Where an exact text (a label, a message, a file keyword, a
number) is an observable interface fact, it is reproduced exactly and marked as such.

Conventions used here:

* "MUST" = required for behavioural parity. "SHOULD" = strongly recommended. "DECISION" = a known
  quirk or bug of the original where the implementer (or orchestrator) must choose between exact
  parity and a fix. Each DECISION has a recommendation.
* "XSI frame" = a `Frame` template in the file. "Blender object" = a `bpy.types.Object`.
* Matrices in mathematical notation are written for Blender's column-vector convention
  (`v' = M · v`), unless stated otherwise.
* "intish" = a number token parsed as a floating-point number and then truncated toward zero to an
  integer (so `3`, `3.0` and `3.9` all give 3). "int" = a token that must be a plain integer literal
  (Python `int()` semantics: optional sign, decimal digits, underscores between digits allowed);
  `3.0` is an error where "int" is required. "float" = Python `float()` semantics (accepts
  `1`, `-1.5`, `1e-3`, `inf`, `nan`, underscores between digits).

---

## Table of contents

1. Scope and component map
2. Add-on metadata and registration
3. Operators, properties and UI layout (interface facts)
4. The XSI text format: lexical rules
5. The XSI text format: grammar of every template the parser handles
6. Parser tolerance, repair and error behaviour
7. In-memory document model
8. The XSI writer: exact output format
9. Importer: overall algorithm and order of operations
10. Importer: option-to-parser mapping
11. Importer: coordinate conversion and matrices
12. Importer: frames, objects, hierarchy and frame-flag emulation
13. Importer: meshes (faces, normals, UVs, vertex colours, material indices)
14. Importer: materials and node graphs
15. Importer: texture resolution, caching, PIC and DXTBZ2 handling
16. Importer: lights and cameras
17. Importer: skinning (armature, bones, envelopes)
18. Importer: animation (skeleton and object animation, Action APIs)
19. Exporter: object selection and hierarchy
20. Exporter: transforms, meshes, materials, vertex colours
21. Exporter: armatures, bones, envelopes, helper geometry
22. Exporter: animation sampling
23. PAK integration (how the XSI code uses the PAK reader)
24. Messages: UI reports, exceptions and console output
25. Blender version compatibility paths
26. Parity test plan (observable properties and named regression scenarios)
27. Known quirks and bugs: decisions for the implementer
28. Release-note / fix-log traceability
29. Licence, attribution and third-party findings
Appendix A. Golden example: writer output for a small skinned, animated file
Appendix B. DXTBZ2 to DDS conversion as performed by the importer
Appendix C. Default values and numeric constants (one table)

---

## 1. Scope and component map

### 1.1 In scope

| Component | Responsibility |
|---|---|
| Registration module | Add-on metadata, three operators, file-menu entries, PAK asset enum. |
| XSI document library (pure Python, no Blender dependency) | Tokeniser, parser, in-memory model, writer. Usable outside Blender (the original's corpus test runs it with plain Python). |
| Importer | Converts a parsed document into Blender data. |
| Exporter | Converts Blender scene data into a document and writes it. |
| Texture handling inside the importer | Texture file search, caching, PIC decode hand-off, DXTBZ2 to DDS conversion. |

The pure-Python library MUST remain importable without `bpy`, because a corpus checker parses whole
folders of XSI files with a plain Python interpreter (see section 26).

### 1.2 Covered by another specification (referenced here only by contract)

* **PAK reader** (archive table parsing, path listing, entry resolution, extraction, cache folder and
  completion marker). Section 23 states exactly what the XSI code calls and expects.
* **PIC decoder** (Softimage `.pic` images). Section 15.5 states the call contract.
* **dxtbz2 to dds converter**. The original implements this conversion inside the importer module;
  for safety Appendix B describes precisely what the importer does, so the two specifications can be
  reconciled.

### 1.3 Out of scope

* `tools/` (Bz2ToBz1Mission C# tool, Bz2ToBz1Models Python helpers and notes, `build_extension.py`,
  `extension_manifest.py`). These are not part of the runtime add-on.
* `.github/workflows/release.yml` (release automation), `io_scene_bz2xsi.sln`, `branding/`,
  `blender_manifest.toml.in` (an Extensions manifest template intentionally lacking a licence).

### 1.4 Runtime file set of the original (informational)

The original's runtime consisted of six Python files: the registration module, the XSI library, the
PAK reader, the PIC decoder, the importer and the exporter. The clean-room implementation may lay
files out however it likes.

---

## 2. Add-on metadata and registration

### 2.1 Metadata (interface facts of the original)

| Field | Value |
|---|---|
| Display name | `BZ2 XSI format` |
| Version | 1.0.11 |
| Minimum Blender | 4.1.0 |
| Location string | `File > Import-Export` |
| Description | `Battlezone II XSI Importer/Exporter` |
| Category | `Import-Export` |
| Author field | an e-mail address of the upstream author (see section 29; do not copy into the clean-room build) |

Because the clean-room code is being folded into a larger toolkit add-on, the toolkit's own metadata
will normally replace this. The operator identifiers below SHOULD be kept so that presets, scripts
and tests keep working (DECISION D-01 in section 27).

### 2.2 Registration

* Three operator classes are registered (import, PAK extract, export).
* Two functions are appended to Blender's top-bar File menus:
  * appended to the **File > Import** menu (`TOPBAR_MT_file_import`): two entries, in this order:
    1. the import operator with menu text `BZ2 XSI / PAK (.xsi, .pak)`
    2. the extract operator with menu text `BZ2 PAK Extract (.pak)`
  * appended to the **File > Export** menu (`TOPBAR_MT_file_export`): one entry, the export operator
    with menu text `BZ2 XSI (.xsi)`.
* Unregistration removes the menu functions first, then unregisters the classes.
* Module reloading on add-on re-enable is supported by re-importing submodules (cosmetic; not
  observable to users).
* The importer and exporter modules are imported lazily inside the operators' execute methods.

---

## 3. Operators, properties and UI layout (interface facts)

### 3.1 Import operator

| Fact | Value |
|---|---|
| `bl_idname` | `import_scene.io_scene_bz2xsi` |
| `bl_label` | `Import XSI` |
| Tooltip / description | `Import BZ2 XSI file` |
| `bl_options` | `UNDO`, `PRESET` |
| Base helper | Blender's standard import file-browser helper (provides `filepath`) |
| `filename_ext` | `.xsi` |
| `filter_glob` | `*.xsi;*.pak` (hidden property) |
| Extra hidden-ish property | `directory`: string, subtype `DIR_PATH` (file-browser plumbing; ignored by execute) |

Properties (identifier, type, label, description, default):

| Identifier | Type | Label | Description (exact) | Default |
|---|---|---|---|---|
| `pak_xsi_path` | enum (dynamic items, see 3.1.2) | `Archive Asset` | `XSI asset inside the selected PAK archive` | first dynamic item |
| `pak_cache_dir` | string, subtype `DIR_PATH` | `PAK Cache` | `Optional directory used to cache extracted PAK contents` | empty |
| `emulate_flags` | bool | `Emulate Flags` | `Emulate __2, __h, __c, __e XSI frame flags` | True |
| `import_animations` | bool | `Animations` | `Import animations` | True |
| `import_envelopes` | bool | `Bone Envelopes` | `Import bone envelopes` | True |
| `import_lights` | bool | `Lights` | `Import softimage scene lights` | False |
| `import_cameras` | bool | `Cameras` | `Import softimage scene cameras` | False |
| `import_mesh` | bool | `Mesh` | `Import mesh` | True |
| `import_mesh_normals` | bool | `Normals` | `Import mesh normals` | True |
| `import_mesh_materials` | bool | `Materials` | `Import mesh face materials` | True |
| `import_mesh_uvmap` | bool | `UV Maps` | `Import mesh UV texture coordinates` | True |
| `import_mesh_vertcolor` | bool | `Vertex Colors` | `Import mesh vertex colors` | True |
| `find_textures` | bool | `Recursive Image Search` | `Search subdirectories for any associated images (Slow for big directories)` | False |
| `find_textures_ext` | string | `Formats` | `Additional file extensions to check for (May be very slow when combined with Recursive Image Search)` | `.pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2` |
| `convert_pic_textures` | bool | `Convert PIC to PNG` | `Decode Softimage PIC textures and save PNG copies next to the source images` | True |
| `auto_convert_dxtbz2` | bool | `Auto-convert .dxtbz2` | `Automatically strip headers from .dxtbz2 files to create .dds files` | True |
| `add_material_overrides` | bool | `Material Custom Properties` | `Adds material values to custom properties, which are used as overrides in the XSI exporter` | True |
| `place_at_cursor` | bool | `Place at Cursor` | `Imported objects are placed at cursor if enabled, otherwise at world center` | False |
| `rotate_for_yz` | bool | `Rotate Root Frames` | `Rotate root frames so they match blender's world orientation` | True |
| `quat_anims_to_euler` | bool | `Quaternions to Euler` | `For cyclic animations to work (e.g. spinning nav beacon) quaternions would need to be exported to euler.` | False |
| `remove_negative_rotations` | bool | `Remove Negative Rotations` | `Converts negative animation rotation values to positive (e.g. -90 becomes 270)` | False |

No property has min/max limits.

#### 3.1.1 Import panel layout (draw order)

The operator draws its own layout (it does not use the automatic property list). Exact order:

1. **Only when the current `filepath` ends with `.pak` (case-insensitive):**
   a box containing: a label `PAK Asset Selection` with icon `PACKAGE`; then `pak_xsi_path`; then
   `pak_cache_dir`. After the box, a separator.
2. Box "object": `emulate_flags` (no icon); `import_lights` (icon `LIGHT_DATA`);
   `import_cameras` (icon `CAMERA_DATA`); `import_mesh` (icon `MESH_DATA`).
3. Box "mesh", each property in its own column so it can be greyed out:
   * `import_mesh_normals` (icon `NORMALS_VERTEX`), enabled only if `import_mesh`;
   * `import_mesh_materials` (icon `MATERIAL_DATA`), enabled only if `import_mesh`;
   * `import_mesh_uvmap` (icon `GROUP_UVS`), enabled only if `import_mesh`;
   * `import_mesh_vertcolor` (icon `GROUP_VCOL`), enabled only if `import_mesh`;
   * `import_animations` (icon `ANIM_DATA`), always enabled;
   * `import_envelopes` (icon `GROUP_VERTEX`), enabled only if `import_mesh`;
   * if `import_envelopes` and `import_animations` are both on: a label
     `Skinned bone animations may require validation.` with icon `ERROR` (shown with defaults).
4. Box "texture" (each in its own column, all enabled only if `import_mesh_materials` AND
   `import_mesh`): `find_textures` (icon `TEXTURE_DATA`); `find_textures_ext`;
   `convert_pic_textures`; `auto_convert_dxtbz2`. Then a separator (outside the box).
5. Box "animation" (enabled only if `import_animations`): `quat_anims_to_euler`;
   `remove_negative_rotations`. Then a separator.
6. Column: `add_material_overrides` (icon `MATERIAL_DATA`), enabled only if
   `import_mesh_materials` AND `import_mesh`.
7. `place_at_cursor` (icon `PIVOT_CURSOR`).
8. `rotate_for_yz` (icon `ORIENTATION_GLOBAL`).

#### 3.1.2 Dynamic PAK asset enum

The item callback for `pak_xsi_path`:

* If the operator's `filepath` is empty, does not end with `.pak` (case-insensitive), or does not
  exist on disk: return the single item (identifier empty string, label `Select a .pak file`,
  description empty), and clear the cache.
* Otherwise compute a cache key = (file path, file modification time). If it differs from the cached
  key: read the archive with the PAK reader and list archive paths whose names end with `.xsi`
  (case-insensitive), in archive table order (no sorting). Items are (path, path, "") for each.
  If none: single item ("", `No .xsi assets in archive`, ""). If reading raises any exception:
  single item ("", `PAK read failed: <exception text>`, "").
* Store the items in a module-level cache that keeps the Python strings alive (Blender requires the
  item strings to outlive the callback) and return them.

Archive paths use backslash separators and are relative (example from the test suite:
`objects\ISDF\people\rifle\cockpit\iwrifl_cockpit_run.xsi`).

#### 3.1.3 Execute

1. Build the keyword set from all operator properties except `filter_glob`, `directory`,
   `pak_xsi_path` and `pak_cache_dir` (so `filepath` and all options are passed).
2. If `filepath` ends with `.pak` (case-insensitive):
   * If `pak_xsi_path` is empty: report ERROR `Select an XSI asset inside the PAK archive` and
     return CANCELLED.
   * Cache directory = `pak_cache_dir` with surrounding whitespace stripped; empty means "use the
     PAK reader's default cache directory". The value is used as typed (no Blender `//` relative-path
     expansion).
   * Ask the PAK reader to ensure the whole archive is extracted to that cache directory (section 23)
     and obtain the extraction root.
   * Ask the PAK reader to extract the selected entry into the same root without overwriting
     (normally already present) and get its absolute output path.
   * Override keywords: `filepath` = that extracted path; `find_textures` = True (forced recursive
     search); add `texture_search_root` = extraction root.
3. Run the importer with the keywords and return its result (always FINISHED unless an exception
   propagates).

### 3.2 PAK extract operator

| Fact | Value |
|---|---|
| `bl_idname` | `import_scene.io_scene_bz2pak_extract` |
| `bl_label` | `Extract PAK` |
| Tooltip | `Extract Battlezone II PAK archive` |
| `bl_options` | `PRESET` |
| Base helper | import file-browser helper |
| `filename_ext` | `.pak` |
| `filter_glob` | `*.pak` (hidden) |

| Identifier | Type | Label | Description | Default |
|---|---|---|---|---|
| `output_dir` | string, subtype `DIR_PATH` | `Output Directory` | `Directory to extract the archive contents into` | empty |

Layout: only `output_dir`.

Execute: output directory = stripped `output_dir`; if empty, use `<folder of the .pak>/<pak file
name without extension>`. Read the archive, extract every entry with overwrite enabled, then report
INFO `Extracted <N> files to <output directory>` where N is the number of entries in the archive
table, and return FINISHED. Exceptions propagate.

### 3.3 Export operator

| Fact | Value |
|---|---|
| `bl_idname` | `export_scene.io_scene_bz2xsi` |
| `bl_label` | `Export XSI` |
| Tooltip | `Export BZ2 XSI file` |
| `bl_options` | `UNDO`, `PRESET` |
| Base helper | Blender's standard export file-browser helper (adds the extension automatically, offers overwrite check) |
| `filename_ext` | `.xsi` |
| `filter_glob` | `*.xsi` (hidden) |
| `directory` | string, subtype `DIR_PATH` (ignored) |

| Identifier | Type | Label | Description | Default |
|---|---|---|---|---|
| `export_mode` | enum | `Export Mode` | `Which objects are to be exported` | `ACTIVE_COLLECTION` |
| `export_mesh` | bool | `Mesh` | `Export mesh data` | True |
| `export_mesh_uvmap` | bool | `UV Map` | `Export mesh uv map coordinates` | True |
| `export_mesh_materials` | bool | `Materials` | `Export mesh materials` | True |
| `export_mesh_vertcolor` | bool | `Vertex Colors` | `Export mesh vertex colors` | True |
| `export_envelopes` | bool | `Bone Envelopes` | `Export envelopes for bones` | True |
| `export_animations` | bool | `Animations` | `Export rotation & translation animations` | True |
| `zero_root_transforms` | bool | `Reset Root Transforms` | `If enabled, root-level objects have default transform matrices` | True |
| `generate_empty_mesh` | bool | `Generate Empty Mesh` | `Create a pointer-like mesh for empty objects to visualize their direction (e.g. for hardpoints)` | False |
| `generate_bone_mesh` | bool | `Generate Bone Mesh` | `Create meshes for bones to visualize bones for debugging purposes` | False |

`export_mode` items (identifier, name, description, icon, number):

| Identifier | Name | Description | Icon | Number |
|---|---|---|---|---|
| `ACTIVE_COLLECTION` | `Active Collection` | `Export objects in active collection` | `OUTLINER_COLLECTION` | 1 |
| `SELECTED_OBJECTS` | `Only Selected Objects` | `Export selected objects, including child objects` | `OUTLINER` | 2 |

#### 3.3.1 Export panel layout

1. Box: `export_mode` drawn expanded (two toggle buttons). If mode is `ACTIVE_COLLECTION`, a label
   `<active collection name> (<n> objects)` where n is the number of objects directly in the view
   layer's active collection (all of them, not only roots). Separator after the box.
2. Box "mesh": `export_mesh` (icon `MESH_DATA`); columns enabled only if `export_mesh`:
   `export_mesh_uvmap` (icon `GROUP_UVS`), `export_mesh_materials` (icon `MATERIAL_DATA`),
   `export_mesh_vertcolor` (icon `GROUP_VCOL`); separator; `generate_empty_mesh` (icon `EMPTY_DATA`,
   always enabled).
3. Box "animation": `export_animations` (icon `ANIM_DATA`); column `export_envelopes` (icon
   `GROUP_VERTEX`, enabled only if `export_mesh`); separator; `generate_bone_mesh` (icon
   `GROUP_BONE`).
4. Separator; `zero_root_transforms` (icon `ORIENTATION_GLOBAL`); separator.

#### 3.3.2 Execute

Pass all properties except `filter_glob` and `directory` (including `filepath`) to the exporter,
which builds the document, writes it to `filepath`, and returns FINISHED. No UI report on success.

---

## 4. The XSI text format: lexical rules

The dialect is the text form of Softimage XSI 1.0/3.0 "dotXSI" as written by the Battlezone II
toolchain, which is itself derived from the DirectX `.x` text format. The parser is deliberately
loose. Exact lexical behaviour matters for which malformed files are accepted, so it is described in
full.

### 4.1 File access

* The file is opened in text mode with the platform default encoding and universal newline handling
  (so `\r\n` and lone `\r` are seen as `\n` before the tokeniser runs).
* Characters are consumed one at a time.

### 4.2 Position tracking (for messages)

* Line starts at 1, column starts at 1.
* For every character consumed outside a quoted string: a carriage return is ignored (no position
  change); a line feed increments the line and resets the column to 1; any other character
  increments the column by 1.
* Inside a quoted string: line feeds are dropped entirely (neither appended to the string nor counted
  as a new line); carriage returns are ignored; any other character (including the closing quote)
  increments the column.
* The opening quote character is processed as a normal (non-quoted) character for column counting.
* A position string is `<log name>:<line>:<column>:<text>` with no spaces around the colons. The log
  name is the file path exactly as passed to the reader.

### 4.3 Two scanning modes

The parser alternates between two scanners that both read from the same character stream.

#### 4.3.1 Header scan ("next child block or end of container")

Used at the top level and inside every container template, whenever the parser is looking for the
next child block.

* Words are separated by space, tab, line feed, `{` and `}`.
* While no word has started, `,` and `;` are ignored (this is what swallows trailing `;;` and `,`
  separators left after data). Once a word has started, `,` and `;` are ordinary word characters.
* Quotes have no special meaning in this mode.
* On `{`: the first word collected becomes the **block type**; all further words collected become
  the **parameters** (for example `Frame frm-root {` gives type `Frame`, parameters `[frm-root]`).
  A child block begins.
* On `}`: the current container ends. Any words collected are discarded.
* On end of file: the current container ends silently (no error). Truncated files therefore end
  quietly if the truncation falls between blocks.
* **Budget:** a single header scan may consume at most 128 characters, counted from the first
  character read by this scan up to and including the terminating brace, including whitespace and
  ignored separators. Exceeding it raises a parse error `Single Data Word Exceeded 128` with the
  current position. (Example observed: 130 spaces before a closing brace fails at column 129.)
* If `{` is reached with no word collected, the block type is "nothing", and the subsequent template
  matching fails with an unhandled type error (crash). See DECISION D-12.

#### 4.3.2 Data-word scan ("next value token")

Used to read numbers, strings and the words inside skipped blocks.

* Delimiters: space, tab, line feed, `,` and `;`. Leading delimiters are skipped; a word ends at the
  first delimiter after at least one non-delimiter character.
* Carriage returns are ignored.
* `{` and `}` are ordinary characters in this mode (so `{frm-A}` is one word).
* A single quote `'` or double quote `"` starts a quoted section at any point, even in the middle of
  a word. Inside a quoted section every character except line feed and carriage return is appended,
  until the same quote character appears; that closing quote ends the token immediately (the token
  can therefore be the empty string). Line feeds inside quotes are dropped.
* At end of file the scan reports "no token" (any partially collected characters are lost).
* **Budget:** at most 128 characters per token read, counted the same way as above (leading
  delimiters and quoted content included). Exceeding it raises `Single Data Word Exceeded 128`.

#### 4.3.3 Typed reads

* Reading a typed value takes one data word and converts it (float, int or intish). If no token is
  available (end of file) the error is `Unexpected EOF`. If conversion fails the error is
  `Expected <type name>, got '<word>'` where the type name is `float`, `int`, `str` or the name of
  the intish converter (the original prints `int_float`; DECISION D-20 on message parity).
* A string read returns the token as is.

### 4.4 Skipping a block

To skip the remainder of a block whose opening `{` has already been consumed: read data words,
counting depth starting at 1; a token that is exactly `{` adds one, exactly `}` subtracts one; stop
when depth reaches zero. End of file stops silently. Because this uses the data-word scanner, braces
only count when separated from neighbouring characters by whitespace, `,` or `;`. A token such as
`}}` or `foo}` is NOT recognised as a closing brace (observed effect: in
`Weird { 1; }}` followed by another frame, the following frame is swallowed). Leaf templates are
always closed with a skip, which is why trailing unread data inside leaf blocks is tolerated.

### 4.5 Comments

There is no comment syntax. A line such as `// hello` before a template becomes the block type
`//` with the following words as parameters, and that whole block is skipped as unknown (observed:
a file starting with `// hello\nFrame frm-a {...}` imports no frames).

### 4.6 Name cleaning

Applied to frame names, light/camera names, animation names, the frame reference inside an
Animation and the two names inside an Envelope:

1. If the name starts with `{` and ends with `}`, remove both braces.
2. If it then starts with `frm-` (case-insensitive), return the remainder (which may be empty).
3. Else if it starts with `anim-` (case-insensitive), return the remainder.
4. Else, if it is empty, return `unnamed`; otherwise return it unchanged.

Quotes are not stripped by cleaning (a frame header `Frame "frm-a" {` produces the frame name
`"frm-a"` including the quote characters, because header scan does not treat quotes specially).

---

## 5. The XSI text format: grammar of every template the parser handles

### 5.1 Template-type matching

Every container compares a child block's type against a list of **name patterns**. All matching is
case-insensitive and is a **prefix** test: the pattern only has to match the beginning of the block
type. Brackets below mean "optional". The order in which a container tests patterns is significant
and is given per container.

| Pattern id | Accepted forms (as a prefix, any case) |
|---|---|
| P-FRAME | `[SI_]Frame` |
| P-TRANSFORM | `[SI_][Frame][Transform]Matrix` (i.e. `Matrix`, `TransformMatrix`, `FrameMatrix`, `FrameTransformMatrix`, each optionally with `SI_`) |
| P-POSE | `[SI_][Frame]Base[Pose]Matrix` (i.e. `BaseMatrix`, `BasePoseMatrix`, `FrameBaseMatrix`, `FrameBasePoseMatrix`, each optionally with `SI_`) |
| P-MESH | `[SI_]Mesh` |
| P-MATLIST | `[SI_][Mesh]MaterialList` |
| P-MATERIAL | `[SI_][Mesh]Material` |
| P-TEXTURE | `[SI_]Texture` (this covers `Texture2D`, `TextureFilename`, `SI_Texture2D`) |
| P-NORMALS | `[SI_][Mesh]Normals` |
| P-VCOLORS | `[SI_][Mesh]VertexColors` |
| P-UV | `[SI_][Mesh]TextureCoords` |
| P-ANIMSET | `[SI_]AnimationSet` |
| P-ANIM | `[SI_]Animation` (note: as a prefix test this also accepts `AnimationKey`, `AnimationSet`) |
| P-ANIMKEY | `[SI_]AnimationKey` |
| P-ENVLIST | `[SI_]EnvelopeList` |
| P-ENVELOPE | `[SI_]Envelope` (also accepts `EnvelopeList`) |
| P-LIGHT | `[SI_]Light` |
| P-CAMERA | `[SI_]Camera` |
| P-JUNK | `[SI_]` followed by one of: `Fog`, `Ambience`, `Angle`, `Coord` + at least one more character, `AnimationParam` + at least one more character |

**Skip set.** Each parse has a set of patterns to skip silently. By default (library use) it holds
only P-JUNK. The importer replaces it with P-JUNK plus option-dependent patterns (section 10). In
every container, the skip set is tested **first**; a match skips the block (section 4.4) with no
message.

**Unknown blocks** (no pattern matched) are skipped after printing a message (section 24.3).

Note on P-TRANSFORM vs P-POSE: `SI_FrameBasePoseMatrix` does not match P-TRANSFORM (the word
`Matrix` must follow the optional parts immediately), so the order transform-then-pose is safe.

Note: `SI_Transform` (the XSI 3.x scale/rotation/translation template) is NOT handled; it is an
unknown block, so a frame that only has `SI_Transform` ends up with no transform (DECISION D-09).

### 5.2 Document

```
document     := header  top-child*  (end of file or a stray '}')
header       := word word word        -- three data words
```

The three data words are joined with single spaces and must match, case-insensitively and allowing
any whitespace between/around them, the sequence `xsi`, `0101txt`, `0032`. Otherwise:
parse error `Invalid XSI Header '<joined words>'` (with position). Example accepted header line:
`xsi 0101txt 0032`. Because data words are delimited by `,`/`;` too, separators in the header line
are tolerated.

Top-level children, tested in this order:

1. skip set
2. P-LIGHT -> Light (5.12)
3. P-CAMERA -> Camera (5.13)
4. P-FRAME -> Frame (5.3), as a root frame
5. P-ANIMSET -> AnimationSet (5.9)
6. P-ENVLIST -> EnvelopeList (5.11)
7. otherwise unknown: message `Unknown Block '<type>' In XSI`, skip.

`SI_CoordinateSystem` blocks (written by the writer) match P-JUNK and are silently ignored.

### 5.3 Frame

```
Frame <name-param>? {  frame-child*  }
```

* Name = cleaned first parameter, or `unnamed` if there are no parameters.
* **Duplicate names:** while the name already exists in the document's name table, print
  `Duplicate Frame '<name>' Renamed` (with position) and append one underscore. Up to 9999
  attempts; then parse error `Failed To Generate Unique Frame Name` (no position). Example: three
  frames named `a` become `a`, `a_`, `a__`, printing the message once for the second and twice for
  the third.
* The frame is added to the name table and to its parent's child list (root frames have no
  parent).

Frame children, tested in this order:

1. skip set
2. P-TRANSFORM -> 4x4 matrix (5.4) stored as the frame's **transform**
3. P-POSE -> 4x4 matrix stored as the frame's **pose** (bind / base pose)
4. P-MESH -> Mesh (5.5) stored as the frame's mesh (the mesh header's own name parameter is
   ignored; the stored mesh has no name)
5. P-FRAME -> nested Frame
6. P-ANIMSET -> AnimationSet, processed exactly as at top level (tolerates files whose frame braces
   are not closed, where the animation set appears inside the last frame)
7. P-ENVLIST -> EnvelopeList, likewise
8. otherwise: message `Unknown Block '<type>' In Frame '<frame name>'`, skip.

If a frame contains more than one transform or mesh block, the last one wins.

### 5.4 Matrix (FrameTransformMatrix, SI_FrameBasePoseMatrix)

```
16 floats, read as four rows of four:  right(4) up(4) front(4) position(4)
then skip to the end of the block.
```

Rows are stored in this order. In Battlezone files the fourth component of the first three rows is
0 and the position row ends in 1. The matrix is in row-vector convention (DirectX style: a point is
a row vector multiplied on the left), see section 11.

### 5.5 Mesh

```
Mesh <ignored-name>? {
   intish  vertexCount
   vertexCount × ( float x, float y, float z )
   intish  faceCount
   faceCount × ( int n, n × int vertexIndex )
   mesh-child*
}
```

Mesh children, tested in this order:

1. skip set
2. P-MATLIST -> MeshMaterialList (5.6)
3. P-NORMALS -> indexed vector block with 3 floats per vector -> normal vectors and normal faces
4. P-UV -> indexed vector block with 2 floats per vector -> UV vectors and UV faces
5. P-VCOLORS -> indexed vector block with 4 floats per vector (R, G, B, A) -> colours and colour
   faces
6. otherwise: message `Unknown Block '<type>' In Mesh`, skip.

**Indexed vector block** (normals, UVs, vertex colours):

```
intish  vectorCount
vectorCount × ( k floats )
intish  faceCount
faceCount × ( int faceIndex (read and discarded), int n, n × int vectorIndex )
then skip to the end of the block
```

Note: the DirectX non-indexed forms (`MeshTextureCoords` with only a coordinate list,
`MeshNormals` with faces lacking an index) are NOT supported; they produce a parse error.

### 5.6 MeshMaterialList

```
intish materialCount
intish faceIndexCount
faceIndexCount × int materialIndex
material-child*
```

Children: skip set; P-MATERIAL -> Material (5.7); otherwise message
`Unknown Block '<type>' In Mesh Material List`, skip.

After the children:

* If fewer materials were read than `materialCount`, for each missing one print
  `Missing Material <i> in Mesh Material List` (with position; i = 0-based index of the material
  being added) and append a default material (Appendix C).
* For each material index read, append the material at that index to the mesh's per-face material
  list (one entry per face). An index outside the material list raises an uncaught index error that
  aborts the whole import (DECISION D-10).
* Extra materials beyond `materialCount` are kept.

### 5.7 Material (SI_Material and variants)

```
float×4 diffuse RGBA ("face colour")
float   hardness (specular power)
float×3 specular RGB
float×3 emissive RGB
intish  shading type
float×3 ambient RGB
material-child*
```

Children: skip set; P-TEXTURE -> read one data word as the texture file name, then skip the rest of
the texture block (only the file name is used; mapping parameters in `SI_Texture2D` are ignored);
otherwise print `Unknown Block In Material '<type>'` (note: no position prefix) and skip.

If any parse error occurs while reading a material (its values or its children), print
`Invalid material (index <i>) in mesh None, using default.` (i = number of materials already read
in this list; the mesh name is always shown as `None` because meshes are unnamed during parsing),
append a default material and continue in header-scan mode from wherever reading stopped
(best-effort recovery; DECISION D-11).

### 5.8 Texture blocks

Texture templates (`SI_Texture2D`, `TextureFilename`) are only recognised inside a Material and
contribute only their first data word (the file name, normally quoted), see 5.7.

### 5.9 AnimationSet and Animation

```
AnimationSet <ignored>? { animset-child* }
```

AnimationSet children: skip set; P-ANIM -> Animation; otherwise
`Unknown Block '<type>' In Animation Set`, skip. (Because P-ANIM is a prefix test, a bare
`SI_AnimationKey` placed directly in an AnimationSet is treated as an Animation.)

```
Animation <name-param>? {
   word frameReference          -- e.g. {frm-A}; cleaned (braces and frm- removed)
   anim-child*
}
```

* Animation name = cleaned first parameter or `unnamed` (used only in messages).
* If the cleaned frame reference is not in the name table: print
  `Invalid Frame '<frame>' Referenced By Animation '<animation name>'` (with position) and skip the
  rest of the Animation.
* Otherwise children: skip set; P-ANIMKEY -> AnimationKey; otherwise
  `Unknown Block '<type>' In Animation '<animation name>'`, skip.

Several Animation blocks may target the same frame; their key blocks are appended in file order.
Frames must be defined before the AnimationSet that references them (references are resolved
immediately).

### 5.10 AnimationKey (SI_AnimationKey)

```
intish keyType            -- 0 quaternion, 1 scale, 2 translation, 3 euler
intish keyCount
keyCount × ( intish frameNumber, int valueCount, valueCount × float )
then skip to the end of the block
```

| keyType | Meaning | Values per key |
|---|---|---|
| 0 | rotation quaternion in W, X, Y, Z order | 4 |
| 1 | scale X, Y, Z | 3 |
| 2 | translation X, Y, Z | 3 |
| 3 | rotation Euler X, Y, Z in radians | 3 |

* A keyType outside 0..3: print `<position>:Invalid Animation Key Type <n>`, discard the block.
* A key whose `valueCount` differs from the table: print `<position>:Incorrect Vector Size`,
  discard the whole key block (keys already read in that block are dropped too).
* Number-format errors are parse errors (not caught; abort the import).
* Frame numbers are integers (intish). Keys are stored in file order (they are sorted later where
  needed).

### 5.11 EnvelopeList and Envelope

```
SI_EnvelopeList {
   intish envelopeCount
   envelope-child*
}
```

Children: skip set; P-ENVELOPE -> Envelope (count decremented after each, valid or not);
otherwise `Unknown Block '<type>' In Envelope List`, skip. After the children, if the remaining
count is not zero, print `Envelope Count Mismatch In Envelope List` (no position).

```
SI_Envelope {
   word meshFrameName     -- usually quoted, e.g. "frm-skin"; cleaned
   word boneFrameName     -- cleaned
   intish weightCount
   weightCount × ( int vertexIndex, float weightPercent )
   then skip to the end of the block
}
```

* If the mesh frame is unknown: print `Invalid Frame '<mesh>' Used By Envelope For Bone '<bone>'`;
  if the bone frame is unknown: print `Invalid Bone '<bone>' Used By Envelope For Frame '<mesh>'`
  (both with position; both printed if both unknown). In either case skip the block.
* Otherwise mark the bone frame as a **bone**, and append an envelope (bone frame reference, list of
  (vertex index, weight)) to the mesh frame's envelope list in file order.
* Weights are percentages (100 = full influence).

Because envelopes resolve names immediately, they must follow the frames they reference. The parser
correctly continues with any blocks after an EnvelopeList (an earlier version swallowed the
following block; the fixed behaviour is required, see 26.2 test `env_then_anim`).

### 5.12 Light (SI_Light), top level only

```
SI_Light <name-param>? {
   intish lightType      -- 0 point, 1 directional, 2 spot, 3 Softimage infinite
   if lightType == 0:  float×3 colour RGB, float×3 position XYZ
   then skip to the end of the block
}
```

Only point lights (type 0) are kept; other types are parsed for the type only and discarded. Name =
cleaned first parameter or `unnamed`. A light block inside a Frame is an unknown block there.

### 5.13 Camera (SI_Camera), top level only

```
SI_Camera <name-param>? {
   float×3 position, float×3 look-at target, float roll, float near, float far
   then skip to the end of the block
}
```

Name = cleaned first parameter or `unnamed`. The fields are read strictly in this order; if a file
stores a field of view between roll and the clip planes, it is read as "near" (DECISION D-13).

---

## 6. Parser tolerance, repair and error behaviour

Summary of what the parser tolerates or repairs (each is a parity requirement):

1. Unknown templates anywhere are skipped (with a console message), except P-JUNK and option-skipped
   templates, which are skipped silently.
2. `;` and `,` separators may be doubled, omitted between a value and a following block, or left
   dangling before `}`; all are absorbed.
3. Data in leaf blocks beyond what is read is ignored (skip to the matching brace).
4. AnimationSet / EnvelopeList blocks nested inside an unclosed Frame are processed as if global.
5. Duplicate frame names are renamed with trailing underscores.
6. Missing materials in a material list are padded with defaults; unreadable materials replaced by
   defaults.
7. Invalid animation key types or vector sizes drop that key block only.
8. Envelopes or animations that reference unknown frames are dropped.
9. Envelope count mismatch is only reported.
10. End of file between blocks ends the parse quietly (no "missing brace" error).
11. A missing frame name gives `unnamed`.

Hard errors (abort the parse; the importer lets them propagate as a Python exception, which Blender
shows as an error popup with traceback):

* invalid header; token budget exceeded; unexpected end of file while reading a value; a value that
  cannot be converted; unique-name generation exhausted; material index out of range (index error);
  a block with no type word before `{` (type error).

---

## 7. In-memory document model

The implementer chooses names; the content must be equivalent.

* **Document**: ordered list of root frames; name table (frame name -> frame, all frames, unique);
  ordered list of point lights; ordered list of cameras.
* **Frame**: name; bone flag (set when any envelope references it as bone); transform (4 rows of 4
  floats, or absent); pose (same, or absent); mesh (or absent); parent (absent for roots); ordered
  children; ordered list of key blocks; ordered list of envelopes.
* **Key block**: type (0..3); ordered list of (integer frame, value tuple).
* **Envelope**: bone (a frame); ordered list of (vertex index, weight percent).
* **Mesh**: optional name (none after parsing); vertices (list of xyz); faces (list of index lists);
  normal vectors + normal faces; UV vectors + UV faces; colours (RGBA) + colour faces; per-face
  material list (one material per face, may reference the same material object many times).
* **Material**: diffuse RGBA, hardness, specular RGB, emissive RGB, ambient RGB, shading type,
  texture (string or none). Construction rules: diffuse given with 3 components gets alpha 1.0
  appended; any other length than 3 or 4 is an error `Material Diffuse color must be RGB or RGBA.`;
  specular/emissive/ambient must have 3 components, else errors
  `Material Specular color must be RGB.`, `Material Emissive color must be RGB.`,
  `Material Ambient color must be RGB.` (type errors). Missing values take the defaults in
  Appendix C.
* **Material equality**: two materials are equal when texture, diffuse, hardness, specular, ambient,
  emissive and shading type are all equal. In the original, colour sequences are compared with
  sequence-type sensitivity (a list never equals a tuple even with equal numbers); this only affects
  de-duplication in the exporter (DECISION D-24).
* **Unique material list of a mesh**: walk the per-face material list in order; the first occurrence
  of each distinct (by equality) material gets the next index. Result: (per-face index list, unique
  materials in first-seen order). Used by both importer and writer.
* **Point light**: name; RGB colour (default white); transform = identity rotation with the light
  position as translation.
* **Camera**: name; roll; near; far; transform = translation to position; target = translation to
  look-at point.
* **Helpers needed**: depth-first pre-order traversal of all frames (frame, then its descendants,
  children in order); the subset with key blocks ("animated frames"); the subset with envelopes
  ("skinned frames"); total envelope count; per-frame key frame range (min and max frame over all
  its keys, or none); "chained name" (names from root to frame joined by a delimiter).

---

## 8. The XSI writer: exact output format

The writer produces deterministic text. Byte-for-byte parity with the original is achievable and
SHOULD be met; at minimum, output MUST be parse-equivalent.

### 8.1 General

* Each logical line is: N tab characters (N = nesting depth), the line content, then `\n`.
* The file is opened in text mode with the platform default encoding, so on Windows each `\n` is
  written as `\r\n` (DECISION D-27).
* Floats are formatted as fixed-point with exactly six decimals (C `%f` semantics: round to nearest,
  `-0.000000` possible for negative values that round to zero, no exponent). Integers are plain
  decimal.

### 8.2 Name sanitising

Every frame, mesh, animation and envelope name written passes through: empty name -> `unnamed`;
then every character that is not an ASCII letter, ASCII digit, `_` or `-` is replaced by `_`.
(Spaces, dots and non-ASCII letters all become underscores. Example: a Blender armature object named
`in.xsi` is written as frame `frm-in_xsi`.) Sanitising is applied only at write time; uniqueness is
not enforced (DECISION D-28).

### 8.3 Order of sections

1. Line `xsi 0101txt 0032`, then an empty line.
2. A coordinate-system block, exactly (depth 0 braces, values at depth 1, one per line):
   `SI_CoordinateSystem coord {`, then `1;`, `0;`, `1;`, `0;`, `2;`, `5;`, then `}`.
3. For each root frame in order: an empty line, then the frame (8.4) at depth 0.
4. If at least one frame (in depth-first order) has key blocks: an empty line, then
   `AnimationSet {` at depth 0, one Animation per animated frame in depth-first order at depth 1
   (8.8), then `}`.
5. If at least one frame has envelopes: an empty line, then `SI_EnvelopeList {` at depth 0, a line
   `<total envelope count>;` at depth 1, then for each skinned frame in depth-first order, each of
   its envelopes in order (8.9) at depth 1, then `}`.

The file ends with the final `}` line's newline (no extra blank line). If there are no frames at all,
the file is just the header and coordinate-system block.

### 8.4 Frame

```
Frame frm-<sanitised frame name> {
	[transform matrix block named FrameTransformMatrix]      -- only if the frame has a transform
	[pose matrix block named SI_FrameBasePoseMatrix]         -- only if the frame has a pose
	[Mesh block]                                              -- only if the frame has a mesh
	[child frames, in order]
}
```

### 8.5 Matrix block

```
<BlockName> {
	r0,r1,r2,r3,          (right row)
	u0,u1,u2,u3,          (up row)
	f0,f1,f2,f3,          (front row)
	p0,p1,p2,p3;;         (position row)
}
```

Each number `%f`, comma-separated with no spaces; the first three rows end with `,` and the last
with `;;`.

### 8.6 Mesh block

Header: `Mesh <sanitised name> {` where the name is the mesh's own name if set, else the frame name.

Body lines at depth+1, only if the mesh has at least one vertex (a mesh with no vertices produces
an empty `Mesh name {` / `}` pair):

1. Vertex list: line `<count>;`, then one line per vertex `x;y;z;` (each `%f`) followed by `,` for
   all but the last, and `;` for the last (so the last line ends `;;`).
2. Face list (only if there are faces): line `<count>;`, then one line per face `<n>;i0,i1,...;`
   followed by `,` (all but last) or `;` (last).
3. Material list (only if there is a per-face material list and faces):
   ```
   MeshMaterialList {
   	<unique material count>;
   	<face count>;
   	<idx>,          (one line per face except the last)
   	<idx>;          (last face)
   	[one SI_Material block per unique material, in first-seen order]
   }
   ```
4. Normals (only if there are normal vectors): `SI_MeshNormals {`, vector list with format
   `x;y;z;` as in (1), then — only if there are normal faces — an indexed face list (8.7), then `}`.
5. UVs (only if there are UV vectors): `SI_MeshTextureCoords {`, vector list with format `u;v;`,
   indexed face list if UV faces exist, `}`.
6. Vertex colours (only if there are both colours and colour faces): `SI_MeshVertexColors {`,
   vector list with format `r;g;b;a;`, indexed face list, `}`.

### 8.7 Indexed face list

Line `<count>;`, then for face k (0-based): `k;<n>;i0,i1,...;` followed by `,` for all but the last
face and `;` for the last.

### 8.8 Material block

```
SI_Material {
	dr;dg;db;da;;
	<hardness %f>;
	sr;sg;sb;;
	er;eg;eb;;          (emissive)
	<shading type as integer>;
	ar;ag;ab;;          (ambient)
	SI_Texture2D {      -- only if the texture is a non-empty string
		"<texture string verbatim>";
	}
}
```

### 8.9 Animation block

```
Animation anim-<sanitised frame name> {
	{frm-<sanitised frame name>}
	SI_AnimationKey {          (one per key block, in order)
		<key type>;
		<key count>;
		<frame>;<value count>;v0;v1;...;;,     (all keys but the last)
		<frame>;<value count>;v0;v1;...;;;     (last key)
	}
}
```

Frames written as integers (`%d`, truncating); values `%f`. A key block with zero keys writes only
`<type>;` and `0;`.

### 8.10 Envelope block

```
SI_Envelope {
	"frm-<sanitised mesh frame name>";
	"frm-<sanitised bone frame name>";
	<weight count>;
	<vertex index>;<weight %f>;,       (all but last)
	<vertex index>;<weight %f>;;       (last)
}
```

An envelope with zero weights writes only the `0;` count line.

Appendix A contains a complete golden example.

---

## 9. Importer: overall algorithm and order of operations

Input: the Blender context, the XSI file path and the options (all import operator properties, plus
the optional `texture_search_root` supplied only by the PAK path). The order below is observable
(object creation order affects names, selection and active object) and MUST be followed.

1. **Prepare texture search state** (section 15): extension list, search directories, a per-import
   texture cache (raw texture string -> Blender image).
2. **Parse** the file with the skip set from section 10.
3. **Deselect** every object in the scene.
4. If `import_lights`: create one light object per parsed point light (section 16), in file order.
   Each is a root object.
5. If `import_cameras`: for each camera, create the camera object and its look-at empty (section
   16). Both are root objects (camera first, then its target).
6. If `import_envelopes` and the document has at least one envelope: create an **armature object**
   whose object name and armature-data name are both the XSI file's base name including extension
   (e.g. `mcwing_fly.xsi`), linked to the view layer's active collection. It is not added to the
   "created objects" list.
7. **Walk the frames** (section 12) depth-first from each root frame in order, creating one Blender
   object per XSI frame. Root frames' objects are root objects.
8. If an armature was created:
   1. select it, make it the active object, switch to Edit Mode;
   2. build edit bones (section 17.2) by walking the frames depth-first from each root;
   3. switch back to Object Mode;
   4. for every skinned mesh object recorded during the walk (in walk order): parent it to the
      armature object, set its parent-inverse matrix to identity, and set its basis matrix to the
      bind world matrix of its frame (section 17.3);
   5. pose the skeleton (section 18.2), with animation only if `import_animations`.
9. If `import_animations` and the document has at least one animated frame:
   1. for each animated frame's object (in walk order): if the frame is a root frame and either
      `rotate_for_yz` or `place_at_cursor` is on, print `Root-level frame has animation: '<name>'`;
      create animation data on the object; create a new Action named `anim-<frame name>` and assign
      it; add the object-level F-Curves (section 18.3);
   2. compute the overall key range = (minimum first key frame, maximum last key frame) over all
      animated frames; if both exist set scene `frame_start` = min, `frame_end` = max and
      `frame_current` = min (plain property assignment, not a frame change call).
10. If an armature exists: parent every root object (lights, cameras, look-at empties, root frame
    objects) to the armature object, by setting the parent only (parent-inverse stays identity), and
    from now on treat the armature as the only root object.
11. For each root object: if `rotate_for_yz`, replace its basis matrix with
    `C · basis` (section 11.2); then if `place_at_cursor`, add the 3D cursor location to its
    location.
12. Select every object in the "created objects" list (lights, cameras, look-at empties, all frame
    objects; the armature was already selected in step 8).
13. If there is at least one root object, make the first one active (the armature if present,
    otherwise the first light, camera, or root frame object in creation order).
14. Return FINISHED.

All new objects are linked to the view layer's active layer collection. Blender's automatic
name de-duplication (`.001` suffixes) applies to object, mesh, material, action and armature names
when they collide with existing data; the importer does not otherwise rename.

---

## 10. Importer: option-to-parser mapping

The skip set passed to the parser always contains P-JUNK, plus:

| Condition | Patterns added to the skip set |
|---|---|
| `import_lights` off | P-LIGHT |
| `import_cameras` off | P-CAMERA |
| `import_animations` off | P-ANIMSET |
| `import_envelopes` off | P-ENVLIST |
| `import_mesh` on and `import_mesh_normals` off | P-NORMALS |
| `import_mesh` on and `import_mesh_materials` off | P-MATLIST |
| `import_mesh` on and `import_mesh_uvmap` off | P-UV |
| `import_mesh` on and `import_mesh_vertcolor` off | P-VCOLORS |
| `import_mesh` off | P-MESH, P-MATLIST, P-NORMALS, P-UV, P-VCOLORS and P-ENVLIST |

Consequences that MUST hold:

* With `import_mesh` off there are no envelopes, so no armature and no bone flags.
* With `import_envelopes` off, no frame is a bone; all frames import as plain objects.
* With `import_animations` off no key blocks exist; the skeleton is posed statically.
* Disabling materials means faces have no material list, so materials are not created (and the
  `use vertex colour` decision for materials never arises).
* Disabling vertex colours means the material builder sees no colours (no Attribute node).

Scale-key policy: the importer runs in an "ignore invalid animations" mode that is always on. Its
only observable effect is that scale keys (type 1) are imported as `scale` F-Curves instead of
raising an "unsupported" error.

---

## 11. Importer: coordinate conversion and matrices

### 11.1 XSI matrix to Blender matrix

An XSI matrix stored as rows `right = (r0,r1,r2,r3)`, `up = (u0..u3)`, `front = (f0..f3)`,
`position = (p0..p3)` is converted to a Blender 4x4 matrix `M` whose **columns** are those rows:

```
        | r0  u0  f0  p0 |
M  =    | r1  u1  f1  p1 |
        | r2  u2  f2  p2 |
        | r3  u3  f3  p3 |
```

(i.e. M is the transpose of the row-major XSI matrix). For Battlezone data the last row is
(0, 0, 0, 1). No axis change is applied here; frames keep XSI's Y-up local space.

### 11.2 Root orientation conversion

`C` is the rotation built from Euler angles (X = 90°, Y = 0°, Z = 180°) in XYZ order, as a 4x4
matrix. Numerically:

```
      | -1   0   0   0 |
C  =  |  0   0   1   0 |
      |  0   1   0   0 |
      |  0   0   0   1 |
```

It maps an XSI point (x, y, z) to Blender (−x, z, y). Example (regression test `yz_offset`): the
XSI point (1, 2, 3), whether stored as a vertex of a root mesh or as the translation of a root
frame, appears at Blender world (−1, 3, 2).

For bit-exact parity build C the same way (Euler to matrix) rather than typing integers: the
original matrix contains tiny residues such as 6.1e-17 and −0.0 entries.

C is pre-multiplied onto each root object's basis matrix: `basis_new = C · basis_old`. This converts
both the root's location and its rotation. When an armature exists, only the armature receives C.

### 11.3 Quaternion and Euler key conventions

XSI rotations are stored in row-vector form. For a rotation key with quaternion `q = (w, x, y, z)`
the equivalent Blender (column-vector) rotation is `Rot(q)ᵀ` (the transpose of the rotation matrix of
q), which for a unit quaternion equals the rotation of the conjugate `(w, −x, −y, −z)`. For an Euler
key `e = (ex, ey, ez)` (radians, XYZ order) the Blender rotation is `Rot_xyz(e)ᵀ`.

---

## 12. Importer: frames, objects, hierarchy and frame-flag emulation

### 12.1 Object per frame

For every XSI frame (depth-first, parent before children, children in file order), create exactly
one Blender object:

* Object name = the XSI frame name (after duplicate renaming). Bone frames get the same plain name
  (they are also represented as armature bones, see section 17; DECISION D-02).
* Object data = the imported mesh if `import_mesh` is on and the frame has a mesh (section 13);
  otherwise no data (an Empty).
* The parent is set first (the object of the parent frame), then `matrix_local` is set to the
  converted transform matrix (11.1). Parent-inverse remains identity, so `matrix_basis` equals the
  XSI local transform.
* Linked to the active collection; appended to the "created objects" list.
* If the object is an Empty: display type `ARROWS`, display size 0.1, "show name" on.
* Frame flags (12.2) may set the viewport display type to `WIRE`.
* If an armature exists and the frame has both an imported mesh and envelopes: create vertex
  groups (17.4), add an Armature modifier named `Armature` targeting the armature object, and
  record the (frame, object) pair as skinned.
* If the frame has any key blocks: record the (frame, object) pair as animated.

A frame without a transform matrix makes the original fail (DECISION D-09).

### 12.2 Frame-flag emulation (`emulate_flags`)

Battlezone II encodes per-frame flags in names. When `emulate_flags` is on, a flag string is derived
from the frame name; when off the flag string is empty.

Derivation:

1. Split the name on the substring `__` (two underscores). If there are at least two parts, the
   flag string starts as the **last** part, case-folded (lower-cased); otherwise it starts empty.
2. Take the part of the name before the first single `_`, case-folded:
   * `flame` -> append `IFe`
   * `hp` -> append `h`
   * `tractor` -> append `I`

Examples: `hp_cannon__h` -> `hh`; `flame_1` -> `IFe`; `body__2c` -> `2c`; `tractor_beam` -> `I`;
`Mesh__E` -> `e`. Upper-case `I` and `F` can only come from rule 2.

Effects:

| Flag | Effect |
|---|---|
| `h` (hardpoint) or `c` (collision), when `I` is absent | object viewport display type = `WIRE` |
| `I` | suppress the wireframe rule |
| `e` (emissive / unlit) | materials of this mesh are emissive, strength 1.0 |
| `g` (glow) | materials emissive, Emission Strength 7.0 |
| `2` (two-sided) | materials double-sided |
| `F` (flame) | materials ignore their texture (no texture nodes) |

Flags are evaluated per frame and passed to every material created for that frame's mesh.

---

## 13. Importer: meshes

Mesh name = frame name. Steps in order:

### 13.1 Faces

1. A face is **valid** if it has at least 3 indices and at least 3 distinct indices. Invalid
   (degenerate) faces are dropped. If any were dropped print
   `XSI Warning: Mesh '<name>' dropped <n> degenerate face(s) during import.`
2. Create the mesh from the full vertex list and the valid faces with Blender's standard
   "vertices, no explicit edges, faces" constructor (edges are derived). Polygon i corresponds to
   the i-th valid face; its loops follow the face's index order (no winding change).
3. Validate the mesh without clearing custom data, then update it.

The list of valid face positions (indices into the original face list) is retained; every
per-face attribute list (normal faces, UV faces, colour faces, material indices) is filtered through
it **only when that list has exactly as many entries as the original face list**; otherwise it is
used unfiltered (DECISION D-16).

### 13.2 Normals (`import_mesh_normals`, and only if the mesh has normal vectors)

1. Sanitise every normal vector: take its first three components as floats; if any is not finite
   (NaN or infinite) the whole set is considered unusable. (Fewer than three components is likewise
   unusable.)
2. **Rule A:** if the sanitised set is usable and the number of normal vectors equals the number of
   mesh vertices, set custom split normals **per vertex** from that list (vertex i gets normal i),
   ignoring the normal faces entirely (DECISION D-03).
3. **Rule B:** otherwise, if normal faces exist: build a per-loop list by walking the (possibly
   filtered) normal faces in order and, for each index, taking the sanitised normal at that index.
   If the resulting count equals the mesh's loop count, set custom split normals per loop. Any
   index error, non-finite value, or Blender error during this step silently cancels it (no
   normals applied, no message).
4. Otherwise nothing is applied.
5. On Blender older than 4.1, when custom normals were applied, enable the mesh's auto-smooth flag
   (needed there for custom normals to show).

Normals are not normalised or re-oriented by the importer; Blender normalises them when stored.

### 13.3 Materials (`import_mesh_materials`)

1. Compute the mesh's unique material list and per-face index list (section 7).
2. If the per-face index list length equals the original face count, filter it by the valid faces.
3. For each unique material i (first-seen order) create a Blender material named
   `<frame name> <i>` (space separated, i from 0) using section 14, with arguments:
   * emissive = flag `e` or `g` present; emission strength = 7.0 if `g` else 1.0;
   * double-sided = flag `2` present;
   * use vertex colours = the mesh has any vertex colours (after parsing, so false if colours were
     skipped);
   * ignore texture = flag `F` present.
   Append it to the mesh's material slots in order.
4. Assign polygon k's material index = k-th entry of the (filtered) index list. More entries than
   polygons causes an index error (abort).

A mesh with no material list gets no material slots.

### 13.4 UVs (`import_mesh_uvmap`, and only if the mesh has UV vectors)

1. Create one new UV layer (Blender's default name for the first layer: `UVMap`).
2. If UV faces exist: walk the (possibly filtered) UV faces in order; for each index assign the UV
   vector at that index to the next loop (loop counter starting at 0).
3. Otherwise assign UV vector i to loop i for every UV vector.
4. UV coordinates are copied as is (no V flip). More assignments than loops raises an index error
   (abort).

### 13.5 Vertex colours (`import_mesh_vertcolor`, and only if the mesh has colours)

1. Create a colour attribute named `Col`, type float colour (`FLOAT_COLOR`), domain face corner
   (`CORNER`). (On Blender builds without colour attributes, a legacy vertex-colour layer named
   `Col`.)
2. Same assignment scheme as UVs: per colour face indices if present, otherwise colour i -> corner i.
   Values (R, G, B, A) are copied as is (no colour-space conversion).

---

## 14. Importer: materials and node graphs

### 14.1 Material settings

For each material created (name from 13.3):

| Setting | Value |
|---|---|
| use nodes | on (default node tree: Principled BSDF at (−200, 100) and Material Output at (200, 100), linked BSDF -> Surface) |
| backface culling | on unless double-sided |
| show transparent back (transparency overlap) | on only if double-sided |
| blend method | `BLEND` (in Blender 4.2+ this corresponds to surface render method `BLENDED`) |

Let D = diffuse (R, G, B, A); alpha = D[3] (1.0 if absent); S = specular RGB (if fewer than 3
values, (0.5, 0.5, 0.5)).

Principled BSDF inputs:

| Input (Blender 4.x/5.x name) | Value |
|---|---|
| Base Color | (D.r, D.g, D.b, 1.0) |
| Specular IOR Level | 0.5 |
| Specular Tint | (S.r, S.g, S.b, 1.0) |
| Alpha | alpha |
| Emission Strength | emission strength argument (1.0 or 7.0) |
| Emission Color | D (all four components) if emissive, else (0, 0, 0, 0) |

Hardness, ambient and shading type do not affect the node tree (they are kept as custom properties,
14.4).

### 14.2 Nodes added

Node column spacing constant = 320.

| Node | Created when | Settings | Location |
|---|---|---|---|
| Attribute (`ShaderNodeAttribute`) | use vertex colours | attribute name `Col`, type `GEOMETRY` | (−640, 320) |
| Image Texture (`ShaderNodeTexImage`) | texture present and not ignored | label = base name of the texture string; image = resolved image (section 15); other settings default | (−640, 0) |
| Mix, legacy RGB (`ShaderNodeMixRGB`, shown as "Mix (Legacy)") | same | factor 1.0; blend type `MULTIPLY`; Color1 default = the BSDF Base Color default (D.rgb, 1) | (−320, 0) |
| Math (`ShaderNodeMath`) | same | operation `MINIMUM`; first input default = alpha | (−320, −320) |

"Texture present" means the material's texture is a string (even an empty string; DECISION D-25).

### 14.3 Links

**Textured** (texture present and not ignored):

1. Image Texture Alpha -> Math input 2 (second value).
2. If vertex colours: Attribute Color -> Mix Color1; Attribute Alpha -> Math input 1 (first value).
3. Image Texture Color -> Mix Color2.
4. Mix Color (result) -> BSDF Base Color.
5. Math Value -> BSDF Alpha.
6. If emissive: Mix Color (result) -> BSDF Emission Color.

So: base colour = texture × (vertex colour if present, else diffuse); alpha = min(texture alpha,
vertex alpha if present else diffuse alpha).

**Chrome:** if the texture's base file name with its **last four characters removed** equals
`reflection3` (case-insensitive), set BSDF Metallic = 1.0 and Roughness = 0.0 (in addition to the
normal texture setup). This assumes a three-letter extension (`reflection3.tga`; DECISION D-17).

**Untextured** (no texture string, or flag `F`):

* If vertex colours: Attribute Color -> BSDF Base Color; Attribute Alpha -> BSDF Alpha; if
  emissive also Attribute Color -> BSDF Emission Color.
* Without vertex colours no links are added (BSDF defaults from 14.1 only).

### 14.4 Material custom properties (`add_material_overrides`)

When on, write these ID custom properties on the material (names are interface facts, also read by
the exporter):

| Property | Type | Value |
|---|---|---|
| `diffuse` | float array (4) | diffuse RGBA |
| `hardness` | float | hardness |
| `specular` | float array (3) | specular RGB |
| `ambient` | float array (3) | ambient RGB |
| `emissive` | float array (3) | emissive RGB |
| `shading_type` | int | shading type |
| `texture` | string | texture string, written only if it is a non-empty string |

The user-facing documentation (the original's "Materials Readme") explains that these properties,
set by hand on any material, override the exporter's defaults: `diffuse` (4 floats), `hardness`
(float), `specular` (3 floats), `ambient` (3 floats), `emissive` (3 floats), `shading_type`
(integer), `texture` (string). Without them the exporter uses the first image-texture node's file and
the defaults in Appendix C. The clean-room implementation SHOULD ship equivalent user documentation
in its own words.

---

## 15. Importer: texture resolution, caching, PIC and DXTBZ2 handling

### 15.1 Search configuration (computed once per import)

* **Extension list**: the `find_textures_ext` string, case-folded and split on whitespace; then
  `.dds` and `.dxtbz2` are appended if not already present. Entries are used literally (an entry
  without a leading dot is concatenated without a dot).
* **Search directories**, in order:
  1. the folder containing the XSI file;
  2. Blender's user-preference texture directory (Preferences > File Paths > Textures), if set.
     If it starts with `//` (blend-relative) it is made absolute only when the current blend file
     has been saved; for an unsaved file it is ignored;
  3. if `texture_search_root` was supplied (PAK import): that root, then `<root>/bitmaps`.

### 15.2 File search for one texture string

Given the texture string T, the directory list, the extension list and a recursive flag:

1. If T is not a "network path" and a file or directory at T exists (relative paths are relative to
   the process's current working directory), return T unchanged. A **network path** is one that,
   after replacing backslashes with forward slashes, starts with `//` (this covers studio paths such
   as `\\SERVER\...` and Blender `//` paths); network paths are never probed.
2. Split the base name of T into stem and original extension (the part from the last dot).
3. Remove every occurrence of the lower-cased original extension from (a copy of) the extension
   list, then put the original extension (original case) at the front.
4. For each extension in that order, for each search directory in order: if recursive, walk the
   directory tree top-down (the directory itself first, then subdirectories in the order the
   operating system's directory walk yields them); otherwise only the directory itself. In each
   visited folder, test `<folder>/<stem><extension>`; the first existing regular file is returned.
   Missing directories are skipped silently.
5. If nothing is found, return `<stem><original extension>` (the bare base name).

### 15.3 Resolution of one texture (with per-import cache)

The cache maps the raw texture string to the resulting Blender image; each distinct string is
resolved once per import. Resolution:

1. Search with the recursive flag = `find_textures` (forced True for PAK imports).
2. If the result's extension (case-folded) is `.pic` or `.dxtbz2` and the result does not exist,
   search again with recursive = True.
3. If the result is an existing `.pic`: load it through the PIC path (15.5) and return that image.
4. If the result is an existing `.dxtbz2` and `auto_convert_dxtbz2` is on: convert it (Appendix B);
   if conversion produced an existing `.dds`, use the `.dds` path instead.
5. Load the image with Blender's image-loading helper (`bpy_extras.image_utils.load_image`) with
   "placeholder" enabled and "check existing" enabled. Thus a missing texture still produces an image
   datablock (named after the file, pointing at the unresolved path) so the material keeps its
   reference.

### 15.4 Texture node label

The Image Texture node's label is always the base name of the raw texture string from the file,
regardless of what file was resolved.

### 15.5 PIC images (contract with the PIC decoder)

The PIC decoder takes a file path and returns width, height, a has-alpha flag and RGBA bytes
(4 bytes per pixel) already in Blender's pixel order (bottom row first). It raises an error for
invalid files (which propagates and aborts the import). "Default PNG path" of a `.pic` = same path
with the extension replaced by `.png`.

Loading a `.pic`:

1. If `convert_pic_textures` is on and the default PNG exists and its modification time is not older
   than the `.pic`'s: load the PNG (no placeholder, check existing), tag it (step 6) and return it.
2. Else, if an image already exists in the blend data whose custom property `softimage_pic_source`
   equals this `.pic` path, return it.
3. Else decode the `.pic`. Create a new generated image named after the `.pic` base name with the
   decoded width and height, alpha enabled if the decoder reports alpha; alpha mode
   `CHANNEL_PACKED`; set its pixels to the decoded bytes divided by 255.
4. Tag it with `softimage_pic_source` = .pic path and `softimage_pic_format` = `Softimage PIC`.
5. If `convert_pic_textures` is on: save the generated image as PNG at the default PNG path
   (raw file path set to it, file format PNG), remove the generated image from the blend data, load
   the PNG (no placeholder, check existing) and tag it.
6. "Tag" for PNG-backed images = custom properties `softimage_pic_source` (the .pic path),
   `softimage_pic_png` (the PNG path) and `softimage_pic_format` = `Softimage PIC`.

---

## 16. Importer: lights and cameras

### 16.1 Point light

* Light data: type `POINT`, name = light name, colour = parsed RGB (other light settings left at
  Blender defaults).
* Object: same name, `matrix_local` = translation to the parsed position (no rotation).

### 16.2 Camera

* Camera data named after the camera: clip start = min(near, far), clip end = max(near, far);
  other settings default.
* Camera object: same name, `matrix_local` = translation to the parsed position; then its Euler Z
  rotation component is set to `radians(roll)` (roll treated as degrees).
* Look-at object: an Empty (default display, Plain Axes, size 1) named
  `<camera name> (Look-At Constraint)`, `matrix_local` = translation to the parsed target.
* A `DAMPED_TRACK` constraint on the camera with track axis `TRACK_NEGATIVE_Z`, target = the look-at
  empty.
* Both objects are root objects and receive C / cursor offset like any root (or are parented to the
  armature, step 10 of section 9).

---

## 17. Importer: skinning (armature, bones, envelopes)

Skinning happens only when an armature object was created (section 9 step 6).

### 17.1 Notation

For an XSI frame f with parent chain root = f₀, f₁, …, fₙ = f:

* `T(g)` = Blender matrix (11.1) of g's transform.
* `Bp(g)` = Blender matrix of g's pose matrix if g has one, otherwise `T(g)`.
* **Bind world matrix** `B(f) = Bp(f₀) · Bp(f₁) · … · Bp(fₙ)` (each ancestor contributes its own
  pose-or-transform). This is in XSI root space (before C).
* `norm3(M)` = the 3x3 part of M with each column normalised to unit length (scale removed).

### 17.2 Edit bones

Walk the frames depth-first from each root, carrying the "current parent bone" (initially none).
For each frame f:

* If f is a bone (referenced as bone by at least one valid envelope):
  1. head = translation of `B(f)`;
  2. if f has child frames (any kind), length = distance from head to the average of the
     translations of `B(child)` over **all** direct children; otherwise length = 0;
  3. if length < 1e-4: length = 0.5 × (length of the current parent edit bone) if there is one,
     else 1.0;
  4. create an edit bone named after the frame; parent = current parent bone; connected = off;
     head (0,0,0), tail (0, length, 0); then assign its full edit matrix = `norm3(B(f))` with
     translation = head. Blender derives head, tail and roll so that the bone's local Y axis points
     along the frame's Y axis and its length is preserved;
  5. remember: frame -> actual bone name (Blender may alter names, e.g. truncate to 63 bytes);
     frame -> bind matrix `B(f)`;
  6. the current parent bone for f's children is this bone.
* If f is not a bone, its children inherit the current parent bone unchanged. This is how bone
  ancestry is preserved across intervening plain frames (regression test `bone_parent_gap`: bones
  A and B separated by plain frame G give B.parent = A).

After returning to Object Mode, each bone's **rest matrix** `R(b)` is read back from Blender
(`Bone.matrix_local`, armature space). Use the value Blender stores, not the one that was assigned
(roll derivation can introduce tiny differences).

### 17.3 Skinned meshes

Each skinned mesh object is re-parented to the armature (parent-inverse identity) and its basis
matrix set to `B(f)` of its frame. Its original XSI parent object no longer parents it. Mesh vertex
coordinates are not modified: envelope vertices are bind-pose coordinates.

### 17.4 Vertex groups

For each envelope of the frame, in file order, that has at least one weight: create a vertex group
named after the **bone frame name** (not the possibly altered Blender bone name); for each
(vertex index, weight) entry, add that vertex with weight = weight / 100 using additive mode (so
repeated entries for the same vertex accumulate; Blender clamps to 1.0). Envelopes with no weights
create no group. The Armature modifier (named `Armature`, object = the armature) is added after the
groups.

Resulting deformation (what parity tests check): for each vertex v with normalised weights wᵢ for
bones bᵢ, Blender's armature modifier produces

```
v_world(t) = Σᵢ wᵢ · W(bᵢ, t) · B(bᵢ)⁻¹ · B(mesh) · v      (then C applied by the armature root)
```

where `W(b, t)` is the animated world matrix of section 18.1. The original's test suite verifies
this against an independent NumPy implementation of XSI skinning on `mcwing_fly.xsi` and
`jak_kill.xsi` (section 26.2).

---

## 18. Importer: animation

### 18.1 Animated local and world matrices (used by the skeleton)

For frame f at integer key time t, or with "no time" (static):

* Static: `L(f) = T(f)` exactly (including any scale in the transform).
* Animated: start from location = translation of T(f) and rotation = `norm3(T(f))` (scale dropped).
  Then for each key block of f in file order (a later block of the same type overrides an earlier
  one), with its keys sorted by frame:
  * type 2: location = sample(keys, t) with linear interpolation of vectors;
  * type 0: q = sample(keys, t) where interpolation between two keys is spherical linear
    interpolation of the **normalised** quaternions (the original uses Blender's quaternion slerp);
    rotation = `Rot(normalise(q))ᵀ`;
  * type 3: e = sample(keys, t) with component-wise linear interpolation; rotation = `Rot_xyz(e)ᵀ`;
  * type 1 (scale) is ignored.
  * `L(f, t) = Translation(location) · rotation` (no scale).
* sample(keys, t): if t ≤ first key frame -> first value; else find the first consecutive pair with
  f0 ≤ t ≤ f1 and interpolate with factor (t − f0)/(f1 − f0) (factor 0 if f1 = f0); if t is beyond
  the last key -> last value.
* World: `W(f, t) = W(parent, t) · L(f, t)`, root: `W = L`. (No C here; C sits on the armature
  object.)

### 18.2 Skeleton pose (`pose skeleton`)

Precondition: armature and bones exist. Let `bones` = the frame -> bone-name map in walk order.

For each bone frame b (in that order):

1. Set the pose bone's rotation mode to `QUATERNION`.
2. Key times K(b) = the sorted set of all key frame numbers found in all key blocks of b **and of all
   its ancestor frames** (bone or not). If animations are not being imported, K(b) is empty.
3. Define, for time t (or static):
   * `P(b, t) = W(b, t) · B(b)⁻¹ · R(b)` ("pose in armature space");
   * parent bone p = nearest strict ancestor frame of b that is a bone (or none);
   * basis(b, t) = `R(b)⁻¹ · P(b, t)` if no parent bone, else
     `R(b)⁻¹ · R(p) · P(p, t)⁻¹ · P(b, t)`.
4. If K(b) is empty: compute basis(b, static) and set the pose bone's location = its translation and
   rotation quaternion = its rotation (Blender matrix-to-quaternion), with no keyframes.
5. Otherwise: on first need, create animation data on the armature object and a new Action named
   `Skeleton Animations`, assigned to it (one Action shared by all bones). For each t in K(b): basis
   -> location and quaternion; if a previous quaternion exists for this bone and their dot product
   is negative, negate the new quaternion (continuity). Then add F-Curves (18.4) with data paths
   `pose.bones["<bone name>"].location` (3 components) and
   `pose.bones["<bone name>"].rotation_quaternion` (4 components), where the bone name is escaped
   for use inside a data path (Blender's identifier escaping: backslash and double quote escaped).

Example (Appendix A file): bone A with rest translation (0,1,0) and translation keys (0,5,0) at
frame 1 and (0,6,0) at frame 10, plus a quaternion key (1,0,0,0) at frame 1, yields
`pose.bones["A"].location` Y keys 4.0 @1 and 5.0 @10 (location relative to the bone's rest) and
rotation_quaternion keys (1,0,0,0) at frames 1 and 10.

### 18.3 Object animation

For every animated frame's object (bones included, because bone frames also exist as Empty
objects), with its new Action `anim-<frame name>`:

For each key block in file order, copy its keys and transform them:

| Key type | `quat_anims_to_euler` | Value transform per key | Target data path | Object rotation mode |
|---|---|---|---|---|
| 0 | off | q -> quaternion of `Rot(q)ᵀ` (via Blender: quaternion -> 3x3 -> 4x4 -> transpose -> to quaternion; Blender canonicalises the sign) | `rotation_quaternion` (4) | set to `QUATERNION` |
| 0 | on | q -> XYZ Euler of `Rot(q)ᵀ` (Blender matrix -> Euler, no compatibility reference) | `rotation_euler` (3) | set to `XYZ`; the block is treated as type 3 from here on |
| 3 | n/a | e -> XYZ Euler of `Rot_xyz(e)ᵀ` | `rotation_euler` (3) | unchanged (default `XYZ`) |
| 2 | n/a | unchanged | `location` (3) | — |
| 1 | n/a | unchanged | `scale` (3) | — |

Then, if `remove_negative_rotations` is on and the (possibly re-typed) block is type 0 or 3:

* type 0: convert each quaternion to XYZ Euler (Blender quaternion -> Euler), take each component
  modulo 2π (result in [0, 2π), floor-modulo), convert back to a quaternion (Euler -> quaternion),
  store as (w, x, y, z);
* type 3: take each Euler component modulo 2π.

Finally, if the block has keys, sort them by frame and add F-Curves (18.4) for the data path.

Notes that MUST hold:

* Object animation channels replace the object's static local transform during playback (the object
  keeps its static matrix only for un-keyed channels; static scale from the transform stays on the
  object's scale channel unless scale keys exist).
* For a root frame, the C rotation applied in section 9 step 11 is overridden on keyed channels
  during playback, hence the console warning in step 9.
* There is no quaternion sign-continuity fix for object animation (only for bones).
* Several key blocks of the same type on one frame map to the same data path. On the layered-Action
  path the second block appends its points to the already existing F-Curves; on the legacy path
  creating a duplicate F-Curve raises an error (DECISION D-21).

Regression test `object_anim`: in `mcwing_fly.xsi` imported with envelopes off, object `jnt17_2`'s
local rotation at frame 1 must equal the rotation of `L(jnt17_2, 1)` from 18.1.

### 18.4 F-Curve creation (shared)

Given an animation-data block, a data path and a list of (frame, value tuple) sorted by frame:

* For each component index 0 … (length of the first value − 1):
  * obtain the F-Curve: on Blender 4.4+ (Actions offer an "ensure F-Curve for data-block" method),
    ensure it for the ID that owns the animation data with that path and index (this creates and
    assigns the Action slot automatically; observed in 5.2: slot identifier `OB<object name>`,
    display name = object name, one layer named `Layer` with one keyframe strip, no F-Curve group).
    On older Blender, create it in the Action's legacy F-Curve list (no group);
  * add one keyframe point per key: x = frame, y = component value; interpolation `LINEAR`;
  * F-Curve extrapolation `CONSTANT`; then update the curve (sorting and handle recalculation).
* Keyframe handle types are left at Blender's defaults for added points.

The Action MUST be created and assigned to the animation data before F-Curves are added.

---

## 19. Exporter: object selection and hierarchy

### 19.1 Frame handling

1. Get the evaluated dependency graph once at the start.
2. Remember the current scene frame. If `export_animations` is on and the current frame differs
   from the scene start frame, change frame to the start frame (a real frame change, so animated
   values are evaluated there). The **rest frame** = the current frame after this step. (With
   animations off, the rest frame is whatever frame is current.)
3. All static transforms, meshes and bone rests are read at the rest frame.
4. After everything (including envelopes), if the current frame differs from the remembered
   original frame, change back to it.

Regression test `ex_siblings`: two sibling children each keyed Z = 0 at frame 1 and Z = 5 at frame
10, scene at frame 1: both rest Z values exported as 0.0 (rest transforms must not leak the
previous object's last sampled frame).

### 19.2 Root objects

* `ACTIVE_COLLECTION`: objects directly contained in the view layer's active collection (not in
  its child collections), in that collection's order, whose parent is none and whose
  "disable in viewports" flag (`hide_viewport`, the global monitor toggle) is off. The per-view-layer
  eye toggle is not consulted.
* `SELECTED_OBJECTS`: all objects of the view layer that are selected, in view-layer order, minus any
  whose ancestor (at any depth) is also selected. Their whole child hierarchies are exported
  whether selected or not. Regression test `ex_selected`: selecting a parent and its child writes
  frames `root` and `root/child` once each (no duplicate root for the child).
* If two or more roots result, print
  `XSI Warning: BZ2 does not support more than 1 root-level object: <names joined by ", ">` (export
  continues).
* **Referenced objects** = the roots plus every descendant of type MESH, EMPTY or ARMATURE (the
  search descends through objects of other types too). Only used for the "skinned" test.
* Each root whose type is MESH, EMPTY or ARMATURE becomes a root frame (section 19.3); roots of
  other types are silently ignored.

### 19.3 Object to frame (recursive)

For object O (root flag known):

1. Frame name = O's name.
2. **Skinned** = `export_envelopes` is on AND the object of O's first Armature modifier is a
   referenced object. (If O has several Armature modifiers, print
   `XSI Warning: Multiple armature modifiers may cause unexpected results.`; the first is used.)
3. **Transform**: identity if O is a root and `zero_root_transforms` is on; otherwise O's
   `matrix_local` (includes the parent-inverse) converted to XSI rows (section 20.1).
4. If skinned: **pose** = the same matrix as the transform.
5. Using the evaluated object: if the scale of its `matrix_local` differs from (1,1,1) by more than
   1e-4 on any axis, print
   `XSI Warning: Scaling information <scale vector repr> contained in object '<name>' is not supported by BZ2.`
   (scale is still baked into the transform rows, not removed).
6. Data, by type of O:
   * MESH whose evaluated mesh has at least one vertex:
     * if it has no polygons: print
       `XSI Warning: Mesh for object '<name>' has no faces, ignoring mesh data.` (no mesh);
     * else if `export_mesh`: if skinned, temporarily set the armature data's pose position to
       `REST`, update the view layer and re-read O's evaluated mesh; convert the mesh (section 20)
       with mesh name = frame name; if skinned, restore the pose position, update the view layer and
       remember (frame -> O's evaluated object) for envelope export.
   * ARMATURE: for each bone without a parent (in the armature's bone order), append a bone frame
     (section 21) as a child.
   * anything else (EMPTY; also a MESH with zero vertices): if `generate_empty_mesh`, attach the
     pointer mesh (21.4) named after the frame.
7. Animation: if `export_animations` and the evaluated object has animation data with an Action,
   sample it (section 22) and append the resulting key blocks. If O is a root and any blocks
   resulted, print
   `XSI Warning: Root-level object '<name>' animation data may not behave as expected in BZ2.`
8. Children: for each child of O (in the order Blender's `children` property returns them) whose type
   is MESH, EMPTY or ARMATURE, append its frame (recursion, not root). Children of other types,
   and anything below them, are not exported. For an armature, these child frames come after its
   bone frames.

---

## 20. Exporter: transforms, meshes, materials, vertex colours

### 20.1 Blender matrix to XSI rows

Inverse of 11.1: the XSI rows right, up, front and position are the **columns** 0, 1, 2 and 3 of the
Blender 4x4 matrix (each as 4 numbers). No axis conversion and no C⁻¹ are applied on export. With
`zero_root_transforms` (default) the root frame is identity, which discards the C rotation the
importer put on roots, so import -> export restores XSI orientation for typical single-root models.

### 20.2 Mesh conversion (from the evaluated mesh)

1. On Blender older than 4.1, compute split normals first.
2. Materials (only if `export_mesh_materials`): one entry per material slot in slot order: an empty
   slot gives a default material (Appendix C); otherwise the material conversion of 20.3.
3. Vertices: each vertex's local coordinate (x, y, z).
4. Faces: each polygon's vertex indices, in polygon order (n-gons kept).
5. Per-face materials: if the material entry list is non-empty, face k gets the entry at polygon
   k's material index (an out-of-range index raises an error). Otherwise print
   `XSI Warning: Mesh '<mesh name>' has no materials, adding default material.` and give every face
   a default material.
6. Normals: for each polygon, for each of its loops in order, the loop's normal (corner normal,
   including custom normals) is appended; the normal face for the polygon is the list of its loop
   indices. So normal vector index = loop index.
7. UVs (only if the mesh has an active UV layer and `export_mesh_uvmap`): the active layer's UV per
   loop in the same order; UV faces = the normal faces.
8. Vertex colours (only if a colour layer is found and `export_mesh_vertcolor`): colour layer
   choice: the colour attribute named `Col` if present (whatever its domain), else the active colour
   attribute; on builds without colour attributes, the legacy layer `Col`, else the active legacy
   layer. Per loop, the layer element at the loop index gives (R, G, B, A); colour faces = the normal
   faces. (A point-domain `Col` attribute is indexed by loop index here; DECISION D-22.)

Regression test `ex_empty_slot`: a mesh with one empty material slot exports without error.

### 20.3 Material conversion

1. Start from defaults (Appendix C). For each of the property names `diffuse`, `hardness`,
   `specular`, `ambient`, `emissive`, `shading_type`, `texture`: if the material has a custom
   property with that name, take it converted to tuple / float / tuple / tuple / tuple / int / string
   respectively.
2. If the material uses nodes and the texture is still empty/none: take the first node in the node
   tree's node order that is an Image Texture node with an image assigned; texture = the base name of
   that image's file path, splitting on both `/` and `\` (so `C:\Mods\textures\ivtank.tga` ->
   `ivtank.tga`; a `//textures/x.tga` path -> `x.tga`; an image with an empty path -> empty
   string). Regression test `ex_texture`.
3. Build the material: a 3-component diffuse gets alpha 1.0; wrong component counts raise the type
   errors of section 7.
4. A texture set via the `texture` custom property is written verbatim (no base-name reduction).

Within one mesh, faces whose materials compare equal share one entry in the written material list
(section 7). Materials from different Blender slots with identical values therefore merge.

---

## 21. Exporter: armatures, bones, envelopes, helper geometry

### 21.1 Bone frames

For bone b of an exported armature (using the evaluated armature object):

* Frame name = bone name; flagged as bone; registered in an exporter-wide map bone name -> frame
  (shared across all armatures; later armatures with the same bone names overwrite entries).
* Transform = XSI rows of `Rparent⁻¹ · Rb` where `Rb` is the bone's rest matrix in armature space
  (`Bone.matrix_local`) and `Rparent` the parent bone's (identity for root bones). Pose = same
  matrix.
* Children: the bone's child bones, recursively, in Blender's child order.
* If `generate_bone_mesh`: attach the bone mesh (21.5) named after the bone.
* If `export_animations` and the armature has animation data with an Action: append the bone's
  sampled key blocks (section 22.3).

### 21.2 Envelopes (only if `export_envelopes`)

After all frames are built, for each remembered skinned frame (in the order recorded), with O_eval
its evaluated object:

1. Collect vertex weights from O_eval's mesh for vertex groups whose names are in the bone map:
   group name -> list of (vertex index, weight × 100), vertices in index order. Every matching group
   gets a list, even if empty.
2. For each bone in the bone map (insertion order): if a list exists for its name, append an
   envelope (bone frame, list) to the skinned frame — even when the list is empty (written with a
   zero count); otherwise print `XSI Warning: Vertex group not found for bone: <bone name>`.

Skinned mesh vertices are taken with the armature in rest position (19.3 step 6), so the written
vertices are bind-pose coordinates consistent with the bone rest matrices. Regression test
`ex_skin_pose`: a bone posed and keyed away from rest at the rest frame still exports the rest
vertex (0,0,0) as (0,0,0).

### 21.3 Frame/mesh relation for skinned meshes

The skinned mesh frame's pose equals its transform. Bone frames always carry both matrices.

### 21.4 Pointer mesh for empties (`generate_empty_mesh`)

With s = 0.05:

* Vertices: 0 (−s, −s, 0), 1 (s, −s, 0), 2 (−s, s, 0), 3 (s, s, 0), 4 (0, 0, 7s).
* Faces: (0,2,3,1), (3,2,4), (0,1,4), (1,3,4), (2,0,4).
* Normal vectors: the five vertex positions themselves (not normalised); normal faces = the faces
  above (written as an indexed list).
* No UVs or colours.
* Material for all five faces: diffuse (1, 1, 1) (alpha becomes 1.0), all other values default.

### 21.5 Bone mesh (`generate_bone_mesh`)

With L = bone length, r = 0.125 L, base = 0.20 L, tip = L:

* Vertices: 0 (−r, base, −r), 1 (0, 0, 0), 2 (r, base, −r), 3 (−r, base, r), 4 (r, base, r),
  5 (0, tip, 0).
* Faces: (2,4,1), (1,3,0), (1,4,3), (2,1,0), (5,3,4), (5,2,0), (5,0,3), (5,4,2).
* Normal vectors (24, three per face, each triple identical):
  (0.8, −0.6, 0)×3, (−0.8, −0.6, 0)×3, (0, −0.6, 0.8)×3, (0, −0.6, −0.8)×3,
  (0, 0.184289, 0.982872)×3, (0, 0.184289, −0.982872)×3, (−0.982872, 0.184289, 0)×3,
  (0.982872, 0.184289, 0)×3.
* Normal faces: (0,1,2), (3,4,5), …, (21,22,23).
* Material for all faces: diffuse = (0.7, 0.7, 0.7, 0.80) (the default diffuse RGB with alpha 0.8).
  On Blender versions that still have bone groups, the RGB comes from the pose bone's bone-group
  active colour instead; bone groups no longer exist in supported versions.
* Regression test `ex_bone_mesh`: exporting an armature with this option must not fail.

---

## 22. Exporter: animation sampling

### 22.1 Which F-Curves are read

For an animation-data block with Action A:

* Layered Actions (Blender 4.4+, when A has at least one layer): every F-Curve in every channel bag
  of every strip of every layer whose slot is the animation data's assigned slot (all bags if no
  slot is assigned).
* Otherwise the Action's legacy F-Curve list (if present).
* NLA strips and drivers are ignored.

### 22.2 Keyed frames

* The Action's frame range (min, max) is read from Blender.
* For each F-Curve whose data path is in the requested set, each keyframe's x is rounded to the
  nearest integer using round-half-to-even, and kept only if min ≤ rounded ≤ max.
* Result: per data path, the sorted set of unique frames.

Object data paths requested: `location`, `rotation_euler`, `rotation_quaternion`. Bone data paths:
the same three with the prefix `pose.bones["<escaped bone name>"].`. Scale and other channels are
never exported.

### 22.3 Sampling

Given the per-path frame sets and a function returning the local matrix at the current frame:

1. Location frames = the set for the location path. Rotation frames = union of the two rotation
   paths' sets.
2. If location frames exist: one key block of type 2: for each frame (ascending), change the scene
   to that frame and record (frame, translation of the local matrix).
3. If rotation frames exist: one key block of type 0: for each frame, change frame and record
   (frame, quaternion (w, x, y, z) of the **transpose** of the local matrix's normalised rotation)
   — i.e. the conjugate of the Blender rotation, matching the XSI row-vector convention. No sign
   continuity is enforced.
4. Change the scene back to the rest frame.
5. Block order: translation block first, then rotation block.

Local matrix functions:

* Object: the object's `matrix_local` at that frame.
* Bone: `Pparent⁻¹ · Pb` where `Pb` is the pose bone's armature-space pose matrix (`PoseBone.matrix`
  of the evaluated armature) and `Pparent` its parent pose bone's (root bones: `Pb` alone).

Each keyed frame produces exactly one key per block, no matter how many channels were keyed at it
(regression test `ex_dupkeys`: location keyed at frames 1 and 10 exports key frames [1, 10]).
Frames are integers.

---

## 23. PAK integration (how the XSI code uses the PAK reader)

The PAK reader is specified elsewhere. The XSI code depends on exactly these behaviours:

| Call | Input | Output / effect relied upon |
|---|---|---|
| read archive | `.pak` path | archive object with an ordered entry list; raises on an invalid header or table |
| list paths with extension | `.xsi` | archive-relative paths (`dir\sub\name.xsi`, backslash separators, directory index 1-based with 0 = archive root), filtered by case-insensitive suffix, table order |
| ensure extracted | `.pak` path, optional output root | if no root given, the default cache root `<system temp>/io_scene_bz2xsi/pak_cache/<pak base name>_<size>_<int mtime>`; extracts the whole archive (overwrite) unless a marker file `.io_scene_bz2xsi_pak_complete` in the root contains `<size>:<int mtime>` of the current `.pak`; writes the marker; returns (archive, root) |
| extract entry | archive path, root, no-overwrite | resolves the path (separators normalised to `\`, exact match first, then unique case-insensitive match on full path or bare file name; errors `Archive entry not found: <path>` / `Archive path is ambiguous: <path>`); writes `<root>/<path with OS separators>` unless a file of the same size already exists; returns the output path |
| extract all | root, overwrite | writes every entry under the root preserving directories; the entry count is used in the report |

Texture lookups for PAK imports search the extraction root and its `bitmaps` subfolder recursively
(15.1, 15.3), so textures extracted from the same archive are found.

Regression test `pak_operator`: running the import operator on the Battlezone II demo `data.pak`
with a cache directory and asset `objects\ISDF\people\rifle\cockpit\iwrifl_cockpit_run.xsi` returns
FINISHED, creates animated objects, finds textures, and the file exists at
`<cache>/objects/ISDF/people/rifle/cockpit/iwrifl_cockpit_run.xsi`.

---

## 24. Messages: UI reports, exceptions and console output

### 24.1 UI reports (exact)

| Operator | Level | Text |
|---|---|---|
| Import (PAK, no asset chosen) | ERROR | `Select an XSI asset inside the PAK archive` (operator returns CANCELLED) |
| Extract PAK | INFO | `Extracted <N> files to <output directory>` |

There are no other reports. All other failures surface as uncaught Python exceptions (Blender's
error popup).

### 24.2 Parse errors (exception text)

All with the position prefix `<file>:<line>:<col>:` unless noted:

* `Invalid XSI Header '<words>'`
* `Single Data Word Exceeded 128`
* `Unexpected EOF`
* `Expected <type>, got '<word>'`
* `Failed To Generate Unique Frame Name` (no prefix)

### 24.3 Console output (print only; parity of wording SHOULD be kept, it is not user-critical)

Parser (prefixed with position unless noted):

* `Unknown Block '<type>' In XSI`
* `Unknown Block '<type>' In Frame '<frame>'`
* `Unknown Block '<type>' In Mesh`
* `Unknown Block '<type>' In Mesh Material List`
* `Unknown Block In Material '<type>'` (no prefix)
* `Unknown Block '<type>' In Animation Set`
* `Unknown Block '<type>' In Animation '<anim>'`
* `Unknown Block '<type>' In Envelope List`
* `Duplicate Frame '<name>' Renamed`
* `Missing Material <i> in Mesh Material List`
* `Invalid material (index <i>) in mesh None, using default.` (no prefix)
* `Invalid Frame '<frame>' Referenced By Animation '<anim>'`
* `Invalid Animation Key Type <n>` / `Incorrect Vector Size`
* `Envelope Count Mismatch In Envelope List` (no prefix)
* `Invalid Frame '<mesh>' Used By Envelope For Bone '<bone>'`
* `Invalid Bone '<bone>' Used By Envelope For Frame '<mesh>'`

Importer: `XSI Warning: Mesh '<name>' dropped <n> degenerate face(s) during import.`;
`Root-level frame has animation: '<name>'`.

Exporter: the six `XSI Warning: ...` messages quoted in sections 19-21.

Quoting style: names are shown with Python-repr style single quotes.

---

## 25. Blender version compatibility paths

| Area | Blender < 4.1 | 4.1 – 4.3 | 4.4+ / 5.x |
|---|---|---|---|
| Custom normals on import | also enable mesh auto-smooth | set custom normals only | same |
| Normals on export | compute split normals first | read corner normals directly | same |
| Principled input names | 4.0+ names are used (`Specular IOR Level`, `Specular Tint`, `Emission Color`); < 4.0 unsupported | same | same |
| F-Curve creation | legacy Action F-Curve list | legacy list | "ensure F-Curve for data-block" (layered Actions, slots) |
| F-Curve reading (export) | legacy list | legacy list | layers -> strips -> channel bags filtered by assigned slot |
| Colour layers | attributes if available, else legacy vertex colours | colour attributes | colour attributes |
| Bone mesh colour | bone group colour (< 4.0 only) | default grey | default grey |
| Material blend / backface props | `blend_method`, `show_transparent_back` | same | still present in 5.2 as compatibility properties; if a future version removes them, set the equivalent `surface_render_method = BLENDED` and transparency-overlap property |
| `use_nodes` | needed | needed | deprecated in 5.x (always on); setting it is harmless |

The add-on declares Blender 4.1 as minimum; the validated version is 5.2. Behaviour in 4.1–4.3
follows the legacy Action path but was not regression-tested by the original authors.

---

## 26. Parity test plan

### 26.1 Observable properties to compare (import)

Compare the original and the clean-room importer on the same file and options, in a fresh factory
scene. Recommended tolerance for floats: 1e-5 absolute (1e-4 for evaluated deformation).

Scene level:

* scene `frame_start`, `frame_end`, `frame_current`;
* set of object names, creation order (via `bpy.data.objects` order is alphabetical, so compare
  sets plus the active object and selection state);
* active object name; selected objects.

Per object:

* type (`MESH`, `EMPTY`, `ARMATURE`, `LIGHT`, `CAMERA`), data name;
* parent name, parent type, `matrix_parent_inverse`;
* `matrix_basis`, `matrix_local`, `matrix_world` (after a view-layer update) at the scene's current
  frame and at selected key frames;
* `rotation_mode`; `empty_display_type`, `empty_display_size`, `show_name`; `display_type`;
* modifiers (type, name, target object); vertex group names in order and every (vertex, weight);
* constraints (type, track axis, target).

Per mesh:

* vertex coordinates; polygon vertex index lists in order; loop count;
* `has_custom_normals` and every corner normal;
* UV layer names; UV per loop;
* colour attribute names, data type, domain; colour per corner;
* material slot names in order; polygon material indices.

Per material:

* name; `blend_method` / `surface_render_method`; `use_backface_culling`; `show_transparent_back`;
* custom properties and their values/types;
* node set (bl_idname, label, location, and for Attribute: attribute name/type; Mix: blend type,
  factor; Math: operation); Principled BSDF input defaults listed in 14.1 plus Metallic, Roughness;
* link set as (from node type, from socket identifier, to node type, to socket identifier).

Per image: name, file path, source, custom properties (`softimage_pic_*`), size for generated ones.

Armature: bone names, parent names, `head_local`, `tail_local`, `length`, `matrix_local`, roll,
`use_connect`; pose bone rotation mode, static location and quaternion.

Animation: Action names; per Action the slots (identifier, display name), layers and strips; every
F-Curve (data path, array index, group, extrapolation, keyframe co, interpolation); which ID each
Action is assigned to.

Evaluated deformation: for skinned files, evaluated world vertex positions at several frames.

### 26.2 Named regression scenarios (from the original's suite, with expected outcomes)

The original suite runs in background Blender with a factory-startup scene. Default import options
used by the suite: emulate flags on, animations on, envelopes on, lights off, cameras off, mesh on,
normals on, materials on, UVs on, vertex colours on, recursive search off, formats
`.pic .png .tga .dds`, PIC conversion off, DXTBZ2 conversion off, overrides on, cursor off, rotate
on, quaternion-to-Euler off, remove negatives off. Default export options: active collection, mesh,
UVs, materials, colours, envelopes, animations, zero root transforms on, both helper meshes off.

Synthetic test files are built from this header and template (values abbreviated):
header `xsi 0101txt 0032`; a frame = `Frame frm-<name> {` + identity `FrameTransformMatrix` with the
given translation + body + `}`; a triangle mesh with one `SI_Material` (diffuse 1,1,1,1; power 50;
specular 1,1,1; emissive 0,0,0; shading 2; ambient 0,0,0) and optional `SI_Texture2D`.

| Test | Scenario | Expected (observed on the original, Blender 5.2) |
|---|---|---|
| `yz_offset` | (a) root at origin with a vertex at XSI (1,2,3); (b) root translated to (1,2,3) with a vertex at its origin | both give Blender world (−1.0, 3.0, 2.0) |
| `chrome` | triangle with texture `reflection3.tga` | Principled Metallic 1.0, Roughness 0.0 |
| `bone_parent_gap` | bones A and B, plain frame G between them, envelopes referencing A and B | armature bone B's parent is A |
| `env_then_anim` | an `SI_EnvelopeList` followed by an `AnimationSet` keyed on frame A | frame A has exactly 1 key block |
| `writer_vcol` | parse a mesh with one colour (1,0,0,1) and colour face (0,0,0), write, re-read | re-read colours [[1,0,0,1]], faces [[0,0,0]] |
| `ex_dupkeys` | child object keyed on location at frames 1 and 10 | exported key frames [1, 10] |
| `ex_siblings` | two keyed siblings, scene at frame 1 | rest Z of both = 0.0 |
| `ex_empty_slot` | mesh with an empty material slot | export succeeds |
| `ex_bone_mesh` | armature with one bone, generate bone mesh | export succeeds |
| `ex_selected` | parent and child both selected, selected-objects mode | frames written `root`, `root/child` |
| `ex_texture` | image texture node whose image path is `C:\Mods\textures\ivtank.tga` | texture written as `ivtank.tga` |
| `ex_skin_pose` | skinned triangle, bone keyed off-rest at the rest frame | rest vertex (0,0,0) exported as (0,0,0) |
| `object_anim` | `mcwing_fly.xsi`, envelopes off, frame 1 | object `jnt17_2` local rotation equals the 18.1 reference |
| `skin_fly` | `mcwing_fly.xsi`, frames 1, 8, 24 | max vertex error vs. the NumPy skinning reference ≈ 0 (relative to model size) |
| `skin_jak` | `jak_kill.xsi`, frames 1, 10, 30 | same |
| `edge_fly`, `edge_jak` | edge-length stretch statistics of Blender vs. reference for the two files | Blender's median/p95 stretch matches the reference's |
| `roundtrip` | `ibnav00.xsi`: import (rotate off) -> export (zero roots off) -> import (rotate off) | all world vertex positions identical (rounded to 3 decimals, sorted) |
| `corpus_src` | every `.xsi` under the BZCC source-art corpus | 101 files, 0 failures, 35 animated, 4 skinned |
| `corpus_demo` | every `.xsi` extracted from the BZ2 demo `data.pak` | 23 files, 0 failures |
| `pak_operator` | operator import from `data.pak` (section 23) | FINISHED; animated objects; textures found; extracted file present |

The independent skinning reference (for `skin_*` and `edge_*`): for each vertex v of the skinned
mesh frame, `S(v) = Σ (wᵢ/100) · W(bᵢ, t) · B(bᵢ)⁻¹ · B(mesh) · v`, divided by Σ (wᵢ/100), where W
uses the 18.1 sampling rules and B the 17.1 bind rule (pose or transform per ancestor); finally
apply C. Compare with Blender's evaluated mesh in world space.

Corpus checker (no Blender): parse every `.xsi`/`.XSI` under a folder with the pure-Python library,
count failures by exception type and message, count skinned/animated documents, tally printed
messages, and report files where any `Frame`, `AnimationSet`, `SI_Light` or `SI_Camera` block
follows an `SI_EnvelopeList`.

### 26.3 Writer parity

* Byte-compare the writer output of the clean-room library with the original's for: every corpus
  file parsed then written (parse -> write); the Appendix A file; exporter output for the synthetic
  scenes above.
* Parse-equivalence: written files re-parse to an equal model (same frames, matrices, meshes,
  materials, keys, envelopes).

### 26.4 Exporter parity

For identical Blender scenes, compare exported files byte for byte (on the same OS; line endings
follow the platform, D-27). Recommended scenes: each corpus file imported with defaults then
exported with defaults; synthetic scenes covering empties, `generate_empty_mesh`,
`generate_bone_mesh`, selected-objects mode, multiple roots, scaled objects, custom-property
materials, empty slots, n-gons, vertex-colour layer named `Col` vs. other active layer, layered
Actions with several slots.

---

## 27. Known quirks and bugs: decisions for the implementer

Recommendation key: **Match** = reproduce for parity; **Fix** = deviate, document the deviation and
cover it with a test; **Either** = no strong preference.

| Id | Quirk in the original | Recommendation |
|---|---|---|
| D-01 | Operator identifiers `import_scene.io_scene_bz2xsi`, `import_scene.io_scene_bz2pak_extract`, `export_scene.io_scene_bz2xsi` and menu texts. In an all-in-one toolkit, keeping them avoids breaking presets/scripts; they may clash if the old add-on is also enabled. | Match identifiers; orchestrator decides on clash policy. |
| D-02 | Bone frames are imported twice: as armature bones and as Empty objects with object animation. A plain import -> export therefore writes each bone frame twice (once under the armature frame as a bone with pose matrix, once in the object hierarchy). | Match on import (tests rely on it); flag the export duplication in user docs. |
| D-03 | Normals: when the normal count equals the vertex count, normals are applied per vertex even if the normal faces index them differently. | Match. |
| D-04 | 128-character budget per header scan and per token, including whitespace and quoted text. | Match by default (keep as a named constant); relaxing only accepts more files. |
| D-05 | No comment syntax. | Match. |
| D-06 | Skipped blocks only recognise braces separated by delimiters (`}}` is not a closing brace). | Match. |
| D-07 | Line numbers do not advance for newlines inside quoted strings. | Match (affects message positions only). |
| D-08 | Only the first parameter of a Frame/Animation/Light/Camera header is used as its name; extra parameters ignored; quotes in header names are kept literally. | Match. |
| D-09 | `SI_Transform` is not understood; a frame without a `FrameTransformMatrix` has no transform and the original importer then fails with an attribute error. The writer simply omits the matrix. | Fix: treat a missing transform as identity on import (no failure). Keep the writer behaviour. |
| D-10 | A material index beyond the material list aborts the import (index error). | Either; recommended Fix: fall back to the default material and print a warning. |
| D-11 | After a parse error inside a material, recovery continues in header-scan mode from the failure point; if that consumes the material's closing brace, the rest of the material list may be cut short. | Match. |
| D-12 | A `{` with no preceding type word crashes with a type error. | Either; recommended Fix: treat as unknown block and skip. |
| D-13 | `SI_Camera` read as position, target, roll, near, far; a field of view (if present) is read as near. | Match. |
| D-14 | Only point lights are imported; other light types are discarded. | Match. |
| D-15 | The name parameter of `Mesh` blocks is discarded on import; the writer always names meshes after their frame. | Match. |
| D-16 | After degenerate faces are dropped, per-face attribute lists are filtered only if their length equals the original face count; otherwise they are used as is and may misalign. | Match. |
| D-17 | Chrome detection removes exactly four trailing characters from the base name before comparing to `reflection3`. | Match. |
| D-18 | DXTBZ2 conversion: alpha decided by an integer-division heuristic that assumes square textures; an existing `.dds` is always reused even if stale or partially written by a failed earlier attempt. | Match (Appendix B). |
| D-19 | Skeleton posing: static pose keeps frame scale; animated pose drops it. | Match. |
| D-20 | The type name inside `Expected <type>, got ...` messages is the converter's internal name. | Either (use `int_float` for the intish converter to match messages exactly). |
| D-21 | Two key blocks of the same type on one frame: appended to the same F-Curves on 4.4+, error on the legacy path. | Match on 4.4+; on legacy, recommended Fix: append to the existing curve. |
| D-22 | Exporter colour layer `Col` is used even if it is point-domain (then indexed by loop index: wrong colours or an index error). | Recommended Fix: if `Col` is point-domain, map each loop to its vertex. Note as deviation. |
| D-23 | Export key frames use round-half-to-even and are dropped if the rounded value falls outside the Action's (float) frame range. | Match. |
| D-24 | Exporter material de-duplication is sensitive to list-vs-tuple types, so an empty-slot default material never merges with a default-valued real material even though the written text is identical. | Either (written values are identical; only the material count differs). Prefer Match for byte parity. |
| D-25 | An empty texture string in a material still enters the textured node path (image search for an empty name, placeholder image). | Either; recommended Fix: treat an empty string as no texture. |
| D-26 | The texture search first probes the raw path relative to the process's working directory. | Match. |
| D-27 | Files are read/written in text mode with the platform default encoding; Windows output uses CRLF; non-ASCII names may fail on some locales. | Match line endings per platform; recommended Fix: read with a tolerant encoding (e.g. Latin-1 fallback). |
| D-28 | Writer name sanitising can create duplicate names (e.g. `a.b` and `a_b`); nothing de-duplicates them. | Match. |
| D-29 | Scale keys import as `scale` F-Curves; the exporter never exports scale. | Match. |
| D-30 | Active-collection export uses only direct members of the active collection and the global viewport-disable flag. | Match. |
| D-31 | A mesh object with zero vertices is treated like an empty (gets the pointer mesh when requested). | Match. |
| D-32 | An exported envelope is written for every bone whose vertex group exists, even with zero weights; the list count includes it. | Match. |
| D-33 | Import vertex groups are named after XSI frame names, while bones use the actual Blender bone names; if Blender alters a bone name (length limit) the group no longer matches. | Match (rare). |
| D-34 | The "multiple armature modifiers" warning can print twice per skinned mesh. | Either. |
| D-35 | `pak_cache_dir` and `output_dir` are used without Blender `//` path expansion. | Recommended Fix: expand `//` with Blender's absolute-path helper. Document. |
| D-36 | Object quaternion keys are not made sign-continuous (bone keys are). Exported quaternions are not made continuous either. | Match. |
| D-37 | Objects of types other than mesh/empty/armature (and everything parented under them) are not exported. | Match. |
| D-38 | UVs are not V-flipped in either direction. | Match. |
| D-39 | Export applies no inverse of C. With `zero_root_transforms` off, the root's Blender orientation (including C from import) is written as is. | Match. |
| D-40 | Material parse failure message always says `mesh None`. | Match or improve wording (console only). |

---

## 28. Release-note / fix-log traceability

Every item below MUST hold in the clean-room build (section references show where it is specified):

| Source | Item | Section |
|---|---|---|
| Fix log 2023-09-05 | Frame traversal is lazy/depth-first (generator) | 7 |
| Fix log 2023-09-05 | Child objects with animation export (no root-only safety check) | 19.3 step 7 |
| Fix log 2023-12-05 | Blender 4.0 Principled socket names; Specular Tint used on import | 14.1 |
| Fix log 2024-04-25 | Blender 4.1 normals API | 13.2, 20.2, 25 |
| v1.0.10 | Layered Actions import and export (4.4+/5.x) | 18.4, 22.1 |
| v1.0.10 | Animation keys written with linear interpolation on import | 18.4 |
| v1.0.10 | Object animation independent of unevaluated `matrix_local` state; correct root conversion for offset roots | 9 step 11, 11.2, 18.3 |
| v1.0.10 | Bones from `SI_FrameBasePoseMatrix` bind transforms; skinned meshes at bind transform; pose bones follow frame world matrices; ancestry across plain frames | 17, 18.2 |
| v1.0.10 | Skinned meshes exported from armature rest pose | 19.3 step 6, 21.2 |
| v1.0.10 | PAK 1-based directory indices; cached/stable asset selector | 3.1.2, 23 |
| v1.0.10 | Envelope list no longer swallows the following block | 5.11, test `env_then_anim` |
| v1.0.10 | Vertex-colour writer output re-readable | 8.6, test `writer_vcol` |
| v1.0.10 | No duplicated animation keys on export | 22.3, test `ex_dupkeys` |
| v1.0.10 | Rest transforms sampled at the rest frame | 19.1, test `ex_siblings` |
| v1.0.10 | No crash on empty material slots / with Generate Bone Mesh | 20.2, 21.5 |
| v1.0.10 | No duplicate child export in Only Selected Objects | 19.2, test `ex_selected` |
| v1.0.10 | Texture references by file name | 20.3, test `ex_texture` |
| v1.0.10 | `reflection3` chrome against current Principled inputs | 14.3, test `chrome` |
| v1.0.10 | No probing of `//SERVER/...` paths; unsaved-blend `//` texture dir ignored; per-import texture cache | 15 |
| v1.0.10 | Blender 5 normal/material API handling | 25 |
| README | PIC decode and PNG copies; DXTBZ2 to DDS; common image formats searched | 15 |
| README | Material override custom properties | 14.4, 20.3 |
| README | Lights and cameras | 16 |
| README | Frame flags `__2`, `__h`, `__c`, `__e` (plus `g`, hp/flame/tractor prefixes) | 12.2 |

---

## 29. Licence, attribution and third-party findings

* **No licence.** The upstream project (`frute94/io_scene_bz2xsi` on GitHub) declares no software
  licence: no licence file, no README statement, no source headers. The fork's own documentation
  (README, `docs/BLENDER_EXTENSION_MIGRATION.md`, release notes v1.0.11, the Extensions manifest
  template and `tools/extension_manifest.py`) explicitly records this as a blocker and refuses to
  assign a licence to inherited code. This is the reason for the clean-room rewrite.
* **Author attribution in metadata:** the add-on metadata's author field is the upstream author's
  e-mail address (a "FruteSoftware" address). The clean-room build MUST NOT copy it; use the
  toolkit's own author line.
* **Manifest template:** names maintainer `GrizzlyOne95` and website
  `https://github.com/GrizzlyOne95/io_scene_bz2xsi`; licence placeholder `SPDX:@LICENSE@`.
* **External references in comments/docs (no code copied from them):** a link to Blender bug
  T45473 (speculation about quaternion interpolation) next to the Quaternions-to-Euler option; the
  "Materials Readme" links to the Blender 2.79 manual page on custom properties.
* **PIC decoder module docstring** (covered by the other spec) says the layout follows documented
  Softimage PIC format and was validated against an original Photoshop plugin shipped with sample
  assets. No third-party code is embedded in the XSI files reviewed here.
* **Branding:** `branding/repo_icon.svg` contains the text "BATTLEZONE", "98 REDUX", "XSI" and
  "XSI IMPORTER" (game trademark text; not runtime, out of scope).
* The importer embeds the DDS/DX10 header structure definitions (public Microsoft format facts, not
  third-party code).
* No other copyright notices, licence texts or vendored third-party code were found in
  `__init__.py`, the XSI library, importer, exporter, docs or tests. The git history available
  locally is a single shallow merge commit by GrizzlyOne95.

---

## Appendix A. Golden example: writer output for a small skinned, animated file

Input (synthetic, accepted by the parser; note the compact `;`/`,` separators and the quoted
envelope names):

```
xsi 0101txt 0032

SI_CoordinateSystem coord {
1;0;1;0;2;5;
}
Frame frm-root {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
Frame frm-skin {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
SI_FrameBasePoseMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
Mesh skin {
3;
0;0;0;,
1;0;0;,
0;1;0;;
1;
3;0,1,2;;
MeshMaterialList {
1;
1;
0;
SI_Material {
1;1;1;1;;
50;
1;1;1;;
0;0;0;;
2;
0;0;0;;
SI_Texture2D {
"tex.tga";
}
}
}
SI_MeshNormals {
3;
0;0;1;,
0;0;1;,
0;0;1;;
1;
0;3;0,1,2;;
}
SI_MeshTextureCoords {
3;
0;0;,
1;0;,
0;1;;
1;
0;3;0,1,2;;
}
SI_MeshVertexColors {
1;
1;0;0;1;;
1;
0;3;0,0,0;;
}
}
}
Frame frm-A {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,1,0,1;;
}
}
}
AnimationSet {
Animation anim-A {
{frm-A}
SI_AnimationKey {
2;
2;
1;3;0,5,0;;,
10;3;0,6,0;;;
}
SI_AnimationKey {
0;
1;
1;4;1,0,0,0;;;
}
}
}
SI_EnvelopeList {
1;
SI_Envelope {
"frm-skin";
"frm-A";
2;
0;100.0;,
1;50;;
}
}
```

Writer output after parse -> write (indentation is TAB characters, one per depth level; every line
ends with a single line feed on POSIX):

```
xsi 0101txt 0032

SI_CoordinateSystem coord {
	1;
	0;
	1;
	0;
	2;
	5;
}

Frame frm-root {
	FrameTransformMatrix {
		1.000000,0.000000,0.000000,0.000000,
		0.000000,1.000000,0.000000,0.000000,
		0.000000,0.000000,1.000000,0.000000,
		0.000000,0.000000,0.000000,1.000000;;
	}
	Frame frm-skin {
		FrameTransformMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,0.000000,0.000000,1.000000;;
		}
		SI_FrameBasePoseMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,0.000000,0.000000,1.000000;;
		}
		Mesh skin {
			3;
			0.000000;0.000000;0.000000;,
			1.000000;0.000000;0.000000;,
			0.000000;1.000000;0.000000;;
			1;
			3;0,1,2;;
			MeshMaterialList {
				1;
				1;
				0;
				SI_Material {
					1.000000;1.000000;1.000000;1.000000;;
					50.000000;
					1.000000;1.000000;1.000000;;
					0.000000;0.000000;0.000000;;
					2;
					0.000000;0.000000;0.000000;;
					SI_Texture2D {
						"tex.tga";
					}
				}
			}
			SI_MeshNormals {
				3;
				0.000000;0.000000;1.000000;,
				0.000000;0.000000;1.000000;,
				0.000000;0.000000;1.000000;;
				1;
				0;3;0,1,2;;
			}
			SI_MeshTextureCoords {
				3;
				0.000000;0.000000;,
				1.000000;0.000000;,
				0.000000;1.000000;;
				1;
				0;3;0,1,2;;
			}
			SI_MeshVertexColors {
				1;
				1.000000;0.000000;0.000000;1.000000;;
				1;
				0;3;0,0,0;;
			}
		}
	}
	Frame frm-A {
		FrameTransformMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,1.000000,0.000000,1.000000;;
		}
	}
}

AnimationSet {
	Animation anim-A {
		{frm-A}
		SI_AnimationKey {
			2;
			2;
			1;3;0.000000;5.000000;0.000000;;,
			10;3;0.000000;6.000000;0.000000;;;
		}
		SI_AnimationKey {
			0;
			1;
			1;4;1.000000;0.000000;0.000000;0.000000;;;
		}
	}
}

SI_EnvelopeList {
	1;
	SI_Envelope {
		"frm-skin";
		"frm-A";
		2;
		0;100.000000;,
		1;50.000000;;
	}
}
```

Observed Blender result of importing the input above as `in.xsi` with all import options at their
defaults except lights and cameras on (Blender 5.2.6):

* Armature object `in.xsi` (root, active, no rotation mode change), armature data `in.xsi`, one bone
  `A`: no parent, head (0, 1, 0), length 1.0 (no child frames, no parent bone).
* Empty `root` (Arrows, 0.1) parented to the armature; mesh object `skin` parented to the armature
  with an Armature modifier named `Armature` and one vertex group `A` (vertex 0 weight 1.0,
  vertex 1 weight 0.5); Empty `A` parented to `root`, rotation mode `QUATERNION`.
* Mesh `skin`: 1 polygon, custom normals, UV layer `UVMap`, colour attribute `Col` (float colour,
  face corner), material slot `skin 0`.
* Material `skin 0`: blend `BLEND` (render method `BLENDED`), backface culling on, transparent back
  off; nodes: Principled BSDF (−200, 100), Material Output (200, 100), Attribute (−640, 320),
  Image Texture labelled `tex.tga` (−640, 0), Mix (Legacy) (−320, 0), Math (−320, −320); links:
  BSDF -> Surface; Image Alpha -> Math second input; Attribute Color -> Mix Color1; Attribute Alpha
  -> Math first input; Image Color -> Mix Color2; Mix Color -> Base Color; Math Value -> Alpha.
  Custom properties: diffuse [1,1,1,1], hardness 50.0, specular [1,1,1], ambient [0,0,0],
  emissive [0,0,0], shading_type 2, texture `tex.tga`.
* Image `tex.tga` (placeholder, file path `tex.tga`).
* Action `anim-A` on Empty `A` (slot `OBA`): location[0] (1,0)(10,0); location[1] (1,5)(10,6);
  location[2] (1,0)(10,0); rotation_quaternion[0..3] one key each at frame 1: 1, 0, 0, 0. All
  linear, constant extrapolation.
* Action `Skeleton Animations` on the armature (slot `OBin.xsi`): `pose.bones["A"].location` keys
  at 1 and 10 with Y = 4.0 and 5.0 (X, Z = 0); `pose.bones["A"].rotation_quaternion` (1,0,0,0) at
  1 and 10.
* Scene frame range 1 – 10.

Exporting that scene with default export options produces this frame structure (D-02 visible):

```
Frame frm-in_xsi            (armature object; identity transform because it is the root)
	Frame frm-A               (bone: FrameTransformMatrix + SI_FrameBasePoseMatrix)
	Frame frm-root            (empty)
		Frame frm-A           (the bone's Empty object)
	Frame frm-skin            (mesh: transform + pose, Mesh, material, normals, UVs, colours)
AnimationSet: two Animation blocks both named anim-A (one from the bone, one from the Empty)
SI_EnvelopeList: one envelope frm-skin / frm-A
```

---

## Appendix B. DXTBZ2 to DDS conversion as performed by the importer

This is what the importer does; the separate texture-format specification may describe the format
in more depth. All integers little-endian.

1. Output path = input path with its extension replaced by `.dds`, same folder. If that file already
   exists, use it without reading the input (D-18).
2. Read a 24-byte input header: signed 32-bit signature; signed 32-bit DXT level; four unsigned bytes
   (a 1×1 colour R, G, B, A); signed 32-bit mip count; signed 32-bit base height; signed 32-bit base
   width. Then read one unsigned 32-bit value `size` (bytes of the first mip level). Total 28 bytes
   consumed. (A short file leaves missing fields as zero.)
3. If height ≤ 0 or width ≤ 0: conversion fails (no output written).
4. has_alpha = (size integer-divided by height) == height.
5. Write: the 4 bytes `DDS `; a 124-byte DDS header:
   * size 124; flags 0x1007 (caps | height | width | pixel format); height; width; pitch/linear
     size 0; depth 0; mip-map count = input mip count; 11 reserved zero words;
   * pixel format (32 bytes): size 32; flags 0x4 (FourCC), plus 0x1 (alpha pixels) if has_alpha;
     FourCC = the four ASCII bytes `DX10`; bit count and four masks 0;
   * caps 0x1000 (texture); caps2, caps3, caps4 and the last reserved word 0;
   then a 20-byte DX10 extension header: DXGI format 77 (BC3 UNORM) if has_alpha else 71 (BC1
   UNORM); resource dimension 3 (2-D texture); misc flag 0; array size 1; misc flags 2 = 0;
   then every remaining input byte after the first 28, unchanged.
6. Any exception during reading/writing makes the conversion "fail" (a partially written `.dds` may
   remain and will be reused next time, D-18). On failure the importer falls back to the `.dxtbz2`
   path for Blender's image loader.

---

## Appendix C. Default values and numeric constants

| Name | Value | Used in |
|---|---|---|
| Default diffuse | (0.7, 0.7, 0.7, 1.0) | missing/invalid materials, exporter defaults |
| Default specular | (0.35, 0.35, 0.35) | same |
| Default emissive | (0.0, 0.0, 0.0) | same |
| Default ambient | (0.5, 0.5, 0.5) | same |
| Default hardness | 200.0 | same |
| Default shading type | 2 | same |
| Default texture | none | same |
| Default light colour | (1, 1, 1) | point light without colour (library default) |
| Camera defaults (library) | roll 0, near 0.001, far 1000 | only when constructed without values |
| Unnamed frame name | `unnamed` | 4.6, 5.3 |
| Token / header budget | 128 characters | 4.3 |
| Duplicate-rename attempts | 9999 | 5.3 |
| Root conversion C | Euler XYZ (90°, 0°, 180°) | 11.2 |
| Empty display size | 0.1 (Arrows) | 12.1 |
| Glow emission strength | 7.0 (else 1.0) | 12.2, 14.1 |
| Specular IOR Level | 0.5 | 14.1 |
| Fallback specular tint | (0.5, 0.5, 0.5) | 14.1 |
| Node column spacing | 320 | 14.2 |
| Bone min length threshold | 1e-4; fallback 0.5 × parent length or 1.0 | 17.2 |
| Export scale epsilon | 1e-4 | 19.3 |
| Pointer mesh scale | 0.05, tip 7 × scale | 21.4 |
| Bone mesh proportions | radius 0.125 L, base 0.20 L, alpha 0.80 | 21.5 |
| Weight scale | XSI percent = Blender weight × 100 | 17.4, 21.2 |
| Coordinate-system block | values 1, 0, 1, 0, 2, 5 | 8.3 |
| File header | `xsi 0101txt 0032` | 5.2, 8.3 |
| Float output format | six decimals, fixed point | 8.1 |
| PAK cache root | `<temp>/io_scene_bz2xsi/pak_cache/<name>_<size>_<int mtime>` | 23 |
| PAK completion marker | `.io_scene_bz2xsi_pak_complete` containing `<size>:<int mtime>` | 23 |
| Default texture formats | `.pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2` | 3.1 |
| Always-added formats | `.dds`, `.dxtbz2` | 15.1 |
| Custom property names (materials) | `diffuse`, `hardness`, `specular`, `ambient`, `emissive`, `shading_type`, `texture` | 14.4, 20.3 |
| Custom property names (images) | `softimage_pic_source`, `softimage_pic_png`, `softimage_pic_format` (value `Softimage PIC`) | 15.5 |
| Created names | armature = XSI file base name; object/mesh = frame name; material = `<frame> <i>`; object Action = `anim-<frame>`; skeleton Action = `Skeleton Animations`; modifier = `Armature`; UV layer = Blender default `UVMap`; colour attribute = `Col`; vertex group = bone frame name; look-at empty = `<camera> (Look-At Constraint)` | 9–18 |

End of specification.
