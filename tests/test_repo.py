# Repository contract: public text stays free of machine details, the agent guide is true and small,
# and everything the docs name ships in the release zip (tools/release.py).
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import release  # noqa: E402

BINARY = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".zip"}
# a drive path on any drive but C: (C:\Windows, C:\Program Files ... are generic); the lookbehind skips
# the scheme of a URL such as https
OTHER_DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-BD-Za-bd-z]:[\\/]")
# a user folder other than the sanitized placeholder the screenshot shows
USER_DIR = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!Player\b|<)[^\\/\s\"'`]+", re.I)
GENERIC_USERS = {"runneradmin", "player", "user", "admin", "administrator", "runner", "vssadministrator"}


def public_files():
    """Tracked files plus new ones git would add (ignored and excluded files are local by design)."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    return [REPO / f for f in sorted(set(out)) if (REPO / f).is_file() and Path(f).suffix.lower() not in BINARY]


def test_public_text_names_no_machine_details():
    user = (os.environ.get("USERNAME") or os.environ.get("USER") or "").lower()
    home = str(Path.home()).lower()
    bad = []
    for f in public_files():
        text = f.read_text(encoding="utf-8", errors="ignore")
        low = text.lower()
        rel = f.relative_to(REPO).as_posix()
        if len(user) >= 3 and user not in GENERIC_USERS and re.search(rf"\b{re.escape(user)}\b", low):
            bad.append(f"{rel}: the local user name")
        if len(home) > 3 and home in low:
            bad.append(f"{rel}: the local home folder")
        bad += [f"{rel}: drive path {m.group(0)!r}" for m in OTHER_DRIVE.finditer(text)]
        bad += [f"{rel}: user folder {m.group(0)!r}" for m in USER_DIR.finditer(text)]
    assert not bad, bad


def test_agents_md_is_the_one_small_home_of_the_contract():
    agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert len(agents.encode()) < 6 * 1024, len(agents.encode())
    assert (REPO / "CLAUDE.md").read_text(encoding="utf-8").strip() == "@AGENTS.md"
    assert not (REPO / "ROADMAP.md").exists()
    # every flag the guide names is one the CLIs accept
    helps = ""
    rel = str(REPO / "tools" / "release.py")
    for cmd in ([str(REPO / "app" / "server.py"), "--help"], [rel, "build", "--help"], [rel, "install", "--help"],
                [rel, "drift", "--help"], [str(REPO / "tools" / "bench.py"), "--help"]):
        helps += subprocess.run([sys.executable, *cmd], capture_output=True, text=True, timeout=30).stdout
    pytest_flags = {"--durations"}
    named = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", agents)) - pytest_flags
    assert named and all(f in helps for f in named), sorted(f for f in named if f not in helps)
    for sub in ("build", "install", "drift"):
        assert f"tools/release.py {sub}" in agents


def test_everything_the_docs_name_ships():
    shipped = set(release.product_files(REPO))
    named = set()
    for doc in ("README.md", "AGENTS.md"):
        text = (REPO / doc).read_text(encoding="utf-8")
        named |= set(re.findall(r"(?<![\w/.-])((?:app|docs|tools)/[\w./-]+\.\w+|START\.bat|requirements\.txt)", text))
    missing = sorted(n for n in named if n not in shipped)
    assert named and not missing, missing


def test_release_build_and_install_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        built = release.build("HEAD", os.path.join(d, "dist"))
        zpath = Path(built["zip"])
        assert zpath.name == f"PBP-Studio-{built['version']}.zip"
        sums = (zpath.parent / "SHA256SUMS.txt").read_text(encoding="utf-8")
        assert sums == f"{release.sha256(zpath)}  {zpath.name}\n"
        with zipfile.ZipFile(zpath) as z:
            names = set(z.namelist())
        prefix = f"PBP-Studio-{built['version']}/"
        assert {prefix + "START.bat", prefix + "app/server.py", prefix + "app/version.py"} <= names
        assert not [n for n in names if n.startswith(tuple(prefix + p for p in ("tests/", "reference/", ".github/")))]

        runtime = Path(d, "Runtime")
        (runtime / ".venv").mkdir(parents=True)
        (runtime / ".venv" / "keep.txt").write_text("venv")
        (runtime / "app").mkdir()
        (runtime / "app" / "stale.py").write_text("old")
        (runtime / "app" / "version.py").write_text('APP_VERSION = "0.0.1"\n')
        report = release.install(zpath, runtime, smoke=False)
        assert report["ok"], report
        assert report["venv_kept"] and (runtime / ".venv" / "keep.txt").read_text() == "venv"
        assert not (runtime / "app" / "stale.py").exists(), "old product files go"
        assert report["version"] == built["version"]
        assert Path(report["backup"]).name.startswith("Runtime-backup-0.0.1-")
        with zipfile.ZipFile(report["backup"]) as z:
            assert "app/stale.py" in z.namelist() and not [n for n in z.namelist() if n.startswith(".venv")]


def test_release_cli_usage_error_is_a_json_envelope():
    r = subprocess.run([sys.executable, str(REPO / "tools" / "release.py"), "bogus"], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 2 and r.stderr == ""
    doc = json.loads(r.stdout)
    assert doc["ok"] is False and doc["error"] and doc["fix"] and doc["next"]
