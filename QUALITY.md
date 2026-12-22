# Quality assessment - PBP Studio

How good the current version really is, scored 1-5 from things run or seen. Re-assess at every release.

Version: 0.11.0
Commit: de19ad6a54f4
Date: 2026-12-22
Assessor: owner session, from this pass's runs (offline suite, `--make` against a SwarmUI stand-in on a real
socket, `--check`, wrong calls through START.bat), not from reading the code. Not released yet.
Verdict: usable-with-gaps
Bar: a local web front end for a Stable Diffusion backend (SwarmUI's own UI); fleet agent contract (FLEET.md)

| Dimension | Score | Evidence |
|---|---|---|
| Offline correctness | 4 | cmd: `.venv\Scripts\python.exe -m pytest` 47 passed in 31 s: one full `--make` run over HTTP paints every box, export, settings migration, server guard, cancel, repo contract. Each new guard was seen to fail with its code broken. No GPU run in this pass. |
| Generation quality | 3 | file: last measured on four test characters and 37 Workshop atlases (README, docs/TUNING.md). Not re-run in this pass (needs SwarmUI and the GPU models). Not checked in game. |
| Local API security | 4 | run: guard suite on a live server: foreign Host and cross-site Origin refused, traversal blocked, folder-only open, install confined to `data/pbplocal`. |
| Responsiveness | 4 | run: `/api/status` with SwarmUI stopped answers in about 1.1 s on a live server (was 10-20 s); the guard suite asserts under 8 s. |
| Agent surface | 4 | run: `--make --json` returns the files, the seed and the pieces that failed their checks; wrong magic, backend or master exits 2 before rendering; `--check` stays under 8 KB. |
| Release and install | 3 | cmd: build and install round trip tested offline. 0.11.0 is committed locally; CI, release and runtime install have not run for it. |
| Docs | 3 | file: README commands match the CLI; `screenshot-tests.png` shows an older run (PLAN row). |

## Weakest points

- No generated character has been seen in game yet (beta).
- `screenshot-tests.png` in the docs shows an older run (PLAN row).

## Not checked

- Generated characters were not seen in game (the verdict says so).
- `--make` has not run against the real SwarmUI and GPU (PLAN row).
