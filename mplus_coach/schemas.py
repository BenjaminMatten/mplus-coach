"""Strict Pydantic v2 input/output schemas for Mythic+ Warcraft Logs Coach.

All tool arguments, Warcraft Logs API summaries, structured error payloads, and
the final coaching deliverable are validated through explicit schemas so the LLM
is constrained to domain-valid values.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class WclRegion(str, Enum):
  """Supported Warcraft Logs server regions."""

  EU = "eu"
  US = "us"
  KR = "kr"
  TW = "tw"
  CN = "cn"


class PlayerRole(str, Enum):
  """Supported Mythic+ party roles for role-safe coaching constraints."""

  DPS = "dps"
  TANK = "tank"
  HEALER = "healer"


class RootCauseCategory(str, Enum):
  """Root-cause classification separating player execution from route variance."""

  EXECUTION_VOLUME = "Execution: Cast Volume / ABC"
  EXECUTION_BUFF_UPTIME = "Execution: Buff / Debuff Uptime"
  EXECUTION_BURST_ALIGNMENT = "Execution: Cooldown / Burst Alignment"
  EXECUTION_SURVIVABILITY = "Execution: Preventable Death / Defensive Tax"
  ROUTE_OR_GROUP_VARIANCE = "Route / Group Variance"


class ToolErrorResponse(BaseModel):
  """Structured, LLM-actionable error returned by tools instead of raw exceptions."""

  model_config = ConfigDict(extra="forbid")

  status: Literal["error"] = "error"
  error_code: str = Field(
      ...,
      min_length=2,
      description="Machine-readable error identifier (e.g., INVALID_REPORT_CODE).",
  )
  error_message: str = Field(
      ...,
      min_length=1,
      description="Human-readable description of what failed.",
  )
  recovery_hint: str = Field(
      ...,
      min_length=1,
      description="Concrete next action the agent should take or ask the user to fix the issue.",
  )
  allowed_values: Optional[list[str]] = Field(
      default=None,
      description="Valid option list when an enum or bounded parameter failed validation.",
  )


class CharacterLookupInput(BaseModel):
  """Validated input for Warcraft Logs character lookup and tracking."""

  model_config = ConfigDict(extra="forbid")

  character_name: str = Field(
      ...,
      min_length=2,
      max_length=32,
      pattern=r"^[^\s<>\"';`]+$",
      description="Exact World of Warcraft character name without realm suffix.",
  )
  server_name: str = Field(
      ...,
      min_length=2,
      max_length=48,
      description="Realm name or slug (e.g. 'Tarren Mill' or 'tarren-mill').",
  )
  region: WclRegion = Field(
      ...,
      description="Warcraft Logs region code: eu, us, kr, tw, or cn.",
  )


class ReportFightInput(BaseModel):
  """Validated input identifying a specific Mythic+ fight inside a WCL report."""

  model_config = ConfigDict(extra="forbid")

  report_code: str = Field(
      ...,
      min_length=16,
      max_length=16,
      pattern=r"^[A-Za-z0-9]{16}$",
      description="Exact 16-character alphanumeric Warcraft Logs report code.",
  )
  fight_id: int = Field(
      ...,
      ge=1,
      le=10000,
      description="Positive integer fight ID within the Warcraft Logs report.",
  )


class PlayerFightInput(ReportFightInput):
  """Validated input identifying one player inside a specific Mythic+ fight."""

  player_id: int = Field(
      ...,
      ge=1,
      le=100000,
      description="Positive integer Warcraft Logs actor/source ID for the player.",
  )


class ReferenceComparisonInput(BaseModel):
  """Validated input for side-by-side active-time-normalized reference log comparison."""

  model_config = ConfigDict(extra="forbid")

  target_report_code: str = Field(
      ...,
      min_length=16,
      max_length=16,
      pattern=r"^[A-Za-z0-9]{16}$",
      description="16-character WCL report code for the player being coached.",
  )
  target_fight_id: int = Field(
      ..., ge=1, le=10000, description="Fight ID in the target player's report."
  )
  target_player_id: int = Field(
      ..., ge=1, le=100000, description="Actor ID for the player being coached."
  )
  reference_report_code: str = Field(
      ...,
      min_length=16,
      max_length=16,
      pattern=r"^[A-Za-z0-9]{16}$",
      description="16-character WCL report code for the higher-performing reference log.",
  )
  reference_fight_id: int = Field(
      ..., ge=1, le=10000, description="Fight ID in the reference report."
  )
  reference_player_id: int = Field(
      ..., ge=1, le=100000, description="Actor ID for the same-spec reference player."
  )


class CoachingLeak(BaseModel):
  """One ranked performance leak backed by concrete log evidence."""

  model_config = ConfigDict(extra="forbid")

  rank: int = Field(..., ge=1, le=3, description="Impact rank (1 = highest timer impact).")
  title: str = Field(..., min_length=3, max_length=120, description="Concise leak headline.")
  evidence_numbers: str = Field(
      ...,
      min_length=5,
      description="Exact numbers cited from tool outputs (CPM, casts, uptime %, deaths).",
  )
  root_cause: RootCauseCategory = Field(
      ...,
      description="Primary root cause separating player execution from route/group variance.",
  )
  priority: Literal["P0", "P1", "P2"] = Field(
      ..., description="Timer-impact priority tier."
  )


class NextKeyCoachingCardItem(BaseModel):
  """Single habit change in the strictly capped 3-item Next-Key Coaching Card."""

  model_config = ConfigDict(extra="forbid")

  change_title: str = Field(
      ..., min_length=3, max_length=100, description="Short name of the habit change."
  )
  trigger: str = Field(
      ...,
      min_length=5,
      description="In-key cue ('When I see X / pull Y...').",
  )
  habit: str = Field(
      ...,
      min_length=5,
      description="Concrete behavioral replacement ('Do Z instead of W').",
  )
  verification_metric: str = Field(
      ...,
      min_length=5,
      description="Exact Warcraft Logs metric to verify after the next run.",
  )


class StructuredCoachingReport(BaseModel):
  """Final structured output schema enforced on the coaching synthesizer agent."""

  model_config = ConfigDict(extra="forbid")

  player_name: str = Field(..., min_length=1, description="Coached player character name.")
  spec_and_class: str = Field(..., min_length=1, description="Player specialization and class.")
  role: PlayerRole = Field(..., description="Party role (dps, tank, or healer).")
  dungeon_and_key: str = Field(
      ..., min_length=1, description="Dungeon name and keystone level (e.g. 'Priory +16')."
  )
  headline_verdict: str = Field(
      ...,
      min_length=10,
      max_length=450,
      description="2-sentence max verdict naming the biggest timer lever and primary driver.",
  )
  top_leaks: list[CoachingLeak] = Field(
      ...,
      min_length=1,
      max_length=3,
      description="Top 1 to 3 performance leaks ranked by key-timer impact.",
  )
  strengths_to_keep: list[str] = Field(
      ...,
      min_length=1,
      max_length=2,
      description="1 to 2 evidence-backed strengths the player should protect.",
  )
  next_key_coaching_card: list[NextKeyCoachingCardItem] = Field(
      ...,
      min_length=1,
      max_length=3,
      description="Strictly capped at 3 high-ROI behavioral changes for the next key.",
  )
  ignore_for_now: str = Field(
      ...,
      min_length=5,
      description="One lower-priority issue intentionally deferred so the player stays focused.",
  )
  skipped_modules_or_follow_up: list[str] = Field(
      default_factory=list,
      description="Modules blocked by missing timing/reference data and exact WCL tabs to pull next.",
  )
  tank_safety_verified: bool = Field(
      default=True,
      description="True when Deaths/Damage Taken were checked before recommending offensive globals.",
  )
