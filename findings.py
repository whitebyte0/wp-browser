#!/usr/bin/env python3
"""Static-analysis findings index for the plugin corpus.

The analysis pipeline in ~/Documents/wp-labs writes one JSON report per plugin
per tool (~788 x 4 files). Reading those per request is far too slow -- a plain
glob over the tree takes tens of seconds -- so this module scans them once into
a SQLite index that the dashboard queries cheaply, and re-scans on demand.

Psalm and Semgrep describe the same vulnerability classes with different
vocabularies. Both are normalised onto one CATEGORY set so the UI has a single
chip vocabulary regardless of which tool produced the hit.
"""
import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from flask import Blueprint, jsonify, request

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = str(BASE_DIR / "research.db")

TOOLS = ("psalm", "semgrep")

# Ordered worst-first; drives "sort by risk" and chip ordering in the UI.
CATEGORIES = (
    "rce", "sqli", "lfi", "deserial", "file-write",
    "ssrf", "xss", "redirect", "nonce", "auth",
)
CATEGORY_RANK = {c: len(CATEGORIES) - i for i, c in enumerate(CATEGORIES)}

SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}

# --- Psalm ------------------------------------------------------------------
# Psalm reports the sink class directly in `type`.
PSALM_CATEGORY = {
    "TaintedSql": "sqli",
    "TaintedHtml": "xss",
    "TaintedTextWithQuotes": "xss",
    "TaintedInclude": "lfi",
    "TaintedShell": "rce",
    "TaintedEval": "rce",
    "TaintedCallable": "rce",
    "TaintedSSRF": "ssrf",
    "TaintedUnserialize": "deserial",
    "TaintedFile": "file-write",
    "TaintedHeader": "redirect",
}

# --- Semgrep ----------------------------------------------------------------
# Semgrep carries CWE ids in extra.metadata.cwe; fall back to the rule name.
CWE_CATEGORY = {
    "CWE-89": "sqli",
    "CWE-79": "xss",
    "CWE-98": "lfi",
    "CWE-78": "rce",
    "CWE-95": "rce",
    "CWE-918": "ssrf",
    "CWE-502": "deserial",
    "CWE-434": "file-write",
    "CWE-601": "redirect",
    "CWE-352": "nonce",
}
RULE_CATEGORY = {
    "sqli": "sqli", "raw-query": "sqli", "superuser-query": "sqli",
    "xss": "xss", "echo": "xss",
    "lfi": "lfi", "include": "lfi",
    "command-exec": "rce", "eval-family": "rce",
    "ssrf": "ssrf",
    "unserialize": "deserial",
    "file-write": "file-write",
    "open-redirect": "redirect",
    "weak-nonce": "nonce",
    "nopriv-handler": "auth",
}
SEMGREP_SEVERITY = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}

_state = {"running": False, "scanned": 0, "total": 0, "indexed_at": None, "error": None}
_lock = threading.Lock()


def reports_dir() -> Path:
    """Report root: WP_LAB_REPORTS env var, else ~/Documents/wp-labs/reports."""
    env = os.environ.get("WP_LAB_REPORTS")
    if env:
        return Path(env)
    return Path.home() / "Documents" / "wp-labs" / "reports"


def owner_slug(path: str, fallback: str) -> str:
    """Which plugin a finding actually belongs to, from its source path.

    Reports are normally per-plugin, but some in the corpus are whole-corpus
    scans saved under a single plugin's filename -- one observed report holds
    11.5k results spanning 602 plugin directories. Attributing by path instead
    of by report filename redistributes those to the right plugins and leaves
    correct reports untouched.
    """
    if not path:
        return fallback
    parts = path.replace("\\", "/").split("/plugins/")
    if len(parts) < 2:
        return fallback
    segment = parts[-1].split("/")[0].strip()
    return segment or fallback


def init_findings_db():
    """Create the findings index tables."""
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS findings (
                slug TEXT NOT NULL,
                tool TEXT NOT NULL,
                category TEXT NOT NULL,
                severity TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (slug, tool, category, severity)
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_findings_slug ON findings(slug)")
        # Records which report file a plugin's findings came from when it was
        # not that plugin's own report (see owner_slug).
        cur.execute("""
            CREATE TABLE IF NOT EXISTS findings_sources (
                slug TEXT NOT NULL,
                tool TEXT NOT NULL,
                report_slug TEXT NOT NULL,
                PRIMARY KEY (slug, tool, report_slug)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS findings_meta (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                indexed_at TEXT,
                plugins_scanned INTEGER
            )
        """)
        # Human triage verdicts per finding: 'fp' (false positive),
        # 'tested' (checked, gate holds), 'confirmed'. Matched on a
        # content hash so verdicts survive version bumps and line moves.
        cur.execute("""
            CREATE TABLE IF NOT EXISTS finding_verdicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool TEXT NOT NULL,
                slug TEXT NOT NULL,
                rule TEXT NOT NULL,
                file TEXT,
                line INTEGER,
                content_id TEXT NOT NULL,
                positional_id TEXT,
                verdict TEXT NOT NULL,
                note TEXT,
                decided_at TEXT
            )
        """)
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_verdict_content "
                    "ON finding_verdicts(tool, slug, content_id)")
        conn.commit()
    finally:
        conn.close()


# ============================================================================
# Finding verdicts (persisted triage: fp / tested / confirmed)
# ============================================================================

VERDICTS = ("fp", "tested", "confirmed")


def _plugins_root() -> Path:
    return reports_dir().parent / "plugins"


def _finding_source_line(slug: str, rel: str, line) -> str:
    """The code text of the finding's line - the stable part of its identity."""
    if not rel or not line:
        return ""
    root = _plugins_root()
    for cand in (root / slug / rel, root / slug / slug / rel):
        try:
            lines = cand.read_text(encoding="utf-8", errors="replace").splitlines()
            if 0 < int(line) <= len(lines):
                return lines[int(line) - 1].strip()
        except (OSError, ValueError):
            continue
    return ""


def _finding_ids(tool: str, slug: str, rule: str, rel: str, line) -> tuple:
    """(content_id, positional_id): content hash primary, position fallback."""
    h = hashlib.sha1()
    h.update(f"{tool}|{rule}|{rel}|{_finding_source_line(slug, rel, line)}".encode())
    h2 = hashlib.sha1()
    h2.update(f"{tool}|{rule}|{rel}|{line}".encode())
    return h.hexdigest(), h2.hexdigest()


def set_verdict(tool, slug, rule, rel, line, verdict, note=""):
    """Upsert (verdict='' deletes). Returns the stored payload."""
    content_id, positional_id = _finding_ids(tool, slug, rule, rel, line)
    conn = sqlite3.connect(DB_FILE)
    try:
        if not verdict:
            conn.execute("DELETE FROM finding_verdicts WHERE tool=? AND slug=? AND content_id=?",
                         (tool, slug, content_id))
            conn.commit()
            return {"verdict": None}
        now = datetime.now().isoformat()
        conn.execute("""
            INSERT INTO finding_verdicts (tool, slug, rule, file, line, content_id,
                                          positional_id, verdict, note, decided_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(tool, slug, content_id) DO UPDATE SET
                verdict=excluded.verdict, note=excluded.note,
                decided_at=excluded.decided_at, line=excluded.line
        """, (tool, slug, rule, rel, line, content_id, positional_id, verdict,
              note, now))
        conn.commit()
        return {"verdict": verdict, "note": note, "decided_at": now}
    finally:
        conn.close()


def _verdict_map(slug: str):
    """All stored verdict rows for a slug, keyed both ways for matching."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM finding_verdicts WHERE slug=?", (slug,)).fetchall()
    finally:
        conn.close()
    by_content, by_positional = {}, {}
    for r in rows:
        d = {"verdict": r["verdict"], "note": r["note"], "decided_at": r["decided_at"]}
        by_content[(r["tool"], r["content_id"])] = d
        if r["positional_id"]:
            by_positional.setdefault((r["tool"], r["positional_id"]), d)
    return by_content, by_positional


# ============================================================================
# Report parsing
# ============================================================================

def _psalm_findings(payload, fallback_slug):
    """Yield (owner, category, severity, detail) from a Psalm report.

    Psalm emits config diagnostics (UnusedIssueHandlerSuppression and friends)
    into the same array as real taint results. Those carry no taint_trace and
    sit at error_level -1; only genuine taint findings are kept.
    """
    if not isinstance(payload, list):
        return
    for item in payload:
        if not isinstance(item, dict):
            continue
        category = PSALM_CATEGORY.get(item.get("type"))
        if not category:
            continue
        if not item.get("taint_trace"):
            continue
        yield owner_slug(item.get("file_path", ""), fallback_slug), category, "high", {
            "tool": "psalm",
            "category": category,
            "severity": "high",
            "type": item.get("type"),
            "message": item.get("message"),
            "file": item.get("file_name"),
            "line": item.get("line_from"),
            "snippet": (item.get("snippet") or "").strip(),
            "link": item.get("link"),
            "trace": [
                {
                    "label": step.get("label"),
                    "file": step.get("file_name"),
                    "line": step.get("line_from"),
                    "snippet": (step.get("snippet") or "").strip(),
                }
                for step in (item.get("taint_trace") or [])
            ],
        }


def _semgrep_findings(payload, fallback_slug):
    """Yield (owner, category, severity, detail) from a Semgrep report."""
    if not isinstance(payload, dict):
        return
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        extra = item.get("extra") or {}
        meta = extra.get("metadata") or {}

        cwe = meta.get("cwe")
        if isinstance(cwe, list):
            cwe = cwe[0] if cwe else None
        category = None
        if isinstance(cwe, str):
            category = CWE_CATEGORY.get(cwe.split(":")[0].strip())
        if not category:
            rule = (item.get("check_id") or "").rsplit(".", 1)[-1]
            for token, mapped in RULE_CATEGORY.items():
                if token in rule:
                    category = mapped
                    break
        if not category:
            continue

        severity = SEMGREP_SEVERITY.get(extra.get("severity", "").upper(), "low")
        full_path = str(item.get("path", ""))
        # Path relative to the plugin root - stable identity for verdicts
        # (the bare basename collides across subdirectories).
        rel = full_path.replace("\\", "/")
        marker = f"/{fallback_slug}/"
        if marker in rel:
            rel = rel.split(marker, 1)[1]
        yield owner_slug(item.get("path", ""), fallback_slug), category, severity, {
            "tool": "semgrep",
            "category": category,
            "severity": severity,
            "type": (item.get("check_id") or "").rsplit(".", 1)[-1],
            "message": extra.get("message"),
            "file": Path(item.get("path", "")).name,
            "_rel": rel,
            "line": (item.get("start") or {}).get("line"),
            "snippet": "",
            "link": cwe if isinstance(cwe, str) else None,
            "trace": [],
        }


_PARSERS = {"psalm": _psalm_findings, "semgrep": _semgrep_findings}


def _fingerprint(tool: str, detail: dict) -> tuple:
    """Identity of a physical finding, independent of which report carried it.

    The same hit can appear in several mis-filed corpus-wide reports; without
    this the counts multiply by the number of reports that happened to cover
    the plugin.
    """
    return (tool, detail.get("type"), detail.get("file"),
            detail.get("line"), detail.get("category"))


def _parse_report(tool: str, report_slug: str):
    """Parse one report file into (owner, category, severity, detail) tuples."""
    path = reports_dir() / tool / f"{report_slug}.json"
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    return list(_PARSERS[tool](payload, report_slug))


def _report_sources(slug: str):
    """Report files known to contain findings for this plugin.

    Usually just the plugin's own report per tool, but the index records
    cross-plugin sources so findings living inside a mis-filed corpus-wide
    report are still reachable from the right plugin.
    """
    sources = {(tool, slug) for tool in TOOLS}
    conn = sqlite3.connect(DB_FILE)
    try:
        rows = conn.execute(
            "SELECT tool, report_slug FROM findings_sources WHERE slug = ?", (slug,)
        ).fetchall()
        sources.update((r[0], r[1]) for r in rows)
    except sqlite3.DatabaseError:
        pass
    finally:
        conn.close()
    return sources


def plugin_findings(slug: str, limit: int = 500):
    """All findings owned by one plugin, worst first, with triage verdicts."""
    out, seen = [], set()
    by_content, by_positional = _verdict_map(slug)
    for tool, report_slug in sorted(_report_sources(slug)):
        for owner, _cat, _sev, detail in _parse_report(tool, report_slug):
            if owner != slug:
                continue
            fp = _fingerprint(tool, detail)
            if fp in seen:
                continue
            seen.add(fp)
            out.append(detail)

    for detail in out:
        rel = detail.pop("_rel", None) or detail.get("file")
        content_id, positional_id = _finding_ids(
            detail["tool"], slug, detail.get("type"), rel, detail.get("line"))
        v = (by_content.get((detail["tool"], content_id))
             or by_positional.get((detail["tool"], positional_id)))
        detail["rel"] = rel
        detail["verdict"] = v["verdict"] if v else None
        detail["verdict_note"] = v["note"] if v else None
        detail["verdict_at"] = v["decided_at"] if v else None

    out.sort(key=lambda f: (
        -SEVERITY_RANK.get(f["severity"], 0),
        -CATEGORY_RANK.get(f["category"], 0),
        f.get("file") or "",
        f.get("line") or 0,
    ))
    return out[:limit], len(out)


# ============================================================================
# Indexing
# ============================================================================

def reindex():
    """Scan every report into the findings table. Runs in a worker thread."""
    root = reports_dir()
    slugs = set()
    for tool in TOOLS:
        tool_dir = root / tool
        if tool_dir.is_dir():
            slugs.update(p.stem for p in tool_dir.glob("*.json"))

    with _lock:
        _state.update(running=True, scanned=0, total=len(slugs), error=None)

    rows = {}
    sources = set()
    seen = set()
    for report_slug in sorted(slugs):
        for tool in TOOLS:
            for owner, category, severity, detail in _parse_report(tool, report_slug):
                fp = (owner,) + _fingerprint(tool, detail)
                if fp in seen:
                    continue
                seen.add(fp)
                key = (owner, tool, category, severity)
                rows[key] = rows.get(key, 0) + 1
                if owner != report_slug:
                    sources.add((owner, tool, report_slug))
        with _lock:
            _state["scanned"] += 1

    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM findings")
        cur.executemany(
            "INSERT INTO findings (slug, tool, category, severity, count) VALUES (?,?,?,?,?)",
            [(s, t, c, sev, n) for (s, t, c, sev), n in rows.items()],
        )
        cur.execute("DELETE FROM findings_sources")
        cur.executemany(
            "INSERT OR IGNORE INTO findings_sources (slug, tool, report_slug) VALUES (?,?,?)",
            sorted(sources),
        )
        stamp = datetime.now().isoformat()
        cur.execute(
            "INSERT INTO findings_meta (id, indexed_at, plugins_scanned) VALUES (1,?,?) "
            "ON CONFLICT(id) DO UPDATE SET indexed_at=excluded.indexed_at, "
            "plugins_scanned=excluded.plugins_scanned",
            (stamp, len(slugs)),
        )
        conn.commit()
    finally:
        conn.close()

    with _lock:
        _state.update(running=False, indexed_at=stamp)


def summary_by_slug():
    """{slug: {categories: {cat: n}, total: n, worst: severity, risk: int}}."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT slug, category, severity, SUM(count) AS n FROM findings "
            "GROUP BY slug, category, severity"
        ).fetchall()
    except sqlite3.DatabaseError:
        return {}
    finally:
        conn.close()

    out = {}
    for row in rows:
        entry = out.setdefault(row["slug"], {"categories": {}, "total": 0, "worst": None, "risk": 0})
        entry["categories"][row["category"]] = entry["categories"].get(row["category"], 0) + row["n"]
        entry["total"] += row["n"]
        if SEVERITY_RANK.get(row["severity"], 0) > SEVERITY_RANK.get(entry["worst"] or "", 0):
            entry["worst"] = row["severity"]
        entry["risk"] = max(entry["risk"], CATEGORY_RANK.get(row["category"], 0))
    return out


# ============================================================================
# Blueprint
# ============================================================================

findings_bp = Blueprint("findings", __name__, url_prefix="/api/findings")


@findings_bp.route("/summary")
def api_summary():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        meta = conn.execute("SELECT indexed_at, plugins_scanned FROM findings_meta WHERE id=1").fetchone()
    except sqlite3.DatabaseError:
        meta = None
    finally:
        conn.close()
    return jsonify({
        "plugins": summary_by_slug(),
        "categories": list(CATEGORIES),
        "indexed_at": meta["indexed_at"] if meta else None,
        "plugins_scanned": meta["plugins_scanned"] if meta else 0,
    })


@findings_bp.route("/reindex", methods=["POST"])
def api_reindex():
    with _lock:
        if _state["running"]:
            return jsonify({"status": "already_running", **_state})

    def work():
        try:
            reindex()
        except Exception as exc:  # keep the worker from dying silently
            with _lock:
                _state.update(running=False, error=str(exc)[-400:])

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"status": "started"})


@findings_bp.route("/reindex-status")
def api_reindex_status():
    with _lock:
        state = dict(_state)
    state["is_complete"] = not state["running"]
    return jsonify(state)


@findings_bp.route("/verdict", methods=["POST"])
def api_set_verdict():
    """Persist a triage verdict for one finding (verdict='' clears it)."""
    data = request.json or {}
    tool = data.get("tool")
    slug = data.get("slug")
    rule = data.get("rule")
    verdict = data.get("verdict", "")
    if tool not in _PARSERS or not slug or not rule:
        return jsonify({"error": "tool, slug and rule are required"}), 400
    if verdict and verdict not in VERDICTS:
        return jsonify({"error": f"verdict must be one of {VERDICTS} or empty"}), 400
    result = set_verdict(tool, slug, rule, data.get("rel") or data.get("file"),
                         data.get("line"), verdict, data.get("note", ""))
    return jsonify(result)


@findings_bp.route("/reports-available")
def api_reports_available():
    """Whether the analysis output exists at all, for a useful empty state."""
    root = reports_dir()
    return jsonify({
        "root": str(root),
        "exists": root.is_dir(),
        "tools": {t: (root / t).is_dir() for t in TOOLS},
    })
