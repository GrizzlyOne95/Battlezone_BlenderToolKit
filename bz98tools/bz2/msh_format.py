# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II / Combat Commander ``.msh`` binary reader (no bpy).

The reader turns a ``.msh`` file into plain Python objects:

* :class:`MshFile` - header fields and the list of :class:`Block` objects.
* :class:`Block` - block-level arrays (positions, normals, uvs, faces, bucky
  descriptors, vertex weights, vertex groups, indices, state matrices, clips)
  and the root :class:`Node` of the node hierarchy.
* :class:`Node` - one node record (name, state index, local matrix, vertices,
  vertex groups, indices) with its children in stream order.
* :class:`Clip` / :class:`Track` / :class:`AnimKey` - animation data.

Besides the standard node layout the reader implements the recovery heuristics
used for older or third-party assets: two alternate node layouts, placeholder
nodes, the next-node-marker search, the skinned payload that can replace the
root node record, and the triangle rebuild from planes.

Everything is little-endian and tightly packed. Matrices are kept in the file's
row form: a tuple of four rows (right, up, front, posit), each a 4-tuple.

Developer helpers (not used by the importer): :func:`write_msh` writes a parsed
file back in the standard layout, :func:`to_json_dict` gives the JSON dump
structure and :func:`validation_report` the decode-validator text.
"""

import json
import math
import os
import struct

__all__ = [
    "MshFormatError",
    "NodeReadError",
    "MshFile",
    "Block",
    "Node",
    "VertexGroup",
    "BuckyDescriptor",
    "MaterialRecord",
    "TextureRecord",
    "Face",
    "AnimKey",
    "Track",
    "Clip",
    "read_msh",
    "parse_msh",
    "walk_nodes",
    "merge_tracks",
    "write_msh",
    "to_json_dict",
    "validation_report",
]

# ---------------------------------------------------------------------------
# Marker constants
# ---------------------------------------------------------------------------

END_OF_OPTIONALS = 0x9709513F
MATERIAL = 0x9709513E
TEXTURE = 0x7951FC0B
CHILD = 0xF74C51EE
SIBLING = 0xB8990880
END = 0xA93EB864
EOF = 0xE3BB47F1
SKINNED_SECTION = 0xF18F2BDE

_STREAM_STOP_MARKERS = (CHILD, SIBLING, END, EOF)

IDENTITY_ROWS = (
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
)

_U16 = struct.Struct("<H")
_U32 = struct.Struct("<I")
_I32 = struct.Struct("<i")
_F32 = struct.Struct("<f")
_MATRIX = struct.Struct("<16f")
_ANIMKEY = struct.Struct("<fI4f3f")
_FACE = struct.Struct("<10H")
_WEIGHT = struct.Struct("<fH")


class MshFormatError(Exception):
    """Raised for malformed or unsupported ``.msh`` content."""


class NodeReadError(MshFormatError):
    """A node record could not be read in the attempted layout."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


class MaterialRecord:
    __slots__ = ("name", "diffuse", "specular", "specular_power", "emissive", "ambient")

    def __init__(self, name="", diffuse=(1.0, 1.0, 1.0, 1.0), specular=(0.0, 0.0, 0.0, 1.0),
                 specular_power=0.0, emissive=(0.0, 0.0, 0.0, 1.0), ambient=(0.0, 0.0, 0.0, 1.0)):
        self.name = name
        self.diffuse = tuple(diffuse)
        self.specular = tuple(specular)
        self.specular_power = specular_power
        self.emissive = tuple(emissive)
        self.ambient = tuple(ambient)

    def __repr__(self):
        return f"MaterialRecord({self.name!r})"


class TextureRecord:
    __slots__ = ("name", "texture_type", "mipmap_count")

    def __init__(self, name="", texture_type=0, mipmap_count=0):
        self.name = name
        self.texture_type = texture_type
        self.mipmap_count = mipmap_count

    def __repr__(self):
        return f"TextureRecord({self.name!r})"


class BuckyDescriptor:
    """Block-level material slot. Note: index count is stored before vertex count."""

    __slots__ = ("flags", "index_count", "vertex_count", "material", "texture")

    def __init__(self, flags=0, index_count=0, vertex_count=0, material=None, texture=None):
        self.flags = flags
        self.index_count = index_count
        self.vertex_count = vertex_count
        self.material = material
        self.texture = texture


class VertexGroup:
    __slots__ = ("state_index", "vertex_count", "index_count", "plane_index", "material", "texture")

    def __init__(self, state_index=0, vertex_count=0, index_count=0, plane_index=0,
                 material=None, texture=None):
        self.state_index = state_index
        self.vertex_count = vertex_count
        self.index_count = index_count
        self.plane_index = plane_index
        self.material = material
        self.texture = texture


class Face:
    __slots__ = ("bucky_index", "verts", "norms", "uvs")

    def __init__(self, bucky_index=0, verts=(0, 0, 0), norms=(0, 0, 0), uvs=(0, 0, 0)):
        self.bucky_index = bucky_index
        self.verts = tuple(verts)
        self.norms = tuple(norms)
        self.uvs = tuple(uvs)


class AnimKey:
    """One animation key: frame (float), type (1 pos, 2 rot, 3 both), quat (s, x, y, z), vector."""

    __slots__ = ("frame", "type", "quat", "vect")

    def __init__(self, frame=0.0, type=0, quat=(1.0, 0.0, 0.0, 0.0), vect=(0.0, 0.0, 0.0)):
        self.frame = frame
        self.type = type
        self.quat = tuple(quat)
        self.vect = tuple(vect)

    @property
    def has_position(self):
        return self.type in (1, 3)

    @property
    def has_rotation(self):
        return self.type in (2, 3)

    def copy(self, type=None):
        return AnimKey(self.frame, self.type if type is None else type, self.quat, self.vect)

    def __repr__(self):
        return f"AnimKey(frame={self.frame}, type={self.type})"


class Track:
    __slots__ = ("index", "max_frame", "keys")

    def __init__(self, index=0, max_frame=0.0, keys=None):
        self.index = index
        self.max_frame = max_frame
        self.keys = list(keys or [])


class Clip:
    __slots__ = ("name", "type", "max_frame", "end_frame", "states", "tracks")

    def __init__(self, name="", type=0, max_frame=0.0, end_frame=0.0, states=None, tracks=None):
        self.name = name
        self.type = type
        self.max_frame = max_frame
        self.end_frame = end_frame
        self.states = list(states or [])
        self.tracks = list(tracks or [])


class Node:
    """A node ("mesh") record of the hierarchy."""

    def __init__(self, name="", state_index=0, is_single_geometry=0, render_flags=0,
                 matrix=IDENTITY_ROWS):
        self.name = name
        self.state_index = state_index
        self.is_single_geometry = is_single_geometry
        self.render_flags = render_flags
        self.matrix = matrix  # row form: (right, up, front, posit)
        self.colors = []      # (b, g, r, a)
        self.planes = []      # (p0, p1, p2, p3)
        self.vertices = []    # ((x, y, z), (nx, ny, nz), (u, v))
        self.groups = []
        self.indices = []
        self.children = []
        self.parent = None
        self.level = 0
        self.partial = False
        self.layout = "standard"   # standard | alt1 | alt2 | placeholder | synthetic
        self.alt_vertices = None
        self.alt_unknown = None
        self.alt_colors = None
        self.alt_tail = None

    @property
    def first_child(self):
        return self.children[0] if self.children else None

    @property
    def next_sibling(self):
        parent = self.parent
        if parent is None:
            return None
        siblings = parent.children
        for i, child in enumerate(siblings):
            if child is self:
                return siblings[i + 1] if i + 1 < len(siblings) else None
        return None

    def __repr__(self):
        return f"Node({self.name!r}, state={self.state_index}, children={len(self.children)})"


class Block:
    def __init__(self):
        self.key = 0
        self.size = 0
        self.start = 0
        self.block_end = 0
        self.name = ""
        self.sphere_radius = 0.0
        self.sphere_matrix = IDENTITY_ROWS
        self.sphere_width = 0.0
        self.sphere_height = 0.0
        self.sphere_breadth = 0.0
        self.dummy = 0.0
        self.scale = 0.0
        self.indexed = 0
        self.move_anim = 0
        self.old_pipe = 0
        self.is_single_geometry = 0
        self.skinned = 0
        self.positions = []
        self.normals = []
        self.uvs = []
        self.colors = []
        self.faces = []
        self.buckys = []
        self.vert_to_state = []   # list of lists of (weight, state_index)
        self.groups = []
        self.indices = []
        self.planes = []
        self.state_matrices = []
        self.states = []
        self.clips = []
        self.root = None
        self.synthetic_root = False
        self.skinned_section = None  # dict, see _read_skinned_payload

    def nodes(self):
        return list(walk_nodes(self.root)) if self.root is not None else []


class MshFile:
    def __init__(self):
        self.path = None
        self.file_type = b"\0\0\0\0"
        self.ver_id = 0
        self.block_count = 0
        self.not_used = bytes(32)
        self.blocks = []


# ---------------------------------------------------------------------------
# Low-level reader
# ---------------------------------------------------------------------------


def decode_name(raw):
    """Decode a raw name (terminator included): drop the last byte and non-ASCII bytes."""
    if not raw:
        return ""
    return bytes(b for b in raw[:-1] if b < 0x80).decode("ascii")


def is_printable_name(raw):
    if len(raw) < 2 or raw[-1] != 0:
        return False
    for b in raw[:-1]:
        if b < 32 or b > 126:
            return False
    return True


class _Reader:
    __slots__ = ("data", "pos", "size")

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.size = len(data)

    def need(self, count):
        if count < 0 or self.pos + count > self.size:
            raise MshFormatError(
                f"Unexpected end of file at offset {self.pos} (need {count} bytes, file has {self.size})"
            )

    def u16(self):
        self.need(2)
        v = _U16.unpack_from(self.data, self.pos)[0]
        self.pos += 2
        return v

    def u32(self):
        self.need(4)
        v = _U32.unpack_from(self.data, self.pos)[0]
        self.pos += 4
        return v

    def i32(self):
        self.need(4)
        v = _I32.unpack_from(self.data, self.pos)[0]
        self.pos += 4
        return v

    def f32(self):
        self.need(4)
        v = _F32.unpack_from(self.data, self.pos)[0]
        self.pos += 4
        return v

    def floats(self, count):
        self.need(4 * count)
        v = struct.unpack_from(f"<{count}f", self.data, self.pos)
        self.pos += 4 * count
        return v

    def peek_u32(self):
        if self.pos + 4 > self.size:
            return None
        return _U32.unpack_from(self.data, self.pos)[0]

    def raw(self, count):
        self.need(count)
        v = self.data[self.pos:self.pos + count]
        self.pos += count
        return v

    def raw_name(self):
        length = self.u16()
        return self.raw(length)

    def name(self):
        return decode_name(self.raw_name())

    def matrix(self):
        self.need(64)
        v = _MATRIX.unpack_from(self.data, self.pos)
        self.pos += 64
        return (v[0:4], v[4:8], v[8:12], v[12:16])

    def count_array(self, item_size, limit=None):
        """Read a u32 count and check that the array fits in the file (and before ``limit``)."""
        count = self.u32()
        end = self.pos + count * item_size
        if end > self.size:
            raise MshFormatError(
                f"Array of {count} x {item_size} bytes at offset {self.pos} runs past end of file"
            )
        if limit is not None and end > limit:
            raise MshFormatError(f"Array of {count} x {item_size} bytes runs past block end")
        return count

    def vec3_array(self, count):
        flat = self.floats(3 * count)
        return [flat[i:i + 3] for i in range(0, 3 * count, 3)]

    def uv_array(self, count):
        flat = self.floats(2 * count)
        return [flat[i:i + 2] for i in range(0, 2 * count, 2)]

    def color_array(self, count):
        raw = self.raw(4 * count)
        return [tuple(raw[i:i + 4]) for i in range(0, 4 * count, 4)]

    def plane_array(self, count):
        flat = self.floats(4 * count)
        return [flat[i:i + 4] for i in range(0, 4 * count, 4)]

    def vertex_array(self, count):
        flat = self.floats(8 * count)
        return [(flat[i:i + 3], flat[i + 3:i + 6], flat[i + 6:i + 8]) for i in range(0, 8 * count, 8)]

    def u16_array(self, count):
        self.need(2 * count)
        v = list(struct.unpack_from(f"<{count}H", self.data, self.pos))
        self.pos += 2 * count
        return v

    def anim_key(self):
        self.need(36)
        f = _ANIMKEY.unpack_from(self.data, self.pos)
        self.pos += 36
        return AnimKey(f[0], f[1], f[2:6], f[6:9])

    def anim_keys(self, count):
        return [self.anim_key() for _ in range(count)]


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


def _read_optionals(r):
    """Probe MATERIAL, TEXTURE, END OF OPTIONALS in that fixed order."""
    material = None
    texture = None
    if r.peek_u32() == MATERIAL:
        r.pos += 4
        name = r.name()
        diffuse = r.floats(4)
        specular = r.floats(4)
        power = r.f32()
        emissive = r.floats(4)
        ambient = r.floats(4)
        material = MaterialRecord(name, diffuse, specular, power, emissive, ambient)
    if r.peek_u32() == TEXTURE:
        r.pos += 4
        name = r.name()
        ttype = r.u32()
        mips = r.u32()
        texture = TextureRecord(name, ttype, mips)
    if r.peek_u32() == END_OF_OPTIONALS:
        r.pos += 4
    return material, texture


def _read_vertex_group(r):
    state_index = r.u32()
    vertex_count = r.u32()
    index_count = r.u32()
    plane_index = r.u32()
    material, texture = _read_optionals(r)
    return VertexGroup(state_index, vertex_count, index_count, plane_index, material, texture)


def _read_bucky(r):
    flags = r.u32()
    index_count = r.u32()
    vertex_count = r.u32()
    material, texture = _read_optionals(r)
    return BuckyDescriptor(flags, index_count, vertex_count, material, texture)


def _read_groups(r):
    count = r.u32()
    return [_read_vertex_group(r) for _ in range(count)]


def _read_node_standard(r, allow_empty_name=False):
    """Standard node layout (spec 3.8). Raises on failure; position is left after the record."""
    raw = r.raw_name()
    name = decode_name(raw)
    if not name and not allow_empty_name:
        raise NodeReadError("Node record has an empty name")
    node = Node(name)
    node.state_index = r.u32()
    node.is_single_geometry = r.i32()
    node.render_flags = r.u32()
    node.matrix = r.matrix()
    node.colors = r.color_array(r.count_array(4))
    node.planes = r.plane_array(r.count_array(16))
    node.vertices = r.vertex_array(r.count_array(32))
    node.groups = _read_groups(r)
    node.indices = r.u16_array(r.count_array(2))
    return node


def _read_node_head(r, require_printable):
    raw = r.raw_name()
    if require_printable and not is_printable_name(raw):
        raise NodeReadError("Node name is not printable")
    node = Node(decode_name(raw))
    node.state_index = r.u32()
    node.is_single_geometry = r.i32()
    node.render_flags = r.u32()
    node.matrix = r.matrix()
    return node


def _fits(r, nbytes, block_end):
    return r.pos + nbytes <= block_end


def _read_node_alternate(r, block_end, variant):
    """Alternate layouts 1 and 2 (spec 5.2)."""
    node = _read_node_head(r, True)
    n1 = r.u32()
    if n1 <= 0 or not _fits(r, n1 * 32, block_end):
        raise NodeReadError("bad auxiliary vertex count")
    node.alt_vertices = r.vertex_array(n1)
    if variant == 1:
        node.alt_unknown = r.floats(3)
    else:
        node.alt_unknown = r.floats(2)
        nc = r.u32()
        if nc <= 0 or not _fits(r, nc * 4, block_end):
            raise NodeReadError("bad colour count")
        node.alt_colors = r.color_array(nc)
    np_ = r.u32()
    if not _fits(r, np_ * 16, block_end):
        raise NodeReadError("bad plane count")
    node.planes = r.plane_array(np_)
    n2 = r.u32()
    if n2 <= 0 or not _fits(r, n2 * 32, block_end):
        raise NodeReadError("bad vertex count")
    node.vertices = r.vertex_array(n2)

    # Shared tail.
    node.groups = _read_groups(r)
    expected = sum(g.index_count for g in node.groups)
    tail = []
    indices = []
    while r.pos + 4 <= block_end:
        word = r.peek_u32()
        if word is None or word in _STREAM_STOP_MARKERS:
            break
        if expected != 0 and word == expected:
            r.pos += 4
            indices = r.u16_array(expected)
            break
        r.pos += 4
        tail.append(word)
        if len(tail) > 8:
            raise NodeReadError("too many tail words")
    node.alt_tail = tail
    node.indices = indices
    if not node.indices and expected > 0:
        rebuild_triangles_from_planes(node)
    node.partial = (not node.indices) and expected > 0
    node.layout = "alt1" if variant == 1 else "alt2"
    return node


def _normalise3(v):
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length == 0.0:
        return (0.0, 0.0, 1.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def rebuild_triangles_from_planes(node):
    """Rebuild a node's index list from its planes (spec 5.6). Returns the triangle count."""
    positions = [v[0] for v in node.vertices]
    triangles = []
    seen = set()
    for plane in node.planes:
        n = (plane[0], plane[1], plane[2])
        d = plane[3]
        kept = []
        for idx, p in enumerate(positions):
            if abs(_dot(n, p) + d) <= 1e-5:
                duplicate = False
                for k in kept:
                    q = positions[k]
                    if abs(p[0] - q[0]) <= 1e-6 and abs(p[1] - q[1]) <= 1e-6 and abs(p[2] - q[2]) <= 1e-6:
                        duplicate = True
                        break
                if not duplicate:
                    kept.append(idx)
        if len(kept) < 3:
            continue
        if len(kept) == 3:
            tris = [(kept[0], kept[1], kept[2])]
        else:
            cx = sum(positions[k][0] for k in kept) / len(kept)
            cy = sum(positions[k][1] for k in kept) / len(kept)
            cz = sum(positions[k][2] for k in kept) / len(kept)
            nh = _normalise3(n)
            if abs(nh[0]) < 0.9:
                t = _normalise3(_cross(nh, (1.0, 0.0, 0.0)))
            else:
                t = _normalise3(_cross(nh, (0.0, 1.0, 0.0)))
            b = _cross(nh, t)

            def angle(k):
                p = positions[k]
                rel = (p[0] - cx, p[1] - cy, p[2] - cz)
                return math.atan2(_dot(rel, b), _dot(rel, t))

            ordered = sorted(kept, key=angle)
            tris = [(ordered[0], ordered[i], ordered[i + 1]) for i in range(1, len(ordered) - 1)]
        for tri in tris:
            key = tuple(sorted(tri))
            if key in seen:
                continue
            seen.add(key)
            triangles.append(tri)
    if triangles:
        node.indices = [i for tri in triangles for i in tri]
        if node.groups:
            node.groups[0].index_count = len(node.indices)
    return len(triangles)


def _plausible_node_header(data, offset, block_end):
    """Node header plausibility test at ``offset`` (just after a CHILD/SIBLING marker)."""
    if offset + 2 > len(data) or offset + 2 > block_end:
        return False
    length = _U16.unpack_from(data, offset)[0]
    if not (1 < length < 256):
        return False
    name_start = offset + 2
    name_end = name_start + length
    if name_end + 12 + 64 > block_end or name_end + 12 + 64 > len(data):
        return False
    if not is_printable_name(data[name_start:name_end]):
        return False
    isg = _I32.unpack_from(data, name_end + 4)[0]
    if isg not in (-1, 0, 1):
        return False
    for value in _MATRIX.unpack_from(data, name_end + 12):
        if not math.isfinite(value) or abs(value) >= 1e20:
            return False
    return True


def find_next_node_marker(data, start, block_end):
    """Next-node-marker search (spec 5.5). Returns (offset, marker) or None."""
    limit = min(block_end, len(data))
    candidates = []
    for marker in (CHILD, SIBLING):
        pattern = _U32.pack(marker)
        pos = data.find(pattern, start, limit)
        while pos != -1:
            candidates.append((pos, marker))
            pos = data.find(pattern, pos + 1, limit)
    candidates.sort()
    for offset, marker in candidates:
        if not _plausible_node_header(data, offset + 4, block_end):
            continue
        trial = _Reader(data)
        trial.pos = offset + 4
        try:
            _read_node_standard(trial)
        except Exception:
            # QUIRK (spec 5.5 step 3): a trial read that raises does not reject the candidate.
            return offset, marker
        if trial.pos > block_end:
            continue
        return offset, marker
    return None


def _read_node_recovering(r, block_end):
    """Recovery-aware node reader (spec 5.1)."""
    start = r.pos
    try:
        return _read_node_standard(r)
    except Exception as exc:  # any failure of the standard layout triggers recovery
        original_error = exc
    for variant in (1, 2):
        r.pos = start
        try:
            return _read_node_alternate(r, block_end, variant)
        except Exception:
            pass
    r.pos = start
    raw = r.raw_name()
    if not is_printable_name(raw):
        # Deviation (logged): the original aborts the whole import here. A record that is
        # complete in the standard layout but has an empty name (e.g. a nameless root) is
        # accepted as-is instead, so such files import.
        r.pos = start
        try:
            node = _read_node_standard(r, allow_empty_name=True)
        except Exception:
            r.pos = start
            raise original_error
        node.layout = "standard_unnamed"
        return node
    node = Node(decode_name(raw))
    node.state_index = r.u32()
    node.is_single_geometry = r.i32()
    node.render_flags = r.u32()
    node.matrix = r.matrix()
    node.partial = True
    node.layout = "placeholder"
    found = find_next_node_marker(r.data, r.pos, block_end)
    if found is not None:
        r.pos = found[0]
    else:
        r.pos = block_end - 4
    return node


def _read_skinned_payload(r, block):
    start = r.pos
    words = [r.u32() for _ in range(6)]
    found = find_next_node_marker(r.data, r.pos, block.block_end)
    if found is None:
        raise MshFormatError("Unhandled skinned mesh payload with no recoverable hierarchy.")
    block.skinned_section = {
        "startOffset": start,
        "marker": words[0],
        "vertexCount": words[1],
        "faceCount": words[2],
        "normalCount": words[3],
        "uvCount": words[4],
        "extraCount": words[5],
        "hierarchyOffset": found[0],
        "hierarchyMarker": found[1],
    }
    r.pos = found[0]
    root = Node(block.name or "skinned_root", 0, 0, 0, IDENTITY_ROWS)
    root.layout = "synthetic"
    block.root = root
    block.synthetic_root = True


def _decode_node_stream(r, block, just_opened):
    """Bracketed node-stream decoding (spec 4.2)."""
    stack = [block.root]
    block_end = block.block_end
    while True:
        while r.pos + 4 <= block_end and r.peek_u32() == 0:
            r.pos += 4
        if r.pos + 4 > r.size:
            raise MshFormatError(f"Unexpected end of file inside the node stream of block {block.name!r}")
        marker = r.u32()
        if marker == CHILD or marker == SIBLING:
            if marker == SIBLING and just_opened and len(stack) > 1:
                stack.pop()
            parent = stack[-1]
            node = _read_node_recovering(r, block_end)
            node.parent = parent
            node.level = parent.level + 1
            parent.children.append(node)
            stack.append(node)
            just_opened = True
        elif marker == END:
            if len(stack) > 1:
                stack.pop()
            just_opened = False
        elif marker == EOF:
            return
        else:
            raise MshFormatError(f"Unhandled Mesh Block {hex(marker)} - Note that oldpoop is not supported.")


def _read_clip(r):
    clip = Clip()
    clip.name = r.name()
    clip.type = r.u32()
    clip.max_frame = r.f32()
    clip.end_frame = r.f32()
    clip.states = r.anim_keys(r.count_array(36))
    track_count = r.u32()
    for _ in range(track_count):
        track = Track()
        track.index = r.u32()
        track.max_frame = r.f32()
        track.keys = r.anim_keys(r.count_array(36))
        clip.tracks.append(track)
    return clip


def _read_block(r):
    block = Block()
    block.start = r.pos
    block.key = r.u32()
    block.size = r.u32()
    block.block_end = r.pos + block.size
    block.name = r.name()
    block.sphere_radius = r.f32()
    block.sphere_matrix = r.matrix()
    block.sphere_width = r.f32()
    block.sphere_height = r.f32()
    block.sphere_breadth = r.f32()
    block.dummy = r.f32()
    block.scale = r.f32()
    block.indexed = r.u32()
    block.move_anim = r.u32()
    block.old_pipe = r.u32()
    block.is_single_geometry = r.u32()
    block.skinned = r.u32()

    block.positions = r.vec3_array(r.count_array(12))
    block.normals = r.vec3_array(r.count_array(12))
    block.uvs = r.uv_array(r.count_array(8))
    block.colors = r.color_array(r.count_array(4))
    count = r.count_array(20)
    faces = []
    for _ in range(count):
        v = _FACE.unpack_from(r.data, r.pos)
        r.pos += 20
        faces.append(Face(v[0], v[1:4], v[4:7], v[7:10]))
    block.faces = faces
    count = r.u32()
    block.buckys = [_read_bucky(r) for _ in range(count)]
    count = r.u32()
    weights = []
    for _ in range(count):
        n = r.count_array(6)
        entries = []
        for _ in range(n):
            w, idx = _WEIGHT.unpack_from(r.data, r.pos)
            r.pos += 6
            entries.append((w, idx))
        weights.append(entries)
    block.vert_to_state = weights
    block.groups = _read_groups(r)
    block.indices = r.u16_array(r.count_array(2))
    block.planes = r.plane_array(r.count_array(16))
    count = r.count_array(64)
    block.state_matrices = [r.matrix() for _ in range(count)]
    block.states = r.anim_keys(r.count_array(36))
    count = r.u32()
    block.clips = [_read_clip(r) for _ in range(count)]

    if r.peek_u32() == SKINNED_SECTION:
        _read_skinned_payload(r, block)
        just_opened = False
    else:
        block.root = _read_node_recovering(r, block.block_end)
        just_opened = True
    _decode_node_stream(r, block, just_opened)
    return block


def parse_msh(data, path=None):
    """Parse ``.msh`` bytes and return an :class:`MshFile`."""
    if isinstance(data, (bytearray, memoryview)):
        data = bytes(data)
    r = _Reader(data)
    msh = MshFile()
    msh.path = path
    msh.file_type = r.raw(4)
    msh.ver_id = r.u32()
    msh.block_count = r.u32()
    msh.not_used = r.raw(32)
    for _ in range(msh.block_count):
        msh.blocks.append(_read_block(r))
    return msh


def read_msh(path):
    """Read and parse a ``.msh`` file from disk."""
    with open(path, "rb") as handle:
        data = handle.read()
    return parse_msh(data, path=path)


# ---------------------------------------------------------------------------
# Helpers shared with the importer
# ---------------------------------------------------------------------------


def walk_nodes(root):
    """Pre-order depth-first walk (root, then each child with its whole subtree)."""
    if root is None:
        return
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def merge_tracks(clip):
    """Group a clip's tracks by target index (spec 13.1) and return the merged track list."""
    groups = {}
    for track in clip.tracks:
        groups.setdefault(track.index, []).append(track)
    merged = []
    for index, tracks in groups.items():
        if len(tracks) == 1:
            merged.append(tracks[0])
            continue
        pos_track = None
        rot_track = None
        for track in tracks:
            if any(k.type in (1, 3) for k in track.keys):
                pos_track = track
            if any(k.type in (2, 3) for k in track.keys):
                rot_track = track
        keys = []
        if pos_track is not None:
            keys.extend(k.copy(type=1) for k in pos_track.keys if k.type in (1, 3))
        if rot_track is not None:
            keys.extend(k.copy(type=2) for k in rot_track.keys if k.type in (2, 3))
        keys.sort(key=lambda k: k.frame)
        merged.append(Track(index, tracks[-1].max_frame, keys))
    return merged


# ---------------------------------------------------------------------------
# Developer writer (standard layout; spec 16.2)
# ---------------------------------------------------------------------------


def _w_name(out, name):
    raw = name.encode("utf-8") + b"\0"
    out += _U16.pack(len(raw)) + raw


def _w_matrix(out, rows):
    out += _MATRIX.pack(*[float(v) for row in rows for v in row])


def _w_optionals(out, material, texture):
    if material is not None:
        out += _U32.pack(MATERIAL)
        _w_name(out, material.name)
        out += struct.pack("<4f", *material.diffuse)
        out += struct.pack("<4f", *material.specular)
        out += _F32.pack(material.specular_power)
        out += struct.pack("<4f", *material.emissive)
        out += struct.pack("<4f", *material.ambient)
    if texture is not None:
        out += _U32.pack(TEXTURE)
        _w_name(out, texture.name)
        out += struct.pack("<II", texture.texture_type, texture.mipmap_count)


def _w_group(out, g):
    out += struct.pack("<4I", g.state_index, g.vertex_count, g.index_count, g.plane_index)
    _w_optionals(out, g.material, g.texture)


def _w_key(out, k):
    out += _ANIMKEY.pack(k.frame, k.type, *k.quat, *k.vect)


def _w_node_record(out, node):
    _w_name(out, node.name)
    out += struct.pack("<IiI", node.state_index, node.is_single_geometry, node.render_flags)
    _w_matrix(out, node.matrix)
    out += _U32.pack(len(node.colors))
    for c in node.colors:
        out += bytes(c)
    out += _U32.pack(len(node.planes))
    for p in node.planes:
        out += struct.pack("<4f", *p)
    out += _U32.pack(len(node.vertices))
    for pos, nrm, uv in node.vertices:
        out += struct.pack("<8f", *pos, *nrm, *uv)
    out += _U32.pack(len(node.groups))
    for g in node.groups:
        _w_group(out, g)
    out += _U32.pack(len(node.indices))
    out += struct.pack(f"<{len(node.indices)}H", *node.indices)


def _w_node_stream(out, root):
    # Encoding of spec 4.1: write(node) = record, [CHILD write(first child)], END, [SIBLING write(next)].
    def write(node):
        _w_node_record(out, node)
        if node.children:
            out.extend(_U32.pack(CHILD))
            write(node.children[0])
        out.extend(_U32.pack(END))
        sib = node.next_sibling if node.parent is not None else None
        if sib is not None:
            out.extend(_U32.pack(SIBLING))
            write(sib)

    write(root)


def write_msh(msh):
    """Serialise an :class:`MshFile` in the standard layout. Returns bytes."""
    out = bytearray()
    out += bytes(msh.file_type[:4]).ljust(4, b"\0")
    out += struct.pack("<II", msh.ver_id, len(msh.blocks))
    out += bytes(msh.not_used[:32]).ljust(32, b"\0")
    for b in msh.blocks:
        out += struct.pack("<II", b.key, b.size)
        _w_name(out, b.name)
        out += _F32.pack(b.sphere_radius)
        _w_matrix(out, b.sphere_matrix)
        out += struct.pack("<3f", b.sphere_width, b.sphere_height, b.sphere_breadth)
        out += struct.pack("<2f5I", b.dummy, b.scale, b.indexed, b.move_anim, b.old_pipe,
                           b.is_single_geometry, b.skinned)
        out += _U32.pack(len(b.positions))
        for v in b.positions:
            out += struct.pack("<3f", *v)
        out += _U32.pack(len(b.normals))
        for v in b.normals:
            out += struct.pack("<3f", *v)
        out += _U32.pack(len(b.uvs))
        for v in b.uvs:
            out += struct.pack("<2f", *v)
        out += _U32.pack(len(b.colors))
        for c in b.colors:
            out += bytes(c)
        out += _U32.pack(len(b.faces))
        for f in b.faces:
            out += _FACE.pack(f.bucky_index, *f.verts, *f.norms, *f.uvs)
        out += _U32.pack(len(b.buckys))
        for bd in b.buckys:
            out += struct.pack("<3I", bd.flags, bd.index_count, bd.vertex_count)
            _w_optionals(out, bd.material, bd.texture)
        out += _U32.pack(len(b.vert_to_state))
        for entries in b.vert_to_state:
            out += _U32.pack(len(entries))
            for w, idx in entries:
                out += _WEIGHT.pack(w, idx)
        out += _U32.pack(len(b.groups))
        for g in b.groups:
            _w_group(out, g)
        out += _U32.pack(len(b.indices))
        out += struct.pack(f"<{len(b.indices)}H", *b.indices)
        out += _U32.pack(len(b.planes))
        for p in b.planes:
            out += struct.pack("<4f", *p)
        out += _U32.pack(len(b.state_matrices))
        for m in b.state_matrices:
            _w_matrix(out, m)
        out += _U32.pack(len(b.states))
        for k in b.states:
            _w_key(out, k)
        out += _U32.pack(len(b.clips))
        for c in b.clips:
            _w_name(out, c.name)
            out += struct.pack("<Iff", c.type, c.max_frame, c.end_frame)
            out += _U32.pack(len(c.states))
            for k in c.states:
                _w_key(out, k)
            out += _U32.pack(len(c.tracks))
            for t in c.tracks:
                out += struct.pack("<IfI", t.index, t.max_frame, len(t.keys))
                for k in t.keys:
                    _w_key(out, k)
        if b.root is not None:
            _w_node_stream(out, b.root)
        out += _U32.pack(EOF)
    return bytes(out)


# ---------------------------------------------------------------------------
# JSON dump (spec 16.1) and decode validator (spec 16.3)
# ---------------------------------------------------------------------------


def _j_vec(v):
    return {"x": v[0], "y": v[1], "z": v[2]}


def _j_matrix(m):
    return {"right": list(m[0]), "up": list(m[1]), "front": list(m[2]), "posit": list(m[3])}


def _j_key(k):
    return {"frame": k.frame, "type": k.type,
            "quat": {"s": k.quat[0], "x": k.quat[1], "y": k.quat[2], "z": k.quat[3]},
            "vect": _j_vec(k.vect)}


def _j_material(m):
    return {"name": m.name, "diffuse": list(m.diffuse), "specular": list(m.specular),
            "specularPower": m.specular_power, "emissive": list(m.emissive),
            "ambient": list(m.ambient)}


def _j_texture(t):
    return {"name": t.name, "mipMapCount": t.mipmap_count, "type": t.texture_type}


def _j_optionals(d, item):
    if item.material is not None:
        d["matBlock"] = _j_material(item.material)
    if item.texture is not None:
        d["matTexture"] = _j_texture(item.texture)
    return d


def _j_group(g):
    return _j_optionals({"stateIndex": g.state_index, "vertCount": g.vertex_count,
                         "indexCount": g.index_count, "planeIndex": g.plane_index}, g)


def _j_plane(p):
    return {"d": p[0], "x": p[1], "y": p[2], "z": p[3]}


def _j_node(node):
    d = {
        "name": node.name,
        "isSingleGeometry": node.is_single_geometry,
        "renderFlags": node.render_flags,
        "stateIndex": node.state_index,
        "objectMatrix": _j_matrix(node.matrix),
        "localColors": [{"b": c[0], "g": c[1], "r": c[2], "a": c[3]} for c in node.colors],
        "localGroups": [_j_group(g) for g in node.groups],
        "localIndices": list(node.indices),
        "localPlanes": [_j_plane(p) for p in node.planes],
        "localVertex": [{"pos": _j_vec(p), "norm": _j_vec(n), "uv": {"u": uv[0], "v": uv[1]}}
                        for p, n, uv in node.vertices],
    }
    if node.alt_vertices is not None:
        d["altLocalVertex"] = [{"pos": _j_vec(p), "norm": _j_vec(n), "uv": {"u": uv[0], "v": uv[1]}}
                               for p, n, uv in node.alt_vertices]
        d["altUnknown"] = list(node.alt_unknown or [])
    if node.alt_tail:
        d["altTail"] = list(node.alt_tail)
    if node.children:
        d["child"] = _j_node(node.children[0])
    sib = node.next_sibling
    if sib is not None:
        d["siblings"] = [_j_node(sib)]
    if node.partial:
        d["partialRead"] = True
    return d


def to_json_dict(msh):
    blocks = []
    for b in msh.blocks:
        d = {
            "name": {"string": b.name, "length": len(b.name) + 1},
            "bigSphere": {"radius": b.sphere_radius, "matrix": _j_matrix(b.sphere_matrix),
                          "Width": b.sphere_width, "Height": b.sphere_height,
                          "Breadth": b.sphere_breadth},
            "blockInfo": {"key": b.key, "size": b.size},
            "vertices": [_j_vec(v) for v in b.positions],
            "normals": [_j_vec(v) for v in b.normals],
            "uvs": [{"u": v[0], "v": v[1]} for v in b.uvs],
            "colors": [{"b": c[0], "g": c[1], "r": c[2], "a": c[3]} for c in b.colors],
            "faces": [{"buckyIndex": f.bucky_index, "verts": list(f.verts), "norms": list(f.norms),
                       "uvs": list(f.uvs)} for f in b.faces],
            "buckys": [_j_optionals({"flags": bd.flags, "indexCount": bd.index_count,
                                     "vertCount": bd.vertex_count}, bd) for bd in b.buckys],
            "vertToState": [{"count": len(e), "array": [{"weight": w, "index": i} for w, i in e]}
                            for e in b.vert_to_state],
            "groups": [_j_group(g) for g in b.groups],
            "indices": list(b.indices),
            "planes": [_j_plane(p) for p in b.planes],
            "stateMats": [_j_matrix(m) for m in b.state_matrices],
            "States": [_j_key(k) for k in b.states],
            "animList": [{"name": c.name, "type": c.type, "maxFrame": c.max_frame,
                          "endFrame": c.end_frame,
                          "animations": [{"index": t.index, "maxFrame": t.max_frame,
                                          "keys": [_j_key(k) for k in t.keys]} for t in c.tracks],
                          "states": [_j_key(k) for k in c.states]} for c in b.clips],
            "mesh": _j_node(b.root) if b.root is not None else None,
            "dummy": b.dummy, "scale": b.scale, "indexed": b.indexed, "moveAnim": b.move_anim,
            "oldPipe": b.old_pipe, "isSingleGeometry": b.is_single_geometry, "skinned": b.skinned,
        }
        if b.skinned_section is not None:
            d["skinnedSection"] = dict(b.skinned_section)
        blocks.append(d)
    return {
        "verID": msh.ver_id,
        "blockCount": msh.block_count,
        "fileType": bytes(c for c in msh.file_type if c < 0x80).decode("ascii"),
        "notUsed": " ".join(f"{c:02X}" for c in msh.not_used),
        "meshRoot": blocks,
    }


def dump_json(path):
    """Write ``<path>.json`` next to ``path`` unless it already exists. Returns the json path."""
    out_path = path + ".json"
    if os.path.exists(out_path):
        return out_path
    msh = read_msh(path)
    import sys
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10000))
    with open(out_path, "w") as handle:
        json.dump(to_json_dict(msh), handle, indent="\t", sort_keys=True)
    return out_path


def validation_report(path):
    """Decode-validator report text for block 0 of ``path`` (spec 16.3)."""
    msh = read_msh(path)
    lines = ["", f"FILE {path}"]
    block = msh.blocks[0] if msh.blocks else None
    nodes = block.nodes() if block else []
    root_name = block.root.name if block and block.root else None
    lines.append(f"  root={root_name} synthetic_root={bool(block and block.synthetic_root)} "
                 f"skinned_section={bool(block and block.skinned_section)}")
    first_by_state = {}
    duplicates = {}
    invalid = []
    geometry = 0
    for node in nodes:
        if node.state_index in first_by_state:
            duplicates.setdefault(node.state_index, [first_by_state[node.state_index].name]).append(node.name)
        else:
            first_by_state[node.state_index] = node
        if node.vertices:
            geometry += 1
        if any(not math.isfinite(v) for row in node.matrix for v in row):
            invalid.append(node.name)
    animated = set()
    missing = {}
    clips = block.clips if block else []
    for clip in clips:
        for track in clip.tracks:
            if track.index in first_by_state:
                animated.add(track.index)
            else:
                missing.setdefault(clip.name, []).append(track.index)
    lines.append(f"  nodes={len(nodes)} geometry_nodes={geometry} clips={len(clips)} "
                 f"animated_nodes={len(animated)}")
    lines.append(f"  invalid_matrices={len(invalid)}")
    if invalid:
        lines.append(f"    {invalid}")
    lines.append(f"  duplicate_state_indices={len(duplicates)}")
    for idx in sorted(duplicates):
        lines.append(f"    state {idx}: {duplicates[idx]}")
    lines.append(f"  clips_with_missing_targets={len(missing)}")
    for name in sorted(missing):
        lines.append(f"    {name}: {sorted(set(missing[name]))}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - developer tool
    import sys as _sys
    for _p in _sys.argv[1:]:
        print(dump_json(_p))
