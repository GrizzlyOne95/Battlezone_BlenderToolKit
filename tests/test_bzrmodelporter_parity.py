# Battlezone 98R Blender ToolKit
# Copyright (C) 2024–2025 "GrizzlyOne95" and contributors
#
# This file is part of BZ98R Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Porter options shared with the Modding Toolbox's porter: --exact, --bands,
--materialnames, --texformat, --normals, the .map name strip, the bone scale
clamp and the per-model report. No game files are needed.

Run:
    python tests/run_tests.py
"""

import io
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
sys.path.insert(0, _REPO_ROOT)

import _bootstrap

_bootstrap.ensure_package()

import numpy as np  # noqa: E402

from bz98tools.bzrmodelporter import bzportmodels as bp  # noqa: E402
from bz98tools.bzrmodelporter import port_models as pm  # noqa: E402
from bz98tools.bzrmodelporter.bzgeo import Geo  # noqa: E402
from bz98tools.bzrmodelporter.exceptions import InvalidSettingError  # noqa: E402
from bz98tools.bzrmodelporter.spacial import UV, Color3, Transform, Vector3  # noqa: E402

FIXTURES = Path(_HERE) / "fixtures"


def make_geo(texture="avtank00.map"):
    """One quad in the XY plane (BZ x right, y up) with deliberately wrong stored normals."""
    geo = Geo()
    geo.vert_count = 4
    geo.vertex_pos_buffer = np.array(
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], dtype="<f4"
    ).tobytes()
    geo.vertex_normal_buffer = np.array([(0, 0, 1)] * 4, dtype="<f4").tobytes()
    face = geo.create_face(0)
    face.texture_name = texture
    face.color = Color3(10, 20, 30)
    for i in range(4):
        face.create_face_node(i, i, UV(float(i), 0.0))
    return geo


class SettingsTests(unittest.TestCase):
    def test_defaults_match_the_toolbox(self):
        s = pm.SettingsController()
        self.assertFalse(s.exact)
        self.assertEqual(s.normal_mode, pm.NormalMode.CORRECT)
        self.assertEqual(s.normals, "stored")
        self.assertEqual(s.material_names, "porter")
        self.assertEqual(s.texture_format, "dds")
        self.assertIsNone(s.bands)
        self.assertTrue(s.fixes_enabled())

    def test_exact_switches_every_option_off(self):
        s = pm.SettingsController(
            exact=True,
            normal_mode=pm.NormalMode.FLIP,
            normals="flat",
            material_names="model",
            texture_format="png",
            bands=(8,),
            stabilize_walker_cockpit=True,
        )
        self.assertFalse(s.fixes_enabled())
        self.assertEqual(s.normal_mode, pm.NormalMode.NONE)
        self.assertEqual(s.normals, "stored")
        self.assertEqual(s.material_names, "porter")
        self.assertEqual(s.texture_format, "dds")
        self.assertIsNone(s.bands)
        self.assertFalse(s.walker_cockpit_stabilization_enabled())

    def test_bad_choices_are_rejected(self):
        for kwargs in ({"normals": "bumpy"}, {"material_names": "x"}, {"texture_format": "tga"}):
            with self.assertRaises(InvalidSettingError):
                pm.SettingsController(**kwargs)

    def test_parse_bands(self):
        self.assertIsNone(pm.parse_bands(None))
        self.assertIsNone(pm.parse_bands(" "))
        self.assertEqual(pm.parse_bands("0, 4"), (0, 4))
        for bad in ("28", "-1", "a"):
            with self.assertRaises(ValueError):
                pm.parse_bands(bad)


class NamingTests(unittest.TestCase):
    def imodel(self, **kwargs):
        model = bp.InterModel(pm.SettingsController(**kwargs))
        model.name = "mymodel"
        model.flat_name = "mymodel_flat"
        return model

    def test_porter_names_are_the_original(self):
        model = self.imodel()
        self.assertEqual(bp.texture_out_name(model, "avtank00"), "avtank00_D.dds")
        self.assertEqual(model.create_material("BZBase_avtank00", "BZBase", "avtank00").name, "mymodel_BZBase_avtank00")

    def test_model_and_texture_names(self):
        model = self.imodel(material_names="model", texture_format="png")
        self.assertEqual(bp.texture_out_name(model, "avtank00"), "mymodel_avtank00_D.png")
        self.assertEqual(bp.texture_out_name(model, "mymodel_flat"), "mymodel_flat_D.png")
        self.assertEqual(model.create_material("x", "BZBase", "avtank00").name, "mymodel_avtank00")
        self.assertEqual(model.create_material("y", "BZBaseCockpit", "avtank01").name, "mymodel_avtank01_cockpit")
        model = self.imodel(material_names="texture")
        self.assertEqual(model.create_material("x", "BZBase", "avtank00").name, "avtank00")
        self.assertEqual(model.create_material("y", "BZBaseCockpit", "avtank00").name, "avtank00_cockpit")

    def test_texture_with_extension_is_stripped_unless_exact(self):
        self.assertEqual(bp.texture_out_name(self.imodel(), "foo.tga"), "foo_D.dds")
        self.assertEqual(bp.texture_out_name(self.imodel(exact=True), "foo.tga"), "foo.tga_D.dds")

    def test_texformat_none_disables_writing(self):
        self.assertFalse(bp.texture_write_enabled(pm.SettingsController(texture_format="none")))
        self.assertTrue(bp.texture_write_enabled(pm.SettingsController()))

    def test_material_string_points_at_the_given_file(self):
        text = bp.create_material_string("m", "BZBase", "avtank00", "mymodel_avtank00_D.png")
        self.assertIn("DiffuseMap mymodel_avtank00_D.png", text)
        self.assertIn("DiffuseMap avtank00_D.dds", bp.create_material_string("m", "BZBase", "avtank00"))


class GeometryTests(unittest.TestCase):
    def igeom(self, source="stored", strip=True, geo=None):
        ig = bp.InterGeometry("g")
        ig.normals_source = source
        ig.strip_map_ext = strip
        ig.add_geo_faces(geo or make_geo())
        ig.apply_geometry()
        return ig

    def test_map_extension_is_stripped(self):
        self.assertEqual(self.igeom().tex_name, "avtank00")
        self.assertEqual(self.igeom(strip=False).tex_name, "avtank00.map")

    def test_flat_and_smooth_normals_follow_the_winding(self):
        stored = self.igeom("stored").vertex_array["normal"]
        flat = self.igeom("flat").vertex_array["normal"]
        smooth = self.igeom("smooth").vertex_array["normal"]
        self.assertTrue(np.allclose(stored, (0, 0, 1)))
        # Counter-clockwise quad in XY: face normal is +z, same convention as stored normals.
        self.assertTrue(np.allclose(flat, (0, 0, 1), atol=1e-6))
        self.assertTrue(np.allclose(smooth, (0, 0, 1), atol=1e-6))

    def test_flat_normals_replace_wrong_stored_ones(self):
        geo = make_geo()
        geo.vertex_normal_buffer = np.array([(1, 0, 0)] * 4, dtype="<f4").tobytes()
        self.assertTrue(np.allclose(self.igeom("stored", geo=geo).vertex_array["normal"], (1, 0, 0)))
        self.assertTrue(np.allclose(self.igeom("flat", geo=geo).vertex_array["normal"], (0, 0, 1), atol=1e-6))


class BoneScaleTests(unittest.TestCase):
    def scaled(self, sx, sy, sz):
        t = Transform()
        t.rx, t.ux, t.fx = sx, 0.0, 0.0
        t.ry, t.uy, t.fy = 0.0, sy, 0.0
        t.rz, t.uz, t.fz = 0.0, 0.0, sz
        return t

    def test_unit_scale_is_exactly_one(self):
        s = bp._bone_scale(self.scaled(0.99999994, 1.0000001, 1.0))
        self.assertEqual((s.x, s.y, s.z), (1.0, 1.0, 1.0))

    def test_zero_scale_never_collapses_a_bone(self):
        s = bp._bone_scale(self.scaled(0.0, 0.0, 0.0))
        self.assertEqual((s.x, s.y, s.z), (1.0, 1.0, 1.0))
        s = bp._bone_scale(self.scaled(0.0, 2.0, 1e-9))
        self.assertEqual((s.x, s.y, s.z), (1.0, 2.0, 1.0))

    def test_real_scale_is_kept(self):
        s = bp._bone_scale(self.scaled(2.0, 0.5, 3.0))
        self.assertEqual((s.x, s.y, s.z), (2.0, 0.5, 3.0))


class TextureEncodingTests(unittest.TestCase):
    RGBA = bytes([255, 0, 0, 255, 0, 255, 0, 128])  # 2x1

    def test_png_is_valid(self):
        data = bp._png_rgba_bytes(2, 1, self.RGBA)
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        pos, chunks, idat = 8, [], b""
        while pos < len(data):
            length, kind = struct.unpack(">I4s", data[pos : pos + 8])
            body = data[pos + 8 : pos + 8 + length]
            (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
            self.assertEqual(crc, zlib.crc32(kind + body) & 0xFFFFFFFF)
            chunks.append(kind)
            if kind == b"IDAT":
                idat += body
            pos += 12 + length
        self.assertEqual(chunks, [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(zlib.decompress(idat), b"\x00" + self.RGBA)

    def test_exact_dds_is_24_bit_without_alpha(self):
        data = bp._pillow_style_dds_bytes(2, 1, self.RGBA, has_alpha=False)
        self.assertEqual(struct.unpack_from("<I", data, 88)[0], 24)
        self.assertEqual(data[128:], bytes([0, 0, 255, 0, 255, 0]))

    def test_default_dds_is_a8r8g8b8(self):
        data = bp._dds_uncompressed_rgba_bytes(2, 1, self.RGBA)
        self.assertEqual(struct.unpack_from("<I", data, 88)[0], 32)
        self.assertEqual(data[128:], bytes([0, 0, 255, 255, 0, 255, 0, 128]))

    def test_encoder_follows_settings(self):
        png = bp._encode_texture(pm.SettingsController(texture_format="png"), 2, 1, self.RGBA)
        self.assertTrue(png.startswith(b"\x89PNG"))
        exact = bp._encode_texture(pm.SettingsController(exact=True), 2, 1, self.RGBA, has_alpha=False)
        self.assertEqual(struct.unpack_from("<I", exact, 88)[0], 24)

    def test_pillow_header_matches_pillow(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        rgb = np.frombuffer(self.RGBA, dtype="B").reshape(1, 2, 4)[:, :, :3].copy()
        buf = io.BytesIO()
        Image.fromarray(rgb, mode="RGB").save(buf, format="DDS")
        self.assertEqual(buf.getvalue(), bp._pillow_style_dds_bytes(2, 1, self.RGBA, has_alpha=False))


class ReportTests(unittest.TestCase):
    LOG = "\n".join(
        [
            "Is Pilot: False",
            "Seperate cockpit files: True",
            "Turret cockpit detected; forcing separate cockpit Redux output",
            "Build submesh BZBase_avtank00; Material: avtank_BZBase_avtank00",
            "Vertex count: 104, Tri count: 58",
            "Could not find avtank02.geo",
            "*File write suppressed* C:\\out\\avtank.mesh",
            "Written to C:\\out\\avtank.skeleton",
        ]
    )

    def test_parse_log(self):
        report, warnings, written, planned = pm.parse_log(self.LOG)
        self.assertIn("  person: False", report)
        self.assertIn("  turret cockpit detected", report)
        self.assertIn("    104 vertices, 58 triangles", report)
        self.assertEqual(warnings, ["Could not find avtank02.geo"])
        self.assertEqual(written, ["C:\\out\\avtank.skeleton"])
        self.assertEqual(planned, ["C:\\out\\avtank.mesh"])

    def test_run_with_report_catches_errors(self):
        def boom():
            print("starting")
            raise RuntimeError("bad file")

        result = pm.run_with_report("x.vdf", boom, echo=False)
        self.assertFalse(result.ok)
        self.assertIn("Error handling file", result.log)
        self.assertIn("nothing ported", result.summary())


class PortSmokeTests(unittest.TestCase):
    """Ports a fixture VDF (no GEOs on disk, so an empty model) in several modes."""

    def port(self, **settings):
        with tempfile.TemporaryDirectory() as tmp:
            resolver = pm.AssetResolver(
                input_dirpath=FIXTURES, dest_dirpath=Path(tmp), resource_dir_list=[], act_path=None
            )
            result = pm.run_with_report(
                FIXTURES / "ordinary.vdf",
                bp.port_bwd2,
                FIXTURES / "ordinary.vdf",
                resolver,
                pm.SettingsController(name="ordinary", **settings),
                echo=False,
            )
            files = sorted(p.name for p in Path(tmp).iterdir())
        return result, files

    def test_default_exact_and_bands_all_run(self):
        for settings in ({}, {"exact": True}, {"bands": (0, 4)}, {"bands": (8,)}, {"normals": "smooth", "texture_format": "none"}):
            result, files = self.port(**settings)
            self.assertTrue(result.ok, (settings, result.log[-800:]))
            self.assertIn("ordinary.mesh", files)

    def test_two_model_bands_are_rejected(self):
        result, _ = self.port(bands=(0, 8))
        self.assertFalse(result.ok)

    def test_dry_run_writes_nothing_and_lists_files(self):
        result, files = self.port(nowrite=True)
        self.assertEqual(files, [])
        self.assertTrue(any(p.endswith("ordinary.mesh") for p in result.planned))


if __name__ == "__main__":
    unittest.main()
