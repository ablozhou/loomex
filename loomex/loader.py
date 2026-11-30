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
from .schemas import META_SCHEMA, PROJECT_SCHEMA, validate_config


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
    flow_vars: dict


SYSTEM_VARS = {
    "AGENT_ID": "Current agent ID from agent.id.",
    "AGENT_VERSION": "Current agent version from agent.version.",
    "SESSION_ID": "Session ID for the current run.",
    "TRACE_ID": "Unique trace ID for the current run.",
    "STEP_NAME": "Bound logical step name being rendered.",
    "RETRY_COUNT": "Current retry count (0 on initial attempt).",
    "TIMESTAMP": "Run evaluation timestamp in ISO-8601 UTC.",
}
SYSTEM = set(SYSTEM_VARS)
TOKEN = re.compile(r"\$(\$|[A-Za-z_][A-Za-z_0-9]*)")


def lint_flow(flow, source, steps, children, tools):
    tree = ast.parse(source, filename=str(flow))
    entries = [n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "run"]
    if len(entries) != 1:
        invalid(f"{flow}: expected async def run(flow, inputs)")
    args = entries[0].args
    positional = args.posonlyargs + args.args
    if len(positional) != 2 or args.kwonlyargs or args.vararg or args.kwarg:
        invalid(f"{flow}: run must take (flow, inputs)")
    flow_name = positional[0].arg
    targets = {"ask": steps, "call": children, "tool": tools}
    first_kw = {"ask": "step", "call": "agent_id", "tool": "uri"}
    flow_vars = {}
    warnings = []
    for node in ast.walk(tree):
        if (not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute)
                or not isinstance(node.func.value, ast.Name) or node.func.value.id != flow_name):
            continue
        verb = node.func.attr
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
                passed = {k.value for k in variables.keys if isinstance(k.value, str)}
                flow_vars.setdefault(arg.value, set()).update(passed)
                needed = {v for v in TOKEN.findall(steps[arg.value]) if v != "$" and not v.isupper()}
                missing = needed - passed
                if missing:
                    warnings.append(f"{flow}:{node.lineno}: missing variables {sorted(missing)}")
    return compile(tree, str(flow), "exec"), {k: tuple(sorted(v)) for k, v in flow_vars.items()}, warnings


class Project:
    """Loaded loomex project with validated agent manifests, prompts, and flows."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.agents = {}
        self.warnings = []
        current = self.root / "loomex.toml"
        try:
            config = read_config(current) if current.is_file() else {}
            validate_config(config, PROJECT_SCHEMA)
            self.defaults = config.get("defaults", {})
            paths = config.get("paths", {})
            self.base = (self.root / paths.get("root", ".")).resolve()
            if not self.base.is_dir():
                invalid(f"Missing paths.root: {self.base}")
            projects = [(self.base / p).resolve() for p in paths.get("projects", [])]
            self.roots = {}
            for kind in ("meta", "flows", "agents"):
                entries = [(pd / kind).resolve() for pd in projects]
                if kind in paths:
                    entries.extend((self.base / p).resolve() for p in paths[kind])
                elif not entries:
                    entries = [self.base]
                roots = list(dict.fromkeys(entries))
                if not roots or any(not p.is_dir() for p in roots):
                    invalid(f"Missing {kind} root: {roots}")
                self.roots[kind] = roots
            manifests = self.files("meta", "*.meta.*", {".toml", ".yaml", ".json"})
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
            candidate = (self.base / ref).resolve()
            if not candidate.exists() and self.base != self.root:
                candidate = (self.root / ref).resolve()
            path = self.permitted(kind, candidate)
            if not path.is_file() or path.suffix not in suffixes:
                invalid(f"Missing or unsupported {kind} artifact {path}")
            return path
        ending = ".agent.md" if kind == "agents" else None
        candidates = [p for p in self.files(kind, escape(stem) + ".*", suffixes)
                      if p.name == stem + (ending or p.suffix)]
        if len(candidates) > 1:
            invalid(f"Ambiguous {kind} candidates: {', '.join(map(str, candidates))}")
        return next(iter(candidates), None)

    def load_agent(self, path, stem):
        data = validate_config(read_config(path), META_SCHEMA)
        ident = data["agent"]
        agent_id = ident["id"]
        desc, version = ident.get("description", ""), ident.get("version", "0")
        binds = data.get("bindings", {})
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
                if not file.endswith(".md"):
                    invalid(f"Expected .md in {ref}")
                prompt = self.artifact("agents", file, stem, {".md"})
                if prompt not in cache:
                    cache[prompt] = read_steps(prompt)
                if heading not in cache[prompt]:
                    invalid(f"Missing step {ref}")
                steps[alias] = cache[prompt][heading]
        else:
            prompt = self.artifact("agents", None, stem, {".md"})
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
        children = names(security.get("allowed_sub_agents", []))
        tools = names(security.get("allowed_mcp_tools", []))
        context = data.get("context", {})
        required, optional = (names(context.get(k, [])) for k in ("required", "optional"))
        if set(required) & set(optional):
            invalid("Repeated context slot")
        params = data.get("params", {})
        contracts = dict(data.get("schemas", {}))
        for kind in ("input", "output"):
            if kind in data:
                if kind in contracts:
                    invalid(f"Specify either {kind} or schemas.{kind}")
                section = data[kind]
                req = list(section.get("required", []))
                props = {}
                for k, spec in section.get("vars", {}).items():
                    prop = dict(spec)
                    if prop.pop("required", False) is True and k not in req:
                        req.append(k)
                    props[k] = prop
                contracts[kind] = {"type": "object", "properties": props, **({"required": req} if req else {})}
        for schema in contracts.values():
            Draft202012Validator.check_schema(schema)
        source = flow.read_text(encoding="utf-8") if flow else ""
        if flow:
            code, flow_vars, flow_warnings = lint_flow(flow, source, steps, children, tools)
            self.warnings.extend(flow_warnings)
        else:
            code, flow_vars = None, {}
        input_schema = contracts.get("input")
        declared = (set(input_schema["properties"])
                    if isinstance(input_schema, dict) and isinstance(input_schema.get("properties"), dict) else None)
        used = {v for body in steps.values() for v in TOKEN.findall(body) if v != "$" and not v.isupper()}
        if declared is not None:
            if not flow and used - declared:
                self.warnings.append(f"{agent_id}: step {entry!r} uses undeclared input variables {sorted(used - declared)}")
            if steps and declared - used:
                self.warnings.append(f"{agent_id}: declared input variables unused in prompts {sorted(declared - used)}")
        elif used and not flow:
            self.warnings.append(f"{agent_id}: step {entry!r} uses variables {sorted(used)} without [input.vars]")
        revision = hashlib.sha256(json.dumps([data, steps, source], sort_keys=True).encode()).hexdigest()
        return Agent(agent_id, desc, version, steps, entry, flow, code, params, children, tools,
                     required, optional, contracts, revision, flow_vars)


def describe_vars(project, agent_id=None):
    """Return available system variables, declared input variables, and step variable usage."""
    if agent_id is not None and agent_id not in project.agents:
        raise LoomexError("unknown_agent", str(agent_id))
    selected = [project.agents[agent_id]] if agent_id is not None else [project.agents[k] for k in sorted(project.agents)]
    agents_info = {}
    for agent in selected:
        input_schema = agent.contracts.get("input")
        input_vars = {}
        if isinstance(input_schema, dict) and isinstance(input_schema.get("properties"), dict):
            req = set(input_schema.get("required", []))
            for name, prop in input_schema["properties"].items():
                info = {"required": name in req}
                if isinstance(prop, dict):
                    if "type" in prop:
                        info["type"] = prop["type"]
                    if "description" in prop:
                        info["description"] = prop["description"]
                input_vars[name] = info
        steps_info = {}
        for step_name, body in agent.steps.items():
            tokens = [t for t in TOKEN.findall(body) if t != "$"]
            steps_info[step_name] = {
                "used_vars": sorted({t for t in tokens if not t.isupper()}),
                "system_vars": sorted({t for t in tokens if t.isupper()}),
                "flow_vars": list(agent.flow_vars.get(step_name, ())),
            }
        agents_info[agent.id] = {"input_variables": input_vars, "steps": steps_info}
    return {"system": dict(SYSTEM_VARS), "agents": agents_info}
