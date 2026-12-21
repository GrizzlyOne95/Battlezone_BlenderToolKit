# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Blender import of Battlezone II / Combat Commander ``.msh`` files.

Entry point: :func:`load` ``(operator, context, filepath="", **options)``. It
accepts ``operator=None`` (tests and scripts) and returns ``{'FINISHED'}``.

Modes
    LOCAL  one object per node, parented like the node hierarchy; skinned
           blocks become an Armature with a weighted ``<block>_skin`` mesh
           when ``import_skinned_armature`` is on.
    GLOBAL one mesh object built from the first block's own arrays.

With ``rotate_for_yz`` (Rotate Root Frames) the file's Y-up data is converted
by swapping Y and Z (``P``); faces are then re-wound (0, 2, 1) because that swap
mirrors. Animations become slotted Actions (``<block>|<clip>`` for rigid
objects, ``<armature>|<clip>`` for armatures) with LINEAR keys.
"""

import os

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import msh_format

DEFAULT_TEXTURE_EXTENSIONS = ".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2"

DEFAULT_OPTIONS = {
    "import_collection": False,
    "import_mode": "LOCAL",
    "data_from_faces": False,
    "import_mesh_normals": True,
    "import_mesh_vertcolor": True,   # kept for UI parity; creates nothing (decision D-M1)
    "import_mesh_materials": True,
    "import_mesh_uvmap": True,
    "find_textures": False,
    "find_textures_ext": DEFAULT_TEXTURE_EXTENSIONS,
    "auto_convert_dxtbz2": True,
    "convert_pic_textures": True,
    "place_at_cursor": False,
    "rotate_for_yz": True,
    "import_skinned_armature": True,
    "import_animations": False,
    "texture_search_root": None,
}

MAP_ORDER = ("diffuse", "specular", "normal", "emissive", "teamcolor")
MAP_NODE_Y = {"diffuse": 300, "specular": 0, "emissive": -300, "normal": -600, "teamcolor": 600}

_P4 = Matrix((
    (1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0),
    (0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0),
))


def _log(operator, level, message):
    print(f"[bz2 msh] {message}")
    if operator is not None:
        try:
            operator.report({level}, message)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Conversion helpers
# ---------------------------------------------------------------------------


class _Convert:
    def __init__(self, rotate):
        self.rotate = bool(rotate)
        self.C4 = _P4.copy() if self.rotate else Matrix.Identity(4)

    def pos(self, p):
        if self.rotate:
            return (p[0], p[2], p[1])
        return (p[0], p[1], p[2])

    def normal(self, n):
        # Normalised with mathutils (single-precision storage), not in Python
        # doubles: Blender quantises custom split normals into int16 angles
        # relative to each loop's normal space and snaps near-automatic
        # normals to "use auto", so the last bits of the input decide which
        # encoded value is stored.  A zero vector stays zero (Blender auto).
        x, y, z = (n[0], n[2], n[1]) if self.rotate else (n[0], n[1], n[2])
        return tuple(Vector((x, y, z)).normalized())

    def corner_order(self):
        return (0, 2, 1) if self.rotate else (0, 1, 2)

    def matrix(self, rows):
        m = file_matrix(rows)
        if self.rotate:
            return _P4 @ m @ _P4
        return m

    def conjugate(self, m):
        return self.C4 @ m @ self.C4


def file_matrix(rows):
    """``T(m)``: the 4x4 whose columns are right, up, front, posit."""
    return Matrix([tuple(rows[0]), tuple(rows[1]), tuple(rows[2]), tuple(rows[3])]).transposed()


def file_rotation(q):
    """conj(normalise(q)) for a stored (s, x, y, z); zero magnitude -> identity."""
    quat = Quaternion((q[0], q[1], q[2], q[3]))
    if quat.magnitude == 0.0:
        return Quaternion((1.0, 0.0, 0.0, 0.0))
    quat.normalize()
    return quat.conjugated()


def rigid(m):
    loc, rot, _scale = m.decompose()
    return Matrix.Translation(loc) @ rot.to_matrix().to_4x4()


# ---------------------------------------------------------------------------
# Mesh construction (spec section 8)
# ---------------------------------------------------------------------------


def build_mesh(name, positions, triangles, conv, opts, normals=None, uvs=None, materials=None):
    count = len(positions)
    keep = []
    for t, tri in enumerate(triangles):
        a, b, c = tri
        if a == b or b == c or a == c:
            continue
        if not (0 <= a < count and 0 <= b < count and 0 <= c < count):
            continue
        keep.append(t)

    order = conv.corner_order()
    verts = [conv.pos(p) for p in positions]
    faces = [tuple(triangles[t][k] for k in order) for t in keep]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)

    if materials is not None:
        slot_of = {}
        indices = []
        any_material = False
        for t in keep:
            mat = materials[t]
            if mat is None:
                indices.append(0)
                continue
            any_material = True
            slot = slot_of.get(mat.name)
            if slot is None:
                slot = len(mesh.materials)
                mesh.materials.append(mat)
                slot_of[mat.name] = slot
            indices.append(slot)
        if any_material and indices:
            mesh.polygons.foreach_set("material_index", indices)

    if uvs is not None and opts["import_mesh_uvmap"]:
        layer = mesh.uv_layers.new()
        flat = []
        for t in keep:
            corner_uvs = uvs[t]
            for k in order:
                u, v = corner_uvs[k]
                flat.append(u)
                flat.append(1.0 - v)
        if flat:
            layer.data.foreach_set("uv", flat)

    if normals is not None and opts["import_mesh_normals"]:
        try:
            if mesh.polygons:
                mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
            loop_normals = []
            for t in keep:
                corner_normals = normals[t]
                for k in order:
                    loop_normals.append(conv.normal(corner_normals[k]))
            if len(loop_normals) == len(mesh.loops):
                mesh.normals_split_custom_set(loop_normals)
            elif len(loop_normals) == len(mesh.vertices):  # pragma: no cover - unreachable fallback
                mesh.normals_split_custom_set_from_vertices(loop_normals)
        except Exception:
            pass

    mesh.update()
    return mesh


# ---------------------------------------------------------------------------
# Import state
# ---------------------------------------------------------------------------


class _ImportState:
    def __init__(self, operator, context, filepath, opts):
        self.operator = operator
        self.context = context
        self.filepath = filepath
        self.opts = opts
        self.conv = _Convert(opts["rotate_for_yz"])
        self.state_map = {}         # state index -> object (shared by all blocks)
        self.created = []           # created objects in creation order
        self.root_objects = []
        self.material_cache = {}    # key -> material
        self.armatures = []         # (arm_obj, block, bone_names, binds, parent_of)
        self.folder = os.path.dirname(filepath)
        self.search_dirs = _search_dirs(filepath, opts.get("texture_search_root"))
        self.extensions = (opts["find_textures_ext"] or "").casefold().split()
        self.warnings = []

    def warn(self, message):
        self.warnings.append(message)
        print(f"[bz2 msh] {message}")


def _search_dirs(filepath, texture_search_root):
    from . import textures

    builder = getattr(textures, "msh_search_dirs", None)
    if builder is not None:
        return list(builder(filepath, texture_search_root))
    folder = os.path.dirname(filepath)
    dirs = [folder, os.path.join(folder, "bitmaps"), os.path.join(folder, "textures")]
    try:
        prefs_dir = bpy.context.preferences.filepaths.texture_directory
    except AttributeError:
        prefs_dir = ""
    if prefs_dir:
        dirs.append(prefs_dir)
    if texture_search_root:
        dirs.append(texture_search_root)
        dirs.append(os.path.join(texture_search_root, "bitmaps"))
    return dirs


# ---------------------------------------------------------------------------
# Materials and textures (spec section 12)
# ---------------------------------------------------------------------------


def _material_key(material, texture):
    if material is not None and material.name:
        return material.name
    if material is None:
        key = "Default"
    else:
        r, g, b = (max(0, min(255, round(c * 255))) for c in material.diffuse[:3])
        key = f"Solid_{r:02x}{g:02x}{b:02x}"
    if texture is not None:
        key += "_" + texture.name
    return key


def _find(state, ref, extensions, recursive):
    from . import textures

    return textures.find_texture_msh(ref, state.search_dirs, extensions, recursive)


def _resolve_texture(state, texname):
    recursive = bool(state.opts["find_textures"])
    path = _find(state, texname, state.extensions, recursive)
    if path is not None and not os.path.exists(path) and recursive:
        path = _find(state, texname, state.extensions, True)
    return path


def _parse_material_file(path):
    from . import textures

    try:
        return textures.parse_material_file(path)
    except UnicodeDecodeError:
        # Deviation (logged): the original aborts on undecodable bytes. Re-read the file as
        # UTF-8 with replacement characters and parse it with the same rules.
        import io

        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8", errors="replace")
        return _parse_material_text(io.StringIO(text))


def _parse_material_text(handle):
    import re

    section_re = re.compile(r"\s*\[([^\]]*)\]")
    key_re = re.compile(r"\s*(\w+)\s*=\s*(.+)")
    maps = dict.fromkeys(MAP_ORDER, "")
    collecting = False
    for line in handle:
        section = section_re.match(line)
        if section:
            if collecting:
                break
            collecting = section.group(1).lower() == "texture"
            continue
        if collecting:
            match = key_re.match(line)
            if match and match.group(1).lower() in maps:
                maps[match.group(1).lower()] = match.group(2).strip()
    return maps


def _load_image(state, path):
    """Image loading chain (spec 12.6) for an existing resolved path."""
    from bpy_extras.image_utils import load_image

    from . import bcn, dxtbz2, pic

    ext = os.path.splitext(path)[1].lower()
    if ext == ".dxtbz2" and os.path.exists(path) and state.opts["auto_convert_dxtbz2"]:
        dds = dxtbz2.convert_to_dds(path)
        if dds and os.path.exists(dds):
            path, ext = dds, ".dds"
    if ext == ".pic" and os.path.exists(path):
        return pic.load_pic_image(path, bool(state.opts["convert_pic_textures"]))
    image = load_image(path, place_holder=True, check_existing=True)
    if (ext == ".dds" and image is not None and image.packed_file is None
            and tuple(image.size) == (0, 0) and os.path.exists(path)):
        name = image.name
        result = bcn.repair_image(image, path)
        if isinstance(result, bpy.types.Image):
            image = result
        elif result:
            image = bpy.data.images.get(name)
    return image


def _socket(collection, *names):
    for name in names:
        socket = collection.get(name)
        if socket is not None:
            return socket
    return None


def _set_blend_hashed(mat):
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = 'HASHED'
            return
        except Exception:
            pass
    if hasattr(mat, "surface_render_method"):
        try:
            mat.surface_render_method = 'DITHERED'
        except Exception:
            pass


def get_material(state, material, texture):
    key = _material_key(material, texture)
    cached = state.material_cache.get(key)
    if cached is not None:
        return cached
    mat = bpy.data.materials.new(key)
    state.material_cache[key] = mat
    if mat.node_tree is None:
        try:
            mat.use_nodes = True
        except Exception:
            pass
    _set_blend_hashed(mat)
    tree = mat.node_tree
    if tree is None:
        return mat
    nodes = tree.nodes
    links = tree.links
    bsdf = None
    for node in nodes:
        if node.type == 'BSDF_PRINCIPLED':
            bsdf = node
            break
    if bsdf is None:
        return mat
    emission_input = _socket(bsdf.inputs, "Emission Color", "Emission")
    if material is not None:
        d = material.diffuse
        bsdf.inputs["Base Color"].default_value = (d[0], d[1], d[2], 1.0)
        e = material.emissive
        if e[0] != 0.0 or e[1] != 0.0 or e[2] != 0.0:
            if emission_input is not None:
                emission_input.default_value = (e[0], e[1], e[2], 1.0)
            strength = bsdf.inputs.get("Emission Strength")
            if strength is not None:
                strength.default_value = 1.0
    bsdf.inputs["Roughness"].default_value = 0.5

    maps = {}
    if key.lower().endswith(".material"):
        material_path = _find(state, os.path.join(state.folder, key), [".material"],
                              bool(state.opts["find_textures"]))
        if material_path and os.path.exists(material_path):
            maps = dict(_parse_material_file(material_path))
    if texture is not None and not maps.get("diffuse"):
        maps["diffuse"] = texture.name

    for which in MAP_ORDER:
        texname = maps.get(which)
        if not texname:
            continue
        path = _resolve_texture(state, texname)
        if not path or not os.path.exists(path):
            continue
        image = _load_image(state, path)
        if image is None:
            continue
        tex = nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.label = f"{which}: {os.path.basename(path)}"
        tex.location = (-600, MAP_NODE_Y[which])
        if which == "diffuse":
            links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        elif which == "normal":
            image.colorspace_settings.name = 'Non-Color'
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.location = (-300, -600)
            nmap.inputs["Strength"].default_value = 1.0
            links.new(tex.outputs["Color"], nmap.inputs["Color"])
            links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        elif which == "specular":
            image.colorspace_settings.name = 'Non-Color'
            spec = _socket(bsdf.inputs, "Specular Tint", "Specular")
            if spec is not None:
                links.new(tex.outputs["Color"], spec)
            invert = nodes.new("ShaderNodeInvert")
            invert.location = (-300, 0)
            links.new(tex.outputs["Alpha"], invert.inputs["Color"])
            links.new(invert.outputs["Color"], bsdf.inputs["Roughness"])
        elif which == "emissive":
            if emission_input is not None:
                links.new(tex.outputs["Color"], emission_input)
            strength = bsdf.inputs.get("Emission Strength")
            if strength is not None:
                strength.default_value = 1.0
        # teamcolor: node kept unlinked
    return mat


# ---------------------------------------------------------------------------
# Geometry sources
# ---------------------------------------------------------------------------


def _triangles_from_groups(state, groups, indices, label, with_materials):
    """Walk vertex groups over an index array (spec 9.2 step 2)."""
    tris = []
    mats = []
    vs = 0
    istart = 0
    total = len(indices)
    overrun = False
    for group in groups:
        mat = None
        if with_materials:
            mat = get_material(state, group.material, group.texture)
        end = istart + group.index_count
        i = istart
        while i < end:
            if i + 2 >= total:
                # Deviation (logged): the original aborts the whole import on this read.
                overrun = True
                break
            tris.append((vs + indices[i], vs + indices[i + 1], vs + indices[i + 2]))
            mats.append(mat)
            i += 3
        vs += group.vertex_count
        istart = end
    if overrun:
        state.warn(f"{label}: vertex group index ranges run past the index array; extra triangles skipped")
    return tris, mats


def _face_path(state, block, with_materials):
    positions = block.positions
    tris = [tuple(f.verts) for f in block.faces]
    normals = None
    uvs = None
    bad = False
    if block.normals:
        nn = len(block.normals)
        normals = []
        for f in block.faces:
            corner = []
            for i in f.norms:
                if i < nn:
                    corner.append(block.normals[i])
                else:
                    corner.append((0.0, 0.0, 0.0))
                    bad = True
            normals.append(corner)
    if block.uvs:
        nu = len(block.uvs)
        uvs = []
        for f in block.faces:
            corner = []
            for i in f.uvs:
                if i < nu:
                    corner.append(block.uvs[i])
                else:
                    corner.append((0.0, 0.0))
                    bad = True
            uvs.append(corner)
    if bad:
        state.warn(f"{block.name}: face normal/uv indices out of range; zero values used")
    mats = None
    if with_materials and block.buckys:
        bucky_mats = [get_material(state, bd.material, bd.texture) for bd in block.buckys]
        last = len(bucky_mats) - 1
        mats = [bucky_mats[min(f.bucky_index, last)] for f in block.faces]
    return positions, tris, normals, uvs, mats


# ---------------------------------------------------------------------------
# LOCAL mode (spec 9)
# ---------------------------------------------------------------------------


def _node_mesh(state, node):
    tris, mats = _triangles_from_groups(state, node.groups, node.indices, node.name,
                                        bool(state.opts["import_mesh_materials"]))
    verts = node.vertices
    nv = len(verts)
    normals = []
    uvs = []
    for tri in tris:
        normals.append([verts[i][1] if 0 <= i < nv else (0.0, 0.0, 0.0) for i in tri])
        uvs.append([verts[i][2] if 0 <= i < nv else (0.0, 0.0) for i in tri])
    positions = [v[0] for v in verts]
    return build_mesh(node.name, positions, tris, state.conv, state.opts,
                      normals=normals, uvs=uvs, materials=mats)


def _build_hierarchy(state, block):
    objects = {}
    root_obj = None
    for node in msh_format.walk_nodes(block.root):
        data = _node_mesh(state, node) if node.vertices else None
        obj = bpy.data.objects.new(node.name, data)
        obj.matrix_local = state.conv.matrix(node.matrix)
        if node.parent is not None:
            obj.parent = objects[id(node.parent)]
        objects[id(node)] = obj
        state.state_map[node.state_index] = obj
        state.created.append(obj)
        if root_obj is None:
            root_obj = obj
    return root_obj


# ---------------------------------------------------------------------------
# Armature (spec 11)
# ---------------------------------------------------------------------------


def qualifies_for_armature(block, opts):
    return (opts["import_mode"] == "LOCAL"
            and bool(opts["import_skinned_armature"])
            and block.skinned != 0
            and len(block.positions) >= 1
            and len(block.faces) >= 1
            and len(block.vert_to_state) == len(block.positions)
            and len(block.state_matrices) >= 1)


def compute_binds(state, block):
    nodes = list(msh_format.walk_nodes(block.root))
    parent_of = {}
    for node in nodes:
        if node.parent is not None:
            parent_of[node.state_index] = node.parent.state_index
    binds = {}
    singular = []
    for node in nodes:
        i = node.state_index
        bind = None
        if i < len(block.state_matrices):
            try:
                bind = file_matrix(block.state_matrices[i]).inverted()
            except ValueError:
                # Deviation (logged): singular state matrix falls back to the node chain.
                singular.append(i)
                bind = None
        if bind is None:
            local = file_matrix(node.matrix)
            p = parent_of.get(i) if node.parent is not None else None
            if p is not None and p in binds:
                bind = binds[p] @ local
            else:
                bind = local
        binds[i] = bind
    if singular:
        state.warn(f"{block.name}: singular state matrices {sorted(set(singular))}; node matrices used")
    return nodes, parent_of, binds


def _build_armature(state, block, target):
    context = state.context
    conv = state.conv
    nodes, parent_of, binds = compute_binds(state, block)

    arm = bpy.data.armatures.new(block.name)
    arm_obj = bpy.data.objects.new(block.name, arm)
    target.objects.link(arm_obj)
    state.created.append(arm_obj)

    view_layer = context.view_layer
    previous_active = view_layer.objects.active
    if context.mode != 'OBJECT' and previous_active is not None:
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except Exception:
            pass
    view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')
    bone_names = {}
    heads = {}
    try:
        edit_bones = arm.edit_bones
        for node in nodes:
            i = node.state_index
            eb = edit_bones.new(node.name)
            eb.head = (0.0, 0.0, 0.0)
            eb.tail = (0.0, 0.1, 0.0)
            eb.matrix = rigid(conv.conjugate(binds[i]))
            bone_names[i] = eb.name
            heads[i] = eb.head.copy()
        for node in nodes:
            i = node.state_index
            eb = edit_bones[bone_names[i]]
            p = parent_of.get(i)
            if p is not None and p in bone_names:
                eb.parent = edit_bones[bone_names[p]]
                eb.use_connect = False
            head = heads[i]
            distances = []
            for child in node.children:
                d = (heads[child.state_index] - head).length
                if d > 1e-3:
                    distances.append(d)
            eb.length = max(0.02, min(distances)) if distances else 0.05
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
        view_layer.objects.active = previous_active

    # Skin mesh (11.4)
    positions, tris, normals, uvs, mats = _face_path(
        state, block, bool(state.opts["import_mesh_materials"]))
    skin_name = f"{block.name}_skin"
    mesh = build_mesh(skin_name, positions, tris, conv, state.opts,
                      normals=normals, uvs=uvs, materials=mats)
    skin = bpy.data.objects.new(skin_name, mesh)
    skin.parent = arm_obj
    state.created.append(skin)

    groups = {}
    assignments = {}   # group name -> {vertex: weight}, last write wins (REPLACE)
    for v, entries in enumerate(block.vert_to_state):
        for weight, idx in entries:
            name = bone_names.get(idx)
            if name is None or weight <= 0:
                continue
            if name not in groups:
                groups[name] = skin.vertex_groups.new(name=name)
                assignments[name] = {}
            assignments[name][v] = weight
    for name, per_vertex in assignments.items():
        by_weight = {}
        for v, w in per_vertex.items():
            by_weight.setdefault(w, []).append(v)
        vg = groups[name]
        for w, verts in by_weight.items():
            vg.add(verts, w, 'REPLACE')

    mod = skin.modifiers.new(name="Armature", type='ARMATURE')
    mod.object = arm_obj

    for idx in bone_names:
        if idx not in state.state_map:
            state.state_map[idx] = arm_obj
    state.armatures.append((arm_obj, block, bone_names, binds, parent_of))
    return arm_obj


# ---------------------------------------------------------------------------
# GLOBAL mode (spec 10)
# ---------------------------------------------------------------------------


def _build_global(state):
    msh = state.msh
    if not msh.blocks:
        raise msh_format.MshFormatError("MSH file contains no blocks")
    block = msh.blocks[0]
    opts = state.opts
    if block.faces and (opts["data_from_faces"] or not block.indices):
        positions, tris, normals, uvs, mats = _face_path(
            state, block, bool(opts["import_mesh_materials"]))
        mesh = build_mesh(block.name, positions, tris, state.conv, opts,
                          normals=normals, uvs=uvs, materials=mats)
    else:
        tris, _mats = _triangles_from_groups(state, block.groups, block.indices, block.name, False)
        mesh = build_mesh(block.name, block.positions, tris, state.conv, opts)
    obj = bpy.data.objects.new(block.name, mesh)
    state.created.append(obj)
    state.root_objects.append(obj)
    return obj


# ---------------------------------------------------------------------------
# Animation (spec 13)
# ---------------------------------------------------------------------------


def _find_slot(action, name):
    for slot in action.slots:
        if slot.name_display == name:
            return slot
    return None


def _assign(id_owner, action, slot_name, create):
    if id_owner.animation_data is None:
        id_owner.animation_data_create()
    ad = id_owner.animation_data
    ad.action = action
    slot = None if create else _find_slot(action, slot_name)
    if slot is None:
        slot = action.slots.new(id_type='OBJECT', name=slot_name)
    ad.action_slot = slot
    return slot


def _import_rigid_animation(state):
    conv = state.conv
    rest = {}
    for obj in state.state_map.values():
        loc, rot, _scale = obj.matrix_basis.decompose()
        rest[obj.name] = (loc.copy(), rot.copy())

    clips = []          # (action, keyed {obj: set(channels)}, start)
    animated = {}       # obj -> None, insertion ordered
    for block in state.msh.blocks:
        if qualifies_for_armature(block, state.opts):
            continue
        for clip in block.clips:
            action = bpy.data.actions.new(f"{block.name}|{clip.name}")
            action.use_fake_user = True
            keyed = {}
            start = None
            for track in msh_format.merge_tracks(clip):
                obj = state.state_map.get(track.index)
                if obj is None:
                    continue
                _assign(obj, action, obj.name, create=True)
                obj.rotation_mode = 'QUATERNION'
                channels = keyed.setdefault(obj, set())
                animated.setdefault(obj, None)
                for key in track.keys:
                    if start is None or key.frame < start:
                        start = key.frame
                    if key.type in (1, 3):
                        obj.location = conv.pos(key.vect)
                        obj.keyframe_insert("location", frame=key.frame)
                        channels.add("location")
                    if key.type in (2, 3):
                        rot = file_rotation(key.quat)
                        if conv.rotate:
                            rot = (_P4.to_3x3() @ rot.to_matrix() @ _P4.to_3x3()).to_quaternion()
                        obj.rotation_quaternion = rot
                        obj.keyframe_insert("rotation_quaternion", frame=key.frame)
                        channels.add("rotation_quaternion")
            clips.append((action, keyed, start if start is not None else 0.0))

    for action, keyed, start in clips:
        for obj in animated:
            done = keyed.get(obj, set())
            missing = [c for c in ("location", "rotation_quaternion") if c not in done]
            if not missing:
                continue
            obj.rotation_mode = 'QUATERNION'
            _assign(obj, action, obj.name, create=False)
            loc, rot = rest.get(obj.name, (Vector(), Quaternion()))
            obj.location = loc
            obj.rotation_quaternion = rot
            for channel in missing:
                obj.keyframe_insert(channel, frame=start)

    if clips:
        first = clips[0][0]
        for obj in animated:
            _assign(obj, first, obj.name, create=False)


def _sample(keys, frame, interpolate):
    if frame <= keys[0][0]:
        return keys[0][1]
    for (f0, v0), (f1, v1) in zip(keys, keys[1:]):
        if f0 <= frame <= f1:
            factor = 0.0 if f0 == f1 else (frame - f0) / (f1 - f0)
            return interpolate(v0, v1, factor)
    return keys[-1][1]


def _lerp(a, b, t):
    return a.lerp(b, t)


def _slerp(a, b, t):
    return a.slerp(b, t)


def _import_armature_animation(state, arm_obj, block, bone_names, binds, parent_of):
    conv = state.conv
    rest_local = {}
    for i, bind in binds.items():
        p = parent_of.get(i)
        if p is not None and p in binds:
            try:
                rest_local[i] = rigid(binds[p].inverted() @ bind)
            except ValueError:
                rest_local[i] = rigid(bind)
        else:
            rest_local[i] = rigid(bind)

    pose = arm_obj.pose
    first = None
    for clip in block.clips:
        action = bpy.data.actions.new(f"{arm_obj.name}|{clip.name}")
        action.use_fake_user = True
        _assign(arm_obj, action, arm_obj.name, create=True)
        if first is None:
            first = action
        animated = set()
        for track in msh_format.merge_tracks(clip):
            i = track.index
            name = bone_names.get(i)
            if name is None:
                continue
            pb = pose.bones.get(name)
            if pb is None:
                continue
            pb.rotation_mode = 'QUATERNION'
            animated.add(i)
            r0 = rest_local.get(i, Matrix.Identity(4))
            pos_keys = [(k.frame, Vector(k.vect)) for k in track.keys if k.type in (1, 3)]
            rot_keys = [(k.frame, file_rotation(k.quat)) for k in track.keys if k.type in (2, 3)]
            frames = sorted({k.frame for k in track.keys})
            rest_conj_inv = conv.conjugate(r0).inverted()
            r0_t = r0.to_translation()
            r0_r = r0.to_quaternion()
            previous = None
            for f in frames:
                t = _sample(pos_keys, f, _lerp) if pos_keys else r0_t
                r = _sample(rot_keys, f, _slerp) if rot_keys else r0_r
                a = Matrix.Translation(t) @ r.to_matrix().to_4x4()
                basis = rest_conj_inv @ conv.conjugate(a)
                loc, q, _scale = basis.decompose()
                if previous is not None and previous.dot(q) < 0.0:
                    q.negate()
                pb.location = loc
                pb.rotation_quaternion = q
                pb.keyframe_insert("location", frame=f)
                pb.keyframe_insert("rotation_quaternion", frame=f)
                previous = q.copy()
        for i, name in bone_names.items():
            if i in animated:
                continue
            pb = pose.bones.get(name)
            if pb is None:
                continue
            pb.rotation_mode = 'QUATERNION'
            pb.location = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            pb.keyframe_insert("location", frame=0)
            pb.keyframe_insert("rotation_quaternion", frame=0)
    if first is not None:
        _assign(arm_obj, first, arm_obj.name, create=False)


def _iter_fcurves(action):
    layers = getattr(action, "layers", None)
    if layers is not None:
        for layer in layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", ()):
                    yield from bag.fcurves
        return
    yield from getattr(action, "fcurves", ())  # pragma: no cover - pre-4.4 API


def _make_linear(actions):
    for action in actions:
        for fcurve in _iter_fcurves(action):
            for point in fcurve.keyframe_points:
                point.interpolation = 'LINEAR'


# ---------------------------------------------------------------------------
# One import (spec 7)
# ---------------------------------------------------------------------------


def _import_one(operator, context, filepath, opts, as_collection):
    msh = msh_format.read_msh(filepath)
    state = _ImportState(operator, context, filepath, opts)
    state.msh = msh
    scene = context.scene

    if as_collection:
        target = bpy.data.collections.new(os.path.basename(filepath))
        scene.collection.children.link(target)
    else:
        target = scene.collection

    if opts["import_mode"] == "GLOBAL":
        _build_global(state)
    else:
        for block in msh.blocks:
            if qualifies_for_armature(block, opts):
                state.root_objects.append(_build_armature(state, block, target))
            elif block.root is not None:
                state.root_objects.append(_build_hierarchy(state, block))

    if opts["import_animations"]:
        before = set(bpy.data.actions)
        _import_rigid_animation(state)
        for arm_obj, block, bone_names, binds, parent_of in state.armatures:
            _import_armature_animation(state, arm_obj, block, bone_names, binds, parent_of)
        _make_linear([a for a in bpy.data.actions if a not in before])

    if opts["place_at_cursor"]:
        cursor = scene.cursor.location
        for obj in state.root_objects:
            obj.location = obj.location + cursor

    for obj in state.created:
        if target.objects.get(obj.name) is not obj:
            target.objects.link(obj)

    for message in state.warnings:
        _log(operator, 'WARNING', message)
    return state


def _options(options):
    opts = dict(DEFAULT_OPTIONS)
    for key, value in options.items():
        opts[key] = value
    if opts.get("find_textures_ext") is None:
        opts["find_textures_ext"] = ""
    return opts


def load(operator, context, filepath="", **options):
    """Import ``filepath`` (or every path of ``multi_select``). Returns ``{'FINISHED'}``."""
    if context is None:
        context = bpy.context
    multi = list(options.pop("multi_select", None) or [])
    options.pop("files", None)
    opts = _options(options)
    if multi:
        for path in multi:
            if not path.lower().endswith(".msh"):
                # Deviation (logged, quirk 24): non-.msh files of a multi-selection are skipped.
                _log(operator, 'WARNING', f"Skipped non-MSH file in multi-selection: {path}")
                continue
            _import_one(operator, context, path, opts, True)
    else:
        _import_one(operator, context, filepath, opts, bool(opts["import_collection"]))
    return {'FINISHED'}
