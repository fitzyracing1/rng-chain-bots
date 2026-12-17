"""Command line: python -m rng_chain demo"""
from __future__ import annotations

import argparse
import sys

from .demo import run_demo


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="rng_chain", description="Sandbox blockchain mined by random number generators.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("demo", help="run the scripted demo with PASS/FAIL checks")
    args = p.parse_args(argv)
    if args.cmd == "demo":
        return run_demo()
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
