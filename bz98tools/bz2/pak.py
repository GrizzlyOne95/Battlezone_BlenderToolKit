# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Battlezone II PAK archive reader, extractor and extraction cache.

Format (all integers little endian, no compression):

* 24-byte header: magic ``DOCP``, version (must be 1), directory count,
  directory table offset, file count, file table offset.
* directory table: ``u8`` length + ASCII name, packed.
* file table: ``u32`` directory index (1-based, 0 = archive root), ``u8``
  name length + ASCII name, ``u32`` data offset, ``u32`` data size.

Archive paths always use a backslash separator. The directory index is read
as 1-based for both the XSI and the MSH importer (toolkit decision D-S1).

Module API (bpy-free):

* :class:`PakError` - format / lookup errors (message strings are part of the
  observable behaviour and shown by Blender).
* :class:`PakArchive` - ``.entries``, ``list_paths()``, ``resolve()``,
  ``read()``, ``extract()``, ``extract_all()``.
* :func:`default_cache_dir`, :func:`ensure_extracted` - shared extraction cache
  under ``<temp>/bz98tools/bz2_pak_cache`` with the completion marker
  ``.bz98tools_bz2_pak_complete`` (decision D-S2).
* :func:`asset_enum_items` - cached item list for the importers' "Archive
  Asset" enum (decision D-S3).
* :func:`extract_for_import` - the PAK branch of an importer's execute.
"""

import os
import struct
import tempfile

__all__ = (
    "PakError",
    "PakEntry",
    "PakArchive",
    "CACHE_NAMESPACE",
    "CACHE_SUBDIR",
    "MARKER_NAME",
    "default_cache_dir",
    "ensure_extracted",
    "ensure_extracted_archive",
    "extract_for_import",
    "asset_enum_items",
    "safe_relative_path",
)

MAGIC = b"DOCP"
HEADER_SIZE = 24
CACHE_NAMESPACE = "bz98tools"
CACHE_SUBDIR = "bz2_pak_cache"
MARKER_NAME = ".bz98tools_bz2_pak_complete"


class PakError(Exception):
    """Invalid PAK data or an archive lookup that cannot be satisfied."""


class PakEntry:
    """One record of the PAK file table."""

    __slots__ = ("dir_index", "name", "offset", "size", "archive_path")

    def __init__(self, dir_index, name, offset, size, archive_path):
        self.dir_index = dir_index
        self.name = name
        self.offset = offset
        self.size = size
        self.archive_path = archive_path

    def __repr__(self):
        return (
            f"PakEntry({self.archive_path!r}, offset={self.offset}, "
            f"size={self.size})"
        )


def _u32(buf, pos):
    # Deliberately lenient (matches the original reader): bytes missing at the
    # end of the buffer simply do not contribute to the value.
    return int.from_bytes(buf[pos:pos + 4], "little")


def safe_relative_path(archive_path):
    """Archive path -> relative host path.

    Empty and ``.`` parts are dropped; a ``..`` part raises PakError. A part
    that looks like a Windows drive (``C:``) is rejected as well (hardening, see
    deviations/shared.md) so nothing can be written outside the output root.
    """
    parts = archive_path.replace("/", "\\").strip("\\").split("\\")
    kept = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise PakError("Archive path contains parent traversal")
        if len(part) >= 2 and part[1] == ":" and part[0].isalpha():
            raise PakError("Archive path contains a drive letter")
        kept.append(part)
    if not kept:
        return ""
    return os.path.join(*kept)


class PakArchive:
    """A parsed Battlezone II PAK archive (tables only; data is read lazily)."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as handle:
            header = handle.read(HEADER_SIZE)
            if len(header) < HEADER_SIZE or header[:4] != MAGIC:
                raise PakError("Invalid Battlezone II PAK header")
            (version, dir_count, dir_offset, file_count, file_offset) = (
                struct.unpack_from("<5I", header, 4)
            )
            if version != 1:
                raise PakError(f"Unsupported PAK version {version}")
            data = header + handle.read()

        total = len(data)
        if dir_offset > total or file_offset > total:
            raise PakError("PAK table offsets exceed file size")

        self.version = version
        self.directories = []
        pos = dir_offset
        for _ in range(dir_count):
            length = data[pos]  # IndexError past EOF, as in the original
            pos += 1
            self.directories.append(data[pos:pos + length].decode("ascii"))
            pos += length

        self.entries = []
        self._by_path = {}
        pos = file_offset
        for _ in range(file_count):
            dir_index = _u32(data, pos)
            pos += 4
            length = data[pos]
            pos += 1
            name = data[pos:pos + length].decode("ascii")
            pos += length
            offset = _u32(data, pos)
            size = _u32(data, pos + 4)
            pos += 8
            entry = PakEntry(dir_index, name, offset, size,
                             self._archive_path(dir_index, name))
            self.entries.append(entry)
            self._by_path[entry.archive_path] = entry  # later duplicate wins

    # -- paths ---------------------------------------------------------------

    def _archive_path(self, dir_index, name):
        if 1 <= dir_index <= len(self.directories):
            directory = self.directories[dir_index - 1]
            if directory:
                return f"{directory}\\{name}"
        return name

    def list_paths(self, extension=None):
        """Archive paths in file-table order (duplicates kept)."""
        if extension is None:
            return [entry.archive_path for entry in self.entries]
        suffix = extension.casefold()
        return [
            entry.archive_path
            for entry in self.entries
            if entry.archive_path.casefold().endswith(suffix)
        ]

    def find_entry(self, name):
        """Resolve a user path to an entry; raises PakError when not found or
        ambiguous (messages as the original reader)."""
        normalised = name.replace("/", "\\").strip("\\")
        entry = self._by_path.get(normalised)
        if entry is not None:
            return entry
        wanted = normalised.casefold()
        matches = [
            candidate
            for path, candidate in self._by_path.items()
            if path.casefold() == wanted or candidate.name.casefold() == wanted
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise PakError(f"Archive entry not found: {name}")
        raise PakError(f"Archive path is ambiguous: {name}")

    def resolve(self, name, strict=False):
        """Archive path for ``name`` (exact, then unique case-insensitive full
        path or bare file name). Returns None when nothing or more than one
        entry matches; with ``strict=True`` raises PakError instead."""
        if strict:
            return self.find_entry(name).archive_path
        try:
            return self.find_entry(name).archive_path
        except PakError:
            return None

    # -- data ----------------------------------------------------------------

    def _read_entry(self, handle, entry):
        handle.seek(entry.offset)
        return handle.read(entry.size)

    def read(self, archive_path):
        """Raw bytes of an entry (a short read at EOF returns fewer bytes)."""
        entry = self.find_entry(archive_path)
        with open(self.path, "rb") as handle:
            return self._read_entry(handle, entry)

    @staticmethod
    def _needs_write(out_path, entry, overwrite):
        if overwrite or not os.path.exists(out_path):
            return True
        return os.path.getsize(out_path) != entry.size

    def extract(self, archive_path, dest_dir, overwrite=False):
        """Extract one entry under ``dest_dir`` and return its output path.

        The file is (re)written only when ``overwrite`` is set, it is missing,
        or its size differs from the entry size.
        """
        entry = self.find_entry(archive_path)
        out_path = os.path.join(dest_dir, safe_relative_path(entry.archive_path))
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if self._needs_write(out_path, entry, overwrite):
            with open(self.path, "rb") as handle:
                payload = self._read_entry(handle, entry)
            with open(out_path, "wb") as out:
                out.write(payload)
        return out_path

    extract_entry = extract

    def extract_all_paths(self, dest_dir, overwrite=False, skip_unsafe=False):
        """Extract every entry in table order; returns one output path per
        entry (duplicates included).

        With ``skip_unsafe`` an entry whose archive path would leave
        ``dest_dir`` (``..``, a drive letter) is skipped with a console warning
        instead of aborting the whole extraction (used for the import cache)."""
        written = []
        with open(self.path, "rb") as handle:
            for entry in self.entries:
                try:
                    relative = safe_relative_path(entry.archive_path)
                except PakError as exc:
                    if not skip_unsafe:
                        raise
                    print(f"[bz2 pak] skipped unsafe entry {entry.archive_path!r}: {exc}")
                    continue
                out_path = os.path.join(dest_dir, relative)
                parent = os.path.dirname(out_path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                if self._needs_write(out_path, entry, overwrite):
                    payload = self._read_entry(handle, entry)
                    with open(out_path, "wb") as out:
                        out.write(payload)
                written.append(out_path)
        return written

    def extract_all(self, dest_dir, overwrite=False):
        """Extract every entry; returns the number of file-table entries
        processed (the count the Extract PAK operator reports)."""
        return len(self.extract_all_paths(dest_dir, overwrite=overwrite))


# -- extraction cache ---------------------------------------------------------

def _stamp(pak_path):
    stat = os.stat(pak_path)
    return stat.st_size, int(stat.st_mtime)


def default_cache_dir(pak_path):
    """``<temp>/bz98tools/bz2_pak_cache/<name.pak>_<size>_<int mtime>``."""
    size, mtime = _stamp(pak_path)
    key = f"{os.path.basename(pak_path)}_{size}_{mtime}"
    return os.path.join(tempfile.gettempdir(), CACHE_NAMESPACE, CACHE_SUBDIR, key)


def ensure_extracted_archive(pak_path, cache_dir=None):
    """Like :func:`ensure_extracted` but returns ``(archive, root)``."""
    root = cache_dir or default_cache_dir(pak_path)
    archive = PakArchive(pak_path)  # always read, even when the cache is valid
    size, mtime = _stamp(pak_path)
    expected = f"{size}:{mtime}"
    marker = os.path.join(root, MARKER_NAME)
    current = None
    if os.path.isfile(marker):
        with open(marker, "r", encoding="utf-8", errors="replace") as handle:
            current = handle.read().strip()
    if current != expected:
        os.makedirs(root, exist_ok=True)
        archive.extract_all_paths(root, overwrite=True, skip_unsafe=True)
        with open(marker, "w", encoding="utf-8", newline="") as handle:
            handle.write(expected)
    return archive, root


def ensure_extracted(pak_path, cache_dir=None):
    """Extract the whole archive into the cache unless the completion marker
    matches the PAK's current size and mtime; returns the cache root."""
    return ensure_extracted_archive(pak_path, cache_dir)[1]


def extract_for_import(pak_path, asset_path, cache_dir_text=""):
    """PAK branch of the importers' execute (XSI 3.1.3 / MSH 14.1).

    ``cache_dir_text`` is the operator's ``pak_cache_dir`` (whitespace is
    stripped; empty means the default cache). Returns ``(extracted_file,
    cache_root)``; the importer then forces ``find_textures`` on and passes
    ``texture_search_root=cache_root``.
    """
    cache_dir = (cache_dir_text or "").strip() or None
    archive, root = ensure_extracted_archive(pak_path, cache_dir)
    return archive.extract(asset_path, root, overwrite=False), root


# -- "Archive Asset" enum items -----------------------------------------------

_ENUM_CACHE = {}


def asset_enum_items(filepath, extension):
    """Items for the importers' dynamic ``pak_*_path`` enum.

    ``extension`` is ``".xsi"`` or ``".msh"``. Results are cached per
    extension, keyed by (file path, mtime), and the same list object is
    returned while the key is unchanged so Blender keeps the strings alive.
    """
    slot = extension.casefold()
    if (not filepath or not filepath.casefold().endswith(".pak")
            or not os.path.exists(filepath)):
        items = [("", "Select a .pak file", "")]
        _ENUM_CACHE[slot] = (None, items)
        return items
    try:
        key = (filepath, os.path.getmtime(filepath))
    except OSError as exc:
        items = [("", f"PAK read failed: {exc}", "")]
        _ENUM_CACHE[slot] = (None, items)
        return items
    cached = _ENUM_CACHE.get(slot)
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        paths = PakArchive(filepath).list_paths(extension)
        if paths:
            items = [(path, path, "") for path in paths]
        else:
            items = [("", f"No {extension} assets in archive", "")]
    except Exception as exc:  # any failure becomes a single explanatory item
        items = [("", f"PAK read failed: {exc}", "")]
    _ENUM_CACHE[slot] = (key, items)
    return items


def resolve_cache_dir_text(text, blend_filepath):
    """Turn the PAK Cache field into a directory, or None for the default.

    A Blender-relative ``//`` path is expanded against the saved .blend file;
    with an unsaved file it raises :class:`PakError` instead of resolving to the
    filesystem root or a network share.
    """
    text = (text or "").strip()
    if not text:
        return None
    if text.startswith("//"):
        if not blend_filepath:
            raise PakError("Save the .blend file before using a // PAK Cache path, "
                           "or enter an absolute path")
        text = os.path.join(os.path.dirname(blend_filepath), text[2:])
    return text
