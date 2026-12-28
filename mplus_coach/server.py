"""Cloud Run HTTP server and Vertex AI Agent Engine (`AdkApp`) entrypoint.

Exposes:
- `adk_agent_engine_app`: Vertex AI Agent Engine wrapper with `enable_tracing=True`.
- `fastapi_app`: Lightweight HTTP server (`GET /healthz`, `POST /coach`) using
  persistent `DatabaseSessionService` / `VertexAiSessionService` and background
  async memory consolidation (`BackgroundTasks`).
"""

from __future__ import annotations

import logging
from typing import Any, Optional
import uuid

from fastapi import BackgroundTasks, FastAPI, HTTPException
from google.adk.runners import Runner  # type: ignore[import-untyped]
from google.genai import types  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from mplus_coach.agent import app as adk_app_config
from mplus_coach.agent import root_agent
from mplus_coach.config import get_settings
from mplus_coach.memory import build_memory_service, build_session_service
from mplus_coach.telemetry import configure_logging, configure_tracing, get_tracer

settings = get_settings()
configure_logging(settings)
configure_tracing(settings)
logger = logging.getLogger("mplus_coach.server")


def build_agent_engine_app() -> Any:
  """Builds the Vertex AI Agent Engine `AdkApp` with Cloud Trace enabled."""
  from vertexai.preview.reasoning_engines import AdkApp  # type: ignore[import-untyped]

  return AdkApp(
      agent=root_agent,
      enable_tracing=True,
  )


class CoachRequest(BaseModel):
  """Validated HTTP request payload for Mythic+ coaching turns."""

  model_config = ConfigDict(extra="forbid")

  message: str = Field(..., min_length=1, max_length=8000, description="User coaching prompt.")
  user_id: str = Field(default="local-player", min_length=1, max_length=128)
  session_id: Optional[str] = Field(default=None, max_length=128)


class CoachResponse(BaseModel):
  """Structured HTTP response payload returning session ID and coaching output."""

  model_config = ConfigDict(extra="forbid")

  session_id: str
  response: str


fastapi_app = FastAPI(
    title="Mythic+ Warcraft Logs Coach API",
    version="2.0.0",
)

_session_service = build_session_service(settings)
_memory_service = build_memory_service(settings)
_runner = Runner(
    app=adk_app_config,
    session_service=_session_service,
    memory_service=_memory_service,
)


async def _consolidate_after_http_turn(session_id: str, user_id: str) -> None:
  session = await _session_service.get_session(
      app_name=adk_app_config.name, user_id=user_id, session_id=session_id
  )
  if session is not None:
    await _memory_service.add_session_to_memory(session)


@fastapi_app.get("/healthz")
async def health_check() -> dict[str, Any]:
  """Health probe for Cloud Run and local readiness checks."""
  return {
      "status": "ok",
      "service": "mplus-coach",
      "demoWclMode": settings.use_demo_wcl,
      "fastModel": settings.fast_model,
      "reasoningModel": settings.reasoning_model,
  }


@fastapi_app.post("/coach", response_model=CoachResponse)
async def coach_turn(
    req: CoachRequest, background_tasks: BackgroundTasks
) -> CoachResponse:
  """Executes one Mythic+ coaching turn with persistent session state and OTel tracing."""
  session_id = req.session_id or str(uuid.uuid4())
  tracer = get_tracer()
  with tracer.start_as_current_span(
      "mplus_coach.http.coach_turn",
      attributes={"session.id": session_id, "user.id": req.user_id},
  ):
    existing = await _session_service.get_session(
        app_name=adk_app_config.name, user_id=req.user_id, session_id=session_id
    )
    if existing is None:
      await _session_service.create_session(
          app_name=adk_app_config.name, user_id=req.user_id, session_id=session_id
      )

    user_content = types.Content(
        role="user", parts=[types.Part(text=req.message)]
    )
    final_chunks: list[str] = []
    try:
      async for event in _runner.run_async(
          user_id=req.user_id,
          session_id=session_id,
          new_message=user_content,
      ):
        if event.is_final_response() and event.content and event.content.parts:
          for part in event.content.parts:
            if getattr(part, "text", None):
              final_chunks.append(part.text)
    except Exception as exc:
      logger.error(
          "Coaching turn failed.",
          extra={"session_id": session_id, "error_type": type(exc).__name__},
      )
      raise HTTPException(
          status_code=500, detail="Coaching agent execution failed."
      ) from exc

    background_tasks.add_task(_consolidate_after_http_turn, session_id, req.user_id)
    return CoachResponse(
        session_id=session_id,
        response="\n".join(final_chunks).strip() or "No response generated.",
    )
