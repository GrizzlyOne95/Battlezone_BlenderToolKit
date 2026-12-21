# Battlezone Blender ToolKit
# Copyright (C) 2026 "GrizzlyOne95" and contributors
#
# This file is part of Battlezone Blender ToolKit, which is distributed
# under the terms of the GNU General Public License v3.0.
# See the LICENSE file or <https://www.gnu.org/licenses/>.

"""Black-box parity run: original BZ2 add-ons vs. the toolkit's clean-room code.

    python tests/bz2_parity/run_parity.py [--format xsi|msh] [--files SUBSTR ...]
        [--profiles NAME ...] [--impl both|original|new] [--workers 4]
        [--timeout 300] [--tol 1e-4] [--refresh-original] [--recheck-original N]

Run it with the Python that has ``bpy`` (``BZ2_BPY_PYTHON`` overrides the
interpreter used for the per-import child processes). Every import runs in a
fresh process with a factory-empty scene (``run_import.py``) and is dumped
with ``dump_scene.py``; ``compare.py`` diffs the two dumps.

Original dumps are cached under ``<out>/original/`` and reused while the input
file, options and harness version are unchanged; new dumps go to
``<out>/new/``. The summary is ``<out>/REPORT.md``; per-file diffs are under
``<out>/diffs/``.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build_pak_fixture as pakfix  # noqa: E402
import compare  # noqa: E402
import parity_config as cfg  # noqa: E402

HARNESS_VERSION = "2"
RUN_IMPORT = os.path.join(HERE, "run_import.py")
EXT = {"xsi": ".xsi", "msh": ".msh"}
PRINT_LOCK = threading.Lock()


def log(msg):
    with PRINT_LOCK:
        print(msg, flush=True)


# ---------------------------------------------------------------------------
# sandbox and corpus

def link_tree(rel_dir, dest_root):
    """Writable private copy of one corpus folder subtree for a single job.

    Texture lookup only looks inside the model's folder (and, recursively, its
    subfolders), and PIC/DXTBZ2 conversion writes ``.png``/``.dds`` files there.
    Each job therefore gets its own mirror of that subtree, laid out at the same
    corpus-relative path below ``dest_root``: files are hard links (copies where
    linking fails), except ``.png``/``.dds``, which are copied so a write never
    reaches the corpus. Jobs cannot see each other's converted files.
    """
    src_root = os.path.join(cfg.SAMPLES_DIR, rel_dir)
    for dirpath, dirnames, filenames in os.walk(src_root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        rel = os.path.relpath(dirpath, cfg.SAMPLES_DIR)
        out = os.path.join(dest_root, rel)
        os.makedirs(out, exist_ok=True)
        for fn in filenames:
            s, d = os.path.join(dirpath, fn), os.path.join(out, fn)
            if fn.lower().endswith((".png", ".dds")):
                shutil.copy2(s, d)
                continue
            try:
                os.link(s, d)
            except OSError:
                shutil.copy2(s, d)
    return dest_root


def corpus(fmt):
    files = []
    ext = EXT[fmt]
    subdirs = cfg.XSI_SUBDIRS if fmt == "xsi" else cfg.MSH_SUBDIRS
    for sub in subdirs:
        base = os.path.join(cfg.SAMPLES_DIR, sub)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for fn in filenames:
                if fn.lower().endswith(ext):
                    rel = os.path.relpath(os.path.join(dirpath, fn), cfg.SAMPLES_DIR)
                    files.append(rel.replace(os.sep, "/"))
    return sorted(files)


def fixture_path():
    path = os.path.join(cfg.OUT_DIR, "fixtures", "bz2_fixture.pak")
    pakfix.build(path)
    return path


def safe_name(rel):
    s = re.sub(r"[^A-Za-z0-9._-]+", "__", rel)
    return s[-180:]


def file_sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# jobs

class Job:
    def __init__(self, fmt, profile, rel, spec):
        self.fmt = fmt
        self.profile = profile
        self.rel = rel
        self.spec = spec
        self.key = f"{fmt}/{profile}/{rel}"
        self.safe = safe_name(rel)

    def paths(self, impl):
        base = os.path.join(cfg.OUT_DIR, impl, self.fmt, self.profile)
        return {
            "dump": os.path.join(base, self.safe + ".json.gz"),
            "status": os.path.join(base, self.safe + ".status.json"),
            "export": os.path.join(base, self.safe + ".export.xsi"),
            "log": os.path.join(cfg.OUT_DIR, impl, "logs", self.fmt, self.profile,
                                self.safe + ".log"),
            "work": os.path.join(cfg.OUT_DIR, "work", impl, self.fmt, self.profile, self.safe),
        }


def make_jobs(formats, profiles, file_filters, fixture):
    jobs = []
    for fmt in formats:
        files = corpus(fmt)
        if file_filters:
            files = [f for f in files if any(s.lower() in f.lower() for s in file_filters)]
        for prof in profiles.get(fmt, []):
            spec = cfg.PROFILES[fmt][prof]
            mode = spec.get("mode", "import")
            if mode == "pak_import":
                entries = [p for p in pakfix.archive_paths(fixture, "one")
                           if p.lower().endswith(EXT[fmt])]
                for e in entries:
                    if not file_filters or any(s.lower() in e.lower() for s in file_filters):
                        jobs.append(Job(fmt, prof, "pak/" + e.replace("\\", "/"), spec))
            elif mode == "pak_extract":
                jobs.append(Job(fmt, prof, "pak/bz2_fixture.pak", spec))
            elif mode == "multi_select":
                by_dir = {}
                for f in corpus(fmt):
                    by_dir.setdefault(os.path.dirname(f), []).append(f)
                for f in files:
                    sib = by_dir[os.path.dirname(f)]
                    if len(sib) >= 2:
                        jobs.append(Job(fmt, prof, f, spec))
            else:
                for f in files:
                    jobs.append(Job(fmt, prof, f, spec))
    return jobs


def cache_key(job, fixture):
    h = hashlib.sha1()
    h.update(HARNESS_VERSION.encode())
    h.update(json.dumps(job.spec, sort_keys=True).encode())
    if job.rel.startswith("pak/"):
        h.update(file_sha1(fixture).encode())
        h.update(job.rel.encode())
    else:
        h.update(file_sha1(os.path.join(cfg.SAMPLES_DIR, job.rel)).encode())
    return h.hexdigest()


def sanitize_output(text, impl):
    if impl != "original":
        return text
    keep = []
    for line in text.splitlines():
        if line.startswith("    ") or re.match(r"^\s*[\^~]+\s*$", line):
            continue
        keep.append(line)
    return "\n".join(keep)


def child(impl, args, timeout, logf):
    cmd = [cfg.BPY_PYTHON, RUN_IMPORT, "--impl", impl] + args
    t0 = time.time()
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                            errors="replace")
        rc, out = cp.returncode, (cp.stdout or "") + "\n--- stderr ---\n" + (cp.stderr or "")
    except subprocess.TimeoutExpired as exc:
        rc = "timeout"
        partial = exc.stdout or ""
        if isinstance(partial, bytes):
            partial = partial.decode("utf-8", "replace")
        out = f"timeout after {timeout}s\n{partial}"
    elapsed = round(time.time() - t0, 2)
    os.makedirs(os.path.dirname(logf), exist_ok=True)
    with open(logf, "a", encoding="utf-8") as fh:
        fh.write(f"$ {' '.join(cmd[1:])}\n(rc={rc}, {elapsed}s)\n")
        fh.write(sanitize_output(out, impl)[-200000:])
        fh.write("\n\n")
    return rc, elapsed


def read_meta(dump_path):
    try:
        return compare.load_dump(dump_path).get("meta", {})
    except Exception:
        return {}


def classify(rc, meta):
    if rc == "timeout":
        return "timeout"
    st = meta.get("status")
    if st in ("operator_missing", "register_failed"):
        return "missing"
    if rc == 0 and st == "ok":
        return "ok"
    if st == "crash":
        return "crash"
    if isinstance(rc, int) and rc < 0:
        return "crash_signal"
    return "harness_error" if st in (None, "harness_error") else st


def last_error_line(meta):
    err = meta.get("error") or meta.get("export_error") or ""
    lines = [ln for ln in err.splitlines() if ln.strip() and not ln.startswith(("  File",
                                                                               "Location:",
                                                                               "Traceback"))]
    return (lines[-1] if lines else err.strip())[:300]


def run_job(job, impl, fixture, timeout):
    p = job.paths(impl)
    os.makedirs(os.path.dirname(p["dump"]), exist_ok=True)
    if os.path.isdir(p["work"]):
        shutil.rmtree(p["work"], ignore_errors=True)
    os.makedirs(p["work"], exist_ok=True)
    if os.path.exists(p["log"]):
        os.remove(p["log"])
    for k in ("dump", "export"):
        if os.path.exists(p[k]):
            os.remove(p[k])
    mode = job.spec.get("mode", "import")
    sandbox = os.path.join(p["work"], "tree")
    if mode in ("import", "multi_select", "export", "export_reimport"):
        link_tree(os.path.dirname(job.rel), sandbox)
    common = ["--format", job.fmt, "--workdir", p["work"], "--sandbox", sandbox]
    opts = json.dumps(job.spec.get("options", {}))
    rec = {"key": job.key, "impl": impl, "mode": mode}
    t0 = time.time()

    if mode in ("import", "multi_select"):
        src = os.path.join(sandbox, job.rel)
        if mode == "multi_select":
            sib = sorted(f for f in os.listdir(os.path.dirname(src))
                         if f.lower().endswith(EXT[job.fmt]))
            i = sib.index(os.path.basename(src))
            other = sib[(i + 1) % len(sib)]
            args = common + ["--mode", "multi_select", "--files", src,
                             os.path.join(os.path.dirname(src), other)]
        else:
            args = common + ["--file", src]
        rc, _ = child(impl, args + ["--options", opts, "--out", p["dump"]], timeout, p["log"])
    elif mode in ("export", "export_reimport"):
        src = os.path.join(sandbox, job.rel)
        export_to = p["export"] if mode == "export" else os.path.join(p["work"], "export.xsi")
        first_out = p["dump"] if mode == "export" else os.path.join(p["work"], "first.json.gz")
        rc, _ = child(impl, common + ["--file", src, "--mode", "export", "--options", opts,
                                      "--export-path", export_to,
                                      "--export-options",
                                      json.dumps(job.spec.get("export_options", {})),
                                      "--out", first_out], timeout, p["log"])
        meta = read_meta(first_out)
        rec["export_status"] = meta.get("export_status")
        if mode == "export_reimport":
            if rc == 0 and os.path.exists(export_to):
                ropts = json.dumps(job.spec.get("reimport_options", {}))
                rc, _ = child(impl, common + ["--file", export_to, "--options", ropts,
                                              "--out", p["dump"]], timeout, p["log"])
            elif os.path.exists(first_out):
                shutil.copy(first_out, p["dump"])
    elif mode == "pak_import":
        entry = job.rel[len("pak/"):].replace("/", "\\")
        if impl == "original" and job.fmt == "msh":
            # The original MSH copy lists entries under its 0-based directory
            # rule (DECISIONS D-S1); select the same file by table position.
            ones = pakfix.archive_paths(fixture, "one")
            entry = pakfix.archive_paths(fixture, "zero")[ones.index(entry)]
        rc, _ = child(impl, common + ["--file", fixture, "--mode", "pak_import",
                                      "--pak-entry", entry,
                                      "--pak-cache", os.path.join(p["work"], "pak_cache"),
                                      "--options", opts, "--out", p["dump"]],
                      timeout, p["log"])
    elif mode == "pak_extract":
        rc, _ = child(impl, ["--format", "pak", "--workdir", p["work"], "--sandbox", sandbox,
                             "--mode", "pak_extract", "--extract-flavour", job.fmt,
                             "--file", fixture,
                             "--output-dir", os.path.join(p["work"], "extract"),
                             "--out", p["dump"]], timeout, p["log"])
    else:
        raise ValueError(mode)

    meta = read_meta(p["dump"]) if os.path.exists(p["dump"]) else {}
    rec["status"] = classify(rc, meta)
    if rec["status"] == "ok" and mode == "export" and meta.get("export_status") != "ok":
        rec["status"] = "missing" if meta.get("export_status") == "operator_missing" \
            else "export_crash"
    if rec["status"] not in ("ok",):
        rec["error"] = last_error_line(meta) or f"rc={rc}"
    rec["elapsed"] = round(time.time() - t0, 2)
    rec["cache_key"] = cache_key(job, fixture)
    with open(p["status"], "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
    shutil.rmtree(p["work"], ignore_errors=True)
    return rec


def load_status(job, impl):
    try:
        with open(job.paths(impl)["status"], encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# comparison

def strip_for_profile(dump, job):
    if job.fmt == "msh" and job.spec.get("mode") == "pak_import" and "pak_cache_tree" in dump:
        dump = dict(dump)
        dump["pak_cache_tree"] = sorted(t.split("/")[-1] for t in dump["pak_cache_tree"])
    return dump


def compare_job(job, ro, rn, tol, eval_tol, fixture):
    """Return an outcome dict for one job."""
    out = {"key": job.key, "fmt": job.fmt, "profile": job.profile, "file": job.rel}
    so = ro["status"] if ro else "not_run"
    sn = rn["status"] if rn else "not_run"
    out["original_status"], out["new_status"] = so, sn
    if ro and ro.get("error"):
        out["original_error"] = ro["error"]
    if rn and rn.get("error"):
        out["new_error"] = rn["error"]
    mode = job.spec.get("mode", "import")

    if so != "ok":
        if sn == "ok":
            out["outcome"] = "original_crash_new_ok"
        elif sn in ("missing", "not_run"):
            out["outcome"] = "original_crash_new_missing"
        else:
            out["outcome"] = "both_crash"
        return out
    if sn in ("missing", "not_run"):
        out["outcome"] = "new_missing"
        return out
    if sn != "ok":
        out["outcome"] = "new_crash" if sn != "timeout" else "new_timeout"
        return out

    po, pn = job.paths("original"), job.paths("new")
    a = strip_for_profile(compare.load_dump(po["dump"]), job)
    b = strip_for_profile(compare.load_dump(pn["dump"]), job)

    if mode == "pak_extract":
        res = pak_extract_compare(a, b, job, fixture)
        out.update(res)
        return out

    basename = job.fmt == "msh" and mode == "pak_import"
    res = compare.compare_dumps(a, b, tol, eval_tol, basename_paths=basename)
    out["diff"] = res
    outcome = res["status"]
    if mode == "export":
        x = compare.compare_xsi_files(po["export"], pn["export"], tol)
        out["xsi_text"] = x
        if x["status"] == "different" or x["status"] == "missing":
            outcome = "mismatch"
        elif x["status"] == "equivalent" and outcome == "identical":
            outcome = "within_tolerance"
    if basename and outcome != "mismatch":
        out["expected_deviation"] = "D-S1 (archive paths compared by basename)"
    out["outcome"] = outcome
    return out


def pak_extract_compare(a, b, job, fixture):
    ta = {k: v["size"] for k, v in a.get("extract_tree", {}).items()}
    tb = {k: v["size"] for k, v in b.get("extract_tree", {}).items()}
    pred_one = pakfix.predicted_tree(fixture, "one")
    pred_zero = pakfix.predicted_tree(fixture, "zero")
    res = {"new_matches_1based": tb == pred_one,
           "original_matches_0based": ta == pred_zero,
           "original_matches_1based": ta == pred_one}
    if ta == tb:
        same_content = all(a["extract_tree"][k]["sha1"] == b["extract_tree"][k]["sha1"]
                           for k in ta)
        res["outcome"] = "identical" if same_content else "mismatch"
    elif job.fmt == "msh" and ta == pred_zero and tb == pred_one:
        res["outcome"] = "expected_deviation"
        res["expected_deviation"] = ("D-S1: original MSH extractor files entries by 0-based "
                                     "directory index; new code is 1-based")
    else:
        res["outcome"] = "mismatch"
        res["only_original"] = sorted(set(ta) - set(tb))[:20]
        res["only_new"] = sorted(set(tb) - set(ta))[:20]
    return res


# ---------------------------------------------------------------------------
# report

OUTCOME_COLS = [
    ("identical", "identical"),
    ("within_tolerance", "within tol"),
    ("expected_deviation", "expected dev."),
    ("mismatch", "mismatch"),
    ("original_crash_new_ok", "orig crash / new ok"),
    ("both_crash", "both crash"),
    ("original_crash_new_missing", "orig crash / new missing"),
    ("new_crash", "new crash"),
    ("new_timeout", "new timeout"),
    ("new_missing", "new missing"),
]


def write_report(outcomes, jobs, meta, path):
    by_prof = {}
    for o in outcomes:
        by_prof.setdefault((o["fmt"], o["profile"]), []).append(o)
    L = []
    L.append("# BZ2 XSI/MSH clean-room parity report")
    L.append("")
    L.append(f"Generated {meta['generated']} by `tests/bz2_parity/run_parity.py` "
             f"(harness v{HARNESS_VERSION}).")
    L.append("")
    L.append(f"* Blender: {meta.get('blender', '?')}; workers: {meta['workers']}; "
             f"per-import timeout: {meta['timeout']} s; float tolerance {meta['tol']} "
             f"(evaluated geometry {meta['eval_tol']}).")
    L.append(f"* Corpus: {meta['corpus_counts']}; PAK fixture: `{meta['fixture']}` "
             f"({meta['fixture_entries']} entries).")
    L.append(f"* New implementation probe: {meta['new_probe']}")
    ran = meta.get("impls_run") or []
    L.append(f"* Wall time of this run: {meta['wall']} s; "
             + (f"original jobs run: {meta['original_ran']}, reused from cache: "
                f"{meta['original_cached']}; " if "original" in ran
                else "original dumps taken from the cache; ")
             + (f"new jobs run: {meta['new_ran']}." if "new" in ran
                else "new dumps taken from the last new run."))
    L.append("")
    L.append("Outcomes compare the dump of the original add-on with the dump of the new code "
             "for the same file and options. 'within tol' = only numeric differences up to the "
             "tolerance. 'orig crash / new ok' is the expected result where DECISIONS rule 2 "
             "fixes an original crash. Differences are described as data only.")
    L.append("")
    L.append("## Summary per format and profile")
    L.append("")
    hdr = "| format | profile | files | " + " | ".join(c[1] for c in OUTCOME_COLS) + " |"
    L.append(hdr)
    L.append("|" + "---|" * (3 + len(OUTCOME_COLS)))
    totals = {}
    for (fmt, prof), lst in sorted(by_prof.items(), key=lambda kv: (
            kv[0][0], list(cfg.PROFILES[kv[0][0]]).index(kv[0][1]))):
        cnt = {}
        for o in lst:
            cnt[o["outcome"]] = cnt.get(o["outcome"], 0) + 1
            totals[o["outcome"]] = totals.get(o["outcome"], 0) + 1
        L.append(f"| {fmt} | {prof} | {len(lst)} | "
                 + " | ".join(str(cnt.get(c[0], 0) or "") for c in OUTCOME_COLS) + " |")
    L.append(f"| **all** | | {len(outcomes)} | "
             + " | ".join(str(totals.get(c[0], 0) or "") for c in OUTCOME_COLS) + " |")
    L.append("")

    # Mismatch categories
    L.append("## Mismatch categories (number of files affected)")
    L.append("")
    L.append("A file is listed under every category in which it has at least one value "
             "outside the tolerance; `evaluated` alone means the set of evaluated frames "
             "differs. Details: `diffs/`.")
    L.append("")
    any_mm = False
    for (fmt, prof), lst in sorted(by_prof.items()):
        cats = {}
        maxabs = {}
        xsi_text = {}
        for o in lst:
            if o["outcome"] != "mismatch":
                continue
            for c, v in (o.get("diff") or {}).get("mismatch_categories", {}).items():
                cats[c] = cats.get(c, 0) + 1
                maxabs[c] = max(maxabs.get(c, 0.0), v.get("max_abs") or 0.0)
            if (o.get("diff") or {}).get("name_mapping"):
                cats["(names differ by .NNN suffix)"] = cats.get(
                    "(names differ by .NNN suffix)", 0) + 1
            if o.get("xsi_text"):
                st = o["xsi_text"]["status"]
                xsi_text[st] = xsi_text.get(st, 0) + 1
            if "only_original" in o:
                cats["extract_tree"] = cats.get("extract_tree", 0) + 1
        if not cats and not xsi_text:
            continue
        any_mm = True
        L.append(f"### {fmt} / {prof}")
        L.append("")
        for c, n in sorted(cats.items(), key=lambda kv: (-kv[1], kv[0])):
            L.append(f"* `{c}`: {n} file(s)"
                     + (f", largest numeric difference {maxabs[c]:.3g}" if maxabs.get(c) else ""))
        if xsi_text:
            L.append(f"* exported XSI text: {xsi_text}")
        L.append("")
    if not any_mm:
        L.append("None.")
        L.append("")

    # Expected deviations
    L.append("## Expected deviations")
    L.append("")
    for o in outcomes:
        if o.get("expected_deviation") or o["outcome"] == "expected_deviation":
            L.append(f"* {o['fmt']}/{o['profile']} `{o['file']}`: {o['outcome']} — "
                     f"{o.get('expected_deviation', '')}"
                     + (f" (original tree = 0-based prediction: "
                        f"{o.get('original_matches_0based')}, new tree = 1-based prediction: "
                        f"{o.get('new_matches_1based')})" if "new_matches_1based" in o else ""))
    L.append("")

    # Original crashes
    L.append("## Crashes of the original (by exception)")
    L.append("")
    oc = {}
    for o in outcomes:
        if o["original_status"] != "ok":
            k = (o["fmt"], o.get("original_error") or o["original_status"])
            oc.setdefault(k, []).append(f"{o['profile']}:{o['file']}")
    if not oc:
        L.append("None.")
    for (fmt, err), items in sorted(oc.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        files = sorted({i.split(":", 1)[1] for i in items})
        L.append(f"* **{fmt}** `{err}` — {len(items)} job(s), {len(files)} file(s): "
                 + ", ".join(f"`{f}`" for f in files[:8]) + (" ..." if len(files) > 8 else ""))
    L.append("")

    # New crashes
    L.append("## Crashes / errors of the new code")
    L.append("")
    nc = {}
    for o in outcomes:
        if o["new_status"] not in ("ok", "missing", "not_run") and o["original_status"] == "ok":
            k = (o["fmt"], o.get("new_error") or o["new_status"])
            nc.setdefault(k, []).append(f"{o['profile']}:{o['file']}")
    if not nc:
        L.append("None.")
    for (fmt, err), items in sorted(nc.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        L.append(f"* **{fmt}** `{err}` — {len(items)} job(s): "
                 + ", ".join(f"`{i}`" for i in items[:6]) + (" ..." if len(items) > 6 else ""))
    L.append("")

    if meta.get("determinism"):
        L.append("## Determinism of the original (re-run vs. cache)")
        L.append("")
        for line in meta["determinism"]:
            L.append(f"* {line}")
        L.append("")

    L.append("## Files")
    L.append("")
    L.append("* Per-job diffs: `diffs/<format>/<profile>/<file>.json` (non-identical jobs only).")
    L.append("* Dumps: `original/` (cache) and `new/`; child logs under `<impl>/logs/`.")
    L.append("* Machine-readable outcomes: `outcomes.json`.")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


# ---------------------------------------------------------------------------

def probe_new(timeout):
    work = os.path.join(cfg.OUT_DIR, "work", "probe")
    os.makedirs(work, exist_ok=True)
    out = os.path.join(work, "probe.json.gz")
    if os.path.exists(out):
        os.remove(out)
    rc, _ = child("new", ["--format", "xsi", "--mode", "probe", "--workdir", work,
                          "--out", out], timeout, os.path.join(work, "probe.log"))
    meta = read_meta(out)
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--format", choices=("xsi", "msh"), action="append")
    ap.add_argument("--files", nargs="*", default=[],
                    help="only corpus files whose relative path contains one of these")
    ap.add_argument("--profiles", nargs="*", default=[])
    ap.add_argument("--impl", choices=("both", "original", "new"), default="both")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--tol", type=float, default=1e-4)
    ap.add_argument("--eval-tol", type=float, default=None)
    ap.add_argument("--refresh-original", action="store_true",
                    help="re-run original jobs even when cached")
    ap.add_argument("--recheck-original", type=int, default=0, metavar="N",
                    help="re-run N random cached original jobs and compare with the cache")
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--report-only", action="store_true",
                    help="run nothing; compare the dumps already on disk and write the report")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)

    workers = max(1, min(4, args.workers))
    formats = args.format or ["xsi", "msh"]
    profiles = {}
    for fmt in formats:
        names = [p for p in (args.profiles or cfg.DEFAULT_PROFILES[fmt])
                 if p in cfg.PROFILES[fmt]]
        profiles[fmt] = names
    os.makedirs(cfg.OUT_DIR, exist_ok=True)
    t_start = time.time()
    fixture = fixture_path()
    jobs = make_jobs(formats, profiles, args.files, fixture)
    log(f"{len(jobs)} jobs ({', '.join(f'{f}: {len(profiles[f])} profiles' for f in formats)})")

    impls = ["original", "new"] if args.impl == "both" else [args.impl]
    if args.report_only:
        impls = []
    stats = {"original_ran": 0, "original_cached": 0, "new_ran": 0}
    new_probe = "not probed"
    new_available = False
    if "new" in impls:
        pm = probe_new(args.timeout)
        ops = pm.get("operators") or {}
        new_probe = (f"registered via {pm.get('registered')}, operators: "
                     + ", ".join(f"{k}={'yes' if v else 'no'}" for k, v in sorted(ops.items()))
                     if pm.get("status") == "ok" else
                     f"{pm.get('status', 'failed')}: {last_error_line(pm) or 'no output'}")
        new_available = any(ops.values())
        log("new implementation: " + new_probe)

    blender_version = None
    for impl in impls:
        if impl == "new" and not new_available:
            log("[new] not available: every new job is recorded as missing")
        todo = []
        for job in jobs:
            if impl == "original" and not args.refresh_original:
                st = load_status(job, "original")
                if (st and st.get("cache_key") == cache_key(job, fixture)
                        and (st["status"] != "ok" or os.path.exists(job.paths("original")["dump"]))):
                    stats["original_cached"] += 1
                    continue
            if impl == "new" and not new_available:
                p = job.paths("new")
                os.makedirs(os.path.dirname(p["status"]), exist_ok=True)
                with open(p["status"], "w", encoding="utf-8") as fh:
                    json.dump({"key": job.key, "impl": "new", "status": "missing",
                               "error": "new implementation not available"}, fh)
                continue
            todo.append(job)
        log(f"[{impl}] running {len(todo)} jobs with {workers} workers")
        done = 0
        t0 = time.time()
        with cf.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(run_job, j, impl, fixture, args.timeout): j for j in todo}
            for fut in cf.as_completed(futs):
                j = futs[fut]
                done += 1
                try:
                    rec = fut.result()
                except Exception as exc:  # harness bug: record and go on
                    rec = {"status": "harness_error", "error": repr(exc)}
                    p = j.paths(impl)
                    with open(p["status"], "w", encoding="utf-8") as fh:
                        json.dump(dict(rec, key=j.key, impl=impl), fh)
                if rec["status"] != "ok" or done % 50 == 0 or done == len(todo):
                    eta = (time.time() - t0) / done * (len(todo) - done)
                    log(f"[{impl}] {done}/{len(todo)} {j.key}: {rec['status']}"
                        + (f" ({rec.get('error', '')[:120]})" if rec["status"] != "ok" else "")
                        + f"  eta {eta:.0f}s")
        stats[f"{impl}_ran"] = len(todo)

    # Determinism re-check of the original cache.
    determinism = []
    if args.recheck_original and "original" in impls:
        rng = random.Random(args.seed)
        cand = [j for j in jobs if (load_status(j, "original") or {}).get("status") == "ok"
                and j.spec.get("mode", "import") == "import"]
        for j in rng.sample(cand, min(args.recheck_original, len(cand))):
            p = j.paths("original")
            q = os.path.join(cfg.OUT_DIR, "work", "recheck", j.safe + ".json.gz")
            os.makedirs(os.path.dirname(q), exist_ok=True)
            work = os.path.join(cfg.OUT_DIR, "work", "recheck", j.safe)
            shutil.rmtree(work, ignore_errors=True)
            sandbox = link_tree(os.path.dirname(j.rel), os.path.join(work, "tree"))
            child("original", ["--format", j.fmt, "--file", os.path.join(sandbox, j.rel),
                               "--options", json.dumps(j.spec.get("options", {})),
                               "--workdir", work, "--sandbox", sandbox, "--out", q],
                  args.timeout, os.path.join(cfg.OUT_DIR, "work", "recheck", "recheck.log"))
            try:
                r = compare.compare_dumps(compare.load_dump(p["dump"]), compare.load_dump(q),
                                          args.tol, args.eval_tol)
                determinism.append(f"`{j.key}`: {r['status']}"
                                   + (f" ({', '.join(r['mismatch_categories'])})"
                                      if r["mismatch_categories"] else ""))
            except Exception as exc:
                determinism.append(f"`{j.key}`: recheck failed ({type(exc).__name__})")
            shutil.rmtree(work, ignore_errors=True)
        log("determinism: " + "; ".join(determinism))
        with open(os.path.join(cfg.OUT_DIR, "determinism.json"), "w", encoding="utf-8") as fh:
            json.dump({"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                       "results": determinism}, fh, indent=1)
    elif os.path.exists(os.path.join(cfg.OUT_DIR, "determinism.json")):
        with open(os.path.join(cfg.OUT_DIR, "determinism.json"), encoding="utf-8") as fh:
            dd = json.load(fh)
        determinism = [f"(check of {dd['generated']}) " + r for r in dd["results"]]

    # Compare.
    outcomes = []
    diff_root = os.path.join(cfg.OUT_DIR, "diffs")
    for job in jobs:
        ro = load_status(job, "original")
        rn = load_status(job, "new")
        try:
            o = compare_job(job, ro, rn, args.tol, args.eval_tol, fixture)
        except Exception as exc:
            o = {"key": job.key, "fmt": job.fmt, "profile": job.profile, "file": job.rel,
                 "original_status": (ro or {}).get("status"), "new_status": (rn or {}).get("status"),
                 "outcome": "compare_error", "error": repr(exc)}
        outcomes.append(o)
        dpath = os.path.join(diff_root, job.fmt, job.profile, job.safe + ".json")
        if o["outcome"] not in ("identical", "new_missing"):
            os.makedirs(os.path.dirname(dpath), exist_ok=True)
            with open(dpath, "w", encoding="utf-8") as fh:
                json.dump(o, fh, indent=1, sort_keys=True)
        elif os.path.exists(dpath):
            os.remove(dpath)
        if blender_version is None and ro and ro.get("status") == "ok":
            blender_version = read_meta(job.paths("original")["dump"]).get("blender")

    with open(os.path.join(cfg.OUT_DIR, "outcomes.json"), "w", encoding="utf-8") as fh:
        json.dump([{k: v for k, v in o.items() if k != "diff"} | (
            {"diff_status": o["diff"]["status"],
             "mismatch_categories": sorted(o["diff"]["mismatch_categories"])}
            if o.get("diff") else {}) for o in outcomes], fh, indent=1)

    meta = {
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "blender": blender_version,
        "workers": workers, "timeout": args.timeout, "tol": args.tol,
        "eval_tol": args.eval_tol if args.eval_tol is not None else args.tol,
        "corpus_counts": ", ".join(f"{f}: {len(corpus(f))} files" for f in formats),
        "fixture": os.path.relpath(fixture, cfg.OUT_DIR),
        "fixture_entries": len(pakfix.archive_paths(fixture)),
        "new_probe": new_probe,
        "impls_run": impls,
        "wall": round(time.time() - t_start),
        "determinism": determinism,
        **stats,
    }
    if not args.no_report:
        rpt = os.path.join(cfg.OUT_DIR, "REPORT.md")
        write_report(outcomes, jobs, meta, rpt)
        log(f"report: {rpt}")
    cnt = {}
    for o in outcomes:
        cnt[o["outcome"]] = cnt.get(o["outcome"], 0) + 1
    log("outcomes: " + json.dumps(cnt, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
