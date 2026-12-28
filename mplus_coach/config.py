"""Runtime configuration and Secret Manager loader for mplus-coach.

Supports two seamless operating modes:
- **Local mode (default)**: Reads `.env` / environment variables, persists sessions to
  local SQLite (`DatabaseSessionService`), scrubs PII locally, and falls back to
  synthetic Mythic+ log fixtures if Warcraft Logs OAuth credentials are unset.
- **Enterprise GCP mode**: Loads secrets from Google Cloud Secret Manager
  (`access_secret_version`), connects to Cloud SQL / Vertex AI Agent Engine sessions
  and Memory Bank, exports OpenTelemetry spans to Cloud Trace, logs structured JSON
  to Cloud Logging, and scrubs PII with Cloud DLP (Sensitive Data Protection).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import logging
import os
from pathlib import Path
from typing import Optional

try:
  from dotenv import load_dotenv
except ImportError:  # pragma: no cover - optional in bare stdlib environments
  def load_dotenv(*_args, **_kwargs) -> bool:
    return False


logger = logging.getLogger("mplus_coach.config")

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = REPO_ROOT / "data"


def _env_bool(name: str, default: bool = False) -> bool:
  raw = os.getenv(name)
  if raw is None:
    return default
  return raw.strip().lower() in {"1", "true", "yes", "on"}


def access_secret_from_gcp(
    project_id: str,
    secret_name: str,
    version: str = "latest",
) -> Optional[str]:
  """Retrieves a secret payload from Google Cloud Secret Manager using ADC.

  Returns None cleanly if `google-cloud-secret-manager` is not installed or the
  secret cannot be fetched so local workflows never crash on missing GCP extras.
  """
  if not project_id or not secret_name:
    return None
  try:
    from google.cloud import secretmanager  # type: ignore[import-untyped]
  except ImportError:
    logger.warning(
        "Secret Manager requested but google-cloud-secret-manager is not installed.",
        extra={"secret_name": secret_name},
    )
    return None

  client = secretmanager.SecretManagerServiceClient()
  resource_name = (
      f"projects/{project_id}/secrets/{secret_name}/versions/{version}"
  )
  try:
    response = client.access_secret_version(request={"name": resource_name})
    return response.payload.data.decode("utf-8").strip()
  except Exception as exc:  # pragma: no cover - depends on live GCP IAM
    logger.warning(
        "Failed to access secret from Secret Manager; falling back to env var.",
        extra={"secret_name": secret_name, "error_type": type(exc).__name__},
    )
    return None


@dataclass(frozen=True)
class Settings:
  """Typed runtime configuration for local and GCP deployments."""

  # Model routing: Flash for fast ingestion/classification/extraction, Pro for synthesis/critique.
  fast_model: str
  reasoning_model: str

  # GCP & Vertex AI
  gcp_project: str
  gcp_location: str
  use_vertex_ai: bool
  agent_engine_id: str

  # Secrets & External API credentials
  use_secret_manager: bool
  google_api_key: Optional[str]
  wcl_client_id: Optional[str]
  wcl_client_secret: Optional[str]
  demo_mode: str

  # Persistence & storage paths
  session_db_url: str
  memory_db_path: Path
  character_state_path: Path
  coaching_export_dir: Path

  # Observability & security
  enable_cloud_logging: bool
  enable_cloud_trace: bool
  enable_cloud_dlp: bool
  model_armor_template: str
  otlp_endpoint: str
  log_level: str

  @property
  def use_demo_wcl(self) -> bool:
    """Returns True when WCL tools should serve realistic synthetic Mythic+ fixtures."""
    mode = self.demo_mode.strip().lower()
    if mode in {"true", "1", "yes", "on"}:
      return True
    if mode in {"false", "0", "no", "off"}:
      return False
    return not (self.wcl_client_id and self.wcl_client_secret)


def _resolve_secret(
    env_var: str,
    secret_name_env: str,
    default_secret_name: str,
    use_secret_manager: bool,
    gcp_project: str,
) -> Optional[str]:
  """Resolves a credential via Secret Manager (in GCP mode) or environment variable."""
  if use_secret_manager and gcp_project:
    secret_name = os.getenv(secret_name_env, default_secret_name).strip()
    fetched = access_secret_from_gcp(gcp_project, secret_name)
    if fetched:
      return fetched
  val = os.getenv(env_var, "").strip()
  if val in {"", "your-gemini-api-key-here"}:
    return None
  return val


@lru_cache(maxsize=1)
def get_settings() -> Settings:
  """Loads and caches runtime settings from `.env`, environment, and Secret Manager."""
  load_dotenv(REPO_ROOT / ".env", override=False)

  gcp_project = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
  gcp_location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1").strip()
  use_secret_manager = _env_bool("USE_SECRET_MANAGER", default=False)

  google_api_key = _resolve_secret(
      "GOOGLE_API_KEY",
      "GOOGLE_API_KEY_SECRET_NAME",
      "google-api-key",
      use_secret_manager,
      gcp_project,
  )
  wcl_client_id = _resolve_secret(
      "WCL_CLIENT_ID",
      "WCL_CLIENT_ID_SECRET_NAME",
      "wcl-client-id",
      use_secret_manager,
      gcp_project,
  )
  wcl_client_secret = _resolve_secret(
      "WCL_CLIENT_SECRET",
      "WCL_CLIENT_SECRET_SECRET_NAME",
      "wcl-client-secret",
      use_secret_manager,
      gcp_project,
  )

  use_vertex_ai = _env_bool("GOOGLE_GENAI_USE_VERTEXAI", default=False)
  if google_api_key and not use_vertex_ai:
    os.environ.setdefault("GOOGLE_API_KEY", google_api_key)

  default_sqlite_url = (
      f"sqlite+aiosqlite:///{(DEFAULT_DATA_DIR / 'mplus_coach_sessions.db').as_posix()}"
  )
  session_db_url = os.getenv("SESSION_DB_URL", "").strip() or default_sqlite_url

  return Settings(
      fast_model=os.getenv("MPLUS_FAST_MODEL", "gemini-2.5-flash").strip(),
      reasoning_model=os.getenv("MPLUS_REASONING_MODEL", "gemini-2.5-pro").strip(),
      gcp_project=gcp_project,
      gcp_location=gcp_location,
      use_vertex_ai=use_vertex_ai,
      agent_engine_id=os.getenv("AGENT_ENGINE_ID", "").strip(),
      use_secret_manager=use_secret_manager,
      google_api_key=google_api_key,
      wcl_client_id=wcl_client_id,
      wcl_client_secret=wcl_client_secret,
      demo_mode=os.getenv("MPLUS_DEMO_MODE", "auto").strip(),
      session_db_url=session_db_url,
      memory_db_path=Path(
          os.getenv("MEMORY_DB_PATH", str(DEFAULT_DATA_DIR / "mplus_coach_memory.db"))
      ),
      character_state_path=Path(
          os.getenv("CHARACTER_STATE_PATH", str(DEFAULT_DATA_DIR / "state.json"))
      ),
      coaching_export_dir=Path(
          os.getenv("COACHING_EXPORT_DIR", str(DEFAULT_DATA_DIR / "exports"))
      ),
      enable_cloud_logging=_env_bool("ENABLE_CLOUD_LOGGING", default=False),
      enable_cloud_trace=_env_bool("ENABLE_CLOUD_TRACE", default=False),
      enable_cloud_dlp=_env_bool("ENABLE_CLOUD_DLP", default=False),
      model_armor_template=os.getenv("MODEL_ARMOR_TEMPLATE", "").strip(),
      otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip(),
      log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
  )
