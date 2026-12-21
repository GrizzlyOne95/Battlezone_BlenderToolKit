# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II XSI exporter (Blender side).

Builds an :class:`xsi_format.Document` from Blender objects (meshes, empties
and armatures, with their child hierarchy), samples object and bone
animation into translation/quaternion key blocks, writes bone envelopes from
vertex groups, and writes the file with :func:`xsi_format.write_xsi`.

No axis conversion is applied on export: Blender matrix columns become the
XSI rows. With "Reset Root Transforms" (default) root frames are written with
identity matrices, which drops the root rotation the importer adds.
"""

import re

import bpy
from mathutils import Matrix

from . import xsi_format as xsi

EXPORT_TYPES = {'MESH', 'EMPTY', 'ARMATURE'}
SCALE_EPSILON = 1e-4
POINTER_SCALE = 0.05
MATERIAL_PROPS = ("diffuse", "hardness", "specular", "ambient", "emissive",
                  "shading_type", "texture")

DEFAULT_OPTIONS = {
    "export_mode": 'ACTIVE_COLLECTION',
    "export_mesh": True,
    "export_mesh_uvmap": True,
    "export_mesh_materials": True,
    "export_mesh_vertcolor": True,
    "export_envelopes": True,
    "export_animations": True,
    "zero_root_transforms": True,
    "generate_empty_mesh": False,
    "generate_bone_mesh": False,
}


def matrix_to_rows(matrix):
    """Blender matrix columns 0..3 become the XSI right/up/front/position rows."""
    return [[matrix[r][c] for r in range(4)] for c in range(4)]


def rotation_key(matrix):
    """XSI quaternion key (w, x, y, z) for a Blender local matrix: the
    rotation of the transposed (row-vector) matrix. The 3x3 part is
    transposed first and left to Blender's matrix-to-quaternion conversion
    (which normalises internally); normalising before the transpose changes
    the last printed digit and the sign of near-zero components."""
    return tuple(matrix.to_3x3().transposed().to_quaternion())


def bone_local_matrix(pose_bone):
    """Pose bone matrix relative to its parent pose bone (armature space)."""
    if pose_bone.parent is None:
        return pose_bone.matrix.copy()
    return pose_bone.parent.matrix.inverted_safe() @ pose_bone.matrix


def _identity_rows():
    return matrix_to_rows(Matrix.Identity(4))


# ---------------------------------------------------------------------------
# Action reading
# ---------------------------------------------------------------------------

def _action_fcurves(anim_data):
    action = anim_data.action
    layers = getattr(action, "layers", None)
    if layers is not None and len(layers) > 0:
        slot = getattr(anim_data, "action_slot", None)
        result = []
        for layer in layers:
            for strip in layer.strips:
                bags = getattr(strip, "channelbags", None)
                if bags is None:
                    continue
                for bag in bags:
                    if slot is None or bag.slot == slot:
                        result.extend(bag.fcurves)
        return result
    legacy = getattr(action, "fcurves", None)
    return list(legacy) if legacy is not None else []


def keyed_frames(anim_data, data_paths):
    """data path -> sorted list of unique integer key frames in the action's
    frame range (round-half-to-even)."""
    action = anim_data.action
    low, high = action.frame_range
    frames = {}
    for fcurve in _action_fcurves(anim_data):
        if fcurve.data_path not in data_paths:
            continue
        bucket = frames.setdefault(fcurve.data_path, set())
        for point in fcurve.keyframe_points:
            frame = round(point.co[0])
            if low <= frame <= high:
                bucket.add(frame)
    return {path: sorted(values) for path, values in frames.items()}


# ---------------------------------------------------------------------------
# Helper geometry
# ---------------------------------------------------------------------------

def pointer_mesh(name):
    s = POINTER_SCALE
    mesh = xsi.Mesh(name)
    mesh.vertices = [(-s, -s, 0.0), (s, -s, 0.0), (-s, s, 0.0), (s, s, 0.0),
                     (0.0, 0.0, 7.0 * s)]
    mesh.faces = [[0, 2, 3, 1], [3, 2, 4], [0, 1, 4], [1, 3, 4], [2, 0, 4]]
    mesh.normals = [list(v) for v in mesh.vertices]
    mesh.normal_faces = [list(f) for f in mesh.faces]
    material = xsi.Material(diffuse=(1.0, 1.0, 1.0))
    mesh.face_materials = [material] * len(mesh.faces)
    return mesh


_BONE_NORMALS = [
    (0.8, -0.6, 0.0), (-0.8, -0.6, 0.0), (0.0, -0.6, 0.8), (0.0, -0.6, -0.8),
    (0.0, 0.184289, 0.982872), (0.0, 0.184289, -0.982872),
    (-0.982872, 0.184289, 0.0), (0.982872, 0.184289, 0.0),
]


def bone_mesh(name, length, color=None):
    r = 0.125 * length
    base = 0.20 * length
    tip = length
    mesh = xsi.Mesh(name)
    mesh.vertices = [(-r, base, -r), (0.0, 0.0, 0.0), (r, base, -r), (-r, base, r),
                     (r, base, r), (0.0, tip, 0.0)]
    mesh.faces = [[2, 4, 1], [1, 3, 0], [1, 4, 3], [2, 1, 0], [5, 3, 4], [5, 2, 0],
                  [5, 0, 3], [5, 4, 2]]
    mesh.normals = [list(n) for n in _BONE_NORMALS for _ in range(3)]
    mesh.normal_faces = [[3 * i, 3 * i + 1, 3 * i + 2] for i in range(8)]
    rgb = tuple(color) if color is not None else xsi.DEFAULT_DIFFUSE[:3]
    material = xsi.Material(diffuse=(rgb[0], rgb[1], rgb[2], 0.80))
    mesh.face_materials = [material] * len(mesh.faces)
    return mesh


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------

def _image_file_name(image):
    return re.split(r"[\\/]", image.filepath or "")[-1]


def convert_material(mat):
    values = {
        "diffuse": list(xsi.DEFAULT_DIFFUSE),
        "hardness": xsi.DEFAULT_HARDNESS,
        "specular": list(xsi.DEFAULT_SPECULAR),
        "ambient": list(xsi.DEFAULT_AMBIENT),
        "emissive": list(xsi.DEFAULT_EMISSIVE),
        "shading_type": xsi.DEFAULT_SHADING,
        "texture": None,
    }
    converters = {"diffuse": tuple, "hardness": float, "specular": tuple,
                  "ambient": tuple, "emissive": tuple, "shading_type": int,
                  "texture": str}
    for key in MATERIAL_PROPS:
        if key in mat.keys():
            values[key] = converters[key](mat[key])
    if getattr(mat, "use_nodes", True) and mat.node_tree is not None and not values["texture"]:
        for node in mat.node_tree.nodes:
            if node.bl_idname == "ShaderNodeTexImage" and node.image is not None:
                values["texture"] = _image_file_name(node.image)
                break
    return xsi.Material(values["diffuse"], values["hardness"], values["specular"],
                        values["emissive"], values["ambient"], values["shading_type"],
                        values["texture"])


# ---------------------------------------------------------------------------
# Exporter
# ---------------------------------------------------------------------------

class XSIExporter:
    def __init__(self, context, filepath, options):
        self.context = context
        self.scene = context.scene
        self.filepath = filepath
        self.opt = options
        self.doc = xsi.Document()
        self.bone_map = {}          # bone name -> frame
        self.skinned = []           # (frame, original object)
        self.referenced = set()

    # -- frame helpers --------------------------------------------------------
    def _frame(self, name, parent):
        frame = xsi.Frame(name, parent)
        if parent is None:
            self.doc.frames.append(frame)
        else:
            parent.children.append(frame)
        return frame

    def _set_frame(self, frame_number):
        self.scene.frame_set(frame_number)

    # -- roots ---------------------------------------------------------------
    def _root_objects(self):
        view_layer = self.context.view_layer
        if self.opt["export_mode"] == 'SELECTED_OBJECTS':
            selected = [obj for obj in view_layer.objects if obj.select_get()]
            chosen = set(selected)
            roots = []
            for obj in selected:
                parent = obj.parent
                while parent is not None:
                    if parent in chosen:
                        break
                    parent = parent.parent
                else:
                    roots.append(obj)
            return roots
        collection = view_layer.active_layer_collection.collection
        return [obj for obj in collection.objects
                if obj.parent is None and not obj.hide_viewport]

    def _collect_referenced(self, obj):
        for child in obj.children:
            if child.type in EXPORT_TYPES:
                self.referenced.add(child)
            self._collect_referenced(child)

    # -- main ------------------------------------------------------------------
    def run(self):
        opt = self.opt
        scene = self.scene
        leave_edit_mode(self.context)
        self.depsgraph = self.context.evaluated_depsgraph_get()
        original_frame = scene.frame_current
        if opt["export_animations"] and scene.frame_current != scene.frame_start:
            self._set_frame(scene.frame_start)
        self.rest_frame = scene.frame_current

        roots = self._root_objects()
        if len(roots) >= 2:
            print("XSI Warning: BZ2 does not support more than 1 root-level object: %s"
                  % ", ".join(obj.name for obj in roots))
        self.referenced = set(roots)
        for obj in roots:
            self._collect_referenced(obj)

        for obj in roots:
            if obj.type in EXPORT_TYPES:
                self._object_frame(obj, None, True)

        if opt["export_envelopes"]:
            self._envelopes()

        if scene.frame_current != original_frame:
            self._set_frame(original_frame)

        xsi.write_xsi(self.doc, self.filepath)
        return {'FINISHED'}

    def _armature_modifiers(self, obj):
        return [mod for mod in obj.modifiers if mod.type == 'ARMATURE']

    def _object_frame(self, obj, parent_frame, is_root):
        opt = self.opt
        frame = self._frame(obj.name, parent_frame)

        armature_obj = None
        skinned = False
        if opt["export_envelopes"]:
            modifiers = self._armature_modifiers(obj)
            if len(modifiers) > 1:
                print("XSI Warning: Multiple armature modifiers may cause unexpected results.")
            if modifiers and modifiers[0].object in self.referenced:
                armature_obj = modifiers[0].object
                skinned = True

        if is_root and opt["zero_root_transforms"]:
            frame.transform = _identity_rows()
        else:
            frame.transform = matrix_to_rows(obj.matrix_local)
        if skinned:
            frame.pose = [list(row) for row in frame.transform]

        obj_eval = obj.evaluated_get(self.depsgraph)
        scale = obj_eval.matrix_local.to_scale()
        if any(abs(s - 1.0) > SCALE_EPSILON for s in scale):
            print("XSI Warning: Scaling information %r contained in object %r is not "
                  "supported by BZ2." % (scale, obj.name))

        has_vertices = obj.type == 'MESH' and len(obj_eval.data.vertices) > 0
        if has_vertices:
            if len(obj_eval.data.polygons) == 0:
                print("XSI Warning: Mesh for object %r has no faces, ignoring mesh data."
                      % (obj.name,))
            elif opt["export_mesh"]:
                if skinned:
                    arm_data = armature_obj.data
                    old_position = arm_data.pose_position
                    arm_data.pose_position = 'REST'
                    self.context.view_layer.update()
                    obj_eval = obj.evaluated_get(self.depsgraph)
                    frame.mesh = self._convert_mesh(obj_eval.data, frame.name)
                    arm_data.pose_position = old_position
                    self.context.view_layer.update()
                    self.skinned.append((frame, obj))
                else:
                    frame.mesh = self._convert_mesh(obj_eval.data, frame.name)
        elif obj.type == 'ARMATURE':
            arm_eval = obj.evaluated_get(self.depsgraph)
            for bone in obj.data.bones:
                if bone.parent is None:
                    self._bone_frame(obj, arm_eval, bone, frame)
        elif opt["generate_empty_mesh"]:
            frame.mesh = pointer_mesh(frame.name)

        anim_data = obj.animation_data
        if opt["export_animations"] and anim_data is not None and anim_data.action is not None:
            blocks = self._sample(
                anim_data, ("location", "rotation_euler", "rotation_quaternion"),
                lambda: obj.matrix_local.copy())
            frame.key_blocks.extend(blocks)
            if is_root and blocks:
                print("XSI Warning: Root-level object %r animation data may not behave "
                      "as expected in BZ2." % (obj.name,))

        for child in obj.children:
            if child.type in EXPORT_TYPES:
                self._object_frame(child, frame, False)
        return frame

    # -- bones -----------------------------------------------------------------
    def _bone_frame(self, arm_obj, arm_eval, bone, parent_frame):
        opt = self.opt
        frame = self._frame(bone.name, parent_frame)
        frame.is_bone = True
        self.bone_map[bone.name] = frame
        rest = bone.matrix_local
        if bone.parent is not None:
            local = bone.parent.matrix_local.inverted_safe() @ rest
        else:
            local = rest.copy()
        frame.transform = matrix_to_rows(local)
        frame.pose = matrix_to_rows(local)
        for child in bone.children:
            self._bone_frame(arm_obj, arm_eval, child, frame)
        if opt["generate_bone_mesh"]:
            frame.mesh = bone_mesh(bone.name, bone.length)
        anim_data = arm_obj.animation_data
        if opt["export_animations"] and anim_data is not None and anim_data.action is not None:
            prefix = 'pose.bones["%s"].' % bpy.utils.escape_identifier(bone.name)
            name = bone.name

            def local_matrix():
                pose_bones = arm_obj.evaluated_get(self.depsgraph).pose.bones
                return bone_local_matrix(pose_bones[name])

            frame.key_blocks.extend(self._sample(
                anim_data, tuple(prefix + p for p in
                                 ("location", "rotation_euler", "rotation_quaternion")),
                local_matrix))
        return frame

    # -- animation -------------------------------------------------------------
    def _sample(self, anim_data, paths, local_matrix):
        location_path, euler_path, quat_path = paths
        frames = keyed_frames(anim_data, set(paths))
        location_frames = frames.get(location_path, [])
        rotation_frames = sorted(set(frames.get(euler_path, [])) | set(frames.get(quat_path, [])))
        blocks = []
        if location_frames:
            keys = []
            for number in location_frames:
                self._set_frame(number)
                keys.append((number, tuple(local_matrix().to_translation())))
            blocks.append(xsi.KeyBlock(xsi.KEY_TRANSLATION, keys))
        if rotation_frames:
            keys = []
            for number in rotation_frames:
                self._set_frame(number)
                keys.append((number, rotation_key(local_matrix())))
            blocks.append(xsi.KeyBlock(xsi.KEY_QUATERNION, keys))
        if location_frames or rotation_frames:
            self._set_frame(self.rest_frame)
        return blocks

    # -- meshes ----------------------------------------------------------------
    def _color_layer(self, mesh):
        attributes = getattr(mesh, "color_attributes", None)
        if attributes is not None:
            layer = attributes.get("Col")
            if layer is None:
                layer = attributes.active_color
            return layer
        layers = getattr(mesh, "vertex_colors", None)  # pragma: no cover - old Blender
        if layers is None:
            return None
        return layers.get("Col") or layers.active

    def _convert_mesh(self, mesh, name):
        opt = self.opt
        if bpy.app.version < (4, 1, 0) and hasattr(mesh, "calc_normals_split"):
            mesh.calc_normals_split()
        out = xsi.Mesh(name)
        entries = []
        if opt["export_mesh_materials"]:
            for slot_material in mesh.materials:
                if slot_material is None:
                    entries.append(xsi.Material())
                else:
                    entries.append(convert_material(slot_material))
        out.vertices = [tuple(v.co) for v in mesh.vertices]
        polygons = mesh.polygons
        out.faces = [list(p.vertices) for p in polygons]
        if entries:
            last = len(entries) - 1
            # An index past the slot list aborts the original; it is clamped
            # to the last slot here (Blender draws such faces that way too).
            out.face_materials = [entries[min(p.material_index, last)] for p in polygons]
        else:
            print("XSI Warning: Mesh %r has no materials, adding default material." % (name,))
            default = xsi.Material()
            out.face_materials = [default] * len(polygons)

        corner_normals = getattr(mesh, "corner_normals", None)
        loops = mesh.loops
        normal_faces = []
        normals = []
        for polygon in polygons:
            indices = list(polygon.loop_indices)
            normal_faces.append(indices)
            for loop_index in indices:
                if corner_normals is not None:
                    normals.append(tuple(corner_normals[loop_index].vector))
                else:  # pragma: no cover - pre-4.1 Blender
                    normals.append(tuple(loops[loop_index].normal))
        out.normals = normals
        out.normal_faces = normal_faces

        uv_layer = mesh.uv_layers.active
        if uv_layer is not None and opt["export_mesh_uvmap"]:
            data = uv_layer.data
            out.uvs = [tuple(data[i].uv) for face in normal_faces for i in face]
            out.uv_faces = [list(face) for face in normal_faces]

        color_layer = self._color_layer(mesh)
        if color_layer is not None and opt["export_mesh_vertcolor"]:
            data = color_layer.data
            point_domain = getattr(color_layer, "domain", 'CORNER') == 'POINT'
            colors = []
            for polygon in polygons:
                for loop_index in polygon.loop_indices:
                    # A point-domain layer is read per vertex (deviation D-22).
                    index = loops[loop_index].vertex_index if point_domain else loop_index
                    colors.append(tuple(data[index].color))
            out.colors = colors
            out.color_faces = [list(face) for face in normal_faces]
        return out

    # -- envelopes ---------------------------------------------------------------
    def _envelopes(self):
        for frame, obj in self.skinned:
            obj_eval = obj.evaluated_get(self.depsgraph)
            mesh = obj_eval.data
            names = {group.index: group.name for group in obj.vertex_groups}
            weights = {name: [] for name in names.values() if name in self.bone_map}
            for vertex in mesh.vertices:
                for element in vertex.groups:
                    name = names.get(element.group)
                    if name in weights:
                        weights[name].append((vertex.index, element.weight * 100.0))
            for bone_name, bone_frame in self.bone_map.items():
                if bone_name in weights:
                    frame.envelopes.append(xsi.Envelope(bone_frame, weights[bone_name]))
                else:
                    print("XSI Warning: Vertex group not found for bone: %s" % bone_name)


def save(context, filepath, **options):
    """Export to ``filepath``. ``options`` are the export operator's properties."""
    merged = dict(DEFAULT_OPTIONS)
    for key in DEFAULT_OPTIONS:
        if key in options:
            merged[key] = options[key]
    return XSIExporter(context, filepath, merged).run()


def leave_edit_mode(context):
    """Switch to Object Mode so pending Edit Mode changes are written back and
    evaluated meshes have their data. Does nothing in Object Mode."""
    import bpy

    if context.mode == 'OBJECT':
        return
    try:
        bpy.ops.object.mode_set(mode='OBJECT')
    except RuntimeError as exc:
        print(f"[bz2] could not leave {context.mode}: {exc}")
