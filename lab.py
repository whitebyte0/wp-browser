#!/usr/bin/env python3
"""Dynamic WordPress testing lab - per-plugin isolated Docker instances.

Cross-platform (Windows/Linux/macOS): pure Python, drives the `docker compose`
CLI. The only host requirement is Docker (with the compose plugin) on PATH.

Three ways to use it:
  1. Integrated:  app.py registers this module's blueprint  ->  /lab
  2. CLI:         python lab.py spawn gosmtp | stop gosmtp | list | wp <slug> <args...>
  3. Library:     from lab import spawn, stop, list_instances

Each spawn = isolated compose project (lab-<slug>): own WordPress + MariaDB +
own port, corpus plugin mounted read-only (pass rw=True to allow writes).
Stop destroys the volumes, so every spawn starts from clean state.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Blueprint, jsonify, redirect, request

LAB_DIR = Path(__file__).resolve().parent
COMPOSE_FILE = LAB_DIR / "lab-compose.yml"
BOOTSTRAP = LAB_DIR / "lab_bootstrap.sh"
INSTANCES_DIR = LAB_DIR / "lab_instances"
INSTANCES_DIR.mkdir(exist_ok=True)


def plugins_dir() -> Path:
    """Corpus location: WP_LAB_PLUGINS env var, else ~/Documents/wp-labs/plugins."""
    env = os.environ.get("WP_LAB_PLUGINS")
    if env:
        return Path(env)
    return Path.home() / "Documents" / "wp-labs" / "plugins"


def _run(cmd, **kw):
    """Run a command without shell involvement (cross-platform, no bashisms)."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        **kw,
    )


def docker_available() -> bool:
    return shutil.which("docker") is not None and _run(["docker", "version"]).returncode == 0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _plugin_mount_dir(slug: str) -> Path:
    """Corpus zips often extract to slug/slug/<files>; WP needs plugins/<slug>/<slug>.php."""
    pdir = plugins_dir() / slug
    inner = pdir / slug
    if (inner / f"{slug}.php").is_file():
        return inner
    # Vendors occasionally misspell their own main file (accelerated-
    # moblie-pages.php). If the outer dir holds no PHP of its own, the inner
    # dir is the real plugin root whatever its main file is called.
    if inner.is_dir() and not any(pdir.glob("*.php")):
        return inner
    return pdir


def _compose_env(slug: str, port: int, ro: bool) -> dict:
    env = os.environ.copy()
    pdir = _plugin_mount_dir(slug).resolve()
    env.update({
        "PLUGIN_SLUG": slug,
        "PLUGIN_DIR": pdir.as_posix(),
        "PORT": str(port),
        "RO_FLAG": ":ro" if ro else "",
    })
    return env


def _compose(project: str, *args: str, env=None):
    return _run(["docker", "compose", "-p", project, "-f", str(COMPOSE_FILE), *args],
                env=env or os.environ.copy())


def list_instances() -> dict:
    out = {}
    for f in INSTANCES_DIR.glob("*.json"):
        try:
            out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return out


def _compose_projects() -> tuple[dict, bool]:
    """All compose projects on this host: {name: status} plus a reachable flag.

    One `docker compose ls` call reconciles every instance at once - the
    JSON files are only a cache and go stale whenever containers are
    stopped outside this app.
    """
    r = _run(["docker", "compose", "ls", "--all", "--format", "json"])
    if r.returncode != 0:
        return {}, False
    try:
        return {p.get("Name", ""): p.get("Status", "") for p in json.loads(r.stdout or "[]")}, True
    except ValueError:
        return {}, False


def _project_port(project: str) -> int:
    """Published host port of a live project's wordpress service (0 if none)."""
    r = _compose(project, "port", "wordpress", "80")
    for line in (r.stdout or "").splitlines():
        # output like "0.0.0.0:32768" - take the part after the last colon
        tail = line.strip().rsplit(":", 1)[-1]
        if tail.isdigit():
            return int(tail)
    # Fallback: label query needs no compose-file interpolation, so it works
    # even when the interpolated file would be invalid without env vars.
    r = _run(["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
              "--format", "{{.Ports}}"])
    for line in (r.stdout or "").splitlines():
        # like "0.0.0.0:32768->80/tcp" - host port before the first arrow
        head = line.strip().split("->")[0]
        tail = head.rsplit(":", 1)[-1]
        if tail.isdigit():
            return int(tail)
    return 0


def reconcile_instances() -> tuple[dict, bool]:
    """Instance files corrected against real Docker state.

    Returns ({slug: info}, docker_reachable). Files are never touched when
    Docker can't be reached - in that case the truth is simply unknown.
    """
    instances = list_instances()
    projects, ok = _compose_projects()
    if not ok:
        return instances, False

    for slug, info in list(instances.items()):
        project = info.get("project") or f"lab-{slug}"
        status = projects.get(project, "")
        fpath = INSTANCES_DIR / f"{slug}.json"
        running = status.startswith("running")

        if info.get("starting"):
            if running:
                # Spawn thread died after `up` succeeded (e.g. server restart).
                # The lab is real - rebuild the instance info from Docker.
                port = _project_port(project)
                if port:
                    info = {
                        "slug": slug, "project": project, "port": port,
                        "ro": info.get("ro", True),
                        "url": f"http://localhost:{port}",
                        "admin": "admin / admin123",
                        "subscriber": "labsub / sub123",
                        "subscriber_app_password": "",
                    }
                    fpath.write_text(json.dumps(info, indent=1), encoding="utf-8")
                    instances[slug] = info
            elif time.time() - fpath.stat().st_mtime > 120:
                # Dead placeholder: no project, no spawn thread to finish it.
                info = {"slug": slug, "error": "spawn interrupted (server restarted or spawn failed)"}
                fpath.write_text(json.dumps(info), encoding="utf-8")
                instances[slug] = info
        elif not info.get("error"):
            if not status:
                # Containers gone (external down / reboot) - same state as stop().
                fpath.unlink(missing_ok=True)
                del instances[slug]
            elif not running:
                info.setdefault("state", "stopped")

    # Adopt orphans: a lab-* project running in Docker with no instance file
    # (a stop that deleted the file but failed to tear down, or a spawn whose
    # thread died). Without this the list - and the Refresh button - is
    # blind to actually-running containers.
    for project, status in projects.items():
        if not project.startswith("lab-") or not status.startswith("running"):
            continue
        slug = project[len("lab-"):]
        if slug in instances:
            continue
        port = _project_port(project)
        info = {
            "slug": slug, "project": project, "port": port, "ro": True,
            "url": f"http://localhost:{port}" if port else "",
            "admin": "admin / admin123",
            "subscriber": "labsub / sub123",
            "subscriber_app_password": "", "adopted": True,
        }
        (INSTANCES_DIR / f"{slug}.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        instances[slug] = info
    return instances, True


def spawn(slug: str, rw: bool = False) -> dict:
    """Start an isolated WP instance for one corpus plugin. Blocks until ready."""
    pdir = _plugin_mount_dir(slug)
    if not pdir.is_dir():
        raise FileNotFoundError(f"no such plugin in corpus: {slug} ({plugins_dir()})")
    if not docker_available():
        raise RuntimeError("docker engine not reachable (is Docker running?)")

    project = f"lab-{slug}"
    port = _free_port()
    env = _compose_env(slug, port, ro=not rw)

    up = _compose(project, "up", "-d", "--wait", env=env)
    if up.returncode != 0:
        raise RuntimeError(f"compose up failed: {up.stderr[-800:]}")

    # WP install + users + plugin activation. The port has to reach wp-cli:
    # WordPress bakes siteurl/home into the DB at install time, and a wrong
    # value makes every request redirect off the site. set -eu in the script
    # means a non-zero exit = WordPress never got installed - a lab in that
    # state just shows the install wizard, so fail the spawn loudly instead.
    bs = _compose(project, "run", "--rm", "cli", "sh", "/bootstrap.sh", slug, str(port), env=env)
    if bs.returncode != 0:
        raise RuntimeError(f"bootstrap failed - WordPress not installed: {bs.stderr[-400:]}")

    # Application Password for the subscriber - the low-priv credential for
    # Abilities-API / MCP privilege-boundary testing. Captured for the UI.
    ap = _compose(project, "run", "--rm", "cli", "wp", "user", "application-password",
                  "create", "labsub", "labsub-mcp", "--allow-root", env=env)
    app_password = ""
    for line in (ap.stdout or "").splitlines():
        # wp-cli prints the password as a long base64ish token on its own line
        parts = line.split()
        if parts and len(parts[-1]) > 30 and " " not in parts[-1].strip():
            candidate = parts[-1].strip()
            if all(c.isalnum() or c in " -_" for c in candidate) and not candidate.startswith("-"):
                app_password = candidate

    info = {
        "slug": slug,
        "project": project,
        "port": port,
        "ro": not rw,
        "url": f"http://localhost:{port}",
        "admin": "admin / admin123",
        "subscriber": "labsub / sub123",
        "subscriber_app_password": app_password,
    }
    (INSTANCES_DIR / f"{slug}.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


def stop(slug: str) -> None:
    project = f"lab-{slug}"
    info = list_instances().get(slug) or {}
    # The compose file interpolates ${PLUGIN_DIR}/${PORT}/...; without them
    # the bind spec collapses to ":/path" and every compose command aborts
    # with "invalid spec" - including `down`. Values don't matter for
    # teardown, they just have to be non-empty.
    env = _compose_env(slug, info.get("port", 0), ro=info.get("ro", True))
    down = _compose(project, "down", "-v", "--remove-orphans", env=env)
    if down.returncode != 0:
        raise RuntimeError(f"compose down failed: {down.stderr[-400:]}")
    (INSTANCES_DIR / f"{slug}.json").unlink(missing_ok=True)


def wp(slug: str, args: list) -> subprocess.CompletedProcess:
    """Run a wp-cli command inside the instance, e.g. wp('gosmtp', ['plugin','list'])."""
    info = list_instances().get(slug)
    if not info:
        raise RuntimeError(f"no running instance for {slug}")
    env = _compose_env(slug, info["port"], ro=info.get("ro", True))
    return _compose(info["project"], "run", "--rm", *["cli", "wp", *args, "--allow-root"], env=env)


# ============================================================================
# Flask blueprint - mounted by app.py under /lab
# ============================================================================

lab_bp = Blueprint("lab", __name__, url_prefix="/lab")


@lab_bp.route("/")
def page():
    """The lab UI is a tab in the dashboard SPA; keep the old URL working."""
    return redirect("/#/lab")


@lab_bp.route("/api/list")
def api_list():
    instances, docker_ok = reconcile_instances()
    return jsonify({"docker": docker_ok, "instances": instances})


@lab_bp.route("/api/corpus")
def api_corpus():
    """Plugin slugs available to spawn, plus Docker reachability."""
    root = plugins_dir()
    slugs = sorted(p.name for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    return jsonify({
        "slugs": slugs,
        "root": str(root),
        "docker": docker_available(),
    })


@lab_bp.route("/api/spawn", methods=["POST"])
def api_spawn():
    slug = (request.json or {}).get("slug") or request.form.get("slug")
    rw = (request.json or {}).get("rw", False) or request.form.get("rw") == "on"
    if not slug:
        return jsonify({"error": "slug required"}), 400
    instances, _ = reconcile_instances()
    existing = instances.get(slug)
    if existing and not existing.get("error") and existing.get("state") != "stopped":
        return jsonify({"error": "already running"}), 409
    (INSTANCES_DIR / f"{slug}.json").write_text(
        json.dumps({"slug": slug, "starting": True}), encoding="utf-8")

    def work():
        try:
            spawn(slug, rw=rw)
        except Exception as e:  # leave a trace instead of a stuck "starting"
            (INSTANCES_DIR / f"{slug}.json").write_text(
                json.dumps({"slug": slug, "error": str(e)[-400:]}), encoding="utf-8")

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"status": "starting", "slug": slug})


@lab_bp.route("/api/stop", methods=["POST"])
def api_stop():
    slug = (request.json or {}).get("slug") or request.form.get("slug")
    if not slug:
        return jsonify({"error": "slug required"}), 400

    def work():
        try:
            stop(slug)
        except Exception as e:  # surface the failure instead of a silent no-op
            print(f"lab stop error: {e}")
            (INSTANCES_DIR / f"{slug}.json").write_text(
                json.dumps({"slug": slug, "error": f"stop failed: {str(e)[-400:]}"}),
                encoding="utf-8")

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"status": "stopping", "slug": slug})


# ============================================================================
# Standalone CLI (no Flask app needed)
# ============================================================================

def main(argv):
    usage = "usage: lab.py [list | spawn <slug> [--rw] | stop <slug> | wp <slug> <wp-args...>]"
    if not argv or argv[0] in ("-h", "--help"):
        print(usage)
        return 0
    cmd, args = argv[0], argv[1:]
    if cmd == "list":
        inst, docker_ok = reconcile_instances()
        if not docker_ok:
            print("docker unreachable - showing file state only (may be stale)")
        if not inst:
            print("no running instances")
        for slug, i in sorted(inst.items()):
            if i.get("starting"):
                print(f"{slug:36} starting...")
            elif i.get("error"):
                print(f"{slug:36} ERROR: {i['error']}")
            elif i.get("state") == "stopped":
                print(f"{slug:36} stopped (containers exited; stop to clean up)")
            else:
                ap = f"  AP={i['subscriber_app_password']}" if i.get("subscriber_app_password") else ""
                print(f"{slug:36} {i['url']}  admin/admin123{ap}")
        return 0
    if cmd == "spawn" and args:
        slug = args[0]
        rw = "--rw" in args[1:]
        print(f"spawning {slug} ({'rw' if rw else 'ro'} mount), first run may pull images...")
        try:
            info = spawn(slug, rw=rw)
        except Exception as e:
            print(f"spawn failed: {e}", file=sys.stderr)
            return 1
        print(f"ready: {info['url']}  admin/admin123  subscriber labsub/sub123")
        if info["subscriber_app_password"]:
            print(f"subscriber Application Password: {info['subscriber_app_password']}")
        return 0
    if cmd == "stop" and args:
        stop(args[0])
        print("stopped and cleaned")
        return 0
    if cmd == "wp" and len(args) >= 2:
        r = wp(args[0], args[1:])
        print(r.stdout or r.stderr)
        return r.returncode
    print(usage, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
