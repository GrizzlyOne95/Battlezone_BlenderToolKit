"""Unit tests for the pure-Python Ogre binary <-> XML converter and integration."""

import importlib.util
import io
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from xml.dom import minidom

import _bootstrap  # noqa: F401

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_ROOT, rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


codec = _load("ogre_xml_codec", "bz98tools/ogretools/ogre_xml_codec.py")
xml_run = _load("xml_converter_run", "bz98tools/ogretools/xml_converter_run.py")

MeshSerializer = codec.MeshSerializer
SkeletonSerializer = codec.SkeletonSerializer
VES = codec.VES
VET = codec.VET


def _read_mesh_bytes(data: bytes):
    return MeshSerializer(io.BytesIO(data), ogre_space=True).read()


def _write_mesh_bytes(mesh) -> bytes:
    buf = io.BytesIO()
    MeshSerializer(buf, ogre_space=True).write(mesh)
    return buf.getvalue()


def _read_skel_bytes(data: bytes):
    return SkeletonSerializer(io.BytesIO(data), ogre_space=True).read()


def _write_skel_bytes(skel) -> bytes:
    buf = io.BytesIO()
    SkeletonSerializer(buf, ogre_space=True).write(skel)
    return buf.getvalue()


SAMPLE_MESH_XML = """\
<mesh>
    <submeshes>
        <submesh material="mat_hull" usesharedvertices="false" use32bitindexes="false" operationtype="triangle_list">
            <faces count="1">
                <face v1="0" v2="1" v3="2" />
            </faces>
            <geometry vertexcount="3">
                <vertexbuffer positions="true" normals="true" tangents="true" tangent_dimensions="4" binormals="true" colours_diffuse="true" colours_specular="true" texture_coords="3" texture_coord_dimensions_0="float2" texture_coord_dimensions_1="float3" texture_coord_dimensions_2="float1">
                    <vertex>
                        <position x="0" y="0" z="0" />
                        <normal x="0" y="1" z="0" />
                        <tangent x="1" y="0" z="0" w="1" />
                        <binormal x="0" y="0" z="1" />
                        <colour_diffuse value="1 0.5 0 1" />
                        <colour_specular value="0.2 0.4 0.6 0.8" />
                        <texcoord u="0" v="0" />
                        <texcoord u="0.1" v="0.2" w="0.3" />
                        <texcoord u="0.5" />
                    </vertex>
                    <vertex>
                        <position x="2" y="0" z="0" />
                        <normal x="0" y="1" z="0" />
                        <tangent x="1" y="0" z="0" w="-1" />
                        <binormal x="0" y="0" z="-1" />
                        <colour_diffuse value="0 1 0 0.5" />
                        <colour_specular value="1 1 1 1" />
                        <texcoord u="1" v="0" />
                        <texcoord u="0.4" v="0.5" w="0.6" />
                        <texcoord u="0.75" />
                    </vertex>
                    <vertex>
                        <position x="0" y="3" z="1" />
                        <normal x="0" y="0" z="1" />
                        <tangent x="0" y="1" z="0" w="1" />
                        <binormal x="1" y="0" z="0" />
                        <colour_diffuse value="0 0 1 1" />
                        <colour_specular value="0 0 0 1" />
                        <texcoord u="0" v="1" />
                        <texcoord u="0.7" v="0.8" w="0.9" />
                        <texcoord u="1" />
                    </vertex>
                </vertexbuffer>
            </geometry>
            <boneassignments>
                <vertexboneassignment vertexindex="0" boneindex="0" weight="1" />
                <vertexboneassignment vertexindex="1" boneindex="0" weight="0.5" />
                <vertexboneassignment vertexindex="1" boneindex="1" weight="0.5" />
                <vertexboneassignment vertexindex="2" boneindex="1" weight="1" />
            </boneassignments>
        </submesh>
    </submeshes>
    <skeletonlink name="missing_tank.skeleton" />
    <submeshnames>
        <submeshname name="hull" index="0" />
    </submeshnames>
    <poses>
        <pose target="submesh" index="0" name="recoil">
            <poseoffset index="0" x="0.1" y="0.2" z="0.3" nx="0" ny="1" nz="0" />
            <poseoffset index="2" x="-0.1" y="0" z="0.5" nx="0" ny="0" nz="1" />
        </pose>
        <pose target="submesh" index="0" name="dent">
            <poseoffset index="1" x="0" y="-0.25" z="0" />
        </pose>
    </poses>
</mesh>
"""


SHARED_GEOM_MESH_XML = """\
<mesh>
    <sharedgeometry vertexcount="3">
        <vertexbuffer positions="true" normals="true" texture_coords="1" texture_coord_dimensions_0="float2">
            <vertex>
                <position x="-1" y="0" z="0" />
                <normal x="0" y="0" z="1" />
                <texcoord u="0" v="0" />
            </vertex>
            <vertex>
                <position x="1" y="0" z="0" />
                <normal x="0" y="0" z="1" />
                <texcoord u="1" v="0" />
            </vertex>
            <vertex>
                <position x="0" y="2" z="0" />
                <normal x="0" y="0" z="1" />
                <texcoord u="0.5" v="1" />
            </vertex>
        </vertexbuffer>
    </sharedgeometry>
    <submeshes>
        <submesh material="shared_mat" usesharedvertices="true" use32bitindexes="false" operationtype="triangle_list">
            <faces count="1">
                <face v1="0" v2="1" v3="2" />
            </faces>
        </submesh>
    </submeshes>
    <skeletonlink name="shared.skeleton" />
    <boneassignments>
        <vertexboneassignment vertexindex="0" boneindex="0" weight="1" />
        <vertexboneassignment vertexindex="1" boneindex="0" weight="1" />
        <vertexboneassignment vertexindex="2" boneindex="1" weight="1" />
    </boneassignments>
</mesh>
"""


SAMPLE_SKELETON_XML = """\
<skeleton blendmode="cumulative">
    <bones>
        <bone id="0" name="root">
            <position x="0" y="0" z="0" />
            <rotation angle="0">
                <axis x="1" y="0" z="0" />
            </rotation>
        </bone>
        <bone id="1" name="turret">
            <position x="0" y="1.5" z="-0.25" />
            <rotation angle="1.5707963">
                <axis x="0" y="1" z="0" />
            </rotation>
            <scale x="1" y="2" z="1" />
        </bone>
    </bones>
    <bonehierarchy>
        <boneparent bone="turret" parent="root" />
    </bonehierarchy>
    <animations>
        <animation name="deploy" length="1.5">
            <tracks>
                <track bone="turret">
                    <keyframes>
                        <keyframe time="0">
                            <translate x="0" y="0" z="0" />
                            <rotate angle="0">
                                <axis x="0" y="1" z="0" />
                            </rotate>
                            <scale x="1" y="1" z="1" />
                        </keyframe>
                        <keyframe time="1.5">
                            <translate x="0" y="0.5" z="0" />
                            <rotate angle="0.7853982">
                                <axis x="0" y="1" z="0" />
                            </rotate>
                            <scale x="1" y="1.25" z="1" />
                        </keyframe>
                    </keyframes>
                </track>
            </tracks>
        </animation>
    </animations>
</skeleton>
"""


class OgreXmlCodecMeshTests(unittest.TestCase):
    def test_full_mesh_round_trip_multi_uv_tangents_colors_poses(self):
        m1 = codec.mesh_from_xml_root(ET.fromstring(SAMPLE_MESH_XML))
        bin1 = _write_mesh_bytes(m1)
        m2 = _read_mesh_bytes(bin1)
        xml2 = codec.mesh_to_xml_string(m2)
        m3 = codec.mesh_from_xml_root(ET.fromstring(xml2))
        bin2 = _write_mesh_bytes(m3)
        m4 = _read_mesh_bytes(bin2)

        self.assertEqual(len(m4.submesh_list), 1)
        self.assertEqual(m4.skeleton_name, "missing_tank.skeleton")
        sm = m4.submesh_list[0]
        self.assertEqual(sm.material_name, "mat_hull")
        self.assertEqual(sm.get_index_array().tolist(), [0, 1, 2])
        self.assertEqual(sm.vertex_data.vertex_count, 3)

        # Verify bounds were auto-computed from vertex positions
        self.assertAlmostEqual(m4.aabb.min_x, 0.0, places=5)
        self.assertAlmostEqual(m4.aabb.max_x, 2.0, places=5)
        self.assertAlmostEqual(m4.aabb.max_y, 3.0, places=5)
        self.assertAlmostEqual(m4.aabb.max_z, 1.0, places=5)
        self.assertAlmostEqual(m4.bound_radius, math.sqrt(10.0), places=4)

        # Verify vertex elements survived: pos, normal, tangent4, binormal, diffuse, specular, 3x UV
        sems = {}
        for bind_idx, _ in sm.vertex_data.vertex_buffers():
            for ve in sm.vertex_data.vertex_declaration.list_by_source(bind_idx):
                sems[(ve.semantic, ve.index)] = ve.type
        self.assertEqual(sems[(VES.POSITION, 0)], VET.FLOAT3)
        self.assertEqual(sems[(VES.NORMAL, 0)], VET.FLOAT3)
        self.assertEqual(sems[(VES.TANGENT, 0)], VET.FLOAT4)
        self.assertEqual(sems[(VES.BINORMAL, 0)], VET.FLOAT3)
        self.assertIn((VES.COLOUR, 0), sems)
        self.assertIn((VES.COLOUR2, 0), sems)
        self.assertEqual(sems[(VES.TEXTURE_COORDINATES, 0)], VET.FLOAT2)
        self.assertEqual(sems[(VES.TEXTURE_COORDINATES, 1)], VET.FLOAT3)
        self.assertEqual(sems[(VES.TEXTURE_COORDINATES, 2)], VET.FLOAT1)

        # Verify bone assignments
        self.assertEqual(len(list(sm.bone_assignments())), 4)

        # Verify poses round-tripped in XML
        root2 = ET.fromstring(xml2)
        poses = root2.findall("./poses/pose")
        self.assertEqual(len(poses), 2)
        self.assertEqual(poses[0].attrib["name"], "recoil")
        self.assertEqual(len(poses[0].findall("poseoffset")), 2)
        self.assertIn("nx", poses[0].findall("poseoffset")[0].attrib)
        self.assertEqual(poses[1].attrib["name"], "dent")
        self.assertNotIn("nx", poses[1].findall("poseoffset")[0].attrib)

    def test_shared_geometry_round_trip(self):
        m1 = codec.mesh_from_xml_root(ET.fromstring(SHARED_GEOM_MESH_XML))
        bin1 = _write_mesh_bytes(m1)
        m2 = _read_mesh_bytes(bin1)
        xml2 = codec.mesh_to_xml_string(m2)
        m3 = _read_mesh_bytes(_write_mesh_bytes(codec.mesh_from_xml_root(ET.fromstring(xml2))))

        self.assertIsNotNone(m3.shared_vertex_data)
        self.assertEqual(m3.shared_vertex_data.vertex_count, 3)
        self.assertTrue(m3.submesh_list[0].use_shared_vertices)
        self.assertEqual(m3.submesh_list[0].get_index_array().tolist(), [0, 1, 2])
        self.assertEqual(len(list(m3.bone_assignments())), 3)

    def test_missing_skeleton_beside_mesh_never_crashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            mesh_xml = os.path.join(tmp, "orphan.mesh.xml")
            mesh_bin = os.path.join(tmp, "orphan.mesh")
            with open(mesh_xml, "w", encoding="utf-8") as f:
                f.write(SAMPLE_MESH_XML)
            # XML -> binary (references missing_tank.skeleton which does NOT exist)
            out_bin = codec.convert_file(mesh_xml, mesh_bin, quiet=True)
            self.assertEqual(out_bin, mesh_bin)
            self.assertTrue(os.path.isfile(mesh_bin))
            # Binary -> XML without .skeleton beside it
            out_xml = os.path.join(tmp, "orphan_out.mesh.xml")
            codec.convert_file(mesh_bin, out_xml, quiet=True)
            self.assertTrue(os.path.isfile(out_xml))
            root = ET.parse(out_xml).getroot()
            self.assertEqual(root.find("skeletonlink").attrib["name"], "missing_tank.skeleton")


class OgreXmlCodecSkeletonTests(unittest.TestCase):
    def test_skeleton_round_trip_and_minidom_rotation_layout(self):
        s1 = codec.skeleton_from_xml_root(ET.fromstring(SAMPLE_SKELETON_XML))
        bin1 = _write_skel_bytes(s1)
        s2 = _read_skel_bytes(bin1)
        xml2 = codec.skeleton_to_xml_string(s2)
        s3 = _read_skel_bytes(_write_skel_bytes(codec.skeleton_from_xml_root(ET.fromstring(xml2))))

        self.assertEqual(s3.blendmode, codec.AnimBlend.CUMULATIVE)
        bones = list(s3.bones())
        self.assertEqual(len(bones), 2)
        self.assertEqual(bones[0].name, "root")
        self.assertEqual(bones[1].name, "turret")
        self.assertEqual(bones[1].parent.name, "root")
        self.assertAlmostEqual(bones[1].position.y, 1.5, places=4)
        self.assertAlmostEqual(bones[1].scale.y, 2.0, places=4)

        anims = list(s3.animations())
        self.assertEqual(len(anims), 1)
        anim = anims[0]
        self.assertEqual(anim.name, "deploy")
        self.assertAlmostEqual(anim.duration, 1.5, places=4)
        tracks = list(anim.tracks())
        self.assertEqual(len(tracks), 1)
        self.assertEqual(len(tracks[0].keyframe_list), 2)
        self.assertAlmostEqual(tracks[0].keyframe_list[1].translation.y, 0.5, places=4)
        self.assertAlmostEqual(tracks[0].keyframe_list[1].scale.y, 1.25, places=4)

        # Verify OgreImport.py minidom contract: rotation.childNodes[1] must be <axis>
        dom = minidom.parseString(xml2)
        for rot in dom.getElementsByTagName("rotation"):
            self.assertEqual(rot.childNodes[1].tagName, "axis")
        for rot in dom.getElementsByTagName("rotate"):
            self.assertEqual(rot.childNodes[1].tagName, "axis")


class OgreXmlCodecCliAndIntegrationTests(unittest.TestCase):
    def test_cli_flags_and_custom_dst(self):
        codec_py = os.path.join(_ROOT, "bz98tools", "ogretools", "ogre_xml_codec.py")
        with tempfile.TemporaryDirectory() as tmp:
            src_xml = os.path.join(tmp, "unit.mesh.xml")
            dst_mesh = os.path.join(tmp, "custom_out.mesh")
            dst_xml = os.path.join(tmp, "custom_roundtrip.xml")
            with open(src_xml, "w", encoding="utf-8") as f:
                f.write(SHARED_GEOM_MESH_XML)

            res = subprocess.run(
                [sys.executable, codec_py, "-q", "-log", "ignored.log", "-e", src_xml, dst_mesh],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, "")
            self.assertTrue(os.path.isfile(dst_mesh))

            # Binary -> custom .xml path
            res2 = subprocess.run(
                [sys.executable, codec_py, "-q", dst_mesh, dst_xml],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            self.assertTrue(os.path.isfile(dst_xml))

            # Generic .xml auto-detection back to binary
            dst_mesh2 = os.path.join(tmp, "from_generic.mesh")
            res3 = subprocess.run(
                [sys.executable, codec_py, "-q", dst_xml, dst_mesh2],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res3.returncode, 0, res3.stderr)
            self.assertTrue(os.path.isfile(dst_mesh2))

    def test_xml_converter_run_uses_builtin_by_default(self):
        bundled_exe = os.path.join(_ROOT, "bz98tools", "ogretools", "OgreXMLConverter.exe")
        self.assertTrue(xml_run.is_builtin_converter(None))
        self.assertTrue(xml_run.is_builtin_converter(""))
        self.assertTrue(xml_run.is_builtin_converter("builtin"))
        self.assertTrue(xml_run.is_builtin_converter(bundled_exe))
        self.assertFalse(xml_run.is_builtin_converter(r"C:\custom\OgreXMLConverter.exe"))

        with tempfile.TemporaryDirectory() as tmp:
            mesh_xml = os.path.join(tmp, "ship.mesh.xml")
            mesh_bin = os.path.join(tmp, "ship.mesh")
            with open(mesh_xml, "w", encoding="utf-8") as f:
                f.write(SHARED_GEOM_MESH_XML)

            self.assertTrue(xml_run.convert_ogre_file(mesh_xml, mesh_bin, converter=None))
            self.assertTrue(os.path.isfile(mesh_bin))

            os.unlink(mesh_xml)
            self.assertTrue(xml_run.convert_ogre_file(mesh_bin, mesh_xml, converter=""))
            self.assertTrue(os.path.isfile(mesh_xml))

            # Even if a legacy preset passes bundled OgreXMLConverter.exe, built-in codec runs
            os.unlink(mesh_bin)
            self.assertTrue(xml_run.convert_ogre_file(mesh_xml, mesh_bin, converter=bundled_exe))
            self.assertTrue(os.path.isfile(mesh_bin))


if __name__ == "__main__":
    unittest.main()
