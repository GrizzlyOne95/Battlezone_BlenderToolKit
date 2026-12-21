# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""bpy-free tests for the Battlezone II XSI reader/writer (bz2.xsi_format)."""

import contextlib
import io
import os
import tempfile
import unittest

import _bootstrap  # noqa: F401

from bz98tools.bz2 import xsi_format as xsi

GOLDEN_IN = """xsi 0101txt 0032

SI_CoordinateSystem coord {
1;0;1;0;2;5;
}
Frame frm-root {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
Frame frm-skin {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
SI_FrameBasePoseMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,0,0,1;;
}
Mesh skin {
3;
0;0;0;,
1;0;0;,
0;1;0;;
1;
3;0,1,2;;
MeshMaterialList {
1;
1;
0;
SI_Material {
1;1;1;1;;
50;
1;1;1;;
0;0;0;;
2;
0;0;0;;
SI_Texture2D {
"tex.tga";
}
}
}
SI_MeshNormals {
3;
0;0;1;,
0;0;1;,
0;0;1;;
1;
0;3;0,1,2;;
}
SI_MeshTextureCoords {
3;
0;0;,
1;0;,
0;1;;
1;
0;3;0,1,2;;
}
SI_MeshVertexColors {
1;
1;0;0;1;;
1;
0;3;0,0,0;;
}
}
}
Frame frm-A {
FrameTransformMatrix {
1,0,0,0,
0,1,0,0,
0,0,1,0,
0,1,0,1;;
}
}
}
AnimationSet {
Animation anim-A {
{frm-A}
SI_AnimationKey {
2;
2;
1;3;0,5,0;;,
10;3;0,6,0;;;
}
SI_AnimationKey {
0;
1;
1;4;1,0,0,0;;;
}
}
}
SI_EnvelopeList {
1;
SI_Envelope {
"frm-skin";
"frm-A";
2;
0;100.0;,
1;50;;
}
}
"""

GOLDEN_OUT = """xsi 0101txt 0032

SI_CoordinateSystem coord {
	1;
	0;
	1;
	0;
	2;
	5;
}

Frame frm-root {
	FrameTransformMatrix {
		1.000000,0.000000,0.000000,0.000000,
		0.000000,1.000000,0.000000,0.000000,
		0.000000,0.000000,1.000000,0.000000,
		0.000000,0.000000,0.000000,1.000000;;
	}
	Frame frm-skin {
		FrameTransformMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,0.000000,0.000000,1.000000;;
		}
		SI_FrameBasePoseMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,0.000000,0.000000,1.000000;;
		}
		Mesh skin {
			3;
			0.000000;0.000000;0.000000;,
			1.000000;0.000000;0.000000;,
			0.000000;1.000000;0.000000;;
			1;
			3;0,1,2;;
			MeshMaterialList {
				1;
				1;
				0;
				SI_Material {
					1.000000;1.000000;1.000000;1.000000;;
					50.000000;
					1.000000;1.000000;1.000000;;
					0.000000;0.000000;0.000000;;
					2;
					0.000000;0.000000;0.000000;;
					SI_Texture2D {
						"tex.tga";
					}
				}
			}
			SI_MeshNormals {
				3;
				0.000000;0.000000;1.000000;,
				0.000000;0.000000;1.000000;,
				0.000000;0.000000;1.000000;;
				1;
				0;3;0,1,2;;
			}
			SI_MeshTextureCoords {
				3;
				0.000000;0.000000;,
				1.000000;0.000000;,
				0.000000;1.000000;;
				1;
				0;3;0,1,2;;
			}
			SI_MeshVertexColors {
				1;
				1.000000;0.000000;0.000000;1.000000;;
				1;
				0;3;0,0,0;;
			}
		}
	}
	Frame frm-A {
		FrameTransformMatrix {
			1.000000,0.000000,0.000000,0.000000,
			0.000000,1.000000,0.000000,0.000000,
			0.000000,0.000000,1.000000,0.000000,
			0.000000,1.000000,0.000000,1.000000;;
		}
	}
}

AnimationSet {
	Animation anim-A {
		{frm-A}
		SI_AnimationKey {
			2;
			2;
			1;3;0.000000;5.000000;0.000000;;,
			10;3;0.000000;6.000000;0.000000;;;
		}
		SI_AnimationKey {
			0;
			1;
			1;4;1.000000;0.000000;0.000000;0.000000;;;
		}
	}
}

SI_EnvelopeList {
	1;
	SI_Envelope {
		"frm-skin";
		"frm-A";
		2;
		0;100.000000;,
		1;50.000000;;
	}
}
"""

HEADER = "xsi 0101txt 0032\n"
IDENTITY = "FrameTransformMatrix {\n1,0,0,0,\n0,1,0,0,\n0,0,1,0,\n0,0,0,1;;\n}\n"


def parse(text, skip=xsi.DEFAULT_SKIP, name="t.xsi"):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        doc = xsi.parse_xsi_text(text, name, skip)
    return doc, buf.getvalue()


def frame(name, body=""):
    return "Frame frm-%s {\n%s%s}\n" % (name, IDENTITY, body)


class GoldenTests(unittest.TestCase):
    def test_golden_write(self):
        doc, _ = parse(GOLDEN_IN)
        self.assertEqual(xsi.format_xsi(doc), GOLDEN_OUT)

    def test_golden_model(self):
        doc, _ = parse(GOLDEN_IN)
        self.assertEqual([f.name for f in doc.walk()], ["root", "skin", "A"])
        a = doc.frame_map["A"]
        self.assertTrue(a.is_bone)
        self.assertEqual([b.key_type for b in a.key_blocks], [2, 0])
        self.assertEqual(a.key_blocks[0].keys, [(1, [0.0, 5.0, 0.0]), (10, [0.0, 6.0, 0.0])])
        skin = doc.frame_map["skin"]
        self.assertEqual(skin.envelopes[0].weights, [(0, 100.0), (1, 50.0)])
        self.assertEqual(skin.mesh.face_materials[0].texture, "tex.tga")
        self.assertEqual(skin.mesh.colors, [[1.0, 0.0, 0.0, 1.0]])
        self.assertEqual(skin.mesh.color_faces, [[0, 0, 0]])
        self.assertEqual(a.transform[3], [0.0, 1.0, 0.0, 1.0])

    def test_round_trip_stable(self):
        doc, _ = parse(GOLDEN_IN)
        text = xsi.format_xsi(doc)
        doc2, _ = parse(text)
        self.assertEqual(xsi.format_xsi(doc2), text)

    def test_write_file(self):
        doc, _ = parse(GOLDEN_IN)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "out.xsi")
            xsi.write_xsi(doc, path)
            with open(path, "r", newline="") as handle:
                self.assertEqual(handle.read(), GOLDEN_OUT.replace("\n", os.linesep))
            doc2 = xsi.read_xsi(path)
            self.assertEqual(len(list(doc2.walk())), 3)

    def test_empty_document(self):
        doc, _ = parse(HEADER)
        self.assertEqual(xsi.format_xsi(doc), GOLDEN_OUT.split("\n\nFrame")[0] + "\n")


class TokenizerTests(unittest.TestCase):
    def test_header_accepts_separators_and_case(self):
        doc, _ = parse("XSI,0101TXT;  0032\n" + frame("a"))
        self.assertIn("a", doc.frame_map)

    def test_invalid_header(self):
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse("xsi 0101txt 0031\n")
        self.assertIn("Invalid XSI Header 'xsi 0101txt 0031'", str(ctx.exception))
        self.assertTrue(str(ctx.exception).startswith("t.xsi:"))

    def test_header_budget(self):
        text = HEADER + "Frame frm-a {\n" + IDENTITY + " " * 130 + "}\n"
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(text)
        self.assertEqual(str(ctx.exception), "t.xsi:9:129:Single Data Word Exceeded 128")

    def test_header_budget_limit_ok(self):
        text = HEADER + "Frame frm-a {\n" + IDENTITY + " " * 127 + "}\n"
        doc, _ = parse(text)
        self.assertIn("a", doc.frame_map)

    def test_data_word_budget(self):
        text = HEADER + "Frame frm-a {\nFrameTransformMatrix {\n" + "1" * 200 + ",0\n}\n}\n"
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(text)
        self.assertIn("Single Data Word Exceeded 128", str(ctx.exception))

    def test_unexpected_eof(self):
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(HEADER + "Frame frm-a {\nFrameTransformMatrix {\n1,0,0")
        self.assertTrue(str(ctx.exception).endswith("Unexpected EOF"))

    def test_expected_messages(self):
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(HEADER + "Frame frm-a {\nFrameTransformMatrix {\n1,x,0")
        self.assertTrue(str(ctx.exception).endswith("Expected float, got 'x'"))
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(HEADER + "Frame frm-a {\nMesh m {\nfoo;\n}\n}\n")
        self.assertTrue(str(ctx.exception).endswith("Expected int_float, got 'foo'"))
        with self.assertRaises(xsi.XSIParseError) as ctx:
            parse(HEADER + "Frame frm-a {\nMesh m {\n3;0;0;0;,1;0;0;,0;1;0;;\n1;\n3.0;0,1,2;;\n}\n}\n")
        self.assertTrue(str(ctx.exception).endswith("Expected int, got '3.0'"))

    def test_intish_truncates(self):
        doc, _ = parse(HEADER + "Frame frm-a {\nMesh m {\n3.9;0;0;0;,1;0;0;,0;1;0;;1;3;0,1,2;;\n}\n}\n")
        self.assertEqual(len(doc.frame_map["a"].mesh.vertices), 3)

    def test_separators_absorbed(self):
        text = (HEADER + "Frame frm-a {;;,\nFrameTransformMatrix{1;0;0;0;;0,1,0,0,0,0,1,0,"
                "5,6,7,1;;};;\n,,}\n")
        doc, _ = parse(text)
        self.assertEqual(doc.frame_map["a"].transform[3], [5.0, 6.0, 7.0, 1.0])

    def test_quotes_and_braces(self):
        r = xsi._Reader("ab'c d'e {x} \"\" ;z;", "q")
        self.assertEqual(r.data_word(), "abc d")
        self.assertEqual(r.data_word(), "e")
        self.assertEqual(r.data_word(), "{x}")
        self.assertEqual(r.data_word(), "")
        self.assertEqual(r.data_word(), "z")
        self.assertIsNone(r.data_word())
        self.assertIsNone(xsi._Reader("tail", "q").data_word())  # partial word lost at EOF

    def test_newline_in_quote_not_counted(self):
        r = xsi._Reader("'a\nb' x", "q")
        self.assertEqual(r.data_word(), "ab")
        self.assertEqual((r.line, r.column), (1, 5))

    def test_comment_line_is_unknown_block(self):
        doc, out = parse(HEADER + "// hello\n" + frame("a"))
        self.assertEqual(doc.frame_map, {})
        self.assertIn("Unknown Block '//' In XSI", out)

    def test_glued_brace_not_recognised(self):
        doc, _ = parse(HEADER + "Weird { 1; }}\n" + frame("b") + "}\n" + frame("c"))
        self.assertNotIn("b", doc.frame_map)
        self.assertIn("c", doc.frame_map)

    def test_eof_between_blocks_is_quiet(self):
        doc, _ = parse(HEADER + "Frame frm-a {\n" + IDENTITY)
        self.assertIn("a", doc.frame_map)

    def test_empty_type_word_skipped(self):
        doc, out = parse(HEADER + "{ 1; }\n" + frame("a"))
        self.assertIn("a", doc.frame_map)
        self.assertIn("Unknown Block None In XSI", out)


class GrammarTests(unittest.TestCase):
    def test_clean_name(self):
        self.assertEqual(xsi.clean_name("{frm-A}"), "A")
        self.assertEqual(xsi.clean_name("FRM-b"), "b")
        self.assertEqual(xsi.clean_name("Anim-c"), "c")
        self.assertEqual(xsi.clean_name("frm-"), "")
        self.assertEqual(xsi.clean_name(""), "unnamed")
        self.assertEqual(xsi.clean_name('"frm-a"'), '"frm-a"')

    def test_sanitize_name(self):
        self.assertEqual(xsi.sanitize_name("in.xsi"), "in_xsi")
        self.assertEqual(xsi.sanitize_name("a b-c_d\u00e9"), "a_b-c_d_")
        self.assertEqual(xsi.sanitize_name(""), "unnamed")

    def test_duplicate_frames(self):
        doc, out = parse(HEADER + frame("a") + frame("a") + frame("a"))
        self.assertEqual([f.name for f in doc.frames], ["a", "a_", "a__"])
        self.assertEqual(out.count("Duplicate Frame"), 3)

    def test_unnamed_and_quoted_frames(self):
        doc, _ = parse(HEADER + "Frame {\n" + IDENTITY + "}\n" + 'Frame "frm-q" {\n}\n')
        self.assertEqual([f.name for f in doc.frames], ["unnamed", '"frm-q"'])
        self.assertIsNone(doc.frames[1].transform)

    def test_template_prefixes(self):
        text = (HEADER + "SI_Frame frm-a {\nSI_FrameTransformMatrix {\n1,0,0,0,0,1,0,0,0,0,1,0,"
                "1,2,3,1;;\n}\nFrameBaseMatrix {\n1,0,0,0,0,1,0,0,0,0,1,0,4,5,6,1;;\n}\n}\n")
        doc, _ = parse(text)
        a = doc.frame_map["a"]
        self.assertEqual(a.transform[3], [1.0, 2.0, 3.0, 1.0])
        self.assertEqual(a.pose[3], [4.0, 5.0, 6.0, 1.0])

    def test_junk_skipped_silently(self):
        doc, out = parse(HEADER + "SI_CoordinateSystem coord {\n1;0;1;0;2;5;\n}\n"
                         "SI_Fog {\n1;\n}\nSI_Ambience {\n0.5;0.5;0.5;;\n}\n" + frame("a"))
        self.assertEqual(out, "")
        self.assertIn("a", doc.frame_map)

    def test_skip_set(self):
        text = HEADER + frame("a", "Mesh m {\n3;0;0;0;,1;0;0;,0;1;0;;1;3;0,1,2;;\n}\n")
        doc, _ = parse(text, skip=[xsi.P_JUNK, xsi.P_MESH])
        self.assertIsNone(doc.frame_map["a"].mesh)

    def test_env_then_anim(self):
        text = (HEADER + frame("skin", "Mesh m {\n3;0;0;0;,1;0;0;,0;1;0;;1;3;0,1,2;;\n}\n")
                + frame("A")
                + 'SI_EnvelopeList {\n1;\nSI_Envelope {\n"frm-skin";\n"frm-A";\n1;\n0;100;;\n}\n}\n'
                + "AnimationSet {\nAnimation anim-A {\n{frm-A}\nSI_AnimationKey {\n2;\n1;\n"
                  "1;3;0,1,0;;;\n}\n}\n}\n")
        doc, _ = parse(text)
        self.assertEqual(len(doc.frame_map["A"].key_blocks), 1)
        self.assertTrue(doc.frame_map["A"].is_bone)

    def test_animation_errors(self):
        text = (HEADER + frame("A") + "AnimationSet {\nAnimation anim-X {\n{frm-missing}\n"
                "SI_AnimationKey {\n2;\n1;\n1;3;0,1,0;;;\n}\n}\nAnimation anim-A {\n{frm-A}\n"
                "SI_AnimationKey {\n7;\n1;\n1;3;0,1,0;;;\n}\n"
                "SI_AnimationKey {\n2;\n2;\n1;3;0,1,0;;,\n2;4;0,1,0,0;;;\n}\n"
                "SI_AnimationKey {\n3;\n1;\n4;3;0.5,0,0;;;\n}\n}\n}\n")
        doc, out = parse(text)
        self.assertIn("Invalid Frame 'missing' Referenced By Animation 'X'", out)
        self.assertIn("Invalid Animation Key Type 7", out)
        self.assertIn("Incorrect Vector Size", out)
        blocks = doc.frame_map["A"].key_blocks
        self.assertEqual([(b.key_type, b.keys) for b in blocks], [(3, [(4, [0.5, 0.0, 0.0])])])

    def test_envelope_errors(self):
        text = (HEADER + frame("skin") + 'SI_EnvelopeList {\n3;\nSI_Envelope {\n"frm-skin";\n'
                '"frm-nope";\n1;\n0;100;;\n}\nSI_Envelope {\n"frm-gone";\n"frm-skin";\n0;\n}\n}\n')
        doc, out = parse(text)
        self.assertIn("Invalid Bone 'nope' Used By Envelope For Frame 'skin'", out)
        self.assertIn("Invalid Frame 'gone' Used By Envelope For Bone 'skin'", out)
        self.assertIn("Envelope Count Mismatch In Envelope List", out)
        self.assertEqual(doc.envelope_count(), 0)

    def test_material_padding_and_recovery(self):
        mesh = ("Mesh m {\n3;0;0;0;,1;0;0;,0;1;0;;\n2;3;0,1,2;,3;0,2,1;;\nMeshMaterialList {\n3;\n2;\n"
                "0,\n2;;\nSI_Material {\n1;0;0;1;;\nbad;\n}\n}\n}\n")
        doc, out = parse(HEADER + frame("a", mesh))
        self.assertIn("Invalid material (index 0) in mesh None, using default.", out)
        self.assertIn("Missing Material 1 in Mesh Material List", out)
        self.assertIn("Missing Material 2 in Mesh Material List", out)
        mats = doc.frame_map["a"].mesh.face_materials
        self.assertEqual(len(mats), 2)
        self.assertEqual(mats[0], xsi.Material())

    def test_material_index_out_of_range_uses_default(self):
        mesh = ("Mesh m {\n3;0;0;0;,1;0;0;,0;1;0;;\n1;3;0,1,2;;\nMeshMaterialList {\n1;\n1;\n5;;\n"
                "SI_Material {\n1;0;0;1;;\n5;\n0;0;0;;\n0;0;0;;\n1;\n0;0;0;;\n}\n}\n}\n")
        doc, out = parse(HEADER + frame("a", mesh))
        self.assertEqual(doc.frame_map["a"].mesh.face_materials, [xsi.Material()])

    def test_light_and_camera(self):
        text = (HEADER + "SI_Light frm-L {\n0;\n1;0.5;0;;\n1;2;3;;\n}\n"
                "SI_Light spot {\n2;\n1;1;1;;\n}\n"
                "SI_Camera cam {\n1;2;3;;\n4;5;6;;\n10;\n0.1;\n1000;\n}\n")
        doc, _ = parse(text)
        self.assertEqual([l.name for l in doc.lights], ["L"])
        self.assertEqual(doc.lights[0].color, [1.0, 0.5, 0.0])
        self.assertEqual(doc.lights[0].transform[3], [1.0, 2.0, 3.0, 1.0])
        cam = doc.cameras[0]
        self.assertEqual((cam.roll, cam.near, cam.far), (10.0, 0.1, 1000.0))
        self.assertEqual(cam.target[3], [4.0, 5.0, 6.0, 1.0])

    def test_material_equality_sequence_types(self):
        self.assertEqual(xsi.Material(), xsi.Material())
        self.assertNotEqual(xsi.Material(diffuse=[0.7, 0.7, 0.7, 1.0]), xsi.Material())
        self.assertEqual(xsi.Material(diffuse=(1, 1, 1)).diffuse, (1, 1, 1, 1.0))
        with self.assertRaises(TypeError):
            xsi.Material(diffuse=(1, 1))
        with self.assertRaises(TypeError):
            xsi.Material(specular=(1, 1))

    def test_unique_materials(self):
        mesh = xsi.Mesh()
        a, b = xsi.Material(texture="a"), xsi.Material(texture="b")
        mesh.face_materials = [a, b, xsi.Material(texture="a"), b]
        indices, unique = mesh.unique_materials()
        self.assertEqual(indices, [0, 1, 0, 1])
        self.assertEqual(len(unique), 2)


class WriterTests(unittest.TestCase):
    def test_writer_vcol(self):
        mesh = ("Mesh m {\n3;0;0;0;,1;0;0;,0;1;0;;\n1;3;0,1,2;;\nSI_MeshVertexColors {\n1;\n"
                "1;0;0;1;;\n1;\n0;3;0,0,0;;\n}\n}\n")
        doc, _ = parse(HEADER + frame("a", mesh))
        doc2, _ = parse(xsi.format_xsi(doc))
        m = doc2.frame_map["a"].mesh
        self.assertEqual(m.colors, [[1.0, 0.0, 0.0, 1.0]])
        self.assertEqual(m.color_faces, [[0, 0, 0]])

    def test_float_format_and_sanitized_names(self):
        doc = xsi.Document()
        f = doc.add_frame("in.xsi")
        f.transform = [[-1e-9, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0.1234567, 0, 0, 1]]
        f.key_blocks.append(xsi.KeyBlock(2, [(1.9, [1, 2, 3])]))
        f.key_blocks.append(xsi.KeyBlock(0, []))
        text = xsi.format_xsi(doc)
        self.assertIn("Frame frm-in_xsi {", text)
        self.assertIn("\t\t-0.000000,0.000000,0.000000,0.000000,\n", text)
        self.assertIn("\t\t0.123457,0.000000,0.000000,1.000000;;\n", text)
        self.assertIn("\t\t\t1;3;1.000000;2.000000;3.000000;;;\n", text)
        self.assertIn("\t\tSI_AnimationKey {\n\t\t\t0;\n\t\t\t0;\n\t\t}\n", text)

    def test_empty_envelope_and_mesh_name(self):
        doc = xsi.Document()
        root = doc.add_frame("root")
        bone = doc.add_frame("b", root)
        root.mesh = xsi.Mesh("my mesh")
        root.envelopes.append(xsi.Envelope(bone, []))
        text = xsi.format_xsi(doc)
        self.assertIn("\tMesh my_mesh {\n\t}\n", text)
        self.assertIn('\t\t"frm-b";\n\t\t0;\n\t}\n', text)

    def test_corpus_like_round_trip_of_ngons(self):
        mesh = ("Mesh m {\n4;0;0;0;,1;0;0;,1;1;0;,0;1;0;;\n1;4;0,1,2,3;;\n"
                "SI_MeshNormals {\n1;\n0;0;1;;\n1;\n0;4;0,0,0,0;;\n}\n"
                "SI_MeshTextureCoords {\n4;\n0;0;,1;0;,1;1;,0;1;;\n1;\n0;4;0,1,2,3;;\n}\n}\n")
        doc, _ = parse(HEADER + frame("a", mesh))
        text = xsi.format_xsi(doc)
        doc2, _ = parse(text)
        self.assertEqual(xsi.format_xsi(doc2), text)
        self.assertEqual(doc2.frame_map["a"].mesh.faces, [[0, 1, 2, 3]])
        self.assertEqual(doc2.frame_map["a"].mesh.normal_faces, [[0, 0, 0, 0]])


if __name__ == "__main__":
    unittest.main()
