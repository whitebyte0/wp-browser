#!/usr/bin/env python3
"""WordPress Plugin Research Dashboard - Flask Backend"""

import html
import json
import sqlite3
import subprocess
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from findings import (
    findings_bp,
    init_findings_db,
    plugin_findings,
    summary_by_slug as findings_summary,
)
from lab import lab_bp
from pocs import pocs_bp
import scan
import vdp

app = Flask(__name__)
app.register_blueprint(lab_bp)
app.register_blueprint(findings_bp)
app.register_blueprint(pocs_bp)
app.register_blueprint(scan.scan_bp)

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = str(BASE_DIR / "research.db")
PLUGINS_JSON = str(BASE_DIR / "plugins_data.json")

# Downloaded zips live alongside the extracted corpus the lab and the analysis
# pipeline read from (~/Documents/wp-labs/{zips,plugins}).
DOWNLOAD_DIR = Path.home() / "Documents" / "wp-labs" / "zips"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


def init_db():
    """Initialize SQLite database with plugin and update tracking tables."""
    try:
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS plugins (
                slug TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                active_installs INTEGER,
                download_link TEXT,
                description TEXT,
                author TEXT,
                version TEXT,
                last_updated TEXT,
                tested INTEGER DEFAULT 0,
                test_date TEXT,
                downloaded INTEGER DEFAULT 0,
                download_date TEXT,
                vdp_status TEXT DEFAULT 'unknown',
                vdp_checked_date TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS updates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                threshold INTEGER,
                total_plugins INTEGER
            )
        """)

        conn.commit()
    except sqlite3.DatabaseError as e:
        print(f"Database initialization error: {e}")
        raise
    finally:
        conn.close()


# VDP checking lives in vdp.py: one persistent background worker keeps
# plugins.vdp_status fresh (unknowns first, then stale rows), rate-limited
# and 429-aware. The endpoints below just steer and observe it.


# ============================================================================
# API Routes - VDP Status Checking
# ============================================================================

@app.route("/api/plugins/check-vdp-status", methods=["GET"])
def check_vdp_status_endpoint():
    """Real worker state: progress, errors, rate-limit backoff."""
    return jsonify(vdp.status_payload())


@app.route("/api/plugins/check-vdp", methods=["POST"])
def check_all_vdp():
    """Wake the VDP worker: unknowns now, or every plugin with recheck_all."""
    data = request.json or {}
    return jsonify(vdp.request_check(recheck_all=data.get("recheck_all", False)))


def load_plugins_from_json():
    """Sync the scraped catalog into the database.

    Only catalog columns are written. Research state (tested, downloaded,
    vdp_status and their timestamps) is deliberately left untouched -- this
    function runs on every startup, so an INSERT OR REPLACE here would delete
    and re-insert each row and silently reset that state to column defaults.
    """
    if not Path(PLUGINS_JSON).exists():
        return False

    with open(PLUGINS_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    for slug, plugin in data.get("plugins", {}).items():
        cursor.execute("""
            INSERT INTO plugins
            (slug, name, active_installs, download_link, description, author, version, last_updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                name = excluded.name,
                active_installs = excluded.active_installs,
                download_link = excluded.download_link,
                description = excluded.description,
                author = excluded.author,
                version = excluded.version,
                last_updated = excluded.last_updated
        """, (
            slug,
            # The WP API returns HTML entities (&#8211;, &amp;). Decode once on
            # ingest so the UI can render text without unescaping at every site.
            html.unescape(plugin.get("name") or ""),
            plugin.get("active_installs", 0),
            plugin.get("download_link"),
            html.unescape(plugin.get("description") or ""),
            html.unescape(plugin.get("author") or ""),
            plugin.get("version"),
            plugin.get("last_updated"),
        ))

    conn.commit()
    conn.close()
    return True


# ============================================================================
# Frontend Routes
# ============================================================================

@app.route("/")
def index():
    """Serve dashboard HTML."""
    return render_template("index.html")


# ============================================================================
# API Routes - Plugin Data
# ============================================================================

@app.route("/api/plugins")
def get_plugins():
    """Plugin list. Filtering happens here and only here -- the client sorts
    the returned rows but never re-filters them."""
    min_installs = request.args.get("min_installs", 50000, type=int)
    search = request.args.get("search", "", type=str).strip()
    tested_only = request.args.get("tested_only", "false", type=str).lower() == "true"
    vdp_filter = request.args.get("vdp_filter", "all", type=str)
    findings_filter = request.args.get("findings_filter", "all", type=str)

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    query = "SELECT * FROM plugins WHERE active_installs >= ?"
    params = [min_installs]

    if search:
        query += " AND (name LIKE ? OR slug LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term])

    if tested_only:
        query += " AND tested = 1"

    if vdp_filter in ("active", "no", "unknown"):
        query += " AND vdp_status = ?"
        params.append(vdp_filter)

    query += " ORDER BY active_installs DESC"

    cursor.execute(query, params)
    plugins = [dict(row) for row in cursor.fetchall()]
    conn.close()

    # Attach the pre-indexed finding counts so the table can show risk without
    # a second round trip per row.
    summary = findings_summary()
    for plugin in plugins:
        plugin["findings"] = summary.get(plugin["slug"]) or {
            "categories": {}, "total": 0, "worst": None, "risk": 0,
        }

    if findings_filter == "with":
        plugins = [p for p in plugins if p["findings"]["total"] > 0]
    elif findings_filter == "without":
        plugins = [p for p in plugins if p["findings"]["total"] == 0]

    return jsonify(plugins)


@app.route("/api/plugins/<slug>/findings")
def get_plugin_findings(slug):
    """Full findings for one plugin, including Psalm source->sink traces."""
    items, total = plugin_findings(slug)
    return jsonify({
        "slug": slug,
        "findings": items,
        "total": total,
        "truncated": total > len(items),
    })


@app.route("/api/stats")
def get_stats():
    """Get dashboard statistics including plugin counts and VDP status breakdown."""
    try:
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Get basic counts
        stats = {}
        cursor.execute("SELECT COUNT(*) as total FROM plugins")
        stats["total"] = cursor.fetchone()["total"]

        cursor.execute("SELECT COUNT(*) as tested FROM plugins WHERE tested = 1")
        stats["tested"] = cursor.fetchone()["tested"]

        cursor.execute("SELECT MAX(active_installs) as max_installs FROM plugins")
        stats["max_installs"] = cursor.fetchone()["max_installs"] or 0

        # Get VDP status breakdown
        cursor.execute("SELECT COUNT(*) as active_vdp FROM plugins WHERE vdp_status = 'active'")
        stats["vdp_active"] = cursor.fetchone()["active_vdp"]

        cursor.execute("SELECT COUNT(*) as no_vdp FROM plugins WHERE vdp_status = 'no'")
        stats["vdp_no"] = cursor.fetchone()["no_vdp"]

        cursor.execute("SELECT COUNT(*) as unknown_vdp FROM plugins WHERE vdp_status = 'unknown'")
        stats["vdp_unknown"] = cursor.fetchone()["unknown_vdp"]

        # Get last update info
        cursor.execute("SELECT timestamp, threshold, total_plugins FROM updates ORDER BY id DESC LIMIT 1")
        last_update = cursor.fetchone()
        stats["last_update"] = dict(last_update) if last_update else None

        # Findings coverage, from the pre-built index
        summary = findings_summary()
        stats["findings_plugins"] = len(summary)
        stats["findings_total"] = sum(entry["total"] for entry in summary.values())

        return jsonify(stats)
    except sqlite3.DatabaseError as e:
        print(f"Database error getting stats: {e}")
        return jsonify({"error": "Database error"}), 500
    finally:
        conn.close()


@app.route("/api/plugins/update", methods=["POST"])
def update_plugins():
    """Run scraper in background with custom threshold."""
    data = request.json
    threshold = data.get("active_installs", 50000)

    def run_scraper():
        try:
            subprocess.run(
                ["python", "wordpress_plugin_scraper.py", "--active-installs", str(threshold)],
                check=True,
                capture_output=True,
            )
            # Load into DB
            load_plugins_from_json()

            # Record update
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO updates (timestamp, threshold, total_plugins)
                SELECT ?, ?, COUNT(*) FROM plugins
            """, (datetime.now().isoformat(), threshold))
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Scraper error: {e}")

    thread = threading.Thread(target=run_scraper, daemon=True)
    thread.start()

    return jsonify({"status": "updating", "message": "Plugin update started"})


@app.route("/api/plugins/<slug>/test", methods=["POST"])
def toggle_tested(slug):
    """Mark plugin as tested/untested."""
    data = request.json
    tested = data.get("tested", 0)

    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    test_date = datetime.now().isoformat() if tested else None
    cursor.execute("""
        UPDATE plugins SET tested = ?, test_date = ? WHERE slug = ?
    """, (tested, test_date, slug))

    conn.commit()
    conn.close()

    return jsonify({"status": "success"})


# ============================================================================
# API Routes - VDP Status Checking
# ============================================================================

@app.route("/api/plugins/<slug>/download", methods=["POST"])
def download_plugin(slug):
    """Download plugin zip file."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    cursor.execute("SELECT download_link, name FROM plugins WHERE slug = ?", (slug,))
    plugin = cursor.fetchone()
    conn.close()

    if not plugin:
        return jsonify({"error": "Plugin not found"}), 404

    try:
        download_link = plugin["download_link"]
        filename = f"{slug}.zip"
        filepath = DOWNLOAD_DIR / filename

        urllib.request.urlretrieve(download_link, filepath)

        # Mark as downloaded
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE plugins SET downloaded = 1, download_date = ? WHERE slug = ?
        """, (datetime.now().isoformat(), slug))
        conn.commit()
        conn.close()

        return jsonify({
            "status": "success",
            "message": f"Downloaded to {filepath}",
            "path": str(filepath),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.before_request
def _ensure_vdp_worker():
    """Start the VDP background worker once, in whatever process serves.

    Lazy (not at import) so the debug reloader's parent process never spawns
    a duplicate; start_worker() itself is idempotent.
    """
    vdp.start_worker()


# ============================================================================
# Application Entry Point
# ============================================================================

if __name__ == "__main__":
    init_db()
    init_findings_db()
    vdp.init_vdp_db()
    scan.init_scan_db()
    load_plugins_from_json()
    app.run(debug=True, port=5000)
