# Decisions for the clean-room rewrite (made by the integrator)

General rule for every quirk listed in the specs (XSI D-01..D-40, MSH quirk list, SHARED §11):
1. Default: reproduce the original's observable behaviour (Ian asked for full parity).
2. Exception: where the original crashes, raises an unhandled exception, corrupts output, or writes
   files to the wrong place, fix it so the same input produces the correct/robust result, and list the
   deviation in /home/claude/cleanroom/deviations/<area>.md (one line each: quirk id, original
   behaviour, new behaviour, why). Parity tests will skip or adapt those cases.
3. Where the spec marks a quirk "deviate-OK" or recommends a fix, you may follow the recommendation,
   but log it as above.
4. Never add new user-facing options or change defaults.

Specific decisions:
- D-S1 PAK directory index: 1-based everywhere (the XSI rule). The MSH copy's 0-based filing is a bug;
  log it as a deviation.
- D-S2 PAK cache folder: `<tempdir or spec base>/bz98tools/bz2_pak_cache/...` and marker file
  `.bz98tools_bz2_pak_complete` (toolkit namespace) instead of the original add-on names. Everything
  else about the cache (key, marker contents, re-extraction rule) as the spec says.
- D-S3 PAK asset enum: cached (XSI behaviour) for both XSI and MSH.
- D-S4 Texture lookup: keep the two per-format rule sets (XSI rules for XSI import, MSH rules for MSH
  import) so each importer resolves the same files as its original.
- D-S5 One "Extract PAK" operator replaces the two originals' extractors; its options are the union,
  using the XSI extractor's identifiers where both exist.
- D-M1 MSH "Vertex Colors" option: keep the option (same identifier/label/default). Matching the
  original, it creates nothing; log as known no-op. (Implementing it would change parity.)
- D-M2 MSH unkeyed skinned channels: hold the bind-local value, as the original does.
- D-M3 MSH damaged-mesh crash in triangle rebuild: fix so the import completes (log deviation).
- D-X/M Blender version: must run on 4.5 and 5.2. Where an API was removed in 5.x (e.g. material
  blend_method), use the replacement on that version and keep the original call on 4.5.
- Metadata author e-mails of upstream projects are not reused anywhere.
