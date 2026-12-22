"""Read manifests, bind prompt steps, and check trusted Python flows without executing them."""

import ast
import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from glob import escape
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, SchemaError

from .errors import LoomexError
from .schemas import META_SCHEMA, PROJECT_SCHEMA, SKILL_LOOMEX_SCHEMA, validate_config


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
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines and lines[0].strip() == "---":
        closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if closing is not None:
            lines = lines[closing + 1:]
    for line in lines:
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


def read_skill(path, allow_root=False):
    """Read one Agent Skills `SKILL.md` and return frontmatter plus body."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        invalid(f"{path}: missing YAML frontmatter")
    lines = text.splitlines()
    closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if closing is None:
        invalid(f"{path}: unterminated YAML frontmatter")
    try:
        frontmatter = yaml.load("\n".join(lines[1:closing]), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        invalid(f"{path}: invalid YAML frontmatter: {exc}")
    if not isinstance(frontmatter, dict):
        invalid(f"{path}: expected YAML frontmatter mapping")
    body = "\n".join(lines[closing + 1:]).strip()
    name = frontmatter.get("name")
    description = frontmatter.get("description")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        invalid(f"{path}: invalid Agent Skills name")
    if not allow_root and name != path.parent.name:
        invalid(f"{path}: skill name {name!r} must match directory {path.parent.name!r}")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        invalid(f"{path}: invalid Agent Skills description")
    if "compatibility" in frontmatter:
        compatibility = frontmatter["compatibility"]
        if not isinstance(compatibility, str) or not compatibility.strip() or len(compatibility) > 500:
            invalid(f"{path}: invalid Agent Skills compatibility")
    if "allowed-tools" in frontmatter:
        allowed_tools = frontmatter["allowed-tools"]
        if not isinstance(allowed_tools, str):
            invalid(f"{path}: allowed-tools must be a space-separated string")
    else:
        allowed_tools = ""
    metadata = frontmatter.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        invalid(f"{path}: Agent Skills metadata must be a mapping")
    return frontmatter, body, allowed_tools.split()


def read_skill_step(path, heading, allow_root=False):
    """Resolve a heading or the default instructions body from a standard Skill."""
    _, body, _ = read_skill(path, allow_root=allow_root)
    if heading == "instructions":
        return body
    sections = {}
    current = None
    lines = []
    for line in body.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(lines).strip()
            current = line[3:].strip()
            lines = []
        elif current is not None:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines).strip()
    if heading not in sections:
        invalid(f"{path}: missing Skill section {heading!r}")
    return sections[heading]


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
    source: str = "loomex"
    skill_dir: Path | None = None
    allowed_tools: tuple = ()
    resources: dict = field(default_factory=dict)
    role: str = ""
    capability_tags: tuple = ()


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
            skill_files = self.files("agents", "SKILL.md", {".md"})
            skill_ids = set()
            for current in skill_files:
                allow_root = current.parent in self.roots["agents"]
                frontmatter = read_skill(current, allow_root=allow_root)[0]
                skill_id = frontmatter["name"]
                matching = [p for p in manifests
                            if p.name.rsplit(".meta.", 1)[0] == skill_id]
                if len(matching) > 1:
                    invalid(f"Ambiguous Agent Skills override: {skill_id}")
                overlay = None
                if matching:
                    overlay = validate_config(read_config(matching[0]), META_SCHEMA)
                    overlay_id = overlay["agent"]["id"]
                    if overlay_id != skill_id:
                        invalid(f"{matching[0]}: override ID {overlay_id!r} does not match skill {skill_id!r}")
                agent = self.load_skill(current, overlay)
                if agent.id in self.agents:
                    invalid(f"Duplicate manifest identity: {current}")
                self.agents[agent.id] = agent
                skill_ids.add(skill_id)
            stems = set()
            for current in manifests:
                stem = current.name.rsplit(".meta.", 1)[0]
                if stem in skill_ids:
                    continue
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

    def load_skill(self, path, overlay=None):
        """Adapt a standard Agent Skills directory to the Loomex Agent model."""
        allow_root = path.parent in self.roots["agents"]
        frontmatter, body, allowed_tools = read_skill(path, allow_root=allow_root)
        skill_dir = path.parent
        sidecar = skill_dir / "loomex.toml"
        data = {}
        if sidecar.is_file():
            data = validate_config(read_config(sidecar), SKILL_LOOMEX_SCHEMA)

        if overlay is not None:
            ident = overlay.get("agent", {})
            for key in ("description", "version"):
                if key in ident:
                    metadata = frontmatter.setdefault("metadata", {})
                    if key == "description":
                        frontmatter["description"] = ident[key]
                    else:
                        metadata["version"] = ident[key]
            for section in ("bindings", "security", "context", "params", "schemas"):
                if section in overlay:
                    if section not in data:
                        data[section] = {}
                    if isinstance(data[section], dict) and isinstance(overlay[section], dict):
                        data[section].update(overlay[section])
            for section in ("input", "output"):
                if section in overlay:
                    if section not in data:
                        data[section] = {}
                    if isinstance(data[section], dict) and isinstance(overlay[section], dict):
                        base = data[section]
                        incoming = overlay[section]
                        base_vars = dict(base.get("vars", {}))
                        base_vars.update(incoming.get("vars", {}))
                        base.update(incoming)
                        if base_vars:
                            base["vars"] = base_vars

        agent_id = frontmatter["name"]
        description = frontmatter["description"]
        metadata = frontmatter.get("metadata") or {}
        version = metadata.get("version", "0")
        if not isinstance(version, str):
            invalid(f"{path}: metadata.version must be a string")
        role = metadata.get("role", "")
        capability_tags = tuple(
            tag.strip()
            for tag in str(metadata.get("capability_tags", "")).split(",")
            if tag.strip()
        )
        if overlay is not None:
            ident = overlay.get("agent", {})
            role = ident.get("role", role)
            capability_tags = tuple(ident.get("capability_tags", capability_tags))

        bindings = data.get("bindings", {})
        flow_ref = bindings.get("flow")
        flow = None
        if flow_ref is not None:
            if not isinstance(flow_ref, str) or not flow_ref:
                invalid(f"{path}: invalid bindings.flow")
            candidates = [
                (skill_dir / flow_ref).resolve(),
                (self.base / flow_ref).resolve(),
                (self.root / flow_ref).resolve(),
            ]
            flow = next((candidate for candidate in candidates if candidate.is_file()), None)
            if flow is None:
                invalid(f"{path}: missing Loomex flow {flow_ref}")
            if not flow.is_file() or flow.suffix != ".py":
                invalid(f"{path}: missing or unsupported Loomex flow {flow}")

        steps = {"instructions": body}
        step_bindings = bindings.get("steps")
        if step_bindings is not None:
            if not isinstance(step_bindings, dict):
                invalid(f"{path}: bindings.steps must be a mapping")
            steps = {}
            cache = {}
            for alias, ref in step_bindings.items():
                if not isinstance(alias, str) or not alias:
                    invalid(f"{path}: invalid step name")
                if not isinstance(ref, str) or "#" not in ref:
                    invalid(f"{path}: expected file#heading in {ref!r}")
                file, heading = ref.rsplit("#", 1)
                if not file.endswith(".md"):
                    invalid(f"{path}: expected Markdown reference in {ref}")
                prompt = (skill_dir / file).resolve()
                if not prompt.is_file():
                    prompt = self.artifact("agents", file, agent_id, {".md"})
                if prompt not in cache:
                    if prompt.name == "SKILL.md":
                        cache[prompt] = None
                    else:
                        cache[prompt] = read_steps(prompt)
                if prompt.name == "SKILL.md":
                    steps[alias] = read_skill_step(
                        prompt,
                        heading,
                        allow_root=prompt.parent in self.roots["agents"],
                    )
                else:
                    if heading not in cache[prompt]:
                        invalid(f"{path}: missing heading {heading!r} in {prompt}")
                    steps[alias] = cache[prompt][heading]
        entry = bindings.get("entry_step")
        if entry is None and len(steps) == 1:
            entry = next(iter(steps))
        if entry is None:
            entry = "instructions" if "instructions" in steps else None
        if entry not in steps:
            invalid(f"{path}: unknown entry_step {entry!r}")

        for token in TOKEN.findall(body):
            if token.isupper() and token not in SYSTEM:
                invalid(f"{path}: unknown system variable ${token}")

        security = data.get("security", {})
        children = names(security.get("allowed_sub_agents", []))
        sidecar_tools = names(security.get("allowed_mcp_tools", []))
        if overlay is not None and "allowed_mcp_tools" in overlay.get("security", {}):
            tools = tuple(sorted(sidecar_tools))
        else:
            tools = tuple(sorted(set(sidecar_tools).union(allowed_tools)))

        context = data.get("context", {})
        required, optional = (names(context.get(k, [])) for k in ("required", "optional"))
        if set(required) & set(optional):
            invalid(f"{path}: repeated context slot")

        params = data.get("params", {})
        contracts = dict(data.get("schemas", {}))
        for kind in ("input", "output"):
            if kind in data:
                if kind in contracts:
                    invalid(f"{path}: specify either {kind} or schemas.{kind}")
                section = data[kind]
                req = list(section.get("required", []))
                props = {}
                for key, spec in section.get("vars", {}).items():
                    prop = dict(spec)
                    if prop.pop("required", False) is True and key not in req:
                        req.append(key)
                    props[key] = prop
                contracts[kind] = {"type": "object", "properties": props, **({"required": req} if req else {})}
        for schema in contracts.values():
            Draft202012Validator.check_schema(schema)

        source = flow.read_text(encoding="utf-8") if flow else ""
        if flow:
            code, flow_vars, flow_warnings = lint_flow(flow, source, steps, children, tools)
            self.warnings.extend(flow_warnings)
        else:
            code, flow_vars = None, {}

        resources = {}
        for directory in ("scripts", "references", "assets"):
            root = skill_dir / directory
            if root.is_dir():
                resources[directory] = sorted(
                    str(p.relative_to(skill_dir)).replace("\\", "/")
                    for p in root.rglob("*") if p.is_file()
                )

        revision_payload = {
            "frontmatter": frontmatter,
            "body": body,
            "sidecar": data,
            "flow": source,
        }
        revision = hashlib.sha256(
            json.dumps(revision_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return Agent(
            agent_id, description, version, steps, entry, flow, code, params,
            children, tools, required, optional, contracts, revision, flow_vars,
            source="agent-skills",
            skill_dir=skill_dir,
            allowed_tools=tuple(allowed_tools),
            resources=resources,
            role=role,
            capability_tags=capability_tags,
        )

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
        endings = ((".skill.md", ".agent.md") if kind == "agents" else (None,))
        candidates = [p for p in self.files(kind, escape(stem) + ".*", suffixes)
                      if p.name == stem + (endings[0] or p.suffix)]
        if kind == "agents" and not candidates:
            candidates = [p for p in self.files(kind, escape(stem) + ".*", suffixes)
                          if p.name == stem + ".agent.md"]
        if len(candidates) > 1:
            invalid(f"Ambiguous {kind} candidates: {', '.join(map(str, candidates))}")
        return next(iter(candidates), None)

    def load_agent(self, path, stem):
        data = validate_config(read_config(path), META_SCHEMA)
        ident = data["agent"]
        agent_id = ident["id"]
        desc, version = ident.get("description", ""), ident.get("version", "0")
        role = ident.get("role", "")
        capability_tags = tuple(ident.get("capability_tags", []))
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
                     required, optional, contracts, revision, flow_vars,
                     role=role, capability_tags=capability_tags)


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
