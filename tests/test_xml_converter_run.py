"""OgreXMLConverter run handling and sibling-folder skeleton lookup.

The bundled converter can crash on exit (code 139) after writing a complete
.mesh.xml, e.g. when the mesh's skeleton is not beside it. The importer must
accept that XML, reject a truncated one, and not hang on a stuck converter.
"""

import importlib.util
import os
import sys
import tempfile
import types
import unittest

import _bootstrap  # noqa: F401

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_ROOT, rel))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


xml_run = _load("xml_converter_run", "bz98tools/ogretools/xml_converter_run.py")

COMPLETE_XML = '<mesh><submeshes><submesh material="a"/></submeshes></mesh>\n'
TRUNCATED_XML = '<mesh><submeshes><submesh material="a"/>'


def _fake_converter(xml_path, xml_text, exit_code, sleep_s=0.0):
    code = (
        "import sys, time\n"
        f"time.sleep({sleep_s!r})\n"
        f"open({xml_path!r}, 'w').write({xml_text!r})\n"
        f"sys.exit({exit_code})\n"
    )
    return [sys.executable, "-c", code]


class RunConverterTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.xml_path = os.path.join(self._tmp.name, "unit.mesh.xml")
        self.messages = []

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, args, timeout=30):
        return xml_run.run_converter(
            args, self.xml_path, timeout=timeout, log=self.messages.append
        )

    def test_clean_exit_with_xml_is_accepted(self):
        self.assertTrue(self._run(_fake_converter(self.xml_path, COMPLETE_XML, 0)))
        self.assertEqual(self.messages, [])

    def test_crash_on_exit_with_complete_xml_is_accepted_with_warning(self):
        self.assertTrue(self._run(_fake_converter(self.xml_path, COMPLETE_XML, 139)))
        self.assertEqual(len(self.messages), 1)
        self.assertIn("139", self.messages[0])

    def test_crash_with_truncated_xml_is_rejected(self):
        self.assertFalse(self._run(_fake_converter(self.xml_path, TRUNCATED_XML, 139)))

    def test_crash_without_xml_is_rejected(self):
        args = [sys.executable, "-c", "import sys; sys.exit(139)"]
        self.assertFalse(self._run(args))

    def test_crash_that_writes_nothing_rejects_stale_xml(self):
        with open(self.xml_path, "w") as stream:
            stream.write(COMPLETE_XML)
        args = [sys.executable, "-c", "import sys; sys.exit(139)"]
        self.assertFalse(self._run(args))

    def test_stuck_converter_times_out(self):
        args = _fake_converter(self.xml_path, COMPLETE_XML, 0, sleep_s=30)
        self.assertFalse(self._run(args, timeout=1))
        self.assertIn("timed out", self.messages[0])

    def test_missing_converter_is_rejected(self):
        missing = os.path.join(self._tmp.name, "no_such_converter.exe")
        self.assertFalse(self._run([missing, "unit.mesh"]))


class SiblingFolderTests(unittest.TestCase):
    def setUp(self):
        # blender_importer imports the bpy-bound shared importer; stub it.
        self._saved = sys.modules.get("bz98tools.ogrefast.ogre_importer")
        sys.modules["bz98tools.ogrefast.ogre_importer"] = types.ModuleType(
            "bz98tools.ogrefast.ogre_importer"
        )
        import bz98tools.ogrefast.pure.blender_importer as blender_importer

        self.blender_importer = blender_importer

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("bz98tools.ogrefast.ogre_importer", None)
        else:
            sys.modules["bz98tools.ogrefast.ogre_importer"] = self._saved

    def test_siblings_exclude_own_folder_and_files(self):
        with tempfile.TemporaryDirectory() as root:
            for name in ("Models", "ModelFixes", "Textures"):
                os.mkdir(os.path.join(root, name))
            open(os.path.join(root, "readme.txt"), "w").close()
            own = os.path.join(root, "ModelFixes")
            siblings = self.blender_importer._sibling_folders(own)
            self.assertEqual(
                [os.path.basename(p) for p in siblings], ["Models", "Textures"]
            )


if __name__ == "__main__":
    unittest.main()
