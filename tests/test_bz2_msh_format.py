# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""bpy-free tests for the Battlezone II ``.msh`` reader (bz98tools.bz2.msh_format).

Two parts:

* synthetic byte fixtures for the node-stream rules, the recovery heuristics,
  optionals, names, multi-block files and track merging;
* the real sample corpus (``BZ2_MSH_SAMPLES`` or ``BZ2_SAMPLES_DIR``): every
  file must parse, with hierarchy, index-bound and clip invariants, and survive
  a write/parse round trip.
"""

import glob
import math
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bootstrap  # noqa: E402,F401

from bz98tools.bz2 import msh_format as mf  # noqa: E402

SAMPLES_ROOT = os.environ.get("BZ2_MSH_SAMPLES", os.environ.get("BZ2_SAMPLES_DIR", ""))
IDENTITY = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]


def u32(v):
    return struct.pack("<I", v)


def name_bytes(text, raw=None):
    data = raw if raw is not None else text.encode("ascii") + b"\0"
    return struct.pack("<H", len(data)) + data


def node_record(name, state=0, isg=0, flags=0, matrix=IDENTITY, vertices=(), groups=(),
                indices=(), planes=(), raw_name=None):
    out = name_bytes(name, raw_name)
    out += struct.pack("<IiI", state, isg, flags) + struct.pack("<16f", *matrix)
    out += u32(0)  # colours
    out += u32(len(planes)) + b"".join(struct.pack("<4f", *p) for p in planes)
    out += u32(len(vertices)) + b"".join(struct.pack("<8f", *v) for v in vertices)
    out += u32(len(groups))
    for g in groups:
        out += struct.pack("<4I", *g[:4]) + (g[4] if len(g) > 4 else b"")
    out += u32(len(indices)) + struct.pack(f"<{len(indices)}H", *indices)
    return out


def alt_node_record(name, variant, vertices, groups, tail=b"", planes=(), state=0):
    out = name_bytes(name) + struct.pack("<IiI", state, 0, 0) + struct.pack("<16f", *IDENTITY)
    # One auxiliary vertex whose second float (1.0) makes the standard layout read an
    # absurd plane count, so that layout fails and the alternates are tried.
    out += u32(1) + struct.pack("<8f", 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if variant == 1:
        out += struct.pack("<3f", 1.0, 2.0, 3.0)
    else:
        out += struct.pack("<2f", 1.0, 2.0) + u32(1) + bytes(4)  # one colour
    out += u32(len(planes)) + b"".join(struct.pack("<4f", *p) for p in planes)
    out += u32(len(vertices)) + b"".join(struct.pack("<8f", *v) for v in vertices)
    out += u32(len(groups)) + b"".join(struct.pack("<4I", *g) for g in groups)
    return out + tail


def block_bytes(name, body, skinned=0, clips=b"", clip_count=0, positions=0, weights=None,
                state_mats=0):
    """A block with empty arrays (except what is asked for) followed by ``body``."""
    out = name_bytes(name)
    out += struct.pack("<f", 1.0) + struct.pack("<16f", *IDENTITY) + struct.pack("<3f", 1, 1, 1)
    out += struct.pack("<2f5I", 0.0, 1.0, 0, 0, 0, 0, skinned)
    out += u32(positions) + struct.pack(f"<{3 * positions}f", *([0.0] * 3 * positions))
    out += u32(0) + u32(0) + u32(0)          # normals, uvs, colours
    out += u32(0) + u32(0)                   # faces, buckys
    weights = weights or []
    out += u32(len(weights))
    for entries in weights:
        out += u32(len(entries)) + b"".join(struct.pack("<fH", w, i) for w, i in entries)
    out += u32(0) + u32(0) + u32(0)          # groups, indices, planes
    out += u32(state_mats) + struct.pack(f"<{16 * state_mats}f", *(IDENTITY * state_mats))
    out += u32(0)                            # states
    out += u32(clip_count) + clips
    out += body
    return struct.pack("<II", 0x1234, len(out)) + out


def file_bytes(*blocks):
    return b"DOCB" + struct.pack("<II", 1, len(blocks)) + bytes(32) + b"".join(blocks)


def names_tree(node):
    return (node.name, [names_tree(c) for c in node.children])


def parse(body, **kw):
    return mf.parse_msh(file_bytes(block_bytes("blk", body, **kw)))


VERT = lambda x, y, z: (x, y, z, 0.0, 0.0, 1.0, 0.0, 0.0)  # noqa: E731


class NodeStreamTests(unittest.TestCase):
    def test_spec_example_tree(self):
        body = (node_record("R") + u32(mf.CHILD) + node_record("A") + u32(mf.CHILD)
                + node_record("C") + u32(mf.END) + u32(mf.END) + u32(mf.SIBLING)
                + node_record("B") + u32(mf.END) + u32(mf.END) + u32(mf.EOF))
        msh = parse(body)
        root = msh.blocks[0].root
        self.assertEqual(names_tree(root), ("R", [("A", [("C", [])]), ("B", [])]))
        self.assertEqual([n.name for n in mf.walk_nodes(root)], ["R", "A", "C", "B"])
        a, c = root.children[0], root.children[0].children[0]
        self.assertIs(c.parent, a)
        self.assertEqual((root.level, a.level, c.level), (0, 1, 2))
        self.assertIs(a.next_sibling, root.children[1])
        self.assertFalse(msh.blocks[0].synthetic_root)

    def test_sibling_without_end_closes_open_node(self):
        body = (node_record("R") + u32(mf.CHILD) + node_record("A") + u32(mf.SIBLING)
                + node_record("B") + u32(mf.END) + u32(mf.END) + u32(mf.EOF))
        self.assertEqual(names_tree(parse(body).blocks[0].root), ("R", [("A", []), ("B", [])]))

    def test_sibling_right_after_root_is_child_of_root(self):
        body = node_record("R") + u32(mf.SIBLING) + node_record("A") + u32(mf.END) + u32(mf.EOF)
        self.assertEqual(names_tree(parse(body).blocks[0].root), ("R", [("A", [])]))

    def test_unbalanced_end_never_pops_root_and_zero_padding_skipped(self):
        body = (node_record("R") + u32(mf.END) + u32(mf.END) + u32(0) + u32(0)
                + u32(mf.CHILD) + node_record("A") + u32(mf.END) + u32(mf.EOF))
        self.assertEqual(names_tree(parse(body).blocks[0].root), ("R", [("A", [])]))

    def test_unknown_marker_message(self):
        body = node_record("R") + u32(0x1234ABCD) + u32(mf.EOF)
        with self.assertRaises(mf.MshFormatError) as ctx:
            parse(body)
        self.assertEqual(str(ctx.exception),
                         "Unhandled Mesh Block 0x1234abcd - Note that oldpoop is not supported.")

    def test_end_of_file_inside_stream_raises(self):
        body = node_record("R") + u32(mf.CHILD) + node_record("A")
        with self.assertRaises(mf.MshFormatError):
            parse(body)

    def test_next_block_starts_after_eof_marker(self):
        b1 = block_bytes("one", node_record("R1") + u32(mf.EOF))
        # Declared size larger than the real block: the reader must not seek to it.
        b1 = struct.pack("<II", 0x1234, struct.unpack_from("<I", b1, 4)[0] + 100) + b1[8:]
        b2 = block_bytes("two", node_record("R2") + u32(mf.EOF))
        msh = mf.parse_msh(file_bytes(b1, b2))
        self.assertEqual([b.name for b in msh.blocks], ["one", "two"])
        self.assertEqual([b.root.name for b in msh.blocks], ["R1", "R2"])


class RecordTests(unittest.TestCase):
    def test_name_decoding_drops_non_ascii_and_last_byte(self):
        self.assertEqual(mf.decode_name(b"ab\xe9c\0"), "abc")
        self.assertEqual(mf.decode_name(b"abcX"), "abc")
        self.assertEqual(mf.decode_name(b""), "")
        self.assertTrue(mf.is_printable_name(b"ab\0"))
        self.assertFalse(mf.is_printable_name(b"\0"))
        self.assertFalse(mf.is_printable_name(b"a\x01\0"))
        self.assertFalse(mf.is_printable_name(b"ab"))

    def test_optionals_material_texture_end(self):
        material = (u32(mf.MATERIAL) + name_bytes("hull.material")
                    + struct.pack("<4f", 0.5, 0.25, 1.0, 0.75) + struct.pack("<4f", 0, 0, 0, 1)
                    + struct.pack("<f", 8.0) + struct.pack("<4f", 0.1, 0, 0, 1)
                    + struct.pack("<4f", 0, 0, 0, 1))
        texture = u32(mf.TEXTURE) + name_bytes("hull.tga") + struct.pack("<II", 2, 5)
        groups = [(7, 3, 3, 0, material + texture + u32(mf.END_OF_OPTIONALS)),
                  (8, 0, 0, 0, texture),
                  (9, 0, 0, 0, b"")]
        body = node_record("R", vertices=[VERT(0, 0, 0), VERT(1, 0, 0), VERT(0, 1, 0)],
                           groups=groups, indices=[0, 1, 2]) + u32(mf.EOF)
        root = parse(body).blocks[0].root
        g0, g1, g2 = root.groups
        self.assertEqual(g0.material.name, "hull.material")
        self.assertAlmostEqual(g0.material.diffuse[1], 0.25)
        self.assertAlmostEqual(g0.material.specular_power, 8.0)
        self.assertEqual((g0.texture.name, g0.texture.texture_type, g0.texture.mipmap_count),
                         ("hull.tga", 2, 5))
        self.assertIsNone(g1.material)
        self.assertEqual(g1.texture.name, "hull.tga")
        self.assertIsNone(g2.material)
        self.assertIsNone(g2.texture)
        self.assertEqual(root.indices, [0, 1, 2])

    def test_empty_name_without_recovery_is_accepted_as_unnamed(self):
        # Deviation: the original aborts on a complete standard record with an empty name.
        body = node_record("", raw_name=b"\0") + u32(mf.CHILD) + node_record("A") + u32(mf.EOF)
        root = parse(body).blocks[0].root
        self.assertEqual(root.name, "")
        self.assertEqual(root.layout, "standard_unnamed")
        self.assertEqual([c.name for c in root.children], ["A"])

    def test_clip_and_weights(self):
        key = struct.pack("<fI4f3f", 2.5, 3, 1, 0, 0, 0, 1, 2, 3)
        clip = (name_bytes("walk") + struct.pack("<Iff", 0, 10.0, 10.0) + u32(1) + key
                + u32(1) + struct.pack("<IfI", 4, 10.0, 2) + key + key)
        body = node_record("R") + u32(mf.EOF)
        msh = mf.parse_msh(file_bytes(block_bytes(
            "blk", body, clips=clip, clip_count=1, positions=2,
            weights=[[(0.25, 1), (0.75, 2)], [(1.0, 3)]], state_mats=2)))
        b = msh.blocks[0]
        self.assertEqual(len(b.clips), 1)
        c = b.clips[0]
        self.assertEqual((c.name, len(c.states), len(c.tracks)), ("walk", 1, 1))
        self.assertEqual(c.tracks[0].index, 4)
        k = c.tracks[0].keys[0]
        self.assertEqual((k.frame, k.type, k.quat, k.vect), (2.5, 3, (1, 0, 0, 0), (1, 2, 3)))
        self.assertTrue(k.has_position and k.has_rotation)
        self.assertEqual(b.vert_to_state, [[(0.25, 1), (0.75, 2)], [(1.0, 3)]])
        self.assertEqual(len(b.state_matrices), 2)


class RecoveryTests(unittest.TestCase):
    def test_alternate_layout_1_with_index_tail(self):
        verts = [VERT(0, 0, 0), VERT(1, 0, 0), VERT(0, 1, 0)]
        tail = u32(0xDEAD) + u32(3) + struct.pack("<3H", 0, 1, 2)
        alt = alt_node_record("ALT", 1, verts, [(5, 3, 3, 0)], tail)
        body = node_record("R") + u32(mf.CHILD) + alt + u32(mf.END) + u32(mf.EOF)
        root = parse(body).blocks[0].root
        node = root.children[0]
        self.assertEqual(node.layout, "alt1")
        self.assertEqual(node.name, "ALT")
        self.assertEqual(node.indices, [0, 1, 2])
        self.assertEqual(node.alt_tail, [0xDEAD])
        self.assertEqual(len(node.alt_vertices), 1)
        self.assertFalse(node.partial)

    def test_alternate_layout_2_and_plane_rebuild(self):
        # A unit quad in the plane z = 0 (n = (0,0,1), d = 0) with no index list.
        verts = [VERT(0, 0, 0), VERT(1, 0, 0), VERT(1, 1, 0), VERT(0, 1, 0), VERT(0, 0, 5)]
        alt = alt_node_record("QUAD", 2, verts, [(5, 4, 6, 0), (6, 1, 3, 0)],
                              planes=[(0.0, 0.0, 1.0, 0.0)])
        body = node_record("R") + u32(mf.CHILD) + alt + u32(mf.END) + u32(mf.EOF)
        node = parse(body).blocks[0].root.children[0]
        self.assertEqual(node.layout, "alt2")
        self.assertEqual(len(node.indices), 6)
        self.assertEqual(node.groups[0].index_count, 6)
        self.assertEqual(node.groups[1].index_count, 3)  # QUIRK: only the first group is updated
        tris = [tuple(node.indices[i:i + 3]) for i in range(0, 6, 3)]
        self.assertEqual(tris[0][0], tris[1][0])           # fan around the first sorted vertex
        self.assertEqual(set(node.indices), {0, 1, 2, 3})
        self.assertFalse(node.partial)

    def test_rebuild_from_planes_three_and_duplicates(self):
        node = mf.Node("n")
        node.vertices = [((0, 0, 0), (0, 0, 1), (0, 0)), ((1, 0, 0), (0, 0, 1), (0, 0)),
                         ((0, 1, 0), (0, 0, 1), (0, 0)), ((0, 0, 0), (0, 0, 1), (0, 0))]
        node.planes = [(0, 0, 1, 0), (0, 0, 2, 0)]
        node.groups = [mf.VertexGroup(0, 4, 99, 0)]
        self.assertEqual(mf.rebuild_triangles_from_planes(node), 1)
        self.assertEqual(node.indices, [0, 1, 2])
        self.assertEqual(node.groups[0].index_count, 3)

    def test_placeholder_node_skips_to_next_marker(self):
        garbage = name_bytes("BROKEN") + struct.pack("<IiI", 3, 0, 0) + struct.pack("<16f", *IDENTITY)
        garbage += u32(0xFFFFFFF0) + b"\x01\x02\x03"  # absurd counts / junk
        body = (node_record("R") + u32(mf.CHILD) + garbage + u32(mf.SIBLING)
                + node_record("NEXT") + u32(mf.END) + u32(mf.END) + u32(mf.EOF))
        root = parse(body).blocks[0].root
        broken = root.children[0]
        self.assertEqual(broken.name, "BROKEN")
        self.assertEqual(broken.layout, "placeholder")
        self.assertTrue(broken.partial)
        self.assertEqual(broken.state_index, 3)
        self.assertEqual([c.name for c in root.children], ["BROKEN", "NEXT"])

    def test_unprintable_failed_node_raises_original_error(self):
        bad = struct.pack("<H", 3) + b"a\x01\0" + bytes(3)
        body = node_record("R") + u32(mf.CHILD) + bad
        with self.assertRaises(mf.MshFormatError):
            parse(body)

    def test_skinned_payload_synthetic_root(self):
        payload = u32(mf.SKINNED_SECTION) + struct.pack("<5I", 10, 20, 30, 40, 50) + b"junk!" * 7
        body = payload + u32(mf.CHILD) + node_record("hip", state=1) + u32(mf.END) + u32(mf.EOF)
        b = parse(body).blocks[0]
        self.assertTrue(b.synthetic_root)
        self.assertEqual(b.root.name, "blk")
        self.assertEqual(b.root.state_index, 0)
        self.assertEqual([c.name for c in b.root.children], ["hip"])
        self.assertEqual(b.skinned_section["vertexCount"], 10)
        self.assertEqual(b.skinned_section["hierarchyMarker"], mf.CHILD)

        unnamed = mf.parse_msh(file_bytes(block_bytes("", body)))
        self.assertEqual(unnamed.blocks[0].root.name, "skinned_root")

    def test_skinned_payload_without_marker(self):
        body = u32(mf.SKINNED_SECTION) + struct.pack("<5I", 1, 2, 3, 4, 5) + bytes(40) + u32(mf.EOF)
        with self.assertRaises(mf.MshFormatError) as ctx:
            parse(body)
        self.assertEqual(str(ctx.exception),
                         "Unhandled skinned mesh payload with no recoverable hierarchy.")

    def test_marker_search_rejects_implausible_and_accepts_failing_trial(self):
        data = (u32(mf.CHILD) + struct.pack("<H", 300) + bytes(100)  # implausible: L >= 256
                + u32(mf.SIBLING) + name_bytes("ok") + struct.pack("<IiI", 0, 0, 0)
                + struct.pack("<16f", *IDENTITY) + u32(0xFFFFFFFF))  # trial read raises
        found = mf.find_next_node_marker(data, 0, len(data))
        self.assertEqual(found, (106, mf.SIBLING))
        self.assertIsNone(mf.find_next_node_marker(data, 107, len(data)))


class TrackMergeTests(unittest.TestCase):
    def test_duplicate_tracks_merge_last_per_channel(self):
        k = lambda f, t: mf.AnimKey(f, t)  # noqa: E731
        clip = mf.Clip("c", tracks=[
            mf.Track(1, 0, [k(0, 3), k(10, 3)]),
            mf.Track(2, 0, [k(0, 2)]),
            mf.Track(1, 0, [k(5, 2), k(1, 2)]),
        ])
        merged = mf.merge_tracks(clip)
        self.assertEqual([t.index for t in merged], [1, 2])
        keys = merged[0].keys
        self.assertEqual([(x.frame, x.type) for x in keys], [(0, 1), (1, 2), (5, 2), (10, 1)])
        self.assertIs(merged[1], clip.tracks[1])


def _sample_files():
    if not os.path.isdir(SAMPLES_ROOT):
        return []
    files = []
    for path in glob.glob(os.path.join(SAMPLES_ROOT, "**", "*"), recursive=True):
        if path.lower().endswith(".msh") and os.path.isfile(path) and os.sep + ".git" not in path:
            files.append(path)
    return sorted(files)


@unittest.skipUnless(_sample_files(), "MSH sample corpus not available")
class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = _sample_files()
        cls.parsed = {}
        cls.errors = {}
        for path in cls.files:
            try:
                cls.parsed[path] = mf.read_msh(path)
            except Exception as exc:  # recorded, asserted below
                cls.errors[path] = exc

    def test_every_sample_parses(self):
        self.assertEqual(self.errors, {})
        self.assertGreaterEqual(len(self.parsed), 100)

    def test_hierarchy_invariants(self):
        for path, msh in self.parsed.items():
            self.assertEqual(len(msh.blocks), msh.block_count, path)
            for block in msh.blocks:
                self.assertIsNotNone(block.root, path)
                nodes = block.nodes()
                self.assertEqual(len({id(n) for n in nodes}), len(nodes), path)
                self.assertIsNone(block.root.parent)
                for node in nodes:
                    for child in node.children:
                        self.assertIs(child.parent, node, path)
                        self.assertEqual(child.level, node.level + 1, path)
                    for row in node.matrix:
                        self.assertTrue(all(math.isfinite(v) for v in row), (path, node.name))

    def test_vertex_and_index_bounds(self):
        for path, msh in self.parsed.items():
            for block in msh.blocks:
                npos = len(block.positions)
                for face in block.faces:
                    self.assertTrue(all(v < npos for v in face.verts), path)
                    if block.normals:
                        self.assertTrue(all(v < len(block.normals) for v in face.norms), path)
                    if block.uvs:
                        self.assertTrue(all(v < len(block.uvs) for v in face.uvs), path)
                if block.vert_to_state:
                    self.assertEqual(len(block.vert_to_state), npos, path)
                self.assertLessEqual(sum(g.index_count for g in block.groups), len(block.indices), path)
                for node in block.nodes():
                    total = sum(g.index_count for g in node.groups)
                    self.assertLessEqual(total, len(node.indices), (path, node.name))
                    self.assertEqual(total % 3, 0, (path, node.name))
                    vs = start = 0
                    for g in node.groups:
                        for i in node.indices[start:start + g.index_count]:
                            self.assertLess(vs + i, len(node.vertices), (path, node.name))
                        vs += g.vertex_count
                        start += g.index_count
                    self.assertLessEqual(vs, len(node.vertices), (path, node.name))

    def test_clip_structure(self):
        clips = 0
        for path, msh in self.parsed.items():
            for block in msh.blocks:
                for clip in block.clips:
                    clips += 1
                    self.assertTrue(clip.name, path)
                    for track in clip.tracks:
                        for key in track.keys:
                            self.assertIn(key.type, (1, 2, 3), path)
                            self.assertTrue(math.isfinite(key.frame), path)
                            self.assertEqual(len(key.quat), 4)
                            self.assertEqual(len(key.vect), 3)
                    for merged in mf.merge_tracks(clip):
                        frames = [k.frame for k in merged.keys]
                        if len({t.index for t in clip.tracks}) != len(clip.tracks):
                            self.assertEqual(frames, sorted(frames))
        self.assertGreater(clips, 0)

    def test_write_parse_round_trip(self):
        for path, msh in self.parsed.items():
            again = mf.parse_msh(mf.write_msh(msh))
            self.assertEqual(len(again.blocks), len(msh.blocks), path)
            for b1, b2 in zip(msh.blocks, again.blocks):
                self.assertEqual(names_tree(b1.root), names_tree(b2.root), path)
                n1, n2 = b1.nodes(), b2.nodes()
                self.assertEqual([n.state_index for n in n1], [n.state_index for n in n2], path)
                self.assertEqual([len(n.vertices) for n in n1], [len(n.vertices) for n in n2], path)
                self.assertEqual([n.indices for n in n1], [n.indices for n in n2], path)
                self.assertEqual(len(b1.clips), len(b2.clips), path)
                self.assertEqual(len(b1.faces), len(b2.faces), path)

    def test_validation_report_format(self):
        path = next(iter(self.parsed))
        text = mf.validation_report(path)
        lines = text.split("\n")
        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1], f"FILE {path}")
        self.assertTrue(lines[2].startswith("  root="))
        self.assertTrue(lines[3].startswith("  nodes="))


if __name__ == "__main__":
    unittest.main()
