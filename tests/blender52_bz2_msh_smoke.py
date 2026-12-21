# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Headless-Blender smoke test for the Battlezone II ``.msh`` importer.

Run with a Python that has ``bpy`` (Blender 4.5 / 5.2):

    python tests/blender52_bz2_msh_smoke.py [--samples DIR] [--quick]

Covers: operator registration and its property surface, the operator path
(single file and multi-selection), every sample ``.msh`` in LOCAL and GLOBAL
modes with and without Skinned as Armature / animations / Rotate Root Frames,
an independent NumPy skinning reference for every skinned sample, the material
node graph built from a ``.material`` file (including a BC5 normal map, PIC and
DXTBZ2 textures) and the PAK import flow with a synthetic archive.
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import shutil
import struct
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, REPO_ROOT)
import _bootstrap  # noqa: E402,F401  (package shell: do not run the full addon core)

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from bz98tools.bz2 import msh_format as mf  # noqa: E402
from bz98tools.bz2 import msh_import, msh_ui  # noqa: E402

DEFAULT_SAMPLES = os.environ.get("BZ2_MSH_SAMPLES", os.environ.get("BZ2_SAMPLES_DIR", ""))
FAILURES = []


def check(condition, message):
    if not condition:
        FAILURES.append(message)
        print("FAIL:", message)


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def sample_files(root):
    out = []
    for path in glob.glob(os.path.join(root, "**", "*"), recursive=True):
        if path.lower().endswith(".msh") and os.path.isfile(path) and os.sep + ".git" not in path:
            out.append(path)
    return sorted(out)


# ---------------------------------------------------------------------------
# Registration / operator surface
# ---------------------------------------------------------------------------

EXPECTED_PROPS = {
    "import_collection": ("Create Collection", "Import into collection", False),
    "import_mode": ("Import Mode", "Each import mode has a compromise.", "LOCAL"),
    "data_from_faces": ("Data from faces", "Import mesh data from loop indices instead of raw block data", False),
    "import_mesh_normals": ("Normals", "Import mesh normals", True),
    "import_mesh_vertcolor": ("Vertex Colors", "Import mesh vertex colors", True),
    "import_mesh_materials": ("Materials", "Import mesh face materials", True),
    "import_mesh_uvmap": ("UV Maps", "Import mesh texture coordinates", True),
    "find_textures": ("Recursive Image Search",
                      "Search subdirectories for any associated images (Slow for big directories)", False),
    "find_textures_ext": ("Formats", "Additional file extensions to check for",
                          ".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2"),
    "auto_convert_dxtbz2": ("Auto-convert .dxtbz2",
                            "Automatically strip headers from .dxtbz2 files to create .dds files", True),
    "convert_pic_textures": ("Convert PIC to PNG",
                             "Decode Softimage PIC textures and save PNG copies next to the source images", True),
    "place_at_cursor": ("Place at Cursor",
                        "Imported objects are placed at cursor if enabled, otherwise at center", False),
    "rotate_for_yz": ("Rotate Root Frames", "Rotate root frames so they match blender's world orientation", True),
    "import_skinned_armature": ("Skinned as Armature",
                                "Import skinned models (characters, walkers) as an Armature with a weighted "
                                "mesh instead of rigid node objects", True),
    "import_animations": ("Import Animations", "Import object transform animations from MSH (if present)", False),
    "pak_cache_dir": ("PAK Cache", "Optional directory used to cache extracted PAK contents", ""),
}


def test_registration():
    cls = msh_ui.BZTK_OT_bz2_msh_import
    check(cls.bl_idname == "import_scene.bztk_bz2_msh", "bl_idname")
    check(cls.bl_label == "Import MSH", "bl_label")
    check(cls.bl_options == {'UNDO', 'PRESET'}, "bl_options")
    check(hasattr(bpy.ops.import_scene, "bztk_bz2_msh"), "operator registered")
    props = bpy.ops.import_scene.bztk_bz2_msh.get_rna_type().properties
    for ident, (name, desc, default) in EXPECTED_PROPS.items():
        prop = props.get(ident)
        check(prop is not None, f"property {ident} exists")
        if prop is None:
            continue
        check(prop.name == name, f"{ident} label {prop.name!r}")
        check(prop.description == desc, f"{ident} description {prop.description!r}")
        check(prop.default == default, f"{ident} default {prop.default!r}")
    mode_items = [(i.identifier, i.name, i.description) for i in props["import_mode"].enum_items]
    check(mode_items == [("GLOBAL", "Global Mesh", "Import the global mesh"),
                         ("LOCAL", "Local Meshes", "Import local meshes (with object hierarchy)")],
          f"import_mode items {mode_items}")
    check(props["pak_msh_path"].name == "Archive Asset", "pak_msh_path label")
    check(props["pak_msh_path"].description == "MSH asset inside the selected PAK archive",
          "pak_msh_path description")
    check(props["filter_glob"].default == "*.msh;*.pak", "filter_glob")
    check(props["files"].name == "File Path", "files name")


# ---------------------------------------------------------------------------
# Corpus imports
# ---------------------------------------------------------------------------

MODES = [
    ("LOCAL+anim", dict(import_mode="LOCAL", import_animations=True)),
    ("LOCAL", dict(import_mode="LOCAL")),
    ("LOCAL+anim rigid-skin", dict(import_mode="LOCAL", import_animations=True,
                                   import_skinned_armature=False)),
    ("LOCAL rotate-off", dict(import_mode="LOCAL", import_animations=True, rotate_for_yz=False)),
    ("GLOBAL+anim", dict(import_mode="GLOBAL", import_animations=True)),
    ("GLOBAL faces", dict(import_mode="GLOBAL", data_from_faces=True)),
]
QUICK_MODES = MODES[:1] + MODES[4:5]


def _iter_fcurves(action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves


def verify_import(path, label, opts, msh):
    objs = list(bpy.context.scene.collection.all_objects)
    check(len(objs) > 0, f"{label}: {path} created objects")
    for obj in objs:
        if obj.type == 'MESH':
            co = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
            obj.data.vertices.foreach_get("co", co)
            check(np.isfinite(co).all(), f"{label}: {path} {obj.name} finite vertices")
            for poly in obj.data.polygons:
                if len(set(poly.vertices)) != 3:
                    check(False, f"{label}: {path} {obj.name} degenerate polygon")
                    break
    if opts.get("import_mode") == "GLOBAL":
        check(len(objs) == 1, f"{label}: {path} GLOBAL creates one object ({len(objs)})")
    else:
        expected = 0
        for block in msh.blocks:
            if msh_import.qualifies_for_armature(block, msh_import._options(opts)):
                expected += 2
                arm = [o for o in objs if o.type == 'ARMATURE' and o.data.name.startswith(block.name or "Armature")]
                check(bool(arm), f"{label}: {path} armature for {block.name}")
                if arm:
                    check(len(arm[0].data.bones) == len(block.nodes()),
                          f"{label}: {path} bone count {len(arm[0].data.bones)} vs {len(block.nodes())}")
            else:
                expected += len(block.nodes())
        check(len(objs) == expected, f"{label}: {path} object count {len(objs)} vs {expected}")
    if opts.get("import_animations"):
        for action in bpy.data.actions:
            check(action.use_fake_user, f"{label}: {path} action {action.name} fake user")
            for fc in _iter_fcurves(action):
                if any(kp.interpolation != 'LINEAR' for kp in fc.keyframe_points):
                    check(False, f"{label}: {path} {action.name} non-LINEAR keys")
                    break
        names = {a.name for a in bpy.data.actions}
        for block in msh.blocks:
            for clip in block.clips:
                if opts.get("import_mode") == "GLOBAL" or not msh_import.qualifies_for_armature(
                        block, msh_import._options(opts)):
                    check(f"{block.name}|{clip.name}" in names, f"{label}: {path} action {block.name}|{clip.name}")


def test_corpus(files, modes):
    totals = {}
    for label, opts in modes:
        failures = 0
        for path in files:
            reset()
            try:
                msh = mf.read_msh(path)
                msh_import.load(None, bpy.context, filepath=path, **opts)
                verify_import(path, label, opts, msh)
            except Exception:
                failures += 1
                traceback.print_exc()
                check(False, f"{label}: {path} raised")
        totals[label] = failures
        print(f"[corpus] {label}: {len(files)} files, {failures} exceptions", flush=True)
    return totals


# ---------------------------------------------------------------------------
# Rotate Root Frames / winding / transforms on one rigid sample
# ---------------------------------------------------------------------------


def test_rotation_and_winding(path):
    msh = mf.read_msh(path)
    node = next(n for n in msh.blocks[0].nodes() if n.vertices and n.indices)
    results = {}
    for rotate in (True, False):
        reset()
        msh_import.load(None, bpy.context, filepath=path, rotate_for_yz=rotate, import_mesh_materials=False)
        obj = bpy.data.objects[node.name]
        mesh = obj.data
        results[rotate] = ([tuple(v.co) for v in mesh.vertices], [tuple(p.vertices) for p in mesh.polygons],
                           obj.matrix_basis.copy())
        check(obj.matrix_parent_inverse == obj.matrix_parent_inverse.Identity(4), "parent inverse identity")
        check(mesh.uv_layers.keys() == ["UVMap"], f"uv layer names {mesh.uv_layers.keys()}")
        check(len(mesh.color_attributes) == 0, "no colour attributes")
        check(all(p.use_smooth for p in mesh.polygons), "smooth faces with normals")
    on, off = results[True], results[False]
    for a, b in zip(on[0], off[0]):
        if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[2]) > 1e-6 or abs(a[2] - b[1]) > 1e-6:
            check(False, "rotate on swaps Y/Z of positions")
            break
    for p_on, p_off in zip(on[1], off[1]):
        if (p_on[0], p_on[2], p_on[1]) != p_off:
            check(False, f"winding (0,2,1) vs (0,1,2): {p_on} {p_off}")
            break
    t = msh_import.file_matrix(node.matrix)
    p = msh_import._P4
    check(np.allclose(np.array(on[2]), np.array(p @ t @ p), atol=1e-5), "matrix_basis = P T P")
    check(np.allclose(np.array(off[2]), np.array(t), atol=1e-5), "matrix_basis = T")

    reset()
    msh_import.load(None, bpy.context, filepath=path, import_mesh_normals=False, import_mesh_uvmap=False,
                    import_mesh_materials=False)
    mesh = bpy.data.objects[node.name].data
    check(not any(p.use_smooth for p in mesh.polygons), "flat without normals")
    check(len(mesh.uv_layers) == 0, "no UVs when disabled")
    check(len(mesh.materials) == 0, "no materials when disabled")

    reset()
    bpy.context.scene.cursor.location = (1.0, 2.0, 3.0)
    msh_import.load(None, bpy.context, filepath=path, place_at_cursor=True, import_collection=True)
    coll = bpy.data.collections.get(os.path.basename(path))
    check(coll is not None, "collection named after file with extension")
    root = bpy.data.objects[msh.blocks[0].root.name]
    expected = (p @ msh_import.file_matrix(msh.blocks[0].root.matrix) @ p).to_translation()
    check((root.location - expected - bpy.context.scene.cursor.location).length < 1e-5, "place at cursor")
    check(coll is not None and root.name in coll.objects, "objects linked into collection")


# ---------------------------------------------------------------------------
# Skinning reference (spec 17)
# ---------------------------------------------------------------------------


def _t(rows):
    return np.array(rows, dtype=float).T


def _qmat(q):
    w, x, y, z = np.array(q) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _slerp(a, b, t):
    a = np.array(a) / np.linalg.norm(a)
    b = np.array(b) / np.linalg.norm(b)
    d = a.dot(b)
    if d < 0:
        b, d = -b, -d
    if d > 0.9995:
        r = a + (b - a) * t
        return r / np.linalg.norm(r)
    th = math.acos(d)
    return (math.sin((1 - t) * th) * a + math.sin(t * th) * b) / math.sin(th)


def _sample(keys, f, interp):
    if f <= keys[0][0]:
        return keys[0][1]
    for (f0, v0), (f1, v1) in zip(keys, keys[1:]):
        if f0 <= f <= f1:
            return interp(v0, v1, 0.0 if f0 == f1 else (f - f0) / (f1 - f0))
    return keys[-1][1]


def skin_reference(block, clip, frame):
    nodes = block.nodes()
    parent = {n.state_index: n.parent.state_index for n in nodes if n.parent is not None}
    binds = {}
    for n in nodes:
        i = n.state_index
        if i < len(block.state_matrices):
            binds[i] = np.linalg.inv(_t(block.state_matrices[i]))
        else:
            binds[i] = binds[parent[i]] @ _t(n.matrix) if i in parent else _t(n.matrix)
    local = {i: (b if i not in parent else np.linalg.inv(binds[parent[i]]) @ b) for i, b in binds.items()}
    for track in clip.tracks:
        if track.index not in local:
            continue
        m = local[track.index].copy()
        pk = [(k.frame, np.array(k.vect)) for k in track.keys if k.type in (1, 3)]
        rk = [(k.frame, np.array([k.quat[0], -k.quat[1], -k.quat[2], -k.quat[3]]))
              for k in track.keys if k.type in (2, 3)]
        if pk:
            m[:3, 3] = _sample(pk, frame, lambda a, b, t: a + (b - a) * t)
        if rk:
            m[:3, :3] = _qmat(_sample(rk, frame, _slerp))
        local[track.index] = m
    world = {}
    for n in nodes:
        i = n.state_index
        world[i] = world[parent[i]] @ local[i] if i in parent else local[i]
    out = []
    for v, entries in zip(block.positions, block.vert_to_state):
        acc = np.zeros(3)
        total = 0.0
        for w, i in entries:
            if i in world and w > 0:
                acc += w * (world[i] @ np.linalg.inv(binds[i]) @ np.array([*v, 1.0]))[:3]
                total += w
        out.append(acc / total if total else np.array(v))
    return np.array(out)[:, [0, 2, 1]]


def test_skinning(files):
    worst = 0.0
    checked = 0
    for path in files:
        msh = mf.read_msh(path)
        block = msh.blocks[0]
        if not (block.skinned and block.clips and msh_import.qualifies_for_armature(
                block, msh_import._options({}))):
            continue
        reset()
        msh_import.load(None, bpy.context, filepath=path, import_animations=True)
        arm = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
        skin = bpy.data.objects[f"{block.name}_skin"]
        check(skin.parent is arm and skin.parent_type == 'OBJECT', "skin parent")
        mods = [(m.name, m.type, m.object) for m in skin.modifiers]
        check(mods == [("Armature", 'ARMATURE', arm)], f"skin modifiers {mods}")
        check(arm.animation_data.action.name == f"{arm.name}|{block.clips[0].name}", "first clip assigned")
        check(arm.animation_data.action_slot.name_display == arm.name, "armature slot name")
        for clip in block.clips:
            action = bpy.data.actions[f"{arm.name}|{clip.name}"]
            arm.animation_data.action = action
            arm.animation_data.action_slot = next(s for s in action.slots if s.name_display == arm.name)
            frames = sorted({k.frame for t in clip.tracks for k in t.keys})
            for f in frames[:4] + frames[-1:]:
                bpy.context.scene.frame_set(int(math.floor(f)), subframe=f - math.floor(f))
                depsgraph = bpy.context.evaluated_depsgraph_get()
                ev = skin.evaluated_get(depsgraph)
                mesh = ev.to_mesh()
                co = np.array([(ev.matrix_world @ v.co)[:] for v in mesh.vertices])
                ev.to_mesh_clear()
                err = float(np.abs(co - skin_reference(block, clip, f)).max())
                worst = max(worst, err)
                check(err < 1e-3, f"skinning {path} {clip.name}@{f}: {err}")
        checked += 1
    print(f"[skinning] {checked} skinned assets, worst error {worst:.3g}", flush=True)
    check(checked > 0, "at least one skinned sample checked")


def test_rigid_animation(path):
    msh = mf.read_msh(path)
    block = msh.blocks[0]
    reset()
    msh_import.load(None, bpy.context, filepath=path, import_animations=True)
    first = f"{block.name}|{block.clips[0].name}"
    animated = [o for o in bpy.data.objects if o.animation_data and o.animation_data.action]
    check(bool(animated), "rigid objects animated")
    for obj in animated:
        check(obj.animation_data.action.name == first, f"{obj.name} has first clip")
        check(obj.animation_data.action_slot.name_display == obj.name, f"{obj.name} slot name")
        check(obj.rotation_mode == 'QUATERNION', f"{obj.name} quaternion mode")
    for clip in block.clips:
        action = bpy.data.actions[f"{block.name}|{clip.name}"]
        slots = {s.name_display for s in action.slots}
        for obj in animated:
            check(obj.name in slots, f"{action.name} has slot for {obj.name}")


# ---------------------------------------------------------------------------
# Materials and textures
# ---------------------------------------------------------------------------


def _bc5_dds(path, width=8, height=8):
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<7I", header, 4, 124, 0x1007, height, width, 0, 0, 1)
    struct.pack_into("<II4s", header, 76, 32, 0x4, b"ATI2")
    struct.pack_into("<I", header, 108, 0x1000)
    block = bytes([200, 50]) + bytes(6) + bytes([60, 180]) + bytes(6)
    with open(path, "wb") as handle:
        handle.write(bytes(header) + block * ((width // 4) * (height // 4)))


def test_materials(samples_root):
    g66 = os.path.join(samples_root, "G66-Redux")
    src_msh = os.path.join(g66, "Bindata", "ivdest00.msh")
    if not os.path.exists(src_msh):
        print("[materials] skipped: G66-Redux sample missing")
        return
    stage = tempfile.mkdtemp(prefix="bz2msh_mat_")
    try:
        tex = os.path.join(stage, "textures")
        os.makedirs(tex)
        shutil.copy(src_msh, stage)
        for name in os.listdir(os.path.join(g66, "Images")):
            if name.endswith(".material"):
                shutil.copy(os.path.join(g66, "Images", name), stage)
        bc1 = os.path.join(g66, "Images", "DVhuntBD01.dds")
        bc3 = os.path.join(g66, "Images", "heat.dds")
        shutil.copy(bc1, os.path.join(tex, "ivtank00.dds"))
        shutil.copy(bc3, os.path.join(tex, "ivtank00_s.dds"))
        shutil.copy(bc1, os.path.join(tex, "ivtank00_e.dds"))
        shutil.copy(bc1, os.path.join(tex, "ivtank00_c.dds"))
        _bc5_dds(os.path.join(tex, "ivtank00_n.dds"))

        reset()
        msh_import.load(None, bpy.context, filepath=os.path.join(stage, "ivdest00.msh"))
        mat = bpy.data.materials.get("ivdest00_ivtank00.material")
        check(mat is not None, "named .material material")
        if mat is not None:
            nodes = mat.node_tree.nodes
            images = {n.label.split(":")[0]: n for n in nodes if n.type == 'TEX_IMAGE'}
            check(set(images) == {"diffuse", "specular", "normal", "emissive", "teamcolor"},
                  f"image nodes {sorted(images)}")
            check(images["diffuse"].label == "diffuse: ivtank00.dds", f"label {images['diffuse'].label}")
            locs = {k: tuple(n.location) for k, n in images.items()}
            check(locs == {"diffuse": (-600, 300), "specular": (-600, 0), "emissive": (-600, -300),
                           "normal": (-600, -600), "teamcolor": (-600, 600)}, f"locations {locs}")
            links = {(l.from_node.label or l.from_node.type, l.from_socket.name, l.to_node.type, l.to_socket.name)
                     for l in mat.node_tree.links}
            for expected in [("diffuse: ivtank00.dds", "Color", "BSDF_PRINCIPLED", "Base Color"),
                             ("normal: ivtank00_n.dds", "Color", "NORMAL_MAP", "Color"),
                             ("NORMAL_MAP", "Normal", "BSDF_PRINCIPLED", "Normal"),
                             ("specular: ivtank00_s.dds", "Color", "BSDF_PRINCIPLED", "Specular Tint"),
                             ("specular: ivtank00_s.dds", "Alpha", "INVERT", "Color"),
                             ("INVERT", "Color", "BSDF_PRINCIPLED", "Roughness"),
                             ("emissive: ivtank00_e.dds", "Color", "BSDF_PRINCIPLED", "Emission Color")]:
                check(expected in links, f"link {expected}")
            check(not images["teamcolor"].outputs["Color"].is_linked, "teamcolor unlinked")
            normal_img = images["normal"].image
            check(normal_img.colorspace_settings.name == 'Non-Color', "normal Non-Color")
            check(tuple(normal_img.size) == (8, 8), f"BC5 image size {tuple(normal_img.size)}")
            if "bcn_source" in normal_img:
                check(normal_img.packed_file is not None, "BC5 repair packs the image")
            print(f"[materials] BC5 normal map: size={tuple(normal_img.size)} "
                  f"bcn_source={'bcn_source' in normal_img}", flush=True)
            bsdf = next(n for n in nodes if n.type == 'BSDF_PRINCIPLED')
            check(abs(bsdf.inputs["Roughness"].default_value - 0.5) < 1e-6, "roughness 0.5")
            check(getattr(mat, "blend_method", 'HASHED') == 'HASHED', "blend hashed")

        # PIC and DXTBZ2 conversion
        for msh_name, tex_files in (("fvltank_skel.msh", ["Images/fvltank00.pic"]),
                                    ("GorbTank00.msh", ["DXTBZ2/spr_hvtankA.dxtbz2"])):
            src = os.path.join(g66, "Bindata", msh_name)
            if not os.path.exists(src):
                continue
            shutil.copy(src, stage)
            for rel in tex_files:
                shutil.copy(os.path.join(g66, rel), stage)
        reset()
        msh_import.load(None, bpy.context, filepath=os.path.join(stage, "fvltank_skel.msh"))
        pic_images = [im for im in bpy.data.images if im.get("softimage_pic_source")]
        check(bool(pic_images), "PIC texture loaded")
        check(os.path.exists(os.path.join(stage, "fvltank00.png")), "PIC converted to PNG")
        for im in pic_images:
            check(im.get("softimage_pic_format") == "Softimage PIC", "pic format prop")
        reset()
        msh_import.load(None, bpy.context, filepath=os.path.join(stage, "GorbTank00.msh"))
        check(os.path.exists(os.path.join(stage, "spr_hvtankA.dds")), "DXTBZ2 converted to DDS")
        dds_imgs = [im for im in bpy.data.images if im.filepath.lower().endswith("spr_hvtanka.dds")]
        check(bool(dds_imgs) and tuple(dds_imgs[0].size) != (0, 0), "converted DDS loads")

        # Solid / Default keys
        reset()
        msh_import.load(None, bpy.context, filepath=os.path.join(stage, "ivdest00.msh"),
                        import_mesh_materials=False)
        check(len(bpy.data.materials) == 0, "no materials when disabled")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def test_material_keys():
    MR = mf.MaterialRecord
    TR = mf.TextureRecord
    check(msh_import._material_key(None, None) == "Default", "Default key")
    check(msh_import._material_key(None, TR("a.tga")) == "Default_a.tga", "Default_tex key")
    check(msh_import._material_key(MR("", (1.0, 0.5, 0.0, 1.0)), None) == "Solid_ff8000", "Solid key")
    check(msh_import._material_key(MR("", (0.2, 2.0, -1.0, 1.0)), TR("t")) == "Solid_33ff00_t", "Solid clamp")
    check(msh_import._material_key(MR("x.material"), TR("t")) == "x.material", "named key")


# ---------------------------------------------------------------------------
# Operator path: single, multi-select, PAK
# ---------------------------------------------------------------------------


def _build_pak(path, entries):
    """entries: list of (directory or "", name, bytes). Directory indices are 1-based."""
    dirs = []
    for d, _n, _b in entries:
        if d and d not in dirs:
            dirs.append(d)
    data = bytearray(24)
    blobs = []
    for d, n, b in entries:
        blobs.append((len(data), b))
        data += b
    dir_off = len(data)
    for d in dirs:
        data += bytes([len(d)]) + d.encode("ascii")
    file_off = len(data)
    for (d, n, b), (off, _) in zip(entries, blobs):
        data += struct.pack("<I", dirs.index(d) + 1 if d else 0) + bytes([len(n)]) + n.encode("ascii")
        data += struct.pack("<II", off, len(b))
    struct.pack_into("<4s5I", data, 0, b"DOCP", 1, len(dirs), dir_off, len(entries), file_off)
    with open(path, "wb") as handle:
        handle.write(bytes(data))


def test_operator_paths(files):
    rigid = [p for p in files if os.path.basename(p).lower() in ("bbtech.msh", "b_recy.msh", "bvrecy00.msh")]
    rigid = rigid or files[:2]
    reset()
    result = bpy.ops.import_scene.bztk_bz2_msh(filepath=rigid[0])
    check(result == {'FINISHED'}, f"operator single import {result}")
    check(len(bpy.data.objects) > 0, "operator created objects")

    stage = tempfile.mkdtemp(prefix="bz2msh_op_")
    try:
        names = []
        for p in files[:3]:
            shutil.copy(p, stage)
            names.append(os.path.basename(p))
        reset()
        result = bpy.ops.import_scene.bztk_bz2_msh(
            filepath=os.path.join(stage, names[0]), directory=stage,
            files=[{"name": n} for n in names])
        check(result == {'FINISHED'}, "operator multi import")
        colls = sorted(c.name for c in bpy.data.collections)
        check(colls == sorted(names), f"multi-select collections {colls}")

        pak_path = os.path.join(stage, "test.pak")
        with open(rigid[0], "rb") as handle:
            body = handle.read()
        _build_pak(pak_path, [("", "readme.txt", b"hello"), ("models\\sub", "unit.msh", body),
                              ("models", "other.msh", body)])
        from bz98tools.bz2 import pak as pakmod
        listed = pakmod.PakArchive(pak_path).list_paths(".msh")
        check(listed == ["models\\sub\\unit.msh", "models\\other.msh"], f"pak list {listed}")
        cache = os.path.join(stage, "cache")
        reset()
        try:
            result = bpy.ops.import_scene.bztk_bz2_msh(
                filepath=pak_path, pak_msh_path="models\\sub\\unit.msh", pak_cache_dir=cache)
        except Exception:
            traceback.print_exc()
            result = None
        check(result == {'FINISHED'}, f"PAK operator import {result}")
        extracted = os.path.join(cache, "models", "sub", "unit.msh")
        check(os.path.exists(extracted), "PAK asset extracted to cache")
        check(len(bpy.data.objects) > 0, "PAK import created objects")

        # PAK without asset selection -> error report, CANCELLED.
        _build_pak(pak_path + "2.pak", [("", "readme.txt", b"x")])
        reset()
        try:
            result = bpy.ops.import_scene.bztk_bz2_msh(filepath=pak_path + "2.pak")
        except RuntimeError as exc:
            result = {'CANCELLED'} if "Select an MSH asset inside the PAK archive" in str(exc) else exc
        check(result == {'CANCELLED'}, f"PAK without asset cancels: {result}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", default=DEFAULT_SAMPLES)
    parser.add_argument("--quick", action="store_true", help="two import modes only")
    args = parser.parse_args(argv)

    print(f"Blender {bpy.app.version_string}")
    msh_ui.register()
    try:
        test_registration()
        test_material_keys()
        files = sample_files(args.samples)
        if not files:
            print("No MSH samples found; corpus tests skipped")
        else:
            test_corpus(files, QUICK_MODES if args.quick else MODES)
            rigid = [p for p in files if os.path.basename(p) == "bbtech.msh"]
            test_rotation_and_winding(rigid[0] if rigid else files[0])
            anim = [p for p in files if os.path.basename(p) == "bvcons_idle.msh"]
            if anim:
                test_rigid_animation(anim[0])
            test_skinning(files)
            test_materials(args.samples)
            test_operator_paths(files)
    finally:
        msh_ui.unregister()
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILURES")
        for f in FAILURES[:50]:
            print("  ", f)
        return 1
    print("\nALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]))
