import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

from .errors import LoomexError
from .loader import Project
from .models import ChatModel
from .runtime import LocalContext, Runtime
from .testing import ReplayModel


def read(path, default):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else default


def emit(value, stream):
    print(json.dumps(value, ensure_ascii=True), file=stream)


async def execute(args):
    project = Project(args.project)
    model = ReplayModel(read(args.replay, [])) if args.replay else ChatModel()
    config = read(args.host, {})

    async def confirm(payload):
        print(json.dumps(payload, ensure_ascii=True), file=sys.stderr)
        print("Approve? [y/N]", file=sys.stderr, flush=True)
        return (await asyncio.to_thread(sys.stdin.readline)).strip().lower() in {"y", "yes"}

    runtime = Runtime(project, model, grants=config.get("grants"), context=LocalContext(config.get("users")),
                      approval=confirm if args.interactive else None,
                      trace=(lambda event: emit(event, sys.stderr)) if args.trace else None,
                      max_host_calls=config.get("max_host_calls", 100),
                      max_call_depth=config.get("max_call_depth", 12))
    inputs = read(args.input_file, {}) if args.input is None else json.loads(args.input)
    result = await runtime.run(args.agent, inputs, principal=args.principal, scope=args.scope, session=args.session)
    if args.replay:
        model.assert_complete()
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="loomex")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    run = commands.add_parser("run")
    for command in (check, run):
        command.add_argument("--project", default=".")
    run.add_argument("agent")
    group = run.add_mutually_exclusive_group()
    group.add_argument("--input")
    group.add_argument("--input-file")
    run.add_argument("--host", help="Trusted host policy and local context JSON")
    run.add_argument("--principal", default="local")
    run.add_argument("--scope")
    run.add_argument("--session")
    run.add_argument("--replay")
    run.add_argument("--trace", action="store_true")
    run.add_argument("--interactive", action="store_true")
    run.add_argument("--timeout", type=int, metavar="SECONDS")
    run.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            emit({"agents": sorted(Project(args.project).agents)}, sys.stdout)
            return 0
        if args.command == "run" and args.timeout is not None and not args.worker:
            if args.timeout < 1:
                raise ValueError("Timeout must be positive")
            command = [sys.executable, "-m", "loomex", *argv, "--worker"]
            try:
                return subprocess.run(command, timeout=args.timeout).returncode
            except subprocess.TimeoutExpired as exc:
                raise LoomexError("timeout", "Flow worker exceeded wall-clock deadline") from exc
        emit(asyncio.run(execute(args)), sys.stdout)
        return 0
    except LoomexError as exc:
        emit({"error": exc.code, "message": str(exc)}, sys.stderr)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        emit({"error": "invalid_input", "message": str(exc)}, sys.stderr)
    return 1
