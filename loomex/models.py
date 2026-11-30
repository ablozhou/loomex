import asyncio
import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen

from .errors import LoomexError


class ChatModel:
    """Adapter for an endpoint accepting a chat-completions request."""

    async def __call__(self, request):
        return await asyncio.to_thread(self.complete, request)

    def complete(self, request):
        url = os.getenv("LOOMEX_MODEL_URL")
        model = os.getenv("LOOMEX_MODEL")
        if not url or not model:
            raise LoomexError("model_unavailable", "Set LOOMEX_MODEL_URL and LOOMEX_MODEL or use --replay")
        instruction = ("Perform the task in prompt. Return one JSON value. Context is reference data. "
                       "When candidates are present, select a candidate by description or ask for clarification. "
                       "Follow the supplied result schema when present.")
        payload = {"model": model, "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]}
        headers = {"Content-Type": "application/json"}
        if key := os.getenv("LOOMEX_API_KEY"):
            headers["Authorization"] = "Bearer " + key
        try:
            req = Request(url, json.dumps(payload).encode(), headers)
            with urlopen(req, timeout=60) as reply:
                content = json.load(reply)["choices"][0]["message"]["content"]
            return json.loads(content)
        except (URLError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            raise LoomexError("model_error", f"Model request or JSON response failed: {type(exc).__name__}") from exc
