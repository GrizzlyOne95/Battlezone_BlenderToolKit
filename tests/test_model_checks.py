# Battlezone 98R Blender ToolKit
# Copyright (C) 2024–2025 "GrizzlyOne95" and contributors
#
# This file is part of BZ98R Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""model_checks without Blender: limits, the export gate's planted faults, a .mesh round trip, model.json exceptions.
The shape check's planted faults need bpy: `python model_checks/prove.py` in the Blender job."""

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "model_checks"))

import gate
import limits
import measure_stock
import prove
import run


def write_xml(path, m):
    def row(tag, keys, v):
        return "<%s %s/>" % (tag, " ".join(f'{k}="{x:.6g}"' for k, x in zip(keys, v)))
    with open(path, "w", encoding="utf8") as f:
        f.write('<mesh><submeshes><submesh material="hull" usesharedvertices="false" use32bitindexes="false" operationtype="triangle_list">')
        f.write(f'<faces count="{len(m.faces)}">' + "".join('<face v1="%d" v2="%d" v3="%d"/>' % tuple(x) for x in m.faces) + "</faces>")
        f.write(f'<geometry vertexcount="{len(m.points)}"><vertexbuffer positions="true" normals="true">')
        f.write("".join("<vertex>" + row("position", "xyz", p) + row("normal", "xyz", n) + "</vertex>" for p, n in zip(m.points, m.normals)))
        f.write('</vertexbuffer><vertexbuffer texture_coord_dimensions_0="float2" tangents="true" tangent_dimensions="4" texture_coords="1">')
        f.write("".join("<vertex>" + row("texcoord", "uv", u) + row("tangent", "xyzw", (*t, 1)) + "</vertex>" for u, t in zip(m.uvs, m.tangents)))
        f.write("</vertexbuffer></geometry><boneassignments>")
        f.write("".join(f'<vertexboneassignment vertexindex="{i}" boneindex="0" weight="1"/>' for i in range(len(m.points))))
        f.write('</boneassignments></submesh></submeshes><skeletonlink name="box.skeleton"/></mesh>')


class ModelChecks(unittest.TestCase):
    def test_limits_follow_the_table(self):
        for length, mm in ((40, 6), (17, 6), (7, 2.47), (2, .706), (1, .6), (.1, .6)):
            self.assertAlmostEqual(limits.sliver_height(length) * 1000, mm, places=2)
        self.assertGreater(limits.widest_corner(1, 1, 1.99999), 179)
        self.assertAlmostEqual(limits.widest_corner(3, 4, 5), 90)

    def test_gate_names_every_planted_fault(self):
        self.assertEqual(prove.prove_gate(say=lambda *_: None), [])

    def test_type_exceptions(self):
        two = prove.changed("weights", 0, 2)
        self.assertEqual(gate.examine(two, 12, weighted=True)["vertices on several bones"], 0)
        out = prove.changed("uvs", 0, (1.2, .5))
        self.assertEqual(gate.examine(out, 12, tiling=("hull",))["UVs outside 0 to 1"], 0)

    def test_reads_a_binary_mesh_without_its_skeleton(self):
        with tempfile.TemporaryDirectory() as d:
            xml, mesh = os.path.join(d, "box.mesh.xml"), os.path.join(d, "box.mesh")
            write_xml(xml, prove.box())
            gate.codec().convert_file(xml, mesh, quiet=True)
            m = gate.read(mesh)
        self.assertEqual((len(m.faces), m.materials), (12, ["hull"]))
        self.assertAlmostEqual(gate.length_of(m), 4, places=5)
        self.assertFalse(any(gate.examine(m, 12).values()))
        self.assertTrue(np.allclose(m.points, prove.box().points))

    def test_stock_measuring(self):
        with tempfile.TemporaryDirectory() as d:
            xml = os.path.join(d, "avtank.mesh.xml")
            write_xml(xml, prove.box())
            r = measure_stock.measure(ET.parse(xml).getroot(), {"hull": (1024, 512)}, "avtank")
        self.assertEqual((r["type"], r["triangles"], r["width"], r["below_ground"]), ("tank", 12, 4, 2))
        self.assertAlmostEqual(r["px_per_m"], (.8 / 3 * 1024 * .8 / 2 * 512 / 16) ** .5, places=2)
        for name, kind in (("abhang", "building"), ("hbcerb", "relic, alien building"), ("aprepa", "pickup"), ("avturr_c", "second model (_c)"), ("proxmine", "laid mine"), ("avmine", "minelayer"), ("aspilo", "pilot"), ("aspilo_fp", "cockpit or first person")):
            self.assertEqual(measure_stock.kind(name), kind, name)

    def test_an_exception_covers_its_count_only(self):
        allow = {"open edges": {"count": 4, "reason": "open behind the eye"}}
        self.assertEqual(run.judge({"open edges": 4}, allow), ({}, {"open edges": 4}))
        self.assertEqual(run.judge({"open edges": 5}, allow), ({"open edges": 5}, {}))
        with self.assertRaises(SystemExit):
            run.judge({"slivers": 0}, allow)


if __name__ == "__main__":
    unittest.main()
