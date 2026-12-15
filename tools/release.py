# PBP Studio release builder and runtime installer (stdlib only). One home for what ships.
#   python tools/release.py build [--ref HEAD] [--out dist]      -> dist/PBP-Studio-<v>.zip + SHA256SUMS.txt
#   python tools/release.py install <zip> --to <runtime folder>  -> back up, replace product files, keep .venv
#   python tools/release.py drift --to <runtime folder>          -> product files that differ from this checkout
# Every command prints one JSON document; exit 0 ok, 1 failed check, 2 usage error.
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "PBP-Studio"
# top-level entries of the release zip and of an installed runtime (the runtime adds only its own .venv)
RELEASE_FILES = ["CHANGELOG.md", "LICENSE", "README.md", "START.bat", "app", "docs", "requirements.txt", "tools"]
KEEP_BACKUPS = 2  # the backup this install made plus one older rollback
_SKIP = {"__pycache__"}


def version_of(root):
    text = (Path(root) / "app" / "version.py").read_text(encoding="utf-8")
    return re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text).group(1)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def product_files(root):
    """Relative paths (forward slashes) of the shipped files under root, caches skipped."""
    out = []
    for entry in RELEASE_FILES:
        p = Path(root) / entry
        if p.is_file():
            out.append(entry)
        elif p.is_dir():
            for dirpath, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in _SKIP)
                for f in sorted(files):
                    if not f.endswith((".pyc", ".pyo")):
                        out.append(Path(dirpath, f).relative_to(root).as_posix())
    return out


def build(ref="HEAD", out="dist"):
    out = Path(out) if Path(out).is_absolute() else ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    sha = subprocess.run(["git", "rev-parse", ref], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    show = subprocess.run(["git", "show", f"{sha}:app/version.py"], cwd=ROOT, capture_output=True, text=True, check=True)
    v = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', show.stdout).group(1)
    zpath = out / f"{NAME}-{v}.zip"
    subprocess.run(["git", "archive", "--format=zip", f"--prefix={NAME}-{v}/", "-o", str(zpath), sha, *RELEASE_FILES],
                   cwd=ROOT, check=True)
    digest = sha256(zpath)
    (out / "SHA256SUMS.txt").write_text(f"{digest}  {zpath.name}\n", encoding="utf-8", newline="\n")
    with zipfile.ZipFile(zpath) as z:
        count = sum(1 for n in z.namelist() if not n.endswith("/"))
    return {"ok": True, "version": v, "commit": sha, "zip": str(zpath), "sha256": digest, "files": count,
            "next": f"gh release create v{v} {zpath.name} SHA256SUMS.txt (from {out}) once CI is green on {sha[:7]}"}


def _remove(path, tries=5):
    """Delete a file or folder, retrying briefly while Windows still holds a handle on it."""
    for i in range(tries):
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.3 * (i + 1))


def backup(target):
    """Zip the runtime's product files (never .venv) next to it; keep the newest KEEP_BACKUPS."""
    target = Path(target)
    files = product_files(target)
    if not files:
        return None
    try:
        old = version_of(target)
    except (OSError, AttributeError):
        old = "unknown"
    zpath = target.parent / f"{target.name}-backup-{old}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files:
            z.write(target / rel, rel)
    olds = sorted(target.parent.glob(f"{target.name}-backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in olds[KEEP_BACKUPS:]:
        _remove(stale)
    return str(zpath)


def install(zip_path, target, smoke=True):
    zip_path, target = Path(zip_path).resolve(), Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    made = backup(target)
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        tops = [p for p in Path(tmp).iterdir()]
        src = tops[0] if len(tops) == 1 and tops[0].is_dir() else Path(tmp)
        for entry in RELEASE_FILES:
            _remove(target / entry)
            s = src / entry
            if s.is_dir():
                shutil.copytree(s, target / entry)
            elif s.is_file():
                shutil.copy2(s, target / entry)
        want = {rel: sha256(src / rel) for rel in product_files(src)}
    have = {rel: sha256(target / rel) for rel in product_files(target)}
    mismatched = sorted(rel for rel in want if have.get(rel) != want[rel])
    extra = sorted(set(have) - set(want))
    report = {"ok": not mismatched and not extra, "target": str(target), "version": version_of(target),
              "files": len(want), "mismatched": mismatched, "extra": extra, "backup": made,
              "venv_kept": (target / ".venv").is_dir()}
    if smoke:
        report["smoke"] = smoke_test(target)
        report["ok"] = report["ok"] and report["smoke"].get("ok", True)
    report["next"] = "pbp-studio --check --json" if report["ok"] else "rerun install; the backup zip restores the old runtime"
    return report


def smoke_test(target):
    """--version through the runtime's own launcher, then the health check (no server, no browser)."""
    if sys.platform != "win32" or not (target / ".venv" / "Scripts" / "python.exe").exists():
        return {"skipped": "no runtime .venv yet: START.bat builds it on first run"}
    out = {}
    for flag in ("--version", "--check --json"):
        r = subprocess.run(f'cmd /d /c ""{target / "START.bat"}" {flag}"', cwd=target, capture_output=True,
                           text=True, timeout=120, shell=False)
        out[flag] = {"rc": r.returncode, "stdout": r.stdout.strip()[-400:], "stderr": r.stderr.strip()[-400:]}
    version_ok = out["--version"]["rc"] == 0 and out["--version"]["stdout"] == f"{NAME} {version_of(target)}"
    return {"ok": version_ok and out["--check --json"]["rc"] == 0, **out}


def drift(target):
    target = Path(target)
    mine = {rel: sha256(ROOT / rel) for rel in product_files(ROOT)}
    theirs = {rel: sha256(target / rel) for rel in product_files(target)}
    changed = sorted(r for r in mine if r in theirs and theirs[r] != mine[r])
    missing = sorted(set(mine) - set(theirs))
    extra = sorted(set(theirs) - set(mine))
    return {"ok": not (changed or missing or extra), "target": str(target), "changed": changed,
            "missing": missing, "extra": extra,
            "next": "python tools/release.py install <zip> --to <runtime folder>" if changed or missing or extra
            else "pbp-studio --check --json"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"ok": False, "error": message, "fix": "see python tools/release.py --help",
                          "next": "python tools/release.py build"}))
        sys.exit(2)


def main(argv=None):
    p = _Parser(prog="tools/release.py", description="Build the PBP Studio release zip and install it as a runtime.")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="git archive <ref> into dist/PBP-Studio-<v>.zip + SHA256SUMS.txt")
    b.add_argument("--ref", default="HEAD")
    b.add_argument("--out", default="dist")
    i = sub.add_parser("install", help="back up the runtime, replace its product files (keeps .venv), verify")
    i.add_argument("zip")
    i.add_argument("--to", required=True, help="the runtime folder")
    i.add_argument("--no-smoke", action="store_true", help="skip START.bat --version / --check afterwards")
    d = sub.add_parser("drift", help="compare a runtime's product files with this checkout by sha256")
    d.add_argument("--to", required=True, help="the runtime folder")
    a = p.parse_args(argv)
    if a.cmd == "build":
        r = build(a.ref, a.out)
    elif a.cmd == "install":
        r = install(a.zip, a.to, smoke=not a.no_smoke)
    else:
        r = drift(a.to)
    print(json.dumps(r, indent=2 if sys.stdout.isatty() else None))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
