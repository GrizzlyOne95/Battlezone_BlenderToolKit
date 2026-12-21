# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II / Combat Commander formats: XSI import/export, MSH import,
PAK archives and the texture formats those assets use.

The format modules (``pak``, ``pic``, ``dxtbz2``, ``bcn``, ``textures``,
``xsi_format``, ``msh_format``) do not import bpy, so the bpy-free test suite can
load them. Only the ``*_ui``, ``*_import`` and ``*_export`` modules need Blender.
"""

import importlib

_UI_MODULES = ("xsi_ui", "msh_ui", "pak_ui")
_registered = []


def _load(name):
    return importlib.import_module(f"{__name__}.{name}")


def register():
    for name in _UI_MODULES:
        module = _load(name)
        module.register()
        _registered.append(module)


def unregister():
    while _registered:
        module = _registered.pop()
        try:
            module.unregister()
        except Exception as exc:  # keep unregistering the rest
            print(f"[bz2] unregister {module.__name__} failed: {exc}")
