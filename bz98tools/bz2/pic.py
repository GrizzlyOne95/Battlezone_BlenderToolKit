# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Softimage PIC decoder and the PIC -> Blender image helper.

:func:`decode_pic` is bpy-free. It returns ``(width, height, has_alpha,
rgba)`` where ``rgba`` holds 8-bit RGBA pixels **bottom row first** (Blender's
pixel order). Channels missing from every packet stay 0, alpha stays 255.

Supported: 8-bit channels; raw, pure run-length and mixed run-length packets;
any combination of chained channel packets.

:func:`load_pic_image` (needs bpy) creates or reuses the Blender image for a
``.pic`` texture, optionally caching a PNG copy next to it.
"""

import os
import struct

__all__ = ("PicError", "decode_pic", "png_path_for", "load_pic_image")

MAGIC_MIN = 0x5380F634
MAGIC_MAX = 0x5380F645
HEADER_SIZE = 104

# (mask bit, RGBA byte offset) in the fixed channel order R, G, B, A
_CHANNELS = ((0x80, 0), (0x40, 1), (0x20, 2), (0x10, 3))


class PicError(Exception):
    """Invalid or unsupported Softimage PIC data."""


class _Reader:
    __slots__ = ("data", "pos")

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, count):
        end = self.pos + count
        if end > len(self.data):
            raise PicError("Unexpected end of file")
        chunk = self.data[self.pos:end]
        self.pos = end
        return chunk

    def byte(self):
        if self.pos >= len(self.data):
            raise PicError("Unexpected end of file")
        value = self.data[self.pos]
        self.pos += 1
        return value


def _read_source(path_or_bytes):
    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        return bytes(path_or_bytes)
    with open(path_or_bytes, "rb") as handle:
        return handle.read()


def _check_packet(mask, bits, compression):
    if not any(mask & bit for bit, _ in _CHANNELS):
        raise PicError("Unsupported channel mask")
    if bits != 8:
        raise PicError("Only 8-bit Softimage PIC channels are supported")
    if compression not in (0, 1, 2):
        raise PicError("Unsupported Softimage PIC compression type")


def _decode_packet(reader, width, count, compression):
    """Decode ``width`` pixels of ``count`` channels; returns one bytearray of
    ``width`` values per channel."""
    planes = [bytearray(width) for _ in range(count)]

    if compression == 0:
        chunk = reader.take(width * count)
        for index in range(count):
            planes[index][:] = chunk[index::count]
        return planes

    x = 0
    if compression == 1:
        while x < width:
            run = reader.byte()
            if run > width - x:
                run = width - x
            value = reader.take(count)
            if run:
                for index in range(count):
                    planes[index][x:x + run] = bytes((value[index],)) * run
                x += run
        return planes

    while x < width:
        head = reader.byte()
        if head >= 128:
            if head == 128:
                run = struct.unpack(">H", reader.take(2))[0]
            else:
                run = head - 127
            if x + run > width:
                raise PicError("Mixed RLE repeat overruns scanline")
            value = reader.take(count)
            if run:
                for index in range(count):
                    planes[index][x:x + run] = bytes((value[index],)) * run
                x += run
        else:
            run = head + 1
            if x + run > width:
                raise PicError("Mixed RLE raw overruns scanline")
            chunk = reader.take(run * count)
            for index in range(count):
                planes[index][x:x + run] = chunk[index::count]
            x += run
    return planes


def decode_pic(path_or_bytes):
    """Decode a Softimage PIC file (path or raw bytes).

    Returns ``(width, height, has_alpha, rgba_bytes_bottom_up)``; raises
    :class:`PicError` on invalid data.
    """
    reader = _Reader(_read_source(path_or_bytes))

    magic = struct.unpack(">I", reader.take(4))[0]
    if not MAGIC_MIN <= magic <= MAGIC_MAX:
        raise PicError("Invalid Softimage PIC magic")
    reader.take(4 + 80)  # version, comment
    if reader.take(4) != b"PICT":
        raise PicError("Missing PICT section")
    width, height = struct.unpack(">HH", reader.take(4))
    reader.take(4 + 2 + 2)  # aspect ratio, fields, padding

    packets = []
    while True:
        chained, bits, kind, mask = reader.take(4)
        channels = [offset for bit, offset in _CHANNELS if mask & bit]
        packets.append((bits, kind & 0x0F, mask, channels))
        if not chained:
            break

    if width == 0 or height == 0:
        raise PicError("Invalid image dimensions")

    has_alpha = any(mask & 0x10 for _, _, mask, _ in packets)
    stride = width * 4
    out = bytearray(b"\x00\x00\x00\xff" * (width * height))

    checked = False
    for line in range(height):
        row = (height - 1 - line) * stride
        for bits, compression, mask, channels in packets:
            if not checked:
                _check_packet(mask, bits, compression)
            planes = _decode_packet(reader, width, len(channels), compression)
            for offset, plane in zip(channels, planes):
                out[row + offset:row + stride:4] = plane
        checked = True

    return width, height, has_alpha, bytes(out)


def png_path_for(pic_path):
    """``foo.pic`` -> ``foo.png`` in the same folder."""
    return os.path.splitext(pic_path)[0] + ".png"


# -- Blender glue --------------------------------------------------------------

PROP_SOURCE = "softimage_pic_source"
PROP_PNG = "softimage_pic_png"
PROP_FORMAT = "softimage_pic_format"
FORMAT_NAME = "Softimage PIC"


def _tag(image, pic_path, png_path=None):
    image[PROP_SOURCE] = pic_path
    if png_path is not None:
        image[PROP_PNG] = png_path
    image[PROP_FORMAT] = FORMAT_NAME


def _load_png(png_path, pic_path):
    from bpy_extras.image_utils import load_image

    image = load_image(png_path, place_holder=False, check_existing=True)
    if image is not None:
        _tag(image, pic_path, png_path)
    return image


def load_pic_image(path, convert_to_png):
    """Blender image for a resolved, existing ``.pic`` path.

    1. With ``convert_to_png`` and a companion PNG at least as new as the PIC:
       load the PNG.
    2. Else reuse an image whose ``softimage_pic_source`` equals ``path``.
    3. Else decode into a generated image named after the PIC file; with
       ``convert_to_png`` save it as the companion PNG and replace it by the
       loaded PNG. Decode errors propagate.
    """
    import bpy

    png_path = png_path_for(path)
    if (convert_to_png and os.path.exists(png_path)
            and os.path.getmtime(png_path) >= os.path.getmtime(path)):
        return _load_png(png_path, path)

    for image in bpy.data.images:
        if image.get(PROP_SOURCE) == path:
            return image

    width, height, has_alpha, rgba = decode_pic(path)
    image = bpy.data.images.new(
        os.path.basename(path), width, height, alpha=has_alpha)
    image.alpha_mode = 'CHANNEL_PACKED'
    try:
        import numpy as np

        pixels = (np.frombuffer(rgba, dtype=np.uint8).astype(np.float64)
                  / 255.0).astype(np.float32)
        image.pixels.foreach_set(pixels)
    except ImportError:
        image.pixels[:] = [value / 255.0 for value in rgba]
    _tag(image, path)

    if convert_to_png:
        image.filepath_raw = png_path
        image.file_format = 'PNG'
        image.save()
        bpy.data.images.remove(image)
        return _load_png(png_path, path)
    return image
