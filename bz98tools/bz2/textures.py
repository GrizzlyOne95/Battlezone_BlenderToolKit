# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Texture lookup for the BZ2 importers and the BZ2R/BZCC ``.material`` reader.

The XSI and MSH importers resolve textures with two different rule sets, kept
apart so each importer finds the same files as before (toolkit decision D-S4).
Functions take ``rules="xsi"`` or ``rules="msh"`` where both exist:

XSI rules
    search dirs: model folder, Blender's texture preference folder (``//``
    made blend-relative, dropped for an unsaved file), PAK cache root and its
    ``bitmaps``; extension list = ``find_textures_ext`` + ``.dds``/``.dxtbz2``;
    the reference's own extension is tried first; references that start with
    ``//`` (after ``\\`` -> ``/``) are never probed as-is.
MSH rules
    search dirs: model folder, its ``bitmaps`` and ``textures``, the
    preference folder used verbatim, PAK cache root and its ``bitmaps``; only
    the configured extensions are tried, in list order.

Both fall back to the bare ``<stem><original extension>`` when nothing is
found. The ``find_*``, ``*_search_dirs``, ``extension_list`` and
``parse_material_file`` helpers are bpy-free (the search-dir builders read
Blender preferences lazily only when not given them). ``load_texture_xsi`` /
``load_texture_msh`` need bpy and run the full resolve-and-load chains.
"""

import os
import re

__all__ = (
    "DEFAULT_EXTENSIONS",
    "MATERIAL_KEYS",
    "extension_list",
    "xsi_search_dirs",
    "msh_search_dirs",
    "find_texture",
    "find_texture_xsi",
    "find_texture_msh",
    "resolve_texture_xsi",
    "resolve_texture_msh",
    "find_material_file",
    "parse_material_file",
    "load_texture_xsi",
    "load_texture_msh",
)

DEFAULT_EXTENSIONS = ".pic .png .bmp .jpg .jpeg .gif .tga .dds .dxtbz2"
MATERIAL_KEYS = ("diffuse", "specular", "normal", "emissive", "teamcolor")

_FROM_BLENDER = object()


# -- configuration -------------------------------------------------------------

def extension_list(text, rules="xsi"):
    """``find_textures_ext`` -> extension list (case-folded, whitespace
    split, order kept). XSI rules append ``.dds`` and ``.dxtbz2`` if absent."""
    extensions = (text or "").casefold().split()
    if rules == "xsi":
        for extra in (".dds", ".dxtbz2"):
            if extra not in extensions:
                extensions.append(extra)
    return extensions


def _blender_texture_dir():
    try:
        import bpy
    except ImportError:
        return ""
    try:
        return bpy.context.preferences.filepaths.texture_directory or ""
    except AttributeError:
        return ""


def _blender_filepath():
    try:
        import bpy
    except ImportError:
        return ""
    return bpy.data.filepath or ""


def xsi_search_dirs(model_path, texture_search_root=None,
                    prefs_texture_dir=_FROM_BLENDER, blend_filepath=_FROM_BLENDER):
    """Search folders for the XSI importer, in order.

    ``prefs_texture_dir`` / ``blend_filepath`` default to Blender's texture
    preference folder and the current .blend path.
    """
    if prefs_texture_dir is _FROM_BLENDER:
        prefs_texture_dir = _blender_texture_dir()
    if blend_filepath is _FROM_BLENDER:
        blend_filepath = _blender_filepath()
    dirs = [os.path.dirname(model_path)]
    if prefs_texture_dir:
        if prefs_texture_dir.startswith("//"):
            if blend_filepath:
                dirs.append(os.path.join(
                    os.path.dirname(blend_filepath), prefs_texture_dir[2:]))
        else:
            dirs.append(prefs_texture_dir)
    if texture_search_root:
        dirs.append(texture_search_root)
        dirs.append(os.path.join(texture_search_root, "bitmaps"))
    return dirs


def msh_search_dirs(model_path, texture_search_root=None,
                    prefs_texture_dir=_FROM_BLENDER):
    """Search folders for the MSH importer, in order (the preference folder
    is used verbatim, as the original importer did)."""
    if prefs_texture_dir is _FROM_BLENDER:
        prefs_texture_dir = _blender_texture_dir()
    folder = os.path.dirname(model_path)
    dirs = [folder, os.path.join(folder, "bitmaps"), os.path.join(folder, "textures")]
    if prefs_texture_dir:
        dirs.append(prefs_texture_dir)
    if texture_search_root:
        dirs.append(texture_search_root)
        dirs.append(os.path.join(texture_search_root, "bitmaps"))
    return dirs


# -- lookup ---------------------------------------------------------------------

def _search(stem, candidates, search_dirs, recursive):
    for ext in candidates:
        filename = stem + ext
        for directory in search_dirs:
            if recursive:
                for folder, _subdirs, _files in os.walk(directory):
                    path = os.path.join(folder, filename)
                    if os.path.isfile(path):
                        return path
            else:
                path = os.path.join(directory, filename)
                if os.path.isfile(path):
                    return path
    return None


def _is_network_path(ref):
    return ref.replace("\\", "/").startswith("//")


def find_texture(ref, search_dirs, extensions, recursive, rules="xsi"):
    """One texture lookup; returns the found path, ``ref`` itself when it
    exists as given, or the bare ``<stem><ext>`` fallback."""
    if rules == "xsi":
        if not _is_network_path(ref) and os.path.exists(ref):
            return ref
    elif os.path.exists(ref):
        return ref
    stem, orig_ext = os.path.splitext(os.path.basename(ref))
    if rules == "xsi":
        lowered = orig_ext.lower()
        candidates = [orig_ext] + [ext for ext in extensions if ext != lowered]
    else:
        candidates = list(extensions)
    found = _search(stem, candidates, search_dirs, recursive)
    return found if found is not None else stem + orig_ext


def find_texture_xsi(ref, search_dirs, recursive, cache=None, extensions=None):
    """XSI-rule lookup (XSI spec 15.2).

    ``extensions`` defaults to the default ``find_textures_ext`` list with
    XSI's additions. ``cache`` is an optional dict memo for this import; for
    convenience a list/tuple given in its place is taken as ``extensions``.
    Returns None for a non-string or empty reference.
    """
    if isinstance(cache, (list, tuple)) and extensions is None:
        extensions, cache = list(cache), None
    if not isinstance(ref, str) or not ref:
        return None
    if extensions is None:
        extensions = extension_list(DEFAULT_EXTENSIONS, "xsi")
    key = None
    if cache is not None:
        key = ("xsi", ref, bool(recursive), tuple(search_dirs), tuple(extensions))
        if key in cache:
            return cache[key]
    result = find_texture(ref, search_dirs, extensions, recursive, "xsi")
    if key is not None:
        cache[key] = result
    return result


def find_texture_msh(ref, search_dirs, extensions, recursive):
    """MSH-rule lookup (MSH spec 12.3). Returns None for a non-string or
    empty reference."""
    if not isinstance(ref, str) or not ref:
        return None
    return find_texture(ref, search_dirs, extensions, recursive, "msh")


def resolve_texture_xsi(ref, search_dirs, extensions, recursive):
    """Lookup + the forced recursive retry for missing ``.pic``/``.dxtbz2``
    (XSI spec 15.3 steps 1-2)."""
    path = find_texture(ref, search_dirs, extensions, recursive, "xsi")
    if (os.path.splitext(path)[1].casefold() in (".pic", ".dxtbz2")
            and not os.path.exists(path)):
        path = find_texture(ref, search_dirs, extensions, True, "xsi")
    return path


def resolve_texture_msh(ref, search_dirs, extensions, recursive):
    """MSH resolve step: lookup, then (with recursion on) a second recursive
    lookup when the first result does not exist."""
    path = find_texture(ref, search_dirs, extensions, recursive, "msh")
    if os.path.exists(path):
        return path
    if recursive:
        # Redundant second walk kept from the original (same result).
        return find_texture(ref, search_dirs, extensions, True, "msh")
    return path


def find_material_file(model_path, material_name, search_dirs, recursive):
    """Locate a BZ2R/BZCC ``.material`` file for an MSH material (MSH rules,
    extension list ``[".material"]``). Returns the path or None."""
    ref = os.path.join(os.path.dirname(model_path), material_name)
    path = find_texture(ref, search_dirs, [".material"], recursive, "msh")
    return path if os.path.exists(path) else None


# -- .material files --------------------------------------------------------------

_SECTION = re.compile(r"\s*\[([^\]]*)\]")
_KEY = re.compile(r"\s*(\w+)\s*=\s*(.+)")


def parse_material_file(path):
    """``[texture]`` section of a BZ2R/BZCC ``.material`` file.

    Returns a dict with keys diffuse, specular, normal, emissive, teamcolor
    (in that order; missing keys are ""). Keys are case-insensitive, values
    are stripped but otherwise verbatim. Reading uses the platform default
    encoding, as the original did.
    """
    maps = dict.fromkeys(MATERIAL_KEYS, "")
    in_texture = False
    with open(path, "r") as handle:
        for line in handle:
            section = _SECTION.match(line)
            if section:
                if in_texture:
                    break
                in_texture = section.group(1).lower() == "texture"
                continue
            if not in_texture:
                continue
            match = _KEY.match(line)
            if match:
                key = match.group(1).lower()
                if key in maps:
                    maps[key] = match.group(2).strip()
    return maps


# -- Blender resolve-and-load chains ---------------------------------------------

def _load_image(path, place_holder):
    from bpy_extras.image_utils import load_image

    return load_image(path, place_holder=place_holder, check_existing=True)


def load_texture_xsi(ref, search_dirs, extensions, recursive,
                     convert_pic=True, auto_convert_dxtbz2=True, memo=None):
    """XSI chain (XSI spec 15.3): resolve, PIC / DXTBZ2 handling, then
    Blender's loader with a placeholder for missing files. ``memo`` (a dict
    kept for one import) maps the raw texture string to the result."""
    if memo is not None and ref in memo:
        return memo[ref]
    from . import dxtbz2, pic

    path = resolve_texture_xsi(ref, search_dirs, extensions, recursive)
    ext = os.path.splitext(path)[1].casefold()
    image = None
    if ext == ".pic" and os.path.exists(path):
        image = pic.load_pic_image(path, convert_pic)
    else:
        if ext == ".dxtbz2" and os.path.exists(path) and auto_convert_dxtbz2:
            dds = dxtbz2.convert_to_dds(path)
            if dds and os.path.exists(dds):
                path = dds
        image = _load_image(path, True)
    if memo is not None:
        memo[ref] = image
    return image


def load_texture_msh(path, search_dirs, extensions, recursive,
                     convert_pic=True, auto_convert_dxtbz2=True):
    """MSH load step (MSH spec 12.6): resolve, DXTBZ2 conversion, PIC flow,
    Blender's loader, then the BC4/BC5 repair of empty DDS images."""
    from . import bcn, dxtbz2, pic

    path = resolve_texture_msh(path, search_dirs, extensions, recursive)
    ext = os.path.splitext(path)[1].casefold()
    if ext == ".dxtbz2" and os.path.exists(path) and auto_convert_dxtbz2:
        dds = dxtbz2.convert_to_dds(path)
        if dds and os.path.exists(dds):
            path, ext = dds, ".dds"
    if ext == ".pic" and os.path.exists(path):
        return pic.load_pic_image(path, convert_pic)
    image = _load_image(path, True)
    if ext == ".dds" and image is not None:
        fixed = bcn.repair_image(image, path)
        if fixed is not None:
            image = fixed
    return image
