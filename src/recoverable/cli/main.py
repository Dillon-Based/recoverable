"""Command-line entry point."""
import argparse

from recoverable.adapters.probes.http import run_probe


def main() -> None:
    parser = argparse.ArgumentParser(prog="recoverable")
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("probe", help="probe a URL once per second")
    probe.add_argument("target", help="HTTP or HTTPS URL to probe")
    args = parser.parse_args()
    if args.command == "probe":
        try:
            run_probe(args.target, report=lambda line: print(line, flush=True))
        except KeyboardInterrupt:
            pass
