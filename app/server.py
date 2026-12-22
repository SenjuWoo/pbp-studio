# PBP Studio -- local web server (stdlib http.server).
# Serves the UI, wraps the engine as a small JSON API, and streams job status +
# live preview images to the page. Binds to 127.0.0.1 only.
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from version import APP_NAME, APP_VERSION  # noqa: E402  (stdlib only)

CHECK_NEXT = "pbp-studio --check --json"
USAGE_FIX = ("valid flags: --check [--json] [--full], --make \"<design>\" [--name --magic --backend --master --seed "
             "--out --json], --no-browser, --version, --help")
MAKE_FLAGS = ("name", "magic", "backend", "master", "seed", "out")


def emit_json(obj):
    """One JSON document on stdout: compact for a pipe or file, indented for a person at a terminal."""
    tty = sys.stdout.isatty()
    print(json.dumps(obj, indent=2 if tty else None, separators=None if tty else (",", ":")))


class _Parser(argparse.ArgumentParser):
    json_mode = False

    def error(self, message):
        if self.json_mode:
            # an agent asked for JSON: one envelope on stdout, nothing on stderr, exit 2
            emit_json({"ok": False, "error": message, "fix": USAGE_FIX, "next": CHECK_NEXT})
            sys.exit(2)
        super().error(message)


def parse_args(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    p = _Parser(
        prog="pbp-studio",
        description=f"{APP_NAME} {APP_VERSION}: make Castle Crashers PBP characters from a text "
                    "description with a local AI backend. Starts the local web app on "
                    "http://127.0.0.1:<port>/ (port from PBP_PORT, default 8777) and opens it in the browser.",
        epilog="exit codes: 0 ok (--check: the app itself is healthy; read 'ready' and 'warnings' for this PC), "
               "1 --check found a problem with the app itself or --make failed, "
               "2 usage error or the port is taken")
    p.json_mode = "--json" in argv
    p.add_argument("-V", "--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    p.add_argument("--no-browser", action="store_true", help="start the server without opening a browser tab")
    p.add_argument("--check", action="store_true",
                   help="health check without starting the server: Python, packages, template, SwarmUI, models, "
                        "game folder; never downloads or starts anything")
    p.add_argument("--make", metavar="DESIGN", help="make one character without the browser, from a description "
                   "(starts SwarmUI when it is stopped; about 5 minutes on the default backend)")
    p.add_argument("--name", help="with --make: the in-game name")
    p.add_argument("--magic", help="with --make: the move-set, by its in-game name (default Poison)")
    p.add_argument("--backend", choices=["klein", "qwen", "anima"], help="with --make: default is the saved setting")
    p.add_argument("--master", metavar="IMAGE", help="with --make: use this full-body picture as the design")
    p.add_argument("--seed", type=int, help="with --make: repeat an earlier run (default random)")
    p.add_argument("--out", metavar="DIR", help="with --make: folder for painting.png and pbp.xml "
                   "(default: a folder with the character's name in the saved output folder)")
    p.add_argument("--json", action="store_true", help="with --check or --make: one JSON document on stdout")
    p.add_argument("--full", action="store_true", help="with --check: include every setting")
    args = p.parse_args(argv)
    making = args.make is not None
    if making and args.check:
        p.error("--check and --make are separate runs")
    if making and not args.make.strip() and not args.master:
        p.error("--make needs a description of the character")
    stray = [f"--{f}" for f in MAKE_FLAGS if getattr(args, f) is not None]
    if stray and not making:
        p.error(f"{', '.join(stray)} goes with --make")
    if args.json and not (args.check or making):
        p.error("--json goes with --check or --make")
    if args.full and not args.check:
        p.error("--full goes with --check")
    if args.check and args.no_browser:
        p.error("--check does not start the server; drop --no-browser")
    return args


# settings an agent needs to read the check; --full shows every key
_CHECK_SETTINGS = ("backend", "swarm_url", "swarm_root", "game_dir", "template_path", "output_dir")


def check_report(eng=None, full=False):
    """The `--check` result: forge problems (the app itself is broken: exit 1) apart from warnings
    about this PC (no SwarmUI, a missing model or game: named, each with a fix)."""
    problems, warnings = [], []
    report = {"ok": True, "ready": False, "app": {"name": APP_NAME, "version": APP_VERSION},
              "python": sys.version.split()[0]}
    if sys.version_info < (3, 11):
        problems.append({"what": f"Python {report['python']} is too old",
                         "fix": "install Python 3.11+ and delete .venv so START.bat rebuilds it"})
    static = Path(__file__).resolve().parent / "static"
    if not (static / "index.html").is_file():
        problems.append({"what": "app/static/index.html is missing", "fix": "re-extract the release zip"})
    if eng is None:
        try:
            import engine as _engine_mod
            eng = _engine_mod.Engine()
        except ImportError as e:
            problems.append({"what": f"a required package is missing ({e})",
                             "fix": "delete .venv and run START.bat once (it reinstalls requirements.txt)"})
    if eng is not None:
        import pipeline

        st = eng.status(download=False)
        s = st["settings"]
        up, models = st["swarm"]["up"], st["models"]
        report.update(swarm=st["swarm"], models=models,
                      template={k: st["template"].get(k, "") for k in ("ok", "source", "path")},
                      game_dir=st["game_dir"],
                      settings=dict(s) if full else {k: s.get(k, "") for k in _CHECK_SETTINGS})
        if not st["template"]["ok"]:
            warnings.append({"what": "no template yet",
                             "fix": "start the app once (it downloads the official template) or set the game folder"})
        if not up:
            fix = ("start SwarmUI, or press Generate in the app (it starts SwarmUI from "
                   f"{st['swarm']['root']})") if st["swarm"]["root"] else \
                  "install SwarmUI, or set swarm_root in the settings (or the SWARMUI_ROOT variable) to its folder"
            warnings.append({"what": f"SwarmUI is not answering at {st['swarm']['url']}", "fix": fix})
        backend = s.get("backend") or "klein"
        models_ok = up and models.get("anima") and (backend not in pipeline.DOWNLOADS or models.get(backend))
        if up:
            if not models.get("anima"):
                warnings.append({"what": f"model {pipeline.ANIMA_MODEL} (design step) is not in SwarmUI",
                                 "fix": "add an Anima model to SwarmUI/Models/Stable-Diffusion"})
            if backend in pipeline.DOWNLOADS and not models.get(backend):
                warnings.append({"what": f"model {pipeline.EDIT_MODELS[backend]} ({backend}) is not in SwarmUI",
                                 "fix": f"get it from {pipeline.DOWNLOADS[backend]}"})
        if not st["game_dir"]:
            warnings.append({"what": "Castle Crashers install not found (only Install into game needs it)",
                             "fix": "set the game folder in the settings"})
        for key in ("game_dir", "template_path", "swarm_root"):
            v = s.get(key)
            if v and not os.path.exists(v):
                warnings.append({"what": f"configured {key} no longer exists: {v}",
                                 "fix": f"clear or correct {key} in the settings"})
        report["ready"] = bool(st["template"]["ok"] and models_ok)
    report["ok"] = not problems
    report["ready"] = report["ok"] and report["ready"]
    report["problems"], report["warnings"] = problems, warnings
    first = (problems or warnings or [None])[0]
    report["next"] = first["fix"] if first else "pbp-studio"
    return report


def run_check(args):
    report = check_report(full=args.full)
    if args.json:
        emit_json(report)
    else:
        print(f"{APP_NAME} {APP_VERSION} on Python {report['python']}: "
              f"{'healthy' if report['ok'] else 'BROKEN'}, {'ready' if report['ready'] else 'not ready'}")
        if "swarm" in report:
            print(f"  SwarmUI  {'up' if report['swarm']['up'] else 'down'} at {report['swarm']['url']}"
                  f" (install: {report['swarm']['root'] or 'not found'})")
            print(f"  models   {', '.join(k for k, v in report['models'].items() if v) or 'none seen'}")
            print(f"  template {report['template']['source'] or 'none yet'}")
            print(f"  game     {report['game_dir'] or 'not found'}")
        for p in report["problems"]:
            print(f"PROBLEM {p['what']} -> {p['fix']}")
        for w in report["warnings"]:
            print(f"WARN    {w['what']} -> {w['fix']}")
        print(f"next: {report['next']}")
    return 0 if report["ok"] else 1


def run_make(args):
    """The `--make` run: the browser's own job, driven from the command line. Progress goes to stderr (silent
    under --json); the result names every file to look at and every piece that failed its checks."""
    import time

    import engine as eng_mod

    t0 = time.monotonic()
    eng = eng_mod.Engine()
    name = args.name or "Custom Character"
    out = args.out or os.path.join(eng.settings["output_dir"], eng_mod.slugify(name))
    params = {k: v for k, v in eng.settings.items() if k in ("steps", "cfg", "sampler", "scheduler", "controlnet",
                                                             "controlnet_strength")}
    params.update(design=args.make, name=name, magic=args.magic or "Poison", backend=args.backend or "",
                  master_png=os.path.abspath(args.master) if args.master else "", seed=args.seed or 0,
                  output_dir=os.path.abspath(out))
    try:
        if params["master_png"] and not os.path.isfile(params["master_png"]):
            raise ValueError(f"master image not found: {params['master_png']}")
        job = eng.start_job(params)
    except ValueError as e:
        if args.json:
            emit_json({"ok": False, "error": str(e), "fix": USAGE_FIX, "next": CHECK_NEXT})
        else:
            print(f"error: {e}", file=sys.stderr)
        return 2
    seen = 0
    try:
        while job.state in ("queued", "running"):
            time.sleep(0.5)
            if not args.json:
                for line in job.logs[seen:]:
                    print(line, file=sys.stderr, flush=True)
                    seen += 1
    except KeyboardInterrupt:
        eng.cancel_job()
        while job.state in ("queued", "running"):
            time.sleep(0.2)
    if not args.json:
        for line in job.logs[seen:]:
            print(line, file=sys.stderr)
    if job.state != "done":
        error = job.error or "cancelled, nothing was written"
        if args.json:
            emit_json({"ok": False, "error": error, "fix": "read `log`, then the warnings of the health check",
                       "log": job.logs[-12:], "next": CHECK_NEXT})
        else:
            print(f"error: {error}\nnext: {CHECK_NEXT}", file=sys.stderr)
        return 1
    r = job.result
    files = {"painting": os.path.join(r["export_dir"], "painting.png"), "xml": os.path.join(r["export_dir"], "pbp.xml"),
             "pieces_sheet": r["sheet"], "master": r["master"]}
    look = "look at the pieces in `rejects` first" if r["rejects"] else "open pieces_sheet and compare it with master"
    nxt = look + "; to redraw the pieces of the same design, add --master <master> and another --seed"
    if args.json:
        emit_json({"ok": True, "name": r["name"], "magic": r["magic"], "seed": job.seed,
                   "seconds": round(time.monotonic() - t0), **files, "rejects": r["rejects"], "next": nxt})
    else:
        print("\n".join([f"{k:13}{v}" for k, v in files.items()] + [f"seed         {job.seed}"]
                        + [f"rejected     {k}: {v}" for k, v in r["rejects"].items()] + [f"next: {nxt}"]))
    return 0


if __name__ == "__main__":
    # --help / --version / --check / --make / a bad flag exit here, before the engine (Pillow, numpy) is
    # imported at module level and before anything binds the port or opens a browser.
    ARGS = parse_args()
    if ARGS.check:
        sys.exit(run_check(ARGS))
    if ARGS.make is not None:
        sys.exit(run_make(ARGS))

from engine import (APP_DATA, Engine, load_settings, save_settings,  # noqa: E402
                    find_game_dir, resolve_template, slugify)
from magics import ui_magics, MAGIC_TABLE  # noqa: E402

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
PORT = int(os.environ.get("PBP_PORT", "8777"))

engine = Engine()
_server_started = threading.Event()

# Only the app's own page may talk to the API. Any web page the user has open can send a
# "simple" POST to 127.0.0.1 (no CORS preflight), and a DNS-rebinding page can reach it under
# a foreign host name, so every request must carry our own Host and, when present, Origin.
_LOCAL_HOSTS = ("127.0.0.1", "localhost")

# Content types for the files the UI loads; anything else is served as raw bytes.
_CTYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
           ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
           ".webp": "image/webp", ".svg": "image/svg+xml", ".json": "application/json",
           ".xml": "application/xml", ".txt": "text/plain", ".ico": "image/x-icon"}


_data_roots = {}


def data_roots(root=None):
    """The real folders that hold the app data folder's files, as contained() sees them.

    Normally just realpath(APP_DATA). When PBP Studio runs as a child of a packaged (MSIX) app,
    such as an agent host, Windows redirects every new file under %LOCALAPPDATA% into
    %LOCALAPPDATA%\\Packages\\<app>\\LocalCache\\Local\\..., so a file the app has just written
    (an uploaded master, a job image) resolves outside realpath(APP_DATA) while older files still
    resolve inside it. A probe file written into the folder shows where new files really land; that
    folder is allowed too. Junctions and ".." are still caught by contained()'s realpath check."""
    root = Path(root or APP_DATA)
    key = os.path.normcase(os.path.abspath(root))
    if key not in _data_roots:
        found = [Path(os.path.realpath(root))]
        try:
            root.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(dir=root, prefix=".pbp-probe-")
            os.close(fd)
            try:
                alias = Path(os.path.realpath(probe)).parent
            finally:
                os.unlink(probe)
            if alias not in found:
                found.append(alias)
        except OSError:
            pass  # read-only or missing data folder: the plain root is all there is
        _data_roots[key] = found
    return list(_data_roots[key])


def allowed_roots():
    roots = data_roots() + [STATIC_DIR.resolve()]
    s = load_settings()
    for key in ("output_dir",):
        v = s.get(key)
        if v:
            try:
                roots.append(Path(v).resolve())
            except Exception:
                pass
    t = s.get("template_path")
    if t:
        try:
            roots.append(Path(t).resolve().parent)
        except Exception:
            pass
    return roots


def contained(p, roots):
    """Real path of p when it lies inside one of roots, else None.

    Normalise first, then prefix-check against each normalised root: that is the guard that
    stops "..", symlinks and absolute paths from escaping, and the one CodeQL recognises."""
    full = os.path.realpath(str(p))
    for root in roots:
        base = os.path.realpath(str(root))
        if full.startswith(base):
            # a real folder boundary: C:\out must not admit C:\outside
            rest = full[len(base):]
            if not rest or rest[0] in "\\/" or base.endswith(("\\", "/")):
                return full
    return None


def job_roots():
    """allowed_roots() plus the folder the last finished job exported to (it may be a folder the
    user typed for that run without saving it as the default)."""
    roots = allowed_roots()
    job = engine.job
    export_dir = (getattr(job, "result", None) or {}).get("export_dir") if job else None
    if export_dir:
        roots.append(Path(export_dir))
    return roots


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{APP_VERSION}"

    # ---------------- helpers ----------------
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            pass  # browser closed the tab / refreshed mid-response

    def _err(self, msg, code=400):
        self._json({"error": str(msg)}, code)

    def _local_request(self):
        """True when the request comes from the app's own page (see _LOCAL_HOSTS)."""
        allowed = {f"{h}:{PORT}" for h in _LOCAL_HOSTS}
        if (self.headers.get("Host") or "").lower() not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin.lower() in {f"http://{a}" for a in allowed}

    def _file(self, path: Path, cache=False):
        try:
            safe = contained(path, allowed_roots())
            if safe is None:
                return self._err("path not allowed", 403)
            with open(safe, "rb") as fh:
                data = fh.read()
        except Exception as e:
            return self._err(e, 404)
        ctype = _CTYPES.get(os.path.splitext(safe)[1].lower(), "application/octet-stream")
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=5" if cache else "no-store")
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionError, OSError):
            pass  # client went away mid-download

    def log_message(self, fmt, *args):
        pass  # quiet by default

    # ---------------- GET ----------------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)
        if not self._local_request():
            return self._err("forbidden: request did not come from the PBP Studio page", 403)
        try:
            if path in ("/", "/index.html"):
                return self._file(STATIC_DIR / "index.html")
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                return self._file(STATIC_DIR / rel, cache=True)
            if path == "/api/status":
                return self._json(engine.status())
            if path == "/api/magics":
                return self._json({"ui": ui_magics(),
                                   "all": [{"num": n, "name": m} for n, m in MAGIC_TABLE]})
            if path == "/api/job":
                job = engine.job
                return self._json(job.status() if job else {"state": "none"})
            if path == "/api/file":
                p = q.get("p", [""])[0]
                if not p:
                    return self._err("missing p")
                return self._file(Path(p))
            return self._err("not found", 404)
        except Exception as e:
            return self._err(e, 500)

    # ---------------- POST ----------------
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if not self._local_request():
            return self._err("forbidden: request did not come from the PBP Studio page", 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            body = {}
        try:
            if parsed.path == "/api/settings":
                s = save_settings(body)
                engine.settings = s
                engine.swarm.url = s.get("swarm_url", engine.swarm.url)
                if body.get("swarm_root") is not None:
                    engine.swarm.root = s.get("swarm_root") or engine.swarm._find_root()
                return self._json({"ok": True, "settings": s})
            if parsed.path == "/api/master":
                return self._json(save_master(body.get("data", "")))
            if parsed.path == "/api/job":
                if body.get("master_png"):  # a page may only name a master the app saved itself
                    safe = contained(body["master_png"], allowed_roots())
                    if not safe or not os.path.isfile(safe):
                        raise ValueError("master image must be one uploaded through the app")
                    body = dict(body, master_png=safe)
                job = engine.start_job(body)
                return self._json({"ok": True, "id": job.id})
            if parsed.path == "/api/cancel":
                engine.cancel_job()
                return self._json({"ok": True})
            if parsed.path == "/api/check-backend":
                up = engine.swarm.is_up()
                return self._json({"up": up, "root": engine.swarm.root})
            if parsed.path == "/api/start-backend":
                try:
                    engine.swarm.ensure_up(log=lambda m: None, wait_s=180)
                    return self._json({"up": True})
                except Exception as e:
                    return self._json({"up": False, "error": str(e)})
            if parsed.path == "/api/pick-folder":
                p = pick_folder()
                return self._json({"path": p or ""})
            if parsed.path == "/api/open-folder":
                # folders only (os.startfile on a file would run it), and only the app's own ones
                safe = contained(body.get("path", ""), job_roots())
                if safe is None:
                    return self._err("only the output folder or a PBP Studio folder can be opened", 403)
                if os.path.isdir(safe):
                    if sys.platform == "win32":
                        os.startfile(safe)  # noqa: S606
                    return self._json({"ok": True})
                return self._err("folder does not exist")
            if parsed.path == "/api/install-to-game":
                try:
                    return self._json(install_to_game(body))
                except PermissionError as e:
                    return self._err(e, 403)
            if parsed.path == "/api/redownload-template":
                try:
                    settings = load_settings()
                    settings["template_path"] = ""
                    save_settings({"template_path": ""})
                    engine.settings = load_settings()
                    p, src = resolve_template(engine.settings)
                    return self._json({"ok": True, "path": str(p), "source": src})
                except Exception as e:
                    return self._err(e)
            return self._err("not found", 404)
        except Exception as e:
            return self._err(e, 500)


def pick_folder():
    """Native folder picker via PowerShell (runs in the user's session)."""
    if sys.platform != "win32":
        return ""
    script = ("Add-Type -AssemblyName System.Windows.Forms; "
              "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
              "$f.Description = 'Choose the folder the game watches (painting.png + pbp.xml go here)'; "
              "if ($f.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
              "{ [Console]::Out.Write($f.SelectedPath) }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", script],
                             capture_output=True, timeout=180)
        return out.stdout.decode(errors="ignore").strip()
    except Exception:
        return ""


def save_master(data_url):
    """Store a user-supplied character image (data URL) as a PNG a job can use as its master design."""
    import base64
    import io
    import time

    from PIL import Image

    try:
        img = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[-1]))).convert("RGB")
    except Exception:
        raise RuntimeError("that file is not a readable image")
    img.thumbnail((1536, 1536))
    dst = APP_DATA / "master"
    dst.mkdir(parents=True, exist_ok=True)
    path = dst / f"{time.strftime('%Y%m%d-%H%M%S')}.png"
    img.save(path, "PNG")
    return {"path": str(path)}


def install_to_game(body):
    """Copy a finished PBP folder into the game's own data/pbplocal/<slug>/ so it lives with the game.

    The source must be the last job's export folder or another PBP Studio folder, and the
    destination must stay inside data/pbplocal."""
    src = contained(body.get("source_dir", ""), job_roots())
    if src is None:
        raise PermissionError("source folder is not a PBP Studio output folder")
    name = slugify(body.get("name", "") or os.path.basename(src))
    if not os.path.isfile(os.path.join(src, "painting.png")):
        raise RuntimeError("source folder has no painting.png")
    game = find_game_dir()
    if not game:
        raise RuntimeError("Castle Crashers install not found")
    base = Path(game) / "data" / "pbplocal"
    dst = contained(base / name, [base])
    if dst is None or dst == os.path.realpath(base):
        raise PermissionError("character name does not make a folder inside data/pbplocal")
    os.makedirs(dst, exist_ok=True)
    for f in ("painting.png", "pbp.xml"):
        sf = os.path.join(src, f)
        if os.path.isfile(sf):
            tmp = os.path.join(dst, f + ".tmp")
            with open(sf, "rb") as fin, open(tmp, "wb") as fout:
                fout.write(fin.read())
            os.replace(tmp, os.path.join(dst, f))
    return {"ok": True, "installed_to": dst}


def _port_open():
    """Something is listening on our port (fast check; /api/status can be slow on first run)."""
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def _server_answering():
    """True when the listener on the port is PBP Studio itself (static page = fast)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=3) as r:
            return b"PBP Studio" in r.read(4096)
    except Exception:
        return False


def main(argv=None):
    args = parse_args(argv)
    if not STATIC_DIR.exists():
        print("static/ missing next to server.py", file=sys.stderr)
        sys.exit(2)

    url = f"http://127.0.0.1:{PORT}/"
    if _port_open():
        if _server_answering():
            print(f"{APP_NAME} is already running at {url}" + ("" if args.no_browser else " - opening it"))
            if not args.no_browser:
                webbrowser.open(url)
            return
        print(f"{APP_NAME}: port {PORT} is used by another program.\n"
              f"Set PBP_PORT to a different port and run this file again.", file=sys.stderr)
        sys.exit(2)

    class SingleServer(ThreadingHTTPServer):
        # Windows needs this to rebind right after a restart (TIME_WAIT); a real second
        # instance is caught by the probe above instead.
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            # a tab closing mid-response is not an error worth a traceback
            if isinstance(sys.exc_info()[1], (ConnectionError, OSError)):
                return
            super().handle_error(request, client_address)

    try:
        httpd = SingleServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        print(f"{APP_NAME}: could not listen on port {PORT} ({e}).\n"
              f"Set PBP_PORT to a different port and run this file again.", file=sys.stderr)
        sys.exit(2)
    print(f"{APP_NAME} {APP_VERSION} serving at {url} (close this window or press Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
