"""Run Ogre binary <-> XML conversion (bpy-free so tests can load it).

Uses the pure-Python ``ogre_xml_codec`` by default so conversion never spawns
or crashes ``OgreXMLConverter.exe``. If the caller explicitly configures a
custom (non-bundled) external converter executable, falls back to running it
as a subprocess with crash-on-exit recovery and a timeout.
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


def is_builtin_converter(converter):
    """Return True when ``converter`` should use the built-in pure-Python codec.

    Treats None, empty string, ``"builtin"``, and the bundled
    ``ogretools/OgreXMLConverter.exe`` (e.g. from older saved Blender presets)
    as built-in so players automatically get the crash-free pure-Python path
    unless they explicitly point at a custom external converter.
    """
    if not converter:
        return True
    if isinstance(converter, str) and converter.strip().lower() == "builtin":
        return True
    norm = os.path.normcase(os.path.abspath(os.fspath(converter)))
    ogretools_dir = os.path.dirname(os.path.abspath(__file__))
    bundled_exe = os.path.normcase(os.path.join(ogretools_dir, "OgreXMLConverter.exe"))
    bundled_py = os.path.normcase(os.path.join(ogretools_dir, "ogre_xml_codec.py"))
    return norm in (bundled_exe, bundled_py)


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


def convert_ogre_file(
    src_path,
    dst_path=None,
    converter=None,
    timeout=CONVERTER_TIMEOUT_S,
    log=print,
):
    """Convert between Ogre binary (.mesh/.skeleton) and XML.

    Uses pure-Python ``ogre_xml_codec`` by default. When ``converter`` is an
    explicit non-bundled external executable path, delegates to it instead.
    """
    if is_builtin_converter(converter):
        try:
            from . import ogre_xml_codec
        except ImportError:
            import importlib.util

            codec_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "ogre_xml_codec.py"
            )
            spec = importlib.util.spec_from_file_location("ogre_xml_codec", codec_path)
            ogre_xml_codec = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ogre_xml_codec)
        try:
            ogre_xml_codec.convert_file(src_path, dst_path, quiet=True)
            return True
        except Exception as exc:
            log(f"Error: pure-Python Ogre XML conversion failed for {src_path}: {exc}")
            return False

    args = [converter, src_path]
    if dst_path is not None:
        args.append(dst_path)

    out_path = dst_path
    if out_path is None:
        lower = src_path.lower()
        out_path = src_path[:-4] if lower.endswith(".xml") else (src_path + ".xml")

    if out_path.lower().endswith(".xml"):
        return run_converter(args, out_path, timeout=timeout, log=log)

    try:
        result = subprocess.run(args, check=False, timeout=timeout)
    except subprocess.TimeoutExpired:
        log(
            f"Warning: {os.path.basename(str(converter))} timed out after {timeout} s; killed it"
        )
        return False
    except OSError as exc:
        log(f"Error: could not run {converter}: {exc}")
        return False
    return result.returncode == 0 and os.path.isfile(out_path)
