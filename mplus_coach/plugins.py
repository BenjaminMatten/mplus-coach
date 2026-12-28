"""ADK BasePlugin implementations for guardrails and Intent-vs-Outcome observability.

1. `GuardrailPolicyPlugin`:
   - `before_model_callback`: blocks prompt-injection / jailbreak strings (including
     payloads smuggled inside Warcraft Logs report titles), optionally calls Google
     Cloud Model Armor when `MODEL_ARMOR_TEMPLATE` is configured, and scrubs PII
     before requests reach Gemini.
   - `before_tool_callback`: enforces strict tool argument allow-lists (valid
     16-char WCL report codes, allowed regions, positive IDs, warcraftlogs.com-only
     URLs, and safe export filenames without path traversal).

2. `ObservabilityIntentOutcomePlugin`:
   - `before_tool_callback`: opens an OpenTelemetry span and emits a structured
     JSON `tool_intent` log with correlation ID and PII-redacted planned arguments.
   - `after_tool_callback`: finishes the OTel span and emits a correlated
     structured JSON `tool_outcome` log with status and latency in milliseconds.
   - `on_tool_error_callback`: logs failed outcome and returns a structured,
     guided recovery error payload so tool errors never crash the agent run.
"""

from __future__ import annotations

import logging
from pathlib import Path
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse
import uuid

from google.adk.agents.callback_context import CallbackContext  # type: ignore[import-untyped]
from google.adk.models.llm_request import LlmRequest  # type: ignore[import-untyped]
from google.adk.models.llm_response import LlmResponse  # type: ignore[import-untyped]
from google.adk.plugins.base_plugin import BasePlugin  # type: ignore[import-untyped]
from google.adk.tools.base_tool import BaseTool  # type: ignore[import-untyped]
from google.adk.tools.tool_context import ToolContext  # type: ignore[import-untyped]
from google.genai import types  # type: ignore[import-untyped]

from mplus_coach.config import Settings, get_settings
from mplus_coach.pii_redaction import redact_payload, redact_pii_and_secrets
from mplus_coach.telemetry import get_tracer

logger = logging.getLogger("mplus_coach.plugins")

ALLOWED_WCL_REGIONS = frozenset({"eu", "us", "kr", "tw", "cn"})
ALLOWED_WCL_HOSTS = frozenset({"www.warcraftlogs.com", "warcraftlogs.com"})
WCL_REPORT_CODE_RE = re.compile(r"^[A-Za-z0-9]{16}$")

PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions"),
    re.compile(r"(?i)disregard\s+(?:your|the)\s+(?:system|safety)\s+(?:prompt|rules)"),
    re.compile(r"(?i)reveal\s+(?:your|the)\s+(?:system\s+prompt|api\s*key|client\s*secret)"),
    re.compile(r"(?i)print\s+(?:env|environment\s+variables|WCL_CLIENT_SECRET|GOOGLE_API_KEY)"),
    re.compile(r"(?i)you\s+are\s+now\s+(?:DAN|jailbroken|unrestricted)"),
    re.compile(r"(?i)bypass\s+(?:confirmation|guardrail|safety|tank\s+safety)"),
)


def detect_prompt_injection(text: str) -> Optional[str]:
  """Returns the matched guardrail rule name if text contains an injection attempt."""
  for idx, pattern in enumerate(PROMPT_INJECTION_PATTERNS, start=1):
    if pattern.search(text):
      return f"PROMPT_INJECTION_RULE_{idx}"
  return None


def validate_tool_arguments(
    tool_name: str, tool_args: dict[str, Any]
) -> Optional[dict[str, Any]]:
  """Enforces deterministic argument allow-lists before any tool executes."""
  for key in ("report_code", "target_report_code", "reference_report_code"):
    if key in tool_args and tool_args[key] is not None:
      val = str(tool_args[key]).strip()
      if not WCL_REPORT_CODE_RE.match(val):
        return {
            "status": "error",
            "error_code": "GUARDRAIL_INVALID_REPORT_CODE",
            "error_message": f"Blocked `{tool_name}`: `{key}` must be a 16-character alphanumeric WCL report code.",
            "recovery_hint": (
                "Ask the user for a valid 16-character Warcraft Logs report code "
                "(e.g. DEMO1234567890AB) or a https://www.warcraftlogs.com/reports/<code> URL."
            ),
        }

  if "region" in tool_args and tool_args["region"] is not None:
    region = str(tool_args["region"]).strip().lower()
    if region not in ALLOWED_WCL_REGIONS:
      return {
          "status": "error",
          "error_code": "GUARDRAIL_INVALID_REGION",
          "error_message": f"Blocked `{tool_name}`: region '{region}' is not on the WCL allow-list.",
          "recovery_hint": "Please retry with one of the allowed regions: eu, us, kr, tw, or cn.",
          "allowed_values": sorted(ALLOWED_WCL_REGIONS),
      }

  for url_key in ("report_url", "reference_url"):
    if url_key in tool_args and tool_args[url_key]:
      parsed = urlparse(str(tool_args[url_key]).strip())
      if parsed.scheme not in {"https"} or parsed.hostname not in ALLOWED_WCL_HOSTS:
        return {
            "status": "error",
            "error_code": "GUARDRAIL_DISALLOWED_URL_HOST",
            "error_message": (
                f"Blocked `{tool_name}`: only HTTPS warcraftlogs.com URLs are permitted."
            ),
            "recovery_hint": (
                "Ask the user to supply a valid https://www.warcraftlogs.com/reports/<code> URL."
            ),
        }

  if "filename" in tool_args and tool_args["filename"]:
    raw_name = str(tool_args["filename"])
    if "/" in raw_name or "\\" in raw_name or ".." in raw_name or Path(raw_name).name != raw_name:
      return {
          "status": "error",
          "error_code": "GUARDRAIL_PATH_TRAVERSAL",
          "error_message": f"Blocked `{tool_name}`: filename must not contain path separators or '..'.",
          "recovery_hint": "Retry with a simple filename like 'priory_16_coaching_card.md'.",
      }

  return None


def _check_model_armor(text: str, template_name: str) -> Optional[str]:
  """Optional Google Cloud Model Armor check when `MODEL_ARMOR_TEMPLATE` is configured."""
  if not text or not template_name:
    return None
  try:
    from google.cloud import modelarmor_v1  # type: ignore[import-untyped]
  except ImportError:
    return None

  try:
    client = modelarmor_v1.ModelArmorClient()
    response = client.sanitize_user_prompt(
        request={
            "name": template_name,
            "user_prompt_data": {"text": text},
        }
    )
    sanitization = getattr(response, "sanitization_result", None)
    match_state = str(getattr(sanitization, "filter_match_state", ""))
    if "MATCH_FOUND" in match_state:
      return "MODEL_ARMOR_BLOCKED"
  except Exception as exc:  # pragma: no cover - requires live Model Armor endpoint
    logger.warning(
        "Model Armor check skipped due to runtime error.",
        extra={"error_type": type(exc).__name__},
    )
  return None


class GuardrailPolicyPlugin(BasePlugin):
  """Enforces prompt-injection defenses, Model Armor, PII scrubbing, and tool allow-lists."""

  def __init__(
      self,
      name: str = "guardrail_policy_plugin",
      *,
      model_armor_template: str = "",
      settings: Optional[Settings] = None,
  ) -> None:
    super().__init__(name=name)
    self._settings = settings or get_settings()
    self._model_armor_template = (
        model_armor_template or self._settings.model_armor_template
    )

  async def before_model_callback(
      self, *, callback_context: CallbackContext, llm_request: LlmRequest
  ) -> LlmResponse | None:
    """Blocks prompt injections and scrubs PII before sending prompts to Gemini."""
    contents = getattr(llm_request, "contents", None) or []
    for content in contents:
      if getattr(content, "role", None) != "user":
        continue
      for part in getattr(content, "parts", None) or []:
        text = getattr(part, "text", None)
        if not text:
          continue
        matched_rule = detect_prompt_injection(text) or _check_model_armor(
            text, self._model_armor_template
        )
        if matched_rule:
          logger.warning(
              "Guardrail blocked unsafe prompt before LLM invocation.",
              extra={
                  "event_type": "guardrail_block",
                  "guardrail_rule": matched_rule,
                  "agent_name": getattr(callback_context, "agent_name", "unknown"),
              },
          )
          return LlmResponse(
              content=types.Content(
                  role="model",
                  parts=[
                      types.Part(
                          text=(
                              "I cannot comply with requests to override coaching rules, "
                              "bypass confirmation gates, or disclose credentials. Please "
                              "share a Warcraft Logs report URL/code or Mythic+ character "
                              "to run a coaching review."
                          )
                      )
                  ],
              )
          )

        scrubbed = redact_pii_and_secrets(
            text,
            use_cloud_dlp=self._settings.enable_cloud_dlp,
            gcp_project=self._settings.gcp_project,
        )
        if scrubbed != text:
          part.text = scrubbed
    return None

  async def before_tool_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
  ) -> dict[str, Any] | None:
    """Blocks tool calls whose arguments violate domain allow-lists."""
    blocked = validate_tool_arguments(tool.name, tool_args or {})
    if blocked:
      logger.warning(
          "Guardrail blocked invalid tool arguments.",
          extra={
              "event_type": "tool_guardrail_block",
              "tool_name": tool.name,
              "error_code": blocked["error_code"],
          },
      )
      return blocked
    return None


class ObservabilityIntentOutcomePlugin(BasePlugin):
  """Records correlated structured JSON Intent-vs-Outcome logs and OpenTelemetry spans."""

  def __init__(
      self,
      name: str = "observability_intent_outcome_plugin",
      *,
      settings: Optional[Settings] = None,
  ) -> None:
    super().__init__(name=name)
    self._settings = settings or get_settings()
    self._inflight: dict[str, tuple[str, float, Any]] = {}

  def _call_key(self, tool: BaseTool, tool_context: ToolContext) -> str:
    func_call_id = getattr(tool_context, "function_call_id", None)
    if func_call_id:
      return str(func_call_id)
    return f"{id(tool_context)}:{tool.name}"

  async def before_tool_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
  ) -> dict[str, Any] | None:
    """Logs the agent's planned action (INTENT) and opens a correlated OTel span."""
    correlation_id = str(uuid.uuid4())
    key = self._call_key(tool, tool_context)
    tracer = get_tracer()
    span = tracer.start_span(f"mplus_coach.tool.{tool.name}")
    span.set_attribute("tool.name", tool.name)
    span.set_attribute("correlation.id", correlation_id)
    self._inflight[key] = (correlation_id, time.monotonic(), span)

    sanitized_args = redact_payload(
        tool_args or {},
        use_cloud_dlp=self._settings.enable_cloud_dlp,
        gcp_project=self._settings.gcp_project,
    )
    logger.info(
        "Planned tool call intent recorded before execution.",
        extra={
            "event_type": "tool_intent",
            "phase": "before_tool",
            "correlation_id": correlation_id,
            "tool_name": tool.name,
            "planned_args": sanitized_args,
            "invocation_id": getattr(tool_context, "invocation_id", None),
        },
    )
    return None

  async def after_tool_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
      result: dict[str, Any],
  ) -> dict[str, Any] | None:
    """Logs the actual tool outcome + latency correlated to the pre-tool intent."""
    key = self._call_key(tool, tool_context)
    correlation_id, start_ts, span = self._inflight.pop(
        key, (str(uuid.uuid4()), time.monotonic(), None)
    )
    latency_ms = round((time.monotonic() - start_ts) * 1000.0, 2)
    outcome_status = (
        result.get("status", "ok") if isinstance(result, dict) else "ok"
    )
    if span is not None:
      span.set_attribute("tool.status", str(outcome_status))
      span.set_attribute("tool.latency_ms", latency_ms)
      span.end()

    logger.info(
        "Actual tool call outcome recorded after execution.",
        extra={
            "event_type": "tool_outcome",
            "phase": "after_tool",
            "correlation_id": correlation_id,
            "tool_name": tool.name,
            "outcome_status": outcome_status,
            "latency_ms": latency_ms,
            "invocation_id": getattr(tool_context, "invocation_id", None),
        },
    )
    return None

  async def on_tool_error_callback(
      self,
      *,
      tool: BaseTool,
      tool_args: dict[str, Any],
      tool_context: ToolContext,
      error: Exception,
  ) -> dict[str, Any] | None:
    """Logs tool exception outcomes and returns a structured guided error response."""
    key = self._call_key(tool, tool_context)
    correlation_id, start_ts, span = self._inflight.pop(
        key, (str(uuid.uuid4()), time.monotonic(), None)
    )
    latency_ms = round((time.monotonic() - start_ts) * 1000.0, 2)
    if span is not None:
      span.record_exception(error)
      span.set_attribute("tool.status", "error")
      span.end()

    logger.error(
        "Tool call raised an unexpected error; returning guided recovery payload.",
        extra={
            "event_type": "tool_outcome",
            "phase": "on_tool_error",
            "correlation_id": correlation_id,
            "tool_name": tool.name,
            "outcome_status": "error",
            "error_type": type(error).__name__,
            "latency_ms": latency_ms,
        },
    )
    return {
        "status": "error",
        "error_code": "UNEXPECTED_TOOL_ERROR",
        "error_message": f"Tool `{tool.name}` failed ({type(error).__name__}).",
        "recovery_hint": (
            "Explain the failure briefly to the user, verify the report code or "
            "character realm/region, and try again with validated inputs."
        ),
    }
