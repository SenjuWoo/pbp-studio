# Quality assessment - PBP Studio

How good the current version really is, scored 1-5 from things run or seen. Re-assess at every release.

Version: 0.11.0
Commit: 7420e3672df2
Date: 2026-12-18
Assessor: owner session, from this pass's runs (offline test suite, `--check`, a live server on a spare
port with SwarmUI stopped, `tools/release.py build` and `install`), not from reading the code; re-stamped
2026-12-18 on 7420e367, which changes AGENTS.md only (learning loop): CI 3.11-3.14 and CodeQL green on it, scores carry over
Verdict: usable-with-gaps
Bar: a local web front end for a Stable Diffusion backend (SwarmUI's own UI); fleet agent contract (FLEET.md)

| Dimension | Score | Evidence |
|---|---|---|
| Offline correctness | 4 | cmd: `.venv\Scripts\python.exe -m pytest` passes: pipeline against a fake SwarmUI on a synthetic template, export, settings migration, server guard, repo contract. No GPU run in this pass. |
| Generation quality | 3 | file: last measured on four test characters and 37 Workshop atlases (README, docs/TUNING.md). Not re-run in this pass (needs SwarmUI and the GPU models). Not checked in game. |
| Local API security | 4 | run: guard suite on a live server: foreign Host and cross-site Origin refused, traversal blocked, folder-only open, install confined to `data/pbplocal`. |
| Responsiveness | 4 | run: `/api/status` with SwarmUI stopped answers in about 1.1 s on a live server (was 10-20 s); the guard suite asserts under 8 s. |
| Agent surface | 4 | cmd: the test suite covers `--check [--json] [--full]` bounded under 8 KB (tested), JSON usage-error envelope (tested), `--help`/`--version` start nothing (tested), AGENTS.md claims checked by a test. No installed skill exists, so there is no skill drift to report. |
| Release and install | 4 | run: CI (Windows, Python 3.11-3.14) and CodeQL green on the release commit, open alerts 0/0/0. `tools/release.py build` on that commit reproduced the published zip byte for byte (sha256 matches the GitHub asset digest and `SHA256SUMS.txt`); `install` from the downloaded zip: 26 files match by sha256, `.venv` kept, `--version` and `--check --json` exit 0 (SwarmUI stopped is a warning); `drift` reports no difference. |
| Docs | 3 | file: README commands match the CLI; `screenshot-tests.png` shows an older run (PLAN row). |

## Weakest points

- No generated character has been seen in game yet (beta).
- `screenshot-tests.png` in the docs shows an older run (PLAN row).

## Not checked

- Generated characters were not seen in game (the verdict says so).
- No GPU generation ran in this assessment; the pipeline was exercised against a fake backend.
