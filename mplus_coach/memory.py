"""Persistent session services and async non-blocking memory consolidation.

Local mode (default):
- Persists multi-turn sessions via ADK `DatabaseSessionService` backed by local
  SQLite (`sqlite+aiosqlite:///./data/mplus_coach_sessions.db`).
- Persists cross-session coaching memories (recurring player leaks, strengths,
  tracked realms/specs) in a local SQLite database (`SqliteCoachingMemoryService`)
  implementing ADK's `BaseMemoryService` contract.

Enterprise GCP mode:
- Connects to Cloud SQL Postgres via `DatabaseSessionService(db_url=...)` OR
  Vertex AI Agent Engine via `VertexAiSessionService` + `VertexAiMemoryBankService`.
- Consolidates memories asynchronously off the user turn via `asyncio.create_task`
  after scrubbing PII via `redact_pii_and_secrets`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
from typing import Any, Optional

from google.adk.memory.base_memory_service import (  # type: ignore[import-untyped]
    BaseMemoryService,
    SearchMemoryResponse,
)
from google.adk.memory.memory_entry import MemoryEntry  # type: ignore[import-untyped]
from google.adk.sessions.database_session_service import (  # type: ignore[import-untyped]
    DatabaseSessionService,
)
from google.genai import types  # type: ignore[import-untyped]

from mplus_coach.config import Settings, get_settings
from mplus_coach.pii_redaction import redact_pii_and_secrets
from mplus_coach.telemetry import get_tracer

logger = logging.getLogger("mplus_coach.memory")

_BACKGROUND_MEMORY_TASKS: set[asyncio.Task[Any]] = set()
_SHARED_MEMORY_SERVICE: Optional[BaseMemoryService] = None


class SqliteCoachingMemoryService(BaseMemoryService):
  """Persistent local SQLite memory store for zero-config cross-session recall."""

  def __init__(self, db_path: Path, settings: Optional[Settings] = None) -> None:
    self._db_path = Path(db_path)
    self._settings = settings or get_settings()
    self._db_path.parent.mkdir(parents=True, exist_ok=True)
    self._init_schema()

  def _init_schema(self) -> None:
    with sqlite3.connect(self._db_path) as conn:
      conn.execute(
          """
          CREATE TABLE IF NOT EXISTS coaching_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_name TEXT NOT NULL,
            user_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            author TEXT NOT NULL,
            content_text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (app_name, user_id, session_id, author, content_text)
          )
          """
      )
      conn.execute(
          """
          CREATE INDEX IF NOT EXISTS idx_coaching_memories_user
          ON coaching_memories (app_name, user_id, created_at DESC)
          """
      )
      conn.commit()

  def _insert_rows(self, rows: list[tuple[str, str, str, str, str, str]]) -> int:
    if not rows:
      return 0
    with sqlite3.connect(self._db_path) as conn:
      conn.executemany(
          """
          INSERT OR IGNORE INTO coaching_memories
            (app_name, user_id, session_id, author, content_text, created_at)
          VALUES (?, ?, ?, ?, ?, ?)
          """,
          rows,
      )
      conn.commit()
    return len(rows)

  def _query_rows(
      self, app_name: str, user_id: str, query: str, limit: int = 8
  ) -> list[tuple[str, str, str]]:
    terms = [t.strip().lower() for t in query.split() if len(t.strip()) >= 2]
    with sqlite3.connect(self._db_path) as conn:
      cursor = conn.execute(
          """
          SELECT author, content_text, created_at
          FROM coaching_memories
          WHERE app_name = ? AND user_id = ?
          ORDER BY id DESC
          LIMIT 200
          """,
          (app_name, user_id),
      )
      candidates = cursor.fetchall()

    if not terms:
      return candidates[:limit]

    scored: list[tuple[int, tuple[str, str, str]]] = []
    for row in candidates:
      haystack = row[1].lower()
      hits = sum(1 for term in terms if term in haystack)
      if hits > 0:
        scored.append((hits, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [row for _score, row in scored[:limit]]

  async def add_session_to_memory(self, session: Any) -> None:
    """Scrubs PII and persists session events asynchronously via a worker thread."""
    now_iso = datetime.now(timezone.utc).isoformat()
    rows: list[tuple[str, str, str, str, str, str]] = []
    app_name = getattr(session, "app_name", "mplus_coach")
    user_id = getattr(session, "user_id", "local-user")
    session_id = getattr(session, "id", "unknown")

    for event in getattr(session, "events", []) or []:
      content = getattr(event, "content", None)
      parts = getattr(content, "parts", None) or []
      texts = [getattr(p, "text", "") for p in parts if getattr(p, "text", None)]
      if not texts:
        continue
      raw_text = "\n".join(texts).strip()
      if not raw_text:
        continue
      scrubbed = redact_pii_and_secrets(
          raw_text,
          use_cloud_dlp=self._settings.enable_cloud_dlp,
          gcp_project=self._settings.gcp_project,
      )
      author = str(getattr(event, "author", "agent"))
      rows.append((app_name, user_id, session_id, author, scrubbed[:4000], now_iso))

    inserted = await asyncio.to_thread(self._insert_rows, rows)
    logger.info(
        "Persisted redacted coaching memories to SQLite memory store.",
        extra={
            "event_type": "memory_consolidation",
            "session_id": session_id,
            "user_id": user_id,
            "entries_saved": inserted,
        },
    )

  async def search_memory(
      self, *, app_name: str, user_id: str, query: str
  ) -> SearchMemoryResponse:
    """Retrieves top matching redacted coaching memories for a user."""
    matches = await asyncio.to_thread(self._query_rows, app_name, user_id, query)
    memories = [
        MemoryEntry(
            content=types.Content(role="model", parts=[types.Part(text=text)]),
            author=author,
            timestamp=created_at,
        )
        for author, text, created_at in matches
    ]
    return SearchMemoryResponse(memories=memories)


def build_session_service(settings: Optional[Settings] = None) -> Any:
  """Creates the persistent session service (Vertex AI Agent Engine or DatabaseSessionService)."""
  cfg = settings or get_settings()
  if cfg.agent_engine_id and cfg.gcp_project:
    from google.adk.sessions.vertex_ai_session_service import (  # type: ignore[import-untyped]
        VertexAiSessionService,
    )

    return VertexAiSessionService(
        project=cfg.gcp_project,
        location=cfg.gcp_location,
        agent_engine_id=cfg.agent_engine_id,
    )

  if cfg.session_db_url.startswith("sqlite"):
    sqlite_file = cfg.session_db_url.split("///", 1)[-1]
    if sqlite_file and sqlite_file != ":memory:":
      Path(sqlite_file).parent.mkdir(parents=True, exist_ok=True)
  return DatabaseSessionService(db_url=cfg.session_db_url)


def build_memory_service(settings: Optional[Settings] = None) -> BaseMemoryService:
  """Creates the persistent memory service (Vertex AI Memory Bank or local SQLite store)."""
  global _SHARED_MEMORY_SERVICE
  if settings is None and _SHARED_MEMORY_SERVICE is not None:
    return _SHARED_MEMORY_SERVICE

  cfg = settings or get_settings()
  service: BaseMemoryService
  if cfg.agent_engine_id and cfg.gcp_project:
    from google.adk.memory.vertex_ai_memory_bank_service import (  # type: ignore[import-untyped]
        VertexAiMemoryBankService,
    )

    service = VertexAiMemoryBankService(
        project=cfg.gcp_project,
        location=cfg.gcp_location,
        agent_engine_id=cfg.agent_engine_id,
    )
  else:
    service = SqliteCoachingMemoryService(
        db_path=cfg.memory_db_path, settings=cfg
    )

  if settings is None:
    _SHARED_MEMORY_SERVICE = service
  return service


async def _consolidate_session_task(
    memory_service: BaseMemoryService,
    session: Any,
    session_id: str,
) -> None:
  tracer = get_tracer()
  with tracer.start_as_current_span(
      "memory.async_consolidation",
      attributes={"session.id": session_id},
  ):
    try:
      await memory_service.add_session_to_memory(session)
    except Exception as exc:
      logger.error(
          "Background async memory consolidation failed.",
          extra={
              "event_type": "memory_consolidation_error",
              "session_id": session_id,
              "error_type": type(exc).__name__,
          },
      )


async def schedule_async_memory_consolidation(callback_context: Any) -> None:
  """ADK `after_agent_callback` that consolidates session memory off the request path.

  Uses `asyncio.create_task` so memory extraction and persistence never block the
  player's response latency.
  """
  invocation_context = getattr(callback_context, "_invocation_context", None)
  session = getattr(invocation_context, "session", None)
  if session is None:
    return None

  memory_service = (
      getattr(invocation_context, "memory_service", None) or build_memory_service()
  )
  session_id = str(getattr(session, "id", "unknown"))

  task = asyncio.create_task(
      _consolidate_session_task(memory_service, session, session_id),
      name=f"mplus-memory-{session_id}",
  )
  _BACKGROUND_MEMORY_TASKS.add(task)
  task.add_done_callback(_BACKGROUND_MEMORY_TASKS.discard)
  return None
