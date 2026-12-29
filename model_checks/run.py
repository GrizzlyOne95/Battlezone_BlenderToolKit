"""python run.py model.json : the shared checks on one finished unit. Reads only. Exit code 1 on a failure.
Starts Blender for the shape check: --blender <path>, the BLENDER variable, or `blender` on the PATH. See CHECKS.md for model.json."""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

# what differs from "one material, one bone per vertex"
TYPES = {"vehicle": {}, "creature": {"weighted": True}, "building": {"max_materials": 2}, "cockpit": {"max_materials": 3},
         "pilot": {"weighted": True}, "first-person": {"weighted": True}, "prop": {}}
NOT_SHARED = ("silhouette, quads before triangulation, flicker, lips, dents, joints and travel, left/right match, flat shading, panels, "
              "UV stretch, bake match, fit to high-poly, collision, ground and doors, view cover")


def load(path):
    with open(path, encoding="utf8") as f:
        c = json.load(f)
    for key in ("type", "budget", "mesh"):
        if key not in c:
            raise SystemExit(f"model.json: '{key}' is missing")
    if c["type"] not in TYPES:
        raise SystemExit(f"model.json: type must be one of {', '.join(TYPES)}")
    for name, a in c.get("allow", {}).items():
        if not str(a.get("reason", "")).strip() or not isinstance(a.get("count"), int):
            raise SystemExit(f"model.json: allow '{name}' needs a count and a reason")
    return c


def judge(counts, allow):
    """splits counts into failures and allowed ones; an exception covers its count, not more"""
    unknown = set(allow) - set(counts)
    if unknown:
        raise SystemExit(f"model.json: allow names no check: {', '.join(sorted(unknown))}")
    bad = {k: v for k, v in counts.items() if v > allow.get(k, {}).get("count", 0)}
    return bad, {k: v for k, v in counts.items() if v and k not in bad}


def examine(c, folder):
    """all counts of one unit, places and warnings. Shape counts start with 'shape: ', the gate's with 'mesh: '."""
    import numpy as np
    import gate
    import shape
    m = gate.read(os.path.join(folder, c["mesh"]))
    length = c.get("length_m") or gate.length_of(m)
    body = None
    if c.get("bodies"):
        with np.load(os.path.join(folder, c["bodies"])) as z:
            body = z["body"]
    found = gate.examine(m, c["budget"], length, body, tiling=c.get("tiling", ()), **TYPES[c["type"]])
    counts = {"mesh: " + k: v for k, v in found.items()}
    places, warnings = {}, {}
    if "faces missing from the bodies list" in found or found.get("missing or broken numbers"):
        return m, length, counts, places, warnings
    body = gate.bodies_of(m) if body is None else body
    welded = gate.weld(m.points)[m.faces]
    for b in np.unique(body):
        bm, refused = shape.from_arrays(m.points, welded[body == b])
        n, where, warn = shape.check(bm, length)
        bm.free()
        n["double faces"] += refused
        for k, v in n.items():
            counts["shape: " + k] = counts.get("shape: " + k, 0) + v
            places.setdefault("shape: " + k, []).extend((int(b), p) for p in where[k])
        for k, v in warn.items():
            warnings[k] = warnings.get(k, 0) + v
    return m, length, counts, places, warnings


def main(path):
    with open(os.path.join(HERE, "VERSION")) as f:
        version = f.read().strip()
    c = load(path)
    m, length, counts, places, warnings = examine(c, os.path.dirname(os.path.abspath(path)))
    bad, allowed = judge(counts, c.get("allow", {}))
    print(f"model_checks {version}  {os.path.basename(c['mesh'])}  {c['type']}  {length:.2f} m  {len(m.faces)} triangles of {c['budget']}")
    if str(c.get("checks", version)).split(".")[0] != version.split(".")[0]:
        print(f"  built with checks {c['checks']}: a new failure may come from a newer rule. List it for the user, don't fix it unasked.")
    for k, v in bad.items():
        print(f"  FAIL {k}: {v}  {places.get(k, [])[:6]}")
    for k, v in allowed.items():
        print(f"  allowed {k}: {v}  ({c['allow'][k]['reason']})")
    for k, v in warnings.items():
        print(f"  look at {k}: {v} triangles")
    print("  NOT run, no shared check yet:", NOT_SHARED)
    print("RESULT", "FAILED" if bad else "OK")
    return 1 if bad else 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    try:
        import bpy  # noqa: F401
        inside = True
    except ImportError:
        inside = False
    if inside:
        try:
            code = main(args[0])
        except SystemExit as e:
            if isinstance(e.code, str):
                print(e.code)
            code = 2
        sys.stdout.flush()
        os._exit(code)      # Blender would otherwise return 0
    blender = os.environ.get("BLENDER") or shutil.which("blender")
    if "--blender" in args:
        i = args.index("--blender")
        blender = args[i + 1]
        del args[i:i + 2]
    if not args or not blender:
        raise SystemExit(__doc__)
    r = subprocess.run([blender, "-b", "--factory-startup", "--python-exit-code", "3", "-P", os.path.abspath(__file__), "--", os.path.abspath(args[0])], capture_output=True, text=True, timeout=300)
    text = r.stdout[r.stdout.find("model_checks "):] if "model_checks " in r.stdout else r.stdout + r.stderr
    print("\n".join(l for l in text.splitlines() if not l.startswith("Blender ")).strip())
    raise SystemExit(r.returncode)
