# Shared helper specification — PAK archives, Softimage PIC, DXTBZ2→DDS, BC4/BC5 DDS decoding, texture lookup, MSH decode validator

Clean-room behavioural specification. It describes what the two original Blender add-ons
(`io_scene_bz2xsi`, `io_scene_bz2msh`) observably do in their shared helper areas. It contains no
original source, no pseudo-code and no copied comments. Where the two add-ons differ, both
behaviours are given and the difference is called out with **DIFF**. Where the original behaviour
looks accidental, it is called out with **QUIRK**; the implementer must reproduce it for parity
unless the caller decides otherwise (decisions needed are collected in §11).

Notation: `u8`, `u16`, `u32`, `i32` = unsigned/signed integers of that bit width. `LE` = little
endian, `BE` = big endian. Offsets are byte offsets from the start of the file unless stated.
"Casefold compare" means Unicode case-folded, case-insensitive comparison.

---

## 1. Scope and where each helper is used

| Area | XSI add-on | MSH add-on |
|---|---|---|
| PAK archive reader / extractor | yes (directory index **1-based**, correct) | yes (directory index **0-based**, wrong — see §2.4) |
| PAK asset enum in the import dialog | yes, cached per file path + mtime | yes, uncached (re-reads PAK every call) |
| PAK cache directory + completion marker | yes | yes (identical, same folder names) |
| "Extract PAK" operator | yes | yes (different bl_idname and menu text) |
| Softimage PIC decoder | yes | yes (byte-identical module in both) |
| PIC → Blender image / PNG cache | yes | yes (identical behaviour) |
| DXTBZ2 → DDS conversion | yes | yes (identical output bytes; exception scope differs trivially) |
| BC4/BC5 DDS software decoder | **no** | yes |
| `.material` file reader (BZ2R/BZCC) | **no** | yes |
| Texture file lookup | yes (one algorithm) | yes (a **different** algorithm) |
| MSH decode validator CLI | — | yes (developer tool, not packaged) |

Runtime dependencies: Python standard library; Blender `bpy` / `bpy_extras.image_utils` for the
image glue; **NumPy** for the BC4/BC5 decoder only (Blender's bundled NumPy; nothing is installed
at runtime).

---

## 2. Battlezone II PAK archive format and reader

### 2.1 File layout

No compression and no encryption anywhere in the format. All integers little endian.

**Header (24 bytes at offset 0)**

| Offset | Type | Meaning | Validation |
|---|---|---|---|
| 0 | 4 bytes | Magic, ASCII `DOCP` (`44 4F 43 50`) | must match exactly |
| 4 | u32 LE | Version | must equal 1 |
| 8 | u32 LE | Directory count `D` | — |
| 12 | u32 LE | Directory table offset (absolute) | must be ≤ file length |
| 16 | u32 LE | File count `F` | — |
| 20 | u32 LE | File table offset (absolute) | must be ≤ file length |

**Directory table** — starts at the directory table offset; `D` records packed back to back, no
alignment, no terminator:

| Field | Type | Meaning |
|---|---|---|
| length | u8 | number of name bytes `L` (0–255) |
| name | `L` bytes | directory path, ASCII, **no** NUL terminator; may itself contain backslashes (e.g. `objects\ISDF\people\rifle\cockpit`) |

**File table** — starts at the file table offset; `F` records packed back to back (record size
13 + name length):

| Field | Type | Meaning |
|---|---|---|
| directory index | u32 LE | **1-based** index into the directory table; 0 = archive root (no directory) |
| name length | u8 | `N` |
| name | `N` bytes | file name, ASCII, no NUL terminator |
| data offset | u32 LE | absolute offset of the file's bytes in the PAK |
| data size | u32 LE | number of bytes; data is stored raw (uncompressed) |

Name encoding: strict ASCII decode. A non-ASCII byte raises a text-decoding error (not the PAK
format error type) — **QUIRK**, see §2.6.

### 2.2 Reading procedure

1. Open the file, read the first 24 bytes. If fewer than 24 bytes or the magic differs → PAK
   format error with message `Invalid Battlezone II PAK header`.
2. Decode the five header integers. If version ≠ 1 → PAK format error `Unsupported PAK version <n>`
   (decimal `<n>`).
3. Read the **entire** file into memory (the 24 header bytes + the rest).
4. If directory table offset > total length **or** file table offset > total length → PAK format
   error `PAK table offsets exceed file size`. (Offset exactly equal to the length is accepted.)
5. Parse `D` directory records in order into an ordered list of strings.
6. Parse `F` file records in order into an ordered list of entries
   (directory index, name, data offset, data size).
7. Build a lookup map from each entry's *archive path* (§2.3) to the entry. When two entries
   produce the same archive path, the **later** entry wins in the map (the entry list still
   contains both).

Reads beyond the end of the in-memory buffer while parsing tables are not range-checked:
reading a `u8` past the end raises an index error; reading a `u32` that is partly or wholly past
the end silently yields the integer formed from the available bytes (0 if none); a name slice past
the end is silently shortened. **QUIRK** — reproduce or document as intentional hardening (§11).

### 2.3 Archive path of an entry

The archive path uses a **backslash** separator on every platform.

* **XSI copy (correct):** if `1 ≤ directory index ≤ D` and that directory string (at list
  position index−1) is non-empty → `<directory>\<name>`; otherwise just `<name>`.
* **MSH copy (DIFF / bug):** if `0 ≤ directory index < D` and the directory string at list
  position *index* (no −1) is non-empty → `<directory>\<name>`; otherwise `<name>`.

Consequence of the MSH rule on real archives: root files (index 0) are filed under the *first*
directory, every other file is filed under the directory *after* its real one, and files of the
last directory end up at the archive root. The XSI release notes (v1.0.10) record "Fixes the PAK
file table's 1-based directory indices so extracted files land in the correct folders"; the MSH
copy never received that fix.

### 2.4 Operations offered by the reader

**List paths (optional extension filter).** Returns the archive paths of all entries in file-table
order (duplicates kept). With a filter string, keeps only paths whose casefolded form ends with the
casefolded filter (e.g. `.xsi`, `.msh`). No sorting.

**Resolve an entry from a user-supplied path.**
1. Normalise: replace `/` with `\`, strip leading and trailing `\`.
2. Exact (case-sensitive) lookup in the path map → return it.
3. Otherwise collect map entries where the casefolded archive path equals the casefolded
   normalised input **or** the casefolded bare entry *name* equals it. (Each distinct archive path
   is considered once, because the scan is over the de-duplicated map.)
4. Exactly one match → return it. None → PAK format error `Archive entry not found: <input>`.
   More than one → PAK format error `Archive path is ambiguous: <input>` (`<input>` is the
   original, un-normalised argument).

**Safe relative output path** (used by both extract operations), from an archive path:
1. Replace `/` with `\`, strip leading/trailing `\`, split on `\`.
2. Drop empty parts and `.` parts.
3. If any remaining part is exactly `..` → PAK format error `Archive path contains parent traversal`.
4. Join the parts with the host OS separator. No parts → empty string.
   (Drive-letter parts such as `C:` are **not** rejected — **QUIRK**.)

**Extract one entry** (path, output root, overwrite flag default *false*):
1. Resolve the entry (rules above). Output path = output root joined with the safe relative path
   of the entry's archive path.
2. Create the output file's parent directory tree (exist-ok). (No guard for an empty parent; see
   §2.6.)
3. Write the file **only if** overwrite is true, or the output file does not exist, or its current
   size ≠ entry size. Writing = open the PAK, seek to data offset, read `size` bytes (a short read
   at EOF silently writes fewer bytes), write them raw.
4. Return the output path.

**Extract all** (output root, overwrite flag default *false*): opens the PAK once; for every entry
in file-table order computes the output path as above, creates the parent directory if the parent
is non-empty, applies the same write condition, and appends the output path to the returned list
(one item per entry, duplicates included). With overwrite true, a later duplicate entry overwrites
an earlier one on disk.

### 2.5 Cache directory and "already extracted" marker

Identical in both copies (both use the folder/marker names containing `io_scene_bz2xsi`, even in
the MSH add-on).

* **Default cache directory** for a PAK:
  `<system temp dir>/io_scene_bz2xsi/pak_cache/<key>` where `<key>` =
  `<PAK basename incl. extension>_<file size in bytes>_<integer part of mtime>`.
  System temp dir = Python's standard temporary-directory lookup.
* **Ensure extracted** (PAK path, optional output root):
  1. If no output root given, use the default cache directory.
  2. Read the archive (always — even when the cache is valid).
  3. Marker file = `<output root>/.io_scene_bz2xsi_pak_complete`.
     Expected marker text = `<file size>:<integer mtime>` (decimal, colon, no newline).
  4. If the marker is missing, or its contents with surrounding whitespace stripped differ from the
     expected text: create the output root (exist-ok), **extract all with overwrite = true**, then
     write the expected text to the marker (UTF-8, no trailing newline).
  5. Return the archive object and the output root.

**QUIRKS:**
* A user-supplied cache directory shared by two different PAKs: the marker holds only
  size+mtime, so a second PAK with identical size and mtime is wrongly considered extracted;
  otherwise switching PAKs re-extracts every time (each run overwrites the marker).
* Both add-ons, if installed together, share the same default cache folder and marker for the same
  PAK, yet the MSH copy files entries under different paths (§2.3). Whichever add-on extracts first
  defines the cache tree; the other only adds/re-writes the single asset it imports.

### 2.6 Error behaviour summary

| Condition | Result |
|---|---|
| Short header / bad magic | PAK format error `Invalid Battlezone II PAK header` |
| Version ≠ 1 | PAK format error `Unsupported PAK version <n>` |
| Table offset > file length | PAK format error `PAK table offsets exceed file size` |
| Non-ASCII directory or file name | text decoding error (not the PAK error type) |
| Table runs past EOF | index error for a u8, silent truncation for u32/name |
| Entry not found / ambiguous | PAK format error (messages in §2.4) |
| `..` in an archive path at extract time | PAK format error `Archive path contains parent traversal` |
| Data offset/size past EOF | silently writes a short (possibly empty) file |
| Extract-one when output root is empty and entry is at the root | OS error from creating a directory with an empty name |

The PAK format error type is a dedicated exception class; its message string is what Blender
shows in the enum item / error report.

---

## 3. PAK integration in the import operators

### 3.1 Import operator file filter and extra properties

Both import operators accept either the model file or a `.pak`:

| | XSI importer | MSH importer |
|---|---|---|
| bl_idname | `import_scene.io_scene_bz2xsi` | `import_scene.io_scene_bz2msh` |
| `filter_glob` (hidden) | `*.xsi;*.pak` | `*.msh;*.pak` |
| `filename_ext` | `.xsi` | `.msh` |

Properties added for PAK use (both are excluded from the keywords passed to the importer):

| Identifier | Type | Label (name) | Description | Default / items |
|---|---|---|---|---|
| `pak_xsi_path` (XSI) / `pak_msh_path` (MSH) | Enum (dynamic items callback) | `Archive Asset` | `XSI asset inside the selected PAK archive` / `MSH asset inside the selected PAK archive` | items from §3.2; no explicit default |
| `pak_cache_dir` | String, subtype `DIR_PATH` | `PAK Cache` | `Optional directory used to cache extracted PAK contents` | `""` |

### 3.2 Archive asset enum items (dynamic)

Item tuples are `(identifier, name, description)`; for assets identifier = name = archive path
(backslash separated), description empty.

| Situation | Items returned |
|---|---|
| Operator `filepath` empty, not ending in `.pak` (casefold), or file does not exist | single item `("", "Select a .pak file", "")` |
| PAK reads OK and contains matching assets | one item per archive path ending in `.xsi` / `.msh` (casefold), file-table order, duplicates kept |
| PAK reads OK, no matching asset | `("", "No .xsi assets in archive", "")` / `("", "No .msh assets in archive", "")` |
| Any exception while reading | `("", "PAK read failed: <exception message>", "")` |

**DIFF — caching:**
* XSI: module-level cache of the last result keyed by `(filepath, os mtime as float)`. If the key
  is unchanged, the cached list object is returned (the PAK is not re-read). The "Select a .pak
  file" case resets the cache key and stores/returns that one-item list. Purpose: Blender needs the
  item strings kept alive by Python, and the callback runs on every redraw.
* MSH: no cache; the PAK is fully re-read on every callback invocation and a fresh list is returned
  (risk of Blender showing garbled enum text, and slow on large PAKs).

### 3.3 Dialog layout (draw) — PAK part

When the operator's `filepath` ends with `.pak` (casefold), the very first thing drawn is a box
containing: a label `PAK Asset Selection` with icon `PACKAGE`, then the asset enum property, then
`pak_cache_dir`; followed by a separator outside the box. Otherwise nothing PAK-related is drawn.
(Remaining dialog layout belongs to the importer specs.)

### 3.4 Execute — PAK path

When `filepath` ends with `.pak` (casefold):
1. If the selected asset identifier is empty → report `{'ERROR'}` with
   `Select an XSI asset inside the PAK archive` / `Select an MSH asset inside the PAK archive`
   and return `{'CANCELLED'}`.
2. Cache root = `pak_cache_dir` with surrounding whitespace stripped; empty → use the default
   cache directory (§2.5).
3. Ensure extracted (§2.5), then extract the selected entry to the cache root with overwrite =
   false (§2.4).
4. Override the importer keywords: `filepath` = extracted file path; `find_textures` = **true**
   (forces recursive texture search regardless of the checkbox); add `texture_search_root` = cache
   root (not an operator property; consumed by the texture lookup, §8).
5. Call the importer as usual (MSH also passes its multi-select list as before).

No try/except: any PAK error propagates to Blender as an operator Python error.

### 3.5 "Extract PAK" operator

| | XSI add-on | MSH add-on |
|---|---|---|
| bl_idname | `import_scene.io_scene_bz2pak_extract` | `import_scene.io_scene_bz2pak_extract_msh` |
| bl_label | `Extract PAK` | `Extract PAK` |
| Tooltip / description | `Extract Battlezone II PAK archive` | `Extract Battlezone II PAK archive` |
| bl_options | `{'PRESET'}` | `{'PRESET'}` |
| Base | file-browser import helper (gives `filepath`) | same |
| `filename_ext` | `.pak` | `.pak` |
| `filter_glob` | String `*.pak`, hidden | same |
| Import-menu text | `BZ2 PAK Extract (.pak)` | `Battlezone II PAK Extractor (.pak)` |

Property: `output_dir` — String, subtype `DIR_PATH`, name `Output Directory`, description
`Directory to extract the archive contents into`, default `""`.

Draw: only the `output_dir` property.

Execute:
1. Output dir = `output_dir` stripped; if empty → `<folder of the PAK>/<PAK file name without
   extension>`.
2. Read the archive, extract all with overwrite = **true** (directories created as needed).
3. Report `{'INFO'}` `Extracted <number of file-table entries> files to <output dir>`; return
   `{'FINISHED'}`. Errors propagate (no handling).

### 3.6 Menu placement (File ▸ Import, `TOPBAR_MT_file_import`)

Each add-on appends one menu function that adds, in this order:
* XSI: importer with text `BZ2 XSI / PAK (.xsi, .pak)`, then extractor with text
  `BZ2 PAK Extract (.pak)`. (Its export menu entry `BZ2 XSI (.xsi)` is outside this spec.)
* MSH: importer with text `BZ2 MSH / PAK (.msh, .pak)`, then extractor with text
  `Battlezone II PAK Extractor (.pak)`.

---

## 4. Softimage PIC decoder (identical in both add-ons)

### 4.1 File layout (all multi-byte integers **big endian**)

**Header — 104 bytes**

| Offset | Size | Meaning | Use |
|---|---|---|---|
| 0 | u32 BE | magic | must be in the inclusive range `0x5380F634`–`0x5380F645` |
| 4 | 4 | version (a float in the format) | skipped |
| 8 | 80 | comment | skipped |
| 88 | 4 | ASCII `PICT` | must match |
| 92 | u16 BE | width | — |
| 94 | u16 BE | height | — |
| 96 | 4 | aspect ratio | skipped |
| 100 | 2 | fields | skipped |
| 102 | 2 | padding | skipped |

**Channel packet list** — from offset 104, 4-byte records, read until one has `chained == 0`
(that record is still used):

| Byte | Meaning |
|---|---|
| 0 | chained flag (non-zero = another packet record follows) |
| 1 | bits per channel (only 8 supported) |
| 2 | type; **low nibble** = compression (0 raw, 1 pure run-length, 2 mixed run-length); high nibble ignored |
| 3 | channel mask: `0x80` red, `0x40` green, `0x20` blue, `0x10` alpha (other bits ignored) |

After the packet list come the scanlines.

### 4.2 Validation order and errors (all raise the PIC error type)

1. Any short read anywhere → `Unexpected end of file`.
2. Magic out of range → `Invalid Softimage PIC magic`.
3. Missing `PICT` → `Missing PICT section`.
4. (Packet list is read.) Width = 0 or height = 0 → `Invalid image dimensions`.
5. Per packet, checked lazily when first decoded (i.e. at the first scanline): mask selects no
   R/G/B/A bit → `Unsupported channel mask`; bits ≠ 8 →
   `Only 8-bit Softimage PIC channels are supported`; compression nibble not 0/1/2 →
   `Unsupported Softimage PIC compression type`.
6. Mixed RLE overruns → `Mixed RLE repeat overruns scanline` / `Mixed RLE raw overruns scanline`.

### 4.3 Output buffer

* RGBA, 8 bits per channel, 4 bytes per pixel, `width × height × 4` bytes.
* Initialised to R=G=B=0, A=255 for every pixel (so channels not present in any packet stay 0,
  alpha stays opaque).
* `has_alpha` = true iff any packet's mask has the alpha bit.
* **Orientation:** the file stores scanlines top row first. The first scanline decoded is written
  to the *last* row of the buffer, the next to the row above, etc. The returned buffer is therefore
  **bottom row first** (Blender's pixel order), rows left→right.

### 4.4 Scanline decoding

For each file scanline (top to bottom), for each packet in list order, decode exactly `width`
pixels for that packet's channels. The channels of a packet are always handled in the fixed order
R, G, B, A (whichever are present in its mask); each "value" below is one byte per present channel
in that order.

* **Raw (0):** for each of the `width` pixels, read one byte per present channel.
* **Pure run-length (1):** repeat until `width` pixels are filled: read count byte `c`; clamp
  `c` to the pixels remaining; read one value (byte per channel); write it to the next `c` pixels.
  A count of 0 consumes its value bytes and makes no progress (**QUIRK**: no error).
* **Mixed run-length (2):** repeat until filled: read count byte `c`.
  * `c ≥ 128` (run): if `c == 128`, read a u16 BE as the run length; else run length = `c − 127`
    (129→2 … 255→128). If run length would pass the end of the scanline → error. Read one value,
    write it run-length times. (A u16 length of 0 makes no progress — **QUIRK**.)
  * `c < 128` (literal): `c + 1` pixels follow; error if that passes the end of the scanline; for
    each, read one value.

### 4.5 Returned result

Width, height, `has_alpha`, and the RGBA byte buffer (bottom-up).

### 4.6 PNG companion path

For a PIC path, the PNG path is the same path with its last extension replaced by `.png`
(same folder, same stem; `foo.PIC` → `foo.png`).

### 4.7 Attribution text in the original

The module's docstring states the format details are based on "the documented Softimage PIC
layout" and were "validated against the original Photoshop plugin bundled with the sample assets".
No third-party code, no licence text.

---

## 5. PIC → Blender image (identical in XSI and MSH importers)

Option `convert_pic_textures` (see §9). Given a resolved, existing `.pic` path `P` (exact string
as resolved):

1. **PNG reuse:** if the option is on and the PNG companion of `P` exists and its mtime ≥ mtime of
   `P`: load the PNG through Blender's image loader (no placeholder, reuse an already-loaded image
   with the same file path), set custom properties (below, including `softimage_pic_png`), return.
2. **Reuse in session:** otherwise, if any image in `bpy.data.images` has custom property
   `softimage_pic_source` equal to `P` (exact string), return the first such image.
3. **Decode:** decode `P` (§4). Create a new generated image named `<basename of P>` (e.g.
   `bitmap.pic`), size width × height, `alpha` = `has_alpha`. Set `alpha_mode` = `CHANNEL_PACKED`.
   Fill pixels with every byte divided by 255.0 (bottom-up order as decoded). Set custom properties
   `softimage_pic_source` = `P`, `softimage_pic_format` = `Softimage PIC`.
4. If the option is on: set the image's raw file path to the PNG companion path, file format
   `PNG`, save it (writes the PNG next to the PIC — inside the PAK cache when importing from a PAK);
   **remove** the generated image; load the PNG from disk via Blender's loader (no placeholder,
   reuse existing); set `softimage_pic_source` = `P`, `softimage_pic_png` = PNG path,
   `softimage_pic_format` = `Softimage PIC` on it. The final image's name is Blender's choice for
   the PNG (normally `<stem>.png`).
5. Return the image. When the option is off, the returned image is the in-memory generated image —
   **not packed and not saved** (**QUIRK**: lost when the .blend is reloaded).

Decode errors propagate (no handling here).

---

## 6. DXTBZ2 → DDS conversion (identical bytes in both importers)

### 6.1 DXTBZ2 input layout (native/little endian)

| Offset | Type | Meaning | Used |
|---|---|---|---|
| 0 | i32 | signature | ignored |
| 4 | i32 | DXT level | ignored |
| 8 | u8 ×4 | 1×1 average colour R, G, B, A | ignored |
| 12 | i32 | mip count | → DDS mip count |
| 16 | i32 | base **height** | → DDS height |
| 20 | i32 | base **width** | → DDS width |
| 24 | u32 | byte size of the top-level mip | used for the alpha heuristic |
| 28 … EOF | bytes | texel payload | copied verbatim |

A short file leaves missing fields as zero.

### 6.2 Procedure

1. Target = source path with its last extension replaced by `.dds` (same folder). If the target
   **already exists, return it without checking or rewriting it** (stale or foreign files are
   trusted).
2. Read the 24-byte header and the u32 size. If height ≤ 0 or width ≤ 0 → return "no result".
3. **Alpha heuristic (QUIRK, must be reproduced):** `has_alpha` = (size integer-divided by height)
   == height. This is right only for square textures: BC3 (w·h bytes) on a square → alpha;
   BC1 (w·h/2 bytes) on a square → no alpha; a 2:1 BC1 texture is misread as alpha/BC3; a non-square
   BC3 texture is misread as BC1.
4. Write the target:
   * bytes 0–3: `DDS `
   * 124-byte `DDS_HEADER` (all u32 LE; every field not listed is 0):

     | Header offset | Field | Value |
     |---|---|---|
     | 0 | size | 124 |
     | 4 | flags | `0x1007` (CAPS 0x1, HEIGHT 0x2, WIDTH 0x4, PIXELFORMAT 0x1000) — **no** MIPMAPCOUNT / LINEARSIZE flag |
     | 8 | height | base height |
     | 12 | width | base width |
     | 16 | pitch/linear size | 0 |
     | 20 | depth | 0 |
     | 24 | mip map count | DXTBZ2 mip count (bit pattern of the i32) |
     | 28–71 | reserved ×11 | 0 |
     | 72 | pixel-format size | 32 |
     | 76 | pixel-format flags | `0x4` (FOURCC), plus `0x1` (ALPHAPIXELS) when `has_alpha` |
     | 80 | FourCC | ASCII `DX10` |
     | 84–103 | RGB bit count, R/G/B/A masks | 0 |
     | 104 | caps | `0x1000` (TEXTURE) — no COMPLEX/MIPMAP bits |
     | 108–123 | caps2, caps3, caps4, reserved2 | 0 |

   * 20-byte DX10 extension header (u32 LE): DXGI format = **77** (BC3_UNORM) if `has_alpha` else
     **71** (BC1_UNORM); resource dimension = 3 (TEXTURE2D); misc flag = 0; array size = 1;
     misc flags 2 = 0.
   * then every byte of the source from offset 28 to EOF, unchanged (mip chain not interpreted;
     any per-mip size fields in the source, if present, are copied as-is).
   Total header = 148 bytes; output length = 148 + (source length − 28).
5. Return the target path. Any exception during steps 2–4 → "no result" (XSI catches ordinary
   exceptions; MSH uses a catch-all). A partially written `.dds` can be left behind and will be
   trusted next time (step 1).

The resulting `.dds` is then loaded with Blender's normal image loader (name `<stem>.dds`).

---

## 7. BC4/BC5 DDS software decoder (MSH add-on only)

Blender loads BC4/BC5 DDS files as empty 0×0 images; BZCC/BZ2 Redux normal maps are BC5_SNORM.

### 7.1 Format detection (from the first 148 bytes of the file)

* Fewer than 128 bytes, or bytes 0–3 ≠ `DDS ` → not BC4/BC5.
* FourCC = bytes 84–87 (pixel-format FourCC).
  * If FourCC = `DX10`: need ≥ 148 bytes, else not BC4/BC5; DXGI format = u32 LE at 128.
  * DXGI table: 79 → 1 channel unsigned; 80 → 1 unsigned; 81 → 1 **signed**; 82 → 2 unsigned;
    83 → 2 unsigned; 84 → 2 **signed** (BC5_SNORM). Anything else → not BC4/BC5.
  * FourCC table: `ATI1` → 1 unsigned; `BC4U` → 1 unsigned; `BC4S` → 1 signed; `ATI2` → 2 unsigned;
    `BC5U` → 2 unsigned; `BC5S` → 2 signed. Anything else → not BC4/BC5.
* Not BC4/BC5 → decoder returns "none".

### 7.2 Data extraction

* Height = u32 LE at 12, width = u32 LE at 16.
* Data starts at 148 if FourCC is `DX10`, else 128.
* Blocks: `bw = max(1, ceil(width/4))`, `bh = max(1, ceil(height/4))`; block size = 8 bytes per
  channel (BC4 8, BC5 16); read exactly `bw·bh` blocks of the **top mip only**, in row-major block
  order. Too little data → a value error (caller treats as failure).
* BC5 block: first 8 bytes = channel 1 (X/red), next 8 = channel 2 (Y/green).

### 7.3 Single-channel (BC4-style) block decode, per 8-byte block

* Endpoints: byte 0 = e0, byte 1 = e1.
  * Unsigned: value = byte / 255.
  * Signed: byte reinterpreted as two's-complement i8, then clamped to ≥ −127, then / 127
    (so −128 and −127 both give −1.0).
* Palette (8 entries, indices 0–7), computed in 32-bit float:
  * If e0 > e1 (compared **after** normalisation/clamping — **QUIRK**: for signed raw −127 vs
    −128 this is "equal", so the 6-entry mode is used where hardware would use 8):
    p0 = e0, p1 = e1, p_k = e0·(1 − (k−1)/7) + e1·((k−1)/7) for k = 2…7.
  * Else: p0 = e0, p1 = e1, p_k = e0·(1 − (k−1)/5) + e1·((k−1)/5) for k = 2…5, p6 = low
    (0 unsigned, −1 signed), p7 = 1.
* Indices: bytes 2–7 form a 48-bit little-endian integer; texel *i* (0–15) uses bits `3i…3i+2`;
  texel *i* is at row `i div 4`, column `i mod 4` within the 4×4 block.
* Result range: 0…1 unsigned, −1…1 signed.

Assemble each channel plane by placing blocks in row-major block order into a `bh·4 × bw·4`
grid, then crop to `height × width` (top-left kept).

### 7.4 Output (float32 array, shape height × width × 4, **top row first**, values 0…1)

Alpha channel is always 1.0.

* **1 channel:** g = value (unsigned) or value·0.5 + 0.5 (signed); R = G = B = g.
* **2 channels (normal map):** x = plane 1, y = plane 2. If unsigned, first remap x = 2x − 1,
  y = 2y − 1. Then z = sqrt(clamp(1 − x² − y², 0, 1)). Output R = x·0.5+0.5, G = y·0.5+0.5,
  B = z·0.5+0.5. x and y are not clamped or renormalised.

### 7.5 Use from the MSH importer

After loading a resolved `.dds` with Blender's loader (placeholder allowed, reuse existing), the
decoder is tried only if: the image exists, is not packed, its size is exactly (0, 0), and the
file exists. Then:
1. Decode; on an OS error or value error print `BC4/BC5 decode failed for <path>: <error>` and keep
   the original (empty) image. If the decoder returns "none", keep the original image.
2. Otherwise remember the empty image's name, remove it, create a new image with that name, the
   decoded width/height, `alpha` = false, 8-bit (not float) buffer; set its pixels from the decoded
   array **flipped vertically** (bottom row first), flattened; **pack** it into the .blend; set
   custom property `bcn_source` = the DDS path. Return it. Colour space is left at the default
   (the material code sets `Non-Color` for normal/specular maps — §8.4).
3. **QUIRK:** the new image has no file path, so a later load of the same DDS does not reuse it;
   it is decoded again and Blender may suffix the name (`.001`).

The XSI importer has no BC4/BC5 decoding (BC4/BC5 DDS files stay 0×0 there).

---

## 8. Texture file lookup

### 8.1 Search directory list

**DIFF:**

| Order | XSI importer | MSH importer |
|---|---|---|
| 1 | folder of the model file | folder of the model file |
| 2 | Blender Preferences ▸ File Paths ▸ Textures, if non-empty (see note) | `<model folder>/bitmaps` |
| 3 | `texture_search_root` (PAK cache root), if given | `<model folder>/textures` (lower case) |
| 4 | `<texture_search_root>/bitmaps`, if given | Preferences texture directory, if non-empty, **used raw** |
| 5 | — | `texture_search_root`, if given |
| 6 | — | `<texture_search_root>/bitmaps`, if given |

Preferences texture directory note: XSI — if it starts with `//` (blend-relative) it is made
absolute against the saved .blend, or dropped if the .blend is unsaved. MSH — used verbatim, so the
Blender default `//` is searched literally (**QUIRK**: on Linux/macOS `//` is the filesystem root;
with recursive search that walks the whole disk).

Extension list = `find_textures_ext` casefolded and split on whitespace (order kept). **XSI only**
then appends `.dds` and `.dxtbz2` if absent.

### 8.2 Single lookup (given a texture reference string, the directory list, an extension list, a recursive flag)

Common pieces: *stem* = basename of the reference without its last extension; *orig ext* = that
extension as written (may be empty). The existence test of the reference "as is" uses the process
current working directory for relative names (**QUIRK**).

**XSI algorithm**
1. If the reference does not start with `//` after converting `\` to `/` (i.e. is not a network
   path) and it exists → return it unchanged. (Network paths from original studio XSI files are
   never probed.)
2. Candidate extensions = orig ext (original case) first, then the extension list with every entry
   equal to the lower-cased orig ext removed.
3. For each candidate extension (outer loop), for each search directory (inner loop): look for
   `<dir>/<stem><ext>` as an existing regular file; if found return it. With recursive = true, walk
   the directory's subtree (top-down, `os.walk` order) checking `<subdir>/<stem><ext>` in each;
   with recursive = false only the directory itself. Non-existent directories contribute nothing.
4. Not found → return `<stem><orig ext>` (bare file name, no folder).

**MSH algorithm**
1. If the reference exists → return it unchanged (no network-path guard).
2. Candidate extensions = the extension list only; the **original extension is not tried** unless
   it is in the list, and is not moved to the front. E.g. a reference `foo.tga` with the default
   list tries `foo.pic`, `foo.png`, `foo.bmp`, `foo.jpg`, `foo.jpeg`, `foo.gif`, `foo.tga`, … in
   that order.
3. Same outer/inner loop and recursion rules as XSI step 3.
4. Not found → `<stem><orig ext>`.

Case sensitivity follows the host filesystem.

### 8.3 Resolve-and-load chains

**XSI** (called with the raw texture string of an XSI material, only when it is a string and the
material is not flagged "no texture"):
1. Per-import memo keyed by the exact raw string: if seen, return the same result.
2. Lookup with recursive = `find_textures`.
3. If the result's extension (casefold) is `.pic` or `.dxtbz2` and it does not exist → lookup again
   with recursive = **true** (regardless of the option).
4. `.pic` and exists → PIC path (§5).
5. `.dxtbz2`, exists, and `auto_convert_dxtbz2` (absent → treated as true) → convert (§6); if a
   DDS path results and exists, use it.
6. Load with Blender's image loader, **placeholder allowed**, reuse existing — so a missing texture
   yields a placeholder image carrying the unresolved path.

**MSH** (resolve step, used both by the material code and by load):
1. Lookup with recursive = `find_textures`; if the result exists → use it.
2. Else, if `find_textures` is on, look up again recursively (same result; redundant second walk);
   if it exists → use it.
3. Else return the (non-existent) result.

**MSH** load step (given a path):
1. Resolve (above). Extension = casefolded extension of the result.
2. `.dxtbz2`, exists, `auto_convert_dxtbz2` on → convert (§6); if the DDS exists, switch to it with
   extension `.dds`. (**DIFF:** MSH converts *before* the PIC check; order is irrelevant because the
   extensions differ.)
3. `.pic` and exists → PIC path (§5).
4. Load with Blender's loader (placeholder allowed, reuse existing).
5. `.dds` → BC4/BC5 fallback (§7.5). Return the image.

The MSH material code only calls the load step for maps whose resolved path exists, so the MSH
importer never creates placeholder images for missing maps (it just skips them).

### 8.4 BZ2R/BZCC `.material` files (MSH only)

**When used:** the MSH material's name (case-folded) ends with `.material`. The file is looked up
with the MSH algorithm using reference `<model folder>/<material name>`, extension list
`[".material"]` only, recursive = `find_textures`. If found, it is parsed; otherwise no maps
(nothing printed by default).

**Parsing (text file, platform default encoding, line by line):**
* A *section header* is a line matching, at line start: optional whitespace, `[`, any characters
  other than `]`, `]`. The section name is the text between the brackets, lower-cased (not
  trimmed).
* Lines before the `[texture]` section are ignored. On the `[texture]` header, start collecting.
  The next section header after that stops parsing entirely.
* Inside the section, a *key line* matches: optional whitespace, a word (letters/digits/underscore),
  optional whitespace, `=`, optional whitespace, then at least one character. Key = word
  lower-cased; value = remainder of the line with surrounding whitespace stripped (inline comments
  are **not** removed). Only keys `diffuse`, `specular`, `normal`, `emissive`, `teamcolor` are kept;
  a later duplicate overwrites an earlier one. Other lines are ignored.
* Result: ordered map with keys in the order diffuse, specular, normal, emissive, teamcolor; unset
  keys are empty.

**Fallback:** if the MSH material also has a texture block name and the map has no diffuse, the
texture block name becomes the diffuse map (this also covers old meshes without `.material`).

**Role handling (summary; full node layout is in the MSH importer spec):** each non-empty map is
resolved (§8.3); maps that do not exist are skipped; image nodes are labelled
`<role>: <file basename>`. Diffuse → Base Color. Normal → image colour space `Non-Color`, through a
Normal Map node into Normal. Specular → colour space `Non-Color`, colour to Specular Tint (or
Specular), alpha inverted into Roughness. Emissive → Emission Color (or Emission). Teamcolor →
unlinked image node.

---

## 9. Texture-related importer options (both dialogs)

| Identifier | Type | Label | Description | Default |
|---|---|---|---|---|
| `find_textures` | Bool | `Recursive Image Search` | `Search subdirectories for any associated images (Slow for big directories)` | false |
| `find_textures_ext` | String | `Formats` | XSI: `Additional file extensions to check for (May be very slow when combined with Recursive Image Search)`; MSH: `Additional file extensions to check for` | `.pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2` |
| `convert_pic_textures` | Bool | `Convert PIC to PNG` | `Decode Softimage PIC textures and save PNG copies next to the source images` | true |
| `auto_convert_dxtbz2` | Bool | `Auto-convert .dxtbz2` | `Automatically strip headers from .dxtbz2 files to create .dds files` | true |

Draw placement:
* XSI: a box (no title) with four columns in order `find_textures` (icon `TEXTURE_DATA`),
  `find_textures_ext`, `convert_pic_textures`, `auto_convert_dxtbz2` (no icons on the last three);
  each column enabled only when `import_mesh_materials` and `import_mesh` are both on; separator
  after the box.
* MSH: a box with label `Texture Settings` (icon `TEXTURE_DATA`), one column enabled only when
  `import_mesh_materials` is on, containing `find_textures` (icon `TEXTURE_DATA`),
  `find_textures_ext`, `convert_pic_textures` (icon `FILE_IMAGE`), `auto_convert_dxtbz2`
  (icon `FILE_REFRESH`).

PAK imports force `find_textures` = true (§3.4).

---

## 10. MSH decode validator (MSH repo, developer CLI, not in the packaged extension)

A command-line script (run with plain Python from the add-on folder; it imports the MSH parser as a
top-level module). Arguments: one or more MSH file paths (positional, at least one). Description
text: `Validate decoded BZ2 MSH transforms and animation targets.`; positional help `MSH files to
validate`.

For each path, using the **first** block of the parsed MSH:
* Walk the block's node tree (depth-first, as provided by the parser) collecting every node.
* For each node: remember the first node seen per *state index*; every later node with an already
  seen state index is recorded as a duplicate (the duplicate list for that state starts with the
  first node's name, then each later name appended). Count *geometry nodes* = nodes with ≥ 1
  vertex. A node's matrix is *invalid* if any value in its four rows (right, up, front, position)
  is not finite; record its name.
* For each animation clip in the block and each per-node track in it: target = the track's node
  state index; if it matches a known state index, add it to the set of animated targets; otherwise
  append it under the clip's name in "missing targets".

Printed report per file (exact format; booleans and lists use Python's default text forms):

```
<empty line>
FILE <path>
  root=<root node name or None> synthetic_root=<True|False> skinned_section=<True|False>
  nodes=<node count> geometry_nodes=<n> clips=<clip count> animated_nodes=<distinct animated targets>
  invalid_matrices=<count>
    <list of names>                         (only if count > 0)
  duplicate_state_indices=<count>
    state <index>: <list of names>          (one line each, ascending state index; only if > 0)
  clips_with_missing_targets=<count>
    <clip name>: <sorted unique target list> (one line each, clips sorted by name; only if > 0)
```

`synthetic_root` and `skinned_section` mean "the parser inserted a synthetic root node" and "the
block has a skinned section (as a boolean)"; their definitions belong to the MSH format spec.

---

## 11. Decisions the caller must make for the merged toolkit

1. **PAK directory index.** Recommend the XSI (1-based) rule everywhere. Strict MSH parity would
   reproduce a mis-filing bug; parity tests for the MSH side should be written against the 1-based
   rule and the deviation recorded.
2. **Cache folder / marker names** (`io_scene_bz2xsi/pak_cache`, `.io_scene_bz2xsi_pak_complete`)
   are observable on disk. Keep them for parity, or rename and state it.
3. **Enum caching:** recommend the XSI cached behaviour for both asset types.
4. **Texture lookup:** the two algorithms resolve differently (original-extension-first and
   network-path guard in XSI; extension-list order and extra `bitmaps`/`textures` folders in MSH;
   blend-relative handling of the preferences folder). Keep per-format behaviour for parity, or
   unify and accept documented differences.
5. Whether to keep or harden the listed QUIRKS (silent truncated table reads, drive-letter paths,
   zero-count RLE, DXTBZ2 alpha heuristic, unpacked PIC images when PNG conversion is off, BC4
   signed endpoint compare, repeated BCn decode).

---

## 12. Parity tests to write

Build all fixtures synthetically (byte-exact writers in the test code) plus any real game files the
tester has; compare original vs. rewrite.

**PAK**
* Header errors: < 24 bytes, wrong magic, version 0/2, table offset = length (accepted) and
  = length+1 (rejected): exception type and message.
* Table with: root entries (index 0), each directory index 1…D, index D+1, an empty directory name,
  nested directory strings with backslashes, duplicate archive paths, mixed-case names.
  Compare: list of archive paths (with and without `.xsi`/`.msh` filter), resolve results for
  exact / differently-cased / bare-name / ambiguous / missing inputs, and error messages.
* Extract all to a temp root: compare the full relative file tree and every file's bytes; run
  twice with overwrite off after hand-modifying one file's size and another file's content only
  (size-equal → untouched, size-changed → rewritten); overwrite on → all rewritten.
* `..` and `.` path parts: error vs. silently dropped parts.
* Default cache dir string for a given PAK (basename, size, int mtime); marker file name and exact
  contents (no newline); second call does not re-extract (check file mtimes); changing PAK mtime
  triggers re-extraction.
* Operator level (headless Blender): enum items for non-PAK path, empty PAK, PAK without matches,
  corrupt PAK (message prefix), normal PAK; import from PAK with empty selection → CANCELLED and
  message; import from PAK sets textures found from the cache; Extract operator default output dir
  and INFO message text; menu entries and bl_idnames registered.

**PIC**
* Synthetic files for: raw / pure RLE / mixed RLE (short run 129–255, long run 128+u16, literals),
  RGB-only packet + separate alpha packet, single combined RGBA packet, chained packets in different
  orders, mask with unused low bits, type with high-nibble bits set. Compare width, height,
  `has_alpha`, and the full RGBA byte buffer (bottom-up order).
* Error cases: magic boundaries (0x5380F633 rejected, 0x5380F634 and 0x5380F645 accepted,
  0x5380F646 rejected), missing PICT, zero width/height, 16-bit channel, compression 3, empty mask,
  mixed run/literal overrun, truncated data.
* Blender: image name, size, `alpha_mode`, float pixels (= bytes/255), custom properties with and
  without PNG conversion; PNG file written next to the PIC with identical decoded pixels; PNG reuse
  when newer, re-decode when older; session reuse by `softimage_pic_source`.

**DXTBZ2 → DDS**
* For square BC1, square BC3, 2:1 BC1, non-square BC3, zero/negative dimensions, truncated header:
  compare output `.dds` bytes exactly (148-byte header + payload) or "no result"; existing `.dds`
  is never rewritten.

**BC4/BC5**
* Synthetic DDS for every FourCC (`ATI1`, `BC4U`, `BC4S`, `ATI2`, `BC5U`, `BC5S`) and every DXGI
  code 79–84 via `DX10`, plus non-BC formats (returns none), short headers.
* Sizes 4×4, 8×8, 5×3, 1×1, 13×7 (crop and partial blocks); endpoint orders e0>e1, e0<e1, e0=e1;
  signed endpoints −128/−127/127; all 8 indices per block. Compare the float32 output array
  element-wise (exact equality expected when computed in float32 the same way; otherwise tolerance
  ≤ 1e-6) and its top-row-first orientation; BC5 Z reconstruction including clamp when x²+y² > 1.
* Blender: 0×0 DDS replaced by a packed image of the right size, same name, `bcn_source` set,
  pixel rows flipped; failure keeps the empty image and prints the message.

**Texture lookup / `.material`**
* Directory tree fixtures with the same stem under several extensions and sub-folders; compare the
  resolved path for each reference under XSI and MSH rules with recursive on/off, original
  extension upper/lower case, missing files (bare-name fallback), network-style `//SERVER/...`
  references, and the `texture_search_root` + `bitmaps` additions.
* `.material` fixtures: keys in different case, extra whitespace, inline comment text kept, keys
  before `[texture]`, a second section after it, `[ texture ]` (not recognised), duplicates.
  Compare the parsed map.
* Existing repository scripts that exercise these paths and can be re-pointed at the rewrite:
  MSH `tests/check_materials.py` (counts material files, linked maps, `bcn_source` images),
  `tests/blender_render.py` (PIC/DXTBZ2 conversion on), XSI `tests/xsi_blender_tests.py`
  `pak_operator` case (needs the BZ2 demo `data.pak`; expects
  `objects\ISDF\people\rifle\cockpit\iwrifl_cockpit_run.xsi` extracted under the cache).

**Validator CLI**
* Run on a corpus of MSH files and diff the stdout text exactly.

---

## 13. Licence, copyright and attribution findings

* None of the helper files (`bz2pak.py` ×2, `softimage_pic.py` ×2, `bcn.py`, `validate_decode.py`)
  carries a licence header, copyright line or author credit. No third-party code was found in them;
  `bcn.py` depends on NumPy.
* `softimage_pic.py` docstring mentions validation against "the original Photoshop plugin bundled
  with the sample assets" (reference only, no code).
* Both repositories have a single squashed commit in their local history, so it cannot be told from
  git whether these helpers came from upstream (frute94) or were written in the fork.
* MSH repo: README "Forked from https://github.com/frute94/io_scene_bz2msh"; credits "Original
  plugin by frute94" and earlier fixes to ZerothDivision; `docs/LICENSING_PROVENANCE.md` states the
  upstream has no licence, that the manifest's `SPDX:MIT` is historical and not a verified grant,
  and that the target licence for the rewrite is `GPL-3.0-or-later`; it asks that frute94 and
  ZerothDivision continue to be credited.
* XSI repo: `bl_info` author field holds an upstream e-mail address (not reproduced here); README says upstream `frute94/io_scene_bz2xsi`
  declares no licence; the manifest template leaves the licence as a placeholder and the build tool
  refuses to build without a LICENSE file.
