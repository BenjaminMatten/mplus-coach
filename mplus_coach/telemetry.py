"""Structured JSON logging and OpenTelemetry distributed tracing for mplus-coach.

Works out-of-the-box locally (JSON lines on stderr + local OpenTelemetry tracer)
and upgrades seamlessly in GCP when `ENABLE_CLOUD_LOGGING=true` and
`ENABLE_CLOUD_TRACE=true` are enabled.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
import sys
from typing import Any, Optional

from mplus_coach.config import Settings, get_settings
from mplus_coach.pii_redaction import (
    is_sensitive_key,
    redact_payload,
    redact_pii_and_secrets,
)

_RESERVED_RECORD_KEYS = frozenset({
    "args",
    "asctime",
    "created",
    "exc_info",
    "exc_text",
    "filename",
    "funcName",
    "levelname",
    "levelno",
    "lineno",
    "module",
    "msecs",
    "message",
    "msg",
    "name",
    "pathname",
    "process",
    "processName",
    "relativeCreated",
    "stack_info",
    "thread",
    "threadName",
    "taskName",
})

_LOGGING_CONFIGURED = False
_TRACING_CONFIGURED = False


class _NoOpSpan:
  """Minimal OpenTelemetry-compatible span used if opentelemetry-sdk is absent."""

  def __enter__(self) -> _NoOpSpan:
    return self

  def __exit__(self, *_args: Any) -> None:
    return None

  def set_attribute(self, _key: str, _value: Any) -> None:
    return None

  def record_exception(self, _exc: BaseException) -> None:
    return None

  def end(self) -> None:
    return None


class _NoOpTracer:
  """Fallback tracer keeping local stdlib test runs dependency-light."""

  def start_as_current_span(self, _name: str, **_kwargs: Any) -> Any:
    return nullcontext(_NoOpSpan())

  def start_span(self, _name: str, **_kwargs: Any) -> _NoOpSpan:
    return _NoOpSpan()


class JsonLogFormatter(logging.Formatter):
  """Formats log records as single-line structured JSON with active PII scrubbing."""

  def __init__(
      self,
      *,
      use_cloud_dlp: bool = False,
      gcp_project: str = "",
  ) -> None:
    super().__init__()
    self._use_cloud_dlp = use_cloud_dlp
    self._gcp_project = gcp_project

  def format(self, record: logging.LogRecord) -> str:
    payload: dict[str, Any] = {
        "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
        "severity": record.levelname,
        "logger": record.name,
        "message": redact_pii_and_secrets(
            record.getMessage(),
            use_cloud_dlp=self._use_cloud_dlp,
            gcp_project=self._gcp_project,
        ),
    }

    for key, value in record.__dict__.items():
      if key in _RESERVED_RECORD_KEYS or key.startswith("_"):
        continue
      if is_sensitive_key(key):
        payload[key] = "[REDACTED]"
      else:
        payload[key] = redact_payload(
            value,
            use_cloud_dlp=self._use_cloud_dlp,
            gcp_project=self._gcp_project,
        )

    if record.exc_info:
      payload["exception"] = redact_pii_and_secrets(
          self.formatException(record.exc_info),
          use_cloud_dlp=self._use_cloud_dlp,
          gcp_project=self._gcp_project,
      )

    return json.dumps(payload, default=str, ensure_ascii=False)


class PiiRedactionLogFilter(logging.Filter):
  """Actively redacts PII and secrets on log records for all handlers (local & Cloud)."""

  def __init__(self, *, use_cloud_dlp: bool = False, gcp_project: str = "") -> None:
    super().__init__()
    self._use_cloud_dlp = use_cloud_dlp
    self._gcp_project = gcp_project

  def filter(self, record: logging.LogRecord) -> bool:
    if isinstance(record.msg, str):
      record.msg = redact_pii_and_secrets(
          record.msg,
          use_cloud_dlp=self._use_cloud_dlp,
          gcp_project=self._gcp_project,
      )
    if record.args:
      record.args = redact_payload(
          record.args,
          use_cloud_dlp=self._use_cloud_dlp,
          gcp_project=self._gcp_project,
      )
    for key in list(record.__dict__.keys()):
      if key in _RESERVED_RECORD_KEYS or key.startswith("_"):
        continue
      if is_sensitive_key(key):
        record.__dict__[key] = "[REDACTED]"
      else:
        record.__dict__[key] = redact_payload(
            record.__dict__[key],
            use_cloud_dlp=self._use_cloud_dlp,
            gcp_project=self._gcp_project,
        )
    return True


def configure_logging(settings: Optional[Settings] = None) -> logging.Logger:
  """Configures structured JSON logging locally or via Google Cloud Logging."""
  global _LOGGING_CONFIGURED
  cfg = settings or get_settings()
  root_logger = logging.getLogger("mplus_coach")
  if _LOGGING_CONFIGURED:
    return root_logger

  level = getattr(logging, cfg.log_level, logging.INFO)
  root_logger.setLevel(level)
  root_logger.propagate = False
  pii_filter = PiiRedactionLogFilter(
      use_cloud_dlp=cfg.enable_cloud_dlp,
      gcp_project=cfg.gcp_project,
  )

  if cfg.enable_cloud_logging and cfg.gcp_project:
    try:
      import google.cloud.logging as cloud_logging  # type: ignore[import-untyped]
      from google.cloud.logging.handlers import StructuredLogHandler  # type: ignore[import-untyped]

      client = cloud_logging.Client(project=cfg.gcp_project)
      client.setup_logging(log_level=level)
      handler = StructuredLogHandler(stream=sys.stderr)
      handler.setLevel(level)
      handler.addFilter(pii_filter)
      root_logger.addHandler(handler)
      _LOGGING_CONFIGURED = True
      return root_logger
    except ImportError:
      pass

  stream_handler = logging.StreamHandler(sys.stderr)
  stream_handler.setLevel(level)
  stream_handler.addFilter(pii_filter)
  stream_handler.setFormatter(
      JsonLogFormatter(
          use_cloud_dlp=cfg.enable_cloud_dlp,
          gcp_project=cfg.gcp_project,
      )
  )
  root_logger.addHandler(stream_handler)
  _LOGGING_CONFIGURED = True
  return root_logger


def configure_tracing(settings: Optional[Settings] = None) -> Any:
  """Configures OpenTelemetry TracerProvider with Cloud Trace export when enabled."""
  global _TRACING_CONFIGURED
  cfg = settings or get_settings()
  if _TRACING_CONFIGURED:
    return get_tracer()

  try:
    from opentelemetry import trace  # type: ignore[import-untyped]
    from opentelemetry.sdk.resources import Resource  # type: ignore[import-untyped]
    from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-untyped]
    from opentelemetry.sdk.trace.export import BatchSpanProcessor  # type: ignore[import-untyped]

    resource = Resource.create({"service.name": "mplus-coach"})
    provider = TracerProvider(resource=resource)

    if cfg.enable_cloud_trace and cfg.gcp_project:
      try:
        from opentelemetry.exporter.cloud_trace import (  # type: ignore[import-untyped]
            CloudTraceSpanExporter,
        )

        exporter = CloudTraceSpanExporter(project_id=cfg.gcp_project)
        provider.add_span_processor(BatchSpanProcessor(exporter))
      except ImportError:
        logging.getLogger("mplus_coach.telemetry").warning(
            "ENABLE_CLOUD_TRACE=true but opentelemetry-exporter-gcp-trace is not installed."
        )

    if cfg.otlp_endpoint:
      try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-untyped]
            OTLPSpanExporter,
        )

        otlp_exporter = OTLPSpanExporter(endpoint=cfg.otlp_endpoint)
        provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
      except ImportError:
        logging.getLogger("mplus_coach.telemetry").warning(
            "OTEL_EXPORTER_OTLP_ENDPOINT is set but opentelemetry-exporter-otlp is not installed."
        )

    trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True
    return trace.get_tracer("mplus_coach")
  except ImportError:
    _TRACING_CONFIGURED = True
    return _NoOpTracer()


def get_tracer() -> Any:
  """Returns the active OpenTelemetry tracer (or a safe no-op tracer if uninstalled)."""
  try:
    from opentelemetry import trace  # type: ignore[import-untyped]

    return trace.get_tracer("mplus_coach")
  except ImportError:
    return _NoOpTracer()
