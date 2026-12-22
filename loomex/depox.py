"""Optional Agent registration adapter for Depox."""

import asyncio
import inspect
import json
import os
from urllib import request
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from .errors import LoomexError


class HTTPDepoxRegistry:
    """Register Loom agents through a configurable Depox HTTP API."""

    def __init__(self, cfg):
        self.url = cfg.get("url") or os.getenv("DEPOX_URL") or "http://127.0.0.1:8080"
        self.register_path = cfg.get("register_path", "/api/agents")
        self.unregister_path = cfg.get("unregister_path", "/api/agents")
        self.register_method = cfg.get("register_method", "POST").upper()
        self.unregister_method = cfg.get("unregister_method", "DELETE").upper()
        self.namespace = cfg.get("namespace")
        self.timeout = cfg.get("timeout", 5)
        token_env = cfg.get("token_env")
        self.token = os.getenv(token_env) if token_env else os.getenv("DEPOX_TOKEN")
        self.headers = dict(cfg.get("headers") or {})
        self.unregister_enabled = cfg.get("unregister", True)
        self.security = cfg.get("security", {})
        self.limits = cfg.get("limits", {})

    def payload(self, agent):
        return {
            "id": agent.id,
            "version": agent.version,
            "description": agent.description,
            "role": getattr(agent, "role", ""),
            "capability_tags": list(getattr(agent, "capability_tags", ())),
            "revision": agent.revision,
            "namespace": self.namespace,
            "children": list(agent.children),
            "tools": list(agent.tools),
            "required_context": list(agent.required),
            "optional_context": list(agent.optional),
            "input_schema": agent.contracts.get("input"),
            "output_schema": agent.contracts.get("output"),
            "params": agent.params,
            "steps": sorted(agent.steps),
            "allowed_tools": list(getattr(agent, "allowed_tools", ())),
            "source": getattr(agent, "source", "loomex"),
            "resources": getattr(agent, "resources", {}),
            "skill_dir": str(getattr(agent, "skill_dir", "")) if getattr(agent, "skill_dir", None) else None,
            "security": self.security,
            "limits": self.limits,
        }

    def _request(self, method, path, payload=None):
        url = self.url.rstrip("/") + "/" + path.lstrip("/")
        headers = {"Accept": "application/json", **self.headers}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if self.token:
            headers.setdefault("Authorization", f"Bearer {self.token}")
        req = request.Request(url, data=data, headers=headers, method=method)
        try:
            with request.urlopen(req, timeout=self.timeout) as response:
                if response.status < 200 or response.status >= 300:
                    raise LoomexError("depox_registration_failed",
                                      f"Depox returned HTTP {response.status}")
        except HTTPError as exc:
            raise LoomexError("depox_registration_failed",
                              f"Depox returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise LoomexError("depox_registration_failed",
                              f"Cannot connect to Depox at {self.url}: {exc}") from exc

    async def register(self, agent):
        await asyncio.to_thread(self._request, self.register_method,
                                self.register_path, self.payload(agent))

    async def unregister(self, agent):
        if not self.unregister_enabled:
            return
        path = self.unregister_path.rstrip("/")
        await asyncio.to_thread(self._request, self.unregister_method,
                                f"{path}/{quote(agent.id, safe='')}")


class ScriptDepoxRegistry:
    """Call a project script as a Depox registration adapter."""

    def __init__(self, adapter):
        self.register_handler = getattr(adapter, "register", adapter)
        self.unregister_handler = getattr(adapter, "unregister", None)

    async def register(self, agent):
        result = self.register_handler(agent)
        if inspect.isawaitable(result):
            await result

    async def unregister(self, agent):
        if self.unregister_handler is None:
            return
        result = self.unregister_handler(agent)
        if inspect.isawaitable(result):
            await result
