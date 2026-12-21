# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""File > Import / Export operators for Battlezone II XSI files.

The import operator accepts an ``.xsi`` file or a Battlezone II ``.pak``
archive; for an archive the dialog lists the XSI assets inside it, extracts
the archive into a cache folder and imports the chosen asset from there
(textures are then searched recursively in the cache).

``register()`` registers both operators and appends :func:`menu_func_import`
and :func:`menu_func_export` to the File menus. The PAK extract operator lives
in :mod:`.pak_ui`.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import pak

IMPORT_MENU_TEXT = "Battlezone II XSI / PAK (.xsi, .pak)"
EXPORT_MENU_TEXT = "Battlezone II XSI (.xsi)"


def _pak_asset_items(self, context):
    return pak.asset_enum_items(self.filepath, ".xsi")


def _is_pak(path):
    return path.lower().endswith(".pak")


class BZTK_OT_bz2_xsi_import(bpy.types.Operator, ImportHelper):
    """Import BZ2 XSI file"""

    bl_idname = "import_scene.bztk_bz2_xsi"
    bl_label = "Import XSI"
    bl_options = {'UNDO', 'PRESET'}

    filename_ext = ".xsi"
    filter_glob: StringProperty(default="*.xsi;*.pak", options={'HIDDEN'})
    directory: StringProperty(subtype='DIR_PATH')

    pak_xsi_path: EnumProperty(
        name="Archive Asset",
        description="XSI asset inside the selected PAK archive",
        items=_pak_asset_items,
    )
    pak_cache_dir: StringProperty(
        name="PAK Cache",
        description="Optional directory used to cache extracted PAK contents",
        subtype='DIR_PATH',
        default="",
    )
    emulate_flags: BoolProperty(
        name="Emulate Flags",
        description="Emulate __2, __h, __c, __e XSI frame flags",
        default=True,
    )
    import_animations: BoolProperty(
        name="Animations",
        description="Import animations",
        default=True,
    )
    import_envelopes: BoolProperty(
        name="Bone Envelopes",
        description="Import bone envelopes",
        default=True,
    )
    import_lights: BoolProperty(
        name="Lights",
        description="Import softimage scene lights",
        default=False,
    )
    import_cameras: BoolProperty(
        name="Cameras",
        description="Import softimage scene cameras",
        default=False,
    )
    import_mesh: BoolProperty(
        name="Mesh",
        description="Import mesh",
        default=True,
    )
    import_mesh_normals: BoolProperty(
        name="Normals",
        description="Import mesh normals",
        default=True,
    )
    import_mesh_materials: BoolProperty(
        name="Materials",
        description="Import mesh face materials",
        default=True,
    )
    import_mesh_uvmap: BoolProperty(
        name="UV Maps",
        description="Import mesh UV texture coordinates",
        default=True,
    )
    import_mesh_vertcolor: BoolProperty(
        name="Vertex Colors",
        description="Import mesh vertex colors",
        default=True,
    )
    find_textures: BoolProperty(
        name="Recursive Image Search",
        description="Search subdirectories for any associated images (Slow for big directories)",
        default=False,
    )
    find_textures_ext: StringProperty(
        name="Formats",
        description=("Additional file extensions to check for (May be very slow when "
                     "combined with Recursive Image Search)"),
        default=".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2",
    )
    convert_pic_textures: BoolProperty(
        name="Convert PIC to PNG",
        description="Decode Softimage PIC textures and save PNG copies next to the source images",
        default=True,
    )
    auto_convert_dxtbz2: BoolProperty(
        name="Auto-convert .dxtbz2",
        description="Automatically strip headers from .dxtbz2 files to create .dds files",
        default=True,
    )
    add_material_overrides: BoolProperty(
        name="Material Custom Properties",
        description=("Adds material values to custom properties, which are used as "
                     "overrides in the XSI exporter"),
        default=True,
    )
    place_at_cursor: BoolProperty(
        name="Place at Cursor",
        description="Imported objects are placed at cursor if enabled, otherwise at world center",
        default=False,
    )
    rotate_for_yz: BoolProperty(
        name="Rotate Root Frames",
        description="Rotate root frames so they match blender's world orientation",
        default=True,
    )
    quat_anims_to_euler: BoolProperty(
        name="Quaternions to Euler",
        description=("For cyclic animations to work (e.g. spinning nav beacon) quaternions "
                     "would need to be exported to euler."),
        default=False,
    )
    remove_negative_rotations: BoolProperty(
        name="Remove Negative Rotations",
        description="Converts negative animation rotation values to positive (e.g. -90 becomes 270)",
        default=False,
    )

    def draw(self, context):
        layout = self.layout

        if _is_pak(self.filepath):
            box = layout.box()
            box.label(text="PAK Asset Selection", icon='PACKAGE')
            box.prop(self, "pak_xsi_path")
            box.prop(self, "pak_cache_dir")
            layout.separator()

        box = layout.box()
        box.prop(self, "emulate_flags")
        box.prop(self, "import_lights", icon='LIGHT_DATA')
        box.prop(self, "import_cameras", icon='CAMERA_DATA')
        box.prop(self, "import_mesh", icon='MESH_DATA')

        box = layout.box()
        for prop, icon in (("import_mesh_normals", 'NORMALS_VERTEX'),
                           ("import_mesh_materials", 'MATERIAL_DATA'),
                           ("import_mesh_uvmap", 'GROUP_UVS'),
                           ("import_mesh_vertcolor", 'GROUP_VCOL')):
            col = box.column()
            col.enabled = self.import_mesh
            col.prop(self, prop, icon=icon)
        col = box.column()
        col.prop(self, "import_animations", icon='ANIM_DATA')
        col = box.column()
        col.enabled = self.import_mesh
        col.prop(self, "import_envelopes", icon='GROUP_VERTEX')
        if self.import_envelopes and self.import_animations:
            box.label(text="Skinned bone animations may require validation.", icon='ERROR')

        textures_enabled = self.import_mesh_materials and self.import_mesh
        box = layout.box()
        col = box.column()
        col.enabled = textures_enabled
        col.prop(self, "find_textures", icon='TEXTURE_DATA')
        for prop in ("find_textures_ext", "convert_pic_textures", "auto_convert_dxtbz2"):
            col = box.column()
            col.enabled = textures_enabled
            col.prop(self, prop)
        layout.separator()

        box = layout.box()
        box.enabled = self.import_animations
        box.prop(self, "quat_anims_to_euler")
        box.prop(self, "remove_negative_rotations")
        layout.separator()

        col = layout.column()
        col.enabled = textures_enabled
        col.prop(self, "add_material_overrides", icon='MATERIAL_DATA')
        layout.prop(self, "place_at_cursor", icon='PIVOT_CURSOR')
        layout.prop(self, "rotate_for_yz", icon='ORIENTATION_GLOBAL')

    def execute(self, context):
        from . import xsi_import

        keywords = self.as_keywords(
            ignore=("filter_glob", "directory", "pak_xsi_path", "pak_cache_dir"))
        if _is_pak(self.filepath):
            asset = self.pak_xsi_path
            if not asset:
                self.report({'ERROR'}, "Select an XSI asset inside the PAK archive")
                return {'CANCELLED'}
            try:
                cache_dir = pak.resolve_cache_dir_text(self.pak_cache_dir, bpy.data.filepath)
                extracted, root = pak.extract_for_import(self.filepath, asset, cache_dir or "")
            except (pak.PakError, OSError, UnicodeDecodeError) as exc:
                self.report({'ERROR'}, f"PAK read failed: {exc}")
                return {'CANCELLED'}
            keywords["filepath"] = extracted
            keywords["find_textures"] = True
            keywords["texture_search_root"] = root
        return xsi_import.load(context, **keywords)


class BZTK_OT_bz2_xsi_export(bpy.types.Operator, ExportHelper):
    """Export BZ2 XSI file"""

    bl_idname = "export_scene.bztk_bz2_xsi"
    bl_label = "Export XSI"
    bl_options = {'UNDO', 'PRESET'}

    filename_ext = ".xsi"
    filter_glob: StringProperty(default="*.xsi", options={'HIDDEN'})
    directory: StringProperty(subtype='DIR_PATH')

    export_mode: EnumProperty(
        name="Export Mode",
        description="Which objects are to be exported",
        items=(
            ('ACTIVE_COLLECTION', "Active Collection",
             "Export objects in active collection", 'OUTLINER_COLLECTION', 1),
            ('SELECTED_OBJECTS', "Only Selected Objects",
             "Export selected objects, including child objects", 'OUTLINER', 2),
        ),
        default='ACTIVE_COLLECTION',
    )
    export_mesh: BoolProperty(
        name="Mesh",
        description="Export mesh data",
        default=True,
    )
    export_mesh_uvmap: BoolProperty(
        name="UV Map",
        description="Export mesh uv map coordinates",
        default=True,
    )
    export_mesh_materials: BoolProperty(
        name="Materials",
        description="Export mesh materials",
        default=True,
    )
    export_mesh_vertcolor: BoolProperty(
        name="Vertex Colors",
        description="Export mesh vertex colors",
        default=True,
    )
    export_envelopes: BoolProperty(
        name="Bone Envelopes",
        description="Export envelopes for bones",
        default=True,
    )
    export_animations: BoolProperty(
        name="Animations",
        description="Export rotation & translation animations",
        default=True,
    )
    zero_root_transforms: BoolProperty(
        name="Reset Root Transforms",
        description="If enabled, root-level objects have default transform matrices",
        default=True,
    )
    generate_empty_mesh: BoolProperty(
        name="Generate Empty Mesh",
        description=("Create a pointer-like mesh for empty objects to visualize their "
                     "direction (e.g. for hardpoints)"),
        default=False,
    )
    generate_bone_mesh: BoolProperty(
        name="Generate Bone Mesh",
        description="Create meshes for bones to visualize bones for debugging purposes",
        default=False,
    )

    def draw(self, context):
        layout = self.layout

        box = layout.box()
        row = box.row()
        row.prop(self, "export_mode", expand=True)
        if self.export_mode == 'ACTIVE_COLLECTION':
            collection = context.view_layer.active_layer_collection.collection
            box.label(text="%s (%d objects)" % (collection.name, len(collection.objects)))
        layout.separator()

        box = layout.box()
        box.prop(self, "export_mesh", icon='MESH_DATA')
        for prop, icon in (("export_mesh_uvmap", 'GROUP_UVS'),
                           ("export_mesh_materials", 'MATERIAL_DATA'),
                           ("export_mesh_vertcolor", 'GROUP_VCOL')):
            col = box.column()
            col.enabled = self.export_mesh
            col.prop(self, prop, icon=icon)
        box.separator()
        box.prop(self, "generate_empty_mesh", icon='EMPTY_DATA')

        box = layout.box()
        box.prop(self, "export_animations", icon='ANIM_DATA')
        col = box.column()
        col.enabled = self.export_mesh
        col.prop(self, "export_envelopes", icon='GROUP_VERTEX')
        box.separator()
        box.prop(self, "generate_bone_mesh", icon='GROUP_BONE')

        layout.separator()
        layout.prop(self, "zero_root_transforms", icon='ORIENTATION_GLOBAL')
        layout.separator()

    def execute(self, context):
        from . import xsi_export

        keywords = self.as_keywords(ignore=("filter_glob", "directory"))
        return xsi_export.save(context, **keywords)


def menu_func_import(self, context):
    self.layout.operator(BZTK_OT_bz2_xsi_import.bl_idname, text=IMPORT_MENU_TEXT)


def menu_func_export(self, context):
    self.layout.operator(BZTK_OT_bz2_xsi_export.bl_idname, text=EXPORT_MENU_TEXT)


_CLASSES = (BZTK_OT_bz2_xsi_import, BZTK_OT_bz2_xsi_export)
_menus_appended = False


def register():
    global _menus_appended
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)
    _menus_appended = True


def unregister():
    global _menus_appended
    if _menus_appended:
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
        bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
        _menus_appended = False
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
