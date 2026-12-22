# One full character through the engine, for benchmarking a backend. The product command is
# `pbp-studio --make "<design>"`; this runs the same job into the app-data bench folder.
#   python tools/bench.py klein|qwen|anima [--design "text"] [--master master.png] [--seed N] [--out DIR]
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("backend", choices=["klein", "qwen", "anima"])
    ap.add_argument("--design", default="a heroic cartoon knight")
    ap.add_argument("--master", default="")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--name", default="Bench")
    a = ap.parse_args()
    import engine
    import server

    argv = ["--make", a.design, "--backend", a.backend, "--seed", str(a.seed), "--name", a.name,
            "--out", a.out or str(engine.APP_DATA / "bench" / a.backend)]
    sys.exit(server.run_make(server.parse_args(argv + (["--master", a.master] if a.master else []))))
