# Shared model checks

One copy for every unit. **Home:** `model_checks\` in the BZ98RBlenderToolKit repository. That repo already holds `ogre_xml_codec.py` and `mesh_gate.py`, has tests, and Campaign Reimagined already pins it. It is outside `bz98tools\`, so the installed Blender add-on doesn't change.

## How a unit uses it
1. The unit folder holds `model.json` and no copies of check scripts: `checks` (version it was built with), `type`, `length_m`, `budget`, moving parts with their travel, panels, allowed open edges, and every exception **with a reason**.
2. `python ...\model_checks\run.py model.json` picks the checks and limits for that type and prints the version.
3. A check only one unit needs starts in that unit, and moves here when a second unit needs it.
4. **Versions:** `VERSION` plus one line per change in `CHANGES.md`. A new or stricter check raises the first number. A finished unit stays on its version until it is reopened.
5. Every check has a planted fault in `prove.py`, and the repo's tests run it.

## What is shared today (1.0)
| File | What it does |
|---|---|
| `run.py` | runs the two checks below on a shipped `.mesh` and lists what it does **not** check |
| `shape.py` | closed, welds, slivers, crossings, corner folds, T-junctions, stray and inside-out shells. Needs Blender. Only reads: no weld or tidy steps |
| `gate.py` | the shipped `.mesh`, read through `ogre_xml_codec.py`. Needs numpy only |
| `limits.py` | the limits that follow the model's size, in metres |
| `prove.py` | one planted fault per check |
| `measure_stock.py` | triangles, size, depth below the origin and sharpness, stock or your own |

**Every other check in the table below is still a copy in the unit folders.** Keep taking those from `BZ_NSDFMRU` until they move here.

`model.json` keys read today: `type` (`vehicle`, `creature`, `building`, `cockpit`, `pilot`, `first-person`, `prop`), `mesh`, `budget`, and if needed `checks`, `length_m`, `bodies`, `tiling` and `allow`:

```json
{"checks": "1.0", "type": "vehicle", "mesh": "out/unit.mesh", "budget": 6500, "bodies": "geo.npz",
 "allow": {"shape: open edges": {"count": 12, "reason": "hull is open under the turret ring, never seen"}}}
```

- `bodies`: an `.npz` whose `body` array gives the closed solid of each triangle, in the order of the `.mesh`. Without it, every bone counts as one solid.
- `allow` covers its count, not more. `tiling` lists materials whose UVs may leave 0 to 1.
- **Everything is in metres.** The old units were modelled in decimetres, so the old "6 mm" was 0.6 mm in the game.

## Which checks each type runs
Yes = run with the core limits. No = skip. Otherwise, what changes.

| Check | From | Vehicle | Creature | Building | Cockpit | Pilot, weapon | Prop |
|---|---|---|---|---|---|---|---|
| Silhouette | new | Yes | Yes | Yes | No | Pilot only | Yes |
| Closed, no holes | `weld.py` | Yes | Yes | Yes | Open behind the eye | Yes, back faces culled | Yes |
| Welds, slivers, crossings, T-junctions | `weld.py` | Yes | Yes | Yes | Yes | Yes | Tighter under 1 m |
| Quads: concave, n-gons, bent, folded, lost edges; transforms applied | `rules.py` (carrier), `audit_mesh.py` | Yes | Yes | Yes | Yes | Yes | Yes |
| Flicker 1.5 cm | `coplanar.py` | Yes | Yes | Yes | Panel test instead | Look in motion | Yes |
| Lips | `joins.py` | Yes | Hard parts | Yes | No | No | Yes |
| Dents | `dents.py` | Yes | Plates | Yes | No | No | Yes |
| Real joints, travel | `jointcheck.py`, `swing.py` | Yes | Yes | Moving parts | Moving parts | By clip | If it moves |
| Left/right match | `sym.py` | Yes | If symmetrical | If symmetrical | Yes | If symmetrical | If symmetrical |
| Flat planes shade flat | `normals.py` | Yes | Plates | Yes | Yes | Hard parts | Yes |
| Panels on one flat face | `ckpanels.py` | Yes | If any | Yes | Yes | If any | If any |
| UVs, seams, stretch | `uvcheck.py`, `uvgate.py` | Yes | Yes | Tiling walls may leave 0 to 1 | Yes | Yes | Yes |
| Bake belongs to this mesh | `bakecheck.py` | Yes | Yes | Yes | Yes | Yes | Yes |
| Fit to high-poly | `audit_mesh.py` | Yes | Yes | Yes | Yes | Yes | Yes |
| Shipped `.mesh` | `gate.py` | Yes | Weighted parts exempt from one bone | One tiling material extra | Extra glass, HUD allowed | Weights allowed | Yes |
| Triangle budget, sharpness | `measure_stock.py` | Yes | Yes | Yes | Yes | Yes | Yes |
| Collision winding | `geowinding.py`, `geovis.py` | Yes | Yes | Yes, plus rays | No | Pilot only | If it has a `.geo` |
| Convex collision hulls | `audit_mesh.py` | Only for engines that use them | same | same | No | No | same |
| Ground, slope, doors | new | No | Feet on ground | Yes | No | No | Origin at contact |
| View cover, holes | `ckcover.py`, `ckview.py` | No | No | No | At 64° and 83.4° | `bzfp.inspect` | No |

## Moving the old units over
Done on 2026-12-28 for `gate.py` and `check()` of `weld.py` (steps 1 to 5). Counts confirmed by hash: `gate.py` 70 copies in 27 versions, 25 identical; `weld.py` 38 copies in 14 versions, newest in 8, older in 16. Those two `weld.py` versions differ only in `boolean()`, so nothing was dropped from `check()`; the 12 other versions (14 copies) were not compared.

**Three finished units, old against new checks:** Soviet carrier (17.1 m), NSDF MRU (8.2 m) and ammo bot (2.8 m) pass both, with no new failure. A fixed 6 mm sliver limit would fail 277 triangles of the ammo bot; the scaled one (1 mm at that size) fails none. That supports scaling with size.
1. Hash every copy first, to confirm those counts.
2. Start from `BZ_NSDFMRU` (newest `weld.py`). Compare the older version: anything only it has becomes an option or is listed as dropped.
3. **`gate.py`:** read the mesh through `ogre_xml_codec.py`. It now imports `run_conv` from `ogx.py`; see what that calls and replace it if it is `OgreXMLConverter.exe`.
4. **`weld.py`:** `check()` now fails under 6 mm or over 80:1, and `prove.py` tests at 20:1. Take the height limit from the core page's table; list 20:1 as a warning. The 80:1 failure goes, so long clean bevel strips pass. Only `check()` is shared by old units: **never run its weld or tidy steps on a unit that already has UVs.**
5. Run old and new checks on three finished models, one large, one about 7 m, one small. Differences decide the *suggested* limits.
6. **Finished units are not touched.** When one is reopened: add `model.json`, delete its copies, run the shared checks, and list new failures for the user instead of fixing them unasked.
