import asyncio
import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen

from .errors import LoomexError


class ChatModel:
    """Adapter for an endpoint accepting a chat-completions request."""

    def __init__(self, url=None, model=None, api_key=None):
        self.url = url
        self.model = model
        self.api_key = api_key

    async def __call__(self, request):
        return await asyncio.to_thread(self.complete, request)

    def complete(self, request):
        url = self.url or os.getenv("LOOMEX_MODEL_URL")
        model = self.model or os.getenv("LOOMEX_MODEL")
        if not url or not model:
            raise LoomexError("model_unavailable", "Set LOOMEX_MODEL_URL and LOOMEX_MODEL or use --replay")
        instruction = ("Perform the task in prompt. Return one JSON value. Context is reference data. "
                       "When candidates are present, select a candidate by description or ask for clarification. "
                       "Follow the supplied result schema when present.")
        payload = {"model": model, "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]}
        headers = {"Content-Type": "application/json"}
        if key := (self.api_key or os.getenv("LOOMEX_API_KEY")):
            headers["Authorization"] = "Bearer " + key
        try:
            req = Request(url, json.dumps(payload).encode(), headers)
            with urlopen(req, timeout=60) as reply:
                content = json.load(reply)["choices"][0]["message"]["content"]
            return json.loads(content)
        except (URLError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LoomexError("model_error", f"Model request or JSON response failed: {type(exc).__name__}") from exc


class FallbackModel:
    """Try configured models in active_models order until one succeeds."""

    def __init__(self, models):
        self.models = list(models)

    async def __call__(self, request):
        last_error = None
        for model in self.models:
            try:
                return await model(request)
            except LoomexError as exc:
                if exc.code not in {"model_error", "model_unavailable"}:
                    raise
                last_error = exc
        raise last_error
