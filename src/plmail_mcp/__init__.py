"""MCP server exposing a plMail instance — every mailbox it syncs, its calendar and contacts — behind one app password."""

import argparse
import logging
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="plmail-mcp", description=__doc__)
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="run the MCP server (default: stdio)")
    serve.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=9558)
    sub.add_parser("check", help="connect to plMail once and list the accounts the agent will see")
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from . import config
    from .server import apply_tool_switches, main_check, mcp

    try:
        for warning in apply_tool_switches(config.load()):
            print(f"plmail-mcp: warning: {warning}", file=sys.stderr)
    except config.ConfigError as exc:
        sys.exit(f"plmail-mcp: {exc}")

    if args.command == "check":
        from .jmap import JmapError

        try:
            sys.exit(main_check())
        except JmapError as exc:
            sys.exit(f"plmail-mcp: {exc}")
    if args.command in (None, "serve") and getattr(args, "transport", "stdio") == "streamable-http":
        mcp.run("streamable-http", host=args.host, port=args.port)
    else:
        mcp.run("stdio")
