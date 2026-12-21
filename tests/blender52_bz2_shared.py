# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Headless-Blender smoke test for the shared BZ2 helpers.

Run with a Python that has ``bpy`` (Blender 4.5 / 5.2 module or
``blender -b --python``): ``python tests/blender52_bz2_shared.py``.
Covers the Extract PAK operator, PIC -> Blender image (with and without PNG
conversion), the BC4/BC5 repair of empty DDS images and the texture load
chains.
"""

import importlib.util
import os
import shutil
import struct
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.dirname(_HERE))

import bpy  # noqa: E402

import _bootstrap  # noqa: E402,F401  (bpy-free package shell)
from bz98tools.bz2 import bcn, pak_ui, pic, textures  # noqa: E402


def _load_test_module():
    spec = importlib.util.spec_from_file_location(
        "test_bz2_shared", os.path.join(_HERE, "test_bz2_shared.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("ok -", message)


def main():
    t = _load_test_module()
    tmp = tempfile.mkdtemp(prefix="bz2shared_blender_")
    try:
        pak_ui.register()
        check(hasattr(bpy.ops.import_scene, "bztk_bz2_pak_extract"), "operator registered")

        pak_path = os.path.join(tmp, "data.pak")
        with open(pak_path, "wb") as handle:
            handle.write(t.build_pak(t.DIRS, t.FILES))
        result = bpy.ops.import_scene.bztk_bz2_pak_extract(filepath=pak_path)
        check(result == {'FINISHED'}, "extract finished")
        check(os.path.isfile(os.path.join(tmp, "data", "Mixed", "Case", "Model.msh")),
              "default output dir <pak folder>/<pak stem>")
        bad = os.path.join(tmp, "bad.pak")
        with open(bad, "wb") as handle:
            handle.write(b"nope")
        try:
            bpy.ops.import_scene.bztk_bz2_pak_extract(filepath=bad)
            check(False, "bad PAK must fail")
        except RuntimeError as exc:
            check("Invalid Battlezone II PAK header" in str(exc), "bad PAK error message")

        # PIC: 2x2 RGBA raw
        rows = [[(255, 0, 0, 128), (0, 255, 0, 255)], [(0, 0, 255, 0), (10, 20, 30, 40)]]
        data = t.pic_header(2, 2) + t.packet(False, 0, 0xF0)
        for row in rows:
            for px in row:
                data += bytes(px)
        pic_path = os.path.join(tmp, "tex.pic")
        with open(pic_path, "wb") as handle:
            handle.write(data)
        img = pic.load_pic_image(pic_path, False)
        check(img.name == "tex.pic" and tuple(img.size) == (2, 2), "PIC image name/size")
        check(img.alpha_mode == 'CHANNEL_PACKED', "PIC alpha mode")
        check(img["softimage_pic_format"] == "Softimage PIC", "PIC custom props")
        px = list(img.pixels)
        check(abs(px[0] - 0.0) < 1e-6 and abs(px[2] - 1.0) < 1e-6, "bottom row first")
        check(pic.load_pic_image(pic_path, False) == img, "session reuse")
        check(pic.load_pic_image(pic_path, True) == img, "session image wins over conversion")
        pic2 = os.path.join(tmp, "tex2.pic")
        shutil.copyfile(pic_path, pic2)
        img2 = pic.load_pic_image(pic2, True)
        png = os.path.join(tmp, "tex2.png")
        check(os.path.isfile(png) and img2["softimage_pic_png"] == png, "PNG written + tagged")
        check(pic.load_pic_image(pic2, True) == img2, "newer PNG reused")

        # BC5 repair
        block = bytes([0x7F, 0x81]) + b"\x00" * 6
        dds = os.path.join(tmp, "normal.dds")
        with open(dds, "wb") as handle:
            handle.write(t.dds_bytes(8, 4, fourcc=b"BC5S", payload=block * 4))
        loaded = bpy.data.images.load(dds)
        name = loaded.name
        if tuple(loaded.size) == (0, 0):
            fixed = bcn.repair_image(loaded, dds)
            check(fixed is not None and fixed.name == name, "BC5 repair same name")
            check(tuple(fixed.size) == (8, 4) and fixed.packed_file is not None, "BC5 packed size")
            check(fixed["bcn_source"] == dds, "bcn_source property")
        else:
            print("note - this Blender decodes BC5 itself; repair not exercised")

        # load chains
        model = os.path.join(tmp, "m.msh")
        img3 = textures.load_texture_msh(
            "tex.tga", textures.msh_search_dirs(model, None, ""),
            textures.extension_list(textures.DEFAULT_EXTENSIONS, "msh"), False)
        check(img3 is not None and img3.get("softimage_pic_source") == pic_path, "MSH chain -> PIC")
        memo = {}
        img4 = textures.load_texture_xsi(
            "missing.tga", textures.xsi_search_dirs(model, None, "", ""),
            textures.extension_list(textures.DEFAULT_EXTENSIONS, "xsi"), False, memo=memo)
        check(img4 is not None and "missing.tga" in memo, "XSI chain placeholder + memo")

        pak_ui.unregister()
        check(not hasattr(bpy.types, "BZTK_OT_bz2_pak_extract"), "unregistered")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("blender52_bz2_shared: all checks passed")


if __name__ == "__main__":
    main()
