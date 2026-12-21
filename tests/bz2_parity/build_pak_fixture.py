# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Build a small synthetic Battlezone II ``.pak`` from corpus samples.

Layout (SHARED_SPEC §2.1): 24-byte header ``DOCP``, version 1, directory and
file tables; directory indices in the file table are 1-based, 0 = archive
root. Files are stored raw. The fixture has a root entry, models in nested
directories and their textures (PIC, DDS, DXTBZ2, ``.material``) in other
nested directories, so a PAK import must find textures through the cache
root.

    python build_pak_fixture.py [OUT.pak]

``archive_paths(pak, rule)`` returns the archive paths of every entry under
the 1-based rule (``"one"``) or the 0-based rule of the original MSH copy
(``"zero"``), which the harness needs to pick the asset identifier each
implementation lists, and to predict both extraction trees.
"""

from __future__ import annotations

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import parity_config as cfg  # noqa: E402

# (directory inside the archive or "" for the root, corpus-relative source path)
FIXTURE = [
    ("", None),  # readme.txt at the archive root (directory index 0)
    ("bindata\\models", "G66-Redux/Bindata/scorpion.xsi"),
    ("bindata\\models", "G66-Redux/Bindata/hunter.xsi"),
    ("bindata\\models", "G66-Redux/Bindata/dvhunt_skel.xsi"),
    ("bindata\\models", "G66-Redux/Bindata/birdy_fly.xsi"),
    ("bindata\\meshes", "G66-Redux/Bindata/ivdest00.msh"),
    ("bindata\\meshes", "Assimilation/Mesh/bvrecy00.msh"),
    ("images", "G66-Redux/Images/scorpion.1.pic"),
    ("images", "G66-Redux/Images/DVhuntBD01.dds"),
    ("images", "G66-Redux/Images/DVhuntMB01.dds"),
    ("images", "G66-Redux/Images/dvhunttg01.pic"),
    ("images", "G66-Redux/Images/ivdest00_flames.material"),
    ("images", "G66-Redux/Images/ivdest00_ivmisl00.material"),
    ("images", "G66-Redux/Images/ivdest00_ivtank00.material"),
    ("images", "G66-Redux/Images/ivdest_cockpit_ivcock.material"),
    ("images", "G66-Redux/Images/ivdest_cockpit_ivtank.material"),
    ("images\\nested\\dxtbz2", "G66-Redux/DXTBZ2/membrane.dxtbz2"),
    ("images\\nested\\dxtbz2", "G66-Redux/DXTBZ2/Scout1.dxtbz2"),
]

README = b"Synthetic Battlezone II PAK fixture for the BZ2 parity harness.\r\n"


def build(out_path, samples_dir=None):
    samples_dir = samples_dir or cfg.SAMPLES_DIR
    dirs = []
    entries = []  # (dir_index, name, bytes)
    for d, src in FIXTURE:
        if src is None:
            data, name = README, "readme.txt"
        else:
            full = os.path.join(samples_dir, src)
            if not os.path.isfile(full):
                continue
            with open(full, "rb") as fh:
                data = fh.read()
            name = os.path.basename(src)
        if d:
            if d not in dirs:
                dirs.append(d)
            idx = dirs.index(d) + 1
        else:
            idx = 0
        entries.append((idx, name, data))

    blob = bytearray(b"\0" * 24)
    offsets = []
    for _, _, data in entries:
        offsets.append(len(blob))
        blob += data
    dir_off = len(blob)
    for d in dirs:
        raw = d.encode("ascii")
        blob += struct.pack("<B", len(raw)) + raw
    file_off = len(blob)
    for (idx, name, data), off in zip(entries, offsets):
        raw = name.encode("ascii")
        blob += struct.pack("<IB", idx, len(raw)) + raw + struct.pack("<II", off, len(data))
    blob[0:24] = b"DOCP" + struct.pack("<IIIII", 1, len(dirs), dir_off, len(entries), file_off)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(bytes(blob))
    return out_path


def read_tables(pak_path):
    with open(pak_path, "rb") as fh:
        data = fh.read()
    magic = data[:4]
    if magic != b"DOCP":
        raise ValueError("not a PAK")
    _, ndirs, dir_off, nfiles, file_off = struct.unpack_from("<IIIII", data, 4)
    dirs = []
    p = dir_off
    for _ in range(ndirs):
        n = data[p]
        dirs.append(data[p + 1:p + 1 + n].decode("ascii"))
        p += 1 + n
    files = []
    p = file_off
    for _ in range(nfiles):
        idx, n = struct.unpack_from("<IB", data, p)
        name = data[p + 5:p + 5 + n].decode("ascii")
        off, size = struct.unpack_from("<II", data, p + 5 + n)
        files.append((idx, name, off, size))
        p += 13 + n
    return dirs, files


def archive_paths(pak_path, rule="one"):
    dirs, files = read_tables(pak_path)
    out = []
    for idx, name, _, _ in files:
        if rule == "one":
            d = dirs[idx - 1] if 1 <= idx <= len(dirs) else ""
        else:
            d = dirs[idx] if 0 <= idx < len(dirs) else ""
        out.append(f"{d}\\{name}" if d else name)
    return out


def predicted_tree(pak_path, rule="one"):
    """Relative extraction paths (``/``-separated) -> size, under the rule."""
    _, files = read_tables(pak_path)
    tree = {}
    for path, (_, _, _, size) in zip(archive_paths(pak_path, rule), files):
        parts = [p for p in path.replace("/", "\\").strip("\\").split("\\") if p not in ("", ".")]
        tree["/".join(parts)] = size
    return tree


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(cfg.OUT_DIR, "fixtures",
                                                              "bz2_fixture.pak")
    print(build(out))
    for one, zero in zip(archive_paths(out, "one"), archive_paths(out, "zero")):
        print(f"{one:55s} (0-based: {zero})")
