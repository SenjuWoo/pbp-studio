# Quality assessment - PBP Studio

How good the current version really is, scored 1-5 from things run or seen. Re-assess at every release.

Version: 0.10.0
Commit: the commit that sets `APP_VERSION = "0.10.0"` (tag `v0.10.0` once released)
Date: 2026-12-15
Assessor: owner session, from this pass's runs (offline test suite, `--check`, a live server on a spare
port with SwarmUI stopped, `tools/release.py build` and `install`), not from reading the code
Verdict: usable-with-gaps (beta: not yet seen in game)
Bar: a local web front end for a Stable Diffusion backend (SwarmUI's own UI); fleet agent contract (FLEET.md)

| Dimension | Score | Evidence |
|---|---|---|
| Offline correctness | 4 | `.venv\Scripts\python.exe -m pytest` passes: pipeline against a fake SwarmUI on a synthetic template, export, settings migration, server guard, repo contract. No GPU run in this pass. |
| Generation quality | 3 | Last measured on four test characters and 37 Workshop atlases (README, docs/TUNING.md). Not re-run in this pass (needs SwarmUI and the GPU models). Not checked in game. |
| Local API security | 4 | Guard suite on a live server: foreign Host and cross-site Origin refused, traversal blocked, folder-only open, install confined to `data/pbplocal`. |
| Responsiveness | 4 | `/api/status` with SwarmUI stopped answers in about 1.1 s on a live server (was 10-20 s); the guard suite asserts under 8 s. |
| Agent surface | 4 | `--check [--json] [--full]` bounded under 8 KB (tested), JSON usage-error envelope (tested), `--help`/`--version` start nothing (tested), AGENTS.md claims checked by a test. No installed skill exists, so there is no skill drift to report. |
| Release and install | 4 | `tools/release.py build` and `install` run on this tree (roundtrip tested); the GitHub release itself happens in the release stage. |
| Docs | 4 | README commands match the CLI; `screenshot-tests.png` shows an older run (PLAN row). |
