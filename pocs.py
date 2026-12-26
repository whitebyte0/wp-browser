#!/usr/bin/env python3
"""PoC report browser - renders the markdown suites in wp-labs/pocs.

The .md reports are rendered server-side (python-markdown, tables + fenced
code) and injected by the frontend; the .py exploit scripts are listed for
context but never served or executed.

Path safety: slug and file name are validated against a strict charset with
no separators, names must end in .md, and the file must sit directly under
pocs/<slug>/ - so a crafted URL can never escape the pocs root.
"""
import json
import os
import re
import threading
from pathlib import Path

import markdown
from flask import Blueprint, jsonify, request

LAB_ROOT = Path(os.environ.get("WP_LAB_ROOT") or Path.home() / "Documents" / "wp-labs")
POCS_ROOT = LAB_ROOT / "pocs"
# report triage statuses: "slug/name.md" -> validated | invalidated | cve
STATUS_FILE = Path(__file__).resolve().parent / "poc_status.json"
STATUSES = ("validated", "invalidated", "cve")

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")
_status_lock = threading.Lock()

pocs_bp = Blueprint("pocs", __name__, url_prefix="/api/pocs")


def _load_statuses():
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if v in STATUSES}
    except (OSError, ValueError):
        return {}


def _save_statuses(statuses):
    STATUS_FILE.write_text(json.dumps(statuses, indent=1), encoding="utf-8")


@pocs_bp.route("")
def api_list():
    """PoC suites on disk: markdown reports with their triage status."""
    statuses = _load_statuses()
    plugins = []
    if POCS_ROOT.is_dir():
        for d in sorted(p for p in POCS_ROOT.iterdir() if p.is_dir()):
            reports = sorted(f.name for f in d.glob("*.md") if f.is_file())
            if not reports:
                continue
            plugins.append({
                "slug": d.name,
                "reports": [{"name": n,
                             "status": statuses.get(f"{d.name}/{n}", "")}
                            for n in reports],
            })
    return jsonify({"root": str(POCS_ROOT), "plugins": plugins})


@pocs_bp.route("/<slug>/<name>")
def api_report(slug, name):
    """One markdown report rendered to an HTML fragment."""
    if not _SAFE.match(slug) or not _SAFE.match(name) or not name.endswith(".md"):
        return jsonify({"error": "not found"}), 404
    path = POCS_ROOT / slug / name
    if not path.is_file():
        return jsonify({"error": "not found"}), 404
    html = markdown.markdown(
        path.read_text(encoding="utf-8", errors="replace"),
        extensions=["tables", "fenced_code"],
    )
    # include the triage status so the checkboxes stay in sync with the list
    return jsonify({"slug": slug, "name": name, "html": html,
                    "status": _load_statuses().get(f"{slug}/{name}", "")})


@pocs_bp.route("/<slug>/<name>/status", methods=["POST"])
def api_set_status(slug, name):
    """Set/clear a report's triage status: validated | invalidated | cve."""
    if not _SAFE.match(slug) or not _SAFE.match(name) or not name.endswith(".md"):
        return jsonify({"error": "not found"}), 404
    if not (POCS_ROOT / slug / name).is_file():
        return jsonify({"error": "not found"}), 404
    status = (request.json or {}).get("status", "") or ""
    if status and status not in STATUSES:
        return jsonify({"error": f"status must be one of {STATUSES} or empty"}), 400
    key = f"{slug}/{name}"
    with _status_lock:
        statuses = _load_statuses()
        if status:
            statuses[key] = status
        else:
            statuses.pop(key, None)
        _save_statuses(statuses)
    return jsonify({"slug": slug, "name": name, "status": status})
