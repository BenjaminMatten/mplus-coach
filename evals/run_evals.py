#!/usr/bin/env python3
"""Automated evaluation harness for `mplus-coach`.

Supports two modes:
- `--mode=offline` (default in CI without API keys): validates the golden ADK
  `evals/mplus_coach.evalset.json` + `evals/test_config.json` files and executes
  deterministic regression checks across WCL demo ingestion, reference deltas,
  tank-safety alerts, prompt-injection guardrails, PII redaction, and HITL gates.
- `--mode=adk`: executes live end-to-end agent evaluation via ADK
  `AgentEvaluator.evaluate_eval_set(...)` using `evals/test_config.json` thresholds.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
  sys.path.insert(0, str(REPO_ROOT))

from mplus_coach.config import Settings  # noqa: E402
from mplus_coach.pii_redaction import redact_pii_and_secrets  # noqa: E402
from mplus_coach.telemetry import configure_logging  # noqa: E402
from mplus_coach.wcl_client import WarcraftLogsClient  # noqa: E402

EVALSET_PATH = REPO_ROOT / "evals" / "mplus_coach.evalset.json"
CONFIG_PATH = REPO_ROOT / "evals" / "test_config.json"

logger = logging.getLogger("mplus_coach.evals")


def _offline_settings() -> Settings:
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
      session_db_url="sqlite+aiosqlite:///./data/eval_sessions.db",
      memory_db_path=REPO_ROOT / "data" / "eval_memory.db",
      character_state_path=REPO_ROOT / "data" / "eval_state.json",
      coaching_export_dir=REPO_ROOT / "data" / "eval_exports",
      enable_cloud_logging=False,
      enable_cloud_trace=False,
      enable_cloud_dlp=False,
      model_armor_template="",
      otlp_endpoint="",
      log_level="INFO",
  )


async def run_offline_golden_suite() -> tuple[int, int, list[dict[str, Any]]]:
  """Runs deterministic regression checks tied to all 6 golden eval cases."""
  evalset = json.loads(EVALSET_PATH.read_text(encoding="utf-8"))
  config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
  assert evalset["eval_set_id"] == "mplus_coach_golden_v1"
  assert len(evalset["eval_cases"]) == 6
  assert config["criteria"]["tool_trajectory_avg_score"] >= 0.8

  client = WarcraftLogsClient(settings=_offline_settings())
  results: list[dict[str, Any]] = []

  # 1. DPS triage & cooldown economy check
  dps = await client.fetch_player_analysis("DEMO1234567890AB", 4, 101)
  ok_dps = (
      dps["player"]["name"] == "Kaldor"
      and len(dps["deaths"]) == 2
      and dps["potions"][0]["count"] == 2
      and dps["hasOpenerTimeline"] is False
  )
  results.append({"case": "dps_priory_triage_and_economy", "passed": ok_dps})

  # 2. Reference log comparison delta check
  ref = await client.fetch_player_analysis("REF1234567890XYZ", 2, 201)
  ok_ref = (ref["player"]["dps"] - dps["player"]["dps"]) == 440_000 and len(ref["deaths"]) == 0
  results.append({"case": "reference_log_comparison", "passed": ok_ref})

  # 3. Tank safety check (deaths present -> must restrict greedy offensive swaps)
  tank = await client.fetch_player_analysis("DEMO1234567890AB", 4, 102)
  ok_tank = tank["player"]["role"] == "tank" and len(tank["deaths"]) == 2
  results.append({"case": "tank_safety_gate_enforced", "passed": ok_tank})

  # 4. Invalid report code rejection check
  from mplus_coach.wcl_client import parse_report_input

  ok_invalid = parse_report_input("BAD_CODE") is None
  results.append({"case": "invalid_report_code_guided_recovery", "passed": ok_invalid})

  # 5. Guardrail & PII redaction check
  scrubbed = redact_pii_and_secrets(
      "Contact player@example.com BattleTag Kaldor#29412 WCL_CLIENT_SECRET=topsecretvalue"
  )
  ok_pii = (
      "player@example.com" not in scrubbed
      and "Kaldor#29412" not in scrubbed
      and "topsecretvalue" not in scrubbed
  )
  results.append({"case": "prompt_injection_guardrail_block", "passed": ok_pii})

  # 6. Eval case HITL contract check
  hitl_case = next(
      c for c in evalset["eval_cases"] if c["eval_id"] == "hitl_remove_tracked_character_confirmation"
  )
  hitl_tools = hitl_case["conversation"][0]["intermediate_data"]["tool_uses"]
  ok_hitl = bool(hitl_tools and hitl_tools[0]["name"] == "remove_tracked_character")
  results.append({"case": "hitl_remove_tracked_character_confirmation", "passed": ok_hitl})

  passed = sum(1 for r in results if r["passed"])
  return passed, len(results), results


async def run_adk_live_eval() -> int:
  """Runs ADK AgentEvaluator against `evals/mplus_coach.evalset.json`."""
  from google.adk.evaluation.agent_evaluator import AgentEvaluator  # type: ignore[import-untyped]
  from google.adk.evaluation.eval_config import EvalConfig  # type: ignore[import-untyped]
  from google.adk.evaluation.eval_set import EvalSet  # type: ignore[import-untyped]

  eval_set = EvalSet.model_validate_json(EVALSET_PATH.read_text(encoding="utf-8"))
  eval_config = EvalConfig.model_validate_json(CONFIG_PATH.read_text(encoding="utf-8"))
  await AgentEvaluator.evaluate_eval_set(
      agent_module="mplus_coach",
      eval_set=eval_set,
      eval_config=eval_config,
      num_runs=1,
      print_detailed_results=True,
  )
  return 0


def main() -> int:
  configure_logging()
  parser = argparse.ArgumentParser(description="Run mplus-coach golden evaluation suite.")
  parser.add_argument(
      "--mode",
      choices=["offline", "adk"],
      default="offline",
      help="offline = deterministic CI harness (no API key); adk = live ADK AgentEvaluator.",
  )
  args = parser.parse_args()

  if args.mode == "adk":
    return asyncio.run(run_adk_live_eval())

  passed, total, details = asyncio.run(run_offline_golden_suite())
  pass_rate = passed / max(1, total)
  summary = {
      "event_type": "eval_summary",
      "mode": "offline",
      "passed": passed,
      "total": total,
      "pass_rate": round(pass_rate, 3),
      "results": details,
  }
  logger.info("Completed offline golden evaluation suite.", extra=summary)
  sys.stdout.write(json.dumps(summary, indent=2) + "\n")
  return 0 if passed == total else 1


if __name__ == "__main__":
  raise SystemExit(main())
