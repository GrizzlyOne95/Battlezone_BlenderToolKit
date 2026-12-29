"""Export gate on the finished .mesh: what the player gets. Reads it with the toolkit's ogre_xml_codec.py, never OgreXMLConverter.exe.
Needs numpy, not Blender. Reads only; the temporary XML goes into a temporary folder."""
import importlib.util
import os
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, namedtuple

import numpy as np

import limits

CODEC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bz98tools", "ogretools", "ogre_xml_codec.py")
Mesh = namedtuple("Mesh", "materials material faces points normals uvs tangents weights bone")      # material: per face; weights: bones per vertex; bone: heaviest bone per vertex
_codec = None


def codec():
    global _codec
    if _codec is None:
        spec = importlib.util.spec_from_file_location("ogre_xml_codec", CODEC)
        _codec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_codec)
    return _codec


def read(path):
    """a .mesh (the skeleton isn't needed) or an Ogre .mesh.xml"""
    if path.lower().endswith(".xml"):
        return parse(ET.parse(path).getroot())
    with tempfile.TemporaryDirectory() as d:
        xml = os.path.join(d, "m.mesh.xml")
        codec().convert_file(path, xml, quiet=True)
        return parse(ET.parse(xml).getroot())


def parse(root):
    names, material, faces, base = [], [], [], 0
    col = {"position": [], "normal": [], "texcoord": [], "tangent": []}
    keys = {"position": "xyz", "normal": "xyz", "texcoord": "uv", "tangent": "xyz"}
    weights, bone = Counter(), {}
    for s, sub in enumerate(root.findall(".//submesh")):
        if sub.get("usesharedvertices") == "true":
            raise ValueError("shared vertices are not supported: export each submesh with its own")
        if sub.get("operationtype", "triangle_list") != "triangle_list":
            raise ValueError("not a triangle list")
        names.append(sub.get("material"))
        F = [[int(f.get(k)) + base for k in ("v1", "v2", "v3")] for f in sub.iter("face")]
        faces += F
        material += [s] * len(F)
        geometry = sub.find("geometry")
        n = int(geometry.get("vertexcount"))
        for tag, out in col.items():
            got = [v.find(tag) for b in geometry.iter("vertexbuffer") for v in b.iter("vertex")]
            got = [[float(e.get(k)) for k in keys[tag]] for e in got if e is not None][:n]      # the first UV set only
            out += got if len(got) == n else [[np.nan] * len(keys[tag])] * n
        for a in sub.iter("vertexboneassignment"):
            i, w = int(a.get("vertexindex")) + base, float(a.get("weight", 1))
            if w <= 0:
                continue
            weights[i] += 1
            if w > bone.get(i, (0, 0))[0]:
                bone[i] = (w, int(a.get("boneindex")))
        base += n
    arr = {k: np.array(v, float).reshape(-1, len(keys[k])) for k, v in col.items()}
    return Mesh(names, np.array(material, int), np.array(faces, int).reshape(-1, 3), arr["position"], arr["normal"], arr["texcoord"], arr["tangent"],
                np.array([weights[i] for i in range(base)], int), np.array([bone.get(i, (0, -1))[1] for i in range(base)], int))


def weld(points):
    """index of the welded point for every vertex: the export splits vertices at UV seams and hard edges"""
    _, first, index = np.unique(points.round(4), axis=0, return_index=True, return_inverse=True)
    return first[index.ravel()]


def bodies_of(m):
    """one body per bone, from the first corner of each face. Pass your own list when one bone carries several closed solids."""
    return m.bone[m.faces[:, 0]]


def length_of(m):
    return float(np.ptp(m.points[np.unique(m.faces)], axis=0).max())


def examine(m, budget, length=None, body=None, max_materials=1, weighted=False, tiling=(), hard=52):
    """Returns {check: count}; a count over 0 is a failure. tiling: materials whose UVs may leave 0 to 1."""
    F, P, N, U, T = m.faces, m.points, m.normals, m.uvs, m.tangents
    k = limits.small(length or length_of(m))
    R = {}
    if body is None:
        body = bodies_of(m)
    elif len(body) != len(F):
        return {"faces missing from the bodies list": abs(len(body) - len(F)) or 1}
    body = np.asarray(body)
    R["materials over the limit"] = max(len(m.materials) - max_materials, 0)
    R["triangles over budget"] = max(len(F) - budget, 0)
    R["missing or broken numbers"] = int(sum((~np.isfinite(x)).any(1).sum() for x in (P, N, U, T)))
    if R["missing or broken numbers"]:
        return R
    unit_n, unit_t = np.linalg.norm(N, axis=1), np.linalg.norm(T, axis=1)
    R["normals not unit length"] = int((abs(unit_n - 1) >= .01).sum())
    R["tangents not unit length"] = int((abs(unit_t - 1) >= .01).sum())
    R["tangent not across normal"] = int((abs((N * T).sum(1)) >= .1).sum())
    R["vertices without a bone"] = int((m.weights == 0).sum())
    R["vertices on several bones"] = 0 if weighted else int((m.weights > 1).sum())
    free = np.array([n in tiling for n in m.materials], bool)[m.material]
    u = U[F]
    R["UVs outside 0 to 1"] = int((((u < 0) | (u > 1)).any((1, 2)) & ~free).sum())
    a, b = u[:, 1] - u[:, 0], u[:, 2] - u[:, 0]
    turn = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    R["faces without UV area"] = int((abs(turn) <= 1e-9).sum())
    side = np.sign(turn)
    w = weld(P)[F]
    q = P[F]
    cross = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
    twice = np.linalg.norm(cross, axis=1)
    R["zero-area faces"] = int((twice <= 2e-6 * k * k).sum())
    fn = cross / np.maximum(twice, 1e-12)[:, None]
    R["double faces"] = sum(c - 1 for c in Counter(map(tuple, np.sort(w, 1))).values())
    R["normals against their face"] = int(((N[F].mean(1) * fn).sum(1) <= .3).sum())
    names = ("open edges", "edges with 3+ faces", "flipped faces", "hard edges without a UV seam", "sharp edges left smooth", "separate pieces", "inward solids")
    R.update(dict.fromkeys(names, 0))
    limit = np.cos(np.radians(hard + 1))
    for one in np.unique(body):
        I = np.where(body == one)[0]
        parent = {i: i for i in I}
        edges = {}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for i in I:
            for j in range(3):
                x, y = int(w[i, j]), int(w[i, (j + 1) % 3])
                edges.setdefault((min(x, y), max(x, y)), []).append((i, x < y, F[i, j], F[i, (j + 1) % 3]))
        for L in edges.values():
            R["open edges"] += len(L) < 2
            R["edges with 3+ faces"] += len(L) > 2
            if len(L) != 2:
                continue
            (i, d, x0, y0), (n, h, x1, y1) = L
            R["flipped faces"] += d == h
            parent[find(i)] = find(n)
            if d != h:
                x1, y1 = y1, x1
            split_n = max(np.linalg.norm(N[x0] - N[x1]), np.linalg.norm(N[y0] - N[y1])) > .05
            mirror = np.abs(P[[x0, y0], 0]).max() < 1e-4 and side[i] != side[n]      # on the centre line the picture turns round: an island border as well
            split_uv = mirror or m.material[i] != m.material[n] or max(np.linalg.norm(U[x0] - U[x1]), np.linalg.norm(U[y0] - U[y1])) > 1e-5
            R["hard edges without a UV seam"] += bool(split_n and not split_uv)
            R["sharp edges left smooth"] += bool(fn[i] @ fn[n] < limit and not split_uv)
        R["separate pieces"] += len({find(i) for i in I}) - 1
        R["inward solids"] += bool((q[I, 0] * np.cross(q[I, 1], q[I, 2])).sum() <= 0)
    return {k: int(v) for k, v in R.items()}
