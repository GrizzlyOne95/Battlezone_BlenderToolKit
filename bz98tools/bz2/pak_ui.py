# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""The single "Extract PAK" operator for Battlezone II PAK archives.

Replaces the separate extractors of the XSI and MSH add-ons (decision D-S5);
options are identical in both, so the operator keeps ``output_dir`` and
``filter_glob`` unchanged.

``register()`` registers the operator and appends :func:`menu_func_import` to
File > Import (set ``APPEND_TO_IMPORT_MENU = False`` before registering when
the menu entry is placed elsewhere). ``asset_enum_items`` is re-exported from
:mod:`.pak` for the importers' "Archive Asset" enum callbacks.
"""

import os

import bpy
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper

from . import pak
from .pak import asset_enum_items  # noqa: F401  (re-export for importers)

MENU_TEXT = "Battlezone II PAK Extract (.pak)"
APPEND_TO_IMPORT_MENU = True


class BZTK_OT_bz2_pak_extract(bpy.types.Operator, ImportHelper):
    """Extract Battlezone II PAK archive"""

    bl_idname = "import_scene.bztk_bz2_pak_extract"
    bl_label = "Extract PAK"
    bl_options = {'PRESET'}

    filename_ext = ".pak"
    filter_glob: StringProperty(default="*.pak", options={'HIDDEN'})

    output_dir: StringProperty(
        name="Output Directory",
        description="Directory to extract the archive contents into",
        subtype='DIR_PATH',
        default="",
    )

    def draw(self, context):
        self.layout.prop(self, "output_dir")

    def execute(self, context):
        output_dir = self.output_dir.strip()
        if not output_dir:
            output_dir = os.path.join(
                os.path.dirname(self.filepath),
                os.path.splitext(os.path.basename(self.filepath))[0],
            )
        try:
            archive = pak.PakArchive(self.filepath)
            archive.extract_all(output_dir, overwrite=True)
        except (pak.PakError, OSError, UnicodeDecodeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report(
            {'INFO'}, f"Extracted {len(archive.entries)} files to {output_dir}")
        return {'FINISHED'}


def menu_func_import(self, context):
    self.layout.operator(BZTK_OT_bz2_pak_extract.bl_idname, text=MENU_TEXT)


_menu_appended = False


def register():
    global _menu_appended
    bpy.utils.register_class(BZTK_OT_bz2_pak_extract)
    if APPEND_TO_IMPORT_MENU:
        bpy.types.TOPBAR_MT_file_import.append(menu_func_import)
        _menu_appended = True


def unregister():
    global _menu_appended
    if _menu_appended:
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
        _menu_appended = False
    bpy.utils.unregister_class(BZTK_OT_bz2_pak_extract)
