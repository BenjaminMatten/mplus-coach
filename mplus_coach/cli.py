"""Easy local CLI runner (`mplus-coach`) with persistent SQLite sessions and async memory."""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid

from google.adk.runners import Runner  # type: ignore[import-untyped]
from google.genai import types  # type: ignore[import-untyped]

from mplus_coach.agent import app as adk_app_config
from mplus_coach.config import get_settings
from mplus_coach.memory import build_memory_service, build_session_service
from mplus_coach.telemetry import configure_logging, configure_tracing


async def _run_interactive(user_id: str, session_id: str, one_shot: str | None) -> int:
  settings = get_settings()
  configure_logging(settings)
  configure_tracing(settings)

  session_service = build_session_service(settings)
  memory_service = build_memory_service(settings)
  runner = Runner(
      app=adk_app_config,
      session_service=session_service,
      memory_service=memory_service,
  )

  existing = await session_service.get_session(
      app_name=adk_app_config.name, user_id=user_id, session_id=session_id
  )
  if existing is None:
    await session_service.create_session(
        app_name=adk_app_config.name, user_id=user_id, session_id=session_id
    )

  async def _send(prompt: str) -> None:
    content = types.Content(role="user", parts=[types.Part(text=prompt)])
    async for event in runner.run_async(
        user_id=user_id, session_id=session_id, new_message=content
    ):
      if event.is_final_response() and event.content and event.content.parts:
        for part in event.content.parts:
          if getattr(part, "text", None):
            sys.stdout.write(part.text + "\n")
            sys.stdout.flush()

  if one_shot:
    await _send(one_shot)
    return 0

  mode_label = "DEMO WCL fixtures" if settings.use_demo_wcl else "LIVE Warcraft Logs API v2"
  sys.stdout.write(
      f"Mythic+ Coach CLI (session={session_id}, mode={mode_label})\n"
      "Type a prompt (or 'exit' to quit). Example:\n"
      "  Coach Kaldor in report DEMO1234567890AB fight 4 and compare to REF1234567890XYZ fight 2\n\n"
  )
  sys.stdout.flush()

  while True:
    try:
      line = input("mplus-coach> ").strip()
    except (EOFError, KeyboardInterrupt):
      sys.stdout.write("\n")
      return 0
    if not line:
      continue
    if line.lower() in {"exit", "quit", ":q"}:
      return 0
    await _send(line)
    sys.stdout.write("\n")
    sys.stdout.flush()


def main() -> None:
  parser = argparse.ArgumentParser(
      prog="mplus-coach",
      description="Run the Mythic+ Warcraft Logs AI Coach locally with persistent SQLite sessions.",
  )
  parser.add_argument(
      "--user-id", default="local-player", help="User ID for persistent session/memory isolation."
  )
  parser.add_argument(
      "--session-id",
      default=f"local-{uuid.uuid4().hex[:8]}",
      help="Session ID (pass an existing ID to resume a previous coaching conversation).",
  )
  parser.add_argument(
      "--prompt",
      default=None,
      help="Optional single-turn prompt; omit for interactive REPL.",
  )
  args = parser.parse_args()
  raise SystemExit(asyncio.run(_run_interactive(args.user_id, args.session_id, args.prompt)))


if __name__ == "__main__":
  main()
