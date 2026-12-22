"""Local execution for trusted Python flows."""

import json
import os
import asyncio
import inspect
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, SchemaError, ValidationError

from .errors import LoomexError
from .knowledge import (
    HTTPEmbeddingProvider,
    LlamaIndexRetrievalProvider,
    SQLiteRetrievalProvider,
    ScriptEmbeddingProvider,
    ingest_directory,
    load_entrypoint,
)
from .loader import Project, TOKEN, read_config
from .mcp import MCPServerClient
from .models import ChatModel, FallbackModel
from .schemas import SECURITY_SCHEMA, SYSTEM_SCHEMA, validate_config
from .depox import HTTPDepoxRegistry, ScriptDepoxRegistry
from .plugins import OpenTelemetryPlugin, PluginManager


def json_value(value, code):
    try:
        encoded = json.dumps(value, allow_nan=False)
        normalized = json.loads(encoded)
        if normalized != value:
            raise ValueError("use JSON types and string object keys")
        return normalized
    except (ValueError, TypeError, RecursionError) as exc:
        raise LoomexError(code, f"Invalid JSON value: {exc}") from exc


def validate(value, schema, code):
    if schema is not None:
        try:
            Draft202012Validator.check_schema(schema)
            Draft202012Validator(schema).validate(value)
        except (SchemaError, ValidationError) as exc:
            raise LoomexError(code, exc.message) from exc
    return value


def as_object(value):
    result = json_value(value, "invalid_input")
    if not isinstance(result, dict):
        raise LoomexError("invalid_input", "Expected an input object")
    return result


class LocalContext:
    """Trusted application state, indexed by principal and tagged by scope."""

    def __init__(self, users=None):
        self.users = users if users is not None else {}

    def current(self, principal):
        return self.users.get(principal, {}).get("active")

    def authorized(self, principal, scope):
        return scope is None or scope in self.users.get(principal, {}).get("grants", [])

    def resolve(self, principal, scope, slots, as_of, *, detail="full"):
        user = self.users.get(principal, {})
        eligible = {"personal"}
        if scope and self.authorized(principal, scope):
            eligible.add(scope)
        result = {}
        for item in user.get("items", []):
            tags = item.get("scopes")
            valid_from = item.get("valid_from")
            valid_until = item.get("valid_until")
            if valid_from and as_of < valid_from:
                continue
            if valid_until and as_of >= valid_until:
                continue
            if (item.get("slot") in slots and item.get("revision") and isinstance(tags, list)
                    and tags and all(isinstance(t, str) and t for t in tags) and set(tags) <= eligible):
                if detail == "reference":
                    entry = {"slot": item["slot"], "revision": item["revision"], "scopes": list(tags)}
                elif detail == "summary":
                    summary = item.get("summary") or str(item.get("text", ""))[:200]
                    entry = {"slot": item["slot"], "revision": item["revision"], "scopes": list(tags), "summary": summary}
                else:
                    entry = deepcopy(item)
                result.setdefault(item["slot"], []).append(entry)
        return result

    def expand(self, content_ref):
        """Return full item data matching a revision or id reference."""
        for user in self.users.values():
            for item in user.get("items", []):
                if item.get("revision") == content_ref or item.get("id") == content_ref:
                    return deepcopy(item)
        return None


@dataclass
class Run:
    principal: str
    scope: str | None
    session: str
    trace: str
    as_of: str
    remaining: int
    slots: dict


@dataclass
class Frame:
    loom: object
    run: Run
    agent: object
    depth: int
    context: dict


class FlowContext:
    """Per-run execution context passed explicitly to ``async def run(flow, inputs)``."""

    def __init__(self, frame):
        self._frame = frame

    @property
    def params(self):
        return deepcopy(self._frame.agent.params)

    def _dispatch(self, verb, **detail):
        frame = self._frame
        frame.loom.check_scope(frame.run)
        if frame.run.remaining <= 0:
            raise LoomexError("budget_exceeded", "Execution engine call budget exhausted")
        frame.run.remaining -= 1
        frame.loom.log(frame, verb, **detail)
        return frame

    async def ask(self, step, variables, schema=None, *, candidates=None):
        """Render a bound Markdown step and call the model adapter."""
        frame = self._dispatch("ask", step=step)
        agent, run = frame.agent, frame.run
        if step not in agent.steps:
            raise LoomexError("unknown_step", f"{agent.id}: {step}")
        values = as_object(variables)
        system = dict(AGENT_ID=agent.id, AGENT_VERSION=agent.version, SESSION_ID=run.session,
                      TRACE_ID=run.trace, STEP_NAME=step, TIMESTAMP=run.as_of, RETRY_COUNT=0)

        def substitute(match):
            key = match.group(1)
            if key == "$":
                return "$"
            source = system if key.isupper() else values
            if key not in source:
                return ""
            value = source[key]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

        request = dict(agent=agent.id, step=step, prompt=TOKEN.sub(substitute, agent.steps[step]),
                       context=deepcopy(frame.context))
        if candidates is not None:
            if schema is not None or not isinstance(candidates, (list, tuple)) or not all(isinstance(i, str) for i in candidates):
                raise LoomexError("invalid_input", "Routing requires candidate IDs and owns its result schema")
            available = frame.loom.allowed(agent, "children").intersection(candidates)
            if not available:
                raise LoomexError("permission_denied", "No eligible candidate")
            request["candidates"] = {i: frame.loom.project.agents[i].description for i in sorted(available)}
            schema = route_schema(available)
        request["schema"] = deepcopy(schema)
        response = await frame.loom.model(request)
        frame.loom.check_scope(run)
        return validate(json_value(response, "invalid_output"), schema, "invalid_output")

    async def call(self, agent_id, inputs, schema=None):
        """Invoke an authorized child agent and return its validated JSON result."""
        frame = self._dispatch("call", target=agent_id)
        if not isinstance(agent_id, str) or agent_id not in frame.loom.allowed(frame.agent, "children"):
            raise LoomexError("permission_denied", f"Child unavailable: {agent_id}")
        if frame.depth >= frame.loom.max_call_depth:
            raise LoomexError("budget_exceeded", "Call depth exceeded")
        result = await frame.loom.invoke(frame.loom.project.agents[agent_id], inputs, frame.run, frame.depth + 1)
        return validate(result, schema, "invalid_output")

    async def tool(self, uri, params):
        """Invoke an authorized system-registered async tool handler or configured MCP server tool."""
        frame = self._dispatch("tool", uri=uri)
        if not isinstance(uri, str) or uri not in frame.loom.allowed(frame.agent, "tools"):
            raise LoomexError("permission_denied", f"Tool unavailable: {uri}")
        payload = as_object(params)
        if uri in frame.loom.tools:
            value = await frame.loom.tools[uri](payload)
        elif uri.startswith("mcp://") and "/" in uri[6:]:
            server_name, tool_name = uri[6:].split("/", 1)
            client = frame.loom._mcp_clients.get(server_name)
            if client is None:
                raise LoomexError("permission_denied", f"Tool unavailable: {uri}")
            value = await client.call_tool(tool_name, payload)
        else:
            raise LoomexError("permission_denied", f"Tool unavailable: {uri}")
        frame.loom.check_scope(frame.run)
        return json_value(value, "invalid_output")

    async def approve(self, payload):
        """Await a boolean approval decision from the configured approval handler."""
        frame = self._dispatch("approve")
        if frame.loom.approval is None:
            raise LoomexError("approval_unavailable", "No approval handler configured")
        decision = await frame.loom.approval(as_object(payload))
        frame.loom.check_scope(frame.run)
        if not isinstance(decision, bool):
            raise LoomexError("invalid_output", "Approval must return a boolean")
        return decision


class Loom:
    """Execution engine running user agents with scoped context, grants, and budgets."""

    def __init__(self, project, model, *, security=None, context=None, tools=None, approval=None,
                 mcp_servers=None, retrieval=None, observers=None, discovery=None, depox=None, plugins=None,
                 max_calls=100, max_call_depth=12, trace=None):
        self.project = project if isinstance(project, Project) else Project(project)
        self.model = model
        self.security = security if security is not None else {}
        self.context = context if context is not None else LocalContext()
        self.tools = dict(tools or {})
        self.approval = approval
        self._mcp_clients = {name: MCPServerClient(name, cfg) for name, cfg in (mcp_servers or {}).items()}
        self.retrieval = retrieval
        if retrieval is not None:
            async def _rag_query(params):
                extra = {"mode": params["mode"]} if "mode" in params else {}
                return await retrieval.query(
                    params.get("namespace", "default"), params["query"],
                    filters=params.get("filters"), top_k=params.get("top_k", 10),
                    detail=params.get("detail", "summary"), **extra,
                )

            async def _rag_fetch(params):
                return await retrieval.fetch(params["ref"])

            self.tools.setdefault("rag://query", _rag_query)
            self.tools.setdefault("rag://fetch", _rag_fetch)
        self.observers = list(observers or [])
        self.discovery = discovery
        self.depox = depox
        self._depox_registered = set()
        self._depox_lock = asyncio.Lock()
        self.plugins = PluginManager(plugins)
        if max_calls < 1 or max_call_depth < 0:
            raise ValueError("Invalid execution limits")
        self.max_calls = max_calls
        self.max_call_depth = max_call_depth
        self.trace = trace

    async def aclose(self):
        """Close any active MCP subprocesses and retrieval connections."""
        await self.plugins.shutdown()
        if self.depox is not None:
            async with self._depox_lock:
                for agent_id in sorted(self._depox_registered):
                    agent = self.project.agents[agent_id]
                    result = self.depox.unregister(agent)
                    if inspect.isawaitable(result):
                        await result
                self._depox_registered.clear()
        for client in self._mcp_clients.values():
            await client.close()
        if self.retrieval is not None and hasattr(self.retrieval, "close"):
            self.retrieval.close()

    async def register_agents(self):
        """Register all project agents with the optional Depox registry."""
        await self.plugins.start()
        if self.depox is None:
            return
        async with self._depox_lock:
            for agent_id in sorted(self.project.agents):
                if agent_id in self._depox_registered:
                    continue
                agent = self.project.agents[agent_id]
                result = self.depox.register(agent)
                if inspect.isawaitable(result):
                    await result
                self._depox_registered.add(agent_id)

    @classmethod
    def from_config(cls, project, system_config=None, *, model=None, context=None, tools=None,
                    approval=None, retrieval=None, observers=None, discovery=None, depox=None,
                    plugins=None, trace=None):
        """Build a Loom from a TOML, YAML, or JSON system configuration file or mapping."""
        if system_config is None:
            config = {}
        elif isinstance(system_config, (str, Path)):
            config = read_config(Path(system_config))
        elif isinstance(system_config, dict):
            config = system_config
        else:
            raise LoomexError("invalid_input", "System config must be a path or mapping")
        if config:
            validate_config(config, SYSTEM_SCHEMA, "invalid_input")
        security = config.get("security")
        if "security_file" in config:
            if security is not None:
                raise LoomexError("invalid_input", "Specify either security or security_file")
            sec_path = Path(config["security_file"])
            if not sec_path.is_absolute() and isinstance(system_config, (str, Path)):
                rel = Path(system_config).resolve().parent / sec_path
                if rel.exists():
                    sec_path = rel
            security = validate_config(read_config(sec_path), SECURITY_SCHEMA, "invalid_input")
        if model is None:
            mode = config.get("model_mode", "live")
            if mode == "mock":
                if "replay_file" not in config:
                    raise LoomexError("invalid_input", "model_mode = 'mock' requires replay_file")
                from .testing import ReplayModel

                replay_path = Path(config["replay_file"])
                if not replay_path.is_absolute() and isinstance(system_config, (str, Path)):
                    rel = Path(system_config).resolve().parent / replay_path
                    if rel.exists():
                        replay_path = rel
                replies = json.loads(replay_path.read_text(encoding="utf-8"))
                model = ReplayModel(replies)
            else:
                def build_chat(cfg):
                    key_env = cfg.get("api_key_env")
                    return ChatModel(url=cfg.get("url"), model=cfg.get("model"),
                                     api_key=os.getenv(key_env) if key_env else None)

                models_map = config.get("models", {})
                active = config.get("active_models")
                if active is not None:
                    missing = [m for m in active if m not in models_map]
                    if missing:
                        raise LoomexError("invalid_input", f"Unknown active_models: {missing}")
                    selected = [build_chat(models_map[m]) for m in active]
                    model = selected[0] if len(selected) == 1 else (FallbackModel(selected) if selected else ChatModel())
                elif models_map:
                    selected = [build_chat(cfg) for cfg in models_map.values()]
                    model = selected[0] if len(selected) == 1 else FallbackModel(selected)
                else:
                    model = ChatModel()
        ctx = context if context is not None else LocalContext(config.get("users"))
        base_dir = Path(system_config).resolve().parent if isinstance(system_config, (str, Path)) else None
        if retrieval is None and "retrieval" in config:
            emb_cfg = config.get("embedding")
            embedding = None
            if emb_cfg:
                if emb_cfg["provider"] == "http":
                    key_env = emb_cfg.get("api_key_env")
                    embedding = HTTPEmbeddingProvider(
                        url=emb_cfg.get("url"), model=emb_cfg.get("model"),
                        api_key=os.getenv(key_env) if key_env else None,
                    )
                else:
                    embedding = ScriptEmbeddingProvider(
                        emb_cfg["script"], model_id=emb_cfg.get("model", "custom"), base_dir=base_dir
                    )
            ret_cfg = config["retrieval"]
            r_prov = ret_cfg["provider"]
            db_path = ret_cfg.get("db_path", ":memory:")
            if db_path != ":memory:" and base_dir is not None and not Path(db_path).is_absolute():
                db_path = str(base_dir / db_path)
            if r_prov == "sqlite_fts":
                retrieval = SQLiteRetrievalProvider(db_path)
            elif r_prov == "sqlite_hybrid":
                retrieval = SQLiteRetrievalProvider(db_path, embedding=embedding)
            elif r_prov == "llamaindex":
                factory = load_entrypoint(ret_cfg["script"], base_dir=base_dir)
                retriever = factory(ret_cfg) if callable(factory) else factory
                retrieval = LlamaIndexRetrievalProvider(retriever, default_namespace=ret_cfg.get("default_namespace", "default"))
            else:
                factory = load_entrypoint(ret_cfg["script"], base_dir=base_dir)
                retrieval = factory(ret_cfg, embedding) if callable(factory) else factory
            if ret_cfg.get("data_dir") and hasattr(retrieval, "index"):
                chunker = load_entrypoint(ret_cfg["chunker"], base_dir=base_dir) if ret_cfg.get("chunker") else None
                ingest_directory(
                    retrieval,
                    ret_cfg["data_dir"],
                    namespace=ret_cfg.get("default_namespace", "default"),
                    chunk_size=ret_cfg.get("chunk_size", 400),
                    chunk_overlap=ret_cfg.get("chunk_overlap", 60),
                    chunker=chunker,
                    base_dir=base_dir,
                )
        mcp_servers = config.get("mcp", {}).get("servers")
        if depox is None:
            depox_cfg = config.get("depox")
            if depox_cfg and depox_cfg.get("enabled", False):
                if depox_cfg.get("provider", "http") == "script":
                    if not depox_cfg.get("script"):
                        raise LoomexError("invalid_input", "Depox script provider requires script")
                    adapter = load_entrypoint(depox_cfg["script"], base_dir=base_dir)
                    adapter = adapter(depox_cfg) if callable(adapter) else adapter
                    depox = ScriptDepoxRegistry(adapter)
                else:
                    depox = HTTPDepoxRegistry(depox_cfg)
        if plugins is None:
            plugins = []
            telemetry_cfg = config.get("telemetry")
            if telemetry_cfg and telemetry_cfg.get("enabled", False):
                plugins.append(OpenTelemetryPlugin(telemetry_cfg))
            for plugin_cfg in config.get("plugins", []):
                if not plugin_cfg.get("enabled", True):
                    continue
                name = plugin_cfg["name"]
                if name == "opentelemetry":
                    plugins.append(OpenTelemetryPlugin(plugin_cfg.get("config", {})))
                elif plugin_cfg.get("script"):
                    factory = load_entrypoint(plugin_cfg["script"], base_dir=base_dir)
                    plugin = factory(plugin_cfg.get("config", {})) if callable(factory) else factory
                    plugins.append(plugin)
                else:
                    raise LoomexError("invalid_input", f"Unknown plugin: {name}")
        return cls(project, model, security=security, context=ctx, tools=tools,
                   approval=approval, mcp_servers=mcp_servers, retrieval=retrieval,
                   observers=observers, discovery=discovery, depox=depox, plugins=plugins,
                   max_calls=config.get("max_calls", 100),
                   max_call_depth=config.get("max_call_depth", 12), trace=trace)

    def log(self, frame, event, **data):
        payload = dict(event=event, agent=frame.agent.id, trace_id=frame.run.trace,
                       depth=frame.depth, session_id=frame.run.session, **data)
        if self.trace:
            self.trace(payload)
        self.plugins.event(payload)

    def check_scope(self, run):
        if not self.context.authorized(run.principal, run.scope):
            raise LoomexError("permission_denied", "Workspace access denied")

    async def run(self, agent_id, inputs, *, principal="local", scope=None, session=None):
        """Execute an agent run for the given principal and return its JSON output."""
        if not isinstance(principal, str) or not principal:
            raise LoomexError("invalid_input", "Principal must be a nonempty string")
        if agent_id not in self.project.agents:
            raise LoomexError("unknown_agent", str(agent_id))
        await self.register_agents()
        if scope is None:
            scope = self.context.current(principal)
        now = datetime.now(timezone.utc).isoformat()
        run = Run(principal, scope, session or uuid4().hex, uuid4().hex, now, self.max_calls, {})
        self.plugins.event({
            "event": "run_start",
            "trace_id": run.trace,
            "session_id": run.session,
            "agent": agent_id,
            "depth": -1,
        })
        self.check_scope(run)
        agent = self.project.agents[agent_id]
        slots = set()
        seen = set()
        pending = [agent]
        while pending:
            current = pending.pop()
            if current.id in seen:
                continue
            seen.add(current.id)
            slots.update(current.required + current.optional)
            allowed = self.allowed(current, "children")
            pending.extend(self.project.agents[i] for i in allowed)
        run.slots = deepcopy(self.context.resolve(principal, scope, slots, now))
        try:
            result = await self.invoke(agent, inputs, run, 0)
        except Exception as exc:
            summary = {
                "agent_id": agent_id, "trace_id": run.trace, "session_id": run.session,
                "principal": principal, "scope": scope, "as_of": now,
                "status": "error", "error": str(exc),
            }
            for obs in self.observers:
                await obs.on_run_complete(summary)
            await self.plugins.run_complete(summary)
            self.plugins.event(dict(summary, event="run_error"))
            raise
        summary = {
            "agent_id": agent_id, "trace_id": run.trace, "session_id": run.session,
            "principal": principal, "scope": scope, "as_of": now,
            "status": "ok", "output": result,
        }
        for obs in self.observers:
            await obs.on_run_complete(summary)
        await self.plugins.run_complete(summary)
        self.plugins.event(dict(summary, event="run_complete"))
        return result

    def allowed(self, agent, kind):
        declared = set(agent.children if kind == "children" else agent.tools)
        default_policy = self.security.get("default_policy", "allow")
        global_allow = self.security.get("global", {}).get("allow", {}).get(kind, [])
        agent_allow = self.security.get("agents", {}).get(agent.id, {}).get("allow", {}).get(kind, [])
        allow_list = agent_allow if agent_allow else global_allow
        if allow_list:
            result = declared.intersection(allow_list)
        elif default_policy == "deny":
            result = set()
        else:
            result = declared
        global_deny = self.security.get("global", {}).get("deny", {}).get(kind, [])
        agent_deny = self.security.get("agents", {}).get(agent.id, {}).get("deny", {}).get(kind, [])
        return result - (set(global_deny) | set(agent_deny))

    async def invoke(self, agent, inputs, run, depth):
        self.check_scope(run)
        inputs = validate(as_object(inputs), agent.contracts.get("input"), "invalid_input")
        missing = [k for k in agent.required if not run.slots.get(k)]
        if missing:
            raise LoomexError("context_required", f"{agent.id} needs {', '.join(missing)}")
        context = {k: run.slots[k] for k in agent.required + agent.optional if k in run.slots}
        frame = Frame(self, run, agent, depth, context)
        flow_ctx = FlowContext(frame)
        self.log(frame, "enter", revision=agent.revision, scope=run.scope, as_of=run.as_of,
                 context_revisions={k: [i["revision"] for i in v] for k, v in context.items()})
        if agent.code is None:
            value = await flow_ctx.ask(agent.entry, inputs, schema=agent.contracts.get("output"))
        else:
            namespace = {"__name__": "loomex_flow", "__file__": str(agent.flow)}
            try:
                exec(agent.code, namespace)
                value = await namespace["run"](flow_ctx, inputs)
            except LoomexError:
                raise
            except Exception as exc:
                raise LoomexError("flow_error", f"{agent.id}: {exc}") from exc
        self.check_scope(run)
        result = validate(json_value(value, "invalid_output"), agent.contracts.get("output"), "invalid_output")
        self.log(frame, "return")
        return result


def route_schema(candidates):
    def choice(name, rule):
        return {"type": "object", "required": [name], "additionalProperties": False,
                "properties": {name: rule}}

    choices = [choice("question", {"type": "string", "minLength": 1, "pattern": r"\S"})]
    if candidates:
        choices.append(choice("agent", {"enum": sorted(candidates)}))
    return {"oneOf": choices}
