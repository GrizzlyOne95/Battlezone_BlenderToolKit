"""Unit tests for the bpy-free binary Ogre .mesh export gate (mesh_gate.py)."""

import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bootstrap  # noqa: E402,F401

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_ROOT, rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


codec = _load("ogre_xml_codec", "bz98tools/ogretools/ogre_xml_codec.py")
mesh_gate = _load("mesh_gate", "bz98tools/ogretools/mesh_gate.py")

Mesh = codec.Mesh
MeshSerializer = codec.MeshSerializer
OT = codec.OT
VES = codec.VES
VET = codec.VET


def _build_cube_mesh(
    *,
    shared_geometry: bool = False,
    flip_winding: bool = False,
    drop_last_face: bool = False,
    share_uv_across_seam: bool = False,
    uv_out_of_range: bool = False,
    bad_normal: bool = False,
    bad_tangent: bool = False,
    with_tangents: bool = True,
    with_bones: bool = True,
    double_bone_on_v0: bool = False,
    extra_submesh: bool = False,
) -> Mesh:
    """Build a 1x1x1 closed cube binary Mesh with 6 separate UV islands."""
    # 6 faces: (normal, tangent, 4 CCW corners when viewed from outside)
    # Place each face in its own UV island inside [0.02, 0.98] to ensure UV seams
    # on all 90-degree edges.
    face_specs = [
        ((0, 0, 1), (1, 0, 0), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))),
        ((0, 0, -1), (-1, 0, 0), ((1, 0, 0), (0, 0, 0), (0, 1, 0), (1, 1, 0))),
        ((1, 0, 0), (0, 1, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
        ((-1, 0, 0), (0, -1, 0), ((0, 1, 0), (0, 0, 0), (0, 0, 1), (0, 1, 1))),
        ((0, 1, 0), (-1, 0, 0), ((1, 1, 0), (0, 1, 0), (0, 1, 1), (1, 1, 1))),
        ((0, -1, 0), (1, 0, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
    ]

    verts = []
    indices = []
    for fi, (nrm, tan, corners) in enumerate(face_specs):
        base = len(verts)
        # 3x2 grid of disjoint UV islands inside [0.05, 0.95]
        col = fi % 3
        row = fi // 3
        u0, u1 = 0.05 + col * 0.31, 0.05 + col * 0.31 + 0.25
        v0, v1 = 0.05 + row * 0.48, 0.05 + row * 0.48 + 0.40
        uvs = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        if share_uv_across_seam and fi == 2:
            # Make face 2 (+X) share the exact UV coords of face 0 (+Z) on its shared edge
            # (corners (1,0,1) and (1,1,1) are corners 1 and 2 of face 0: (u1_f0, v0_f0) and (u1_f0, v1_f0))
            u0_f0, u1_f0 = 0.05, 0.30
            v0_f0, v1_f0 = 0.05, 0.45
            uvs = [(0.50, v0_f0), (0.50, v1_f0), (u1_f0, v1_f0), (u1_f0, v0_f0)]

        for ci, (pos, uv) in enumerate(zip(corners, uvs)):
            px, py, pz = pos
            nx, ny, nz = nrm
            tx, ty, tz = tan
            u, v = uv
            if uv_out_of_range and fi == 0 and ci == 0:
                u = 1.25
            if bad_normal and fi == 0 and ci == 0:
                nx, ny, nz = 0.0, 0.0, 2.5
            if bad_tangent and fi == 0 and ci == 0:
                # Parallel to normal
                tx, ty, tz = nx, ny, nz
            verts.append((px, py, pz, nx, ny, nz, u, v, tx, ty, tz, 1.0))

        t0 = (base, base + 1, base + 2)
        t1 = (base, base + 2, base + 3)
        if flip_winding:
            t0 = (t0[0], t0[2], t0[1])
            t1 = (t1[0], t1[2], t1[1])
        indices.extend(t0)
        if not (drop_last_face and fi == len(face_specs) - 1):
            indices.extend(t1)

    mesh = Mesh()
    mesh.skeletally_animated = with_bones
    if with_bones:
        mesh.skeleton_name = "cube.skeleton"

    def _populate_vd(vd):
        vd.set_vertex_count(len(verts))
        decl = vd.vertex_declaration
        decl.create_vertex_element(0, VET.FLOAT3, VES.POSITION, 0, 0)
        decl.create_vertex_element(0, VET.FLOAT3, VES.NORMAL, 12, 0)
        decl.create_vertex_element(0, VET.FLOAT2, VES.TEXTURE_COORDINATES, 24, 0)
        stride = 32
        if with_tangents:
            decl.create_vertex_element(0, VET.FLOAT4, VES.TANGENT, 32, 0)
            stride = 48
        buf = bytearray(len(verts) * stride)
        for i, v in enumerate(verts):
            if with_tangents:
                struct.pack_into("<12f", buf, i * stride, *v)
            else:
                struct.pack_into("<8f", buf, i * stride, *v[:8])
        vd.create_vertex_buffer(bytes(buf), 0, stride)

    sm = mesh.create_submesh()
    sm.material_name = "cube_mat"
    sm.use_shared_vertices = shared_geometry
    sm.operation_type = OT.TRIANGLE_LIST
    sm.indices_32_bit = False
    sm.index_count = len(indices)
    sm.set_index_buffer(np.asarray(indices, dtype="<u2").tobytes())

    if shared_geometry:
        _populate_vd(mesh.create_shared_vertex_data())
        if with_bones:
            for vi in range(len(verts)):
                mesh.create_bone_assignment(vi, 0, 1.0)
            if double_bone_on_v0:
                mesh.create_bone_assignment(0, 1, 0.5)
    else:
        _populate_vd(sm.create_vertex_data())
        if with_bones:
            for vi in range(len(verts)):
                sm.create_bone_assignment(vi, 0, 1.0)
            if double_bone_on_v0:
                sm.create_bone_assignment(0, 1, 0.5)

    if extra_submesh:
        sm2 = mesh.create_submesh()
        sm2.material_name = "extra_mat"
        sm2.use_shared_vertices = shared_geometry
        sm2.operation_type = OT.TRIANGLE_LIST
        sm2.indices_32_bit = False
        sm2.index_count = 3
        sm2.set_index_buffer(np.asarray(indices[:3], dtype="<u2").tobytes())
        if not shared_geometry:
            _populate_vd(sm2.create_vertex_data())

    return mesh


def _write_mesh(path: str, mesh: Mesh) -> None:
    with open(path, "wb") as f:
        MeshSerializer(f, ogre_space=True).write(mesh)


class MeshGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mesh_gate_")

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make(self, name="cube.mesh", **kwargs) -> str:
        path = os.path.join(self.tmp, name)
        _write_mesh(path, _build_cube_mesh(**kwargs))
        return path

    def test_clean_cube_passes_without_skeleton_file(self):
        path = self._make()
        arrays = mesh_gate.read_mesh_arrays(path)
        self.assertEqual(arrays["submesh_count"], 1)
        self.assertEqual(arrays["material"], "cube_mat")
        self.assertEqual(arrays["skeleton_name"], "cube.skeleton")
        self.assertEqual(arrays["faces"].shape, (12, 3))
        self.assertEqual(arrays["positions"].shape, (24, 3))
        self.assertEqual(arrays["normals"].shape, (24, 3))
        self.assertEqual(arrays["uvs"].shape, (24, 2))
        self.assertEqual(arrays["tangents"].shape, (24, 4))
        self.assertEqual(len(arrays["bone_counts"]), 24)

        res = mesh_gate.run_gate(path, budget=12, quiet=True)
        self.assertTrue(res["ok"], res["failures"])
        self.assertEqual(res["triangles"], 12)
        self.assertEqual(res["vertices"], 24)
        self.assertEqual(res["volumes"], {0: 1.0})

    def test_shared_geometry_passes(self):
        path = self._make(shared_geometry=True)
        res = mesh_gate.run_gate(path, budget=20, quiet=True)
        self.assertTrue(res["ok"], res["failures"])
        self.assertEqual(res["volumes"], {0: 1.0})

    def test_explicit_body_and_part_arrays(self):
        path = self._make()
        body = np.zeros(12, dtype=np.int32)
        part = ["hull"] * 12
        res = mesh_gate.run_gate(path, budget=20, body=body, part=part, quiet=True)
        self.assertTrue(res["ok"], res["failures"])

        res_bad_count = mesh_gate.run_gate(path, body=[0] * 10, quiet=True)
        self.assertFalse(res_bad_count["ok"])
        self.assertIn("face count", res_bad_count["failures"])

    def test_budget_failure(self):
        path = self._make()
        res = mesh_gate.run_gate(path, budget=10, quiet=True)
        self.assertFalse(res["ok"])
        self.assertIn("triangle budget", res["failures"])

    def test_open_edges_failure(self):
        path = self._make(drop_last_face=True)
        res = mesh_gate.run_gate(path, quiet=True)
        self.assertFalse(res["ok"])
        self.assertIn("open edges", res["failures"])

    def test_flipped_winding_failure(self):
        path = self._make(flip_winding=True)
        res = mesh_gate.run_gate(path, quiet=True)
        self.assertFalse(res["ok"])
        self.assertIn("normals follow faces", res["failures"])
        self.assertIn("solid 0 faces outward", res["failures"])

    def test_hard_edge_without_uv_seam_failure(self):
        path = self._make(share_uv_across_seam=True)
        res = mesh_gate.run_gate(path, quiet=True)
        self.assertFalse(res["ok"])
        self.assertIn("hard edges without a UV seam", res["failures"])
        self.assertTrue(len(res["seam_issues"]) > 0)

    def test_uv_range_and_normal_tangent_bone_failures(self):
        res_uv = mesh_gate.run_gate(self._make("uv.mesh", uv_out_of_range=True), quiet=True)
        self.assertIn("uv range", res_uv["failures"])

        res_n = mesh_gate.run_gate(self._make("n.mesh", bad_normal=True), quiet=True)
        self.assertIn("unit normals", res_n["failures"])

        res_t = mesh_gate.run_gate(self._make("t.mesh", bad_tangent=True), quiet=True)
        self.assertIn("tangent across normal", res_t["failures"])

        res_b = mesh_gate.run_gate(self._make("b.mesh", double_bone_on_v0=True), quiet=True)
        self.assertIn("one bone per vertex", res_b["failures"])

    def test_multi_material_and_optional_tangents(self):
        path_multi = self._make("multi.mesh", extra_submesh=True)
        self.assertIn("one material", mesh_gate.run_gate(path_multi, quiet=True)["failures"])
        self.assertTrue(
            mesh_gate.run_gate(path_multi, require_one_material=False, quiet=True)["ok"]
        )

        path_notan = self._make("notan.mesh", with_tangents=False, with_bones=False)
        self.assertIn("tangents present", mesh_gate.run_gate(path_notan, quiet=True)["failures"])
        self.assertTrue(
            mesh_gate.run_gate(path_notan, require_tangents=False, quiet=True)["ok"]
        )

    def test_cli_entry_point_and_subprocess(self):
        path_ok = self._make("cli_ok.mesh")
        path_bad = self._make("cli_bad.mesh", drop_last_face=True)

        self.assertEqual(mesh_gate.main([path_ok, "--budget", "12", "--hard", "52", "-q"]), 0)
        self.assertEqual(mesh_gate.main([path_ok, "--budget", "6", "-q"]), 1)
        self.assertEqual(mesh_gate.main([path_bad, "-q"]), 1)

        script = os.path.join(_ROOT, "bz98tools", "ogretools", "mesh_gate.py")
        proc = subprocess.run(
            [sys.executable, script, path_ok, "--budget", "12"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
