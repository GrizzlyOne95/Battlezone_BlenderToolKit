# Battlezone 98R Blender ToolKit
# Copyright (C) 2024-2026 "GrizzlyOne95" and contributors
#
# This file is part of BZ98R Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""bpy-free binary Ogre ``.mesh`` export gate.

Reads a binary ``.mesh`` directly via ``MeshSerializer(f, ogre_space=True)``
with zero XML round-trip and zero subprocesses (and without needing a sibling
``.skeleton`` file), then validates geometry, normals, tangents, UVs, skinning,
manifoldness, UV-seam alignment with hard edges, and outward-facing solid
volumes.

CLI usage::

    python mesh_gate.py <mesh> [--budget N] [--hard DEG]
"""

from __future__ import annotations

import argparse
from collections import Counter
import os
import sys
import types

import numpy as np


def _ensure_codec():
    """Import ogre_xml_codec helpers without triggering bz98tools/__init__.py (bpy)."""
    try:
        from . import ogre_xml_codec

        return ogre_xml_codec
    except (ImportError, ValueError):
        pass

    ogretools_dir = os.path.dirname(os.path.abspath(__file__))
    pkg_dir = os.path.dirname(ogretools_dir)
    if "bz98tools" not in sys.modules:
        pkg = types.ModuleType("bz98tools")
        pkg.__path__ = [pkg_dir]
        sys.modules["bz98tools"] = pkg
    if "bz98tools.ogretools" not in sys.modules:
        subpkg = types.ModuleType("bz98tools.ogretools")
        subpkg.__path__ = [ogretools_dir]
        sys.modules["bz98tools.ogretools"] = subpkg

    from bz98tools.ogretools import ogre_xml_codec

    return ogre_xml_codec


_codec = _ensure_codec()
MeshSerializer = _codec.MeshSerializer
OT = _codec.OT
VES = _codec.VES
_decode_vertex_element_array = _codec._decode_vertex_element_array


def read_mesh_arrays(mesh_path: str, submesh_index: int = 0) -> dict:
    """Read a binary Ogre ``.mesh`` directly into numpy arrays (Ogre space).

    Returns a dict with keys:
        submesh_count, material, skeleton_name, faces, positions, normals,
        uvs, tangents, bone_counts
    """
    with open(mesh_path, "rb") as f:
        mesh = MeshSerializer(f, ogre_space=True).read()

    ns = len(mesh.submesh_list)
    if ns == 0:
        raise ValueError(f"Mesh has no submeshes: {mesh_path}")
    if submesh_index < 0 or submesh_index >= ns:
        raise IndexError(
            f"submesh_index {submesh_index} out of range for {ns} submesh(es)"
        )

    sm = mesh.submesh_list[submesh_index]
    idx = sm.get_index_array()
    if idx is None or len(idx) == 0:
        faces = np.zeros((0, 3), dtype=np.int64)
    elif sm.operation_type == OT.TRIANGLE_LIST:
        tri_count = len(idx) // 3
        faces = np.asarray(idx[: tri_count * 3], dtype=np.int64).reshape(-1, 3)
    else:
        raise ValueError(
            f"Unsupported submesh operation type for export gate: {OT.label(sm.operation_type)}"
        )

    vd = mesh.shared_vertex_data if sm.use_shared_vertices else sm.vertex_data
    positions = None
    normals = None
    uvs = None
    tangents = None

    if vd is not None and vd.vertex_count > 0:
        vcount = vd.vertex_count
        for bind_index, vb in vd.vertex_buffers():
            raw_buf = bytes(vb.buffer)
            elements = sorted(
                vd.vertex_declaration.list_by_source(bind_index),
                key=lambda e: (e.offset, e.index),
            )
            for ve in elements:
                if ve.semantic == VES.POSITION and positions is None:
                    positions = _decode_vertex_element_array(
                        raw_buf, vcount, vb.vertex_size, ve
                    ).astype(np.float32, copy=False)
                elif ve.semantic == VES.NORMAL and normals is None:
                    normals = _decode_vertex_element_array(
                        raw_buf, vcount, vb.vertex_size, ve
                    ).astype(np.float32, copy=False)
                elif ve.semantic == VES.TEXTURE_COORDINATES and uvs is None:
                    arr = _decode_vertex_element_array(
                        raw_buf, vcount, vb.vertex_size, ve
                    ).astype(np.float32, copy=False)
                    uvs = arr[:, :2] if arr.shape[1] >= 2 else arr
                elif ve.semantic == VES.TANGENT and tangents is None:
                    tangents = _decode_vertex_element_array(
                        raw_buf, vcount, vb.vertex_size, ve
                    ).astype(np.float32, copy=False)

    if sm.use_shared_vertices and mesh.bone_assignment_map:
        vbas = mesh.bone_assignments()
    elif sm.bone_assignment_map:
        vbas = sm.bone_assignments()
    elif mesh.bone_assignment_map:
        vbas = mesh.bone_assignments()
    else:
        vbas = ()
    bone_counts = Counter(int(a.vertex_index) for a in vbas)

    return {
        "submesh_count": ns,
        "material": sm.material_name or "",
        "skeleton_name": mesh.skeleton_name or "",
        "faces": faces,
        "positions": positions,
        "normals": normals,
        "uvs": uvs,
        "tangents": tangents,
        "bone_counts": bone_counts,
    }


def _find_connected_components(n_faces: int, welded_faces: np.ndarray) -> np.ndarray:
    """Group faces into connected components across shared welded edges."""
    parent = list(range(n_faces))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edge_owner: dict[tuple[int, int], int] = {}
    for fi in range(n_faces):
        f = welded_faces[fi]
        for j in range(3):
            x, y = int(f[j]), int(f[(j + 1) % 3])
            key = (x, y) if x < y else (y, x)
            prev = edge_owner.get(key)
            if prev is None:
                edge_owner[key] = fi
            else:
                ra, rb = find(prev), find(fi)
                if ra != rb:
                    parent[ra] = rb

    roots: dict[int, int] = {}
    labels = np.empty(n_faces, dtype=np.int64)
    for fi in range(n_faces):
        r = find(fi)
        cid = roots.get(r)
        if cid is None:
            cid = len(roots)
            roots[r] = cid
        labels[fi] = cid
    return labels


def run_gate(
    mesh_path: str,
    *,
    budget: int | None = None,
    hard: float = 52.0,
    body=None,
    part=None,
    require_one_material: bool = True,
    require_tangents: bool = True,
    require_bones: bool | None = None,
    check_solids: bool = True,
    submesh_index: int = 0,
    quiet: bool = False,
) -> dict:
    """Run export-gate checks on a binary Ogre ``.mesh`` file.

    Returns a dict:
        ok (bool), failures (dict), triangles (int), vertices (int),
        submeshes (int), volumes (dict[int, float]), seam_issues (list)
    """
    data = read_mesh_arrays(mesh_path, submesh_index=submesh_index)
    ns = data["submesh_count"]
    F = data["faces"]
    P = data["positions"]
    N = data["normals"]
    U = data["uvs"]
    T = data["tangents"]
    B = data["bone_counts"]
    skel = data["skeleton_name"]

    bad: dict[str, object] = {}

    def need(key: str, ok: bool, val: object = "") -> None:
        if not ok:
            bad[key] = val

    need("has positions", P is not None and len(P) > 0)
    need("has normals", N is not None and len(N) > 0)
    need("has faces", len(F) > 0)

    if bad:
        result = {
            "ok": False,
            "failures": bad,
            "triangles": int(len(F)),
            "vertices": int(len(P)) if P is not None else 0,
            "submeshes": ns,
            "volumes": {},
            "seam_issues": [],
        }
        if not quiet:
            print(
                f"EXPORT GATE {os.path.basename(mesh_path)}: "
                f"{result['triangles']} triangles, {result['vertices']} vertices {bad}"
            )
        return result

    if require_one_material:
        need("one material", ns == 1, ns)
    if budget is not None:
        need("triangle budget", len(F) <= budget, len(F))

    explicit_body = body is not None
    if explicit_body:
        body_arr = np.asarray(body)
        need("face count", len(F) == len(body_arr), (len(F), len(body_arr)))
    else:
        body_arr = None

    part_arr = np.asarray(part) if part is not None else None

    finite_arrays = [x for x in (P, N, U, T) if x is not None]
    need("numbers", all(np.isfinite(x).all() for x in finite_arrays))

    need("unit normals", float(abs(np.linalg.norm(N, axis=1) - 1.0).max()) < 0.01)

    if T is not None:
        t_len_err = float(abs(np.linalg.norm(T[:, :3], axis=1) - 1.0).max())
        t_dot_err = float(abs((N * T[:, :3]).sum(1)).max())
        need("unit tangents", t_len_err < 0.01, t_len_err)
        need("tangent across normal", t_dot_err < 0.1, t_dot_err)
    elif require_tangents:
        need("tangents present", False, "missing")

    check_bones = require_bones if require_bones is not None else bool(skel or B)
    if check_bones:
        max_b = max(B.values()) if B else 0
        need("one bone per vertex", len(B) == len(P) and max_b == 1, (len(B), len(P), max_b))

    if U is not None:
        need("uv range", bool(U.min() >= 0.0 and U.max() <= 1.0), (float(U.min()), float(U.max())))
        u_tri = U[F]
        a = u_tri[:, 1] - u_tri[:, 0]
        b = u_tri[:, 2] - u_tri[:, 0]
        uv_cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
        uvs = np.sign(uv_cross)
        need("uv area", bool((np.abs(uv_cross) > 1e-9).all()))
    else:
        uvs = np.zeros(len(F), dtype=np.float32)

    _, inv = np.unique(P.round(4), axis=0, return_inverse=True)
    w = inv.ravel()[F]
    q = P[F]
    fn = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
    ar = np.linalg.norm(fn, axis=1)
    need("zero-area faces", bool((ar > 2e-6).all()))
    fn = fn / np.maximum(ar, 1e-12)[:, None]
    need("double faces", max(Counter(map(tuple, np.sort(w, 1))).values()) == 1)

    face_normal_dot = (N[F].mean(1) * fn).sum(1)
    need(
        "normals follow faces",
        bool((face_normal_dot > 0.3).all()),
        int((face_normal_dot <= 0.3).sum()),
    )

    vol: dict[int, float] = {}
    seam_issues: list[tuple] = []
    soft = 0
    e_open = 0
    e_many = 0
    e_flip = 0
    unseamed = 0

    if check_solids and (not explicit_body or len(F) == len(body_arr)):
        if not explicit_body:
            body_arr = _find_connected_components(len(F), w)

        cos_hard = float(np.cos(np.radians(hard + 1.0)))
        for k in np.unique(body_arr):
            I = np.where(body_arr == k)[0]
            par = {int(i): int(i) for i in I}
            E: dict[tuple[int, int], list[tuple[int, bool, int, int]]] = {}

            def fd(x: int) -> int:
                while par[x] != x:
                    par[x] = par[par[x]]
                    x = par[x]
                return x

            for i in I:
                ii = int(i)
                for j in range(3):
                    x, y = int(w[ii, j]), int(w[ii, (j + 1) % 3])
                    E.setdefault((min(x, y), max(x, y)), []).append(
                        (ii, x < y, int(F[ii, j]), int(F[ii, (j + 1) % 3]))
                    )

            for L in E.values():
                if len(L) < 2:
                    e_open += 1
                    continue
                if len(L) > 2:
                    e_many += 1
                    continue
                (i, d, x0, y0), (m, h, x1, y1) = L
                if d == h:
                    e_flip += 1
                par[fd(i)] = fd(m)
                if d != h:
                    x1, y1 = y1, x1
                split_n = (
                    max(
                        float(np.linalg.norm(N[x0] - N[x1])),
                        float(np.linalg.norm(N[y0] - N[y1])),
                    )
                    > 0.05
                )
                if U is not None:
                    mirror = (
                        float(np.abs(P[[x0, y0], 0]).max()) < 1e-4
                        and uvs[i] != uvs[m]
                    )
                    split_uv = mirror or (
                        max(
                            float(np.linalg.norm(U[x0] - U[x1])),
                            float(np.linalg.norm(U[y0] - U[y1])),
                        )
                        > 1e-5
                    )
                else:
                    split_uv = False

                dot_fn = float(fn[i] @ fn[m])
                if split_n and not split_uv:
                    unseamed += 1
                if not split_uv and (split_n or dot_fn < cos_hard):
                    p0 = part_arr[i] if part_arr is not None else int(k)
                    p1 = part_arr[m] if part_arr is not None else int(k)
                    angle_deg = int(np.degrees(np.arccos(np.clip(dot_fn, -1.0, 1.0))))
                    seam_issues.append(
                        (p0, p1, q[i].mean(0).round(2).tolist(), angle_deg)
                    )
                if dot_fn < cos_hard and not split_uv:
                    soft += 1

            n_shells = len({fd(int(i)) for i in I})
            if explicit_body:
                need(f"solid {int(k)} is one shell", n_shells == 1, n_shells)
            signed_vol = round(
                float((q[I, 0] * np.cross(q[I, 1], q[I, 2])).sum() / 6.0), 2
            )
            vol[int(k)] = signed_vol
            need(f"solid {int(k)} faces outward", signed_vol > 0, vol)

        for label, count in (
            ("open edges", e_open),
            ("edges with 3+ faces", e_many),
            ("flipped faces", e_flip),
            ("hard edges without a UV seam", unseamed),
            ("sharp edges left smooth", soft),
        ):
            need(label, count == 0, count)

    result = {
        "ok": len(bad) == 0,
        "failures": bad,
        "triangles": int(len(F)),
        "vertices": int(len(P)),
        "submeshes": ns,
        "volumes": vol,
        "seam_issues": seam_issues,
    }

    if not quiet:
        status = "OK" if result["ok"] else bad
        print(
            f"EXPORT GATE {os.path.basename(mesh_path)}: "
            f"{result['triangles']} triangles, {result['vertices']} vertices, "
            f"{len(vol)} closed solids {vol} {status}"
        )
        for item in seam_issues[:12]:
            print("   ", *item)

    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Binary Ogre .mesh export gate (no bpy, no XML round-trip)."
    )
    parser.add_argument("mesh", help="Path to binary Ogre .mesh file")
    parser.add_argument(
        "--budget", type=int, default=None, help="Maximum allowed triangle count"
    )
    parser.add_argument(
        "--hard",
        type=float,
        default=52.0,
        help="Hard-edge angle threshold in degrees (default: 52)",
    )
    parser.add_argument(
        "--allow-multi-material",
        action="store_true",
        help="Allow meshes with more than 1 submesh/material",
    )
    parser.add_argument(
        "--no-tangents",
        action="store_true",
        help="Do not fail if vertex tangents are absent",
    )
    parser.add_argument(
        "--require-bones",
        action="store_true",
        help="Require exactly 1 bone assignment per vertex even without a skeleton link",
    )
    parser.add_argument(
        "--no-solids",
        action="store_true",
        help="Skip closed-solid / manifold / UV-seam topology checks",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="Suppress summary output"
    )
    args = parser.parse_args(argv)

    res = run_gate(
        args.mesh,
        budget=args.budget,
        hard=args.hard,
        require_one_material=not args.allow_multi_material,
        require_tangents=not args.no_tangents,
        require_bones=True if args.require_bones else None,
        check_solids=not args.no_solids,
        quiet=args.quiet,
    )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
