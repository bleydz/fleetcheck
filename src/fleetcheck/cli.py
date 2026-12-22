"""Command line entry point. Exit codes: 0 all passed, 1 a check failed, 2 bad input."""

import argparse
import math
import sys
from pathlib import Path

from fleetcheck import __version__
from fleetcheck.config import parse_checks
from fleetcheck.inventory import InputError, parse_inventory
from fleetcheck.report import FORMATS
from fleetcheck.runner import run


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        inventory = parse_inventory(_read(args.inventory))
        jobs = parse_checks(_read(args.checks), inventory)
    except InputError as exc:
        print(f"fleetcheck: {exc}", file=sys.stderr)
        return 2

    def progress(failing: int, left: float) -> None:
        # stderr, so that stdout stays clean for json and prom
        print(f"{failing} of {len(jobs)} failing, retrying for {left:.0f}s more", file=sys.stderr)

    try:
        results = run(
            jobs,
            timeout=args.timeout,
            workers=args.workers,
            wait=args.wait,
            on_retry=progress,
        )
    except KeyboardInterrupt:
        return 130
    print(FORMATS[args.format](results))
    return 0 if all(result.ok for result in results) else 1


def _read(path: str) -> str:
    try:
        return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fleetcheck",
        description="Probe every host in an Ansible inventory. Exits 0 only if all checks pass.",
        epilog="exit codes: 0 all checks passed, 1 a check failed, 2 bad inventory or checks file",
    )
    add = parser.add_argument
    add("-i", "--inventory", required=True, help="inventory file, or - to read stdin")
    add("-c", "--checks", required=True, help="checks file")
    add("--wait", type=_seconds, default=0.0, metavar="SEC", help="retry failing checks this long")
    add("--timeout", type=_timeout, default=3.0, metavar="SEC", help="per probe (default 3)")
    add("--workers", type=_workers, default=20, metavar="N", help="probes at once (default 20)")
    add("--format", choices=FORMATS, default="table", help="output format (default table)")
    add("--version", action="version", version=f"fleetcheck {__version__}")
    return parser


def _seconds(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def _timeout(text: str) -> float:
    value = _seconds(text)
    if value == 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def _workers(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value
