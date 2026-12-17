"""Command line: python -m rng_chain_bots demo | report"""
from __future__ import annotations

import argparse
import json
import sys

from .demo import headline_config, print_report, run_demo
from .market import Market
from .stats import summarize


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="rng_chain_bots",
                                description="Sandbox bot economy on rng-chain's SIM play-money coin.")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("demo", help="run the scripted demo with PASS/FAIL checks")
    d.add_argument("--json", help="also write the JSON summary to this path")
    r = sub.add_parser("report", help="run a market and print its stats")
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--rounds", type=int, default=60)
    r.add_argument("--bots", type=int, default=10)
    r.add_argument("--fakes", type=int, default=0, help="fake sellers an attacker tries to list")
    r.add_argument("--no-defense", action="store_true", help="turn off the stake + mined-work registration rule")
    r.add_argument("--json", help="write the JSON summary to this path ('-' for stdout)")
    args = p.parse_args(argv)
    if args.cmd == "demo":
        return run_demo(args.json)
    if args.cmd == "report":
        if args.rounds < 1 or args.bots < 2 or args.fakes < 0:
            p.error("need --rounds >= 1, --bots >= 2 and --fakes >= 0")
        cfg = headline_config(seed=args.seed, rounds=args.rounds, n_bots=args.bots,
                              attacker_fakes=args.fakes, sybil_defense=not args.no_defense)
        s = summarize(Market(cfg).run())
        if args.json == "-":
            print(json.dumps(s, indent=2))
        else:
            print_report(s)
            if args.json:
                with open(args.json, "w") as fh:
                    json.dump(s, fh, indent=2)
                print(f"\nJSON summary written to {args.json}")
        return 0 if s["chain"]["valid"] else 1
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
