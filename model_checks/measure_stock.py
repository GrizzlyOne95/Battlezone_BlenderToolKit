"""Triangles, size, submeshes, depth below ground and texture sharpness of Ogre .mesh files, as a CSV and a table per type.
Stock game:  python measure_stock.py --codec <...>\\ogre_xml_codec.py --meshes "<game>\\BZ_ASSETS\\common\\models" --materials "<game>\\BZ_ASSETS" --out stock.csv
Your unit:   the same, with --meshes and --materials on the unit's folder. Reads only; writes the CSV and temporary files.
Sharpness = texture pixels per metre on the surface: sqrt(UV area x width x height / surface area), weighted by surface area."""
import argparse, concurrent.futures, csv, re, struct, subprocess, sys, tempfile, xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
import numpy as np

TYPES = [("pilo", "pilot"), ("tnk", "tank"), ("tank", "tank"), ("figh", "scout"), ("rckt", "rocket tank"), ("hraz", "bomber"), ("artl", "howitzer"), ("turr", "turret"), ("walk", "walker"), ("apc", "APC"),
         ("mine", "minelayer"), ("haul", "tug"), ("scav", "scavenger"), ("recy", "recycler"), ("fact", "factory"), ("slf", "armory"), ("armo", "armory"), ("muf", "factory"), ("cnst", "constructor")]
SCENERY = {"hvrckt", "hvsrb", "hvsat"}      # stock scenery that carries a vehicle prefix
def kind(n):
    """type from the game's naming: 1st letter faction, 2nd letter v vehicle, b building, s person, p pickup"""
    n = n.lower(); two = n[1:2]
    if n.endswith(("_cockpit", "_fp")): return "cockpit or first person"
    if n.endswith("_c"): return "second model (_c)"      # avturr_c, avwalk_c: some are only a part of the unit
    if n in SCENERY: return "other"
    if n.endswith("mine") and two != "v": return "laid mine"
    if n[0] in "abcs" and two == "b": return "building"
    if n[0] in "ho" and two == "b": return "relic, alien building"
    if n[0] in "abcsho" and two == "s": return "pilot"
    if n.startswith("ap"): return "pickup"
    if n[0] == "g" and n[-2:].isdigit(): return "projectile"
    return next((t for k, t in TYPES if k in n), "other") if two == "v" else "other"

def dds_size(p):
    b = p.read_bytes()[:20]
    return struct.unpack("<II", b[12:20])[::-1] if b[:4] == b"DDS " else None
def materials(folders):
    """material name -> (width, height) of its DiffuseMap; a child without one takes its parent's"""
    own, up, tex = {}, {}, {}
    for f in folders:
        for p in Path(f).rglob("*"):
            if p.suffix.lower() == ".dds": tex.setdefault(p.name.lower(), p)
            elif p.suffix.lower() == ".material":
                now = None
                for l in p.read_text("latin-1").splitlines():
                    m = re.match(r'\s*material\s+"?([^\s":]+)"?\s*(?::\s*"?([^\s"{]+))?', l)
                    if m: now = m[1]; up[now] = m[2]; continue
                    m = re.match(r'\s*set_texture_alias\s+"?DiffuseMap"?\s+"?([^\s"]+)', l)
                    if m and now: own[now] = m[1].lower()
    def find(n, depth=0): return None if n is None or depth > 20 else own.get(n) or find(up.get(n), depth + 1)
    out = {}
    for n in up:
        t = find(n); p = tex.get(t) or (tex.get(Path(t).stem + ".dds") if t else None)
        if p: out[n] = dds_size(p)
    return out

def quantile(v, w, q): i = np.argsort(v); c = np.cumsum(w[i]); return float(v[i][np.searchsorted(c, q * c[-1])])
def measure(root, mats, name):
    shared = root.find("sharedgeometry"); P = []; D = []; A = []; tris = 0; subs = root.findall(".//submesh"); missing = set()
    def geo(g): f = lambda tag, ks: np.array([[float(e.get(k)) for k in ks] for e in g.iter(tag)]); return f("position", "xyz"), f("texcoord", "uv")
    for s in subs:
        if s.get("operationtype", "triangle_list") != "triangle_list": raise ValueError("not a triangle list")
        p, u = geo(shared if s.get("usesharedvertices") == "true" else s.find("geometry")); F = np.array([[int(f.get(k)) for k in ("v1", "v2", "v3")] for f in s.iter("face")]).reshape(-1, 3); tris += len(F)
        if not len(F): continue
        P.append(p[np.unique(F)]); size = mats.get(s.get("material"))
        if not size: missing.add(s.get("material")); continue
        if len(u) < len(p): missing.add(s.get("material") + " (no UVs)"); continue
        u = u[:len(u) // len(p) * len(p)].reshape(len(p), -1)[:, :2]      # first UV set
        a = np.linalg.norm(np.cross(p[F[:, 1]] - p[F[:, 0]], p[F[:, 2]] - p[F[:, 0]]), axis=1) / 2; e, g = u[F[:, 1]] - u[F[:, 0]], u[F[:, 2]] - u[F[:, 0]]; t = abs(e[:, 0] * g[:, 1] - e[:, 1] * g[:, 0]) / 2
        ok = a > 1e-9; D.append(np.sqrt(t[ok] * size[0] * size[1] / a[ok])); A.append(a[ok])
    P = np.vstack(P); lo, hi = P.min(0), P.max(0); r = dict(name=name, type=kind(name), triangles=tris, submeshes=len(subs), width=hi[0] - lo[0], height=hi[1] - lo[1], length=hi[2] - lo[2], below_ground=max(0., -lo[1]))
    if D: d, a = np.concatenate(D), np.concatenate(A); r.update(px_per_m_low=quantile(d, a, .1), px_per_m=quantile(d, a, .5), px_per_m_high=quantile(d, a, .9))
    r["no_texture_found"] = " ".join(sorted(map(str, missing))); return {k: round(v, 2) if isinstance(v, (float, np.floating)) else v for k, v in r.items()}

def one(codec, f, mats):
    """(row, error) of one file; each file gets its own temporary folder, so files can run side by side"""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            x = Path(tmp) / "m.mesh.xml"; subprocess.run([sys.executable, codec, "-q", str(f), str(x)], check=True, capture_output=True, timeout=300); return measure(ET.parse(x).getroot(), mats, f.stem), None
    except Exception as e: return None, repr(e)[:160]

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); p.add_argument("--codec", required=True); p.add_argument("--meshes", nargs="+", required=True); p.add_argument("--materials", nargs="+", required=True); p.add_argument("--out", required=True); p.add_argument("--jobs", type=int, default=1, help="files read at the same time, at most 12"); a = p.parse_args()
    mats = materials(a.materials); files = sorted(f for d in a.meshes for f in Path(d).rglob("*.mesh")); rows = []; bad = []
    if not files: sys.exit("no .mesh files found")
    n = max(1, min(a.jobs, 12, len(files)))
    with concurrent.futures.ProcessPoolExecutor(n) as pool:
        for f, (row, err) in zip(files, pool.map(one, [a.codec] * len(files), files, [mats] * len(files))):
            if err: bad.append((f.name, err))
            else: rows.append(row)
    if rows:
        keys = ["name", "type", "triangles", "submeshes", "width", "height", "length", "below_ground", "px_per_m_low", "px_per_m", "px_per_m_high", "no_texture_found"]
        with open(a.out, "w", newline="") as h: w = csv.DictWriter(h, keys); w.writeheader(); w.writerows(rows)
    G = defaultdict(list); [G[r["type"]].append(r) for r in rows]; print(f"{'type':<24}{'models':>7}{'triangles low/mid/high':>28}{'px per m low/mid/high':>28}{'deepest below 0':>17}")
    tri = lambda v: "/".join(f"{x:.0f}" for x in (min(v), float(np.median(v)), max(v))) if v else "-"
    for t, R in sorted(G.items()): print(f"{t:<24}{len(R):>7}{tri([r['triangles'] for r in R]):>28}{tri([r['px_per_m'] for r in R if 'px_per_m' in r]):>28}{max(r['below_ground'] for r in R):>17.2f}")
    print(f"read {len(rows)} of {len(files)}; no texture size for {sum('px_per_m' not in r for r in rows)}"); [print("  FAILED", *b) for b in bad]; sys.exit(bool(bad))
if __name__ == "__main__": main()
