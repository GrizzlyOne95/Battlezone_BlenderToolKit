# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Canonical JSON description of the current Blender scene, for parity tests.

``dump_scene(path_tokens)`` returns a plain dict (JSON-ready). Floats are
rounded to 1e-5, -0.0 becomes 0.0, datablocks are keyed by name, and lists are
sorted wherever their order carries no meaning. Absolute paths listed in
``path_tokens`` (a list of ``(path, token)``) are replaced by the token, so
dumps made in different scratch folders compare equal.

The dump is black-box: it only looks at Blender data, never at the add-on
that created it.
"""

from __future__ import annotations

import hashlib
import math
import os

import bpy

ROUND = 5


# ---------------------------------------------------------------------------
# value helpers

def rf(x):
    """Round a float to the dump precision, folding -0.0 into 0.0."""
    if isinstance(x, bool) or x is None:
        return x
    if isinstance(x, int):
        return x
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if math.isnan(x):
        return "nan"
    if math.isinf(x):
        return "inf" if x > 0 else "-inf"
    v = round(x, ROUND)
    return 0.0 if v == 0 else v


def vec(v):
    return [rf(c) for c in v]


def mat(m):
    return [vec(row) for row in m]


def value(v):
    """Convert an RNA/IDProperty value into something JSON can hold."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return rf(v)
    if isinstance(v, bpy.types.ID):
        return {"__id__": type(v).__name__, "name": v.name}
    if hasattr(v, "to_dict"):
        try:
            return {k: value(x) for k, x in sorted(v.to_dict().items())}
        except Exception:
            pass
    if hasattr(v, "to_list"):
        try:
            return [value(x) for x in v.to_list()]
        except Exception:
            pass
    if hasattr(v, "keys") and hasattr(v, "__getitem__"):
        try:
            return {str(k): value(v[k]) for k in sorted(v.keys())}
        except Exception:
            pass
    try:
        seq = list(v)
    except TypeError:
        return str(v)
    if seq and hasattr(seq[0], "__len__") and not isinstance(seq[0], str):
        return [value(x) for x in seq]
    return [value(x) for x in seq]


def custom_props(idblock):
    out = {}
    try:
        keys = list(idblock.keys())
    except Exception:
        return out
    for k in sorted(keys):
        if k in ("_RNA_UI",) or k.startswith("cycles"):
            continue
        try:
            v = idblock[k]
        except Exception:
            continue
        out[k] = {"type": type(v).__name__, "value": value(v)}
    return out


def attrs(obj, names):
    out = {}
    for n in names:
        if hasattr(obj, n):
            try:
                out[n] = value(getattr(obj, n))
            except Exception as exc:  # pragma: no cover - defensive
                out[n] = f"<error {type(exc).__name__}>"
    return out


def foreach(coll, prop, width, dtype=float):
    n = len(coll)
    flat = [dtype(0)] * (n * width)
    if n:
        coll.foreach_get(prop, flat)
    if width == 1:
        return [rf(x) if dtype is float else x for x in flat]
    return [[rf(x) if dtype is float else x for x in flat[i * width:(i + 1) * width]]
            for i in range(n)]


# ---------------------------------------------------------------------------
# sections

def dump_collections(scene):
    def walk(coll):
        return {
            "name": coll.name,
            "objects": sorted(o.name for o in coll.objects),
            "children": [walk(c) for c in sorted(coll.children, key=lambda c: c.name)],
            "hide_render": getattr(coll, "hide_render", None),
            "hide_viewport": getattr(coll, "hide_viewport", None),
            "custom_props": custom_props(coll) if coll != scene.collection else {},
        }
    return walk(scene.collection)


OBJECT_ATTRS = (
    "type", "rotation_mode", "hide_viewport", "hide_render", "hide_select",
    "display_type", "show_name", "show_in_front", "show_wire", "empty_display_type",
    "empty_display_size", "parent_type", "parent_bone", "pass_index", "color",
)


def anim_data(idb):
    ad = getattr(idb, "animation_data", None)
    if ad is None:
        return None
    out = {
        "action": ad.action.name if ad.action else None,
        "action_slot": None,
        "nla_tracks": [],
    }
    slot = getattr(ad, "action_slot", None)
    if slot is not None:
        out["action_slot"] = getattr(slot, "identifier", None)
    for tr in ad.nla_tracks:
        out["nla_tracks"].append({
            "name": tr.name,
            "mute": tr.mute,
            "strips": [{
                "name": s.name,
                "action": s.action.name if s.action else None,
                "frame_start": rf(s.frame_start),
                "frame_end": rf(s.frame_end),
            } for s in tr.strips],
        })
    return out


def dump_objects(view_layer):
    out = {}
    for ob in bpy.data.objects:
        d = attrs(ob, OBJECT_ATTRS)
        d["data"] = ob.data.name if ob.data else None
        d["parent"] = ob.parent.name if ob.parent else None
        d["children"] = sorted(c.name for c in ob.children)
        d["matrix_basis"] = mat(ob.matrix_basis)
        d["matrix_local"] = mat(ob.matrix_local)
        d["matrix_world"] = mat(ob.matrix_world)
        d["matrix_parent_inverse"] = mat(ob.matrix_parent_inverse)
        d["location"] = vec(ob.location)
        d["rotation_euler"] = vec(ob.rotation_euler)
        d["rotation_quaternion"] = vec(ob.rotation_quaternion)
        d["scale"] = vec(ob.scale)
        try:
            d["hide_get"] = ob.hide_get(view_layer=view_layer)
            d["select_get"] = ob.select_get(view_layer=view_layer)
        except Exception:
            d["hide_get"] = d["select_get"] = None
        d["custom_props"] = custom_props(ob)
        d["collections"] = sorted(c.name for c in ob.users_collection)
        d["vertex_groups"] = [vg.name for vg in ob.vertex_groups]
        d["modifiers"] = [dict(attrs(m, ("name", "type", "use_vertex_groups",
                                         "use_bone_envelopes", "use_deform_preserve_volume",
                                         "show_viewport", "show_render")),
                               object=(m.object.name if getattr(m, "object", None) else None))
                          for m in ob.modifiers]
        d["constraints"] = [dict(attrs(c, ("name", "type", "track_axis", "up_axis",
                                           "subtarget", "influence")),
                                 target=(c.target.name if getattr(c, "target", None) else None))
                            for c in ob.constraints]
        d["animation_data"] = anim_data(ob)
        d["material_slots"] = [[s.material.name if s.material else None, s.link]
                               for s in ob.material_slots]
        if ob.type == "MESH" and ob.vertex_groups:
            d["weights"] = vertex_weights(ob)
        if ob.type == "ARMATURE" and ob.pose:
            d["pose_bones"] = {pb.name: {
                "rotation_mode": pb.rotation_mode,
                "location": vec(pb.location),
                "rotation_quaternion": vec(pb.rotation_quaternion),
                "rotation_euler": vec(pb.rotation_euler),
                "scale": vec(pb.scale),
                "matrix_basis": mat(pb.matrix_basis),
                "custom_props": custom_props(pb),
                "constraints": [c.type for c in pb.constraints],
            } for pb in ob.pose.bones}
        out[ob.name] = d
    return out


def vertex_weights(ob):
    names = {vg.index: vg.name for vg in ob.vertex_groups}
    groups = {vg.name: [] for vg in ob.vertex_groups}
    me = ob.data
    for v in me.vertices:
        for g in v.groups:
            nm = names.get(g.group)
            if nm is not None:
                groups[nm].append([v.index, rf(g.weight)])
    return groups


def dump_meshes():
    out = {}
    for me in bpy.data.meshes:
        d = {}
        d["users"] = me.users
        d["vertices"] = foreach(me.vertices, "co", 3)
        d["edges"] = sorted(sorted(e) for e in foreach(me.edges, "vertices", 2, int))
        starts = foreach(me.polygons, "loop_start", 1, int)
        totals = foreach(me.polygons, "loop_total", 1, int)
        lv = foreach(me.loops, "vertex_index", 1, int)
        d["polygons"] = [lv[s:s + t] for s, t in zip(starts, totals)]
        d["loop_count"] = len(me.loops)
        d["material_index"] = foreach(me.polygons, "material_index", 1, int)
        d["use_smooth"] = [bool(x) for x in foreach(me.polygons, "use_smooth", 1, int)]
        d["materials"] = [m.name if m else None for m in me.materials]
        d["has_custom_normals"] = bool(getattr(me, "has_custom_normals", False))
        cn = getattr(me, "corner_normals", None)
        if cn is not None:
            d["corner_normals"] = foreach(cn, "vector", 3)
        else:  # Blender < 4.1
            try:
                me.calc_normals_split()
            except Exception:
                pass
            d["corner_normals"] = foreach(me.loops, "normal", 3)
        d["uv_layers"] = {}
        for uv in me.uv_layers:
            d["uv_layers"][uv.name] = {
                "active": uv.active,
                "active_render": uv.active_render,
                "data": foreach(uv.data, "uv", 2),
            }
        d["uv_layer_order"] = [uv.name for uv in me.uv_layers]
        d["color_attributes"] = {}
        for ca in getattr(me, "color_attributes", []):
            d["color_attributes"][ca.name] = {
                "domain": ca.domain,
                "data_type": ca.data_type,
                "data": foreach(ca.data, "color", 4),
            }
        try:
            d["active_color"] = me.color_attributes.active_color_name
            d["default_color"] = me.color_attributes.default_color_name
        except Exception:
            pass
        d["attributes"] = sorted([a.name, a.domain, a.data_type]
                                 for a in me.attributes if not a.name.startswith("."))
        sharp = me.attributes.get("sharp_edge")
        if sharp is not None and sharp.domain == "EDGE":
            flags = foreach(sharp.data, "value", 1, int)
            ev = foreach(me.edges, "vertices", 2, int)
            d["sharp_edges"] = sorted(sorted(e) for e, f in zip(ev, flags) if f)
        if me.shape_keys:
            d["shape_keys"] = {kb.name: {
                "relative_key": kb.relative_key.name,
                "value": rf(kb.value),
                "data": foreach(kb.data, "co", 3),
            } for kb in me.shape_keys.key_blocks}
        d["custom_props"] = custom_props(me)
        out[me.name] = d
    return out


def dump_armatures():
    out = {}
    roll_from = getattr(bpy.types.Bone, "AxisRollFromMatrix", None)
    for arm in bpy.data.armatures:
        bones = {}
        for b in arm.bones:
            roll = None
            if roll_from is not None:
                try:
                    roll = rf(roll_from(b.matrix_local.to_3x3())[1])
                except Exception:
                    roll = None
            bones[b.name] = {
                "parent": b.parent.name if b.parent else None,
                "head_local": vec(b.head_local),
                "tail_local": vec(b.tail_local),
                "length": rf(b.length),
                "roll": roll,
                "matrix_local": mat(b.matrix_local),
                "use_deform": b.use_deform,
                "use_connect": b.use_connect,
                "use_inherit_rotation": b.use_inherit_rotation,
                "inherit_scale": getattr(b, "inherit_scale", None),
                "use_local_location": b.use_local_location,
                "envelope_distance": rf(b.envelope_distance),
                "custom_props": custom_props(b),
                "collections": sorted(c.name for c in getattr(b, "collections", [])),
            }
        out[arm.name] = {
            "bones": bones,
            "display_type": arm.display_type,
            "pose_position": arm.pose_position,
            "custom_props": custom_props(arm),
            "animation_data": anim_data(arm),
        }
    return out


MATERIAL_ATTRS = (
    "diffuse_color", "metallic", "roughness", "specular_intensity", "specular_color",
    "blend_method", "surface_render_method", "use_backface_culling",
    "use_transparency_overlap", "show_transparent_back", "alpha_threshold",
    "use_screen_refraction", "pass_index", "use_nodes", "use_fake_user",
)

NODE_ATTRS = (
    "interpolation", "projection", "extension", "blend_type", "operation", "data_type",
    "attribute_name", "attribute_type", "use_clamp", "distribution", "subsurface_method",
    "space", "uv_map", "layer_name", "convert_from", "convert_to", "vector_type",
    "clamp_factor", "factor_mode", "mute", "hide",
)


def socket_value(sock):
    if not hasattr(sock, "default_value"):
        return None
    try:
        return value(sock.default_value)
    except Exception:
        return None


def dump_node_tree(nt):
    if nt is None:
        return None
    nodes = {}
    for n in nt.nodes:
        nd = {
            "bl_idname": n.bl_idname,
            "label": n.label,
            "location": vec(n.location),
            "parent": n.parent.name if n.parent else None,
        }
        nd.update(attrs(n, NODE_ATTRS))
        img = getattr(n, "image", None)
        if img is not None:
            nd["image"] = img.name
        if getattr(n, "node_tree", None) is not None:
            nd["node_tree"] = n.node_tree.name
        nd["inputs"] = {}
        for s in n.inputs:
            key = s.identifier
            nd["inputs"][key] = {"linked": s.is_linked, "value": socket_value(s)}
            if not s.enabled:
                nd["inputs"][key]["enabled"] = False
        nd["outputs"] = {s.identifier: socket_value(s) for s in n.outputs
                         if n.bl_idname in ("ShaderNodeValue", "ShaderNodeRGB")}
        nodes[n.name] = nd
    links = sorted([lk.from_node.name, lk.from_socket.identifier,
                    lk.to_node.name, lk.to_socket.identifier]
                   for lk in nt.links)
    # Name-independent signature: node types on both sides of each link.
    link_types = sorted([lk.from_node.bl_idname, lk.from_socket.identifier,
                         lk.to_node.bl_idname, lk.to_socket.identifier]
                        for lk in nt.links)
    return {"nodes": nodes, "links": links, "link_types": link_types}


def dump_materials():
    out = {}
    for m in bpy.data.materials:
        d = attrs(m, MATERIAL_ATTRS)
        d["users"] = m.users
        d["custom_props"] = custom_props(m)
        d["node_tree"] = dump_node_tree(m.node_tree) if m.node_tree else None
        d["animation_data"] = anim_data(m)
        out[m.name] = d
    return out


def pixel_info(img):
    try:
        w, h = img.size[0], img.size[1]
    except Exception:
        return {"size": None}
    info = {"size": [w, h]}
    if not w or not h:
        return info
    try:
        import numpy as np
        arr = np.empty(w * h * img.channels, dtype=np.float32)
        img.pixels.foreach_get(arr)
        q = np.clip(np.round(arr * 255.0), 0, 255).astype(np.uint8)
        info["channels"] = img.channels
        info["pixel_sha1"] = hashlib.sha1(q.tobytes()).hexdigest()
        info["channel_means"] = [rf(round(float(x), 3))
                                 for x in arr.reshape(-1, img.channels).mean(axis=0)]
    except Exception as exc:
        info["pixel_error"] = type(exc).__name__
    return info


def dump_images():
    out = {}
    for img in bpy.data.images:
        if img.type in ("RENDER_RESULT", "COMPOSITING"):
            continue
        d = attrs(img, ("filepath", "filepath_raw", "source", "type", "alpha_mode",
                        "file_format", "use_half_precision", "use_generated_float",
                        "use_fake_user"))
        d["packed"] = img.packed_file is not None or len(getattr(img, "packed_files", [])) > 0
        try:
            d["colorspace"] = img.colorspace_settings.name
        except Exception:
            pass
        d["has_data"] = bool(getattr(img, "has_data", False))
        d["custom_props"] = custom_props(img)
        d.update(pixel_info(img))
        d["users"] = img.users
        out[img.name] = d
    return out


def iter_channelbags(action):
    """Yield (slot_identifier or None, fcurves) for layered and legacy actions."""
    layers = getattr(action, "layers", None)
    seen = False
    if layers is not None:
        for layer in layers:
            for strip in layer.strips:
                for cb in getattr(strip, "channelbags", []):
                    seen = True
                    ident = cb.slot.identifier if getattr(cb, "slot", None) else None
                    yield ident, cb.fcurves
    if not seen and hasattr(action, "fcurves"):
        try:
            yield None, action.fcurves
        except Exception:
            return


def dump_fcurve(fc):
    kps = fc.keyframe_points
    co = foreach(kps, "co", 2)
    interp = [k.interpolation for k in kps]
    d = {
        "group": fc.group.name if fc.group else None,
        "extrapolation": fc.extrapolation,
        "count": len(kps),
        "co": co,
        "interpolation": interp[0] if interp and all(i == interp[0] for i in interp) else interp,
        "handle_types": sorted({(k.handle_left_type, k.handle_right_type) for k in kps}),
        "modifiers": [m.type for m in fc.modifiers],
        "mute": fc.mute,
    }
    return d


def dump_actions():
    out = {}
    for act in bpy.data.actions:
        d = {
            "frame_range": vec(act.frame_range),
            "use_frame_range": getattr(act, "use_frame_range", None),
            "use_cyclic": getattr(act, "use_cyclic", None),
            "use_fake_user": act.use_fake_user,
            "users": act.users,
            "custom_props": custom_props(act),
            "slots": [],
            "layers": [],
            "fcurves": {},
        }
        for s in getattr(act, "slots", []):
            d["slots"].append({"identifier": s.identifier,
                               "name_display": getattr(s, "name_display", None),
                               "target_id_type": getattr(s, "target_id_type", None)})
        for layer in getattr(act, "layers", []):
            d["layers"].append({"name": layer.name,
                                "strips": [getattr(st, "type", "") for st in layer.strips]})
        for ident, fcurves in iter_channelbags(act):
            for fc in fcurves:
                key = f"{ident or ''}|{fc.data_path}[{fc.array_index}]"
                d["fcurves"][key] = dump_fcurve(fc)
        out[act.name] = d
    return out


def dump_lights():
    out = {}
    for lt in bpy.data.lights:
        d = attrs(lt, ("type", "color", "energy", "shadow_soft_size", "use_shadow",
                       "spot_size", "spot_blend", "show_cone", "distance",
                       "cutoff_distance", "specular_factor", "diffuse_factor"))
        d["custom_props"] = custom_props(lt)
        d["animation_data"] = anim_data(lt)
        out[lt.name] = d
    return out


def dump_cameras():
    out = {}
    for cam in bpy.data.cameras:
        d = attrs(cam, ("type", "lens", "lens_unit", "angle", "angle_x", "angle_y",
                        "sensor_width", "sensor_height", "sensor_fit", "clip_start",
                        "clip_end", "ortho_scale", "shift_x", "shift_y"))
        d["custom_props"] = custom_props(cam)
        d["animation_data"] = anim_data(cam)
        out[cam.name] = d
    return out


def dump_scene_settings(scene, view_layer):
    r = scene.render
    active = view_layer.objects.active
    return {
        "name": scene.name,
        "fps": r.fps,
        "fps_base": rf(r.fps_base),
        "frame_start": scene.frame_start,
        "frame_end": scene.frame_end,
        "frame_current": scene.frame_current,
        "frame_step": scene.frame_step,
        "cursor_location": vec(scene.cursor.location),
        "unit_system": scene.unit_settings.system,
        "unit_scale": rf(scene.unit_settings.scale_length),
        "active_object": active.name if active else None,
        "selected_objects": sorted(o.name for o in view_layer.objects if o.select_get()),
        "active_collection": view_layer.active_layer_collection.collection.name,
        "custom_props": custom_props(scene),
    }


def counts():
    names = ("objects", "meshes", "materials", "images", "actions", "armatures", "lights",
             "cameras", "collections", "node_groups", "textures", "curves", "worlds", "texts")
    return {n: len(getattr(bpy.data, n)) for n in names if hasattr(bpy.data, n)}


# ---------------------------------------------------------------------------
# evaluated state

def evaluated_state(scene, view_layer):
    """World-space evaluated vertices, object matrices and pose bone matrices.

    Frames ("frame:<f>"): the scene's current frame plus start / middle / end
    of every action assigned to an object (all assigned actions play together).
    An action not assigned anywhere ("action:<name>@<f>") is temporarily
    assigned, with its slot, to the object its slot identifier names.
    """
    out = {}

    def sample(label):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        frame = {"meshes": {}, "matrix_world": {}, "pose": {}}
        for ob in scene.objects:
            frame["matrix_world"][ob.name] = mat(ob.matrix_world)
            if ob.type == "MESH":
                ev = ob.evaluated_get(depsgraph)
                try:
                    me = ev.to_mesh()
                except Exception:
                    continue
                mw = ev.matrix_world
                frame["meshes"][ob.name] = [vec(mw @ v.co) for v in me.vertices]
                ev.to_mesh_clear()
            elif ob.type == "ARMATURE" and ob.pose:
                frame["pose"][ob.name] = {pb.name: mat(ob.matrix_world @ pb.matrix)
                                          for pb in ob.pose.bones}
        out[label] = frame

    def frames_for(rng):
        a, b = rng
        mid = (a + b) / 2.0
        return sorted({rf(a), rf(mid), rf(b)})

    def set_frame(f):
        whole = int(math.floor(f))
        scene.frame_set(whole, subframe=f - whole)
        view_layer.update()

    original_frame = scene.frame_current
    sample(f"frame:{rf(float(original_frame))}")

    assigned = set()
    frames = set()
    for ob in scene.objects:
        ad = ob.animation_data
        if ad and ad.action:
            assigned.add(ad.action.name)
            frames.update(frames_for(tuple(ad.action.frame_range)))
    for f in sorted(frames):
        if f == rf(float(original_frame)):
            continue
        set_frame(f)
        sample(f"frame:{f}")

    # Actions not assigned to anything: evaluate each on its own, assigned
    # temporarily to the objects its slots name.
    for act in sorted(bpy.data.actions, key=lambda a: a.name):
        if act.name in assigned:
            continue
        temp = []
        for s in getattr(act, "slots", []):
            ident = s.identifier
            if ident.startswith("OB") and ident[2:] in scene.objects:
                ob = scene.objects[ident[2:]]
                if ob.animation_data is None:
                    ob.animation_data_create()
                prev = (ob.animation_data.action, getattr(ob.animation_data, "action_slot", None))
                try:
                    ob.animation_data.action = act
                    if hasattr(ob.animation_data, "action_slot"):
                        ob.animation_data.action_slot = s
                except Exception:
                    continue
                temp.append((ob, prev))
        if not temp:
            continue
        for f in frames_for(tuple(act.frame_range)):
            set_frame(f)
            sample(f"action:{act.name}@{f}")
        for ob, (prev_act, prev_slot) in temp:
            try:
                ob.animation_data.action = prev_act
                if prev_slot is not None and hasattr(ob.animation_data, "action_slot"):
                    ob.animation_data.action_slot = prev_slot
            except Exception:
                pass
    set_frame(original_frame)
    return out


# ---------------------------------------------------------------------------
# path normalisation

def _variants(path):
    out = set()
    for p in (path, os.path.normpath(path), os.path.realpath(path)):
        p = p.rstrip("/\\")
        if p:
            out.add(p)
            out.add(p.replace("\\", "/"))
            out.add(p.replace("/", "\\"))
    return sorted(out, key=len, reverse=True)


def normalise_paths(data, path_tokens):
    pairs = []
    for path, token in path_tokens:
        if path:
            for v in _variants(path):
                pairs.append((v, token))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)

    def fix(s):
        for p, tok in pairs:
            if p in s:
                s = s.replace(p, tok)
        return s

    def walk(x):
        if isinstance(x, str):
            return fix(x)
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {fix(k): walk(v) for k, v in x.items()}
        return x
    return walk(data)


# ---------------------------------------------------------------------------

def dump_scene(path_tokens=(), evaluate=True):
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    view_layer.update()
    data = {
        "counts": counts(),
        "scene": dump_scene_settings(scene, view_layer),
        "collections": dump_collections(scene),
        "objects": dump_objects(view_layer),
        "meshes": dump_meshes(),
        "armatures": dump_armatures(),
        "materials": dump_materials(),
        "images": dump_images(),
        "actions": dump_actions(),
        "lights": dump_lights(),
        "cameras": dump_cameras(),
    }
    if evaluate:
        try:
            data["evaluated"] = evaluated_state(scene, view_layer)
        except Exception as exc:
            data["evaluated"] = {"error": f"{type(exc).__name__}: {exc}"}
    return normalise_paths(data, list(path_tokens))
