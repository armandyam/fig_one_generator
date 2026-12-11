#!/usr/bin/env python3
"""Figure One Generator.

  python3 fig1.py                       open the web UI in your browser
  python3 fig1.py run abstract.txt      run the whole pipeline from the terminal
  python3 fig1.py rerun RUN_ID --from tikz|refine|image|ascii
  python3 fig1.py build RUN_ID          recompile figure_body.tex after editing it by hand
  python3 fig1.py cost RUN_ID           print the cost breakdown
"""
import argparse
import json
import sys

from fig1 import pipeline as PL
from fig1.config import RUNS


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=7879)
    s.add_argument("--no-open", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("file", help="text file with the abstract / context ('-' = stdin)")
    r.add_argument("--options", default="{}", help="JSON options, e.g. '{\"palette\":\"blue-orange\"}'")
    rr = sub.add_parser("rerun")
    rr.add_argument("run_id")
    rr.add_argument("--from", dest="start", default="tikz", choices=PL.STAGES)
    b = sub.add_parser("build")
    b.add_argument("run_id")
    c = sub.add_parser("cost")
    c.add_argument("run_id")
    a = ap.parse_args()

    if a.cmd in (None, "serve"):
        from fig1.server import serve
        return serve(getattr(a, "port", 7879), not getattr(a, "no_open", False))
    if a.cmd == "run":
        text = sys.stdin.read() if a.file == "-" else open(a.file).read()
        run = PL.new_run(text, json.loads(a.options))
        run.run("ascii")
        print(run.d)
    elif a.cmd == "rerun":
        PL.Run(RUNS / a.run_id).run(a.start)
    elif a.cmd == "build":
        sys.exit(0 if PL.Run(RUNS / a.run_id).build() else 1)
    if a.cmd in ("run", "rerun", "cost"):
        run = PL.Run(RUNS / (a.run_id if a.cmd != "run" else run.id))
        c = run.costs()
        for k, v in c["by_stage"].items():
            print(f"  {k:8s} ${v:.4f}")
        print(f"  total    ${c['total']:.4f}")


if __name__ == "__main__":
    main()
