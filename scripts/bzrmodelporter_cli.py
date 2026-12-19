"""Run the BZRModelPorter fork's command line without Blender.

    python scripts/bzrmodelporter_cli.py [port_models options] model.vdf ...

Same options as ``bz98tools/bzrmodelporter/port_models.py`` (``--help`` lists
them). The real ``bz98tools/__init__.py`` imports ``bpy``, so this registers a
lightweight package shell first (the same trick the test suite uses).
"""

import os
import runpy
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

if "bz98tools" not in sys.modules:
    shell = types.ModuleType("bz98tools")
    shell.__path__ = [os.path.join(ROOT, "bz98tools")]
    sys.modules["bz98tools"] = shell

if __name__ == "__main__":
    runpy.run_module("bz98tools.bzrmodelporter.port_models", run_name="__main__", alter_sys=False)
