#!/usr/bin/env python3
"""Scanner lifecycle control: start/resume/stop semgrep & psalm over wp-labs.

One job slot - the pagefile constraint means never two scanners at once.
Per-plugin subprocess invocation (Python ports of tools/run_semgrep.sh and
tools/run_psalm.sh) so progress is per-slug, stop lands between plugins, and
kills are precise. Resume is free: scope=missing only queues slugs without a
non-empty report, exactly the .sh scripts' `[ -s report ]` skip logic.

State lives in the scan_state singleton row (vdp_state pattern): a stale
`running` flag from a crashed process is reset on init, and pressing Start
again resumes where the job died.

Paths come from WP_LAB_ROOT (default ~/Documents/wp-labs), matching the
WP_LAB_REPORTS / WP_LAB_PLUGINS vars used by findings.py / lab.py.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from flask import Blueprint, jsonify, request

import findings

LAB_ROOT = Path(os.environ.get("WP_LAB_ROOT") or Path.home() / "Documents" / "wp-labs")
TOOLS = LAB_ROOT / "tools"
PLUGINS = LAB_ROOT / "plugins"
REPORTS = {"semgrep": LAB_ROOT / "reports" / "semgrep", "psalm": LAB_ROOT / "reports" / "psalm"}
SEMGREP_CONFIG = TOOLS / "semgrep-wp-security.yml"
PSALM_TEMPLATE = TOOLS / "psalm.xml.template"
PSALM_PHAR = TOOLS / "psalm.phar"
SEMGREP_BIN = Path.home() / ".local" / "bin" / "semgrep.exe"

TIMEOUT = {"semgrep": 10 * 60, "psalm": 15 * 60}
MAX_ERRORS = 50
# Psalm 6.16 crashes on host PHP 8.5 (NAN-to-string coercion and other
# internal Throwables); the WP lab's cli image pins PHP 8.2 and is stable.
PSALM_IMAGE = "wordpress:cli-php8.2"

# Corpus re-download (wp-labs tools/download_plugins.py) - heavy disk IO,
# so it shares the one-job-slot discipline with the scanners.
DL_SCRIPT = TOOLS / "download_plugins.py"
DL_LOG = LAB_ROOT / "reports" / "corpus-download.log"

DB_FILE = str(Path(__file__).resolve().parent / "research.db")

_lock = threading.Lock()
_count_lock = threading.Lock()  # guards counters/state writes across workers
_worker = None            # the running job thread
_active_procs = set()    # live subprocesses (parallel workers), for hard stop
_job_parallel = 1        # worker count of the running job
_stop_mode = None         # None | 'graceful' | 'kill'

scan_bp = Blueprint("scan", __name__, url_prefix="/api/scan")


# ============================================================================
# State
# ============================================================================

def _connect():
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_scan_db():
    conn = _connect()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scan_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                running INTEGER DEFAULT 0,
                phase TEXT DEFAULT 'idle',
                tool TEXT, scope TEXT,
                done_count INTEGER DEFAULT 0,
                total INTEGER DEFAULT 0,
                current_slug TEXT,
                started_at TEXT, finished_at TEXT,
                last_error TEXT,
                errors_json TEXT DEFAULT '[]',
                failed_count INTEGER DEFAULT 0,
                stop_mode TEXT
            )
        """)
        conn.execute("INSERT OR IGNORE INTO scan_state (id) VALUES (1)")
        # failed_count added later - migrate existing state tables
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(scan_state)")}
        if "failed_count" not in cols:
            conn.execute("ALTER TABLE scan_state ADD COLUMN failed_count INTEGER DEFAULT 0")
        # A `running` row from a crashed process describes no live thread.
        conn.execute("UPDATE scan_state SET running = 0 WHERE id = 1 AND running = 1")
        conn.commit()
    finally:
        conn.close()


def _set_state(**kw):
    conn = _connect()
    try:
        fields = ", ".join(f"{k} = ?" for k in kw)
        conn.execute(f"UPDATE scan_state SET {fields} WHERE id = 1",
                     (*kw.values(),))
        conn.commit()
    finally:
        conn.close()


def _get_state():
    conn = _connect()
    try:
        return dict(conn.execute("SELECT * FROM scan_state WHERE id = 1").fetchone())
    finally:
        conn.close()


def _add_error(slug, message):
    conn = _connect()
    try:
        errors = json.loads(conn.execute(
            "SELECT errors_json FROM scan_state WHERE id = 1").fetchone()[0] or "[]")
        errors.append({"slug": slug, "error": str(message)[-300:]})
        conn.execute("UPDATE scan_state SET errors_json = ? WHERE id = 1",
                     (json.dumps(errors[-MAX_ERRORS:]),))
        conn.commit()
    finally:
        conn.close()


# ============================================================================
# Coverage & tool availability
# ============================================================================

def _plugin_slugs():
    return sorted(p.name for p in PLUGINS.iterdir() if p.is_dir()) if PLUGINS.is_dir() else []


def _skip_file(tool):
    """Plugins whose scan deterministically crashes the engine (psalm has
    several such bugs); they are excluded from future runs automatically."""
    return TOOLS / f"{tool}-skip.txt"


def _skipped_slugs(tool):
    f = _skip_file(tool)
    if not f.exists():
        return set()
    return {l.strip() for l in f.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().startswith("#")}


def _coverage(tool):
    total = len(_plugin_slugs())
    rdir = REPORTS[tool]
    done = sum(1 for f in rdir.glob("*.json") if f.stat().st_size > 0) if rdir.is_dir() else 0
    return {"done": min(done, total) if total else done, "total": total}


def _tools_ok():
    psalm_ok = PSALM_PHAR.is_file() and (shutil.which("php") or shutil.which("docker"))
    return {
        "semgrep": SEMGREP_CONFIG.is_file() and (SEMGREP_BIN.is_file() or shutil.which("semgrep")),
        "php": bool(psalm_ok),
    }


# ============================================================================
# Subprocess ports of the .sh runners
# ============================================================================

def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _kill_tree(proc):
    """Windows terminate() hits only the parent; psalm's --threads workers
    would linger (the historical pagefile exhaustion). Kill the tree."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True, creationflags=_no_window())
    else:
        proc.terminate()


def _popen(cmd, timeout, cwd=None, env=None, stdout=None):
    """Popen + tracked handle so request_stop('kill') can terminate it.
    Tracks a SET so parallel workers can each have a live process."""
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=stdout,
                            stderr=subprocess.STDOUT if stdout is not None else subprocess.PIPE,
                            creationflags=_no_window())
    with _lock:
        _active_procs.add(proc)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    finally:
        with _lock:
            _active_procs.discard(proc)


def _run_semgrep(slug):
    env = os.environ.copy()
    env["PATH"] = str(SEMGREP_BIN.parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONUTF8"] = "1"
    out = REPORTS["semgrep"] / f"{slug}.json"
    cmd = [str(SEMGREP_BIN if SEMGREP_BIN.is_file() else "semgrep"), "scan",
           "--config", str(SEMGREP_CONFIG), "--json", "--output", str(out),
           "--metrics=off", "--quiet", str(PLUGINS / slug)]
    _popen(cmd, TIMEOUT["semgrep"], env=env)
    return out


def _run_psalm(slug, threads=2):
    pdir = PLUGINS / slug
    rel = os.path.relpath(TOOLS, pdir).replace("\\", "/")
    cfg = pdir / "psalm.xml"
    cfg.write_text(PSALM_TEMPLATE.read_text(encoding="utf-8")
                   .replace("__TOOLS_DIR__", rel), encoding="utf-8")
    out = REPORTS["psalm"] / f"{slug}.json"
    log = REPORTS["psalm"] / f"{slug}.console.log"
    tail = ["--taint-analysis", f"--threads={threads}",
            f"--report=/wp-labs/reports/psalm/{slug}.json",
            "--report-show-info=false"]
    if shutil.which("docker"):
        # See PSALM_IMAGE note: pin the engine to PHP 8.2 via the container
        # the labs already use; paths mirror LAB_ROOT at /wp-labs so the
        # relative psalm.xml and report paths land on the host volume.
        cmd = ["docker", "run", "--rm",
               "-v", f"{LAB_ROOT}:/wp-labs",
               "-w", f"/wp-labs/plugins/{slug}",
               "--entrypoint", "php", PSALM_IMAGE,
               "-d", "memory_limit=2G", "/wp-labs/tools/psalm.phar", *tail]
    else:
        cmd = ["php", "-d", "memory_limit=2G", str(PSALM_PHAR), *tail]
    with log.open("w", encoding="utf-8", errors="replace") as lf:
        _popen(cmd, TIMEOUT["psalm"], stdout=lf)
    return out


# ============================================================================
# Worker
# ============================================================================

def _build_queue(tool, scope, slugs, force):
    """slugs to scan, in the .sh runners' iteration order (sorted dirs)."""
    all_slugs = _plugin_slugs()
    if scope == "slugs":
        queue = [s for s in slugs or [] if (PLUGINS / s).is_dir()]
    elif scope == "all" and force:
        queue = [s for s in all_slugs if s not in _skipped_slugs(tool)]
    else:  # missing => resume
        queue = [s for s in all_slugs
                 if s not in _skipped_slugs(tool)
                 and (not (REPORTS[tool] / f"{s}.json").exists()
                      or (REPORTS[tool] / f"{s}.json").stat().st_size == 0)]
    return queue


def _scan_one(slug, tool, runner, counters):
    """Scan a single slug (runs inside a worker thread). Counters dict is
    shared and its updates are guarded by _count_lock."""
    if _stop_mode:
        return False
    with _count_lock:
        counters["active"].add(slug)
        _set_state(current_slug=", ".join(sorted(counters["active"])) or None)
    try:
        out = runner(slug)
        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError(f"{tool} produced no report")
    except subprocess.TimeoutExpired:
        _add_error(slug, f"{tool} timed out after {TIMEOUT[tool]}s")
        with _count_lock:
            counters["failed"] += 1
    except Exception as e:
        # one single-threaded retry, then park the slug on the
        # engine's skip list - a deterministic analyzer crash must
        # not re-burn minutes on every future run
        ok = False
        if tool == "psalm":
            try:
                out = _run_psalm(slug, threads=1)
                ok = out.exists() and out.stat().st_size > 0
            except Exception:
                pass
        if not ok:
            _add_error(slug, e)
            sf = _skip_file(tool)
            known = _skipped_slugs(tool)
            if slug not in known:
                with sf.open("a", encoding="utf-8") as fh:
                    fh.write(f"{slug}\n")
            with _count_lock:
                counters["failed"] += 1
    with _count_lock:
        counters["done"] += 1  # terminal outcomes advance progress; never stalls
        counters["active"].discard(slug)
        _set_state(done_count=counters["done"], failed_count=counters["failed"],
                   current_slug=", ".join(sorted(counters["active"])) or None)
    return True


def _job(tool, scope, slugs, force, parallel=1):
    global _stop_mode, _job_parallel
    queue = _build_queue(tool, scope, slugs, force)
    _set_state(running=1, phase="running", tool=tool, scope=scope,
               done_count=0, failed_count=0, total=len(queue), current_slug=None,
               started_at=datetime.now().isoformat(), finished_at=None,
               last_error=None, errors_json="[]", stop_mode=None)
    if not queue:
        _set_state(running=0, phase="done", finished_at=datetime.now().isoformat())
        _finish()
        return

    _job_parallel = max(1, min(int(parallel or 1), 4))
    counters = {"done": 0, "failed": 0, "active": set()}
    runner = {"semgrep": _run_semgrep, "psalm": _run_psalm}[tool]
    try:
        if _job_parallel > 1:
            # concurrent per-plugin processes (intended for semgrep; psalm is
            # dockerized + memory-heavy, keep it at parallel=1). Every worker
            # subprocess is tracked in _active_procs, so kill-stop reaps all.
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=_job_parallel) as pool:
                list(pool.map(lambda s: _scan_one(s, tool, runner, counters), queue))
        else:
            for slug in queue:
                _scan_one(slug, tool, runner, counters)
        processed = counters["done"]
        _set_state(phase=("cancelled" if _stop_mode and processed < len(queue) else "done"),
                   finished_at=datetime.now().isoformat())
    except Exception as e:
        _set_state(phase="error", last_error=str(e)[-400:],
                   finished_at=datetime.now().isoformat())
    finally:
        _set_state(running=0, current_slug=None)
        _finish()


def _finish():
    """New results are in - refresh the dashboard index automatically."""
    try:
        findings.reindex()
    except Exception as e:
        _set_state(last_error=f"auto-reindex failed: {str(e)[-200:]}")


def start_job(tool, scope="missing", slugs=None, force=False, parallel=None):
    """Returns (ok, message). One job slot: a second start is refused."""
    global _worker, _stop_mode
    if tool not in REPORTS:
        return False, f"unknown tool: {tool}"
    if scope not in ("missing", "all", "slugs"):
        return False, f"unknown scope: {scope}"
    if not _tools_ok().get("php" if tool == "psalm" else "semgrep"):
        return False, f"{tool} is not available on this machine"
    if download_running():
        return False, "a corpus download is running - wait for it to finish"
    # parallel per-plugin workers (semgrep; psalm stays sequential - dockerized
    # and memory-heavy). Env default, request override, cap 4.
    if parallel is None:
        parallel = os.environ.get("SCAN_SEMGREP_PARALLEL", "2") if tool == "semgrep" else "1"
    try:
        workers = max(1, min(int(parallel), 4))
    except (TypeError, ValueError):
        workers = 1
    with _lock:
        if _worker is not None and _worker.is_alive():
            return False, "a scan job is already running"
        _stop_mode = None
        _worker = threading.Thread(target=_job, daemon=True, name=f"scan-{tool}",
                                   args=(tool, scope, slugs, bool(force), workers))
        _worker.start()
    return True, "started"


def request_stop(mode="graceful"):
    """graceful: finish current slug, then stop. kill: terminate it now."""
    global _stop_mode
    if _worker is None or not _worker.is_alive():
        return False, "no active job"
    _stop_mode = mode if mode in ("graceful", "kill") else "graceful"
    _set_state(phase="stopping", stop_mode=_stop_mode)
    if _stop_mode == "kill":
        with _lock:
            procs = list(_active_procs)
        for proc in procs:          # every worker's subprocess
            if proc.poll() is None:
                _kill_tree(proc)
    return True, "stopping"


# ============================================================================
# Corpus download (one subprocess; excluded from the scan job slot and vice versa)
# ============================================================================

_dl_lock = threading.Lock()
_count_lock = threading.Lock()  # guards counters/state writes across workers
_dl_proc = None
_dl_state = {"running": False, "started_at": None, "finished_at": None,
             "last_error": None}


def _dl_last_line():
    try:
        with DL_LOG.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 2048))
            lines = [l for l in f.read().decode("utf-8", errors="replace").splitlines() if l.strip()]
        return lines[-1][:160] if lines else ""
    except OSError:
        return ""


def _download_worker():
    global _dl_proc
    try:
        with DL_LOG.open("w", encoding="utf-8", errors="replace") as lf:
            _dl_proc = subprocess.Popen(
                [sys.executable, str(DL_SCRIPT)], cwd=str(LAB_ROOT),
                stdout=lf, stderr=subprocess.STDOUT, creationflags=_no_window())
            _dl_proc.wait()
        rc = _dl_proc.returncode
        with _dl_lock:
            _dl_state.update(
                running=False, finished_at=datetime.now().isoformat(),
                last_error=None if rc == 0 else f"download exited with {rc}")
    except Exception as e:
        with _dl_lock:
            _dl_state.update(running=False, finished_at=datetime.now().isoformat(),
                             last_error=str(e)[-300:])
    finally:
        with _dl_lock:
            _dl_proc = None


def download_running():
    with _dl_lock:
        return bool(_dl_state["running"]) or (_dl_proc is not None and _dl_proc.poll() is None)


def start_download():
    """Re-download the whole corpus at the versions plugins_data.json points at."""
    if not DL_SCRIPT.is_file():
        return False, f"download script not found: {DL_SCRIPT}"
    if download_running():
        return False, "a corpus download is already running"
    if _worker is not None and _worker.is_alive():
        return False, "a scan job is running - stop it first"
    with _dl_lock:
        _dl_state.update(running=True, started_at=datetime.now().isoformat(),
                         finished_at=None, last_error=None)
    threading.Thread(target=_download_worker, daemon=True, name="corpus-download").start()
    return True, "started"


# ============================================================================
# Endpoints
# ============================================================================

def status_payload():
    state = _get_state()
    active = _worker is not None and _worker.is_alive()
    phase = state.get("phase") or "idle"
    if not active and phase in ("running", "stopping"):
        phase = "idle"  # a crashed run must not display as running
    return {
        **state,
        "phase": phase,
        "running": active,
        "reindexing": bool(getattr(findings, "_state", {}).get("running")),
        "coverage": {t: _coverage(t) for t in REPORTS},
        "skipped": {t: len(_skipped_slugs(t)) for t in REPORTS},
        "tools_ok": _tools_ok(),
        "download": {**_dl_state, "last_line": _dl_last_line()},
    }


@scan_bp.route("/status")
def api_status():
    return jsonify(status_payload())


@scan_bp.route("/start", methods=["POST"])
def api_start():
    data = request.json or {}
    ok, msg = start_job(data.get("tool"), data.get("scope", "missing"),
                        data.get("slugs"), data.get("force", False),
                        data.get("parallel"))
    if not ok:
        return jsonify({"error": msg}), 409
    return jsonify({"status": msg})


@scan_bp.route("/stop", methods=["POST"])
def api_stop():
    data = request.json or {}
    ok, msg = request_stop(data.get("mode", "graceful"))
    if not ok:
        return jsonify({"error": msg}), 409
    return jsonify({"status": msg})


@scan_bp.route("/download-corpus", methods=["POST"])
def api_download_corpus():
    ok, msg = start_download()
    if not ok:
        return jsonify({"error": msg}), 409
    return jsonify({"status": msg})
