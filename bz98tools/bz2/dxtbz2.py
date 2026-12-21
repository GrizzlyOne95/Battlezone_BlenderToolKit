# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""DXTBZ2 -> DDS conversion (bpy-free).

A ``.dxtbz2`` starts with a 28-byte header (i32 signature, i32 DXT level,
4 x u8 average colour, i32 mip count, i32 height, i32 width, u32 size of the
top mip) followed by the texel payload. The converter writes a sibling
``.dds`` with a fixed 148-byte ``DDS ``+``DX10`` header and copies every byte
after offset 28 verbatim.

The block format is guessed the way the original importers did: BC3 when
``size // height == height`` (right for square textures), else BC1.
An existing ``.dds`` next to the source is always reused, never rewritten.
"""

import os
import struct

__all__ = ("dds_path_for", "build_dds_header", "convert_bytes", "convert_to_dds")

SOURCE_HEADER_SIZE = 28
DXGI_BC1_UNORM = 71
DXGI_BC3_UNORM = 77


def dds_path_for(src_path):
    """``foo.dxtbz2`` -> ``foo.dds`` in the same folder."""
    return os.path.splitext(src_path)[0] + ".dds"


def _parse_header(data):
    header = bytes(data[:SOURCE_HEADER_SIZE]).ljust(SOURCE_HEADER_SIZE, b"\x00")
    _sig, _level = struct.unpack_from("<ii", header, 0)
    mips, height, width = struct.unpack_from("<iii", header, 12)
    top_size = struct.unpack_from("<I", header, 24)[0]
    return mips, height, width, top_size


def build_dds_header(width, height, mips, has_alpha):
    """The 148-byte ``DDS `` + DDS_HEADER + DX10 header written by the
    converter."""
    head = bytearray(b"DDS ")
    head += struct.pack(
        "<7I", 124, 0x1007, height, width, 0, 0, mips & 0xFFFFFFFF)
    head += b"\x00" * 44  # dwReserved1[11]
    head += struct.pack(
        "<II4s5I", 32, 0x4 | (0x1 if has_alpha else 0), b"DX10", 0, 0, 0, 0, 0)
    head += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    head += struct.pack(
        "<5I", DXGI_BC3_UNORM if has_alpha else DXGI_BC1_UNORM, 3, 0, 1, 0)
    return bytes(head)


def convert_bytes(data):
    """Converted DDS bytes for DXTBZ2 ``data``, or None when the header has a
    non-positive width or height."""
    mips, height, width, top_size = _parse_header(data)
    if height <= 0 or width <= 0:
        return None
    has_alpha = (top_size // height) == height
    return build_dds_header(width, height, mips, has_alpha) + bytes(
        data[SOURCE_HEADER_SIZE:])


def convert_to_dds(src_path):
    """Write ``<stem>.dds`` next to ``src_path`` and return its path.

    Returns an already existing ``.dds`` untouched, and None when the
    conversion fails (bad dimensions or any error while reading/writing).
    """
    target = dds_path_for(src_path)
    if os.path.exists(target):
        return target
    try:
        with open(src_path, "rb") as handle:
            data = handle.read()
        converted = convert_bytes(data)
        if converted is None:
            return None
        with open(target, "wb") as out:
            out.write(converted)
    except Exception:
        return None
    return target
