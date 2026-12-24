# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""bpy-free tests for the shared BZ2 helpers: PAK, PIC, DXTBZ2, BC4/BC5,
texture lookup and ``.material`` parsing (SHARED_SPEC section 12)."""

import glob
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bootstrap  # noqa: E402,F401

from bz98tools.bz2 import dxtbz2, pak, pic, textures  # noqa: E402

try:
    import numpy as np
    from bz98tools.bz2 import bcn
except ImportError:  # pragma: no cover - numpy missing
    np = None
    bcn = None

SAMPLES = os.environ.get("BZ2_SAMPLES_DIR", "")


# ----------------------------------------------------------------------------
# PAK fixtures
# ----------------------------------------------------------------------------

def build_pak(dirs, files, version=1, magic=b"DOCP"):
    """dirs: list of str; files: list of (dir_index, name, payload bytes)."""
    body = bytearray()
    data_offsets = []
    blob = bytearray()
    for _, _, payload in files:
        data_offsets.append(len(blob))
        blob += payload
    dir_table = bytearray()
    for name in dirs:
        raw = name.encode("ascii")
        dir_table += bytes([len(raw)]) + raw
    data_start = 24
    dir_offset = data_start + len(blob)
    file_table_offset = dir_offset + len(dir_table)
    file_table = bytearray()
    for (index, name, payload), rel in zip(files, data_offsets):
        raw = name.encode("ascii") if isinstance(name, str) else name
        file_table += struct.pack("<I", index) + bytes([len(raw)]) + raw
        file_table += struct.pack("<II", data_start + rel, len(payload))
    body += magic + struct.pack(
        "<5I", version, len(dirs), dir_offset, len(files), file_table_offset)
    body += blob + dir_table + file_table
    return bytes(body)


class _TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bz2shared_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        path = os.path.normpath(os.path.join(self.tmp, rel))
        os.makedirs(os.path.dirname(path) or self.tmp, exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path


DIRS = ["objects\\ISDF\\people", "", "bitmaps", "Mixed\\Case"]
FILES = [
    (0, "root.txt", b"root"),
    (1, "Rifle.XSI", b"xsi-1"),
    (2, "empty_dir.msh", b"msh-in-empty"),
    (3, "tex.pic", b"pic!"),
    (4, "Model.msh", b"msh-4"),
    (5, "beyond.xsi", b"beyond"),  # index D+1 -> root
    (3, "tex.pic", b"pic-dup-later"),  # duplicate archive path
    (1, "tex.PIC", b"other-tex"),
]


class PakHeaderTests(_TmpCase):
    def assertPakError(self, data, message):
        path = self.write("x.pak", data)
        with self.assertRaises(pak.PakError) as ctx:
            pak.PakArchive(path)
        self.assertEqual(str(ctx.exception), message)

    def test_short_and_magic(self):
        self.assertPakError(b"DOCP" + b"\x00" * 10, "Invalid Battlezone II PAK header")
        self.assertPakError(build_pak([], [], magic=b"DOCQ"),
                            "Invalid Battlezone II PAK header")

    def test_version(self):
        self.assertPakError(build_pak([], [], version=0), "Unsupported PAK version 0")
        self.assertPakError(build_pak([], [], version=2), "Unsupported PAK version 2")

    def test_table_offsets(self):
        ok = b"DOCP" + struct.pack("<5I", 1, 0, 24, 0, 24)
        archive = pak.PakArchive(self.write("ok.pak", ok))
        self.assertEqual(archive.entries, [])
        self.assertPakError(b"DOCP" + struct.pack("<5I", 1, 0, 25, 0, 24),
                            "PAK table offsets exceed file size")
        self.assertPakError(b"DOCP" + struct.pack("<5I", 1, 0, 24, 0, 25),
                            "PAK table offsets exceed file size")

    def test_quirky_table_reads(self):
        # u8 length past EOF -> IndexError (as the original)
        data = b"DOCP" + struct.pack("<5I", 1, 1, 24, 0, 24)
        with self.assertRaises(IndexError):
            pak.PakArchive(self.write("t.pak", data))
        # partial u32 at EOF yields the available bytes
        data = (b"DOCP" + struct.pack("<5I", 1, 0, 24, 1, 24)
                + struct.pack("<I", 0) + b"\x01a" + b"\x05\x00")
        entry = pak.PakArchive(self.write("u.pak", data)).entries[0]
        self.assertEqual((entry.name, entry.offset, entry.size), ("a", 5, 0))
        # non-ASCII names raise a decoding error
        bad = build_pak(["d"], [(1, b"\xe9.xsi", b"x")])
        with self.assertRaises(UnicodeDecodeError):
            pak.PakArchive(self.write("n.pak", bad))


class PakTableTests(_TmpCase):
    def setUp(self):
        super().setUp()
        self.path = self.write("data.pak", build_pak(DIRS, FILES))
        self.archive = pak.PakArchive(self.path)

    def test_archive_paths_one_based(self):
        self.assertEqual(self.archive.list_paths(), [
            "root.txt",
            "objects\\ISDF\\people\\Rifle.XSI",
            "empty_dir.msh",
            "bitmaps\\tex.pic",
            "Mixed\\Case\\Model.msh",
            "beyond.xsi",
            "bitmaps\\tex.pic",
            "objects\\ISDF\\people\\tex.PIC",
        ])
        self.assertEqual(self.archive.list_paths(".xsi"),
                         ["objects\\ISDF\\people\\Rifle.XSI", "beyond.xsi"])
        self.assertEqual(self.archive.list_paths(".MSH"),
                         ["empty_dir.msh", "Mixed\\Case\\Model.msh"])
        entry = self.archive.entries[3]
        self.assertEqual((entry.size, entry.dir_index), (4, 3))

    def test_resolve(self):
        a = self.archive
        self.assertEqual(a.resolve("objects/ISDF/people/Rifle.XSI"),
                         "objects\\ISDF\\people\\Rifle.XSI")
        self.assertEqual(a.resolve("\\OBJECTS\\isdf\\PEOPLE\\rifle.xsi\\"),
                         "objects\\ISDF\\people\\Rifle.XSI")
        self.assertEqual(a.resolve("model.MSH"), "Mixed\\Case\\Model.msh")
        self.assertIsNone(a.resolve("tex.pic"))  # ambiguous bare name
        self.assertIsNone(a.resolve("nope.xsi"))
        with self.assertRaises(pak.PakError) as ctx:
            a.resolve("tex.pic", strict=True)
        self.assertEqual(str(ctx.exception), "Archive path is ambiguous: tex.pic")
        with self.assertRaises(pak.PakError) as ctx:
            a.find_entry("a/nope.xsi")
        self.assertEqual(str(ctx.exception), "Archive entry not found: a/nope.xsi")
        # the later duplicate wins in the map
        self.assertEqual(a.read("bitmaps\\tex.pic"), b"pic-dup-later")

    def test_extract_all_and_rewrite_rules(self):
        out = os.path.join(self.tmp, "out")
        self.assertEqual(self.archive.extract_all(out), len(FILES))
        tree = {}
        for folder, _dirs, names in os.walk(out):
            for name in names:
                full = os.path.join(folder, name)
                with open(full, "rb") as handle:
                    tree[os.path.relpath(full, out).replace(os.sep, "/")] = handle.read()
        self.assertEqual(tree, {
            "root.txt": b"root",
            "objects/ISDF/people/Rifle.XSI": b"xsi-1",
            "empty_dir.msh": b"msh-in-empty",
            "bitmaps/tex.pic": b"pic-dup-later",
            "Mixed/Case/Model.msh": b"msh-4",
            "beyond.xsi": b"beyond",
            "objects/ISDF/people/tex.PIC": b"other-tex",
        })
        # without overwrite the size differs for the duplicate -> it is rewritten
        with open(os.path.join(out, "bitmaps", "tex.pic"), "rb") as handle:
            self.assertEqual(handle.read(), b"pic-dup-later")
        same_size = os.path.join(out, "root.txt")
        changed = os.path.join(out, "Mixed", "Case", "Model.msh")
        with open(same_size, "wb") as handle:
            handle.write(b"ROOT")  # same size, different bytes
        with open(changed, "wb") as handle:
            handle.write(b"longer content")
        self.archive.extract_all(out, overwrite=False)
        with open(same_size, "rb") as handle:
            self.assertEqual(handle.read(), b"ROOT")
        with open(changed, "rb") as handle:
            self.assertEqual(handle.read(), b"msh-4")
        self.archive.extract_all(out, overwrite=True)
        with open(same_size, "rb") as handle:
            self.assertEqual(handle.read(), b"root")

    def test_extract_one(self):
        out = os.path.join(self.tmp, "one")
        path = self.archive.extract("objects/isdf/people/rifle.xsi", out)
        self.assertEqual(path, os.path.join(out, "objects", "ISDF", "people", "Rifle.XSI"))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b"xsi-1")

    def test_safe_paths(self):
        self.assertEqual(pak.safe_relative_path("a\\.\\\\b/c"), os.path.join("a", "b", "c"))
        self.assertEqual(pak.safe_relative_path("\\.\\"), "")
        with self.assertRaises(pak.PakError) as ctx:
            pak.safe_relative_path("a\\..\\b")
        self.assertEqual(str(ctx.exception), "Archive path contains parent traversal")
        bad = self.write("bad.pak", build_pak(["..\\up"], [(1, "x.txt", b"x")]))
        with self.assertRaises(pak.PakError):
            pak.PakArchive(bad).extract_all(os.path.join(self.tmp, "bad"))

    def test_import_cache_skips_unsafe_entries(self):
        mixed = self.write("mixed.pak", build_pak(
            ["..\\up", "ok"], [(1, "x.txt", b"x"), (2, "good.msh", b"msh")]))
        cache = os.path.join(self.tmp, "cache")
        extracted, root = pak.extract_for_import(mixed, "ok\\good.msh", cache)
        self.assertEqual(root, cache)
        with open(extracted, "rb") as handle:
            self.assertEqual(handle.read(), b"msh")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "up")))
        self.assertTrue(os.path.isfile(os.path.join(cache, pak.MARKER_NAME)))

    def test_cache_dir_text(self):
        self.assertIsNone(pak.resolve_cache_dir_text("  ", ""))
        self.assertEqual(pak.resolve_cache_dir_text(" /abs/c ", ""), "/abs/c")
        self.assertEqual(pak.resolve_cache_dir_text("//c", os.path.join("x", "a.blend")),
                         os.path.join("x", "c"))
        with self.assertRaises(pak.PakError):
            pak.resolve_cache_dir_text("//c", "")

    def test_cache_and_marker(self):
        stat = os.stat(self.path)
        expected_dir = os.path.join(
            tempfile.gettempdir(), "bz98tools", "bz2_pak_cache",
            f"data.pak_{stat.st_size}_{int(stat.st_mtime)}")
        self.assertEqual(pak.default_cache_dir(self.path), expected_dir)

        root = os.path.join(self.tmp, "cache")
        self.assertEqual(pak.ensure_extracted(self.path, root), root)
        marker = os.path.join(root, ".bz98tools_bz2_pak_complete")
        with open(marker, "rb") as handle:
            self.assertEqual(handle.read(),
                             f"{stat.st_size}:{int(stat.st_mtime)}".encode())
        probe = os.path.join(root, "root.txt")
        with open(probe, "wb") as handle:
            handle.write(b"ROOT")  # would be overwritten by a re-extraction
        pak.ensure_extracted(self.path, root)
        with open(probe, "rb") as handle:
            self.assertEqual(handle.read(), b"ROOT")
        os.utime(self.path, (stat.st_atime, stat.st_mtime + 10))
        pak.ensure_extracted(self.path, root)
        with open(probe, "rb") as handle:
            self.assertEqual(handle.read(), b"root")

        extracted, cache_root = pak.extract_for_import(
            self.path, "mixed\\case\\model.msh", "  " + root + "  ")
        self.assertEqual(cache_root, root)
        self.assertEqual(extracted, os.path.join(root, "Mixed", "Case", "Model.msh"))

    def test_enum_items(self):
        self.assertEqual(pak.asset_enum_items("", ".xsi"), [("", "Select a .pak file", "")])
        self.assertEqual(pak.asset_enum_items(self.path + ".txt", ".xsi"),
                         [("", "Select a .pak file", "")])
        items = pak.asset_enum_items(self.path, ".xsi")
        self.assertEqual(items, [
            ("objects\\ISDF\\people\\Rifle.XSI", "objects\\ISDF\\people\\Rifle.XSI", ""),
            ("beyond.xsi", "beyond.xsi", ""),
        ])
        self.assertIs(pak.asset_enum_items(self.path, ".xsi"), items)  # cached
        empty = self.write("empty.pak", build_pak([], [(0, "a.txt", b"a")]))
        self.assertEqual(pak.asset_enum_items(empty, ".msh"),
                         [("", "No .msh assets in archive", "")])
        broken = self.write("broken.pak", b"nope")
        self.assertEqual(pak.asset_enum_items(broken, ".msh"),
                         [("", "PAK read failed: Invalid Battlezone II PAK header", "")])


# ----------------------------------------------------------------------------
# PIC fixtures
# ----------------------------------------------------------------------------

def pic_header(width, height, magic=0x5380F634, pict=b"PICT"):
    return (struct.pack(">I", magic) + b"\x00" * 4 + b"\x00" * 80 + pict
            + struct.pack(">HH", width, height) + b"\x00" * 8)


def packet(chained, kind, mask, bits=8):
    return bytes([1 if chained else 0, bits, kind, mask])


def expected_buffer(width, height, rows):
    """rows: file order (top first) list of lists of (r,g,b,a) tuples."""
    out = bytearray()
    for row in reversed(rows):
        for px in row:
            out += bytes(px)
    return bytes(out)


class PicTests(unittest.TestCase):
    def test_raw_rgba_single_packet(self):
        rows = [[(1, 2, 3, 4), (5, 6, 7, 8)], [(9, 10, 11, 12), (13, 14, 15, 16)],
                [(17, 18, 19, 20), (21, 22, 23, 24)]]
        data = pic_header(2, 3) + packet(False, 0, 0xF0)
        for row in rows:
            for px in row:
                data += bytes(px)
        w, h, alpha, rgba = pic.decode_pic(data)
        self.assertEqual((w, h, alpha), (2, 3, True))
        self.assertEqual(rgba, expected_buffer(2, 3, rows))

    def test_pure_rle_rgb_and_separate_alpha(self):
        # RGB packet pure RLE (type with high nibble set), alpha raw packet.
        data = pic_header(4, 2) + packet(True, 0x31, 0xE3) + packet(False, 0x00, 0x10)
        # row 0: 3 x (10,20,30) then count 9 (clamped to 1) of (40,50,60); alpha raw
        data += bytes([3, 10, 20, 30, 9, 40, 50, 60]) + bytes([1, 2, 3, 4])
        # row 1: count 0 (no progress), then 4 x (7,8,9); alpha raw
        data += bytes([0, 99, 99, 99, 4, 7, 8, 9]) + bytes([5, 6, 7, 8])
        w, h, alpha, rgba = pic.decode_pic(data)
        rows = [[(10, 20, 30, 1), (10, 20, 30, 2), (10, 20, 30, 3), (40, 50, 60, 4)],
                [(7, 8, 9, 5), (7, 8, 9, 6), (7, 8, 9, 7), (7, 8, 9, 8)]]
        self.assertTrue(alpha)
        self.assertEqual(rgba, expected_buffer(4, 2, rows))

    def test_mixed_rle_short_long_literal(self):
        width = 300
        data = pic_header(width, 1) + packet(False, 2, 0xC0)  # R and G only
        data += bytes([129, 1, 2])            # run of 2
        data += bytes([255, 3, 4])            # run of 128 -> 130
        data += bytes([128]) + struct.pack(">H", 160) + bytes([5, 6])  # long run -> 290
        data += bytes([128]) + struct.pack(">H", 0) + bytes([0, 0])    # zero run: no progress
        data += bytes([9]) + bytes(range(20))  # literal of 10 -> 300
        w, h, alpha, rgba = pic.decode_pic(data)
        self.assertFalse(alpha)
        row = ([(1, 2, 0, 255)] * 2 + [(3, 4, 0, 255)] * 128 + [(5, 6, 0, 255)] * 160
               + [(2 * i, 2 * i + 1, 0, 255) for i in range(10)])
        self.assertEqual(rgba, expected_buffer(width, 1, [row]))

    def test_chained_packet_order(self):
        # alpha packet first, then green-only packet; mask low bits ignored
        data = pic_header(1, 2) + packet(True, 0, 0x1F) + packet(False, 0, 0x40)
        data += bytes([200, 100]) + bytes([201, 101])
        _, _, alpha, rgba = pic.decode_pic(data)
        self.assertTrue(alpha)
        self.assertEqual(rgba, bytes([0, 101, 0, 201, 0, 100, 0, 200]))

    def assertPicError(self, data, message):
        with self.assertRaises(pic.PicError) as ctx:
            pic.decode_pic(data)
        self.assertEqual(str(ctx.exception), message)

    def test_errors(self):
        body = packet(False, 0, 0x80) + b"\x07"
        self.assertPicError(pic_header(1, 1, magic=0x5380F633) + body,
                            "Invalid Softimage PIC magic")
        self.assertPicError(pic_header(1, 1, magic=0x5380F646) + body,
                            "Invalid Softimage PIC magic")
        for magic in (0x5380F634, 0x5380F645):
            self.assertEqual(pic.decode_pic(pic_header(1, 1, magic=magic) + body)[3],
                             bytes([7, 0, 0, 255]))
        self.assertPicError(pic_header(1, 1, pict=b"PICX") + body, "Missing PICT section")
        self.assertPicError(pic_header(0, 1) + body, "Invalid image dimensions")
        self.assertPicError(pic_header(1, 0) + body, "Invalid image dimensions")
        self.assertPicError(pic_header(1, 1) + packet(False, 0, 0x0F) + b"\x00",
                            "Unsupported channel mask")
        self.assertPicError(pic_header(1, 1) + packet(False, 0, 0x80, bits=16) + b"\x00\x00",
                            "Only 8-bit Softimage PIC channels are supported")
        self.assertPicError(pic_header(1, 1) + packet(False, 3, 0x80) + b"\x00",
                            "Unsupported Softimage PIC compression type")
        self.assertPicError(pic_header(2, 1) + packet(False, 2, 0x80) + bytes([130, 1]),
                            "Mixed RLE repeat overruns scanline")
        self.assertPicError(pic_header(2, 1) + packet(False, 2, 0x80) + bytes([2, 1, 2, 3]),
                            "Mixed RLE raw overruns scanline")
        self.assertPicError(pic_header(2, 1) + packet(False, 0, 0x80) + b"\x01",
                            "Unexpected end of file")
        self.assertPicError(pic_header(2, 1)[:50], "Unexpected end of file")

    def test_png_path(self):
        self.assertEqual(pic.png_path_for(os.path.join("a", "foo.PIC")),
                         os.path.join("a", "foo.png"))

    @unittest.skipUnless(os.path.isdir(SAMPLES), "sample assets not present")
    def test_real_samples(self):
        files = sorted(glob.glob(os.path.join(SAMPLES, "**", "*.pic"), recursive=True))
        self.assertTrue(files)
        for path in files[:6] + [f for f in files if f.endswith("fvltanka0.pic")]:
            with open(path, "rb") as handle:
                head = handle.read(112)
            w, h, alpha, rgba = pic.decode_pic(path)
            self.assertEqual((w, h), struct.unpack(">HH", head[92:96]))
            self.assertEqual(len(rgba), w * h * 4)
            self.assertEqual(alpha, head[104] != 0, path)  # alpha packet chained
            if not alpha:
                self.assertTrue(all(v == 255 for v in rgba[3::4][:1000]))


# ----------------------------------------------------------------------------
# DXTBZ2
# ----------------------------------------------------------------------------

def dxtbz2_bytes(width, height, top_size, mips=1, payload=b""):
    return (struct.pack("<ii4Biii", 0x47534821, 1, 1, 2, 3, 4, mips, height, width)
            + struct.pack("<I", top_size) + payload)


def expected_dds_header(width, height, mips, alpha):
    words = [124, 0x1007, height, width, 0, 0, mips] + [0] * 11
    words += [32, 0x5 if alpha else 0x4]
    head = b"DDS " + struct.pack("<20I", *words[:20])
    head += b"DX10" + struct.pack("<5I", 0, 0, 0, 0, 0)
    head += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    head += struct.pack("<5I", 77 if alpha else 71, 3, 0, 1, 0)
    return head


class Dxtbz2Tests(_TmpCase):
    def convert(self, name, data):
        src = self.write(name, data)
        return src, dxtbz2.convert_to_dds(src)

    def test_alpha_heuristic_and_bytes(self):
        cases = [
            ("sq_bc1.dxtbz2", 128, 128, 8192, False),
            ("sq_bc3.dxtbz2", 128, 128, 16384, True),
            ("wide_bc1.dxtbz2", 256, 128, 16384, True),   # misread as BC3
            ("wide_bc3.dxtbz2", 256, 128, 32768, False),  # misread as BC1
        ]
        for name, w, h, size, alpha in cases:
            payload = bytes(range(256)) * 3
            src, dds = self.convert(name, dxtbz2_bytes(w, h, size, mips=7, payload=payload))
            self.assertEqual(dds, os.path.splitext(src)[0] + ".dds")
            with open(dds, "rb") as handle:
                out = handle.read()
            self.assertEqual(len(out), 148 + len(payload))
            self.assertEqual(out[:148], expected_dds_header(w, h, 7, alpha), name)
            self.assertEqual(out[148:], payload)

    def test_exact_header_hex(self):
        header = dxtbz2.build_dds_header(64, 32, 3, False)
        self.assertEqual(header.hex(), (
            "444453207c000000071000002000000040000000000000000000000003000000"
            "0000000000000000000000000000000000000000000000000000000000000000"
            "0000000000000000000000002000000004000000445831300000000000000000"
            "0000000000000000000000000010000000000000000000000000000000000000"
            "4700000003000000000000000100000000000000"
        ))

    def test_failures_and_reuse(self):
        self.assertIsNone(self.convert("zero.dxtbz2", dxtbz2_bytes(0, 4, 0))[1])
        self.assertIsNone(self.convert("neg.dxtbz2", dxtbz2_bytes(4, -4, 0))[1])
        self.assertIsNone(self.convert("short.dxtbz2", b"\x01\x02\x03")[1])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "zero.dds")))
        self.assertIsNone(dxtbz2.convert_to_dds(os.path.join(self.tmp, "missing.dxtbz2")))
        existing = self.write("keep.dds", b"stale")
        src = self.write("keep.dxtbz2", dxtbz2_bytes(4, 4, 8, payload=b"x" * 8))
        self.assertEqual(dxtbz2.convert_to_dds(src), existing)
        with open(existing, "rb") as handle:
            self.assertEqual(handle.read(), b"stale")

    @unittest.skipUnless(os.path.isdir(SAMPLES), "sample assets not present")
    def test_real_samples(self):
        files = sorted(glob.glob(os.path.join(SAMPLES, "**", "*.dxtbz2"), recursive=True))
        self.assertTrue(files)
        for path in files[:5]:
            copy = os.path.join(self.tmp, os.path.basename(path))
            shutil.copyfile(path, copy)
            dds = dxtbz2.convert_to_dds(copy)
            with open(path, "rb") as handle:
                src = handle.read()
            with open(dds, "rb") as handle:
                out = handle.read()
            _, _, h, w = struct.unpack_from("<iiii", src, 8)
            size = struct.unpack_from("<I", src, 24)[0]
            self.assertEqual(out[148:], src[28:])
            self.assertEqual(struct.unpack_from("<II", out, 12), (h, w))
            self.assertEqual(out[128], 77 if size // h == h else 71)


# ----------------------------------------------------------------------------
# BC4 / BC5
# ----------------------------------------------------------------------------

def dds_bytes(width, height, fourcc=None, dxgi=None, payload=b""):
    words = [124, 0x1007, height, width, 0, 0, 1] + [0] * 11 + [32, 0x4]
    head = b"DDS " + struct.pack("<20I", *words)
    head += (b"DX10" if dxgi is not None else fourcc) + b"\x00" * 20
    head += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    if dxgi is not None:
        head += struct.pack("<5I", dxgi, 3, 0, 1, 0)
    return head + payload


def ref_block(block, signed):
    """Scalar reference decode of one 8-byte BC4 block -> 16 float32."""
    f32 = np.float32
    if signed:
        raw = [b - 256 if b > 127 else b for b in block[:2]]
        e0, e1 = (f32(max(v, -127)) / f32(127) for v in raw)
        low = f32(-1)
    else:
        e0, e1 = (f32(v) / f32(255) for v in block[:2])
        low = f32(0)
    pal = [e0, e1]
    if e0 > e1:
        for k in range(2, 8):
            t = f32((k - 1) / 7)
            pal.append(e0 * (f32(1) - t) + e1 * t)
    else:
        for k in range(2, 6):
            t = f32((k - 1) / 5)
            pal.append(e0 * (f32(1) - t) + e1 * t)
        pal += [low, f32(1)]
    bits = int.from_bytes(bytes(block[2:8]), "little")
    return [pal[(bits >> (3 * i)) & 7] for i in range(16)]


def ref_plane(blocks, bw, bh, w, h, signed):
    grid = [[0.0] * (bw * 4) for _ in range(bh * 4)]
    for n, block in enumerate(blocks):
        by, bx = divmod(n, bw)
        vals = ref_block(block, signed)
        for i, v in enumerate(vals):
            grid[by * 4 + i // 4][bx * 4 + i % 4] = v
    return [row[:w] for row in grid[:h]]


def random_blocks(seed, count, extra=()):
    import random
    rng = random.Random(seed)
    blocks = [bytes(rng.randrange(256) for _ in range(8)) for _ in range(count)]
    for i, (e0, e1) in enumerate(extra):
        if i < count:
            blocks[i] = bytes([e0, e1]) + blocks[i][2:]
    return blocks


@unittest.skipIf(np is None, "numpy not available")
class BcnTests(unittest.TestCase):
    ENDPOINTS = [(200, 10), (10, 200), (77, 77), (0x80, 0x81), (0x81, 0x80),
                 (0x7F, 0x80), (0x80, 0x7F), (255, 0), (0, 255)]

    def check(self, w, h, channels, signed, fourcc=None, dxgi=None, seed=1):
        bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
        planes = [random_blocks(seed + c, bw * bh, self.ENDPOINTS) for c in range(channels)]
        payload = b"".join(
            b"".join(planes[c][n] for c in range(channels)) for n in range(bw * bh))
        out = bcn.decode_dds(dds_bytes(w, h, fourcc, dxgi, payload))
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(out.shape, (h, w, 4))
        refs = [np.array(ref_plane(planes[c], bw, bh, w, h, signed), dtype=np.float32)
                for c in range(channels)]
        if channels == 1:
            grey = refs[0] * np.float32(0.5) + np.float32(0.5) if signed else refs[0]
            for k in range(3):
                np.testing.assert_allclose(out[..., k], grey, atol=1e-6)
        else:
            x, y = refs
            if not signed:
                x, y = x * 2 - 1, y * 2 - 1
            z = np.sqrt(np.clip(1 - x * x - y * y, 0, 1))
            np.testing.assert_allclose(out[..., 0], x * 0.5 + 0.5, atol=1e-6)
            np.testing.assert_allclose(out[..., 1], y * 0.5 + 0.5, atol=1e-6)
            np.testing.assert_allclose(out[..., 2], z * 0.5 + 0.5, atol=1e-6)
        self.assertTrue(np.all(out[..., 3] == 1.0))
        return out

    def test_all_formats_and_sizes(self):
        formats = [
            dict(fourcc=b"ATI1", channels=1, signed=False),
            dict(fourcc=b"BC4U", channels=1, signed=False),
            dict(fourcc=b"BC4S", channels=1, signed=True),
            dict(fourcc=b"ATI2", channels=2, signed=False),
            dict(fourcc=b"BC5U", channels=2, signed=False),
            dict(fourcc=b"BC5S", channels=2, signed=True),
            dict(dxgi=79, channels=1, signed=False),
            dict(dxgi=80, channels=1, signed=False),
            dict(dxgi=81, channels=1, signed=True),
            dict(dxgi=82, channels=2, signed=False),
            dict(dxgi=83, channels=2, signed=False),
            dict(dxgi=84, channels=2, signed=True),
        ]
        for seed, fmt in enumerate(formats):
            for w, h in ((4, 4), (8, 8), (5, 3), (1, 1), (13, 7)):
                with self.subTest(fmt=fmt, size=(w, h)):
                    self.check(w, h, fmt["channels"], fmt["signed"],
                               fourcc=fmt.get("fourcc"), dxgi=fmt.get("dxgi"), seed=seed)

    def test_orientation_and_known_values(self):
        # one BC4 block, top row index 0 (e0 = 1.0), bottom rows index 1 (e1 = 0)
        bits = sum(1 << (3 * i) for i in range(4, 16))
        block = bytes([255, 0]) + bits.to_bytes(6, "little")
        out = bcn.decode_dds(dds_bytes(4, 4, fourcc=b"ATI1", payload=block))
        self.assertTrue(np.all(out[0, :, 0] == 1.0))
        self.assertTrue(np.all(out[1:, :, 0] == 0.0))

    def test_signed_endpoints_and_z_clamp(self):
        # -128 and -127 both normalise to -1 -> e0 == e1 -> six-value mode
        idx = (6 | (7 << 3))  # texel0 -> p6 (= -1), texel1 -> p7 (= 1)
        block = bytes([0x80, 0x81]) + idx.to_bytes(6, "little")
        out = bcn.decode_dds(dds_bytes(4, 4, fourcc=b"BC4S", payload=block))
        self.assertAlmostEqual(float(out[0, 0, 0]), 0.0)
        self.assertAlmostEqual(float(out[0, 1, 0]), 1.0)
        # BC5S with x = y = 1 -> 1 - x^2 - y^2 < 0 -> z clamped to 0 -> 0.5
        one = bytes([0x7F, 0x7F]) + b"\x00" * 6
        out = bcn.decode_dds(dds_bytes(4, 4, fourcc=b"BC5S", payload=one + one))
        self.assertTrue(np.allclose(out[..., :3], [1.0, 1.0, 0.5]))

    def test_not_bcn_and_errors(self):
        self.assertIsNone(bcn.decode_dds(b"DDS " + b"\x00" * 100))
        self.assertIsNone(bcn.decode_dds(b"XXXX" + b"\x00" * 200))
        self.assertIsNone(bcn.decode_dds(dds_bytes(4, 4, fourcc=b"DXT1", payload=b"\x00" * 8)))
        self.assertIsNone(bcn.decode_dds(dds_bytes(4, 4, dxgi=71, payload=b"\x00" * 8)))
        self.assertIsNone(bcn.decode_dds(dds_bytes(4, 4, dxgi=84)[:140]))  # short DX10
        with self.assertRaises(ValueError):
            bcn.decode_dds(dds_bytes(8, 8, fourcc=b"BC5S", payload=b"\x00" * 40))

    @unittest.skipUnless(os.path.isdir(SAMPLES), "sample assets not present")
    def test_real_dds_are_not_bcn(self):
        for path in glob.glob(os.path.join(SAMPLES, "**", "*.dds"), recursive=True)[:5]:
            self.assertIsNone(bcn.decode_dds(path))


# ----------------------------------------------------------------------------
# texture lookup and .material
# ----------------------------------------------------------------------------

class TextureLookupTests(_TmpCase):
    def setUp(self):
        super().setUp()
        self.model = self.write("model/ship.xsi", b"")
        self.mdir = os.path.dirname(self.model)
        self.write("model/hull.tga", b"t")
        self.write("model/hull.pic", b"p")
        self.write("model/sub/deep.png", b"d")
        self.write("model/bitmaps/bm.dds", b"b")
        self.write("cache/bitmaps/ctex.dxtbz2", b"c")
        self.write("cache/x/y/ctex2.pic", b"c")
        self.write("model/UP.TGA", b"u")
        self.cache = os.path.join(self.tmp, "cache")
        self.exts = textures.extension_list(textures.DEFAULT_EXTENSIONS, "xsi")

    def test_extension_lists(self):
        self.assertEqual(textures.extension_list(".PNG  .tga", "xsi"),
                         [".png", ".tga", ".dds", ".dxtbz2"])
        self.assertEqual(textures.extension_list(".PNG  .tga", "msh"), [".png", ".tga"])
        self.assertEqual(textures.extension_list("", "msh"), [])

    def test_search_dirs(self):
        blend = os.path.join(self.tmp, "scene.blend")
        self.assertEqual(
            textures.xsi_search_dirs(self.model, self.cache, "//tex", blend),
            [self.mdir, os.path.join(self.tmp, "tex"), self.cache,
             os.path.join(self.cache, "bitmaps")])
        self.assertEqual(textures.xsi_search_dirs(self.model, None, "//", ""), [self.mdir])
        self.assertEqual(textures.xsi_search_dirs(self.model, None, "/abs", ""),
                         [self.mdir, "/abs"])
        self.assertEqual(
            textures.msh_search_dirs(self.model, self.cache, "//"),
            [self.mdir, os.path.join(self.mdir, "bitmaps"), os.path.join(self.mdir, "textures"),
             "//", self.cache, os.path.join(self.cache, "bitmaps")])

    def test_xsi_rules(self):
        dirs = textures.xsi_search_dirs(self.model, self.cache, "", "")
        find = lambda ref, rec=False: textures.find_texture_xsi(ref, dirs, rec, None, self.exts)
        # original extension first
        self.assertEqual(find("hull.tga"), os.path.join(self.mdir, "hull.tga"))
        self.assertEqual(find("hull.bmp"), os.path.join(self.mdir, "hull.pic"))
        # network paths are not probed but still resolved by stem
        self.assertEqual(find("//server/share/hull.tga"), os.path.join(self.mdir, "hull.tga"))
        # recursion
        self.assertEqual(find("deep.png"), "deep.png")
        self.assertEqual(find("deep.png", True), os.path.join(self.mdir, "sub", "deep.png"))
        self.assertEqual(find("ctex.tga"), os.path.join(self.cache, "bitmaps", "ctex.dxtbz2"))
        self.assertEqual(find("ctex2.pic"), "ctex2.pic")
        self.assertEqual(
            textures.resolve_texture_xsi("ctex2.pic", dirs, self.exts, False),
            os.path.join(self.cache, "x", "y", "ctex2.pic"))
        # original-extension case is kept for the first candidate
        self.assertEqual(find("UP.TGA"), os.path.join(self.mdir, "UP.TGA"))
        # existing reference returned unchanged; non-string -> None
        self.assertEqual(find(self.model), self.model)
        self.assertIsNone(find(None))
        memo = {}
        self.assertEqual(textures.find_texture_xsi("hull.tga", dirs, False, memo, self.exts),
                         os.path.join(self.mdir, "hull.tga"))
        self.assertEqual(len(memo), 1)
        # extensions passed in the cache slot
        self.assertEqual(textures.find_texture_xsi("hull.x", dirs, False, [".tga"]),
                         os.path.join(self.mdir, "hull.tga"))

    def test_msh_rules(self):
        dirs = textures.msh_search_dirs(self.model, self.cache, "")
        exts = textures.extension_list(textures.DEFAULT_EXTENSIONS, "msh")
        find = lambda ref, rec=False, e=exts: textures.find_texture_msh(ref, dirs, e, rec)
        # list order wins over the original extension
        self.assertEqual(find("hull.tga"), os.path.join(self.mdir, "hull.pic"))
        self.assertEqual(find("bm.tga"), os.path.join(self.mdir, "bitmaps", "bm.dds"))
        self.assertEqual(find("hull.tga", e=[".png"]), "hull.tga")
        self.assertEqual(find("deep.tga", True), os.path.join(self.mdir, "sub", "deep.png"))
        self.assertEqual(textures.resolve_texture_msh("deep.tga", dirs, exts, True),
                         os.path.join(self.mdir, "sub", "deep.png"))
        self.assertEqual(textures.resolve_texture_msh("gone.tga", dirs, exts, False), "gone.tga")

    def test_material_file(self):
        mat = self.write("model/textures/ship.material", (
            "diffuse = before.dds\n"
            "[solid]\n"
            "diffuse = 0.8 0.8 0.8 1\n"
            "\n[TEXTURE]\n"
            "  Diffuse   =   hull.dds   ; kept comment \n"
            "teamColor = hull_c.dds\n"
            "normal=hull_n.dds\n"
            "normal = hull_n2.dds\n"
            "bogus = x\n"
            "specular =\n"
            "[other]\n"
            "emissive = late.dds\n").encode())
        self.assertEqual(textures.parse_material_file(mat), {
            "diffuse": "hull.dds   ; kept comment",
            "specular": "",
            "normal": "hull_n2.dds",
            "emissive": "",
            "teamcolor": "hull_c.dds",
        })
        self.assertEqual(list(textures.parse_material_file(mat)), list(textures.MATERIAL_KEYS))
        spaced = self.write("spaced.material", b"[ texture ]\ndiffuse = a.dds\n")
        self.assertEqual(textures.parse_material_file(spaced)["diffuse"], "")
        dirs = textures.msh_search_dirs(self.model, None, "")
        self.assertEqual(textures.find_material_file(self.model, "ship.material", dirs, False),
                         mat)
        self.assertIsNone(textures.find_material_file(self.model, "none.material", dirs, True))

    @unittest.skipUnless(os.path.isdir(SAMPLES), "sample assets not present")
    def test_real_material_files(self):
        path = os.path.join(SAMPLES, "G66-Redux", "Images", "ivdest00_ivtank00.material")
        if not os.path.exists(path):
            self.skipTest("material sample missing")
        self.assertEqual(textures.parse_material_file(path), {
            "diffuse": "ivtank00.dds",
            "specular": "ivtank00_s.dds",
            "normal": "ivtank00_n.dds",
            "emissive": "ivtank00_e.dds",
            "teamcolor": "ivtank00_c.dds",
        })
        flames = os.path.join(SAMPLES, "G66-Redux", "Images", "ivdest00_flames.material")
        if os.path.exists(flames):
            self.assertEqual(set(textures.parse_material_file(flames).values()), {""})


if __name__ == "__main__":
    unittest.main()
