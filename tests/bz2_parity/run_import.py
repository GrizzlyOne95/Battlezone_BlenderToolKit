# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Run ONE import (or import+export, PAK import, PAK extract) and dump the scene.

Run with a Python that has ``bpy``; every call should be a fresh process::

    python run_import.py --impl original|new --format xsi|msh --file PATH \
        [--options JSON] --out DUMP.json
    python run_import.py --impl new --format xsi --file a.xsi --mode export \
        --export-path out.xsi [--export-options JSON] --out DUMP.json
    python run_import.py --impl original --format msh --file x.pak --mode pak_import \
        --pak-entry 'dir\\x.msh' --pak-cache /tmp/cache --out DUMP.json
    python run_import.py --impl new --format msh --file x.pak --mode pak_extract \
        --output-dir /tmp/extract --out DUMP.json
    python run_import.py --impl original --format msh --mode multi_select \
        --files a.msh b.msh --out DUMP.json

The original add-ons are treated as black boxes: they are imported and
registered, and only their effect on Blender data is recorded. Tracebacks of
the original are stored without source-code lines.

Exit status: 0 = done, 1 = the operator raised, 3 = operator/implementation
missing, 2 = harness error.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import parity_config as cfg  # noqa: E402


def sanitize_traceback(text, impl):
    """Drop source-code lines (and caret lines) from tracebacks of the original."""
    if impl != "original" or not text:
        return text
    keep = []
    for line in text.splitlines():
        if line.startswith("    ") or re.match(r"^\s*[\^~]+\s*$", line):
            continue
        keep.append(line)
    return "\n".join(keep)


def file_tree(root):
    """Relative path -> {size, sha1} of every file below root."""
    tree = {}
    if not root or not os.path.isdir(root):
        return tree
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as fh:
                data = fh.read()
            tree[rel] = {"size": len(data), "sha1": hashlib.sha1(data).hexdigest()}
    return tree


def get_operator(idname):
    import bpy
    cat, name = idname.split(".")
    group = getattr(bpy.ops, cat)
    if name not in dir(group):
        return None
    op = getattr(group, name)
    try:
        op.get_rna_type()
    except Exception:
        return None
    return op


def register_impl(impl, fmt, log):
    """Register the implementation; return a description string."""
    if impl == "original":
        if cfg.ORIGINAL_DIR not in sys.path:
            sys.path.insert(0, cfg.ORIGINAL_DIR)
        pkgs = [cfg.ORIGINAL_PACKAGES[fmt]] if cfg.ORIGINAL_PACKAGES.get(fmt) else []
        if fmt == "pak":
            pkgs = ["io_scene_bz2xsi", "io_scene_bz2msh"]
        for pkg in pkgs:
            mod = __import__(pkg)
            mod.register()
        return "original:" + "+".join(pkgs)
    if cfg.TOOLKIT_DIR not in sys.path:
        sys.path.insert(0, cfg.TOOLKIT_DIR)
    try:
        import bz98tools
        bz98tools.register()
        return "new:bz98tools"
    except Exception as exc:
        log.append(f"full bz98tools register failed: {type(exc).__name__}: {exc}")
        try:
            import bz98tools
            bz98tools.unregister()
        except Exception:
            pass
    import importlib
    bz2 = importlib.import_module("bz98tools.bz2")
    bz2.register()
    return "new:bz98tools.bz2"


def run_op(op, kwargs):
    t0 = time.time()
    result = op(**kwargs)
    return sorted(result), round(time.time() - t0, 3)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--impl", choices=("original", "new"), required=True)
    ap.add_argument("--format", choices=("xsi", "msh", "pak"), required=True)
    ap.add_argument("--mode", default="import",
                    choices=("import", "export", "pak_import", "pak_extract", "multi_select",
                             "probe"))
    ap.add_argument("--file")
    ap.add_argument("--files", nargs="*", default=[])
    ap.add_argument("--options", default="{}")
    ap.add_argument("--export-path")
    ap.add_argument("--export-options", default="{}")
    ap.add_argument("--pak-entry")
    ap.add_argument("--pak-cache")
    ap.add_argument("--output-dir")
    ap.add_argument("--extract-flavour", default="xsi", choices=("xsi", "msh"),
                    help="which original extractor to use in pak_extract mode")
    ap.add_argument("--workdir", help="scratch folder of this job (cwd, tokens)")
    ap.add_argument("--sandbox", default=None,
                    help="writable corpus mirror the file lives in (replaced by <SAMPLES>)")
    ap.add_argument("--no-evaluate", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    options = json.loads(args.options)
    export_options = json.loads(args.export_options)
    workdir = args.workdir or tempfile.mkdtemp(prefix="bz2parity_")
    os.makedirs(workdir, exist_ok=True)
    cwd = os.path.join(workdir, "cwd")
    os.makedirs(cwd, exist_ok=True)
    os.chdir(cwd)  # relative texture names are probed against the cwd

    meta = {
        "impl": args.impl, "format": args.format, "mode": args.mode,
        "options": options, "export_options": export_options,
        "status": "harness_error", "log": [],
    }
    tokens = [
        (workdir, "<TMP>"),
        (args.sandbox or os.path.join(cfg.SANDBOX_DIR, args.impl), "<SAMPLES>"),
        (cfg.SAMPLES_DIR, "<SAMPLES_REAL>"),
        (cfg.TOOLKIT_DIR, "<TOOLKIT>"),
        (cfg.ORIGINAL_DIR, "<ORIGINAL>"),
        (tempfile.gettempdir(), "<SYSTMP>"),
    ]
    dump = {}
    code = 2

    def finish():
        from dump_scene import normalise_paths
        dump["meta"] = normalise_paths(meta, tokens)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        opener = gzip.open if args.out.endswith(".gz") else open
        with opener(args.out, "wt", encoding="utf-8") as fh:
            json.dump(dump, fh, sort_keys=True, separators=(",", ":"))
        return code

    try:
        import bpy
        bpy.ops.wm.read_factory_settings(use_empty=True)
        # Deterministic texture search: no preference texture directory (the
        # Blender default "//" would make one original walk the filesystem root).
        try:
            bpy.context.preferences.filepaths.texture_directory = ""
        except Exception:
            pass
        meta["blender"] = bpy.app.version_string
        meta["registered"] = register_impl(args.impl, args.format, meta["log"])
    except Exception as exc:
        meta["status"] = "register_failed"
        meta["error"] = sanitize_traceback(traceback.format_exc(), args.impl)
        code = 3
        return finish()

    ops = cfg.OPERATORS[args.impl]
    if args.mode == "probe":
        meta["operators"] = {k: get_operator(v) is not None for k, v in ops.items()}
        meta["status"] = "ok"
        code = 0
        return finish()
    try:
        if args.mode == "pak_extract":
            key = "pak_extract_" + args.extract_flavour
            op = get_operator(ops[key])
            if op is None:
                meta["status"] = "operator_missing"
                meta["error"] = ops[key]
                code = 3
                return finish()
            out_dir = args.output_dir or os.path.join(workdir, "extract")
            meta["result"], meta["elapsed"] = run_op(op, {"filepath": args.file,
                                                          "output_dir": out_dir})
            dump["extract_tree"] = file_tree(out_dir)
            meta["status"] = "ok"
            code = 0
            return finish()

        fmt = args.format
        op = get_operator(ops[f"{fmt}_import"])
        if op is None:
            meta["status"] = "operator_missing"
            meta["error"] = ops[f"{fmt}_import"]
            code = 3
            return finish()
        kwargs = {}
        if args.mode == "pak_import":
            kwargs["filepath"] = args.file
            entry_key = "pak_xsi_path" if fmt == "xsi" else "pak_msh_path"
            kwargs[entry_key] = args.pak_entry
            kwargs["pak_cache_dir"] = args.pak_cache or os.path.join(workdir, "pak_cache")
        elif args.mode == "multi_select":
            files = args.files
            kwargs["filepath"] = files[0]
            kwargs["directory"] = os.path.dirname(files[0]) + os.sep
            kwargs["files"] = [{"name": os.path.basename(f)} for f in files]
        else:
            kwargs["filepath"] = args.file
        kwargs.update(options)
        meta["kwargs"] = {k: v for k, v in kwargs.items()}
        try:
            meta["result"], meta["elapsed"] = run_op(op, kwargs)
            meta["status"] = "ok"
            code = 0
        except Exception as exc:
            meta["status"] = "crash"
            meta["error"] = sanitize_traceback(f"{type(exc).__name__}: {exc}", args.impl)
            code = 1

        if args.mode == "pak_import":
            markers = (".io_scene_bz2xsi_pak_complete", ".bz98tools_bz2_pak_complete")
            dump["pak_cache_tree"] = sorted(
                "<pak_complete_marker>" if os.path.basename(p) in markers else p
                for p in file_tree(kwargs["pak_cache_dir"]))

        if args.mode == "export" and meta["status"] == "ok":
            eop = get_operator(ops["xsi_export"])
            if eop is None:
                meta["export_status"] = "operator_missing"
                code = 3
            else:
                ekw = {"filepath": args.export_path}
                ekw.update(export_options)
                try:
                    # Export works on the active collection; make it the scene's.
                    vl = bpy.context.view_layer
                    vl.active_layer_collection = vl.layer_collection
                    meta["export_result"], meta["export_elapsed"] = run_op(eop, ekw)
                    meta["export_status"] = "ok"
                except Exception as exc:
                    meta["export_status"] = "crash"
                    meta["export_error"] = sanitize_traceback(
                        f"{type(exc).__name__}: {exc}", args.impl)
                    code = 1
    except Exception:
        meta["status"] = "harness_error"
        meta["error"] = sanitize_traceback(traceback.format_exc(), args.impl)
        code = 2
        return finish()

    try:
        from dump_scene import dump_scene
        dump.update(dump_scene(tokens, evaluate=not args.no_evaluate))
    except Exception:
        meta["dump_error"] = traceback.format_exc()
        if code == 0:
            code = 2
    return finish()


if __name__ == "__main__":
    sys.exit(main())
