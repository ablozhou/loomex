"""Optional lifecycle plugins and OpenTelemetry integration."""

import inspect

from .errors import LoomexError


class PluginManager:
    """Invoke plugin lifecycle hooks without making plugins core dependencies."""

    def __init__(self, plugins=None):
        self.plugins = list(plugins or [])
        self._started = False

    async def start(self):
        if self._started:
            return
        for plugin in self.plugins:
            method = getattr(plugin, "on_start", None)
            if method is not None:
                result = method()
                if inspect.isawaitable(result):
                    await result
        self._started = True

    def event(self, event):
        for plugin in self.plugins:
            method = getattr(plugin, "on_event", None)
            if method is not None:
                method(dict(event))

    async def run_complete(self, summary):
        for plugin in self.plugins:
            method = getattr(plugin, "on_run_complete", None)
            if method is not None:
                result = method(dict(summary))
                if inspect.isawaitable(result):
                    await result

    async def shutdown(self):
        if not self._started:
            return
        for plugin in reversed(self.plugins):
            method = getattr(plugin, "on_shutdown", None)
            if method is not None:
                result = method()
                if inspect.isawaitable(result):
                    await result
        self._started = False


class OpenTelemetryPlugin:
    """Create spans for Loom runs and lifecycle events."""

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.enabled = self.cfg.get("enabled", True)
        self.service_name = self.cfg.get("service_name", "loomex")
        self.exporter = self.cfg.get("exporter", "otlp")
        self.tracer = None
        self.provider = None
        self._spans = {}

    def on_start(self):
        if not self.enabled:
            return
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource, SERVICE_NAME
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.trace import Status, StatusCode
        except ImportError as exc:
            raise LoomexError(
                "missing_optional_dependency",
                "OpenTelemetry support requires loomex[otel]",
            ) from exc

        resource = Resource.create({SERVICE_NAME: self.service_name})
        self.provider = TracerProvider(resource=resource)

        if self.exporter == "otlp":
            try:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                from opentelemetry.sdk.trace.export import BatchSpanProcessor
            except ImportError as exc:
                raise LoomexError(
                    "missing_optional_dependency",
                    "The OTLP exporter requires loomex[otel]",
                ) from exc
            self.provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
                endpoint=self.cfg.get("endpoint"),
            )))
        elif self.exporter == "console":
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor, ConsoleSpanExporter
            self.provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        else:
            raise LoomexError("invalid_input", f"Unknown telemetry exporter: {self.exporter}")

        trace.set_tracer_provider(self.provider)
        self.tracer = trace.get_tracer("loomex")
        self.Status = Status
        self.StatusCode = StatusCode

    def on_event(self, event):
        if not self.enabled or self.tracer is None:
            return
        name = event["event"]
        trace_id = event["trace_id"]
        if name in {"enter", "run_start"}:
            attributes = {
                "loomex.trace_id": trace_id,
                "loomex.agent_id": event.get("agent"),
                "loomex.session_id": event.get("session_id"),
            }
            span = self.tracer.start_span(
                f"loomex.agent.{event.get('agent', 'run')}" if name == "enter"
                else "loomex.run",
                attributes={k: v for k, v in attributes.items() if v is not None},
            )
            key = (trace_id, event.get("depth", -1), event.get("agent"))
            self._spans[key] = span
        elif name in {"return", "run_complete", "run_error"}:
            key = (trace_id, event.get("depth", -1), event.get("agent"))
            span = self._spans.pop(key, None)
            if span is not None:
                if name == "run_error":
                    span.set_status(self.Status(self.StatusCode.ERROR, event.get("error", "")))
                span.end()

    def on_run_complete(self, summary):
        if not self.enabled or self.tracer is None:
            return
        trace_id = summary["trace_id"]
        key = (trace_id, -1, summary.get("agent_id"))
        span = self._spans.pop(key, None)
        if span is not None:
            if summary["status"] == "error":
                span.set_status(self.Status(self.StatusCode.ERROR, summary.get("error", "")))
            span.end()

    def on_shutdown(self):
        if self.provider is not None:
            self.provider.shutdown()
