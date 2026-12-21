# SHARED deviations (pak, pic, dxtbz2, bcn, textures, pak_ui)

One line each: id | original | new | why.

- D-S1 PAK dir index (MSH) | MSH copy read the directory index 0-based (files filed under the wrong folder) | 1-based for both importers | DECISIONS D-S1 (original MSH bug).
- D-S2 cache names | `<temp>/io_scene_bz2xsi/pak_cache/<key>`, marker `.io_scene_bz2xsi_pak_complete` | `<temp>/bz98tools/bz2_pak_cache/<key>`, marker `.bz98tools_bz2_pak_complete`; key, marker text and re-extract rule unchanged | DECISIONS D-S2.
- D-S3 MSH asset enum | MSH re-read the PAK on every callback | cached per extension, keyed by (path, mtime), same list object returned (pak.asset_enum_items) | DECISIONS D-S3.
- D-S5 extractor | two operators `io_scene_bz2pak_extract` / `io_scene_bz2pak_extract_msh`, menu texts "BZ2 PAK Extract (.pak)" / "Battlezone II PAK Extractor (.pak)" | one operator `import_scene.bztk_bz2_pak_extract`, "Battlezone II PAK Extract (.pak)"; same properties | DECISIONS D-S5 / CONTRACT.
- PAK drive-letter parts (SHARED 2.4 QUIRK) | a part like `C:` was accepted (on Windows os.path.join escapes the output root) | PakError `Archive path contains a drive letter` on every platform | rule 2: writes files to the wrong place. Never seen in real PAKs.
- PAK extract-one, empty output root, root-level entry (SHARED 2.6) | OS error from makedirs("") | parent created only when non-empty; file written relative to cwd | rule 2: crash.
- Extract PAK operator errors | PakError/OSError propagated as an unhandled Python exception | reported as `{'ERROR'}` with the same message text and CANCELLED (bpy.ops still raises RuntimeError containing the message) | rule 2: unhandled exception; message preserved.
- PAK marker read | marker read as UTF-8 (undecodable content would raise) | read with errors="replace", so garbage simply means "re-extract" | robustness, no observable change for valid markers.
- asset enum, mtime read error | would raise inside the enum callback | returns `PAK read failed: <error>` item | robustness (race between exists() and getmtime()).
- bcn.repair_image return value | original replaced the image in place inside the loader | returns the replacement image (truthy) or None instead of a plain bool, because the passed image is removed | API shape only; CONTRACT said `-> bool`, truthiness is the same.
- bcn.repair_image with a 0-width or 0-height BC4/BC5 header | images.new with a zero size would fail | skipped, empty image kept | rule 2: crash.

## Review fixes (after the parity runs)

- REV-4 PAK import cache | one entry with `..` or a drive letter aborted extraction of the whole cache, so no asset of that PAK could be imported | the import cache skips such entries with a console warning; the Extract PAK operator still stops with the original error | found by code review.
- REV-5 PAK Cache field `//path` | XSI used it unexpanded when the .blend was unsaved and MSH never expanded it, so it pointed at the filesystem root or a network share | both importers expand `//` against the saved .blend and report an error when the .blend is unsaved | found by code review.
