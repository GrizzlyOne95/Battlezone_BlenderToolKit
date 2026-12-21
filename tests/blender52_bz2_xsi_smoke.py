# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Headless Blender smoke test for the Battlezone II XSI importer/exporter.

Run with a Python that has bpy (Blender 4.5 / 5.2)::

    python tests/blender52_bz2_xsi_smoke.py            # synthetic scenarios + corpus
    python tests/blender52_bz2_xsi_smoke.py --no-corpus
    BZ2_XSI_SAMPLES=/path/to/xsi/files python tests/blender52_bz2_xsi_smoke.py

Synthetic scenarios check the documented import/export behaviour (root
orientation, chrome materials, bone ancestry across plain frames, export key
frames, rest sampling, selection mode, texture names, skinned rest export).
The corpus pass imports every sample XSI with default options and with every
option on, exports the scene, re-parses the export, and compares skinned
meshes against an independent NumPy skinning reference. Image files the
importer writes into the sample tree (PNG copies of PIC files, DDS copies of
DXTBZ2 files) are removed again afterwards.
"""

from __future__ import annotations

import contextlib
import io
import math
import os
from pathlib import Path
import sys
import tempfile
import traceback

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import bpy
import numpy as np

from bz98tools.bz2 import pak_ui, xsi_format, xsi_ui

DEFAULT_SAMPLES = os.environ.get("BZ2_SAMPLES_DIR", "")
FAILURES = []
COUNTS = {"skin_checks": 0, "skin_max_rel_error": 0.0, "object_anim_checks": 0}


def check(condition, message):
    if not condition:
        FAILURES.append(message)
        print("FAIL:", message)
    return condition


def close(a, b, tol=1e-5):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# Scene helpers
# ---------------------------------------------------------------------------

def register():
    for module in (pak_ui, xsi_ui):
        try:
            module.register()
        except ValueError:
            pass  # already registered


def clear_scene():
    if bpy.context.object is not None and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.materials,
                       bpy.data.actions, bpy.data.armatures, bpy.data.images,
                       bpy.data.lights, bpy.data.cameras):
        bpy.data.batch_remove(list(collection))
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 250
    scene.frame_set(1)


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def import_xsi(path, **options):
    return quiet(bpy.ops.import_scene.bztk_bz2_xsi, filepath=str(path), **options)


def export_xsi(path, **options):
    return quiet(bpy.ops.export_scene.bztk_bz2_xsi, filepath=str(path), **options)


def link(obj):
    bpy.context.view_layer.active_layer_collection.collection.objects.link(obj)
    return obj


def key_location(obj, frame, value):
    obj.location = value
    obj.keyframe_insert("location", frame=frame)


# ---------------------------------------------------------------------------
# Synthetic XSI text
# ---------------------------------------------------------------------------

HEADER = "xsi 0101txt 0032\n\n"


def matrix_text(name, translation=(0.0, 0.0, 0.0)):
    x, y, z = translation
    return ("%s {\n1,0,0,0,\n0,1,0,0,\n0,0,1,0,\n%r,%r,%r,1;;\n}\n"
            % (name, float(x), float(y), float(z)))


def frame_text(name, translation=(0.0, 0.0, 0.0), body="", pose=None):
    text = "Frame frm-%s {\n" % name + matrix_text("FrameTransformMatrix", translation)
    if pose is not None:
        text += matrix_text("SI_FrameBasePoseMatrix", pose)
    return text + body + "}\n"


def triangle_text(vertices=((0, 0, 0), (1, 0, 0), (0, 1, 0)), texture=None):
    verts = ",\n".join("%r;%r;%r;" % tuple(float(c) for c in v) for v in vertices)
    tex = '' if texture is None else 'SI_Texture2D {\n"%s";\n}\n' % texture
    return ("Mesh tri {\n3;\n%s;\n1;\n3;0,1,2;;\nMeshMaterialList {\n1;\n1;\n0;\n"
            "SI_Material {\n1;1;1;1;;\n50;\n1;1;1;;\n0;0;0;;\n2;\n0;0;0;;\n%s}\n}\n}\n"
            % (verts, tex))


def write_text(folder, name, text):
    path = Path(folder) / name
    path.write_text(text)
    return path


# ---------------------------------------------------------------------------
# Synthetic scenarios
# ---------------------------------------------------------------------------

def scenario_golden(folder):
    spec_in = (HEADER + frame_text(
        "root", body=frame_text(
            "skin", pose=(0, 0, 0),
            body=triangle_text(texture="tex.tga")) + frame_text("A", (0, 1, 0)))
        + "AnimationSet {\nAnimation anim-A {\n{frm-A}\nSI_AnimationKey {\n2;\n2;\n"
        "1;3;0,5,0;;,\n10;3;0,6,0;;;\n}\nSI_AnimationKey {\n0;\n1;\n1;4;1,0,0,0;;;\n}\n}\n}\n"
        'SI_EnvelopeList {\n1;\nSI_Envelope {\n"frm-skin";\n"frm-A";\n2;\n0;100.0;,\n1;50;;\n}\n}\n')
    path = write_text(folder, "in.xsi", spec_in)
    clear_scene()
    check(import_xsi(path, import_lights=True, import_cameras=True) == {'FINISHED'},
          "golden: import finished")
    arm = bpy.data.objects.get("in.xsi")
    check(arm is not None and arm.type == 'ARMATURE', "golden: armature named after file")
    check(bpy.context.view_layer.objects.active == arm, "golden: armature active")
    bone = arm.data.bones["A"]
    check(close(bone.head_local, (0, 1, 0)) and abs(bone.length - 1.0) < 1e-6,
          "golden: bone A head (0,1,0) length 1")
    skin = bpy.data.objects["skin"]
    check(skin.parent == arm and [m.name for m in skin.modifiers] == ["Armature"],
          "golden: skin parented to armature with modifier")
    group = skin.vertex_groups["A"]
    check(abs(group.weight(0) - 1.0) < 1e-6 and abs(group.weight(1) - 0.5) < 1e-6,
          "golden: vertex weights")
    check(bpy.data.objects["A"].rotation_mode == 'QUATERNION', "golden: empty A quaternion mode")
    skel = bpy.data.actions["Skeleton Animations"]
    fcurves = {}
    for layer in skel.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fc in bag.fcurves:
                    fcurves[(fc.data_path, fc.array_index)] = [tuple(k.co) for k in fc.keyframe_points]
    check(fcurves.get(('pose.bones["A"].location', 1)) == [(1.0, 4.0), (10.0, 5.0)],
          "golden: skeleton location keys relative to rest")
    mat = bpy.data.materials["skin 0"]
    check(mat.get("texture") == "tex.tga" and mat.get("shading_type") == 2,
          "golden: material overrides")
    labels = {n.bl_idname: n.label for n in mat.node_tree.nodes}
    check(labels.get("ShaderNodeTexImage") == "tex.tga", "golden: texture node label")
    scene = bpy.context.scene
    check((scene.frame_start, scene.frame_end) == (1, 10), "golden: frame range")

    out = Path(folder) / "golden_export.xsi"
    check(export_xsi(out) == {'FINISHED'}, "golden: export finished")
    doc = quiet(xsi_format.read_xsi, str(out))
    names = [f.name for f in doc.walk()]
    check(names == ["in_xsi", "A", "root", "A_", "skin"],
          "golden: exported frame structure %r" % names)
    check(doc.envelope_count() == 1, "golden: one exported envelope")


def scenario_yz_offset(folder):
    for label, text in (
            ("a", frame_text("root", body=triangle_text(((1, 2, 3), (1, 2, 3.5), (1, 2.5, 3))))),
            ("b", frame_text("root", (1, 2, 3), body=triangle_text(((0, 0, 0), (0, 0, 0.5), (0, 0.5, 0)))))):
        clear_scene()
        import_xsi(write_text(folder, "yz_%s.xsi" % label, HEADER + text))
        obj = bpy.data.objects["root"]
        bpy.context.view_layer.update()
        world = obj.matrix_world @ obj.data.vertices[0].co
        check(close(world, (-1.0, 3.0, 2.0)), "yz_offset %s: %r" % (label, tuple(world)))


def scenario_chrome(folder):
    clear_scene()
    import_xsi(write_text(folder, "chrome.xsi",
                          HEADER + frame_text("root", body=triangle_text(texture="reflection3.tga"))))
    bsdf = bpy.data.materials["root 0"].node_tree.nodes["Principled BSDF"]
    check(bsdf.inputs["Metallic"].default_value == 1.0
          and bsdf.inputs["Roughness"].default_value == 0.0, "chrome: metallic/roughness")


def scenario_bone_parent_gap(folder):
    body = frame_text("A", body=frame_text("G", (0, 1, 0), body=frame_text("B", (0, 1, 0))))
    text = (HEADER + frame_text("root", body=frame_text("skin", body=triangle_text()) + body)
            + 'SI_EnvelopeList {\n2;\nSI_Envelope {\n"frm-skin";\n"frm-A";\n1;\n0;100;;\n}\n'
            'SI_Envelope {\n"frm-skin";\n"frm-B";\n1;\n1;100;;\n}\n}\n')
    clear_scene()
    import_xsi(write_text(folder, "gap.xsi", text))
    arm = bpy.data.objects["gap.xsi"]
    check(arm.data.bones["B"].parent is not None and arm.data.bones["B"].parent.name == "A",
          "bone_parent_gap: B parent is A")


def scenario_duplicate_animation(folder):
    """Two Animations naming one frame: the second block's keys overwrite the
    F-Curve's first points and the appended points collapse into one key at
    frame 0 (black-box behaviour of the original importer)."""
    def anim(w):
        return ("Animation anim-B {\n{frm-B}\nSI_AnimationKey {\n0;\n2;\n"
                "1;4;1,0,0,0;;,\n2;4;%r,0,0,%r;;;\n}\n}\n" % (w, w))
    text = (HEADER + frame_text("B", (0, 1, 0)) + "AnimationSet {\n"
            + anim(0.0) + anim(0.6) + "}\n")
    path = write_text(folder, "dupanim.xsi", text)
    clear_scene()
    check(import_xsi(path, rotate_for_yz=False) == {'FINISHED'}, "dupanim: import finished")
    obj = bpy.data.objects.get("B")
    fcurves = []
    action = obj.animation_data.action if obj and obj.animation_data else None
    if action is not None:
        for layer in getattr(action, "layers", ()):
            for strip in layer.strips:
                for bag in strip.channelbags:
                    fcurves.extend(bag.fcurves)
        if not fcurves:
            fcurves = list(action.fcurves)
    w = [fc for fc in fcurves if fc.data_path == "rotation_quaternion" and fc.array_index == 0]
    check(len(w) == 1, "dupanim: one rotation_quaternion[0] curve")
    if w:
        points = w[0].keyframe_points
        check([round(p.co[0]) for p in points] == [0, 1, 2],
              "dupanim: keys at frames 0, 1, 2")
        check(points[0].co[1] == 0.0 and points[0].interpolation == 'BEZIER',
              "dupanim: extra key (0, 0) keeps the default interpolation")


def _new_child_scene():
    root = link(bpy.data.objects.new("root", None))
    child = link(bpy.data.objects.new("child", None))
    child.parent = root
    return root, child


def scenario_export(folder):
    # ex_dupkeys
    clear_scene()
    root, child = _new_child_scene()
    key_location(child, 1, (0, 0, 0))
    key_location(child, 10, (0, 0, 5))
    child.keyframe_insert("rotation_euler", frame=10)
    out = Path(folder) / "dupkeys.xsi"
    export_xsi(out)
    doc = quiet(xsi_format.read_xsi, str(out))
    frame = doc.frame_map["child"]
    frames = [[k[0] for k in block.keys] for block in frame.key_blocks]
    check(frames == [[1, 10], [10]], "ex_dupkeys: key frames %r" % frames)

    # ex_siblings
    clear_scene()
    root = link(bpy.data.objects.new("root", None))
    for name in ("s1", "s2"):
        obj = link(bpy.data.objects.new(name, None))
        obj.parent = root
        key_location(obj, 1, (0, 0, 0))
        key_location(obj, 10, (0, 0, 5))
    bpy.context.scene.frame_set(1)
    out = Path(folder) / "siblings.xsi"
    export_xsi(out)
    doc = quiet(xsi_format.read_xsi, str(out))
    for name in ("s1", "s2"):
        check(abs(doc.frame_map[name].transform[3][2]) < 1e-9, "ex_siblings: %s rest Z" % name)

    # ex_empty_slot + ex_texture
    clear_scene()
    mesh = bpy.data.meshes.new("m")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.materials.append(None)
    obj = link(bpy.data.objects.new("slot", mesh))
    out = Path(folder) / "slot.xsi"
    check(export_xsi(out) == {'FINISHED'}, "ex_empty_slot: export succeeds")
    mat = bpy.data.materials.new("texmat")
    if mat.node_tree is None:
        mat.use_nodes = True
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    image = bpy.data.images.new("ivtank", 4, 4)
    image.filepath = "C:\\Mods\\textures\\ivtank.tga"
    node.image = image
    mesh.materials[0] = mat
    export_xsi(out)
    doc = quiet(xsi_format.read_xsi, str(out))
    texture = doc.frame_map["slot"].mesh.face_materials[0].texture
    check(texture == "ivtank.tga", "ex_texture: %r" % texture)

    # ex_bone_mesh
    clear_scene()
    arm = link(bpy.data.objects.new("rig", bpy.data.armatures.new("rig")))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    bone = arm.data.edit_bones.new("b")
    bone.tail = (0, 1, 0)
    bpy.ops.object.mode_set(mode='OBJECT')
    out = Path(folder) / "bonemesh.xsi"
    check(export_xsi(out, generate_bone_mesh=True, generate_empty_mesh=True) == {'FINISHED'},
          "ex_bone_mesh: export succeeds")
    doc = quiet(xsi_format.read_xsi, str(out))
    check(doc.frame_map["b"].mesh is not None and len(doc.frame_map["b"].mesh.vertices) == 6,
          "ex_bone_mesh: 6-vertex bone mesh")

    # ex_selected
    clear_scene()
    root, child = _new_child_scene()
    root.select_set(True)
    child.select_set(True)
    out = Path(folder) / "selected.xsi"
    export_xsi(out, export_mode='SELECTED_OBJECTS')
    doc = quiet(xsi_format.read_xsi, str(out))
    chained = [f.chained_name() for f in doc.walk()]
    check(chained == ["root", "root/child"], "ex_selected: %r" % chained)

    # ex_skin_pose
    clear_scene()
    arm = link(bpy.data.objects.new("rig", bpy.data.armatures.new("rig")))
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode='EDIT')
    bone = arm.data.edit_bones.new("b")
    bone.tail = (0, 1, 0)
    bpy.ops.object.mode_set(mode='OBJECT')
    mesh = bpy.data.meshes.new("skin")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    skin = link(bpy.data.objects.new("skin", mesh))
    skin.parent = arm
    group = skin.vertex_groups.new(name="b")
    group.add([0, 1, 2], 1.0, 'REPLACE')
    skin.modifiers.new("Armature", 'ARMATURE').object = arm
    pose_bone = arm.pose.bones["b"]
    pose_bone.location = (3, 4, 5)
    pose_bone.keyframe_insert("location", frame=1)
    bpy.context.scene.frame_set(1)
    out = Path(folder) / "skinpose.xsi"
    export_xsi(out)
    doc = quiet(xsi_format.read_xsi, str(out))
    vertex = doc.frame_map["skin"].mesh.vertices[0]
    check(close(vertex, (0, 0, 0)), "ex_skin_pose: rest vertex %r" % (vertex,))
    check(doc.envelope_count() == 1, "ex_skin_pose: envelope written")


def build_pak(path, files):
    """Write a minimal Battlezone II PAK: ``files`` maps backslash archive
    paths to bytes (directory indices are 1-based, 0 = archive root)."""
    import struct

    directories = []
    records = []
    for archive_path in files:
        folder, _, name = archive_path.rpartition("\\")
        index = 0
        if folder:
            if folder not in directories:
                directories.append(folder)
            index = directories.index(folder) + 1
        records.append((index, name, files[archive_path]))
    dir_table = b"".join(bytes([len(d)]) + d.encode("ascii") for d in directories)
    data_start = 24 + len(dir_table)
    blobs = b""
    entries = []
    for index, name, payload in records:
        entries.append((index, name, data_start + len(blobs), len(payload)))
        blobs += payload
    file_table_offset = data_start + len(blobs)
    file_table = b"".join(
        struct.pack("<I", index) + bytes([len(name)]) + name.encode("ascii")
        + struct.pack("<II", offset, size) for index, name, offset, size in entries)
    header = b"DOCP" + struct.pack("<IIIII", 1, len(directories), 24, len(records),
                                   file_table_offset)
    Path(path).write_bytes(header + dir_table + blobs + file_table)


def scenario_pak(folder):
    text = (HEADER + frame_text("root", body=triangle_text(texture="pakskin.tga"))
            + "AnimationSet {\nAnimation anim-root {\n{frm-root}\nSI_AnimationKey {\n2;\n2;\n"
            "1;3;0,0,0;;,\n5;3;0,1,0;;;\n}\n}\n}\n")
    tga = bytes([0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 0, 32, 8, 255, 0, 0, 255])
    pak_path = Path(folder) / "data.pak"
    asset = "objects\\test\\pakthing.xsi"
    build_pak(pak_path, {asset: text.encode("ascii"),
                         "bitmaps\\pakskin.tga": tga,
                         "readme.txt": b"hi"})
    cache = Path(folder) / "pak_cache"
    empty_pak = Path(folder) / "empty.pak"
    build_pak(empty_pak, {"readme.txt": b"hi"})
    clear_scene()
    try:
        result = import_xsi(empty_pak)
    except RuntimeError as exc:  # background Blender raises ERROR reports
        result = str(exc)
    check(result == {'CANCELLED'} or "Select an XSI asset inside the PAK archive" in str(result),
          "pak: archive without XSI assets is refused (%r)" % (result,))
    clear_scene()
    result = import_xsi(pak_path, pak_xsi_path=asset, pak_cache_dir=str(cache))
    check(result == {'FINISHED'}, "pak: import finished")
    check((cache / "objects" / "test" / "pakthing.xsi").is_file(), "pak: asset extracted")
    obj = bpy.data.objects.get("root")
    check(obj is not None and obj.animation_data is not None, "pak: animated object")
    node = next(n for n in bpy.data.materials["root 0"].node_tree.nodes
                if n.bl_idname == "ShaderNodeTexImage")
    found = node.image is not None and os.path.isfile(bpy.path.abspath(node.image.filepath))
    check(found, "pak: texture found in the cache (%r)"
          % (node.image.filepath if node.image else None))


class _MockLayout:
    """Records draw calls; checks every drawn property exists on the operator."""

    def __init__(self, log, owner_props):
        self.log = log
        self.props = owner_props
        self.enabled = True

    def _child(self, kind):
        self.log.append(kind)
        return _MockLayout(self.log, self.props)

    def box(self):
        return self._child("box")

    def column(self):
        return self._child("column")

    def row(self):
        return self._child("row")

    def separator(self):
        self.log.append("separator")

    def label(self, text="", icon='NONE'):
        self.log.append("label:" + text)

    def prop(self, data, name, **kwargs):
        if name not in self.props:
            raise AssertionError("unknown property %r" % name)
        self.log.append("prop:" + name)


def _op_rna(op_class):
    category, name = op_class.bl_idname.split(".")
    return getattr(getattr(bpy.ops, category), name).get_rna_type().properties


def _draw_log(op_class, values, context):
    rna = _op_rna(op_class)
    props = {p.identifier: getattr(p, "default", None) for p in rna}
    props.update(values)
    fake = type("FakeOperator", (), dict(props))()
    log = []
    fake.layout = _MockLayout(log, set(props))
    op_class.draw(fake, context)
    return log


def scenario_ui(folder):
    imp = xsi_ui.BZTK_OT_bz2_xsi_import
    exp = xsi_ui.BZTK_OT_bz2_xsi_export
    check(imp.bl_idname == "import_scene.bztk_bz2_xsi" and exp.bl_idname == "export_scene.bztk_bz2_xsi",
          "ui: operator ids")
    rna = _op_rna(imp)
    check(rna["find_textures_ext"].default == ".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2"
          and rna["emulate_flags"].name == "Emulate Flags", "ui: import property facts")
    items = [(i.identifier, i.name, i.icon, i.value)
             for i in _op_rna(exp)["export_mode"].enum_items]
    check(items == [("ACTIVE_COLLECTION", "Active Collection", "OUTLINER_COLLECTION", 1),
                    ("SELECTED_OBJECTS", "Only Selected Objects", "OUTLINER", 2)],
          "ui: export mode items %r" % items)
    log = _draw_log(imp, {"filepath": "x.pak", "pak_xsi_path": ""}, bpy.context)
    check(log[:4] == ["box", "label:PAK Asset Selection", "prop:pak_xsi_path", "prop:pak_cache_dir"],
          "ui: PAK box first %r" % log[:4])
    check("label:Skinned bone animations may require validation." in log, "ui: skinning warning")
    log = _draw_log(imp, {"filepath": "x.xsi"}, bpy.context)
    check("prop:pak_xsi_path" not in log and log[-1] == "prop:rotate_for_yz", "ui: xsi draw order")
    log = _draw_log(exp, {}, bpy.context)
    check(any(entry.startswith("label:") and entry.endswith("objects)") for entry in log),
          "ui: export collection label")


# ---------------------------------------------------------------------------
# Independent NumPy reference (XSI spec 17/18)
# ---------------------------------------------------------------------------

def _np_matrix(rows):
    return np.array(rows, dtype=float).T


def _np_quat_matrix(q):
    w, x, y, z = q / np.linalg.norm(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])


def _np_euler_matrix(e):
    cx, cy, cz = np.cos(e)
    sx, sy, sz = np.sin(e)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rz @ ry @ rx


def _np_slerp(q0, q1, t):
    q0 = q0 / np.linalg.norm(q0)
    q1 = q1 / np.linalg.norm(q1)
    dot = float(np.dot(q0, q1))
    if dot < 0.0:
        q1, dot = -q1, -dot
    if dot > 0.9995:
        q = q0 + t * (q1 - q0)
        return q / np.linalg.norm(q)
    theta = math.acos(min(1.0, dot))
    return (math.sin((1 - t) * theta) * q0 + math.sin(t * theta) * q1) / math.sin(theta)


def _np_sample(keys, t, quaternion=False):
    keys = sorted(keys, key=lambda k: k[0])
    if t <= keys[0][0]:
        return np.array(keys[0][1], dtype=float)
    for (f0, v0), (f1, v1) in zip(keys, keys[1:]):
        if f0 <= t <= f1:
            factor = 0.0 if f1 == f0 else (t - f0) / (f1 - f0)
            v0 = np.array(v0, dtype=float)
            v1 = np.array(v1, dtype=float)
            if quaternion:
                return _np_slerp(v0, v1, factor)
            return v0 + (v1 - v0) * factor
    return np.array(keys[-1][1], dtype=float)


def _np_transform(frame):
    return np.eye(4) if frame.transform is None else _np_matrix(frame.transform)


def _np_local(frame, t):
    base = _np_transform(frame)
    if t is None:
        return base
    loc = base[:3, 3].copy()
    rot = base[:3, :3] / np.linalg.norm(base[:3, :3], axis=0)
    for block in frame.key_blocks:
        if not block.keys:
            continue
        if block.key_type == 2:
            loc = _np_sample(block.keys, t)
        elif block.key_type == 0:
            rot = _np_quat_matrix(_np_sample(block.keys, t, True)).T
        elif block.key_type == 3:
            rot = _np_euler_matrix(_np_sample(block.keys, t)).T
    out = np.eye(4)
    out[:3, :3] = rot
    out[:3, 3] = loc
    return out


def _np_world(frame, t):
    local = _np_local(frame, t)
    return local if frame.parent is None else _np_world(frame.parent, t) @ local


def _np_bind(frame):
    own = _np_matrix(frame.pose) if frame.pose is not None else _np_transform(frame)
    return own if frame.parent is None else _np_bind(frame.parent) @ own


NP_C = np.array([[-1, 0, 0, 0], [0, 0, 1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=float)


def reference_skin(frame, t):
    mesh_bind = _np_bind(frame)
    verts = np.c_[np.array(frame.mesh.vertices, dtype=float), np.ones(len(frame.mesh.vertices))]
    total = np.zeros((len(verts), 4))
    weight = np.zeros(len(verts))
    for envelope in frame.envelopes:
        skin = _np_world(envelope.bone, t) @ np.linalg.inv(_np_bind(envelope.bone)) @ mesh_bind
        for vertex, pct in envelope.weights:
            if 0 <= vertex < len(verts):
                total[vertex] += (pct / 100.0) * (skin @ verts[vertex])
                weight[vertex] += pct / 100.0
    result = np.full((len(verts), 3), np.nan)
    mask = weight > 0
    result[mask] = (total[mask] / weight[mask, None])[:, :3]
    homo = np.c_[result, np.ones(len(result))]
    return (NP_C @ homo.T).T[:, :3], mask


def check_skinning(path, doc):
    """Compare Blender's evaluated skinned meshes with the reference."""
    times = sorted({k[0] for f in doc.walk() for b in f.key_blocks for k in b.keys})
    if not times:
        return
    sample_times = sorted({times[0], times[len(times) // 2], times[-1]})
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for frame in doc.skinned_frames():
        if frame.mesh is None or not frame.mesh.vertices:
            continue
        obj = bpy.data.objects.get(frame.name)
        if obj is None or obj.type != 'MESH':
            continue
        size = float(np.ptp(np.array(frame.mesh.vertices), axis=0).max()) or 1.0
        for t in sample_times:
            bpy.context.scene.frame_set(int(t))
            obj_eval = obj.evaluated_get(depsgraph)
            world = obj_eval.matrix_world
            got = np.array([tuple(world @ v.co) for v in obj_eval.data.vertices])
            expected, mask = reference_skin(frame, t)
            if len(got) != len(expected):
                check(False, "skin %s: vertex count" % path)
                continue
            error = float(np.max(np.abs(got[mask] - expected[mask]))) if mask.any() else 0.0
            COUNTS["skin_checks"] += 1
            COUNTS["skin_max_rel_error"] = max(COUNTS["skin_max_rel_error"], error / size)
            check(error <= 1e-3 * size,
                  "skin %s frame %s %s: max error %.6g (size %.3g)" % (
                      os.path.basename(path), t, frame.name, error, size))


def check_object_animation(path, doc):
    """Animated objects' local matrices follow the 18.1 reference
    (imported without envelopes, so every frame is a plain object)."""
    for frame in doc.animated_frames()[:6]:
        key_range = frame.key_range()
        if key_range is None:
            continue
        t = key_range[0]
        obj = bpy.data.objects.get(frame.name)
        if obj is None:
            continue
        bpy.context.scene.frame_set(int(t))
        got = np.array(obj.matrix_basis.to_3x3().normalized())
        expected = _np_local(frame, t)[:3, :3]
        if frame.parent is None:
            continue  # root keyed channels override the root rotation
        has_rotation = any(b.key_type in (0, 3) and b.keys for b in frame.key_blocks)
        if has_rotation:
            COUNTS["object_anim_checks"] += 1
            check(np.allclose(got, expected, atol=1e-4),
                  "object_anim %s %s: rotation mismatch" % (os.path.basename(path), frame.name))


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------

ALL_ON = dict(import_lights=True, import_cameras=True, find_textures=True,
              quat_anims_to_euler=True, remove_negative_rotations=True,
              place_at_cursor=True)


def _generated_images(root):
    found = set()
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if name.lower().endswith((".png", ".dds")):
                found.add(os.path.join(folder, name))
    return found


def run_corpus(root, out_dir, limit=None):
    files = sorted(os.path.join(folder, name) for folder, _dirs, names in os.walk(root)
                   for name in names if name.lower().endswith(".xsi"))
    if limit:
        files = files[:limit]
    before = _generated_images(root)
    stats = {"files": len(files), "failures": 0, "animated": 0, "skinned": 0}
    try:
        for index, path in enumerate(files):
            try:
                doc = quiet(xsi_format.read_xsi, path)
            except Exception as exc:
                check(False, "corpus parse %s: %r" % (path, exc))
                stats["failures"] += 1
                continue
            stats["animated"] += bool(doc.animated_frames())
            stats["skinned"] += bool(doc.skinned_frames())
            for tag, options in (("default", {}), ("all", ALL_ON)):
                clear_scene()
                try:
                    check(import_xsi(path, **options) == {'FINISHED'}, "corpus import %s" % path)
                    if tag == "default" and doc.skinned_frames():
                        check_skinning(path, doc)
                    out = os.path.join(out_dir, "%03d_%s.xsi" % (index, tag))
                    check(export_xsi(out) == {'FINISHED'}, "corpus export %s" % path)
                    quiet(xsi_format.read_xsi, out)
                except Exception:
                    stats["failures"] += 1
                    check(False, "corpus %s (%s): %s" % (path, tag, traceback.format_exc()))
            if doc.animated_frames():
                clear_scene()
                try:
                    import_xsi(path, import_envelopes=False)
                    check_object_animation(path, doc)
                except Exception:
                    stats["failures"] += 1
                    check(False, "object_anim %s: %s" % (path, traceback.format_exc()))
    finally:
        for created in sorted(_generated_images(root) - before):
            os.remove(created)
    return stats


def roundtrip(path, out_dir):
    clear_scene()
    import_xsi(path, rotate_for_yz=False)
    out = os.path.join(out_dir, "roundtrip.xsi")
    export_xsi(out, zero_root_transforms=False)

    def world_vertices():
        bpy.context.view_layer.update()
        result = []
        for obj in bpy.data.objects:
            if obj.type == 'MESH':
                result.extend(tuple(round(c, 3) + 0.0 for c in obj.matrix_world @ v.co)
                              for v in obj.data.vertices)
        return sorted(result)

    first = world_vertices()
    clear_scene()
    import_xsi(out, rotate_for_yz=False)
    check(first == world_vertices(), "roundtrip %s: world vertices differ" % path)


def main(argv):
    register()
    samples = os.environ.get("BZ2_XSI_SAMPLES", DEFAULT_SAMPLES)
    limit = None
    for arg in argv:
        if arg.startswith("--limit="):
            limit = int(arg.split("=", 1)[1])
    with tempfile.TemporaryDirectory() as folder:
        for scenario in (scenario_golden, scenario_yz_offset, scenario_chrome,
                         scenario_bone_parent_gap, scenario_duplicate_animation, scenario_export,
                         scenario_pak,
                         scenario_ui):
            try:
                scenario(folder)
            except Exception:
                check(False, "%s: %s" % (scenario.__name__, traceback.format_exc()))
        if "--no-corpus" not in argv and os.path.isdir(samples):
            nav = next((os.path.join(d, f) for d, _s, fs in os.walk(samples) for f in fs
                        if f.lower() == "ibnav00.xsi"), None)
            if nav:
                roundtrip(nav, folder)
            stats = run_corpus(samples, folder, limit)
            print("CORPUS", stats, COUNTS)
    print("FAILURES:", len(FAILURES))
    for message in FAILURES:
        print(" -", message.splitlines()[0])
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
