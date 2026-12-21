# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Software decoder for BC4/BC5 DDS textures (used by the MSH importer).

Blender opens BC4/BC5 DDS files as empty 0x0 images; BZ2 Redux / BZCC normal
maps are BC5_SNORM. :func:`decode_dds` decodes the top mip of such a file to a
float32 ``(height, width, 4)`` NumPy array, top row first, values in 0..1:

* one channel: grey (signed data remapped ``v * 0.5 + 0.5``), alpha 1;
* two channels: a normal map - X and Y (unsigned data first remapped to
  -1..1), Z rebuilt as ``sqrt(clamp(1 - x^2 - y^2, 0, 1))``, all three stored
  as ``n * 0.5 + 0.5``; alpha 1.

Any other DDS format returns None. Missing block data raises ValueError.

:func:`repair_image` (needs bpy) replaces an empty Blender image loaded from
such a file with a packed, decoded image of the same name.

NumPy is imported lazily so this module imports without it.
"""

import os
import struct

__all__ = ("detect_format", "decode_dds", "repair_image")

# DXGI format -> (channel count, signed)
_DXGI = {
    79: (1, False),
    80: (1, False),
    81: (1, True),
    82: (2, False),
    83: (2, False),
    84: (2, True),
}
# legacy FourCC -> (channel count, signed)
_FOURCC = {
    b"ATI1": (1, False),
    b"BC4U": (1, False),
    b"BC4S": (1, True),
    b"ATI2": (2, False),
    b"BC5U": (2, False),
    b"BC5S": (2, True),
}


def detect_format(header):
    """``(channels, signed, data_offset)`` for a BC4/BC5 DDS header, else
    None. ``header`` should hold at least the first 148 bytes of the file."""
    if len(header) < 128 or header[:4] != b"DDS ":
        return None
    fourcc = bytes(header[84:88])
    if fourcc == b"DX10":
        if len(header) < 148:
            return None
        found = _DXGI.get(struct.unpack_from("<I", header, 128)[0])
        offset = 148
    else:
        found = _FOURCC.get(fourcc)
        offset = 128
    if found is None:
        return None
    return found[0], found[1], offset


def _decode_plane(np, blocks, signed):
    """``blocks``: uint8 array (n, 8). Returns float32 (n, 16) texel values,
    texel i at row i // 4, column i % 4 of its block."""
    if signed:
        raw = blocks[:, :2].view(np.int8).astype(np.float32)
        ends = np.maximum(raw, np.float32(-127.0)) / np.float32(127.0)
        low = np.float32(-1.0)
    else:
        ends = blocks[:, :2].astype(np.float32) / np.float32(255.0)
        low = np.float32(0.0)
    e0 = ends[:, 0]
    e1 = ends[:, 1]

    count = blocks.shape[0]
    palette = np.empty((count, 8), dtype=np.float32)
    palette[:, 0] = e0
    palette[:, 1] = e1
    eight = e0 > e1
    for k in range(2, 8):
        weight = np.float32((k - 1) / 7.0)
        palette[:, k] = e0 * (np.float32(1.0) - weight) + e1 * weight
    six = ~eight
    if six.any():
        for k in range(2, 6):
            weight = np.float32((k - 1) / 5.0)
            palette[six, k] = e0[six] * (np.float32(1.0) - weight) + e1[six] * weight
        palette[six, 6] = low
        palette[six, 7] = np.float32(1.0)

    bits = np.zeros(count, dtype=np.uint64)
    for j in range(6):
        bits |= blocks[:, 2 + j].astype(np.uint64) << np.uint64(8 * j)
    shifts = (np.arange(16, dtype=np.uint64) * np.uint64(3))[None, :]
    indices = ((bits[:, None] >> shifts) & np.uint64(7)).astype(np.intp)
    return np.take_along_axis(palette, indices, axis=1)


def decode_dds(path_or_bytes):
    """Decode a BC4/BC5 DDS (path or bytes) to float32 (h, w, 4), top row
    first; None for any other format."""
    import numpy as np

    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        data = bytes(path_or_bytes)
    else:
        with open(path_or_bytes, "rb") as handle:
            data = handle.read()

    found = detect_format(data[:148])
    if found is None:
        return None
    channels, signed, offset = found
    height, width = struct.unpack_from("<II", data, 12)

    bw = max(1, (width + 3) // 4)
    bh = max(1, (height + 3) // 4)
    block_bytes = 8 * channels
    needed = bw * bh * block_bytes
    payload = data[offset:offset + needed]
    if len(payload) < needed:
        raise ValueError(
            f"DDS data too short: need {needed} bytes, have {len(payload)}")
    blocks = np.frombuffer(payload, dtype=np.uint8).reshape(
        bw * bh, channels, 8)

    planes = []
    for channel in range(channels):
        texels = _decode_plane(np, blocks[:, channel, :], signed)
        grid = texels.reshape(bh, bw, 4, 4).transpose(0, 2, 1, 3)
        planes.append(grid.reshape(bh * 4, bw * 4)[:height, :width])

    out = np.empty((height, width, 4), dtype=np.float32)
    half = np.float32(0.5)
    if channels == 1:
        grey = planes[0] * half + half if signed else planes[0]
        out[..., 0] = grey
        out[..., 1] = grey
        out[..., 2] = grey
    else:
        x, y = planes
        if not signed:
            x = x * np.float32(2.0) - np.float32(1.0)
            y = y * np.float32(2.0) - np.float32(1.0)
        z = np.sqrt(np.clip(np.float32(1.0) - x * x - y * y,
                            np.float32(0.0), np.float32(1.0)))
        out[..., 0] = x * half + half
        out[..., 1] = y * half + half
        out[..., 2] = z * half + half
    out[..., 3] = np.float32(1.0)
    return out


def repair_image(image, path):
    """Replace an empty (0x0) Blender image loaded from a BC4/BC5 DDS.

    Runs only when ``image`` exists, is not packed, has size (0, 0) and
    ``path`` exists. On success the empty image is removed and a packed
    8-bit image with the same name, the decoded pixels and custom property
    ``bcn_source = path`` is created and **returned** (truthy). Otherwise
    returns None and ``image`` is untouched; a decode error is printed as
    ``BC4/BC5 decode failed for <path>: <error>``.

    Callers must use the returned image, the one passed in is gone.
    """
    if image is None or image.packed_file is not None:
        return None
    if tuple(image.size) != (0, 0) or not os.path.exists(path):
        return None
    try:
        pixels = decode_dds(path)
    except (OSError, ValueError) as exc:
        print(f"BC4/BC5 decode failed for {path}: {exc}")
        return None
    if pixels is None or pixels.size == 0:
        return None

    import bpy
    import numpy as np

    name = image.name
    height, width = pixels.shape[:2]
    bpy.data.images.remove(image)
    fixed = bpy.data.images.new(
        name, width, height, alpha=False, float_buffer=False)
    fixed.pixels.foreach_set(np.ascontiguousarray(pixels[::-1]).ravel())
    fixed.pack()
    fixed["bcn_source"] = path
    return fixed
