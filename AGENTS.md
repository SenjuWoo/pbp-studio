# PBP Studio - agent guide

A local web app: `app/server.py` (stdlib HTTP on 127.0.0.1) drives the user's local SwarmUI to paint a
Castle Crashers *Painter Boss Paradise* character (`painting.png` + `pbp.xml`). Windows, Python 3.11+;
`START.bat` builds `.venv` (Pillow, numpy, scipy) on first run. No account, no upload.

## Commands

| Need | Command |
|---|---|
| Start the app (browser UI) | `pbp-studio` or `START.bat`; `--no-browser` skips the tab; port `PBP_PORT` (default 8777) |
| Health check (doctor) | `pbp-studio --check --json` (add `--full` for every setting) |
| Version / usage, then exit | `pbp-studio --version` / `--help` (no setup, no server, no browser) |
| Make one character without the browser | `pbp-studio --make "<design>" --name "<name>" --magic Fire --json` (`--master <image>` instead of a generated design, `--seed`, `--out`, `--backend`); needs SwarmUI and the models, about 5 minutes on Klein |
| Verify (offline, about half a minute) | `.venv\Scripts\python.exe -m pytest` (fake SwarmUI, synthetic template; no GPU, game or network model) |
| Plain-text self-test | `.venv\Scripts\python.exe tests/selftest.py` |
| Open work | `PLAN.md` (there is no plan command) |

`--make` is the browser's own job. The design text is the only brief the model gets: say head, outfit,
colours and weapon. The result names `painting`, `xml`, `pieces_sheet`, `master`, the `seed`, and `rejects`:
pieces that failed their checks three times and were kept, each with the reason. Look at `pieces_sheet`
next to `master` before calling it done. When the design is right and a piece is not, run again with
`--master <master>` and another `--seed`. A wrong magic, backend or master path is refused before rendering.

`--check` never starts the server, SwarmUI or a download. It prints one JSON document under 8 KB (compact
when piped): `ok` (the app itself), `ready` (this PC can generate now), `problems` and `warnings` (each a
`what` with a `fix`), `next`. A stopped SwarmUI, a missing model or no game install is a warning, not a
failure.

Exit codes: 0 ok; 1 `--check` found a problem with the app itself, or `--make` failed; 2 usage error, or the port is taken by
another program. A second start while the app runs prints "already running" and exits 0. A usage error
under `--json` is one envelope on stdout (`ok:false`, `error`, `fix`, `next`), stderr empty, exit 2.

## Rules

- Never commit `reference/` (third-party Workshop art and a local decoder). `STATE.md` is local and
  git-excluded; this file is the tracked contract.
- The Host/Origin lock and the folder-only *Open* in `app/server.py` are security fixes: never relax them
  to make a test pass.
- The 15 beefy-form limb boxes keep the template's own art by design.
- The version lives only in `app/version.py`. CHANGELOG entries start `## <version> - <title>`.
- Public text names only SenjuWoo: no machine paths or user names (`tests/test_repo.py` guards it).
- Line endings follow git (`core.autocrlf`); `START.bat` must stay CRLF.
- Learning loop: before working, read `lesson-inbox/` and take each lesson on its merits (reproduce and fix a
  defect with a test where it needs one, apply anything else that holds, or reject it with a reason), then close
  it with the bundle's `lesson.py done <file>` naming where it went or why it was rejected. Anything learned about
  another owner's tool, forge or skill that the next agent should not have to rediscover goes to that owner with
  `lesson.py drop <owner>`; a defect is one such finding, not the limit.

## Release (the one path)

1. Bump `app/version.py`, add the CHANGELOG entry, run the verify command, commit and push `main`. Wait for
   CI (Windows, Python 3.11, 3.12, 3.14) and CodeQL to pass on that exact SHA; open alerts must be 0.
2. `python tools/release.py build` writes `dist/PBP-Studio-<v>.zip` (git archive of the shipped files) and
   `dist/SHA256SUMS.txt`.
3. Tag `v<v>` on that SHA, push the tag, then `gh release create v<v>` with both files. Re-download the zip
   and compare its sha256. Never move a tag or replace a published asset: a mistake is a new patch.
4. Install on this PC: `python tools/release.py install dist/PBP-Studio-<v>.zip --to <runtime folder>`
   (backs up the runtime, keeps its `.venv`, checks every file by sha256, runs `START.bat --version` and
   `--check`). Later, `python tools/release.py drift --to <runtime folder>` shows files that differ from
   the checkout. The runtime folder on the owner's PC is named in the local `STATE.md`.
