"""Read manifests, bind prompt steps, and check trusted Python flows without executing them."""

import ast
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass
from glob import escape
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, SchemaError

from .errors import LoomexError


def invalid(message):
    raise LoomexError("invalid_project", message)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            invalid(f"Invalid or duplicate key: {key!r}")
        result[key] = value
    return result


class UniqueLoader(yaml.SafeLoader):
    pass


def yaml_mapping(loader, node):
    return unique_pairs(loader.construct_pairs(node, deep=True))


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, yaml_mapping)


def read_config(path):
    data = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        value = tomllib.loads(data)
    elif path.suffix == ".json":
        value = json.loads(data, object_pairs_hook=unique_pairs)
    else:
        value = yaml.load(data, Loader=UniqueLoader)
    if not isinstance(value, dict):
        invalid("Expected a mapping")
    json.dumps(value, allow_nan=False)
    return value


def fields(data, allowed):
    if not isinstance(data, dict):
        invalid("Expected a mapping")
    extra = set(data) - set(allowed.split())
    if extra:
        invalid(f"Unknown or unsupported fields: {sorted(extra)}")


def names(value):
    if not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value):
        invalid("Expected a list of nonempty strings")
    if len(set(value)) != len(value):
        invalid("Duplicate names")
    return tuple(value)


def read_steps(path):
    header = []
    blocks = {}
    current = header
    fence = None
    for line in path.read_text(encoding="utf-8").splitlines():
        marker = re.match(r"^ {0,3}(\x60{3,}|~{3,})(.*)$", line)
        if marker:
            token, tail = marker.groups()
            if fence is None:
                fence = token
            elif token.startswith(fence) and not tail.strip():
                fence = None
        if not fence and line.startswith("## "):
            step = line[3:].strip()
            if not step or step in blocks:
                invalid(f"{path}: empty or duplicate heading {step!r}")
            current = blocks[step] = []
        else:
            current.append(line)
    preamble = "\n".join(header)
    if re.search(r'(?m)^\s*# bind\s*$|"\$bind"\s*:\s*true', preamble):
        invalid(f"{path}: move legacy bindings to meta")
    return {key: (preamble + "\n" + "\n".join(lines)).strip() for key, lines in blocks.items()}


@dataclass(frozen=True)
class Agent:
    id: str
    description: str
    version: str
    steps: dict
    entry: str | None
    flow: Path | None
    code: object
    params: dict
    children: tuple
    tools: tuple
    required: tuple
    optional: tuple
    contracts: dict
    revision: str


SYSTEM = {"AGENT_ID", "AGENT_VERSION", "SESSION_ID", "TRACE_ID", "STEP_NAME", "TIMESTAMP", "RETRY_COUNT"}
TOKEN = re.compile(r"\$(\$|[A-Za-z_][A-Za-z_0-9]*)")


def lint_flow(flow, source, steps, children, tools):
    tree = ast.parse(source, filename=str(flow))
    entries = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "run"]
    if len(entries) != 1:
        invalid(f"{flow}: expected async def run(inputs)")
    args = entries[0].args
    if len(args.posonlyargs + args.args) != 1 or args.kwonlyargs or args.vararg or args.kwarg:
        invalid(f"{flow}: run must take one input object")
    targets = {"ask": steps, "call": children, "tool": tools}
    first_kw = {"ask": "step", "call": "agent_id", "tool": "uri"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        verb = node.func.id
        if verb not in targets:
            continue
        kw_map = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        arg = node.args[0] if node.args else kw_map.get(first_kw[verb])
        if arg is None:
            continue
        if isinstance(arg, ast.Constant) and arg.value not in targets[verb]:
            invalid(f"{flow}:{node.lineno}: unknown or undeclared {verb} target {arg.value!r}")
        if verb == "ask":
            candidates = kw_map.get("candidates")
            if isinstance(candidates, (ast.List, ast.Tuple, ast.Set)):
                for item in candidates.elts:
                    if isinstance(item, ast.Constant) and item.value not in children:
                        invalid(f"{flow}:{node.lineno}: undeclared candidate {item.value!r}")
            variables = node.args[1] if len(node.args) > 1 else kw_map.get("variables")
            if (isinstance(arg, ast.Constant) and isinstance(variables, ast.Dict)
                    and all(isinstance(k, ast.Constant) for k in variables.keys)):
                needed = {v for v in TOKEN.findall(steps[arg.value]) if v != "$" and not v.isupper()}
                missing = needed - {k.value for k in variables.keys}
                if missing:
                    invalid(f"{flow}:{node.lineno}: missing variables {sorted(missing)}")
    return compile(tree, str(flow), "exec")


class Project:
    """Loaded loomex project with validated agent manifests, prompts, and flows."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.agents = {}
        current = self.root / "loomex.toml"
        try:
            config = read_config(current) if current.is_file() else {}
            fields(config, "paths")
            paths = config.get("paths", {})
            fields(paths, "agents flows prompts")
            self.roots = {}
            for kind in ("agents", "flows", "prompts"):
                roots = [(self.root / p).resolve() for p in names(paths.get(kind, ["."]))]
                if not roots or any(not p.is_dir() for p in roots):
                    invalid(f"Missing {kind} root: {roots}")
                self.roots[kind] = roots
            manifests = self.files("agents", "*.meta.*", {".toml", ".yaml", ".json"})
            stems = set()
            for current in manifests:
                stem = current.name.rsplit(".meta.", 1)[0]
                agent = self.load_agent(current, stem)
                key = (current.parent, stem)
                if agent.id in self.agents or key in stems:
                    invalid(f"Duplicate manifest identity or stem: {current}")
                stems.add(key)
                self.agents[agent.id] = agent
            current = self.root
            if not self.agents:
                invalid("No agent manifests found")
            for agent in self.agents.values():
                missing = set(agent.children) - self.agents.keys()
                if missing:
                    invalid(f"{agent.id}: unknown child agents {sorted(missing)}")
        except (ValueError, TypeError, OSError, SyntaxError, yaml.YAMLError, SchemaError, LoomexError) as exc:
            raise LoomexError("invalid_project", f"{current}: {exc}") from exc

    def permitted(self, kind, path):
        if not any(path.is_relative_to(r) for r in self.roots[kind]):
            invalid(f"{path} outside {kind} roots")
        return path

    def files(self, kind, pattern, suffixes):
        return sorted({self.permitted(kind, p.resolve()) for r in self.roots[kind]
                       for p in r.rglob(pattern) if p.is_file() and p.suffix in suffixes})

    def artifact(self, kind, ref, stem, suffixes):
        if ref is not None:
            if not isinstance(ref, str) or not ref:
                invalid(f"Invalid {kind} reference")
            path = self.permitted(kind, (self.root / ref).resolve())
            if not path.is_file() or path.suffix not in suffixes:
                invalid(f"Missing or unsupported {kind} artifact {path}")
            return path
        ending = ".agent.md" if kind == "prompts" else None
        candidates = [p for p in self.files(kind, escape(stem) + ".*", suffixes)
                      if p.name == stem + (ending or p.suffix)]
        if len(candidates) > 1:
            invalid(f"Ambiguous {kind} candidates: {', '.join(map(str, candidates))}")
        return next(iter(candidates), None)

    def load_agent(self, path, stem):
        data = read_config(path)
        fields(data, "agent bindings security params context schemas")
        ident = data.get("agent", {})
        fields(ident, "id version description role")
        agent_id = ident.get("id")
        if not isinstance(agent_id, str) or not re.fullmatch(r"[A-Za-z0-9_][\w.-]*", agent_id):
            invalid("Expected agent.id")
        desc, version = ident.get("description", ""), ident.get("version", "0")
        if not isinstance(desc, str) or not isinstance(version, str):
            invalid("description and version must be strings")
        binds = data.get("bindings", {})
        fields(binds, "flow steps entry_step")
        flow = self.artifact("flows", binds.get("flow"), stem, {".py", ".ts", ".js", ".lua"})
        if flow and flow.suffix != ".py":
            invalid(f"Python runner cannot execute {flow.suffix}")
        steps = {}
        if "steps" in binds:
            mapping = binds["steps"]
            if not isinstance(mapping, dict):
                invalid("bindings.steps must be a mapping")
            cache = {}
            for alias, ref in mapping.items():
                if not isinstance(alias, str) or not alias:
                    invalid("Step name must be nonempty")
                if not isinstance(ref, str) or "#" not in ref:
                    invalid(f"Expected file#heading for {alias}")
                file, heading = ref.rsplit("#", 1)
                if not file.endswith(".agent.md"):
                    invalid(f"Expected .agent.md in {ref}")
                prompt = self.artifact("prompts", file, stem, {".md"})
                if prompt not in cache:
                    cache[prompt] = read_steps(prompt)
                if heading not in cache[prompt]:
                    invalid(f"Missing step {ref}")
                steps[alias] = cache[prompt][heading]
        else:
            prompt = self.artifact("prompts", None, stem, {".md"})
            if prompt:
                steps = read_steps(prompt)
        for body in steps.values():
            for token in TOKEN.findall(body):
                if token.isupper() and token not in SYSTEM:
                    invalid(f"Unknown system variable ${token}")
        entry = binds.get("entry_step")
        if entry is not None and entry not in steps:
            invalid(f"Unknown entry step {entry}")
        if not flow and not entry:
            if len(steps) != 1:
                invalid("Prompt-only agent requires one step or bindings.entry_step")
            entry = next(iter(steps))
        security = data.get("security", {})
        fields(security, "allowed_sub_agents allowed_mcp_tools")
        children = names(security.get("allowed_sub_agents", []))
        tools = names(security.get("allowed_mcp_tools", []))
        context = data.get("context", {})
        fields(context, "required optional")
        required, optional = (names(context.get(k, [])) for k in ("required", "optional"))
        if set(required) & set(optional):
            invalid("Repeated context slot")
        params = data.get("params", {})
        if not isinstance(params, dict):
            invalid("params must be an object")
        contracts = data.get("schemas", {})
        fields(contracts, "input output")
        for schema in contracts.values():
            Draft202012Validator.check_schema(schema)
        source = flow.read_text(encoding="utf-8") if flow else ""
        code = lint_flow(flow, source, steps, children, tools) if flow else None
        revision = hashlib.sha256(json.dumps([data, steps, source], sort_keys=True).encode()).hexdigest()
        return Agent(agent_id, desc, version, steps, entry, flow, code, params, children, tools,
                     required, optional, contracts, revision)
