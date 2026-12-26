#!/usr/bin/env python3
"""Background Patchstack VDP status keeper.

One long-lived worker thread keeps plugins.vdp_status fresh: unknowns first,
then rows older than VDP_TTL_DAYS. All run state lives in SQLite (vdp_state
singleton + the plugins rows themselves), so an app restart mid-pass just
resumes on the next boot - the DB is the queue.

Rate safety: requests are spaced VDP_INTERVAL seconds apart (plus jitter) and
an HTTP 429/403 backs the whole worker off exponentially without touching the
affected plugin row (a failed check must not look like a completed one).

Patchstack's official API is paid and has no VDP field; the public HTML pages
are server-side rendered, so "Active VDP" as plain text is the marker.

Config (env): VDP_INTERVAL (s, default 5), VDP_TTL_DAYS (default 30),
VDP_DISABLED (any non-empty true-ish value skips the worker).
"""
import os
import random
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = str(BASE_DIR / "research.db")

PLUGIN_URL = "https://patchstack.com/database/wordpress/plugin/{slug}/vulnerabilities"
DIRECTORY_URL = "https://patchstack.com/database/vdp"
# Default urllib UA is a common block target; look like a normal browser.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
TIMEOUT = 10

INTERVAL = float(os.environ.get("VDP_INTERVAL", "5"))
TTL_DAYS = float(os.environ.get("VDP_TTL_DAYS", "30"))
DISABLED = os.environ.get("VDP_DISABLED", "").lower() not in ("", "0", "false")

_BACKOFF_BASE = 10 * 60       # first 429/403: pause 10 minutes
_BACKOFF_CAP = 24 * 60 * 60   # worst case: a day
_IDLE_SLEEP = 60              # no work: re-check the queue once a minute
_DIR_SYNC_EVERY = 24 * 60 * 60  # directory booster: at most daily
_NETFAIL_SKIP = 60 * 60       # a slug that just failed network-wise: skip 1h

_wake = threading.Event()
_lock = threading.Lock()
_started = False
_force_all = False            # one manual "recheck all": ignore TTL until drained
_run = {"checked": 0, "total": 0, "active": False}  # current/last run progress
_netfail = {}                 # slug -> monotonic timestamp to retry after


# ============================================================================
# DB state - vdp_state singleton row, migrated schema
# ============================================================================

def _connect():
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_vdp_db():
    """Create vdp_state and add the plugins.vdp_* columns to older DBs."""
    conn = _connect()
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(plugins)")}
        if "vdp_status" not in cols:
            conn.execute("ALTER TABLE plugins ADD COLUMN vdp_status TEXT DEFAULT 'unknown'")
        if "vdp_checked_date" not in cols:
            conn.execute("ALTER TABLE plugins ADD COLUMN vdp_checked_date TEXT")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS vdp_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                running INTEGER DEFAULT 0,
                phase TEXT DEFAULT 'idle',
                checked_count INTEGER DEFAULT 0,
                total INTEGER DEFAULT 0,
                last_slug TEXT,
                started_at TEXT,
                updated_at TEXT,
                backoff_until TEXT,
                last_error TEXT,
                last_dir_sync TEXT
            )
        """)
        conn.execute("INSERT OR IGNORE INTO vdp_state (id) VALUES (1)")
        # A `running` row from a crashed process describes no live thread.
        conn.execute("UPDATE vdp_state SET running = 0, phase = 'idle' "
                     "WHERE id = 1 AND running = 1")
        conn.commit()
    finally:
        conn.close()


def _set_state(**kw):
    conn = _connect()
    try:
        fields = ", ".join(f"{k} = ?" for k in kw)
        conn.execute(f"UPDATE vdp_state SET {fields}, updated_at = ? WHERE id = 1",
                     (*kw.values(), datetime.now().isoformat()))
        conn.commit()
    finally:
        conn.close()


def get_state():
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM vdp_state WHERE id = 1").fetchone()
        state = dict(row) if row else {"running": 0, "phase": "idle"}
        state["unknown_remaining"] = conn.execute(
            "SELECT COUNT(*) FROM plugins WHERE vdp_status = 'unknown'"
        ).fetchone()[0]
        state["total_plugins"] = conn.execute(
            "SELECT COUNT(*) FROM plugins").fetchone()[0]
        return state
    finally:
        conn.close()


# ============================================================================
# Fetching
# ============================================================================

def _fetch(url):
    """GET with a browser UA. Returns (status_code, html); (0, '') on network error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.getcode(), r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError):
        return 0, ""


def check_plugin(slug):
    """One plugin page -> ('active'|'no', None) or (None, 'rate_limited'|'network')."""
    code, html = _fetch(PLUGIN_URL.format(slug=slug))
    if code in (403, 429):
        return None, "rate_limited"
    if code == 0:
        return None, "network"
    # 404 = not in Patchstack's DB at all -> no program. Pages are
    # server-side rendered, so the badge is present (or not) in the raw HTML.
    return ("active" if _VDP_BADGE.search(html) else "no"), None


_DIR_SLUG = re.compile(r"/database/wordpress/plugin/([a-z0-9\-]+)/")
# The real badge: <span class="...text-secondary...">Active VDP</span>. A plain
# substring check is not enough - every page's footer links to the
# "Active VDP directory", so non-VDP plugins would all match.
_VDP_BADGE = re.compile(r'<span[^>]*\btext-secondary\b[^>]*>\s*Active VDP\s*</span>')


def directory_boost():
    """One fetch of the public Active-VDP directory; corpus hits become 'active'.

    The directory only shows its first ~30 rows in HTML (JS "load more"), so
    this is a cheap booster for new/featured VDPs - not an authoritative sweep.
    """
    code, html = _fetch(DIRECTORY_URL)
    if code != 200:
        return 0
    slugs = {m.group(1) for m in _DIR_SLUG.finditer(html)}
    if not slugs:
        return 0
    conn = _connect()
    try:
        marks = ",".join("?" * len(slugs))
        cur = conn.execute(
            f"UPDATE plugins SET vdp_status = 'active', "
            f"vdp_checked_date = ? WHERE slug IN ({marks}) AND vdp_status != 'active'",
            (datetime.now().isoformat(), *slugs))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


# ============================================================================
# Queue
# ============================================================================

def _next_slug():
    """Unknowns first (biggest install base), then rows older than the TTL.

    _force_all (manual recheck) drops the TTL filter until the queue drains.
    Slugs that just failed network-wise are skipped for _NETFAIL_SKIP so one
    unreachable page can't busy-loop the worker.
    """
    now = time.monotonic()
    for stale_key in [k for k, v in _netfail.items() if v <= now]:
        del _netfail[stale_key]
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT slug FROM plugins WHERE vdp_status = 'unknown' "
            "ORDER BY active_installs DESC LIMIT 50").fetchall()
        if not rows:
            if _force_all:
                rows = conn.execute(
                    "SELECT slug FROM plugins ORDER BY vdp_checked_date IS NOT NULL, "
                    "vdp_checked_date LIMIT 50").fetchall()
            else:
                stale = (datetime.now() - timedelta(days=TTL_DAYS)).isoformat()
                rows = conn.execute(
                    "SELECT slug FROM plugins WHERE vdp_checked_date IS NULL "
                    "OR vdp_checked_date < ? ORDER BY active_installs DESC LIMIT 50",
                    (stale,)).fetchall()
        for row in rows:
            if row["slug"] not in _netfail:
                return row["slug"]
        return None
    finally:
        conn.close()


def _queue_size():
    conn = _connect()
    try:
        stale = (datetime.now() - timedelta(days=TTL_DAYS)).isoformat()
        if _force_all:
            return conn.execute("SELECT COUNT(*) FROM plugins").fetchone()[0]
        return conn.execute(
            "SELECT COUNT(*) FROM plugins WHERE vdp_status = 'unknown' "
            "OR vdp_checked_date IS NULL OR vdp_checked_date < ?",
            (stale,)).fetchone()[0]
    finally:
        conn.close()


def _record(slug, status):
    conn = _connect()
    try:
        conn.execute(
            "UPDATE plugins SET vdp_status = ?, vdp_checked_date = ? WHERE slug = ?",
            (status, datetime.now().isoformat(), slug))
        conn.commit()
    finally:
        conn.close()


# ============================================================================
# Worker
# ============================================================================

def _sleep(seconds):
    """Wakeable sleep: a manual check request cuts it short."""
    _wake.wait(timeout=seconds)


def _backoff_seconds():
    state = get_state()
    until = state.get("backoff_until")
    if not until:
        return 0
    try:
        remaining = (datetime.fromisoformat(until) - datetime.now()).total_seconds()
    except ValueError:
        return 0
    return max(0, remaining)


def _worker():
    rate_hits = 0  # consecutive 429/403; each doubles the pause
    while True:
        _wake.clear()  # consume the wake: later _sleep()s must still throttle
        try:
            wait = _backoff_seconds()
            if wait > 0:
                _set_state(phase="backoff")
                _sleep(min(wait, _IDLE_SLEEP))
                continue

            global _force_all
            slug = _next_slug()
            if slug is None:
                if _force_all:
                    _force_all = False  # drained - back to TTL-only
                    _wake.clear()
                with _lock:
                    _run["active"] = False
                _set_state(running=0, phase="idle")
                _maybe_dir_sync()
                _sleep(_IDLE_SLEEP)
                continue

            with _lock:
                if not _run["active"]:
                    _run.update(active=True, checked=0, total=_queue_size())
                    _set_state(running=1, phase="checking", started_at=datetime.now().isoformat(),
                               checked_count=0, total=_run["total"], last_error=None)

            status, err = check_plugin(slug)
            if err == "rate_limited":
                rate_hits += 1
                pause = min(_BACKOFF_BASE * (2 ** (rate_hits - 1)), _BACKOFF_CAP)
                until = (datetime.now() + timedelta(seconds=pause)).isoformat()
                _set_state(phase="backoff", backoff_until=until,
                           last_error=f"rate limited by patchstack ({slug})")
                continue  # row untouched - a failed check is not a done check
            if err == "network":
                _netfail[slug] = time.monotonic() + _NETFAIL_SKIP
                _set_state(last_error=f"network error ({slug})")
                _sleep(INTERVAL + random.uniform(0, 2))
                continue

            rate_hits = 0
            _set_state(backoff_until=None)
            _record(slug, status)
            with _lock:
                _run["checked"] += 1
            _set_state(checked_count=_run["checked"], last_slug=slug)
            _sleep(INTERVAL + random.uniform(0, 2))
        except Exception as e:  # the worker must outlive any single failure
            try:
                _set_state(phase="error", last_error=str(e)[-400:])
            except Exception:
                pass
            time.sleep(30)


def _maybe_dir_sync():
    state = get_state()
    last = state.get("last_dir_sync")
    fresh = last and (datetime.now() - datetime.fromisoformat(last)).total_seconds() < _DIR_SYNC_EVERY
    if fresh:
        return
    try:
        directory_boost()
    except Exception:
        pass  # booster is best-effort
    _set_state(last_dir_sync=datetime.now().isoformat())


def start_worker():
    """Idempotent. Called lazily on the first request (single serving process)."""
    global _started
    if DISABLED:
        return
    with _lock:
        if _started:
            return
        _started = True
    init_vdp_db()
    threading.Thread(target=_worker, daemon=True, name="vdp-worker").start()


def request_check(recheck_all=False):
    """Manual buttons: wake the worker; recheck_all drops the TTL for one pass."""
    global _force_all
    if DISABLED:
        return status_payload()
    start_worker()
    if recheck_all:
        _force_all = True
    _set_state(running=1, phase="requested", last_error=None)
    _wake.set()
    return status_payload()


def status_payload():
    state = get_state()
    with _lock:
        run = dict(_run)
    rate_limited = state.get("phase") == "backoff"
    return {
        "running": bool(state.get("running")) and not rate_limited,
        "phase": state.get("phase"),
        "checked": run["checked"],
        "total": run["total"] or state.get("total_plugins", 0),
        # legacy fields the UI computed progress from
        "unknown_remaining": state.get("unknown_remaining", 0),
        "total_plugins": state.get("total_plugins", 0),
        "is_complete": not state.get("running"),
        "rate_limited": rate_limited,
        "backoff_until": state.get("backoff_until"),
        "last_error": state.get("last_error"),
        "last_slug": state.get("last_slug"),
        "updated_at": state.get("updated_at"),
    }
