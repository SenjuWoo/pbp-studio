# PLAN - PBP Studio

Pending and active rows only. Finished work lives in CHANGELOG.md and git.

| Row | State | What | Done when |
|---|---|---|---|
| Release 0.10.0 | active | Push `main`, wait for CI (Python 3.11-3.14, Windows) and CodeQL on the SHA, then follow the release steps in AGENTS.md through the install step | The tag, the zip and SHA256SUMS.txt are on GitHub, the runtime is installed from that zip, `pbp-studio --check --json` exits 0 |
| In-game check | pending (owner) | Load a generated character in Castle Crashers (*Painter Boss Paradise -> Browse Folder*) and note what looks wrong | The README status line says the result was seen in game, with any fixes as new rows |
| Test screenshot | pending | Re-shoot `docs/presentation/screenshot-tests.png` from the current `tests/selftest.py` output (it shows an older run with 12 self-tests) | The image matches the current output and the README caption names no count that can drift |
