"""Shape check of one rigid body, needs Blender (bpy, bmesh). It only reads: it never welds, tidies or moves anything.
Taken from check() in the units' weld.py; the slivers now follow limits.py and long thin strips are listed, not failed."""
import bmesh
from collections import Counter
from mathutils import kdtree
from mathutils.bvhtree import BVHTree

import limits


def coords(f):
    return [v.co for v in f.verts]


def height(a, b, c):
    """height over the longest side, longest side"""
    side = max((a - b).length, (b - c).length, (c - a).length)
    return ((b - a).cross(c - a).length / side if side > 1e-9 else 0.0), side


def volume(faces):
    return sum(f.verts[0].co.dot(f.verts[1].co.cross(f.verts[2].co)) / 6 for f in faces)


def shells(bm):
    todo, out = set(bm.faces), []
    while todo:
        queue, found = [todo.pop()], []
        while queue:
            f = queue.pop()
            found.append(f)
            for v in f.verts:
                for g in v.link_faces:
                    if g in todo:
                        todo.discard(g)
                        queue.append(g)
        out.append(found)
    return out


def corner_folds(bm, tree, tol):
    """faces that share exactly one vertex and still pass through each other"""
    out = []
    for i, j in tree.overlap(tree):
        if i == j:
            continue
        f, g = bm.faces[i], bm.faces[j]
        shared = set(f.verts) & set(g.verts)
        if len(shared) != 1:
            continue
        p, q = [v.co for v in f.verts if v not in shared]
        a, b, c = coords(g)
        n = (b - a).cross(c - a)
        if n.length < 1e-12:
            continue
        n.normalize()
        h0, h1 = (p - a).dot(n), (q - a).dot(n)
        if h0 * h1 >= 0 or min(abs(h0), abs(h1)) < tol:
            continue
        x = p.lerp(q, h0 / (h0 - h1))
        inside = min((b - a).cross(x - a).dot(n) / (b - a).length, (c - b).cross(x - b).dot(n) / (c - b).length, (a - c).cross(x - c).dot(n) / (a - c).length)
        if inside > tol:
            out.append(f)
    return out


def from_arrays(points, faces):
    """bmesh of welded points (n x 3, metres) and triangles. Returns it with the number of faces Blender refused as exact doubles."""
    bm = bmesh.new()
    used = {}
    refused = 0
    for f in faces:
        vs = []
        for i in f:
            i = int(i)
            if i not in used:
                used[i] = bm.verts.new([float(x) for x in points[i]])
            vs.append(used[i])
        try:
            bm.faces.new(vs)
        except ValueError:
            refused += 1
    return bm, refused


def check(bm, length, islands=1):
    """bm: triangles in metres. length: longest side of the whole model, not of this body.
    Returns (counts, places, warnings); a count over 0 is a failure."""
    bm.normal_update()
    for seq in (bm.verts, bm.edges, bm.faces):
        seq.index_update()
        seq.ensure_lookup_table()
    if any(len(f.verts) != 3 for f in bm.faces):
        raise ValueError("triangulate a copy first")
    k = limits.small(length)
    tol, thin = 1e-3 * k, limits.sliver_height(length)
    counts, places = {}, {}

    def put(name, items, at):
        counts[name] = len(items)
        places[name] = [tuple(round(c, 3) for c in at(x)) for x in items[:6]]

    def mid(f):
        return f.calc_center_median()

    def middle(e):
        return (e.verts[0].co + e.verts[1].co) / 2

    def corner(f):
        a, b, c = coords(f)
        return limits.widest_corner((a - b).length, (b - c).length, (c - a).length)

    put("open edges", [e for e in bm.edges if len(e.link_faces) < 2], middle)
    put("non-manifold edges", [e for e in bm.edges if len(e.link_faces) > 2], middle)
    put("bowtie verts", [v for v in bm.verts if v.link_faces and not v.is_manifold and all(len(e.link_faces) == 2 for e in v.link_edges)], lambda v: v.co)
    put("loose verts", [v for v in bm.verts if not v.link_faces], lambda v: v.co)
    seen = Counter(frozenset(f.verts) for f in bm.faces)
    put("double faces", [f for f in bm.faces if seen[frozenset(f.verts)] > 1], mid)
    put("flipped winding", [e for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous], middle)
    kd = kdtree.KDTree(len(bm.verts))
    for v in bm.verts:
        kd.insert(v.co, v.index)
    kd.balance()
    put("overlapping verts", [v for v in bm.verts if len(kd.find_range(v.co, tol)) > 1], lambda v: v.co)
    put("zero-length edges", [e for e in bm.edges if e.calc_length() < 1e-4 * k], middle)
    size = {f: height(*coords(f)) for f in bm.faces}
    put("zero-area faces", [f for f in bm.faces if f.calc_area() < 1e-6 * k * k or size[f][0] < 2e-5 * k], mid)
    put("slivers", [f for f in bm.faces if size[f][0] < thin or corner(f) > limits.MAX_CORNER], mid)
    tree = BVHTree.FromBMesh(bm)
    put("crossing faces", [bm.faces[a] for a, b in tree.overlap(tree) if a < b and not set(bm.faces[a].verts) & set(bm.faces[b].verts)], mid)
    put("folds at a corner", corner_folds(bm, tree, 1e-4 * k), mid)
    on_edge = []
    for e in bm.edges:
        a, b = e.verts
        d = b.co - a.co
        long = d.length
        for c, i, _ in kd.find_range((a.co + b.co) / 2, long / 2):
            if i in (a.index, b.index) or not long:
                continue
            t = (c - a.co).dot(d) / long / long
            if 1e-3 < t < 0.999 and (a.co + d * t - c).length < tol:
                on_edge.append(bm.verts[i])
    put("T-junctions", on_edge, lambda v: v.co)
    parts = shells(bm)
    put("stray shells", [s[0] for s in sorted(parts, key=len)[:max(len(parts) - islands, 0)]], mid)
    put("inside-out shells", [s[0] for s in parts if volume(s) < 0 and all(len(e.link_faces) == 2 for f in s for e in f.edges)], mid)
    long_faces = [f for f in bm.faces if size[f][1] / max(size[f][0], 1e-9) > limits.WARN_RATIO]
    warnings = {"longer than %g:1" % limits.WARN_RATIO: len(long_faces)} if long_faces else {}
    return counts, places, warnings
