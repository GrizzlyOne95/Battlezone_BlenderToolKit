# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Diff two scene dumps (``dump_scene.py``) or two exported XSI files.

    python compare.py ORIGINAL.json NEW.json [--tol 1e-4] [--eval-tol 1e-4] [--out diff.json]
    python compare.py --xsi ORIGINAL.xsi NEW.xsi [--tol 1e-4]

Dump result ``status``: ``identical`` (no difference at all), ``within_tolerance``
(only numbers that differ by at most the tolerance) or ``mismatch``. Every
difference is filed under a category such as ``meshes.corner_normals`` or
``evaluated.meshes``, with a count, the largest numeric difference and the
first examples. Datablock names that differ only by Blender's ``.001``-style
suffix are paired and listed under ``name_mapping``.

XSI result ``status``: ``identical`` (same bytes), ``equivalent`` (same tokens,
numbers within tolerance) or ``different`` (with the first differing line).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

NAMED = ("objects", "meshes", "armatures", "materials", "images", "actions",
         "lights", "cameras")
DEEP = {"bones", "pose_bones", "fcurves", "uv_layers", "color_attributes", "weights",
        "shape_keys"}
SUFFIX = re.compile(r"\.\d{3}$")
MAX_EXAMPLES = 5


def category(path):
    if not path:
        return "root"
    top = path[0]
    parts = [top]
    if top in NAMED and len(path) > 2:
        field = path[2]
        parts.append(str(field))
        if field in DEEP and len(path) > 4 and isinstance(path[4], str):
            parts.append(path[4])
        elif field == "node_tree" and len(path) > 3:
            parts.append(str(path[3]))
            if path[3] == "nodes" and len(path) > 5:
                parts.append(str(path[5]))
    elif top == "evaluated" and len(path) > 2:
        parts.append(str(path[2]))
    elif top in ("scene", "counts", "collections", "extract_tree") and len(path) > 1:
        parts.append(str(path[1]) if top != "collections" else "tree")
    return ".".join(parts)


def short(v, limit=160):
    s = json.dumps(v, sort_keys=True)
    return s if len(s) <= limit else s[:limit] + "..."


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def looks_like_path(s):
    return isinstance(s, str) and ("/" in s or "\\" in s)


class Diff:
    def __init__(self, tol, eval_tol, basename_paths=False):
        self.tol = tol
        self.eval_tol = eval_tol
        self.basename_paths = basename_paths
        self.cats = {}
        self.any_exact_diff = False

    def _cat(self, path):
        c = category(path)
        if c not in self.cats:
            self.cats[c] = {"mismatch": 0, "within_tol": 0, "max_abs": 0.0, "examples": []}
        return self.cats[c]

    def mismatch(self, path, a, b, note=None):
        c = self._cat(path)
        c["mismatch"] += 1
        if len(c["examples"]) < MAX_EXAMPLES:
            ex = {"path": "/".join(str(p) for p in path), "original": short(a), "new": short(b)}
            if note:
                ex["note"] = note
            c["examples"].append(ex)

    def walk(self, a, b, path):
        tol = self.eval_tol if path and path[0] == "evaluated" else self.tol
        if is_number(a) and is_number(b):
            if a == b:
                return
            d = abs(float(a) - float(b))
            c = self._cat(path)
            if d <= tol:
                c["within_tol"] += 1
                c["max_abs"] = max(c["max_abs"], d)
                self.any_exact_diff = True
            else:
                c["max_abs"] = max(c["max_abs"], d)
                self.mismatch(path, a, b)
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b), key=str):
                if k not in a:
                    self.mismatch(path + [k], "<absent>", b[k], "only in new")
                elif k not in b:
                    self.mismatch(path + [k], a[k], "<absent>", "only in original")
                else:
                    self.walk(a[k], b[k], path + [k])
            return
        if isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                self.mismatch(path, f"<{len(a)} items>", f"<{len(b)} items>",
                              "list length differs")
                return
            for i, (x, y) in enumerate(zip(a, b)):
                self.walk(x, y, path + [i])
            return
        if a == b:
            return
        if self.basename_paths and looks_like_path(a) and looks_like_path(b):
            if re.split(r"[\\/]", a)[-1] == re.split(r"[\\/]", b)[-1]:
                c = self._cat(path)
                c["within_tol"] += 1
                self.any_exact_diff = True
                return
        self.mismatch(path, a, b)


def pair_names(a, b):
    """Map names of b onto names of a where they differ only by a .NNN suffix."""
    only_a = [k for k in a if k not in b]
    only_b = [k for k in b if k not in a]
    base_a = {}
    for k in only_a:
        base_a.setdefault(SUFFIX.sub("", k), []).append(k)
    base_b = {}
    for k in only_b:
        base_b.setdefault(SUFFIX.sub("", k), []).append(k)
    mapping = {}
    for base, ks in base_a.items():
        kb = base_b.get(base, [])
        if len(ks) == 1 and len(kb) == 1:
            mapping[kb[0]] = ks[0]
    return mapping


def _sort_action_slots(actions):
    if not isinstance(actions, dict):
        return actions
    out = {}
    for name, act in actions.items():
        if isinstance(act, dict) and isinstance(act.get("slots"), list):
            act = dict(act)
            act["slots"] = sorted(act["slots"], key=lambda s: str(s.get("identifier")))
        out[name] = act
    return out


def compare_dumps(a, b, tol=1e-4, eval_tol=None, basename_paths=False):
    eval_tol = tol if eval_tol is None else eval_tol
    d = Diff(tol, eval_tol, basename_paths)
    notes = []
    for key in sorted(set(a) | set(b)):
        if key == "meta":
            continue
        if key not in a:
            d.mismatch([key], "<absent>", "<section>", "section only in new")
            continue
        if key not in b:
            d.mismatch([key], "<section>", "<absent>", "section only in original")
            continue
        va, vb = a[key], b[key]
        if key == "actions":
            # The original MSH importer creates the extra slots for channels a clip
            # does not key in an order that changes from run to run, so slots are
            # compared as a set (sorted by identifier).
            va, vb = _sort_action_slots(va), _sort_action_slots(vb)
        if key in NAMED and isinstance(va, dict) and isinstance(vb, dict):
            mapping = pair_names(va, vb)
            if mapping:
                vb = {mapping.get(k, k): v for k, v in vb.items()}
                for nb, na in sorted(mapping.items()):
                    notes.append(f"{key}: new '{nb}' paired with original '{na}' "
                                 "(names differ only by a numeric suffix)")
        d.walk(va, vb, [key])
    mism = {c: v for c, v in d.cats.items() if v["mismatch"]}
    tolc = {c: v for c, v in d.cats.items() if not v["mismatch"] and v["within_tol"]}
    if mism or notes:
        status = "mismatch"
    elif tolc:
        status = "within_tolerance"
    else:
        status = "identical"
    return {
        "status": status,
        "tolerance": tol,
        "eval_tolerance": eval_tol,
        "mismatch_categories": mism,
        "within_tolerance_categories": {c: {"count": v["within_tol"], "max_abs": v["max_abs"]}
                                        for c, v in tolc.items()},
        "name_mapping": notes,
    }


# ---------------------------------------------------------------------------
# XSI text comparison

TOKEN = re.compile(r'[;,{}"]|[^\s;,{}"]+')


def _tokens(text):
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for t in TOKEN.findall(line):
            out.append((lineno, t))
    return out


def _num(t):
    try:
        return float(t)
    except ValueError:
        return None


def compare_xsi_files(path_a, path_b, tol=1e-4):
    if not os.path.exists(path_a) or not os.path.exists(path_b):
        return {"status": "missing",
                "original_exists": os.path.exists(path_a), "new_exists": os.path.exists(path_b)}
    with open(path_a, "rb") as fh:
        ba = fh.read()
    with open(path_b, "rb") as fh:
        bb = fh.read()
    if ba == bb:
        return {"status": "identical", "bytes": len(ba)}
    ta = _tokens(ba.decode("latin-1"))
    tb = _tokens(bb.decode("latin-1"))
    la = ba.decode("latin-1").splitlines()
    lb = bb.decode("latin-1").splitlines()
    res = {"status": "equivalent", "bytes": [len(ba), len(bb)], "lines": [len(la), len(lb)],
           "tokens": [len(ta), len(tb)], "numeric_within_tol": 0, "max_abs": 0.0,
           "line_ending_only": ba.replace(b"\r\n", b"\n") == bb.replace(b"\r\n", b"\n")}
    diffs = 0
    first = None
    for (lna, x), (lnb, y) in zip(ta, tb):
        if x == y:
            continue
        fx, fy = _num(x), _num(y)
        if fx is not None and fy is not None:
            dd = abs(fx - fy)
            res["max_abs"] = max(res["max_abs"], dd)
            if dd <= tol:
                res["numeric_within_tol"] += 1
                continue
        diffs += 1
        if first is None:
            first = {"original_line": lna, "new_line": lnb,
                     "original": la[lna - 1][:200], "new": lb[lnb - 1][:200],
                     "original_token": x, "new_token": y}
    if len(ta) != len(tb):
        diffs += 1
        if first is None:
            n = min(len(ta), len(tb))
            first = {"note": f"token count differs ({len(ta)} vs {len(tb)}) after token {n}"}
    if diffs:
        res["status"] = "different"
        res["differing_tokens"] = diffs
        res["first_difference"] = first
        res["differing_lines"] = sum(1 for x, y in zip(la, lb) if x != y) + abs(len(la) - len(lb))
    return res


def load_dump(path):
    import gzip
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def summarize(result):
    lines = [f"status: {result['status']}"]
    for c, v in sorted(result.get("mismatch_categories", {}).items()):
        lines.append(f"  MISMATCH {c}: {v['mismatch']} (max abs {v['max_abs']:.3g})")
        for ex in v["examples"][:2]:
            lines.append(f"      {ex['path']}: {ex['original']} != {ex['new']}"
                         + (f" ({ex['note']})" if ex.get("note") else ""))
    for c, v in sorted(result.get("within_tolerance_categories", {}).items()):
        lines.append(f"  within tol {c}: {v['count']} (max abs {v['max_abs']:.3g})")
    for n in result.get("name_mapping", []):
        lines.append(f"  name: {n}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare two parity dumps or two XSI exports")
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--xsi", action="store_true", help="compare two exported .xsi files")
    ap.add_argument("--tol", type=float, default=1e-4)
    ap.add_argument("--eval-tol", type=float, default=None)
    ap.add_argument("--basename-paths", action="store_true",
                    help="treat file paths with the same basename as equal")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    if args.xsi:
        res = compare_xsi_files(args.a, args.b, args.tol)
        text = json.dumps(res, indent=1)
    else:
        a = load_dump(args.a)
        b = load_dump(args.b)
        res = compare_dumps(a, b, args.tol, args.eval_tol, args.basename_paths)
        text = summarize(res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1, sort_keys=True)
    print(text)
    return 0 if res["status"] in ("identical", "within_tolerance", "equivalent") else 1


if __name__ == "__main__":
    sys.exit(main())
