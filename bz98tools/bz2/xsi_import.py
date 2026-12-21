# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II XSI importer (Blender side).

Turns a parsed :class:`xsi_format.Document` into Blender objects: one object
per XSI frame (meshes or Arrows empties), point lights, cameras with a
look-at target, an armature for enveloped (skinned) files, materials with a
small node graph, and Actions for object and skeleton animation.

XSI frames keep XSI's Y-up local space; only root objects (or the armature,
when there is one) receive the root rotation ``C`` that maps XSI (x, y, z) to
Blender (-x, z, y).
"""

import math
import os

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import textures
from . import xsi_format as xsi

NODE_SPACING = 320
BONE_MIN_LENGTH = 1e-4
GLOW_STRENGTH = 7.0
SKELETON_ACTION_NAME = "Skeleton Animations"
TWO_PI = 2.0 * math.pi


def _root_conversion():
    # Built from Euler angles (not typed integers) so the matrix carries the
    # same tiny residues as Blender's own Euler -> matrix conversion.
    return Euler((math.radians(90.0), 0.0, math.radians(180.0)), 'XYZ').to_matrix().to_4x4()


# ---------------------------------------------------------------------------
# Blender version helpers
# ---------------------------------------------------------------------------

def _has_layered_actions(action):
    return hasattr(action, "fcurve_ensure_for_datablock")


def _ensure_fcurve(action, owner, data_path, index):
    if _has_layered_actions(action):
        return action.fcurve_ensure_for_datablock(owner, data_path, index=index)
    fcurves = action.fcurves
    existing = fcurves.find(data_path, index=index)
    if existing is not None:  # legacy path: append like the layered path (D-21)
        return existing
    return fcurves.new(data_path, index=index)


def add_fcurves(owner, action, data_path, keys):
    """Add linear, constant-extrapolated F-Curves for ``keys``
    (a frame-sorted list of (frame, value tuple)) on ``owner``'s action."""
    if not keys:
        return
    width = len(keys[0][1])
    for index in range(width):
        fcurve = _ensure_fcurve(action, owner, data_path, index)
        points = fcurve.keyframe_points
        # The new points are written from index 0, as the original does. On a
        # fresh F-Curve this is the plain case; when a second key block of the
        # same type targets an existing F-Curve (e.g. two Animations naming the
        # same frame), the first points are overwritten and the appended
        # points stay at (0, 0), which update() merges into one key at frame 0.
        points.add(len(keys))
        for offset, (frame, values) in enumerate(keys):
            point = points[offset]
            point.co = (frame, values[index])
            point.interpolation = 'LINEAR'
        fcurve.extrapolation = 'CONSTANT'
        fcurve.update()


def _new_action(owner, name):
    anim_data = owner.animation_data_create()
    action = bpy.data.actions.new(name)
    anim_data.action = action
    return action


def _set_input(node, name, value):
    socket = node.inputs.get(name)
    if socket is not None:
        socket.default_value = value
    return socket


# ---------------------------------------------------------------------------
# Matrices
# ---------------------------------------------------------------------------

def xsi_to_matrix(rows):
    """XSI rows (right, up, front, position) become the matrix columns."""
    return Matrix([list(row) for row in rows]).transposed()


def _norm3(matrix):
    return matrix.to_3x3().normalized()


class _Skeleton:
    """Frame matrices of section 17/18: transforms, bind matrices and
    animated local/world matrices."""

    def __init__(self):
        self._transform = {}
        self._bind = {}
        self._world = {}

    def transform(self, frame):
        matrix = self._transform.get(frame)
        if matrix is None:
            # A frame without a transform matrix is treated as identity (D-09).
            if frame.transform is None:
                matrix = Matrix.Identity(4)
            else:
                matrix = xsi_to_matrix(frame.transform)
            self._transform[frame] = matrix
        return matrix

    def pose_or_transform(self, frame):
        if frame.pose is not None:
            return xsi_to_matrix(frame.pose)
        return self.transform(frame)

    def bind(self, frame):
        matrix = self._bind.get(frame)
        if matrix is None:
            own = self.pose_or_transform(frame)
            if frame.parent is None:
                matrix = own
            else:
                matrix = self.bind(frame.parent) @ own
            self._bind[frame] = matrix
        return matrix

    def local(self, frame, time):
        base = self.transform(frame)
        if time is None:
            return base.copy()
        location = base.to_translation()
        rotation = _norm3(base)
        for block in frame.key_blocks:
            if not block.keys or block.key_type == xsi.KEY_SCALE:
                continue
            keys = sorted(block.keys, key=lambda key: key[0])
            if block.key_type == xsi.KEY_TRANSLATION:
                location = Vector(_sample_linear(keys, time))
            elif block.key_type == xsi.KEY_QUATERNION:
                quat = _sample_quaternion(keys, time)
                rotation = quat.normalized().to_matrix().transposed()
            elif block.key_type == xsi.KEY_EULER:
                rotation = Euler(_sample_linear(keys, time), 'XYZ').to_matrix().transposed()
        return Matrix.Translation(location) @ rotation.to_4x4()

    def world(self, frame, time):
        key = (frame, time)
        matrix = self._world.get(key)
        if matrix is None:
            local = self.local(frame, time)
            if frame.parent is None:
                matrix = local
            else:
                matrix = self.world(frame.parent, time) @ local
            self._world[key] = matrix
        return matrix


def _bracket(keys, time):
    """Return (index0, index1, factor) per the sample() rule of 18.1."""
    if time <= keys[0][0]:
        return 0, 0, 0.0
    for i in range(len(keys) - 1):
        f0 = keys[i][0]
        f1 = keys[i + 1][0]
        if f0 <= time <= f1:
            factor = 0.0 if f1 == f0 else (time - f0) / (f1 - f0)
            return i, i + 1, factor
    last = len(keys) - 1
    return last, last, 0.0


def _sample_linear(keys, time):
    i0, i1, factor = _bracket(keys, time)
    v0 = keys[i0][1]
    if i0 == i1:
        return list(v0)
    v1 = keys[i1][1]
    # Interpolate with mathutils (single precision), as the original does;
    # double-precision arithmetic changes the sixth decimal of re-exported
    # keys on frames that fall between two source keys.
    return list(Vector(v0).lerp(Vector(v1), factor))


def _sample_quaternion(keys, time):
    i0, i1, factor = _bracket(keys, time)
    q0 = Quaternion(keys[i0][1])
    if i0 == i1:
        return q0
    q1 = Quaternion(keys[i1][1])
    return q0.normalized().slerp(q1.normalized(), factor)


# ---------------------------------------------------------------------------
# Frame flags
# ---------------------------------------------------------------------------

def frame_flags(name, emulate):
    if not emulate:
        return ""
    parts = name.split("__")
    flags = parts[-1].casefold() if len(parts) >= 2 else ""
    prefix = name.split("_")[0].casefold()
    if prefix == "flame":
        flags += "IFe"
    elif prefix == "hp":
        flags += "h"
    elif prefix == "tractor":
        flags += "I"
    return flags


# ---------------------------------------------------------------------------
# Importer
# ---------------------------------------------------------------------------

class _TextureState:
    def __init__(self, filepath, options, texture_search_root):
        self.extensions = textures.extension_list(options["find_textures_ext"], "xsi")
        self.dirs = textures.xsi_search_dirs(filepath, texture_search_root)
        self.recursive = options["find_textures"]
        self.convert_pic = options["convert_pic_textures"]
        self.auto_dxtbz2 = options["auto_convert_dxtbz2"]
        self.memo = {}

    def load(self, ref):
        return textures.load_texture_xsi(
            ref, self.dirs, self.extensions, self.recursive,
            convert_pic=self.convert_pic, auto_convert_dxtbz2=self.auto_dxtbz2,
            memo=self.memo)


DEFAULT_OPTIONS = {
    "emulate_flags": True,
    "import_animations": True,
    "import_envelopes": True,
    "import_lights": False,
    "import_cameras": False,
    "import_mesh": True,
    "import_mesh_normals": True,
    "import_mesh_materials": True,
    "import_mesh_uvmap": True,
    "import_mesh_vertcolor": True,
    "find_textures": False,
    "find_textures_ext": textures.DEFAULT_EXTENSIONS,
    "convert_pic_textures": True,
    "auto_convert_dxtbz2": True,
    "add_material_overrides": True,
    "place_at_cursor": False,
    "rotate_for_yz": True,
    "quat_anims_to_euler": False,
    "remove_negative_rotations": False,
}


def skip_patterns(options):
    skip = [xsi.P_JUNK]
    if not options["import_lights"]:
        skip.append(xsi.P_LIGHT)
    if not options["import_cameras"]:
        skip.append(xsi.P_CAMERA)
    if not options["import_animations"]:
        skip.append(xsi.P_ANIMSET)
    if not options["import_envelopes"]:
        skip.append(xsi.P_ENVLIST)
    if options["import_mesh"]:
        if not options["import_mesh_normals"]:
            skip.append(xsi.P_NORMALS)
        if not options["import_mesh_materials"]:
            skip.append(xsi.P_MATLIST)
        if not options["import_mesh_uvmap"]:
            skip.append(xsi.P_UV)
        if not options["import_mesh_vertcolor"]:
            skip.append(xsi.P_VCOLORS)
    else:
        skip.extend((xsi.P_MESH, xsi.P_MATLIST, xsi.P_NORMALS, xsi.P_UV,
                     xsi.P_VCOLORS, xsi.P_ENVLIST))
    return skip


class XSIImporter:
    def __init__(self, context, filepath, options, texture_search_root=None):
        self.context = context
        self.filepath = filepath
        self.opt = options
        self.collection = context.view_layer.active_layer_collection.collection
        self.textures = _TextureState(filepath, options, texture_search_root)
        self.skeleton = _Skeleton()
        self.created = []
        self.roots = []
        self.frame_objects = {}
        self.skinned = []
        self.animated = []
        self.armature = None
        self.bones = {}        # frame -> bone name (walk order)
        self.bone_rest = {}    # frame -> Bone.matrix_local

    # -- helpers ------------------------------------------------------------
    def _new_object(self, name, data):
        obj = bpy.data.objects.new(name, data)
        self.collection.objects.link(obj)
        return obj

    # -- main ---------------------------------------------------------------
    def run(self):
        opt = self.opt
        leave_edit_mode(self.context)
        doc = xsi.read_xsi(self.filepath, skip_patterns(opt))
        self.doc = doc

        for obj in self.context.scene.objects:
            try:
                obj.select_set(False)
            except RuntimeError:
                pass  # object not in the view layer

        if opt["import_lights"]:
            for light in doc.lights:
                self._create_light(light)
        if opt["import_cameras"]:
            for camera in doc.cameras:
                self._create_camera(camera)

        if opt["import_envelopes"] and doc.envelope_count() > 0:
            name = os.path.basename(self.filepath)
            arm_data = bpy.data.armatures.new(name)
            self.armature = self._new_object(name, arm_data)

        for root in doc.frames:
            self._walk(root, None)

        if self.armature is not None:
            self._build_bones()
            for frame, obj in self.skinned:
                obj.parent = self.armature
                obj.matrix_parent_inverse = Matrix.Identity(4)
                obj.matrix_basis = self.skeleton.bind(frame)
            self._pose_skeleton(opt["import_animations"])

        if opt["import_animations"] and doc.animated_frames():
            self._object_animation()

        if self.armature is not None:
            for obj in self.roots:
                obj.parent = self.armature
            self.roots = [self.armature]

        conversion = _root_conversion()
        cursor = self.context.scene.cursor.location.copy()
        for obj in self.roots:
            if opt["rotate_for_yz"]:
                obj.matrix_basis = conversion @ obj.matrix_basis
            if opt["place_at_cursor"]:
                obj.location = obj.location + cursor

        for obj in self.created:
            try:
                obj.select_set(True)
            except RuntimeError:
                pass
        if self.roots:
            self.context.view_layer.objects.active = self.roots[0]
        return {'FINISHED'}

    # -- lights / cameras ---------------------------------------------------
    def _create_light(self, light):
        data = bpy.data.lights.new(light.name, 'POINT')
        data.color = tuple(light.color[:3])
        obj = self._new_object(light.name, data)
        obj.matrix_local = Matrix.Translation(Vector(light.position[:3]))
        self.created.append(obj)
        self.roots.append(obj)

    def _create_camera(self, camera):
        data = bpy.data.cameras.new(camera.name)
        data.clip_start = min(camera.near, camera.far)
        data.clip_end = max(camera.near, camera.far)
        obj = self._new_object(camera.name, data)
        obj.matrix_local = Matrix.Translation(Vector(camera.position[:3]))
        obj.rotation_euler[2] = math.radians(camera.roll)
        target = self._new_object("%s (Look-At Constraint)" % camera.name, None)
        target.matrix_local = Matrix.Translation(Vector(camera.target_position[:3]))
        constraint = obj.constraints.new('DAMPED_TRACK')
        constraint.track_axis = 'TRACK_NEGATIVE_Z'
        constraint.target = target
        self.created.extend((obj, target))
        self.roots.extend((obj, target))

    # -- frames --------------------------------------------------------------
    def _walk(self, frame, parent_obj):
        obj = self._create_frame_object(frame, parent_obj)
        for child in frame.children:
            self._walk(child, obj)

    def _create_frame_object(self, frame, parent_obj):
        opt = self.opt
        flags = frame_flags(frame.name, opt["emulate_flags"])
        mesh = None
        if opt["import_mesh"] and frame.mesh is not None:
            mesh = self._build_mesh(frame, flags)
        obj = self._new_object(frame.name, mesh)
        if parent_obj is not None:
            obj.parent = parent_obj
        obj.matrix_local = self.skeleton.transform(frame)
        self.created.append(obj)
        self.frame_objects[frame] = obj
        if parent_obj is None:
            self.roots.append(obj)
        if mesh is None:
            obj.empty_display_type = 'ARROWS'
            obj.empty_display_size = 0.1
            obj.show_name = True
        if ("h" in flags or "c" in flags) and "I" not in flags:
            obj.display_type = 'WIRE'
        if self.armature is not None and mesh is not None and frame.envelopes:
            for envelope in frame.envelopes:
                if not envelope.weights:
                    continue
                group = obj.vertex_groups.new(name=envelope.bone.name)
                for vertex, weight in envelope.weights:
                    group.add([vertex], weight / 100.0, 'ADD')
            modifier = obj.modifiers.new("Armature", 'ARMATURE')
            modifier.object = self.armature
            self.skinned.append((frame, obj))
        if frame.key_blocks:
            self.animated.append((frame, obj))
        return obj

    # -- meshes ----------------------------------------------------------------
    def _build_mesh(self, frame, flags):
        opt = self.opt
        src = frame.mesh
        name = frame.name
        valid = [i for i, face in enumerate(src.faces)
                 if len(face) >= 3 and len(set(face)) >= 3]
        dropped = len(src.faces) - len(valid)
        if dropped:
            print("XSI Warning: Mesh %r dropped %d degenerate face(s) during import."
                  % (name, dropped))
        face_count = len(src.faces)

        def filtered(items):
            if len(items) == face_count:
                return [items[i] for i in valid]
            return items

        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([tuple(v) for v in src.vertices], [],
                         [src.faces[i] for i in valid])
        mesh.validate(clean_customdata=False)
        mesh.update()

        if opt["import_mesh_normals"] and src.normals:
            self._apply_normals(mesh, src, filtered)

        if opt["import_mesh_materials"]:
            indices, unique = src.unique_materials()
            indices = filtered(indices)
            use_vcol = bool(src.colors)
            emissive = "e" in flags or "g" in flags
            strength = GLOW_STRENGTH if "g" in flags else 1.0
            for i, material in enumerate(unique):
                mesh.materials.append(self._build_material(
                    "%s %d" % (name, i), material, emissive, strength,
                    "2" in flags, use_vcol, "F" in flags))
            polygons = mesh.polygons
            # The original aborts on more entries than polygons; extra
            # entries are ignored here.
            for k, index in enumerate(indices[:len(polygons)]):
                polygons[k].material_index = index

        if opt["import_mesh_uvmap"] and src.uvs:
            layer = mesh.uv_layers.new()
            values = [0.0] * (len(mesh.loops) * 2)
            layer.data.foreach_get("uv", values)
            self._corner_values(values, src.uvs, filtered(src.uv_faces), 2)
            layer.data.foreach_set("uv", values)

        if opt["import_mesh_vertcolor"] and src.colors:
            attributes = getattr(mesh, "color_attributes", None)
            if attributes is not None:
                layer = attributes.new("Col", 'FLOAT_COLOR', 'CORNER')
            else:  # pragma: no cover - pre-3.2 Blender
                layer = mesh.vertex_colors.new(name="Col")
            values = [0.0] * (len(layer.data) * 4)
            layer.data.foreach_get("color", values)
            self._corner_values(values, src.colors, filtered(src.color_faces), 4)
            layer.data.foreach_set("color", values)

        mesh.update()
        return mesh

    @staticmethod
    def _corner_values(values, vectors, faces, width):
        """Write vectors into the flat per-corner ``values`` list in place:
        per face index list when there is one, else vector i -> corner i."""
        loop_count = len(values) // width
        if faces:
            sequence = (index for face in faces for index in face)
        else:
            sequence = iter(range(len(vectors)))
        count = len(vectors)
        loop = 0
        for index in sequence:
            if loop >= loop_count:
                break  # the original aborts on more corners than loops
            if -count <= index < count:
                vec = vectors[index]
                for c in range(min(width, len(vec))):
                    values[loop * width + c] = float(vec[c])
            loop += 1

    def _apply_normals(self, mesh, src, filtered):
        usable = True
        normals = []
        for vec in src.normals:
            if len(vec) < 3:
                usable = False
                break
            comps = (float(vec[0]), float(vec[1]), float(vec[2]))
            if not all(math.isfinite(c) for c in comps):
                usable = False
                break
            normals.append(comps)
        applied = False
        if usable and len(normals) == len(mesh.vertices):
            mesh.normals_split_custom_set_from_vertices(normals)
            applied = True
        elif src.normal_faces:
            try:
                if not usable:
                    raise ValueError("non-finite normals")
                per_loop = [normals[index] for face in filtered(src.normal_faces)
                            for index in face]
                if len(per_loop) == len(mesh.loops):
                    mesh.normals_split_custom_set(per_loop)
                    applied = True
            except Exception:
                applied = False
        if applied and bpy.app.version < (4, 1, 0) and hasattr(mesh, "use_auto_smooth"):
            mesh.use_auto_smooth = True

    # -- materials -------------------------------------------------------------
    def _build_material(self, name, src, emissive, strength, double_sided,
                        use_vcol, ignore_texture):
        mat = bpy.data.materials.new(name)
        if bpy.app.version < (5, 0, 0) or mat.node_tree is None:
            mat.use_nodes = True
        mat.use_backface_culling = not double_sided
        if hasattr(mat, "show_transparent_back"):
            mat.show_transparent_back = double_sided
        elif hasattr(mat, "use_transparency_overlap"):
            mat.use_transparency_overlap = double_sided
        if hasattr(mat, "blend_method"):
            mat.blend_method = 'BLEND'
        else:
            mat.surface_render_method = 'BLENDED'

        diffuse = list(src.diffuse)
        alpha = diffuse[3] if len(diffuse) > 3 else 1.0
        specular = list(src.specular) if len(src.specular) >= 3 else [0.5, 0.5, 0.5]

        tree = mat.node_tree
        nodes = tree.nodes
        links = tree.links
        bsdf = next((n for n in nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
        if bsdf is None:
            bsdf = nodes.new("ShaderNodeBsdfPrincipled")
            bsdf.location = (-200, 100)
            output = next((n for n in nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None)
            if output is None:
                output = nodes.new("ShaderNodeOutputMaterial")
                output.location = (200, 100)
            links.new(bsdf.outputs[0], output.inputs["Surface"])

        base_color = (diffuse[0], diffuse[1], diffuse[2], 1.0)
        _set_input(bsdf, "Base Color", base_color)
        _set_input(bsdf, "Specular IOR Level", 0.5)
        _set_input(bsdf, "Specular Tint", (specular[0], specular[1], specular[2], 1.0))
        _set_input(bsdf, "Alpha", alpha)
        _set_input(bsdf, "Emission Strength", strength)
        emission = tuple(diffuse[:4]) if emissive else (0.0, 0.0, 0.0, 0.0)
        if len(emission) < 4:
            emission = tuple(emission) + (1.0,) * (4 - len(emission))
        _set_input(bsdf, "Emission Color", emission)

        attribute = None
        if use_vcol:
            attribute = nodes.new("ShaderNodeAttribute")
            attribute.attribute_name = "Col"
            attribute.attribute_type = 'GEOMETRY'
            attribute.location = (-2 * NODE_SPACING, NODE_SPACING)

        texture = src.texture
        if isinstance(texture, str) and not ignore_texture:
            base_name = os.path.basename(texture)
            image_node = nodes.new("ShaderNodeTexImage")
            image_node.label = base_name
            image_node.image = self.textures.load(texture)
            image_node.location = (-2 * NODE_SPACING, 0)

            mix = nodes.new("ShaderNodeMixRGB")
            mix.blend_type = 'MULTIPLY'
            mix.inputs["Fac"].default_value = 1.0
            mix.inputs["Color1"].default_value = bsdf.inputs["Base Color"].default_value[:]
            mix.location = (-NODE_SPACING, 0)

            math_node = nodes.new("ShaderNodeMath")
            math_node.operation = 'MINIMUM'
            math_node.inputs[0].default_value = alpha
            math_node.location = (-NODE_SPACING, -NODE_SPACING)

            links.new(image_node.outputs["Alpha"], math_node.inputs[1])
            if attribute is not None:
                links.new(attribute.outputs["Color"], mix.inputs["Color1"])
                links.new(attribute.outputs["Alpha"], math_node.inputs[0])
            links.new(image_node.outputs["Color"], mix.inputs["Color2"])
            links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
            links.new(math_node.outputs["Value"], bsdf.inputs["Alpha"])
            if emissive:
                links.new(mix.outputs["Color"], bsdf.inputs["Emission Color"])
            if base_name[:-4].casefold() == "reflection3":
                _set_input(bsdf, "Metallic", 1.0)
                _set_input(bsdf, "Roughness", 0.0)
        elif attribute is not None:
            links.new(attribute.outputs["Color"], bsdf.inputs["Base Color"])
            links.new(attribute.outputs["Alpha"], bsdf.inputs["Alpha"])
            if emissive:
                links.new(attribute.outputs["Color"], bsdf.inputs["Emission Color"])

        if self.opt["add_material_overrides"]:
            mat["diffuse"] = [float(v) for v in src.diffuse]
            mat["hardness"] = float(src.hardness)
            mat["specular"] = [float(v) for v in src.specular]
            mat["ambient"] = [float(v) for v in src.ambient]
            mat["emissive"] = [float(v) for v in src.emissive]
            mat["shading_type"] = int(src.shading_type)
            if isinstance(texture, str) and texture:
                mat["texture"] = texture
        return mat

    # -- armature ----------------------------------------------------------------
    def _build_bones(self):
        context = self.context
        arm_obj = self.armature
        view_layer = context.view_layer
        active = view_layer.objects.active
        if active is not None and active.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        arm_obj.select_set(True)
        view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode='EDIT')
        edit_bones = arm_obj.data.edit_bones
        for root in self.doc.frames:
            self._walk_bones(root, None, edit_bones)
        bpy.ops.object.mode_set(mode='OBJECT')
        bones = arm_obj.data.bones
        for frame, bone_name in self.bones.items():
            self.bone_rest[frame] = bones[bone_name].matrix_local.copy()

    def _walk_bones(self, frame, parent_bone, edit_bones):
        if frame.is_bone:
            bind = self.skeleton.bind(frame)
            head = bind.to_translation()
            length = 0.0
            if frame.children:
                total = Vector((0.0, 0.0, 0.0))
                for child in frame.children:
                    total += self.skeleton.bind(child).to_translation()
                length = (head - total / len(frame.children)).length
            if length < BONE_MIN_LENGTH:
                length = 0.5 * parent_bone.length if parent_bone is not None else 1.0
            bone = edit_bones.new(frame.name)
            bone.parent = parent_bone
            bone.use_connect = False
            bone.head = (0.0, 0.0, 0.0)
            bone.tail = (0.0, length, 0.0)
            matrix = _norm3(bind).to_4x4()
            matrix.translation = head
            bone.matrix = matrix
            self.bones[frame] = bone.name
            parent_bone = bone
        for child in frame.children:
            self._walk_bones(child, parent_bone, edit_bones)

    def _parent_bone_frame(self, frame):
        parent = frame.parent
        while parent is not None:
            if parent in self.bones:
                return parent
            parent = parent.parent
        return None

    def _pose_matrix(self, frame, time):
        return (self.skeleton.world(frame, time)
                @ self.skeleton.bind(frame).inverted_safe()
                @ self.bone_rest[frame])

    def _bone_basis(self, frame, time):
        rest = self.bone_rest[frame]
        parent = self._parent_bone_frame(frame)
        pose = self._pose_matrix(frame, time)
        if parent is None:
            return rest.inverted_safe() @ pose
        return (rest.inverted_safe() @ self.bone_rest[parent]
                @ self._pose_matrix(parent, time).inverted_safe() @ pose)

    def _pose_skeleton(self, animate):
        arm_obj = self.armature
        action = None
        for frame, bone_name in self.bones.items():
            pose_bone = arm_obj.pose.bones[bone_name]
            pose_bone.rotation_mode = 'QUATERNION'
            times = set()
            if animate:
                node = frame
                while node is not None:
                    for block in node.key_blocks:
                        times.update(key[0] for key in block.keys)
                    node = node.parent
            if not times:
                basis = self._bone_basis(frame, None)
                pose_bone.location = basis.to_translation()
                pose_bone.rotation_quaternion = basis.to_quaternion()
                continue
            if action is None:
                action = _new_action(arm_obj, SKELETON_ACTION_NAME)
            locations = []
            rotations = []
            previous = None
            for time in sorted(times):
                basis = self._bone_basis(frame, time)
                quat = basis.to_quaternion()
                if previous is not None and previous.dot(quat) < 0.0:
                    quat.negate()
                previous = quat
                locations.append((time, tuple(basis.to_translation())))
                rotations.append((time, tuple(quat)))
            path = 'pose.bones["%s"]' % bpy.utils.escape_identifier(bone_name)
            add_fcurves(arm_obj, action, path + ".location", locations)
            add_fcurves(arm_obj, action, path + ".rotation_quaternion", rotations)

    # -- object animation ------------------------------------------------------------
    def _object_animation(self):
        opt = self.opt
        to_euler = opt["quat_anims_to_euler"]
        positive = opt["remove_negative_rotations"]
        for frame, obj in self.animated:
            if frame.parent is None and (opt["rotate_for_yz"] or opt["place_at_cursor"]):
                print("Root-level frame has animation: %r" % (frame.name,))
            action = _new_action(obj, "anim-%s" % frame.name)
            for block in frame.key_blocks:
                key_type = block.key_type
                keys = []
                if key_type == xsi.KEY_QUATERNION:
                    if to_euler:
                        obj.rotation_mode = 'XYZ'
                        key_type = xsi.KEY_EULER
                        for frame_number, values in block.keys:
                            matrix = Quaternion(values).to_matrix().to_4x4().transposed()
                            keys.append((frame_number, tuple(matrix.to_euler('XYZ'))))
                    else:
                        obj.rotation_mode = 'QUATERNION'
                        for frame_number, values in block.keys:
                            matrix = Quaternion(values).to_matrix().to_4x4().transposed()
                            keys.append((frame_number, tuple(matrix.to_quaternion())))
                elif key_type == xsi.KEY_EULER:
                    for frame_number, values in block.keys:
                        matrix = Euler(values, 'XYZ').to_matrix().transposed()
                        keys.append((frame_number, tuple(matrix.to_euler('XYZ'))))
                else:
                    keys = [(frame_number, tuple(values)) for frame_number, values in block.keys]

                if positive and key_type == xsi.KEY_QUATERNION:
                    converted = []
                    for frame_number, values in keys:
                        euler = Quaternion(values).to_euler()
                        euler = Euler([c % TWO_PI for c in euler], 'XYZ')
                        converted.append((frame_number, tuple(euler.to_quaternion())))
                    keys = converted
                elif positive and key_type == xsi.KEY_EULER:
                    keys = [(frame_number, tuple(c % TWO_PI for c in values))
                            for frame_number, values in keys]

                if keys:
                    keys.sort(key=lambda key: key[0])
                    path = {
                        xsi.KEY_QUATERNION: "rotation_quaternion",
                        xsi.KEY_EULER: "rotation_euler",
                        xsi.KEY_TRANSLATION: "location",
                        xsi.KEY_SCALE: "scale",
                    }[key_type]
                    add_fcurves(obj, action, path, keys)

        ranges = [frame.key_range() for frame in self.doc.animated_frames()]
        ranges = [r for r in ranges if r is not None]
        if ranges:
            scene = self.context.scene
            start = min(r[0] for r in ranges)
            end = max(r[1] for r in ranges)
            scene.frame_start = int(start)
            scene.frame_end = int(end)
            scene.frame_current = int(start)


def load(context, filepath, *, texture_search_root=None, **options):
    """Import ``filepath``. ``options`` are the import operator's properties."""
    merged = dict(DEFAULT_OPTIONS)
    for key in DEFAULT_OPTIONS:
        if key in options:
            merged[key] = options[key]
    return XSIImporter(context, filepath, merged, texture_search_root).run()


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
