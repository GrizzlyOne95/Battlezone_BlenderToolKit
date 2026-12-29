"""Plants one fault per check on made-up meshes and demands that the check names it. A check that has never failed is not evidence.
python prove.py            the export gate only (needs numpy)
blender -b -P prove.py     the shape check as well (also: python prove.py with the bpy module)"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import gate

# ---------------------------------------------------------------- export gate


def box(size=4.0, at=(0, 0, 0)):
    """closed cube, one UV island per side, hard edges, all on bone 0"""
    P, N, U, T, F = [], [], [], [], []
    for s, (axis, sign) in enumerate((a, d) for a in range(3) for d in (1, -1)):
        n = np.zeros(3)
        n[axis] = sign
        t = np.zeros(3)
        t[(axis + 1) % 3] = 1
        b = np.cross(n, t)
        for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            P.append((n + t * x + b * y) * size / 2 + at)
            N.append(n)
            T.append(t)
            U.append(((s % 3 + .5 + .4 * x) / 3, (s // 3 + .5 + .4 * y) / 2))
        F += [(4 * s, 4 * s + 1, 4 * s + 2), (4 * s, 4 * s + 2, 4 * s + 3)]
    n = len(P)
    return gate.Mesh(["hull"], np.zeros(len(F), int), np.array(F), np.array(P, float), np.array(N, float), np.array(U, float), np.array(T, float), np.ones(n, int), np.zeros(n, int))


def join(a, b):
    k = len(a.points)
    return gate.Mesh(a.materials, np.r_[a.material, b.material], np.r_[a.faces, b.faces + k], *(np.r_[x, y] for x, y in zip(a[3:], b[3:])))


def changed(field, index, value):
    m = box()
    x = getattr(m, field).copy()
    x[index] = value
    return m._replace(**{field: x})


def faces(change):
    m = box()
    F = change(m.faces.copy())
    return m._replace(faces=F, material=np.zeros(len(F), int))


def no_seam(smooth):
    """side 2 (+Y) laid against side 0 (+X) in the texture, so their common 90 degree edge has no seam"""
    m = box()
    U, N = m.uvs.copy(), m.normals.copy()
    pairs = [(i, j) for i in range(0, 4) for j in range(8, 12) if np.allclose(m.points[i], m.points[j])]
    (i, j), (k, l) = pairs
    z = U[:, 0] + 1j * U[:, 1]
    a = (z[k] - z[i]) / (z[l] - z[j])
    moved = a * (z[8:12] - z[j]) + z[i]
    U[8:12] = np.c_[moved.real, moved.imag]
    U[[j, l]] = U[[i, k]]
    if smooth:
        N[[i, j, k, l]] = np.array((1, 1, 0)) / 2 ** .5
    return m._replace(uvs=U, normals=N)


def squash(m):
    P = m.points.copy()
    P[m.faces[0, 1]] = P[m.faces[0, 0]]
    return m._replace(points=P)


GATE = {
    "materials over the limit": lambda: box()._replace(materials=["hull", "glass"]),
    "triangles over budget": lambda: join(box(), box(at=(9, 0, 0))),
    "missing or broken numbers": lambda: changed("points", (0, 0), np.nan),
    "normals not unit length": lambda: changed("normals", 0, (2, 0, 0)),
    "tangents not unit length": lambda: changed("tangents", 0, (0, 3, 0)),
    "tangent not across normal": lambda: changed("tangents", 0, (1, 0, 0)),
    "vertices without a bone": lambda: changed("weights", 0, 0),
    "vertices on several bones": lambda: changed("weights", 0, 2),
    "UVs outside 0 to 1": lambda: changed("uvs", 0, (1.2, .5)),
    "faces without UV area": lambda: changed("uvs", [0, 1, 2], (.1, .1)),
    "zero-area faces": lambda: squash(box()),
    "double faces": lambda: faces(lambda F: np.r_[F, F[:1]]),
    "normals against their face": lambda: changed("normals", [0, 1, 2, 3], (-1, 0, 0)),
    "open edges": lambda: faces(lambda F: F[1:]),
    "edges with 3+ faces": lambda: faces(lambda F: np.r_[F, F[:1]]),
    "flipped faces": lambda: faces(lambda F: np.r_[F[:1, ::-1], F[1:]]),
    "hard edges without a UV seam": lambda: no_seam(False),
    "sharp edges left smooth": lambda: no_seam(True),
    "separate pieces": lambda: join(box(), box(at=(9, 0, 0))),
    "inward solids": lambda: faces(lambda F: F[:, ::-1]),
}


def prove_gate(say=print):
    """list of what was missed"""
    missed = []
    clean = {k: v for k, v in gate.examine(box(), 12).items() if v}
    if clean:
        missed.append(f"clean box failed: {clean}")
    if set(GATE) != set(gate.examine(box(), 12)):
        missed.append(f"checks without a planted fault: {set(gate.examine(box(), 12)) ^ set(GATE)}")
    for name, make in GATE.items():
        r = gate.examine(make(), 12)
        ok = r.get(name, 0) > 0
        say("PROVE mesh  %-32s %s" % (name, "ok" if ok else "MISSED"))
        if not ok:
            missed.append("mesh: " + name)
    r = gate.examine(box(), 12, body=np.zeros(5))
    if not r.get("faces missing from the bodies list"):
        missed.append("mesh: bodies list")
    return missed

# ---------------------------------------------------------------- shape check


def prove_shape(say=print):
    import bmesh
    from mathutils import Vector as V
    import limits
    import shape
    LENGTH = 4.0

    def base():
        b = bmesh.new()
        bmesh.ops.create_cube(b, size=LENGTH)
        bmesh.ops.subdivide_edges(b, edges=b.edges[:], cuts=3, use_grid_fill=True)
        bmesh.ops.triangulate(b, faces=b.faces[:])
        b.verts.ensure_lookup_table()
        return b

    def big(b):
        return max(b.faces, key=lambda f: (round(shape.height(*shape.coords(f))[0], 4), f.calc_center_median().z, f.calc_center_median().x))

    def cube(b, at, size, inside=False):
        r = bmesh.ops.create_cube(b, size=size)
        for v in r["verts"]:
            v.co += V(at)
        bmesh.ops.triangulate(b, faces=list({f for v in r["verts"] for f in v.link_faces}))
        if inside:
            bmesh.ops.reverse_faces(b, faces=list({f for v in r["verts"] for f in v.link_faces}))

    def hole(b): bmesh.ops.delete(b, geom=[big(b)], context="FACES_ONLY")
    def flip(b): bmesh.ops.reverse_faces(b, faces=[big(b)])
    def loose(b): b.verts.new((0, 0, 30))
    def double(b): big(b).copy(verts=False, edges=False)
    def twin(b): b.verts.new(big(b).verts[0].co + V((2e-4, 0, 0)))
    def tjoint(b): b.verts.new(sum((v.co for v in big(b).edges[0].verts), V()) / 2)
    def island(b): cube(b, (0, 0, 40), 1)
    def insideout(b): cube(b, (0, 0, 40), 1, True)
    def through(b): cube(b, big(b).calc_center_median(), .3)

    def wall(b):
        e = max(b.edges, key=lambda e: e.calc_length())
        b.faces.new([*e.verts, b.verts.new(e.verts[0].co + V((0, 0, -1)))])

    def zero(b):
        e = big(b).edges[0]
        bmesh.utils.edge_split(e, e.verts[0], 5e-5 / e.calc_length())
        bmesh.ops.triangulate(b, faces=[f for f in b.faces if len(f.verts) > 3])

    def fold(b):      # two faces that share one corner; the far edge of the first runs through the second
        v = [b.verts.new(p) for p in ((0, 0, 40), (1.5, -1, 40), (1.5, 1, 40), (2.5, 0, 39), (2.5, 0, 41))]
        b.faces.new((v[0], v[1], v[2]))
        b.faces.new((v[0], v[3], v[4]))

    def bowtie(b):
        v = max(b.verts, key=lambda v: v.co.z)
        g = [v] + [b.verts.new(v.co + V(q)) for q in ((1, 0, 1), (-1, 0, 1), (0, 1, 1))]
        for t in ((0, 1, 2), (0, 2, 3), (0, 3, 1), (1, 3, 2)):
            b.faces.new([g[i] for i in t])

    def poke(b, along, high):
        """a new corner inside the biggest face: `along` its first edge (0 to 1), `high` metres off it"""
        f = big(b)
        p, q = [v.co.copy() for v in f.edges[0].verts]
        far = next(v.co.copy() for v in f.verts if v not in f.edges[0].verts)
        off = (far - p) - (far - p).project(q - p)
        v = bmesh.ops.poke(b, faces=[f])["verts"][0]
        v.co = p.lerp(q, along) + off.normalized() * high

    thin = limits.sliver_height(LENGTH)
    def low(b): poke(b, .02, thin * .7)            # too flat, but no corner over 179 degrees
    def straight(b): poke(b, .5, thin * 1.2)       # high enough, but a corner over 179 degrees
    def flat(b): poke(b, .5, 0)
    def strip(b): poke(b, .5, .03)                 # about 33:1: listed, not failed

    faults = ((hole, "open edges"), (flip, "flipped winding"), (wall, "non-manifold edges"), (loose, "loose verts"), (double, "double faces"), (twin, "overlapping verts"),
              (zero, "zero-length edges"), (tjoint, "T-junctions"), (island, "stray shells"), (insideout, "inside-out shells"), (through, "crossing faces"),
              (fold, "folds at a corner"), (low, "slivers"), (straight, "slivers"), (flat, "zero-area faces"), (bowtie, "bowtie verts"))
    missed = []

    def run(plant):
        b = base()
        if plant:
            plant(b)
        r = shape.check(b, LENGTH)
        info = {f: (shape.height(*shape.coords(f))[0], limits.widest_corner(*(e.calc_length() for e in f.edges))) for f in b.faces}
        b.free()
        return r, list(info.values())
    (counts, _, warn), _ = run(None)
    if any(counts.values()) or warn:
        missed.append(f"clean cube failed: { {k: v for k, v in counts.items() if v} } {warn}")
    if set(counts) != {k for _, k in faults}:
        missed.append(f"checks without a planted fault: {set(counts) ^ {k for _, k in faults}}")
    for plant, key in faults:
        (r, _, _), info = run(plant)
        ok = r[key] > 0
        if plant is low:       # each half of the sliver rule on its own
            ok = ok and max(c for _, c in info) <= limits.MAX_CORNER
        if plant is straight:
            ok = ok and min(h for h, _ in info) >= thin
        say("PROVE shape %-10s %-22s %s" % (plant.__name__, key, "ok" if ok else "MISSED"))
        if not ok:
            missed.append(f"shape: {plant.__name__}")
    (r, _, warn), _ = run(strip)
    ok = bool(warn) and not any(r.values())
    say("PROVE shape %-10s %-22s %s" % ("strip", "listed, not failed", "ok" if ok else "MISSED"))
    if not ok:
        missed.append(f"shape: strip { {k: v for k, v in r.items() if v} } {warn}")
    return missed


if __name__ == "__main__":
    missed = prove_gate()
    try:
        import bpy  # noqa: F401
    except ImportError:
        print("PROVE shape check SKIPPED: no Blender here")
    else:
        missed += prove_shape()
    print("PROVE", "ALL CAUGHT" if not missed else f"{len(missed)} MISSED: {missed}")
    sys.stdout.flush()
    os._exit(1 if missed else 0)      # Blender would otherwise return 0
