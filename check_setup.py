#!/usr/bin/env python3
"""Pre-flight check for the plugin research dashboard."""
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
OK, WARN, BAD = "ok  ", "warn", "FAIL"


def line(status, label, detail=""):
    print(f"  {status}  {label:<34} {detail}")


def check_files():
    print("\nFiles")
    required = [
        ("app.py", "Flask app"),
        ("findings.py", "static-analysis index"),
        ("lab.py", "docker lab"),
        ("wordpress_plugin_scraper.py", "catalog scraper"),
        ("templates/index.html", "SPA shell"),
        ("static/css/tokens.css", "design tokens"),
        ("static/css/app.css", "styles"),
        ("static/js/main.js", "app entry"),
        ("static/js/api.js", "api client"),
        ("static/vendor/vue.esm-browser.prod.js", "vendored Vue"),
    ]
    ok = True
    for rel, desc in required:
        exists = (BASE / rel).exists()
        line(OK if exists else BAD, rel, desc)
        ok &= exists

    components = list((BASE / "static/js/components").glob("**/*.js"))
    composables = list((BASE / "static/js/composables").glob("*.js"))
    line(OK if components else BAD, "static/js/components/", f"{len(components)} components")
    line(OK if composables else BAD, "static/js/composables/", f"{len(composables)} composables")
    return ok and bool(components) and bool(composables)


def check_dependencies():
    print("\nDependencies")
    ok = True
    for package, desc in [("flask", "web framework"),
                          ("requests", "http client"),
                          ("bs4", "html parsing (beautifulsoup4)")]:
        try:
            __import__(package)
            line(OK, package, desc)
        except ImportError:
            line(BAD, package, f"{desc} - pip install -r requirements.txt")
            ok = False
    return ok


def check_database():
    print("\nDatabase")
    db = BASE / "research.db"
    if not db.exists():
        line(WARN, "research.db", "missing - created on first run")
        return True

    try:
        conn = sqlite3.connect(db)
        cur = conn.cursor()

        cols = {r[1] for r in cur.execute("PRAGMA table_info(plugins)")}
        needed = {"slug", "name", "active_installs", "tested", "vdp_status", "vdp_checked_date"}
        missing = needed - cols
        if missing:
            line(BAD, "plugins schema", f"missing columns: {', '.join(sorted(missing))}")
            return False
        line(OK, "plugins schema", f"{len(cols)} columns")

        total = cur.execute("SELECT COUNT(*) FROM plugins").fetchone()[0]
        tested = cur.execute("SELECT COUNT(*) FROM plugins WHERE tested=1").fetchone()[0]
        known = cur.execute(
            "SELECT COUNT(*) FROM plugins WHERE vdp_status != 'unknown'").fetchone()[0]
        line(OK, "plugins", f"{total} rows, {tested} tested, {known} with VDP checked")

        tables = {r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "findings" in tables:
            n = cur.execute("SELECT COUNT(DISTINCT slug) FROM findings").fetchone()[0]
            total_f = cur.execute("SELECT COALESCE(SUM(count),0) FROM findings").fetchone()[0]
            line(OK, "findings index", f"{n} plugins, {total_f} findings")
        else:
            line(WARN, "findings index", "not built - use Reindex findings in the UI")

        conn.close()
        return True
    except sqlite3.DatabaseError as exc:
        line(BAD, "research.db", str(exc))
        return False


def check_corpus():
    print("\nCorpus")
    labs = Path.home() / "Documents" / "wp-labs"
    zips = labs / "zips"
    plugins = labs / "plugins"
    reports = labs / "reports"

    line(OK if zips.exists() else WARN, "zips/", "download target"
         if zips.exists() else "created on first download")

    if plugins.is_dir():
        n = sum(1 for p in plugins.iterdir() if p.is_dir())
        line(OK, "plugins/", f"{n} extracted (lab spawn source)")
    else:
        line(WARN, "plugins/", "no extracted corpus - lab has nothing to spawn")

    if reports.is_dir():
        found = [t for t in ("psalm", "semgrep") if (reports / t).is_dir()]
        line(OK if found else WARN, "reports/",
             f"tools: {', '.join(found)}" if found else "no psalm/semgrep output")
    else:
        line(WARN, "reports/", "no analysis output - findings column stays empty")
    return True


def main():
    print("=" * 64)
    print("Plugin research dashboard - setup check")
    print("=" * 64)

    results = [
        ("files", check_files()),
        ("dependencies", check_dependencies()),
        ("database", check_database()),
        ("corpus", check_corpus()),
    ]

    print("\n" + "=" * 64)
    failed = [name for name, ok in results if not ok]
    if failed:
        print(f"problems in: {', '.join(failed)}")
        print("  pip install -r requirements.txt")
        return 1

    print("ready.  start with:  python app.py     ->  http://localhost:5000")
    return 0


if __name__ == "__main__":
    sys.exit(main())
