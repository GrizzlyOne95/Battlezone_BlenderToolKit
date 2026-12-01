"""Run OgreXMLConverter for the legacy XML importer (bpy-free so tests can load it).

The bundled converter can crash while shutting down (exit 139 / access violation),
for example when a mesh's linked skeleton is not beside it. By then the
``.mesh.xml`` is already complete, so a non-zero exit is accepted when the XML
parses. A timeout stops a crashed or stuck converter (or a crash dialog it
raised) from hanging Blender.
"""

import os
import subprocess
import xml.etree.ElementTree as ElementTree

CONVERTER_TIMEOUT_S = 120


def _xml_is_complete(xml_path):
    try:
        ElementTree.parse(xml_path)
        return True
    except (ElementTree.ParseError, OSError):
        return False


def run_converter(args, xml_path, timeout=CONVERTER_TIMEOUT_S, log=print):
    """Run ``args``; True when ``xml_path`` exists and parses afterwards."""
    old_mtime = os.path.getmtime(xml_path) if os.path.isfile(xml_path) else None
    try:
        result = subprocess.run(args, check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        log(f"Warning: {os.path.basename(str(args[0]))} timed out after {timeout} s; killed it")
        return False
    except OSError as exc:
        log(f"Error: could not run {args[0]}: {exc}")
        return False

    if not os.path.isfile(xml_path):
        return False
    if result.returncode == 0:
        return True
    # A crashed run that wrote nothing must not pass on a stale earlier XML.
    if old_mtime is not None and os.path.getmtime(xml_path) == old_mtime:
        return False
    if _xml_is_complete(xml_path):
        log(
            f"Warning: converter exited with code {result.returncode}, "
            f"but {os.path.basename(xml_path)} is complete; using it"
        )
        return True
    return False
