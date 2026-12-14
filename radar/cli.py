"""python -m radar run | site | serve"""
from __future__ import annotations

import argparse
import json


def main() -> None:
    ap = argparse.ArgumentParser(prog="radar", description="Founder sourcing pipeline.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="collect, resolve, score, verify, publish")
    r.add_argument("--no-agent", action="store_true", help="skip the model pass (scores and links only)")
    sub.add_parser("site", help="re-render index.html from the last data.json")
    sub.add_parser("serve", help="serve the board, data.json and the MCP endpoint")
    args = ap.parse_args()
    if args.cmd == "run":
        from radar.pipeline import run
        run(skip_agent=args.no_agent)
    elif args.cmd == "site":
        from radar import site
        from radar.config import OUT_DIR
        site.write(json.loads((OUT_DIR / "data.json").read_text()))
        print("rebuilt", OUT_DIR / "index.html")
    elif args.cmd == "serve":
        from radar.server import main as serve
        serve()
