# BZ2 XSI / MSH black-box parity harness

Compares the toolkit's clean-room Battlezone II code (`bz98tools/bz2/`) with the
original `io_scene_bz2xsi` and `io_scene_bz2msh` add-ons by **behaviour only**:
both are loaded into headless Blender, run on the same files with the same
options, and the resulting Blender data is dumped to JSON and diffed. The
harness never opens the original add-ons' source; their tracebacks are stored
without source lines, and reports describe differences only as data (values,
counts, names).

## Requirements

* A Python with the `bpy` module (Blender 4.5 LTS or 5.2.x) and NumPy.
* The two original add-on packages side by side in one folder.
* The sample corpus: clones of the public repositories
  [BattlezoneScrapField/BZCC-Source-Assets](https://github.com/BattlezoneScrapField/BZCC-Source-Assets),
  [BattlezoneScrapField/Assimilation](https://github.com/BattlezoneScrapField/Assimilation) and
  [BattlezoneScrapField/G66-Redux](https://github.com/BattlezoneScrapField/G66-Redux)
  side by side in one folder (184 `.xsi` and 172 `.msh` files with their textures).

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `BZ2_ORIGINAL_ADDONS_DIR` | the folder holding this toolkit checkout (sibling checkouts) | folder holding `io_scene_bz2xsi/` and `io_scene_bz2msh/` |
| `BZ2_SAMPLES_DIR` | required | corpus root |
| `BZ2_XSI_SUBDIRS` / `BZ2_MSH_SUBDIRS` | `BZCC-Source-Assets:Assimilation:G66-Redux` / `Assimilation:G66-Redux` | corpus folders (`os.pathsep`-separated) searched for `*.xsi` / `*.msh`, any case |
| `BZ2_PARITY_OUT` | `tests/bz2_parity/_out` | output root |
| `BZ2_BPY_PYTHON` | the interpreter running `run_parity.py` | Python used for the per-import child processes |

On Windows, for example:

```powershell
$env:BZ2_ORIGINAL_ADDONS_DIR = "$HOME\Documents\GIT"
$env:BZ2_SAMPLES_DIR = "D:\bz2-samples"
python tests\bz2_parity\run_parity.py --format xsi
```

## Running

From the toolkit root, with the `bpy` Python:

```bash
python tests/bz2_parity/run_parity.py                       # everything, both implementations
python tests/bz2_parity/run_parity.py --format xsi          # one format
python tests/bz2_parity/run_parity.py --files birdy bvrecy  # files whose path contains a word
python tests/bz2_parity/run_parity.py --profiles defaults all_on
python tests/bz2_parity/run_parity.py --impl original       # (re)build the original cache only
python tests/bz2_parity/run_parity.py --impl new            # new side only, compare with cache
```

Other options: `--workers N` (max 4), `--timeout SECONDS` per child (default 300),
`--tol` (default 1e-4) and `--eval-tol` for evaluated geometry,
`--refresh-original` (ignore the cache), `--recheck-original N` (re-run N cached
original imports and report whether the original is deterministic).

Single steps can be run by hand:

```bash
python tests/bz2_parity/run_import.py --impl original --format xsi --file a.xsi --out a_orig.json.gz
python tests/bz2_parity/run_import.py --impl new --format xsi --file a.xsi --out a_new.json.gz \
    --options '{"import_envelopes": false}'
python tests/bz2_parity/run_import.py --impl new --format xsi --file a.xsi --mode export \
    --export-path out.xsi --out a_new.json.gz
python tests/bz2_parity/compare.py a_orig.json.gz a_new.json.gz
python tests/bz2_parity/compare.py --xsi orig_export.xsi new_export.xsi
python tests/bz2_parity/build_pak_fixture.py fixture.pak
```

A full run (about 4,000 jobs per implementation: 184 XSI and 172 MSH files over
all profiles) takes roughly 25 minutes per implementation with 4 workers; the
original side is cached, so later runs only redo the new side.

## What is compared

`dump_scene.py` records, after each import, in a fresh factory-empty scene:

* collections tree; objects (type, data, parent, parent type/bone, matrix
  basis/local/world/parent-inverse, loc/rot/scale, visibility and selection,
  custom properties, modifiers, constraints, material slots, vertex groups and
  every weight, pose bones);
* meshes (vertex coordinates, edges, polygons as loop-vertex lists, per-corner
  normals, custom-normal flag, smooth flags, sharp edges, every UV layer per
  corner, colour attributes, attribute list, material indices, shape keys);
* armatures (bones: parent, head/tail, roll, length, matrix_local, deform,
  connect, inherit flags);
* materials (settings, node tree: nodes with type/label/location/settings and
  unlinked input defaults, links by name and by node type, custom properties);
* images (name, path, source, size, packed, alpha mode, colour space, custom
  properties, a hash and channel means of the pixels);
* actions (slots, layers, every F-Curve: data path, index, group, keyframe
  coordinates, interpolation, handle types, modifiers) and animation-data
  assignments (action, slot, NLA);
* lights, cameras, scene settings (fps, frame range, cursor, active object,
  selection, active collection);
* evaluated state: world-space vertex positions of every mesh (modifiers
  applied), object world matrices and pose-bone matrices at the current frame
  and at the start, middle and end frame of every assigned action (and of each
  unassigned action, temporarily assigned to the object its slot names).

Floats are rounded to 1e-5; absolute paths are replaced by tokens (`<SAMPLES>`,
`<TMP>`, ...). `compare.py` reports `identical`, `within_tolerance` or
`mismatch` with per-category counts, the largest difference and examples; names
that differ only by a `.001` suffix are paired and noted. Exported XSI files are
compared byte for byte, then token by token with numeric tolerance.

## Profiles

Defined in `parity_config.py` (`PROFILES`):

* XSI: `defaults`, `all_on`, `anims_euler` (quaternion-to-Euler and remove
  negative rotations), `anims_off`, `emulate_off`, `envelopes_off`,
  `no_rotate`, `mesh_data_off`, `export` (import then export with the same
  implementation; text compared), `export_reimport`, `export_noroot_reimport`
  (rotate off / zero roots off round trip), `pak_import`, `pak_extract`.
* MSH: `defaults` (LOCAL), `all_on`, `anims_on`, `global`, `global_faces`,
  `local_anims_rigid`, `skinned_off`, `skinned_on_anims`, `no_rotate`,
  `mesh_data_off`, `collection`, `multi_select` (file plus the next `.msh` of its
  folder), `pak_import`, `pak_extract`.

The PAK profiles use a synthetic archive built by `build_pak_fixture.py` from
corpus files (models in `bindata\models` / `bindata\meshes`, PIC/DDS/DXTBZ2/
`.material` files in `images` and `images\nested\dxtbz2`, one root entry).

## Expected deviations

* **D-S1** — the original MSH add-on files PAK entries by a 0-based directory
  index; the new code is 1-based. `msh/pak_extract` is reported as
  `expected_deviation` when the original tree equals the 0-based prediction and
  the new tree equals the 1-based one. `msh/pak_import` selects the same table
  entry in both and compares paths by basename.
* **D-S2** — the PAK cache marker file name differs; both are reported as
  `<pak_complete_marker>`.
* Where the original crashes and the new code completes (DECISIONS rule 2), the
  outcome is `orig crash / new ok`.

## Harness choices that affect both sides equally

* Every job imports from its own writable mirror of the model's folder subtree
  (`<out>/work/...`, hard links; `.png`/`.dds` copied), because PIC/DXTBZ2
  conversion writes files next to the sources. Jobs therefore never see each
  other's converted files, and the corpus itself is never written to.
* Blender's *Preferences ▸ File Paths ▸ Textures* is set to empty in every child:
  its default `//` would make one original walk the filesystem root when
  recursive texture search is on.
* The working directory of each child is an empty scratch folder (relative
  texture names are probed against it), and the PAK cache folder is a fresh
  per-job folder.

## Output

* `<out>/REPORT.md` — summary per format and profile, mismatch categories,
  expected deviations, crashes of each side, determinism check.
* `<out>/outcomes.json` — one record per job.
* `<out>/diffs/<format>/<profile>/<file>.json` — details of every non-identical job.
* `<out>/original/`, `<out>/new/` — dumps (`.json.gz`), status files, exported
  XSI files, and child logs (`logs/`).
* `<out>/determinism.json` — the last `--recheck-original` result (shown in the report).
* `--report-only` rebuilds the report from the dumps on disk without running anything.
