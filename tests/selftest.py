# Offline self-test for PBP Studio -- no AI backend, no game install needed.
# Covers the magic table, XML writer, settings, backend readiness, export and the master-image upload.
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

from PIL import Image

from magics import ui_magics, magic_number, MAGIC_TABLE
from engine import pbp_xml, slugify


def test_magics():
    ui = ui_magics()
    assert len(ui) == 26, len(ui)
    assert magic_number("Default Magic") == 1, "default magic must stay index 1 (shipped template)"
    assert magic_number("Lightning") == 3
    assert [n for n, m in MAGIC_TABLE if m == "Paint"] == [26]


def test_xml():
    xml = pbp_xml('A&B "quoted"', 3)
    assert 'displayname="A&amp;B &quot;quoted&quot;"' in xml, xml
    assert "<magictype>3</magictype>" in xml
    assert xml.endswith("\r\n")
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    assert root.tag == "character" and root.get("displayname") == 'A&B "quoted"'


def test_slug():
    assert slugify("Green Knight!") == "Green_Knight"
    assert slugify("") == "character"


def test_settings_defaults_and_roundtrip():
    import engine

    old = engine.SETTINGS_FILE, engine.APP_DATA
    try:
        with tempfile.TemporaryDirectory() as d:
            engine.APP_DATA, engine.SETTINGS_FILE = Path(d), Path(d) / "settings.json"
            s = engine.load_settings()
            assert s["backend"] == "klein" and s["steps"] == 40
            engine.save_settings({"backend": "qwen", "seed": None})
            assert json.loads(engine.SETTINGS_FILE.read_text())["backend"] == "qwen"
            assert engine.load_settings()["backend"] == "qwen"
            engine.SETTINGS_FILE.write_text("{not json", encoding="utf-8")
            assert engine.load_settings()["backend"] == "klein", "a corrupt settings file must fall back"
    finally:
        engine.SETTINGS_FILE, engine.APP_DATA = old


def test_settings_migrate_old_shipped_defaults_but_keep_choices():
    import engine

    old = engine.SETTINGS_FILE, engine.APP_DATA
    try:
        with tempfile.TemporaryDirectory() as d:
            engine.APP_DATA, engine.SETTINGS_FILE = Path(d), Path(d) / "settings.json"
            engine.SETTINGS_FILE.write_text(json.dumps(
                {"sampler": "rk_beta", "scheduler": "beta57", "cfg": 3, "steps": 40, "output_dir": "X"}))
            s = engine.load_settings()
            assert (s["sampler"], s["scheduler"], s["cfg"]) == ("er_sde", "simple", 4.0), s
            assert s["output_dir"] == "X", "user folders must survive the migration"
            engine.SETTINGS_FILE.write_text(json.dumps({"sampler": "euler", "cfg": 5.5}))
            s = engine.load_settings()
            assert s["sampler"] == "euler" and s["cfg"] == 5.5, "a deliberate choice must be kept"
    finally:
        engine.SETTINGS_FILE, engine.APP_DATA = old


def test_master_prompt_uses_the_model_card_format():
    import pipeline

    p = pipeline.master_prompt("taco boy with brown boots.")
    assert p.startswith("masterpiece, best quality, score_7, safe, solo, full body")
    assert "\nTaco boy with brown boots. The character is drawn" in p
    assert pipeline.MASTER_NEG.startswith("worst quality, low quality, score_1")


def test_wait_ready_rejects_dead_backend():
    """A SwarmUI whose backend errored must raise, not report ready."""
    import engine

    client = engine.SwarmClient(url="http://127.0.0.1:1")
    client._post = lambda path, body, timeout=30: {"0": {"status": "errored"}}
    try:
        client.wait_ready(log=lambda m: None, timeout_s=0.3, poll_s=0.05)
    except RuntimeError as e:
        assert "never became ready" in str(e)
    else:
        raise AssertionError("dead backend must not report ready")


def test_wait_ready_restarts_an_errored_backend_once():
    """SwarmUI's ComfyUI process errors out after an interrupted session; one restart must recover it."""
    import engine

    calls = []

    def fake(path, body, timeout=30):
        calls.append(path)
        if path == "/API/ListBackends":
            return {"0": {"status": "running" if "/API/RestartBackends" in calls else "errored"}}
        if path == "/API/GenerateText2Image":
            return {"images": ["x"]}
        return {"success": True}

    c = engine.SwarmClient(url="http://127.0.0.1:1")
    c.session = lambda: "s"
    c._post = fake
    assert c.wait_ready(log=lambda m: None, timeout_s=5, poll_s=0.01) is True
    assert calls.count("/API/RestartBackends") == 1


def test_a_timed_out_render_interrupts_swarmui_before_the_retry():
    import engine

    calls = []

    def fake(path, body, timeout=30):
        calls.append(path)
        if path == "/API/GenerateText2Image":
            raise TimeoutError("timed out")
        return {"success": True}

    c = engine.SwarmClient(url="http://127.0.0.1:1")
    c.session = lambda: "s"
    c._post = fake
    try:
        c.render("p", 64, 64, "m", 4, 1.0, 1)
    except TimeoutError:
        pass
    else:
        raise AssertionError("the timeout must still surface so the piece is retried")
    assert calls[-1] == "/API/InterruptAll", calls


def test_export_writes_painting_and_xml():
    import engine
    from test_pipeline import FakeJob

    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
        e = engine.Engine()
        job = FakeJob(d)
        job.say = lambda m: None
        canvas = Image.new("RGBA", (2048, 2048), (0, 0, 0, 0))
        e._export(job, canvas, [("helm", Image.new("RGBA", (234, 332), (255, 0, 0, 255)))],
                  {"output_dir": out, "name": "Taco & Co", "magic": "Poison"})
        assert Image.open(Path(out) / "painting.png").size == (2048, 2048)
        xml = (Path(out) / "pbp.xml").read_text(encoding="utf-8")
        assert 'displayname="Taco &amp; Co"' in xml and f"<magictype>{magic_number('Poison')}</magictype>" in xml
        assert job.state == "done" and Path(job.result["sheet"]).exists()
        assert not list(Path(out).glob("*.tmp")), "temp files must not be left in the watched folder"


def test_master_upload_is_validated_and_stored_as_png():
    import base64
    import server

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (10, 200, 30)).save(buf, "JPEG")
    url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    path = Path(server.save_master(url)["path"])
    try:
        assert path.suffix == ".png" and Image.open(path).size == (40, 30)
        # the same guard the server applies to /api/file, so a packaged-app redirect of new
        # files under %LOCALAPPDATA% cannot make a just-written master unreadable
        assert server.contained(path, server.allowed_roots()) is not None, (path, server.allowed_roots())
    finally:
        path.unlink(missing_ok=True)
    try:
        server.save_master("data:image/png;base64,AAAA")
    except RuntimeError as e:
        assert "not a readable image" in str(e)
    else:
        raise AssertionError("garbage must be rejected")


def test_data_roots_follow_a_packaged_app_redirect():
    r"""Packaged (MSIX) hosts redirect new files under %LOCALAPPDATA% to Packages\<app>\LocalCache.
    A file the app just wrote then resolves outside realpath(APP_DATA); the guard must still accept it,
    and must still refuse everything else."""
    import server

    real_realpath = os.path.realpath
    with tempfile.TemporaryDirectory() as d:
        d = real_realpath(d)  # CI temp is an 8.3 short path (RUNNER~1); the guard compares long forms
        root = os.path.join(d, "Local", "PBP-Studio")
        cache = os.path.join(d, "Packages", "Host_x", "LocalCache", "Local", "PBP-Studio")
        os.makedirs(root)
        os.makedirs(cache)
        root_key = os.path.normcase(real_realpath(root))

        def redirected(p):
            # simulate the redirect: the folder itself resolves in place, anything new inside it in the cache
            full = real_realpath(p)
            if os.path.normcase(full).startswith(root_key + os.sep):
                return os.path.join(cache, full[len(root_key) + 1:])
            return full

        os.path.realpath = redirected
        try:
            server._data_roots.pop(os.path.normcase(os.path.abspath(root)), None)
            roots = server.data_roots(root)
            new_file = os.path.join(root, "master", "x.png")
            assert server.contained(new_file, [Path(real_realpath(root))]) is None, "old behaviour: refused"
            assert [os.path.normcase(str(r)) for r in roots] == [root_key, os.path.normcase(cache)], roots
            assert server.contained(new_file, roots) == os.path.join(cache, "master", "x.png")
            assert server.contained(os.path.join(d, "elsewhere.png"), roots) is None
            assert server.contained(os.path.join(root, "..", "elsewhere.png"), roots) is None
            assert server.contained(cache + "_evil" + os.sep + "x.png", roots) is None, "folder boundary"
        finally:
            os.path.realpath = real_realpath
            server._data_roots.pop(os.path.normcase(os.path.abspath(root)), None)
        assert not [f for f in os.listdir(root) if f.startswith(".pbp-probe-")], "probe file left behind"


def test_junction_inside_data_root_cannot_escape():
    if os.name != "nt":
        return
    import _winapi
    import server

    with tempfile.TemporaryDirectory() as d:
        root, outside = os.path.join(d, "root"), os.path.join(d, "outside")
        os.makedirs(root)
        os.makedirs(outside)
        Path(outside, "secret.txt").write_text("x")
        _winapi.CreateJunction(outside, os.path.join(root, "link"))
        try:
            roots = server.data_roots(root)
            assert server.contained(os.path.join(root, "link", "secret.txt"), roots) is None
        finally:
            os.rmdir(os.path.join(root, "link"))
            server._data_roots.pop(os.path.normcase(os.path.abspath(root)), None)


def test_cli_help_and_version_print_and_exit():
    """--help / --version answer on stdout and exit 0 without starting the server or a browser."""
    import subprocess

    srv = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "server.py")
    env = {**os.environ, "PBP_PORT": "1"}  # a server start would fail loudly on port 1
    v = subprocess.run([sys.executable, srv, "--version"], capture_output=True, text=True, timeout=30, env=env)
    assert v.returncode == 0 and v.stdout.strip().startswith("PBP-Studio "), (v.returncode, v.stdout, v.stderr)
    import version
    assert v.stdout.strip() == f"PBP-Studio {version.APP_VERSION}"
    h = subprocess.run([sys.executable, srv, "--help"], capture_output=True, text=True, timeout=30, env=env)
    assert h.returncode == 0 and "usage: pbp-studio" in h.stdout and "--no-browser" in h.stdout, h.stdout
    assert "serving at" not in h.stdout + v.stdout
    bad = subprocess.run([sys.executable, srv, "--bogus"], capture_output=True, text=True, timeout=30, env=env)
    assert bad.returncode == 2 and "unrecognized arguments" in bad.stderr


def _server(*args, timeout=60):
    import subprocess

    srv = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "server.py")
    env = {**os.environ, "PBP_PORT": "1"}  # a server start would fail loudly on port 1
    return subprocess.run([sys.executable, srv, *args], capture_output=True, text=True, timeout=timeout, env=env)


def test_check_json_is_one_bounded_document_and_starts_nothing():
    """--check --json: one compact JSON document under 8 KB, stderr empty, exit 0 when the app itself is
    healthy (a stopped SwarmUI or a missing game is a warning with a fix, not a failure)."""
    r = _server("--check", "--json")
    assert r.returncode == 0 and r.stderr == "", (r.returncode, r.stdout, r.stderr)
    out = r.stdout.strip()
    assert len(out.encode()) < 8192 and "\n" not in out, "bounded and compact when piped"
    doc = json.loads(out)
    assert {"ok", "ready", "app", "swarm", "models", "template", "problems", "warnings", "next"} <= set(doc), doc
    assert doc["ok"] is True and doc["problems"] == []
    assert all(w["what"] and w["fix"] for w in doc["warnings"])
    if not doc["swarm"]["up"]:
        assert doc["ready"] is False and any("SwarmUI" in w["what"] for w in doc["warnings"])
    assert "steps" not in doc["settings"], "default view is redacted to the key settings"
    full = json.loads(_server("--check", "--json", "--full").stdout)
    assert "steps" in full["settings"]
    text = _server("--check")
    assert text.returncode == 0 and "next:" in text.stdout and "serving at" not in text.stdout


def test_json_usage_errors_are_one_envelope_on_stdout():
    for argv in (["--json", "--bogus"], ["--json"], ["--check", "--json", "--no-browser"]):
        r = _server(*argv)
        assert r.returncode == 2 and r.stderr == "", (argv, r.returncode, r.stderr)
        doc = json.loads(r.stdout)
        assert doc["ok"] is False and doc["error"] and doc["fix"], doc
        assert doc["next"] == "pbp-studio --check --json"


def test_status_probes_swarmui_once_and_skips_models_while_it_is_down():
    import engine

    e = engine.Engine()
    calls = []
    e.swarm.is_up = lambda timeout=3.0: calls.append("is_up") or False
    e.swarm.list_models = lambda: calls.append("list_models") or []
    st = e.status(download=False)
    assert calls == ["is_up"], calls
    assert st["swarm"]["up"] is False and st["models"] == {}


def test_a_stopped_swarmui_is_detected_fast():
    """A refused connect to "localhost" costs 2-4 s on Windows; the socket pre-probe keeps it short."""
    import socket
    import time

    import engine

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    t0 = time.monotonic()
    assert engine.SwarmClient(url=f"http://localhost:{port}").is_up() is False
    assert time.monotonic() - t0 < 2.5, time.monotonic() - t0
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        assert engine.SwarmClient(url=f"http://localhost:{srv.getsockname()[1]}").port_open() is True


def test_swarmui_install_is_found_one_folder_deep_on_a_drive():
    import engine

    with tempfile.TemporaryDirectory() as d:
        root = os.path.join(d, "Tools", "SwarmUI")
        exe = Path(root) / engine.SWARM_EXE
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        cands = engine.swarm_root_candidates(drives=[d])
        assert os.path.join(d, "SwarmUI") in cands and root in cands
        real = engine.swarm_root_candidates
        engine.swarm_root_candidates = lambda drives=None: [os.path.join(d, "SwarmUI"), root]
        try:
            assert engine.SwarmClient(url="http://127.0.0.1:1").root == root
        finally:
            engine.swarm_root_candidates = real


def test_list_models_returns_bare_names():
    """A model in a sub-folder is listed with its folder; the backend check must still find it."""
    import engine

    c = engine.SwarmClient(url="http://127.0.0.1:1")
    c.session = lambda: "s"
    c._post = lambda path, body, timeout=30: {"files": [{"name": "Anima/woomixAnima_v15.safetensors"},
                                                       {"name": "flux-2-klein-4b-fp8.safetensors"}]}
    assert c.list_models() == ["woomixAnima_v15", "flux-2-klein-4b-fp8"]


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {t.__name__}: {e}")
        except Exception as e:
            failed += 1
            print(f"ERROR {t.__name__}: {type(e).__name__}: {e}")
    import test_server_guard
    failed += test_server_guard.main()
    print(f"\n{len(tests)} selftests + server guard: {'FAIL' if failed else 'ALL PASS'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
