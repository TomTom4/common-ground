"""Agent-first CLI: stdout carries only the result plus a `next_step`;
errors go to stderr with a typed code and exit status 1."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from common_ground.config import CONFIG_FILE, ConfigError, init


def _ask(question: str, choices: list[str], default: str | None = None) -> str:
    hint = f" [{'/'.join(choices)}]" if choices else ""
    hint += f" (default: {default})" if default else ""
    print(f"{question}{hint} ", end="", file=sys.stderr, flush=True)
    return input()


def _cmd_init(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    config = init(repo, _ask)
    print(f"config: {repo / CONFIG_FILE}")
    print(f"provider: {config.provider}")
    print(f"region: {config.region}")
    print(f"next_step: run `common-ground open {args.repo}`")
    return 0


def _cmd_open(args: argparse.Namespace) -> int:
    import socket
    import webbrowser

    import uvicorn

    from common_ground.server import create_app

    repo = Path(args.repo)
    init(repo, _ask)  # asks only what's missing

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))  # loopback only, never exposed
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"

    print(f"url: {url}")
    print("next_step: open the url in a browser; press Ctrl-C to stop", flush=True)
    if not args.no_browser:
        webbrowser.open(url)

    server = uvicorn.Server(uvicorn.Config(create_app(repo), log_level="warning"))
    server.run(sockets=[sock])
    return 0


COMMANDS = {"init", "open"}


def normalize_argv(argv: list[str]) -> list[str]:
    """`common-ground` and `common-ground <path>` mean `common-ground open <path>`."""
    if not argv:
        return ["open", "."]
    if argv[0] in COMMANDS or argv[0].startswith("-"):
        return argv
    return ["open", *argv]


def main(argv: list[str] | None = None) -> int:
    argv = normalize_argv(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="common-ground")
    sub = parser.add_subparsers(dest="command", required=True)
    p_init = sub.add_parser("init", help="create or complete common-ground.toml")
    p_init.add_argument("repo", nargs="?", default=".")
    p_init.set_defaults(func=_cmd_init)
    p_open = sub.add_parser("open", help="start the editor for a repo")
    p_open.add_argument("repo", nargs="?", default=".")
    p_open.add_argument("--port", type=int, default=4388)
    p_open.add_argument("--no-browser", action="store_true")
    p_open.set_defaults(func=_cmd_open)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"error: {e.code}\nmessage: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
