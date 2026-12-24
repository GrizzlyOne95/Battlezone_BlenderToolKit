# Battlezone 98R Blender ToolKit
# Copyright (C) 2024-2026 "GrizzlyOne95" and contributors
#
# This file is part of BZ98R Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Pure-Python Ogre .mesh / .skeleton binary <-> XML converter.

Replaces the crash-prone native OgreXMLConverter.exe (0xC0000005 on 30-80% of
runs, or whenever a linked .skeleton is absent beside a .mesh) with a zero-bpy,
zero-subprocess pure-Python implementation built on the toolkit's verified
``MeshSerializer`` and ``SkeletonSerializer``.

Supports both a Python API and a drop-in CLI compatible with OgreXMLConverter:
    python ogre_xml_codec.py [-q] <source> [dest]
"""

from __future__ import annotations

import io
import math
import os
import struct
import sys
import types
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

import numpy as np


def _ensure_bzrmodelporter():
    """Import bzrmodelporter without triggering bz98tools/__init__.py (which needs bpy)."""
    try:
        from ..bzrmodelporter import (
            ogremesh,
            ogremesh_serializer,
            ogreskeleton,
            ogreskeleton_serializer,
            spacial,
        )

        return (
            ogremesh,
            ogremesh_serializer,
            ogreskeleton,
            ogreskeleton_serializer,
            spacial,
        )
    except (ImportError, ValueError):
        pass

    # Standalone execution or import outside Blender: register lightweight
    # namespace stubs for bz98tools and bz98tools.bzrmodelporter if needed.
    ogretools_dir = os.path.dirname(os.path.abspath(__file__))
    pkg_dir = os.path.dirname(ogretools_dir)
    if "bz98tools" not in sys.modules:
        pkg = types.ModuleType("bz98tools")
        pkg.__path__ = [pkg_dir]
        sys.modules["bz98tools"] = pkg

    from bz98tools.bzrmodelporter import (
        ogremesh,
        ogremesh_serializer,
        ogreskeleton,
        ogreskeleton_serializer,
        spacial,
    )

    return (
        ogremesh,
        ogremesh_serializer,
        ogreskeleton,
        ogreskeleton_serializer,
        spacial,
    )


(
    _ogremesh,
    _ogremesh_serializer,
    _ogreskeleton,
    _ogreskeleton_serializer,
    _spacial,
) = _ensure_bzrmodelporter()

AxisAlignedBoundingBox = _ogremesh.AxisAlignedBoundingBox
Mesh = _ogremesh.Mesh
OT = _ogremesh.OT
VES = _ogremesh.VES
VET = _ogremesh.VET
MeshChunkID = _ogremesh_serializer.MeshChunkID
MeshSerializer = _ogremesh_serializer.MeshSerializer
AnimBlend = _ogreskeleton.AnimBlend
Skeleton = _ogreskeleton.Skeleton
SkeletonSerializer = _ogreskeleton_serializer.SkeletonSerializer
Quaternion = _spacial.Quaternion
Vector3 = _spacial.Vector3


# ---------------------------------------------------------------------------
# Helpers: formatting, XML escaping, enum maps, quaternion <-> angle-axis
# ---------------------------------------------------------------------------


def _fmt_f(value: float) -> str:
    """Format a float32-compatible number cleanly for Ogre XML."""
    v = float(value)
    if v == 0.0:
        return "0"
    if not math.isfinite(v):
        return "0"
    s = f"{v:.7g}"
    if s == "-0":
        return "0"
    return s


def _attr(text: str) -> str:
    return _xml_escape(str(text), {'"': "&quot;"})


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes")


_OT_TO_XML = {
    OT.POINT_LIST: "point_list",
    OT.LINE_LIST: "line_list",
    OT.LINE_STRIP: "line_strip",
    OT.TRIANGLE_LIST: "triangle_list",
    OT.TRIANGLE_STRIP: "triangle_strip",
    OT.TRIANGLE_FAN: "triangle_fan",
}
_XML_TO_OT = {v: k for k, v in _OT_TO_XML.items()}

_TEXCOORD_DIM_TO_VET = {
    "1": VET.FLOAT1,
    "float1": VET.FLOAT1,
    "2": VET.FLOAT2,
    "float2": VET.FLOAT2,
    "3": VET.FLOAT3,
    "float3": VET.FLOAT3,
    "4": VET.FLOAT4,
    "float4": VET.FLOAT4,
}

_VET_TO_TEXCOORD_DIM = {
    VET.FLOAT1: ("float1", 1),
    VET.FLOAT2: ("float2", 2),
    VET.FLOAT3: ("float3", 3),
    VET.FLOAT4: ("float4", 4),
}

_BLENDMODE_TO_XML = {
    AnimBlend.AVERAGE: "average",
    AnimBlend.CUMULATIVE: "cumulative",
}
_XML_TO_BLENDMODE = {
    "average": AnimBlend.AVERAGE,
    "cumulative": AnimBlend.CUMULATIVE,
}


def _quat_to_angle_axis(q: Quaternion) -> tuple[float, float, float, float]:
    """Convert an Ogre Quaternion (w, x, y, z) to (angle_rad, ax, ay, az)."""
    w, x, y, z = float(q.w), float(q.x), float(q.y), float(q.z)
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm > 1e-12:
        inv = 1.0 / norm
        w *= inv
        x *= inv
        y *= inv
        z *= inv
    else:
        return (0.0, 1.0, 0.0, 0.0)

    sq_len = x * x + y * y + z * z
    if sq_len > 1e-12:
        w_clamped = max(-1.0, min(1.0, w))
        angle = 2.0 * math.acos(w_clamped)
        inv_len = 1.0 / math.sqrt(sq_len)
        return (angle, x * inv_len, y * inv_len, z * inv_len)
    return (0.0, 1.0, 0.0, 0.0)


def _angle_axis_to_quat(angle: float, ax: float, ay: float, az: float) -> Quaternion:
    """Convert (angle_rad, ax, ay, az) to a normalized Ogre Quaternion."""
    length = math.sqrt(ax * ax + ay * ay + az * az)
    if length > 1e-12:
        inv = 1.0 / length
        ax *= inv
        ay *= inv
        az *= inv
    else:
        return Quaternion(1.0, 0.0, 0.0, 0.0)
    half = 0.5 * angle
    s = math.sin(half)
    c = math.cos(half)
    return Quaternion(c, ax * s, ay * s, az * s)


# ---------------------------------------------------------------------------
# Pose raw-chunk decoding / encoding (0xC000 / 0xC100 / 0xC111)
# ---------------------------------------------------------------------------


def _decode_poses_chunk(raw_bytes: bytes) -> list[dict]:
    """Decode an Ogre M_POSES (0xC000) raw chunk into pose dicts."""
    poses: list[dict] = []
    stream = io.BytesIO(raw_bytes)
    if len(raw_bytes) < 6:
        return poses
    cid, size = struct.unpack("<HI", stream.read(6))
    if cid != MeshChunkID.POSES:
        return poses
    end_pos = min(len(raw_bytes), size)

    def _read_nlt() -> str:
        chars = bytearray()
        while True:
            b = stream.read(1)
            if not b or b == b"\n":
                break
            chars.extend(b)
        return chars.decode("utf-8", errors="replace")

    while stream.tell() + 6 <= end_pos:
        sub_id, sub_size = struct.unpack("<HI", stream.read(6))
        chunk_end = stream.tell() - 6 + sub_size
        if sub_id != MeshChunkID.POSE:
            stream.seek(chunk_end)
            continue
        name = _read_nlt()
        target = struct.unpack("<H", stream.read(2))[0]
        includes_normals = bool(struct.unpack("<B", stream.read(1))[0])
        offsets = []
        while stream.tell() + 6 <= chunk_end:
            v_id, v_size = struct.unpack("<HI", stream.read(6))
            v_end = stream.tell() - 6 + v_size
            if v_id != MeshChunkID.POSE_VERTEX:
                stream.seek(v_end)
                continue
            v_idx, ox, oy, oz = struct.unpack("<Ifff", stream.read(16))
            normal = None
            if includes_normals:
                nx, ny, nz = struct.unpack("<fff", stream.read(12))
                normal = (nx, ny, nz)
            offsets.append((v_idx, ox, oy, oz, normal))
            stream.seek(v_end)
        poses.append(
            {
                "name": name,
                "target": target,
                "includes_normals": includes_normals,
                "offsets": offsets,
            }
        )
        stream.seek(chunk_end)
    return poses


def _encode_poses_chunk(poses: list[dict]) -> bytes:
    """Encode pose dicts into an Ogre M_POSES (0xC000) binary chunk."""
    pose_blobs = []
    for pose in poses:
        name_bytes = pose["name"].encode("utf-8") + b"\n"
        target = int(pose["target"])
        includes_normals = bool(pose["includes_normals"])
        vert_blobs = []
        for entry in pose["offsets"]:
            v_idx, ox, oy, oz, normal = entry
            if includes_normals:
                nx, ny, nz = normal if normal is not None else (0.0, 0.0, 0.0)
                body = struct.pack("<Iffffff", int(v_idx), ox, oy, oz, nx, ny, nz)
            else:
                body = struct.pack("<Ifff", int(v_idx), ox, oy, oz)
            vert_blobs.append(
                struct.pack("<HI", MeshChunkID.POSE_VERTEX, 6 + len(body)) + body
            )
        pose_body = (
            name_bytes
            + struct.pack("<HB", target, 1 if includes_normals else 0)
            + b"".join(vert_blobs)
        )
        pose_blobs.append(
            struct.pack("<HI", MeshChunkID.POSE, 6 + len(pose_body)) + pose_body
        )
    all_body = b"".join(pose_blobs)
    return struct.pack("<HI", MeshChunkID.POSES, 6 + len(all_body)) + all_body


# ---------------------------------------------------------------------------
# VertexData <-> XML helpers
# ---------------------------------------------------------------------------


def _decode_vertex_element_array(
    raw_buf: bytes, vertex_count: int, vertex_size: int, ve
) -> np.ndarray:
    """Extract a single VertexElement from an interleaved vertex buffer."""
    t = ve.type
    if t in (VET.FLOAT1, VET.FLOAT2, VET.FLOAT3, VET.FLOAT4):
        n = (t - VET.FLOAT1) + 1
        return np.ndarray(
            shape=(vertex_count, n),
            dtype="<f4",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 4),
        )
    if t in (VET.DOUBLE1, VET.DOUBLE2, VET.DOUBLE3, VET.DOUBLE4):
        n = (t - VET.DOUBLE1) + 1
        return np.ndarray(
            shape=(vertex_count, n),
            dtype="<f8",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 8),
        ).astype(np.float32)
    if t in (VET.COLOUR, VET.COLOUR_ABGR, VET.COLOUR_ARGB, VET.UBYTE4, VET.UBYTE4_NORM):
        raw = np.ndarray(
            shape=(vertex_count, 4),
            dtype=np.uint8,
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 1),
        )
        if t == VET.COLOUR_ARGB:
            raw = raw[:, [2, 1, 0, 3]]
        return raw.astype(np.float32) / 255.0
    if t in (VET.SHORT1, VET.SHORT2, VET.SHORT3, VET.SHORT4):
        n = (t - VET.SHORT1) + 1
        return np.ndarray(
            shape=(vertex_count, n),
            dtype="<i2",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 2),
        ).astype(np.float32)
    if t in (VET.USHORT1, VET.USHORT2, VET.USHORT3, VET.USHORT4):
        n = (t - VET.USHORT1) + 1
        return np.ndarray(
            shape=(vertex_count, n),
            dtype="<u2",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 2),
        ).astype(np.float32)
    if t in (VET.SHORT2_NORM, VET.SHORT4_NORM):
        n = 2 if t == VET.SHORT2_NORM else 4
        arr = np.ndarray(
            shape=(vertex_count, n),
            dtype="<i2",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 2),
        )
        return np.maximum(arr.astype(np.float32) / 32767.0, -1.0)
    if t in (VET.USHORT2_NORM, VET.USHORT4_NORM):
        n = 2 if t == VET.USHORT2_NORM else 4
        arr = np.ndarray(
            shape=(vertex_count, n),
            dtype="<u2",
            buffer=raw_buf,
            offset=ve.offset,
            strides=(vertex_size, 2),
        )
        return arr.astype(np.float32) / 65535.0
    raise ValueError(f"Unsupported Ogre vertex element type: {VET.label(t, full=True)}")


def _emit_vertex_data_xml(lines: list[str], tag: str, vd, indent: str) -> None:
    """Emit <geometry> or <sharedgeometry> XML lines from a VertexData."""
    vcount = vd.vertex_count
    lines.append(f'{indent}<{tag} vertexcount="{vcount}">')
    vb_indent = indent + "    "
    v_indent = vb_indent + "    "
    el_indent = v_indent + "    "

    for bind_index, vb in vd.vertex_buffers():
        elements = sorted(
            vd.vertex_declaration.list_by_source(bind_index),
            key=lambda e: e.offset,
        )
        if not elements:
            continue

        # Build <vertexbuffer ...> attributes matching OgreXMLConverter
        attrs: list[str] = []
        has_pos = any(e.semantic == VES.POSITION for e in elements)
        has_nrm = any(e.semantic == VES.NORMAL for e in elements)
        has_col = any(e.semantic == VES.COLOUR for e in elements)
        has_col2 = any(e.semantic == VES.COLOUR2 for e in elements)
        tex_elems = sorted(
            (e for e in elements if e.semantic == VES.TEXTURE_COORDINATES),
            key=lambda e: e.index,
        )
        tan_elem = next((e for e in elements if e.semantic == VES.TANGENT), None)
        bin_elem = next((e for e in elements if e.semantic == VES.BINORMAL), None)

        if has_pos:
            attrs.append('positions="true"')
        if has_nrm:
            attrs.append('normals="true"')
        if has_col:
            attrs.append('colours_diffuse="true"')
        if has_col2:
            attrs.append('colours_specular="true"')
        if tex_elems:
            for ti, te in enumerate(tex_elems):
                dim_str, _ = _VET_TO_TEXCOORD_DIM.get(te.type, ("float2", 2))
                attrs.append(f'texture_coord_dimensions_{ti}="{dim_str}"')
        if tan_elem is not None:
            attrs.append('tangents="true"')
            if tan_elem.type == VET.FLOAT4:
                attrs.append('tangent_dimensions="4"')
        if bin_elem is not None:
            attrs.append('binormals="true"')
        if tex_elems:
            attrs.append(f'texture_coords="{len(tex_elems)}"')

        attr_str = (" " + " ".join(attrs)) if attrs else ""
        lines.append(f"{vb_indent}<vertexbuffer{attr_str}>")

        # Pre-decode each element into a numpy view for fast iteration
        raw_buf = bytes(vb.buffer)
        decoded = []
        for ve in elements:
            if ve.semantic in (
                VES.POSITION,
                VES.NORMAL,
                VES.COLOUR,
                VES.COLOUR2,
                VES.TEXTURE_COORDINATES,
                VES.TANGENT,
                VES.BINORMAL,
            ):
                arr = _decode_vertex_element_array(raw_buf, vcount, vb.vertex_size, ve)
                decoded.append((ve.semantic, ve.type, arr))

        fmt = _fmt_f
        for i in range(vcount):
            lines.append(f"{v_indent}<vertex>")
            for sem, vtype, arr in decoded:
                row = arr[i]
                if sem == VES.POSITION:
                    lines.append(
                        f'{el_indent}<position x="{fmt(row[0])}" y="{fmt(row[1])}" z="{fmt(row[2])}" />'
                    )
                elif sem == VES.NORMAL:
                    lines.append(
                        f'{el_indent}<normal x="{fmt(row[0])}" y="{fmt(row[1])}" z="{fmt(row[2])}" />'
                    )
                elif sem == VES.COLOUR:
                    lines.append(
                        f'{el_indent}<colour_diffuse value="{fmt(row[0])} {fmt(row[1])} {fmt(row[2])} {fmt(row[3])}" />'
                    )
                elif sem == VES.COLOUR2:
                    lines.append(
                        f'{el_indent}<colour_specular value="{fmt(row[0])} {fmt(row[1])} {fmt(row[2])} {fmt(row[3])}" />'
                    )
                elif sem == VES.TEXTURE_COORDINATES:
                    n = len(row)
                    if n == 1:
                        lines.append(f'{el_indent}<texcoord u="{fmt(row[0])}" />')
                    elif n == 2:
                        lines.append(
                            f'{el_indent}<texcoord u="{fmt(row[0])}" v="{fmt(row[1])}" />'
                        )
                    elif n == 3:
                        lines.append(
                            f'{el_indent}<texcoord u="{fmt(row[0])}" v="{fmt(row[1])}" w="{fmt(row[2])}" />'
                        )
                    else:
                        lines.append(
                            f'{el_indent}<texcoord u="{fmt(row[0])}" v="{fmt(row[1])}" w="{fmt(row[2])}" x="{fmt(row[3])}" />'
                        )
                elif sem == VES.TANGENT:
                    if len(row) >= 4:
                        lines.append(
                            f'{el_indent}<tangent x="{fmt(row[0])}" y="{fmt(row[1])}" z="{fmt(row[2])}" w="{fmt(row[3])}" />'
                        )
                    else:
                        lines.append(
                            f'{el_indent}<tangent x="{fmt(row[0])}" y="{fmt(row[1])}" z="{fmt(row[2])}" />'
                        )
                elif sem == VES.BINORMAL:
                    lines.append(
                        f'{el_indent}<binormal x="{fmt(row[0])}" y="{fmt(row[1])}" z="{fmt(row[2])}" />'
                    )
            lines.append(f"{v_indent}</vertex>")

        lines.append(f"{vb_indent}</vertexbuffer>")
    lines.append(f"{indent}</{tag}>")


def _parse_colour_value(text: str) -> tuple[int, int, int, int]:
    parts = text.split()
    r = float(parts[0]) if len(parts) > 0 else 1.0
    g = float(parts[1]) if len(parts) > 1 else 1.0
    b = float(parts[2]) if len(parts) > 2 else 1.0
    a = float(parts[3]) if len(parts) > 3 else 1.0
    return (
        int(round(max(0.0, min(1.0, r)) * 255.0)),
        int(round(max(0.0, min(1.0, g)) * 255.0)),
        int(round(max(0.0, min(1.0, b)) * 255.0)),
        int(round(max(0.0, min(1.0, a)) * 255.0)),
    )


def _parse_vertex_data_xml(geom_elem: ET.Element, vd) -> np.ndarray | None:
    """Populate a VertexData from a <geometry> or <sharedgeometry> XML element.

    Returns an (N, 3) float32 numpy array of positions if present (for bounds).
    """
    vcount = int(geom_elem.attrib.get("vertexcount", "0"))
    vd.set_vertex_count(vcount)
    positions_out: np.ndarray | None = None

    decl = vd.vertex_declaration
    next_texcoord_index = 0

    for bind_index, vb_elem in enumerate(geom_elem.findall("vertexbuffer")):
        has_pos = _parse_bool(vb_elem.attrib.get("positions"))
        has_nrm = _parse_bool(vb_elem.attrib.get("normals"))
        has_col = _parse_bool(vb_elem.attrib.get("colours_diffuse"))
        has_col2 = _parse_bool(vb_elem.attrib.get("colours_specular"))
        has_tan = _parse_bool(vb_elem.attrib.get("tangents"))
        tan_dims = int(vb_elem.attrib.get("tangent_dimensions", "3")) if has_tan else 0
        has_bin = _parse_bool(vb_elem.attrib.get("binormals"))

        # Determine texture coordinate sets on this vertexbuffer
        tc_count = int(vb_elem.attrib.get("texture_coords", "0"))
        tc_vets: list[int] = []
        if tc_count > 0:
            for ti in range(tc_count):
                dim_attr = vb_elem.attrib.get(f"texture_coord_dimensions_{ti}", "float2")
                vet = _TEXCOORD_DIM_TO_VET.get(dim_attr.strip().lower(), VET.FLOAT2)
                tc_vets.append(vet)
        else:
            # Handle XML where texture_coord_dimensions_0 is set without texture_coords
            ti = 0
            while f"texture_coord_dimensions_{ti}" in vb_elem.attrib:
                dim_attr = vb_elem.attrib[f"texture_coord_dimensions_{ti}"]
                vet = _TEXCOORD_DIM_TO_VET.get(dim_attr.strip().lower(), VET.FLOAT2)
                tc_vets.append(vet)
                ti += 1

        verts = vb_elem.findall("vertex")
        if vcount == 0 and verts:
            vcount = len(verts)
            vd.set_vertex_count(vcount)
        elif verts and len(verts) != vcount:
            raise ValueError(
                f"vertexbuffer has {len(verts)} <vertex> elements, expected {vcount}"
            )

        # Infer tangent_dimensions=4 if XML omitted the attribute but <tangent w="..."> exists
        if has_tan and "tangent_dimensions" not in vb_elem.attrib and verts:
            first_tan = verts[0].find("tangent")
            if first_tan is not None and "w" in first_tan.attrib:
                tan_dims = 4

        # Build vertex declaration for this bind_index in standard Ogre order
        # (matching element offsets cleanly).
        offset = 0
        specs: list[tuple[int, int, int, int]] = []  # (semantic, vet, offset, tc_local_idx)

        if has_pos:
            decl.create_vertex_element(bind_index, VET.FLOAT3, VES.POSITION, offset, 0)
            specs.append((VES.POSITION, VET.FLOAT3, offset, 0))
            offset += 12
        if has_nrm:
            decl.create_vertex_element(bind_index, VET.FLOAT3, VES.NORMAL, offset, 0)
            specs.append((VES.NORMAL, VET.FLOAT3, offset, 0))
            offset += 12
        if has_col:
            decl.create_vertex_element(bind_index, VET.COLOUR_ABGR, VES.COLOUR, offset, 0)
            specs.append((VES.COLOUR, VET.COLOUR_ABGR, offset, 0))
            offset += 4
        if has_col2:
            decl.create_vertex_element(bind_index, VET.COLOUR_ABGR, VES.COLOUR2, offset, 0)
            specs.append((VES.COLOUR2, VET.COLOUR_ABGR, offset, 0))
            offset += 4
        for ti, vet in enumerate(tc_vets):
            ncomp = (vet - VET.FLOAT1) + 1
            decl.create_vertex_element(
                bind_index, vet, VES.TEXTURE_COORDINATES, offset, next_texcoord_index
            )
            specs.append((VES.TEXTURE_COORDINATES, vet, offset, ti))
            offset += 4 * ncomp
            next_texcoord_index += 1
        if has_bin:
            decl.create_vertex_element(bind_index, VET.FLOAT3, VES.BINORMAL, offset, 0)
            specs.append((VES.BINORMAL, VET.FLOAT3, offset, 0))
            offset += 12
        if has_tan:
            t_vet = VET.FLOAT4 if tan_dims == 4 else VET.FLOAT3
            decl.create_vertex_element(bind_index, t_vet, VES.TANGENT, offset, 0)
            specs.append((VES.TANGENT, t_vet, offset, 0))
            offset += 16 if tan_dims == 4 else 12

        vertex_size = offset
        raw = bytearray(vcount * vertex_size)

        pos_arr = np.empty((vcount, 3), dtype=np.float32) if has_pos else None
        pack_3f = struct.Struct("<3f").pack_into
        pack_4f = struct.Struct("<4f").pack_into
        pack_2f = struct.Struct("<2f").pack_into
        pack_1f = struct.Struct("<f").pack_into
        pack_4b = struct.Struct("<4B").pack_into

        for vi, v_elem in enumerate(verts):
            base = vi * vertex_size
            tcs = v_elem.findall("texcoord") if tc_vets else None
            for sem, vet, elem_off, tc_idx in specs:
                off = base + elem_off
                if sem == VES.POSITION:
                    p = v_elem.find("position")
                    if p is not None:
                        px = float(p.attrib["x"])
                        py = float(p.attrib["y"])
                        pz = float(p.attrib["z"])
                        pack_3f(raw, off, px, py, pz)
                        pos_arr[vi] = (px, py, pz)
                elif sem == VES.NORMAL:
                    n = v_elem.find("normal")
                    if n is not None:
                        pack_3f(
                            raw,
                            off,
                            float(n.attrib["x"]),
                            float(n.attrib["y"]),
                            float(n.attrib["z"]),
                        )
                elif sem == VES.COLOUR:
                    c = v_elem.find("colour_diffuse")
                    if c is not None:
                        r, g, b, a = _parse_colour_value(c.attrib["value"])
                        pack_4b(raw, off, r, g, b, a)
                    else:
                        pack_4b(raw, off, 255, 255, 255, 255)
                elif sem == VES.COLOUR2:
                    c = v_elem.find("colour_specular")
                    if c is not None:
                        r, g, b, a = _parse_colour_value(c.attrib["value"])
                        pack_4b(raw, off, r, g, b, a)
                    else:
                        pack_4b(raw, off, 0, 0, 0, 255)
                elif sem == VES.TEXTURE_COORDINATES:
                    if tcs is not None and tc_idx < len(tcs):
                        tc = tcs[tc_idx]
                        if vet == VET.FLOAT1:
                            pack_1f(raw, off, float(tc.attrib.get("u", "0")))
                        elif vet == VET.FLOAT2:
                            pack_2f(
                                raw,
                                off,
                                float(tc.attrib.get("u", "0")),
                                float(tc.attrib.get("v", "0")),
                            )
                        elif vet == VET.FLOAT3:
                            pack_3f(
                                raw,
                                off,
                                float(tc.attrib.get("u", "0")),
                                float(tc.attrib.get("v", "0")),
                                float(tc.attrib.get("w", "0")),
                            )
                        else:
                            pack_4f(
                                raw,
                                off,
                                float(tc.attrib.get("u", "0")),
                                float(tc.attrib.get("v", "0")),
                                float(tc.attrib.get("w", "0")),
                                float(tc.attrib.get("x", "0")),
                            )
                elif sem == VES.BINORMAL:
                    b_el = v_elem.find("binormal")
                    if b_el is not None:
                        pack_3f(
                            raw,
                            off,
                            float(b_el.attrib["x"]),
                            float(b_el.attrib["y"]),
                            float(b_el.attrib["z"]),
                        )
                elif sem == VES.TANGENT:
                    t_el = v_elem.find("tangent")
                    if t_el is not None:
                        tx = float(t_el.attrib["x"])
                        ty = float(t_el.attrib["y"])
                        tz = float(t_el.attrib["z"])
                        if vet == VET.FLOAT4:
                            tw = float(t_el.attrib.get("w", "1"))
                            pack_4f(raw, off, tx, ty, tz, tw)
                        else:
                            pack_3f(raw, off, tx, ty, tz)

        vd.create_vertex_buffer(bytes(raw), bind_index, vertex_size)
        if pos_arr is not None:
            positions_out = pos_arr

    return positions_out


# ---------------------------------------------------------------------------
# Mesh: Binary <-> XML
# ---------------------------------------------------------------------------


def mesh_to_xml_string(mesh: Mesh) -> str:
    """Serialize an in-memory ``Mesh`` object to Ogre XML text."""
    lines: list[str] = ["<mesh>"]

    if mesh.shared_vertex_data is not None:
        _emit_vertex_data_xml(lines, "sharedgeometry", mesh.shared_vertex_data, "    ")

    lines.append("    <submeshes>")
    for sm in mesh.submesh_list:
        op_str = _OT_TO_XML.get(sm.operation_type, "triangle_list")
        shared_str = "true" if sm.use_shared_vertices else "false"
        idx32_str = "true" if sm.indices_32_bit else "false"
        mat_name = _attr(sm.material_name or "")
        lines.append(
            f'        <submesh material="{mat_name}" usesharedvertices="{shared_str}" '
            f'use32bitindexes="{idx32_str}" operationtype="{op_str}">'
        )

        # Texture aliases (rare, deprecated in Ogre 1.10)
        if sm.texture_alias_map:
            lines.append("            <textures>")
            for alias, tex in sm.texture_alias_map.items():
                lines.append(
                    f'                <texture alias="{_attr(alias)}" name="{_attr(tex)}" />'
                )
            lines.append("            </textures>")

        # Faces
        idx = sm.get_index_array()
        if idx is not None and len(idx) > 0:
            if sm.operation_type == OT.TRIANGLE_LIST:
                tri_count = len(idx) // 3
                lines.append(f'            <faces count="{tri_count}">')
                tris = idx[: tri_count * 3].reshape(-1, 3)
                for a, b, c in tris.tolist():
                    lines.append(f'                <face v1="{a}" v2="{b}" v3="{c}" />')
                lines.append("            </faces>")
            elif sm.operation_type in (OT.TRIANGLE_STRIP, OT.TRIANGLE_FAN):
                # Ogre XML writes first 3 indices on first <face>, then 1 per <face>
                fcount = max(0, len(idx) - 2)
                lines.append(f'            <faces count="{fcount}">')
                if len(idx) >= 3:
                    lines.append(
                        f'                <face v1="{int(idx[0])}" v2="{int(idx[1])}" v3="{int(idx[2])}" />'
                    )
                    for k in range(3, len(idx)):
                        lines.append(f'                <face v1="{int(idx[k])}" />')
                lines.append("            </faces>")
            elif sm.operation_type == OT.LINE_LIST:
                lcount = len(idx) // 2
                lines.append(f'            <faces count="{lcount}">')
                pairs = idx[: lcount * 2].reshape(-1, 2)
                for a, b in pairs.tolist():
                    lines.append(f'                <face v1="{a}" v2="{b}" />')
                lines.append("            </faces>")
            else:
                lines.append(f'            <faces count="{len(idx)}">')
                for a in idx.tolist():
                    lines.append(f'                <face v1="{a}" />')
                lines.append("            </faces>")
        else:
            lines.append('            <faces count="0" />')

        # Submesh geometry
        if not sm.use_shared_vertices and sm.vertex_data is not None:
            _emit_vertex_data_xml(lines, "geometry", sm.vertex_data, "            ")

        # Submesh bone assignments
        if sm.bone_assignment_map:
            lines.append("            <boneassignments>")
            vbas = (
                sm.bone_assignments_in_creation_order()
                if mesh.preserve_bone_assignment_order
                else sm.bone_assignments()
            )
            for vba in vbas:
                lines.append(
                    f'                <vertexboneassignment vertexindex="{vba.vertex_index}" '
                    f'boneindex="{vba.bone_index}" weight="{_fmt_f(vba.weight)}" />'
                )
            lines.append("            </boneassignments>")

        lines.append("        </submesh>")
    lines.append("    </submeshes>")

    # Skeleton link
    if mesh.skeleton_name:
        lines.append(f'    <skeletonlink name="{_attr(mesh.skeleton_name)}" />')

    # Shared geometry bone assignments
    if mesh.bone_assignment_map:
        lines.append("    <boneassignments>")
        vbas = (
            mesh.bone_assignments_in_creation_order()
            if mesh.preserve_bone_assignment_order
            else mesh.bone_assignments()
        )
        for vba in vbas:
            lines.append(
                f'        <vertexboneassignment vertexindex="{vba.vertex_index}" '
                f'boneindex="{vba.bone_index}" weight="{_fmt_f(vba.weight)}" />'
            )
        lines.append("    </boneassignments>")

    # Submesh names
    if mesh.name_table:
        lines.append("    <submeshnames>")
        for idx_key, name in mesh.name_table.items():
            if name is not None:
                lines.append(
                    f'        <submeshname name="{_attr(name)}" index="{idx_key}" />'
                )
        lines.append("    </submeshnames>")

    # Poses (decoded from raw_chunks if present)
    all_poses: list[dict] = []
    for cid, raw in mesh.raw_chunks:
        if cid == MeshChunkID.POSES:
            all_poses.extend(_decode_poses_chunk(raw))
    if all_poses:
        lines.append("    <poses>")
        for pose in all_poses:
            if pose["target"] == 0:
                target_str = "mesh"
                index_attr = ""
            else:
                target_str = "submesh"
                index_attr = f' index="{pose["target"] - 1}"'
            lines.append(
                f'        <pose target="{target_str}"{index_attr} name="{_attr(pose["name"])}">'
            )
            for v_idx, ox, oy, oz, normal in pose["offsets"]:
                if normal is not None:
                    lines.append(
                        f'            <poseoffset index="{v_idx}" '
                        f'x="{_fmt_f(ox)}" y="{_fmt_f(oy)}" z="{_fmt_f(oz)}" '
                        f'nx="{_fmt_f(normal[0])}" ny="{_fmt_f(normal[1])}" nz="{_fmt_f(normal[2])}" />'
                    )
                else:
                    lines.append(
                        f'            <poseoffset index="{v_idx}" '
                        f'x="{_fmt_f(ox)}" y="{_fmt_f(oy)}" z="{_fmt_f(oz)}" />'
                    )
            lines.append("        </pose>")
        lines.append("    </poses>")

    lines.append("</mesh>")
    return "\n".join(lines) + "\n"


def mesh_from_xml_root(root: ET.Element) -> Mesh:
    """Parse an Ogre ``<mesh>`` XML ElementTree root into a ``Mesh`` object."""
    if root.tag != "mesh":
        raise ValueError(f"Expected <mesh> root element, got <{root.tag}>")

    mesh = Mesh()
    mesh.skeletally_animated = False
    mesh.preserve_bone_assignment_order = True
    all_positions: list[np.ndarray] = []

    # Shared geometry
    shared_el = root.find("sharedgeometry")
    if shared_el is not None:
        pos = _parse_vertex_data_xml(shared_el, mesh.create_shared_vertex_data())
        if pos is not None and len(pos) > 0:
            all_positions.append(pos)

    # Submeshes
    submeshes_el = root.find("submeshes")
    if submeshes_el is not None:
        for sm_el in submeshes_el.findall("submesh"):
            sm = mesh.create_submesh()
            sm.material_name = sm_el.attrib.get("material", "")
            sm.use_shared_vertices = _parse_bool(
                sm_el.attrib.get("usesharedvertices"), default=False
            )
            op_name = sm_el.attrib.get("operationtype", "triangle_list").strip().lower()
            sm.operation_type = _XML_TO_OT.get(op_name, OT.TRIANGLE_LIST)

            # Texture aliases
            tex_el = sm_el.find("textures")
            if tex_el is not None:
                for t in tex_el.findall("texture"):
                    alias = t.attrib.get("alias", "")
                    name = t.attrib.get("name", "")
                    if alias:
                        sm.texture_alias_map[alias] = name

            # Faces
            faces_el = sm_el.find("faces")
            indices: list[int] = []
            if faces_el is not None:
                for f_el in faces_el.findall("face"):
                    if "v1" in f_el.attrib:
                        indices.append(int(f_el.attrib["v1"]))
                    if "v2" in f_el.attrib:
                        indices.append(int(f_el.attrib["v2"]))
                    if "v3" in f_el.attrib:
                        indices.append(int(f_el.attrib["v3"]))

            use32 = _parse_bool(sm_el.attrib.get("use32bitindexes"), default=False)
            if indices and max(indices) > 0xFFFF:
                use32 = True
            sm.indices_32_bit = use32
            sm.index_count = len(indices)
            dtype = "<u4" if use32 else "<u2"
            idx_arr = np.asarray(indices, dtype=dtype)
            sm.set_index_buffer(idx_arr.tobytes())

            # Submesh geometry
            if not sm.use_shared_vertices:
                geom_el = sm_el.find("geometry")
                if geom_el is not None:
                    pos = _parse_vertex_data_xml(geom_el, sm.create_vertex_data())
                    if pos is not None and len(pos) > 0:
                        all_positions.append(pos)

            # Submesh bone assignments
            ba_el = sm_el.find("boneassignments")
            if ba_el is not None:
                for vba_el in ba_el.findall("vertexboneassignment"):
                    sm.create_bone_assignment(
                        int(vba_el.attrib["vertexindex"]),
                        int(vba_el.attrib["boneindex"]),
                        float(vba_el.attrib["weight"]),
                    )

    # Skeleton link
    skel_el = root.find("skeletonlink")
    if skel_el is not None and skel_el.attrib.get("name"):
        mesh.skeleton_name = skel_el.attrib["name"]
        mesh.skeletally_animated = True

    # Shared geometry bone assignments
    mesh_ba_el = root.find("boneassignments")
    if mesh_ba_el is not None:
        for vba_el in mesh_ba_el.findall("vertexboneassignment"):
            mesh.create_bone_assignment(
                int(vba_el.attrib["vertexindex"]),
                int(vba_el.attrib["boneindex"]),
                float(vba_el.attrib["weight"]),
            )

    # Submesh names
    names_el = root.find("submeshnames")
    if names_el is not None:
        for n_el in names_el.findall("submeshname"):
            idx = int(n_el.attrib["index"])
            mesh.name_table[idx] = n_el.attrib["name"]

    # Poses
    poses_el = root.find("poses")
    if poses_el is not None:
        poses_list: list[dict] = []
        for p_el in poses_el.findall("pose"):
            target_str = p_el.attrib.get("target", "submesh").strip().lower()
            if target_str == "mesh":
                target_id = 0
            else:
                target_id = int(p_el.attrib.get("index", "0")) + 1
            offsets = []
            includes_normals = False
            for po in p_el.findall("poseoffset"):
                v_idx = int(po.attrib["index"])
                ox = float(po.attrib["x"])
                oy = float(po.attrib["y"])
                oz = float(po.attrib["z"])
                if "nx" in po.attrib or "ny" in po.attrib or "nz" in po.attrib:
                    includes_normals = True
                    normal = (
                        float(po.attrib.get("nx", "0")),
                        float(po.attrib.get("ny", "0")),
                        float(po.attrib.get("nz", "0")),
                    )
                else:
                    normal = None
                offsets.append((v_idx, ox, oy, oz, normal))
            poses_list.append(
                {
                    "name": p_el.attrib.get("name", ""),
                    "target": target_id,
                    "includes_normals": includes_normals,
                    "offsets": offsets,
                }
            )
        if poses_list:
            mesh.raw_chunks.append((MeshChunkID.POSES, _encode_poses_chunk(poses_list)))

    # Bounds: read explicit <bounds> if present, else compute from positions (Ogre standard)
    bounds_el = root.find("bounds")
    if bounds_el is not None:
        mesh.aabb = AxisAlignedBoundingBox()
        mesh.aabb.min_x = float(bounds_el.attrib.get("minx", "0"))
        mesh.aabb.min_y = float(bounds_el.attrib.get("miny", "0"))
        mesh.aabb.min_z = float(bounds_el.attrib.get("minz", "0"))
        mesh.aabb.max_x = float(bounds_el.attrib.get("maxx", "0"))
        mesh.aabb.max_y = float(bounds_el.attrib.get("maxy", "0"))
        mesh.aabb.max_z = float(bounds_el.attrib.get("maxz", "0"))
        mesh.bound_radius = float(bounds_el.attrib.get("radius", "0"))
    elif all_positions:
        pts = np.concatenate(all_positions, axis=0)
        pmin = pts.min(axis=0)
        pmax = pts.max(axis=0)
        mesh.aabb = AxisAlignedBoundingBox()
        mesh.aabb.min_x = float(pmin[0])
        mesh.aabb.min_y = float(pmin[1])
        mesh.aabb.min_z = float(pmin[2])
        mesh.aabb.max_x = float(pmax[0])
        mesh.aabb.max_y = float(pmax[1])
        mesh.aabb.max_z = float(pmax[2])
        sq_dists = (pts * pts).sum(axis=1)
        mesh.bound_radius = float(math.sqrt(float(sq_dists.max())))
    else:
        mesh.aabb = AxisAlignedBoundingBox()
        mesh.bound_radius = 0.0

    return mesh


def mesh_to_xml(mesh_path: str, xml_path: str | None = None) -> str:
    """Convert a binary ``.mesh`` file to ``.mesh.xml``."""
    out_path = xml_path if xml_path is not None else (mesh_path + ".xml")
    with open(mesh_path, "rb") as f:
        mesh = MeshSerializer(f, ogre_space=True).read()
    xml_text = mesh_to_xml_string(mesh)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(xml_text)
    return out_path


def xml_to_mesh(xml_path: str, mesh_path: str | None = None) -> str:
    """Convert a ``.mesh.xml`` file to a binary ``.mesh`` file."""
    if mesh_path is None:
        if xml_path.lower().endswith(".xml"):
            mesh_path = xml_path[:-4]
        else:
            mesh_path = xml_path + ".mesh"
    tree = ET.parse(xml_path)
    mesh = mesh_from_xml_root(tree.getroot())
    buf = io.BytesIO()
    MeshSerializer(buf, ogre_space=True).write(mesh)
    with open(mesh_path, "wb") as f:
        f.write(buf.getvalue())
    return mesh_path


# ---------------------------------------------------------------------------
# Skeleton: Binary <-> XML
# ---------------------------------------------------------------------------


def skeleton_to_xml_string(skel: Skeleton) -> str:
    """Serialize an in-memory ``Skeleton`` object (in Ogre space) to Ogre XML text."""
    blend_str = _BLENDMODE_TO_XML.get(skel.blendmode, "average")
    lines: list[str] = [f'<skeleton blendmode="{blend_str}">']

    # Bones (pretty-printed with newline/indent inside <rotation> so OgreImport.py's
    # minidom `b.childNodes[1]` finds <axis> reliably!)
    lines.append("    <bones>")
    for bone in skel.bones():
        lines.append(f'        <bone id="{bone.handle}" name="{_attr(bone.name)}">')
        lines.append(
            f'            <position x="{_fmt_f(bone.position.x)}" '
            f'y="{_fmt_f(bone.position.y)}" z="{_fmt_f(bone.position.z)}" />'
        )
        angle, ax, ay, az = _quat_to_angle_axis(bone.orientation)
        lines.append(f'            <rotation angle="{_fmt_f(angle)}">')
        lines.append(
            f'                <axis x="{_fmt_f(ax)}" y="{_fmt_f(ay)}" z="{_fmt_f(az)}" />'
        )
        lines.append("            </rotation>")
        if bone.scale is not None and (
            bone.scale.x != 1.0 or bone.scale.y != 1.0 or bone.scale.z != 1.0
        ):
            lines.append(
                f'            <scale x="{_fmt_f(bone.scale.x)}" '
                f'y="{_fmt_f(bone.scale.y)}" z="{_fmt_f(bone.scale.z)}" />'
            )
        lines.append("        </bone>")
    lines.append("    </bones>")

    # Bone hierarchy
    parents = [b for b in skel.bones() if b.parent is not None]
    if parents:
        lines.append("    <bonehierarchy>")
        for bone in parents:
            lines.append(
                f'        <boneparent bone="{_attr(bone.name)}" '
                f'parent="{_attr(bone.parent.name)}" />'
            )
        lines.append("    </bonehierarchy>")
    else:
        lines.append("    <bonehierarchy />")

    # Animations
    anims = list(skel.animations())
    if anims:
        lines.append("    <animations>")
        for anim in anims:
            base_attrs = ""
            if getattr(anim, "use_base_keyframe", False) or getattr(
                anim, "_use_base_keyframe", False
            ):
                bname = anim.base_keyframe_animation_name or ""
                btime = getattr(anim, "base_keyframe_time", 0.0)
                base_attrs = (
                    f' basekeyframeanimationname="{_attr(bname)}" '
                    f'basekeyframetime="{_fmt_f(btime)}"'
                )
            lines.append(
                f'        <animation name="{_attr(anim.name)}" '
                f'length="{_fmt_f(anim.duration)}"{base_attrs}>'
            )
            tracks = list(anim.tracks())
            if not tracks:
                lines.append("            <tracks />")
            else:
                lines.append("            <tracks>")
                for track in tracks:
                    lines.append(
                        f'                <track bone="{_attr(track.target_bone.name)}">'
                    )
                    lines.append("                    <keyframes>")
                    for kf in track.keyframe_list:
                        lines.append(
                            f'                        <keyframe time="{_fmt_f(kf.time)}">'
                        )
                        lines.append(
                            f'                            <translate x="{_fmt_f(kf.translation.x)}" '
                            f'y="{_fmt_f(kf.translation.y)}" z="{_fmt_f(kf.translation.z)}" />'
                        )
                        angle, ax, ay, az = _quat_to_angle_axis(kf.rotation)
                        lines.append(
                            f'                            <rotate angle="{_fmt_f(angle)}">'
                        )
                        lines.append(
                            f'                                <axis x="{_fmt_f(ax)}" '
                            f'y="{_fmt_f(ay)}" z="{_fmt_f(az)}" />'
                        )
                        lines.append("                            </rotate>")
                        if kf.scale is not None and (
                            kf.scale.x != 1.0 or kf.scale.y != 1.0 or kf.scale.z != 1.0
                        ):
                            lines.append(
                                f'                            <scale x="{_fmt_f(kf.scale.x)}" '
                                f'y="{_fmt_f(kf.scale.y)}" z="{_fmt_f(kf.scale.z)}" />'
                            )
                        lines.append("                        </keyframe>")
                    lines.append("                    </keyframes>")
                    lines.append("                </track>")
                lines.append("            </tracks>")
            lines.append("        </animation>")
        lines.append("    </animations>")

    # Linked skeleton animation sources
    sources = list(skel.sources())
    if sources:
        lines.append("    <animationlinks>")
        for lsas in sources:
            lines.append(
                f'        <animationlink skeletonName="{_attr(lsas.skeleton_name)}" '
                f'scale="{_fmt_f(lsas.scale)}" />'
            )
        lines.append("    </animationlinks>")

    lines.append("</skeleton>")
    return "\n".join(lines) + "\n"


def skeleton_from_xml_root(root: ET.Element) -> Skeleton:
    """Parse an Ogre ``<skeleton>`` XML ElementTree root into a ``Skeleton`` object."""
    if root.tag != "skeleton":
        raise ValueError(f"Expected <skeleton> root element, got <{root.tag}>")

    skel = Skeleton()
    blend_attr = root.attrib.get("blendmode", "average").strip().lower()
    skel.blendmode = _XML_TO_BLENDMODE.get(blend_attr, AnimBlend.AVERAGE)

    # Bones
    bones_el = root.find("bones")
    if bones_el is not None:
        next_handle = 0
        for b_el in bones_el.findall("bone"):
            name = b_el.attrib["name"]
            if "id" in b_el.attrib:
                handle = int(b_el.attrib["id"])
            else:
                handle = next_handle
            next_handle = max(next_handle, handle + 1)

            pos_el = b_el.find("position")
            if pos_el is not None:
                pos = Vector3(
                    float(pos_el.attrib["x"]),
                    float(pos_el.attrib["y"]),
                    float(pos_el.attrib["z"]),
                )
            else:
                pos = Vector3(0.0, 0.0, 0.0)

            rot_el = b_el.find("rotation")
            if rot_el is not None:
                angle = float(rot_el.attrib.get("angle", "0"))
                axis_el = rot_el.find("axis")
                if axis_el is not None:
                    ori = _angle_axis_to_quat(
                        angle,
                        float(axis_el.attrib["x"]),
                        float(axis_el.attrib["y"]),
                        float(axis_el.attrib["z"]),
                    )
                else:
                    ori = Quaternion(1.0, 0.0, 0.0, 0.0)
            else:
                ori = Quaternion(1.0, 0.0, 0.0, 0.0)

            scl_el = b_el.find("scale")
            if scl_el is not None:
                if "factor" in scl_el.attrib:
                    sf = float(scl_el.attrib["factor"])
                    scale = Vector3(sf, sf, sf)
                else:
                    scale = Vector3(
                        float(scl_el.attrib.get("x", "1")),
                        float(scl_el.attrib.get("y", "1")),
                        float(scl_el.attrib.get("z", "1")),
                    )
            else:
                scale = Vector3(1.0, 1.0, 1.0)

            skel.create_bone(name, handle, pos, ori, scale)

    # Bone hierarchy
    bh_el = root.find("bonehierarchy")
    if bh_el is not None:
        for bp_el in bh_el.findall("boneparent"):
            child_name = bp_el.attrib["bone"]
            parent_name = bp_el.attrib["parent"]
            if skel.bone_name_exists(child_name) and skel.bone_name_exists(parent_name):
                child_bone = skel.get_bone_by_name(child_name)
                parent_bone = skel.get_bone_by_name(parent_name)
                parent_bone.add_child(child_bone)

    # Animations
    anims_el = root.find("animations")
    if anims_el is not None:
        for a_el in anims_el.findall("animation"):
            anim_name = a_el.attrib["name"]
            length = float(a_el.attrib.get("length", "0"))
            anim = skel.create_animation(anim_name, length)
            if "basekeyframeanimationname" in a_el.attrib:
                anim.use_base_keyframe = True
                anim.base_keyframe_animation_name = a_el.attrib[
                    "basekeyframeanimationname"
                ]
                anim.base_keyframe_time = float(
                    a_el.attrib.get("basekeyframetime", "0")
                )

            tracks_el = a_el.find("tracks")
            if tracks_el is None:
                continue
            for t_el in tracks_el.findall("track"):
                bone_name = t_el.attrib["bone"]
                if not skel.bone_name_exists(bone_name):
                    continue
                bone = skel.get_bone_by_name(bone_name)
                track = anim.create_track(bone)
                kfs_el = t_el.find("keyframes")
                if kfs_el is None:
                    continue
                for kf_el in kfs_el.findall("keyframe"):
                    t = float(kf_el.attrib.get("time", "0"))
                    tr_el = kf_el.find("translate")
                    if tr_el is not None:
                        trans = Vector3(
                            float(tr_el.attrib["x"]),
                            float(tr_el.attrib["y"]),
                            float(tr_el.attrib["z"]),
                        )
                    else:
                        trans = Vector3(0.0, 0.0, 0.0)

                    rot_el = kf_el.find("rotate")
                    if rot_el is not None:
                        angle = float(rot_el.attrib.get("angle", "0"))
                        axis_el = rot_el.find("axis")
                        if axis_el is not None:
                            rot = _angle_axis_to_quat(
                                angle,
                                float(axis_el.attrib["x"]),
                                float(axis_el.attrib["y"]),
                                float(axis_el.attrib["z"]),
                            )
                        else:
                            rot = Quaternion(1.0, 0.0, 0.0, 0.0)
                    else:
                        rot = Quaternion(1.0, 0.0, 0.0, 0.0)

                    scl_el = kf_el.find("scale")
                    if scl_el is not None:
                        if "factor" in scl_el.attrib:
                            sf = float(scl_el.attrib["factor"])
                            scl = Vector3(sf, sf, sf)
                        else:
                            scl = Vector3(
                                float(scl_el.attrib.get("x", "1")),
                                float(scl_el.attrib.get("y", "1")),
                                float(scl_el.attrib.get("z", "1")),
                            )
                    else:
                        scl = Vector3(1.0, 1.0, 1.0)

                    track.create_keyframe(t, rot=rot, trans=trans, scale=scl)

    # Linked skeleton animation sources
    links_el = root.find("animationlinks")
    if links_el is not None:
        for l_el in links_el.findall("animationlink"):
            sname = l_el.attrib.get("skeletonName", "")
            scale = float(l_el.attrib.get("scale", "1"))
            if sname:
                lsas = _ogreskeleton.LinkedSkeletonAnimationSource()
                lsas.skeleton_name = sname
                lsas.scale = scale
                skel.linked_skeleton_animation_source_list.append(lsas)

    return skel


def skeleton_to_xml(skeleton_path: str, xml_path: str | None = None) -> str:
    """Convert a binary ``.skeleton`` file to ``.skeleton.xml``."""
    out_path = xml_path if xml_path is not None else (skeleton_path + ".xml")
    with open(skeleton_path, "rb") as f:
        skel = SkeletonSerializer(f, ogre_space=True).read()
    xml_text = skeleton_to_xml_string(skel)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(xml_text)
    return out_path


def xml_to_skeleton(xml_path: str, skeleton_path: str | None = None) -> str:
    """Convert a ``.skeleton.xml`` file to a binary ``.skeleton`` file."""
    if skeleton_path is None:
        if xml_path.lower().endswith(".xml"):
            skeleton_path = xml_path[:-4]
        else:
            skeleton_path = xml_path + ".skeleton"
    tree = ET.parse(xml_path)
    skel = skeleton_from_xml_root(tree.getroot())
    buf = io.BytesIO()
    SkeletonSerializer(buf, ogre_space=True).write(skel)
    with open(skeleton_path, "wb") as f:
        f.write(buf.getvalue())
    return skeleton_path


# ---------------------------------------------------------------------------
# Auto-detecting converter + drop-in CLI
# ---------------------------------------------------------------------------


def convert_file(
    src_path: str, dst_path: str | None = None, *, quiet: bool = False
) -> str:
    """Convert between Ogre binary (.mesh/.skeleton) and XML (.mesh.xml/.skeleton.xml)."""
    lower = src_path.lower()
    if lower.endswith(".mesh.xml"):
        out = xml_to_mesh(src_path, dst_path)
    elif lower.endswith(".skeleton.xml"):
        out = xml_to_skeleton(src_path, dst_path)
    elif lower.endswith(".mesh"):
        out = mesh_to_xml(src_path, dst_path)
    elif lower.endswith(".skeleton"):
        out = skeleton_to_xml(src_path, dst_path)
    elif lower.endswith(".xml"):
        root = ET.parse(src_path).getroot()
        if root.tag == "mesh":
            out = xml_to_mesh(src_path, dst_path)
        elif root.tag == "skeleton":
            out = xml_to_skeleton(src_path, dst_path)
        else:
            raise ValueError(f"Unrecognized Ogre XML root tag <{root.tag}> in {src_path}")
    else:
        raise ValueError(
            f"Unsupported Ogre file extension for {src_path!r} "
            "(expected .mesh, .skeleton, .mesh.xml, .skeleton.xml, or .xml)"
        )
    if not quiet:
        print(f"Converted {src_path} -> {out}")
    return out


_FLAGS_WITH_VALUE = {"-log", "-l", "-d", "-p", "-ts", "-td", "-v", "-endian"}
_FLAGS_NO_VALUE = {"-q", "-e", "-r", "-o", "-t", "-s", "-b", "-h", "--help"}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    quiet = False
    positional: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("-h", "--help"):
            print(
                "Usage: ogre_xml_codec.py [-q] <source> [dest]\n"
                "Pure-Python Ogre .mesh/.skeleton <-> XML converter."
            )
            return 0
        if tok == "-q":
            quiet = True
            i += 1
        elif tok in _FLAGS_WITH_VALUE:
            i += 2
        elif tok in _FLAGS_NO_VALUE:
            i += 1
        elif tok.startswith("-"):
            # Accept unknown single-token OgreXMLConverter flags gracefully
            i += 1
        else:
            positional.append(tok)
            i += 1

    if not positional or len(positional) > 2:
        sys.stderr.write("Usage: ogre_xml_codec.py [-q] <source> [dest]\n")
        return 2

    src = positional[0]
    dst = positional[1] if len(positional) == 2 else None
    try:
        convert_file(src, dst, quiet=quiet)
        return 0
    except Exception as exc:
        sys.stderr.write(f"ogre_xml_codec error: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
