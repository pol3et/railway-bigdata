"""Fixed component loader. Owners supply <component>/cli.py with main(argv)."""

import argparse
import importlib
import re
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Short form uses the same fixed loader; no per-component registry.
    if argv and argv[0] not in ("component", "-h", "--help"):
        argv.insert(0, "component")
    parser = argparse.ArgumentParser(prog="railway-engine")
    commands = parser.add_subparsers(dest="command", required=True)
    component = commands.add_parser("component", help="load railway_engine.<name>.cli:main")
    component.add_argument("name", help="component package, for example jobs or api.stream")
    component.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", args.name):
        parser.error("invalid component name")
    module_name = f"railway_engine.{args.name}.cli"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if not (module_name == exc.name or module_name.startswith(f"{exc.name}.")):
            print(f"component {args.name} has an unavailable dependency", file=sys.stderr)
        else:
            print(f"component {args.name} unavailable; integrate its owner's cli.py", file=sys.stderr)
        return 78
    entry = getattr(module, "main", None)
    if not callable(entry):
        print(f"component {args.name} unavailable: main(argv) required", file=sys.stderr)
        return 78
    return entry(args.args)
