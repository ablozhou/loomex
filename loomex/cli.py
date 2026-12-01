import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys

from .errors import LoomexError
from .loader import Project, describe_vars, read_config
from .runtime import Runtime
from .schemas import SECURITY_SCHEMA, SYSTEM_SCHEMA, validate_config
from .testing import ReplayModel


def read(path, default):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else default


def emit(value, stream):
    print(json.dumps(value, ensure_ascii=True), file=stream)


def resolve_system(args, project):
    if args.system:
        return Path(args.system)
    if "system" in project.defaults:
        return (project.root / project.defaults["system"]).resolve()
    return None


def parse_loop_line(line, agent):
    text = line.strip()
    if text.startswith("{"):
        return json.loads(text)
    schema = agent.contracts.get("input") or {}
    req = schema.get("required") or []
    props = list((schema.get("properties") or {}).keys())
    field = req[0] if req else (props[0] if props else "text")
    if text.startswith("@"):
        raw = Path(text[1:].strip()).read_text(encoding="utf-8")
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        return {field: raw}
    return {field: text}


async def execute(args):
    target = args.agent
    project_path = args.project
    if project_path is None and target and Path(target).is_dir():
        project_path, target = target, None
    project = Project(project_path or ".")
    agent_id = target or project.defaults.get("agent")
    if not agent_id:
        raise LoomexError("invalid_input", "Agent ID is required (pass agent or set defaults.agent in loomex.toml)")
    model = ReplayModel(read(args.replay, [])) if args.replay else None

    async def confirm(payload):
        print(json.dumps(payload, ensure_ascii=True), file=sys.stderr)
        print("Approve? [y/N]", file=sys.stderr, flush=True)
        return (await asyncio.to_thread(sys.stdin.readline)).strip().lower() in {"y", "yes"}

    runtime = Runtime.from_config(
        project, resolve_system(args, project), model=model,
        approval=confirm if args.interactive else None,
        trace=(lambda event: emit(event, sys.stderr)) if args.trace else None,
    )
    try:
        if args.loop:
            if agent_id not in project.agents:
                raise LoomexError("unknown_agent", str(agent_id))
            agent = project.agents[agent_id]
            while True:
                line = await asyncio.to_thread(sys.stdin.readline)
                if not line:
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped.lower() in {"quit", "exit"}:
                    break
                inputs = parse_loop_line(stripped, agent)
                result = await runtime.run(agent_id, inputs, principal=args.principal, scope=args.scope, session=args.session)
                emit(result, sys.stdout)
                sys.stdout.flush()
            return None
        if args.input is not None:
            inputs = json.loads(args.input)
        elif args.input_file is not None:
            inputs = read(args.input_file, {})
        elif "input_file" in project.defaults:
            inputs = read(project.root / project.defaults["input_file"], {})
        else:
            inputs = {}
        result = await runtime.run(agent_id, inputs, principal=args.principal, scope=args.scope, session=args.session)
        if isinstance(runtime.model, ReplayModel):
            runtime.model.assert_complete()
        return result
    finally:
        await runtime.aclose()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="loomex")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("target", nargs="?")
    check.add_argument("-d", "--details", action="store_true")
    vars_cmd = commands.add_parser("vars")
    vars_cmd.add_argument("agent", nargs="?")
    run = commands.add_parser("run")
    check.add_argument("-p", "--project")
    vars_cmd.add_argument("-p", "--project", default=".")
    run.add_argument("-p", "--project")
    for command in (check, run):
        command.add_argument("-s", "--system", help="System runtime configuration file")
    run.add_argument("agent", nargs="?")
    group = run.add_mutually_exclusive_group()
    group.add_argument("-i", "--input")
    group.add_argument("-f", "--input-file")
    run.add_argument("--principal", default="local")
    run.add_argument("--scope")
    run.add_argument("--session")
    run.add_argument("--replay")
    run.add_argument("-t", "--trace", action="store_true")
    run.add_argument("--loop", action="store_true", help="Continuously read inputs from stdin")
    run.add_argument("--interactive", action="store_true")
    run.add_argument("--timeout", type=int, metavar="SECONDS")
    run.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            project = Project(args.project or args.target or ".")
            sys_path = resolve_system(args, project)
            if sys_path is not None:
                sys_cfg = validate_config(read_config(sys_path), SYSTEM_SCHEMA, "invalid_input")
                if "security_file" in sys_cfg:
                    sec_path = Path(sys_cfg["security_file"])
                    if not sec_path.is_absolute():
                        rel = sys_path.resolve().parent / sec_path
                        if rel.exists():
                            sec_path = rel
                    validate_config(read_config(sec_path), SECURITY_SCHEMA, "invalid_input")
            payload = {"agents": sorted(project.agents)}
            if project.warnings:
                payload["warnings"] = project.warnings
            if args.details:
                payload["vars"] = describe_vars(project)
            emit(payload, sys.stdout)
            return 0
        if args.command == "vars":
            emit(describe_vars(Project(args.project), args.agent), sys.stdout)
            return 0
        if args.command == "run" and args.timeout is not None and not args.worker:
            if args.timeout < 1:
                raise ValueError("Timeout must be positive")
            command = [sys.executable, "-m", "loomex", *argv, "--worker"]
            try:
                return subprocess.run(command, timeout=args.timeout).returncode
            except subprocess.TimeoutExpired as exc:
                raise LoomexError("timeout", "Flow worker exceeded wall-clock deadline") from exc
        out = asyncio.run(execute(args))
        if not args.loop:
            emit(out, sys.stdout)
        return 0
    except LoomexError as exc:
        emit({"error": exc.code, "message": str(exc)}, sys.stderr)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        emit({"error": "invalid_input", "message": str(exc)}, sys.stderr)
    return 1
