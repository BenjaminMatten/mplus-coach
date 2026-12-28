"""Active PII and secret redaction for logs, LLM inputs, and memory pipelines.

Supports two layers:
1. Deterministic local scrubber (always active; zero external dependencies) that
   masks emails, BattleTags, phone numbers, SSNs, payment cards, IPv4 addresses,
   OAuth/Bearer tokens, and API keys.
2. Optional Google Cloud Sensitive Data Protection / Cloud DLP
   (`DlpServiceClient.deidentify_content`) when `ENABLE_CLOUD_DLP=true` and
   `GOOGLE_CLOUD_PROJECT` are configured in enterprise GCP deployments.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("mplus_coach.pii_redaction")

_REDACTION_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "BATTLETAG",
        re.compile(r"\b[A-Za-z][A-Za-z0-9]{2,15}#[0-9]{4,7}\b"),
        "[REDACTED_BATTLETAG]",
    ),
    (
        "SSN",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "CREDIT_CARD",
        re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "PHONE",
        re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"),
        "[REDACTED_PHONE]",
    ),
    (
        "IPV4",
        re.compile(
            r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b"
        ),
        "[REDACTED_IP]",
    ),
    (
        "BEARER_TOKEN",
        re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9\-._~+/]+=*"),
        "[REDACTED_AUTH_HEADER]",
    ),
    (
        "API_KEY",
        re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,})\b"),
        "[REDACTED_API_KEY]",
    ),
    (
        "SECRET_ASSIGNMENT",
        re.compile(
            r"(?i)\b(WCL_CLIENT_SECRET|GOOGLE_API_KEY|ACCESS_TOKEN|PASSWORD|SECRET)\s*[:=]\s*['\"]?[^\s,'\"]+"
        ),
        r"\1=[REDACTED_SECRET]",
    ),
)

_SENSITIVE_FIELD_KEYS = frozenset({
    "authorization",
    "api_key",
    "client_secret",
    "password",
    "secret",
    "token",
    "access_token",
    "email",
    "phone",
    "ssn",
    "battletag",
})


def is_sensitive_key(key: str) -> bool:
  """Returns True when a field key name represents a secret or PII attribute."""
  return str(key).strip().lower() in _SENSITIVE_FIELD_KEYS


def deidentify_with_cloud_dlp(text: str, project_id: str) -> Optional[str]:
  """Calls Google Cloud DLP `deidentify_content` when enabled in GCP deployments."""
  if not text or not project_id:
    return None
  try:
    from google.cloud import dlp_v2  # type: ignore[import-untyped]
  except ImportError:
    return None

  client = dlp_v2.DlpServiceClient()
  parent = f"projects/{project_id}/locations/global"
  inspect_config = {
      "info_types": [
          {"name": "EMAIL_ADDRESS"},
          {"name": "PHONE_NUMBER"},
          {"name": "CREDIT_CARD_NUMBER"},
          {"name": "US_SOCIAL_SECURITY_NUMBER"},
          {"name": "IP_ADDRESS"},
      ]
  }
  deidentify_config = {
      "info_type_transformations": {
          "transformations": [
              {"primitive_transformation": {"replace_with_info_type_config": {}}}
          ]
      }
  }
  try:
    response = client.deidentify_content(
        request={
            "parent": parent,
            "inspect_config": inspect_config,
            "deidentify_config": deidentify_config,
            "item": {"value": text},
        }
    )
    return response.item.value
  except Exception as exc:  # pragma: no cover - depends on live GCP DLP IAM
    logger.warning(
        "Cloud DLP deidentify_content failed; using local deterministic redactor.",
        extra={"error_type": type(exc).__name__},
    )
    return None


def redact_pii_and_secrets(
    text: str,
    *,
    use_cloud_dlp: bool = False,
    gcp_project: str = "",
) -> str:
  """Scrubs PII and credentials from free-form text before logging, LLM calls, or memory writes."""
  if not text:
    return text

  scrubbed = text
  if use_cloud_dlp and gcp_project:
    dlp_result = deidentify_with_cloud_dlp(scrubbed, gcp_project)
    if dlp_result is not None:
      scrubbed = dlp_result

  for _label, pattern, replacement in _REDACTION_PATTERNS:
    scrubbed = pattern.sub(replacement, scrubbed)
  return scrubbed


def redact_payload(
    value: Any,
    *,
    use_cloud_dlp: bool = False,
    gcp_project: str = "",
) -> Any:
  """Recursively redacts PII and sensitive keys inside nested dicts/lists."""
  if isinstance(value, str):
    return redact_pii_and_secrets(
        value, use_cloud_dlp=use_cloud_dlp, gcp_project=gcp_project
    )
  if isinstance(value, dict):
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
      if str(key).strip().lower() in _SENSITIVE_FIELD_KEYS:
        cleaned[str(key)] = "[REDACTED]"
      else:
        cleaned[str(key)] = redact_payload(
            item, use_cloud_dlp=use_cloud_dlp, gcp_project=gcp_project
        )
    return cleaned
  if isinstance(value, list):
    return [
        redact_payload(item, use_cloud_dlp=use_cloud_dlp, gcp_project=gcp_project)
        for item in value
    ]
  if isinstance(value, tuple):
    return tuple(
        redact_payload(item, use_cloud_dlp=use_cloud_dlp, gcp_project=gcp_project)
        for item in value
    )
  return value
