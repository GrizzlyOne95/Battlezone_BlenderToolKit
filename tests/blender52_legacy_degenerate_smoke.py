"""Blender 5.2 regression for the legacy XML importer's remove-doubles step.

``bCreateSubMeshes`` used to enter edit mode to run ``mesh.remove_doubles``.
On a submesh holding a degenerate triangle (a repeated vertex index, as in
CR's cvtnk.mesh) ``editmode_toggle`` never returned in Blender 5.2. This test
builds such a submesh directly (no OgreXMLConverter needed) and fails via
faulthandler instead of hanging CI if the import blocks again.
"""

from __future__ import annotations

from pathlib import Path
import faulthandler
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

faulthandler.dump_traceback_later(60, exit=True)

import bpy

from bz98tools.ogretools import OgreImport


class _Operator:
    def report(self, levels, message):
        print("REPORT", sorted(levels), message)


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Quad as two triangles, vertices 4/5 duplicating 1/2 (welded by
    # remove-doubles), plus one degenerate triangle.
    positions = [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
        (1.0, 1.0, 0.0),
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
    ]
    normals = [(0.0, 0.0, 1.0)] * len(positions)
    mesh_data = {
        "submeshes": [
            {
                "material": "legacy_degenerate_mat",
                "faces": [(0, 1, 2), (4, 3, 5), (0, 0, 1)],
                "geometry": {"positions": positions, "normals": normals},
            }
        ]
    }
    params = {
        "operator": _Operator(),
        "normal_mode": "custom",
        "import_materials": False,
        "mesh_path": str(REPO_ROOT / "legacy_degenerate.mesh"),
    }

    objects = OgreImport.bCreateSubMeshes(mesh_data, "legacy_degenerate", params)

    assert len(objects) == 1, objects
    mesh = objects[0].data
    assert len(mesh.vertices) == 4, len(mesh.vertices)
    assert len(mesh.polygons) == 2, len(mesh.polygons)
    assert not mesh.validate(verbose=True), "imported mesh is still invalid"

    # The imported mesh must also survive a user entering edit mode.
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.editmode_toggle()
    bpy.ops.object.editmode_toggle()
    print("Legacy degenerate-face import passed.")


if __name__ == "__main__":
    main()
