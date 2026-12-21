# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Paths, operator identities and option profiles of the BZ2 parity harness.

Everything machine-specific comes from environment variables:

* ``BZ2_ORIGINAL_ADDONS_DIR`` – folder holding the original ``io_scene_bz2xsi``
  and ``io_scene_bz2msh`` packages (default: the folder that holds this toolkit checkout, i.e. sibling checkouts).
* ``BZ2_SAMPLES_DIR`` – corpus root (required).
* ``BZ2_SAMPLE_SUBDIRS`` – ``os.pathsep``-separated corpus folders below it for
  XSI and MSH (defaults below).
* ``BZ2_PARITY_OUT`` – output root for dumps, diffs and the report (default
  ``tests/bz2_parity/_out``).
* ``BZ2_BPY_PYTHON`` – the Python that has ``bpy`` (default: the one running).
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLKIT_DIR = os.path.dirname(os.path.dirname(HERE))

ORIGINAL_DIR = os.environ.get("BZ2_ORIGINAL_ADDONS_DIR", os.path.dirname(TOOLKIT_DIR))
SAMPLES_DIR = os.environ.get("BZ2_SAMPLES_DIR", "")
OUT_DIR = os.environ.get("BZ2_PARITY_OUT", os.path.join(HERE, "_out"))
BPY_PYTHON = os.environ.get("BZ2_BPY_PYTHON", sys.executable)

XSI_SUBDIRS = os.environ.get(
    "BZ2_XSI_SUBDIRS", os.pathsep.join(["BZCC-Source-Assets", "Assimilation", "G66-Redux"])
).split(os.pathsep)
MSH_SUBDIRS = os.environ.get(
    "BZ2_MSH_SUBDIRS", os.pathsep.join(["Assimilation", "G66-Redux"])).split(os.pathsep)

# Fallback location of a writable corpus mirror for hand-run imports
# (run_parity.py gives every job its own mirror under <out>/work/).
SANDBOX_DIR = os.path.join(OUT_DIR, "sandbox")

# Operators -----------------------------------------------------------------

OPERATORS = {
    "original": {
        "xsi_import": "import_scene.io_scene_bz2xsi",
        "xsi_export": "export_scene.io_scene_bz2xsi",
        "msh_import": "import_scene.io_scene_bz2msh",
        "pak_extract_xsi": "import_scene.io_scene_bz2pak_extract",
        "pak_extract_msh": "import_scene.io_scene_bz2pak_extract_msh",
    },
    "new": {
        "xsi_import": "import_scene.bztk_bz2_xsi",
        "xsi_export": "export_scene.bztk_bz2_xsi",
        "msh_import": "import_scene.bztk_bz2_msh",
        "pak_extract_xsi": "import_scene.bztk_bz2_pak_extract",
        "pak_extract_msh": "import_scene.bztk_bz2_pak_extract",
    },
}

ORIGINAL_PACKAGES = {"xsi": "io_scene_bz2xsi", "msh": "io_scene_bz2msh", "pak": None}

# Option profiles -----------------------------------------------------------
# Each profile: {"options": import options, optional "mode": "import"|"export"|
# "pak_import"|"pak_extract", optional "export_options", optional "note"}.

XSI_ALL_ON = {
    "emulate_flags": True, "import_animations": True, "import_envelopes": True,
    "import_lights": True, "import_cameras": True, "import_mesh": True,
    "import_mesh_normals": True, "import_mesh_materials": True, "import_mesh_uvmap": True,
    "import_mesh_vertcolor": True, "find_textures": True, "convert_pic_textures": True,
    "auto_convert_dxtbz2": True, "add_material_overrides": True, "place_at_cursor": True,
    "rotate_for_yz": True, "quat_anims_to_euler": True, "remove_negative_rotations": True,
}

MSH_ALL_ON = {
    "import_collection": True, "import_mode": "LOCAL", "data_from_faces": True,
    "import_mesh_normals": True, "import_mesh_vertcolor": True, "import_mesh_materials": True,
    "import_mesh_uvmap": True, "find_textures": True, "auto_convert_dxtbz2": True,
    "convert_pic_textures": True, "place_at_cursor": True, "rotate_for_yz": True,
    "import_skinned_armature": True, "import_animations": True,
}

PROFILES = {
    "xsi": {
        "defaults": {"options": {}},
        "all_on": {"options": XSI_ALL_ON},
        "anims_euler": {"options": {"import_animations": True, "quat_anims_to_euler": True,
                                    "remove_negative_rotations": True}},
        "anims_off": {"options": {"import_animations": False}},
        "emulate_off": {"options": {"emulate_flags": False}},
        "envelopes_off": {"options": {"import_envelopes": False}},
        "no_rotate": {"options": {"rotate_for_yz": False}},
        "mesh_data_off": {"options": {"import_mesh_normals": False, "import_mesh_materials": False,
                                      "import_mesh_uvmap": False, "import_mesh_vertcolor": False,
                                      "add_material_overrides": False}},
        "export": {"mode": "export", "options": {}, "export_options": {},
                   "note": "import (defaults) then export (defaults) with the same impl; "
                           "exported .xsi compared as text"},
        "export_reimport": {"mode": "export_reimport", "options": {}, "export_options": {},
                            "note": "re-import of each impl's own export (defaults)"},
        "export_noroot_reimport": {
            "mode": "export_reimport", "options": {"rotate_for_yz": False},
            "export_options": {"zero_root_transforms": False},
            "reimport_options": {"rotate_for_yz": False},
            "note": "roundtrip: import rotate off, export zero roots off, re-import rotate off"},
        "pak_import": {"mode": "pak_import", "options": {}, "corpus": "pak"},
        "pak_extract": {"mode": "pak_extract", "options": {}, "corpus": "pak_file"},
    },
    "msh": {
        "defaults": {"options": {}},
        "all_on": {"options": MSH_ALL_ON},
        "anims_on": {"options": {"import_animations": True}},
        "global": {"options": {"import_mode": "GLOBAL"}},
        "global_faces": {"options": {"import_mode": "GLOBAL", "data_from_faces": True}},
        "local_anims_rigid": {"options": {"import_mode": "LOCAL", "import_animations": True,
                                          "import_skinned_armature": False}},
        "skinned_off": {"options": {"import_skinned_armature": False}},
        "skinned_on_anims": {"options": {"import_skinned_armature": True,
                                         "import_animations": True}},
        "no_rotate": {"options": {"rotate_for_yz": False, "import_animations": True}},
        "mesh_data_off": {"options": {"import_mesh_normals": False, "import_mesh_materials": False,
                                      "import_mesh_uvmap": False}},
        "collection": {"options": {"import_collection": True}},
        "multi_select": {"mode": "multi_select", "options": {},
                         "note": "this file plus the next .msh of the same folder, "
                                 "selected together in the file browser"},
        "pak_import": {"mode": "pak_import", "options": {}, "corpus": "pak",
                       "note": "expected deviation D-S1: archive paths of the original MSH "
                               "copy are 0-based; compared with paths reduced to basenames"},
        "pak_extract": {"mode": "pak_extract", "options": {}, "corpus": "pak_file",
                        "note": "expected deviation D-S1 (original MSH extractor files "
                                "entries 0-based)"},
    },
}

DEFAULT_PROFILES = {fmt: list(p) for fmt, p in PROFILES.items()}


def sample_dirs(fmt):
    subdirs = XSI_SUBDIRS if fmt == "xsi" else MSH_SUBDIRS
    return [os.path.join(SAMPLES_DIR, s) for s in subdirs if s]
