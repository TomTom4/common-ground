"""Agent-first CLI: stdout carries only the result plus a `next_step`;
errors go to stderr with a typed code and exit status 1."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from common_ground import state
from common_ground.config import CONFIG_FILE, ConfigError, init


class CliError(Exception):
    def __init__(self, code: str, message: str, next_step: str) -> None:
        super().__init__(message)
        self.code = code
        self.next_step = next_step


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
    running = state.find(repo)
    if running:  # one editor per repo: reuse it
        print(f"url: {running.url}")
        print("status: already_running")
        print("next_step: open the url in a browser", flush=True)
        if not args.no_browser:
            webbrowser.open(running.url)
        return 0
    init(repo, _ask)  # asks only what's missing

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", args.port))  # loopback only, never exposed
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"

    print(f"url: {url}")
    print("next_step: open the url in a browser; press Ctrl-C to stop", flush=True)
    if not args.no_browser:
        webbrowser.open(url)

    # an agent long-polling must not hold Ctrl-C: give open requests 1 s, then close them
    server = uvicorn.Server(uvicorn.Config(create_app(repo), log_level="warning", timeout_graceful_shutdown=1))
    state.save(repo, url)
    try:
        server.run(sockets=[sock])
    finally:
        state.forget(repo)
    return 0


def _server(repo: Path) -> str:
    running = state.find(repo)
    if running is None:
        raise CliError("NO_SERVER", f"no editor is running for {repo.resolve()}",
                       f"run `common-ground open {repo}` first")
    return running.url


def _http(method: str, url: str, body: dict | None = None, timeout: float = 10) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        if e.code >= 500:  # e.g. the editor closing an open request while it shuts down
            raise CliError("NO_SERVER", "the editor stopped answering", "run `common-ground open` again") from None
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except OSError:
        raise CliError("NO_SERVER", "the editor stopped answering", "run `common-ground open` again") from None


def _block(key: str, text: str) -> str:
    """`key: first line` then continuation lines indented, so multi-line text stays parseable."""
    first, *rest = text.splitlines() or [""]
    return "\n".join([f"{key}: {first}", *(f"  {line}" for line in rest)])


def _cmd_poll(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    url = _server(repo)
    deadline = None if args.timeout is None else time.monotonic() + args.timeout
    while True:
        chunk = 25.0 if deadline is None else max(0.0, min(25.0, deadline - time.monotonic()))
        status, req = _http("GET", f"{url}/api/requests/next?timeout={chunk}", timeout=chunk + 10)
        if status not in (200, 204):
            raise CliError(req.get("error", "POLL_FAILED"), req.get("message", f"HTTP {status}"),
                           f"run `common-ground poll {repo}` again")
        if status == 200:
            print(f"request: {req['id']}")
            print(f"repo: {repo.resolve()}")
            if req.get("node_id"):
                print(f"about: {req['node_id']}")
            for where in req.get("where", []):
                print(f"where: {where}")
            print(_block("text", req["text"]))
            print(f"next_step: make the change in the repo's code, then run "
                  f"`common-ground reply {req['id']} \"<what you did>\" --repo {repo}`, then poll again", flush=True)
            return 0
        if deadline is not None and time.monotonic() >= deadline:
            print("status: no_request")
            print(f"next_step: run `common-ground poll {repo}` again to keep listening", flush=True)
            return 0


def _cmd_reply(args: argparse.Namespace) -> int:
    repo = Path(args.repo)
    url = _server(repo)
    status, body = _http("POST", f"{url}/api/requests/{args.request}/reply", {"text": args.message})
    if status != 200:
        raise CliError(body.get("error", "REPLY_FAILED"), body.get("message", f"HTTP {status}"),
                       f"run `common-ground poll {repo}` to get a request id")
    print("status: replied")
    print(f"next_step: run `common-ground poll {repo}` to wait for the next request", flush=True)
    return 0


COMMANDS = {"init", "open", "poll", "reply"}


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
    p_poll = sub.add_parser("poll", help="wait for a request from the editor (for agents)")
    p_poll.add_argument("repo", nargs="?", default=".")
    p_poll.add_argument("--timeout", type=float, default=None, help="seconds; default: wait until a request comes")
    p_poll.set_defaults(func=_cmd_poll)
    p_reply = sub.add_parser("reply", help="answer a request in the editor (for agents)")
    p_reply.add_argument("request", help="request id printed by poll, e.g. r1")
    p_reply.add_argument("message")
    p_reply.add_argument("--repo", default=".")
    p_reply.set_defaults(func=_cmd_reply)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"error: {e.code}\nmessage: {e}", file=sys.stderr)
        return 1
    except CliError as e:
        print(f"error: {e.code}\nmessage: {e}\nnext_step: {e.next_step}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
