# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""File > Import operator for Battlezone II ``.msh`` files and ``.pak`` archives.

The operator accepts a single ``.msh``, a multi-selection of files (each imported
into its own collection) or a ``.pak`` archive, from which one ``.msh`` asset is
picked in the dialog and imported from the extraction cache. The heavy modules
(parser, importer, PAK reader) are imported lazily.
"""

import os

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ImportHelper

DEFAULT_TEXTURE_EXTENSIONS = ".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2"

_ENUM_STATE = {"key": None, "items": [("", "Select a .pak file", "")]}


def _pak_asset_items(self, context):
    """Dynamic items of ``pak_msh_path`` (cached per PAK path + mtime, decision D-S3)."""
    filepath = getattr(self, "filepath", "") or ""
    from . import pak

    helper = getattr(pak, "asset_enum_items", None)
    if helper is not None:
        return helper(filepath, ".msh")
    if (not filepath or not filepath.lower().endswith(".pak")
            or not os.path.exists(filepath)):
        _ENUM_STATE["key"] = None
        _ENUM_STATE["items"] = [("", "Select a .pak file", "")]
        return _ENUM_STATE["items"]
    try:
        key = (filepath, os.path.getmtime(filepath))
    except OSError as exc:
        _ENUM_STATE["key"] = None
        _ENUM_STATE["items"] = [("", f"PAK read failed: {exc}", "")]
        return _ENUM_STATE["items"]
    if _ENUM_STATE["key"] == key:
        return _ENUM_STATE["items"]
    try:
        paths = pak.PakArchive(filepath).list_paths(".msh")
        items = [(p, p, "") for p in paths] or [("", "No .msh assets in archive", "")]
    except Exception as exc:
        items = [("", f"PAK read failed: {exc}", "")]
    _ENUM_STATE["key"] = key
    _ENUM_STATE["items"] = items
    return items


def _extract_pak_asset(pak_path, asset_path, cache_dir_text):
    """Returns (extracted file, cache root) for the PAK import flow (spec 14.1)."""
    from . import pak

    helper = getattr(pak, "extract_for_import", None)
    if helper is not None:
        return helper(pak_path, asset_path, cache_dir_text)
    cache_dir = (cache_dir_text or "").strip() or None
    root = pak.ensure_extracted(pak_path, cache_dir)
    archive = pak.PakArchive(pak_path)
    return archive.extract(asset_path, root, overwrite=False), root


class BZTK_OT_bz2_msh_import(Operator, ImportHelper):
    """Import BZ2 MSH file"""

    bl_idname = "import_scene.bztk_bz2_msh"
    bl_label = "Import MSH"
    bl_options = {'UNDO', 'PRESET'}

    DEFAULT_TEXTURE_EXTENSIONS = DEFAULT_TEXTURE_EXTENSIONS

    filename_ext = ".msh"
    filter_glob: StringProperty(default="*.msh;*.pak", options={'HIDDEN'})
    directory: StringProperty(subtype='DIR_PATH')
    files: CollectionProperty(name="File Path", type=OperatorFileListElement)

    pak_msh_path: EnumProperty(
        name="Archive Asset",
        description="MSH asset inside the selected PAK archive",
        items=_pak_asset_items,
    )
    pak_cache_dir: StringProperty(
        name="PAK Cache",
        description="Optional directory used to cache extracted PAK contents",
        default="",
        subtype='DIR_PATH',
    )
    import_collection: BoolProperty(
        name="Create Collection",
        description="Import into collection",
        default=False,
    )
    import_mode: EnumProperty(
        name="Import Mode",
        description="Each import mode has a compromise.",
        items=(
            ('GLOBAL', "Global Mesh", "Import the global mesh"),
            ('LOCAL', "Local Meshes", "Import local meshes (with object hierarchy)"),
        ),
        default='LOCAL',
    )
    data_from_faces: BoolProperty(
        name="Data from faces",
        description="Import mesh data from loop indices instead of raw block data",
        default=False,
    )
    import_mesh_normals: BoolProperty(
        name="Normals",
        description="Import mesh normals",
        default=True,
    )
    import_mesh_vertcolor: BoolProperty(
        name="Vertex Colors",
        description="Import mesh vertex colors",
        default=True,
    )
    import_mesh_materials: BoolProperty(
        name="Materials",
        description="Import mesh face materials",
        default=True,
    )
    import_mesh_uvmap: BoolProperty(
        name="UV Maps",
        description="Import mesh texture coordinates",
        default=True,
    )
    find_textures: BoolProperty(
        name="Recursive Image Search",
        description="Search subdirectories for any associated images (Slow for big directories)",
        default=False,
    )
    find_textures_ext: StringProperty(
        name="Formats",
        description="Additional file extensions to check for",
        default=DEFAULT_TEXTURE_EXTENSIONS,
    )
    auto_convert_dxtbz2: BoolProperty(
        name="Auto-convert .dxtbz2",
        description="Automatically strip headers from .dxtbz2 files to create .dds files",
        default=True,
    )
    convert_pic_textures: BoolProperty(
        name="Convert PIC to PNG",
        description="Decode Softimage PIC textures and save PNG copies next to the source images",
        default=True,
    )
    place_at_cursor: BoolProperty(
        name="Place at Cursor",
        description="Imported objects are placed at cursor if enabled, otherwise at center",
        default=False,
    )
    rotate_for_yz: BoolProperty(
        name="Rotate Root Frames",
        description="Rotate root frames so they match blender's world orientation",
        default=True,
    )
    import_skinned_armature: BoolProperty(
        name="Skinned as Armature",
        description=("Import skinned models (characters, walkers) as an Armature with a "
                     "weighted mesh instead of rigid node objects"),
        default=True,
    )
    import_animations: BoolProperty(
        name="Import Animations",
        description="Import object transform animations from MSH (if present)",
        default=False,
    )

    def _is_pak(self):
        return (self.filepath or "").lower().endswith(".pak")

    def _multi_select(self):
        directory = self.directory or ""
        paths = []
        for item in self.files:
            path = os.path.join(directory, item.name)
            if item.name and os.path.isfile(path):
                paths.append(path)
        return paths if len(paths) >= 2 else []

    def draw(self, context):
        layout = self.layout
        if self._is_pak():
            box = layout.box()
            box.label(text="PAK Asset Selection", icon='PACKAGE')
            box.prop(self, "pak_msh_path")
            box.prop(self, "pak_cache_dir")
            layout.separator()

        layout.row().prop(self, "import_mode", expand=True)
        if self.import_mode == 'GLOBAL':
            layout.prop(self, "data_from_faces")

        multi = self._multi_select()
        if multi:
            layout.label(text=f"{len(multi)} files will be imported as collections.")
        else:
            layout.prop(self, "import_collection", icon='COLLECTION_NEW')
        layout.separator()

        box = layout.box()
        box.label(text="Mesh Data", icon='MESH_DATA')
        col = box.column()
        col.prop(self, "import_mesh_normals", icon='NORMALS_VERTEX')
        col.prop(self, "import_mesh_vertcolor", icon='GROUP_VCOL')
        col.prop(self, "import_mesh_materials", icon='MATERIAL_DATA')
        col.prop(self, "import_mesh_uvmap", icon='GROUP_UVS')
        layout.separator()

        box = layout.box()
        box.label(text="Texture Settings", icon='TEXTURE_DATA')
        col = box.column()
        col.enabled = self.import_mesh_materials
        col.prop(self, "find_textures", icon='TEXTURE_DATA')
        col.prop(self, "find_textures_ext")
        col.prop(self, "convert_pic_textures", icon='FILE_IMAGE')
        col.prop(self, "auto_convert_dxtbz2", icon='FILE_REFRESH')
        layout.separator()

        box = layout.box()
        box.label(text="Animations", icon='ACTION')
        col = box.column()
        col.prop(self, "import_animations", icon='ACTION')
        col.prop(self, "import_skinned_armature", icon='ARMATURE_DATA')
        layout.separator()

        layout.prop(self, "place_at_cursor", icon='PIVOT_CURSOR')
        layout.prop(self, "rotate_for_yz", icon='ORIENTATION_GLOBAL')

    def execute(self, context):
        from . import msh_import

        keywords = self.as_keywords(
            ignore=("filter_glob", "directory", "pak_msh_path", "pak_cache_dir"))
        keywords["multi_select"] = self._multi_select()
        if self._is_pak():
            asset = self.pak_msh_path
            if not asset:
                self.report({'ERROR'}, "Select an MSH asset inside the PAK archive")
                return {'CANCELLED'}
            from . import pak
            try:
                cache_dir = pak.resolve_cache_dir_text(self.pak_cache_dir, bpy.data.filepath)
                extracted, root = _extract_pak_asset(self.filepath, asset, cache_dir or "")
            except (pak.PakError, OSError, UnicodeDecodeError) as exc:
                self.report({'ERROR'}, f"PAK read failed: {exc}")
                return {'CANCELLED'}
            keywords["filepath"] = extracted
            keywords["find_textures"] = True
            keywords["texture_search_root"] = root
        try:
            return msh_import.load(self, context, **keywords)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            self.report({'ERROR'}, str(exc) or exc.__class__.__name__)
            return {'CANCELLED'}


def menu_func_import(self, context):
    self.layout.operator(BZTK_OT_bz2_msh_import.bl_idname,
                         text="Battlezone II MSH / PAK (.msh, .pak)")


_classes = (BZTK_OT_bz2_msh_import,)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
