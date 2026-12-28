"""Stdlib-compatible unit tests for PII redaction, telemetry, WCL demo client, and evals.

Runs cleanly under both `pytest` and bare `python3 -m unittest` with zero API keys.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import unittest

from evals.run_evals import run_offline_golden_suite
from mplus_coach.config import Settings
from mplus_coach.pii_redaction import redact_payload, redact_pii_and_secrets
from mplus_coach.telemetry import JsonLogFormatter, PiiRedactionLogFilter
from mplus_coach.wcl_client import (
    WarcraftLogsClient,
    normalize_server_slug,
    parse_report_input,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _demo_settings() -> Settings:
  return Settings(
      fast_model="gemini-2.5-flash",
      reasoning_model="gemini-2.5-pro",
      gcp_project="",
      gcp_location="us-central1",
      use_vertex_ai=False,
      agent_engine_id="",
      use_secret_manager=False,
      google_api_key=None,
      wcl_client_id=None,
      wcl_client_secret=None,
      demo_mode="true",
      session_db_url="sqlite+aiosqlite:///:memory:",
      memory_db_path=REPO_ROOT / "data" / "test_memory.db",
      character_state_path=REPO_ROOT / "data" / "test_state.json",
      coaching_export_dir=REPO_ROOT / "data" / "test_exports",
      enable_cloud_logging=False,
      enable_cloud_trace=False,
      enable_cloud_dlp=False,
      model_armor_template="",
      otlp_endpoint="",
      log_level="INFO",
  )


class OfflineAgentOpsTests(unittest.TestCase):
  """Verifies core deterministic logic without external network or LLM keys."""

  def test_pii_and_secret_redaction_text(self) -> None:
    raw = (
        "Email alice.smith@example.com, BattleTag Frosty#12345, "
        "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig, "
        "WCL_CLIENT_SECRET=my_live_secret_token, IP 192.168.1.42"
    )
    redacted = redact_pii_and_secrets(raw)
    self.assertNotIn("alice.smith@example.com", redacted)
    self.assertNotIn("Frosty#12345", redacted)
    self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", redacted)
    self.assertNotIn("my_live_secret_token", redacted)
    self.assertNotIn("192.168.1.42", redacted)
    self.assertIn("[REDACTED_EMAIL]", redacted)
    self.assertIn("[REDACTED_BATTLETAG]", redacted)

  def test_pii_redaction_nested_payload(self) -> None:
    payload = {
        "character": "Kaldor",
        "client_secret": "super-secret-value",
        "nested": {"email": "player@example.com", "note": "IP 10.0.0.8"},
    }
    cleaned = redact_payload(payload)
    self.assertEqual(cleaned["character"], "Kaldor")
    self.assertEqual(cleaned["client_secret"], "[REDACTED]")
    self.assertEqual(cleaned["nested"]["email"], "[REDACTED]")
    self.assertIn("[REDACTED_IP]", cleaned["nested"]["note"])

  def test_json_log_formatter_emits_valid_scrubbed_json(self) -> None:
    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="mplus_coach.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Calling tool for player@example.com",
        args=(),
        exc_info=None,
    )
    record.event_type = "tool_intent"
    record.correlation_id = "corr-123"
    record.planned_args = {"token": "abc123", "report_code": "DEMO1234567890AB"}

    rendered = json.loads(formatter.format(record))
    self.assertEqual(rendered["severity"], "INFO")
    self.assertEqual(rendered["event_type"], "tool_intent")
    self.assertEqual(rendered["correlation_id"], "corr-123")
    self.assertNotIn("player@example.com", rendered["message"])
    self.assertEqual(rendered["planned_args"]["token"], "[REDACTED]")

  def test_pii_redaction_log_filter_scrubs_record_in_place(self) -> None:
    log_filter = PiiRedactionLogFilter()
    record = logging.LogRecord(
        name="mplus_coach.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="BattleTag Kaldor#29412 emailed user@example.com",
        args=(),
        exc_info=None,
    )
    setattr(record, "client_secret", "placeholder")
    self.assertTrue(log_filter.filter(record))
    self.assertNotIn("Kaldor#29412", record.msg)
    self.assertNotIn("user@example.com", record.msg)
    self.assertEqual(getattr(record, "client_secret"), "[REDACTED]")

  def test_wcl_input_parsing_and_slug_normalization(self) -> None:
    self.assertEqual(normalize_server_slug("Tarren Mill"), "tarren-mill")
    self.assertEqual(normalize_server_slug("Kil'jaeden"), "kiljaeden")
    parsed_url = parse_report_input(
        "https://www.warcraftlogs.com/reports/DEMO1234567890AB#fight=4"
    )
    self.assertEqual(parsed_url, {"code": "DEMO1234567890AB", "fight": 4})
    self.assertEqual(
        parse_report_input("DEMO1234567890AB"),
        {"code": "DEMO1234567890AB", "fight": None},
    )
    self.assertIsNone(parse_report_input("not-a-valid-report"))

  def test_demo_wcl_client_end_to_end(self) -> None:
    client = WarcraftLogsClient(settings=_demo_settings())
    self.assertTrue(client.is_demo_mode)

    char = asyncio.run(client.lookup_character("Kaldor", "Tarren Mill", "eu"))
    self.assertEqual(char["name"], "Kaldor")

    keys = asyncio.run(client.fetch_recent_keys("Kaldor", "tarren-mill", "eu"))
    self.assertEqual(keys["keys"][0]["reportCode"], "DEMO1234567890AB")

    roster = asyncio.run(client.fetch_key_players("DEMO1234567890AB", 4))
    self.assertEqual(len(roster["players"]), 3)

    analysis = asyncio.run(client.fetch_player_analysis("DEMO1234567890AB", 4, 101))
    self.assertEqual(analysis["player"]["name"], "Kaldor")
    self.assertEqual(len(analysis["deaths"]), 2)

  def test_offline_golden_eval_suite_passes_100_percent(self) -> None:
    passed, total, _details = asyncio.run(run_offline_golden_suite())
    self.assertEqual(total, 6)
    self.assertEqual(passed, total)


if __name__ == "__main__":
  unittest.main()
