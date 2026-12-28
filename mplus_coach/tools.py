"""Domain-specific ADK tools with full docstrings, Pydantic validation, guided errors, and HITL gates.

Every tool follows strict AgentOps interface design:
- Unambiguous verb-object domain names.
- Complete Google-style docstrings describing purpose, when to use, every
  parameter (`Args:`), and return structure (`Returns:`).
- Explicit Pydantic v2 + `Literal` validation rejecting malformed inputs.
- Guided error returns (`ToolErrorResponse`) with actionable recovery hints.
- Explicit Human-in-the-Loop confirmation gates on destructive or file-writing
  actions (`remove_tracked_character`, `export_next_key_coaching_card`).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal, Optional

from google.adk.tools.function_tool import FunctionTool  # type: ignore[import-untyped]
from google.adk.tools.tool_context import ToolContext  # type: ignore[import-untyped]
from pydantic import ValidationError

from mplus_coach.config import get_settings
from mplus_coach.pii_redaction import redact_pii_and_secrets
from mplus_coach.schemas import (
    CharacterLookupInput,
    PlayerFightInput,
    ReferenceComparisonInput,
    ReportFightInput,
    ToolErrorResponse,
)
from mplus_coach.wcl_client import (
    WarcraftLogsClient,
    normalize_server_slug,
    parse_report_input,
)

logger = logging.getLogger("mplus_coach.tools")

RegionLiteral = Literal["eu", "us", "kr", "tw", "cn"]

_WCL_CLIENT = WarcraftLogsClient()


def _error_dict(
    error_code: str,
    error_message: str,
    recovery_hint: str,
    allowed_values: Optional[list[str]] = None,
) -> dict[str, Any]:
  return ToolErrorResponse(
      error_code=error_code,
      error_message=error_message,
      recovery_hint=recovery_hint,
      allowed_values=allowed_values,
  ).model_dump(exclude_none=True)


def _character_key(name: str, server_slug: str, region: str) -> str:
  return f"{name.lower()}@{server_slug.lower()}-{region.lower()}"


def _load_character_state(state_path: Path) -> dict[str, Any]:
  default = {"characters": [], "activeCharacterKey": "", "recentReferenceUrl": ""}
  try:
    if state_path.exists():
      parsed = json.loads(state_path.read_text(encoding="utf-8"))
      if isinstance(parsed, dict) and isinstance(parsed.get("characters"), list):
        return {**default, **parsed}
  except (OSError, json.JSONDecodeError):
    pass
  return default


def _save_character_state(state_path: Path, state: dict[str, Any]) -> None:
  state_path.parent.mkdir(parents=True, exist_ok=True)
  state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


async def lookup_wcl_character(
    character_name: str,
    server_name: str,
    region: RegionLiteral,
) -> dict[str, Any]:
  """Validates a World of Warcraft character on Warcraft Logs and returns realm metadata.

  Use this tool first when a player shares their character name and realm instead
  of a direct Warcraft Logs report URL.

  Args:
    character_name: Exact World of Warcraft character name without realm suffix (e.g. "Kaldor").
    server_name: Realm name or slug (e.g. "Tarren Mill" or "tarren-mill").
    region: Warcraft Logs region code; must be one of "eu", "us", "kr", "tw", or "cn".

  Returns:
    Dictionary with `status: "ok"` and `character` metadata (`id`, `name`, `server`,
    `serverSlug`, `region`, `classID`, `level`), or a structured error dictionary
    with `recovery_hint` when the character is not found or inputs are invalid.
  """
  try:
    validated = CharacterLookupInput(
        character_name=character_name,
        server_name=server_name,
        region=region,
    )
    character = await _WCL_CLIENT.lookup_character(
        validated.character_name,
        validated.server_name,
        validated.region.value,
    )
    return {"status": "ok", "character": character}
  except ValidationError as exc:
    return _error_dict(
        "INVALID_CHARACTER_INPUT",
        f"Invalid character lookup arguments: {exc.errors()[0]['msg']}.",
        "Ask the user to confirm their character name, realm name, and region (eu, us, kr, tw, cn).",
        allowed_values=["eu", "us", "kr", "tw", "cn"],
    )
  except LookupError as exc:
    return _error_dict(
        "CHARACTER_NOT_FOUND",
        str(exc),
        "Ask the user to double-check realm spelling and region, or supply a direct 16-character WCL report URL.",
    )
  except Exception as exc:
    return _error_dict(
        "WCL_LOOKUP_FAILED",
        f"Failed to query Warcraft Logs character API: {exc}",
        "Verify WCL_CLIENT_ID / WCL_CLIENT_SECRET configuration or retry in local demo mode.",
    )


async def fetch_recent_mythic_plus_keys(
    character_name: str,
    server_name: str,
    region: RegionLiteral,
    limit: int = 10,
) -> dict[str, Any]:
  """Fetches deduplicated recent Mythic+ keystone runs for a World of Warcraft character.

  Use this tool after identifying a character to let the player pick which recent
  Mythic+ dungeon report and fight ID to coach.

  Args:
    character_name: Exact WoW character name (e.g. "Kaldor").
    server_name: Realm name or slug (e.g. "Tarren Mill").
    region: Warcraft Logs region code ("eu", "us", "kr", "tw", or "cn").
    limit: Maximum number of recent reports to scan (clamped between 1 and 20).

  Returns:
    Dictionary with `status: "ok"`, `character`, and `keys` list (`reportCode`,
    `fightID`, `dungeon`, `keystoneLevel`, `kill`, `keystoneBonus`, `durationMs`),
    or a structured error dictionary with `recovery_hint`.
  """
  try:
    validated = CharacterLookupInput(
        character_name=character_name,
        server_name=server_name,
        region=region,
    )
    bounded_limit = max(1, min(int(limit), 20))
    slug = normalize_server_slug(validated.server_name)
    result = await _WCL_CLIENT.fetch_recent_keys(
        validated.character_name, slug, validated.region.value, limit=bounded_limit
    )
    return {"status": "ok", **result}
  except ValidationError as exc:
    return _error_dict(
        "INVALID_RECENT_KEYS_INPUT",
        f"Invalid character parameters: {exc.errors()[0]['msg']}.",
        "Please provide a valid character_name, server_name, and region (eu, us, kr, tw, cn).",
        allowed_values=["eu", "us", "kr", "tw", "cn"],
    )
  except LookupError as exc:
    return _error_dict(
        "RECENT_KEYS_NOT_FOUND",
        str(exc),
        "Confirm character spelling/region or ask the user to paste a Warcraft Logs report URL directly.",
    )
  except Exception as exc:
    return _error_dict(
        "WCL_RECENT_KEYS_ERROR",
        f"Could not fetch recent Mythic+ keys: {exc}",
        "Ask the user to retry shortly or paste a direct WCL report code.",
    )


async def fetch_keystone_party_roster(
    report_code_or_url: str,
    fight_id: int,
) -> dict[str, Any]:
  """Fetches the 5-player party roster, specs, DPS, HPS, and death counts for a Mythic+ fight.

  Use this tool whenever given a Warcraft Logs report code or URL to identify the
  target player's `player_id`, role/spec, and overall group performance context.

  Args:
    report_code_or_url: Either a 16-character WCL report code (e.g. "DEMO1234567890AB")
      or a full `https://www.warcraftlogs.com/reports/<code>#fight=<id>` URL.
    fight_id: Positive integer fight ID within the report (e.g. 4).

  Returns:
    Dictionary with `status: "ok"`, fight metadata (`dungeon`, `keystoneLevel`,
    `kill`, `durationMs`), and `players` roster sorted by DPS, or a structured
    error with `recovery_hint`.
  """
  try:
    parsed = parse_report_input(report_code_or_url)
    if not parsed:
      return _error_dict(
          "INVALID_REPORT_INPUT",
          f"'{report_code_or_url}' is not a valid 16-character WCL report code or URL.",
          "Ask the user for a 16-character alphanumeric report code (e.g. DEMO1234567890AB) or a full warcraftlogs.com/reports URL.",
      )
    validated = ReportFightInput(report_code=parsed["code"], fight_id=fight_id)
    result = await _WCL_CLIENT.fetch_key_players(
        validated.report_code, validated.fight_id
    )
    return {"status": "ok", **result}
  except ValidationError as exc:
    return _error_dict(
        "INVALID_FIGHT_PARAMETERS",
        f"Invalid report_code or fight_id: {exc.errors()[0]['msg']}.",
        "Provide a 16-character alphanumeric report code and a positive integer fight_id.",
    )
  except LookupError as exc:
    return _error_dict(
        "FIGHT_NOT_FOUND",
        str(exc),
        "Check that the report is public and ask the user to verify the fight number from Warcraft Logs.",
    )
  except Exception as exc:
    return _error_dict(
        "WCL_ROSTER_ERROR",
        f"Failed to load keystone party roster: {exc}",
        "Ask the user to confirm the report is public or retry in a moment.",
    )


async def analyze_player_keystone_performance(
    report_code: str,
    fight_id: int,
    player_id: int,
) -> dict[str, Any]:
  """Fetches detailed ability share, casts/CPM, buff uptime, deaths, and damage taken for one player.

  Use this tool after `fetch_keystone_party_roster` to inspect a specific player's
  execution metrics and survivability data for a Mythic+ run.

  Args:
    report_code: Exact 16-character alphanumeric Warcraft Logs report code.
    fight_id: Positive integer fight ID inside the report.
    player_id: Positive integer Warcraft Logs actor ID for the target player.

  Returns:
    Dictionary with `status: "ok"`, `player` summary, `topAbilities`, `casts`,
    `potions`, `topBuffs`, `deaths`, `damageTaken`, and `hasOpenerTimeline` flag,
    or a structured error with `recovery_hint`.
  """
  try:
    validated = PlayerFightInput(
        report_code=report_code, fight_id=fight_id, player_id=player_id
    )
    result = await _WCL_CLIENT.fetch_player_analysis(
        validated.report_code, validated.fight_id, validated.player_id
    )
    return {"status": "ok", **result}
  except ValidationError as exc:
    return _error_dict(
        "INVALID_PLAYER_ANALYSIS_INPUT",
        f"Invalid player analysis arguments: {exc.errors()[0]['msg']}.",
        "Call fetch_keystone_party_roster first to obtain valid report_code, fight_id, and player_id values.",
    )
  except LookupError as exc:
    return _error_dict(
        "PLAYER_NOT_FOUND_IN_FIGHT",
        str(exc),
        "Call fetch_keystone_party_roster to list valid player IDs for this fight and retry with the matching ID.",
    )
  except Exception as exc:
    return _error_dict(
        "WCL_ANALYSIS_ERROR",
        f"Failed to fetch player performance breakdown: {exc}",
        "Retry once or ask the user to paste Damage Done, Casts, Buffs, and Deaths CSV exports.",
    )


async def audit_cooldown_and_potion_economy(
    report_code: str,
    fight_id: int,
    player_id: int,
) -> dict[str, Any]:
  """Computes theoretical max cooldown/potion ceilings vs. actual casts for a player in a key.

  Use this tool to quantify missed major cooldown uses, trinket desyncs, and
  missing combat potions relative to key duration.

  Args:
    report_code: Exact 16-character alphanumeric Warcraft Logs report code.
    fight_id: Positive integer fight ID inside the report.
    player_id: Positive integer Warcraft Logs actor ID for the target player.

  Returns:
    Dictionary with `status: "ok"`, `durationMinutes`, `combatPotionsUsed`,
    `combatPotionsCeiling`, `potionDeficit`, `cooldownAudit` entries, and
    `tankSafetyAlert` boolean, or a structured error with `recovery_hint`.
  """
  try:
    validated = PlayerFightInput(
        report_code=report_code, fight_id=fight_id, player_id=player_id
    )
    analysis = await _WCL_CLIENT.fetch_player_analysis(
        validated.report_code, validated.fight_id, validated.player_id
    )
    duration_sec = max(1.0, float(analysis["durationMs"]) / 1000.0)
    duration_min = round(duration_sec / 60.0, 2)
    potions_used = sum(int(p.get("count", 0)) for p in analysis.get("potions", []))
    potion_ceiling = max(1, int(duration_sec // 300) + 1)
    cooldown_audit = []
    for cd in analysis.get("majorCooldowns", []):
      actual = int(cd.get("actualCasts", 0))
      ceiling = int(cd.get("theoreticalMax", max(1, int(duration_sec // cd.get("baseCdSec", 120)) + 1)))
      cooldown_audit.append({
          "name": cd["name"],
          "actualCasts": actual,
          "theoreticalMax": ceiling,
          "missedUses": max(0, ceiling - actual),
          "utilizationPct": round((actual / max(1, ceiling)) * 100.0, 1),
      })

    deaths = analysis.get("deaths", [])
    role = str((analysis.get("player") or {}).get("role") or "dps").lower()
    return {
        "status": "ok",
        "reportCode": validated.report_code,
        "fightID": validated.fight_id,
        "playerName": analysis["player"]["name"],
        "role": role,
        "durationMinutes": duration_min,
        "combatPotionsUsed": potions_used,
        "combatPotionsCeiling": potion_ceiling,
        "potionDeficit": max(0, potion_ceiling - potions_used),
        "cooldownAudit": cooldown_audit,
        "deathCount": len(deaths),
        "tankSafetyAlert": role == "tank" and len(deaths) > 0,
    }
  except ValidationError as exc:
    return _error_dict(
        "INVALID_ECONOMY_AUDIT_INPUT",
        f"Invalid cooldown audit inputs: {exc.errors()[0]['msg']}.",
        "Provide a valid 16-char report_code, positive fight_id, and positive player_id.",
    )
  except LookupError as exc:
    return _error_dict(
        "ECONOMY_AUDIT_NOT_FOUND",
        str(exc),
        "Call fetch_keystone_party_roster to verify the fight_id and player_id first.",
    )
  except Exception as exc:
    return _error_dict(
        "ECONOMY_AUDIT_ERROR",
        f"Failed to audit cooldown economy: {exc}",
        "Inform the user of the temporary Warcraft Logs error and ask to retry.",
    )


async def compare_player_against_reference_log(
    target_report_code: str,
    target_fight_id: int,
    target_player_id: int,
    reference_report_code: str,
    reference_fight_id: int,
    reference_player_id: int,
) -> dict[str, Any]:
  """Compares a target player's active-time-normalized CPM, ability share, and buffs against a reference log.

  Use this tool when the user supplies a higher-performing reference log of the
  same spec and dungeon to separate execution gaps from route variance.

  Args:
    target_report_code: 16-character WCL report code for the coached player.
    target_fight_id: Fight ID in the coached player's report.
    target_player_id: Actor ID for the coached player.
    reference_report_code: 16-character WCL report code for the reference player.
    reference_fight_id: Fight ID in the reference report.
    reference_player_id: Actor ID for the same-spec reference player.

  Returns:
    Dictionary with `status: "ok"`, `dpsDelta`, `deathDelta`, `abilityDeltas`
    (CPM and share deltas per top ability), and `buffUptimeDeltas`, or a
    structured error with `recovery_hint`.
  """
  try:
    validated = ReferenceComparisonInput(
        target_report_code=target_report_code,
        target_fight_id=target_fight_id,
        target_player_id=target_player_id,
        reference_report_code=reference_report_code,
        reference_fight_id=reference_fight_id,
        reference_player_id=reference_player_id,
    )
    target = await _WCL_CLIENT.fetch_player_analysis(
        validated.target_report_code,
        validated.target_fight_id,
        validated.target_player_id,
    )
    ref = await _WCL_CLIENT.fetch_player_analysis(
        validated.reference_report_code,
        validated.reference_fight_id,
        validated.reference_player_id,
    )

    target_casts = {c["name"]: c["cpm"] for c in target.get("casts", [])}
    ref_casts = {c["name"]: c["cpm"] for c in ref.get("casts", [])}
    ref_abilities = {a["name"]: a for a in ref.get("topAbilities", [])}

    ability_deltas = []
    for ab in target.get("topAbilities", [])[:6]:
      name = ab["name"]
      ref_ab = ref_abilities.get(name, {})
      my_cpm = target_casts.get(name, 0.0)
      ref_cpm = ref_casts.get(name, 0.0)
      ability_deltas.append({
          "ability": name,
          "targetSharePct": ab["share"],
          "referenceSharePct": ref_ab.get("share", 0.0),
          "targetCpm": my_cpm,
          "referenceCpm": ref_cpm,
          "cpmGap": round(my_cpm - ref_cpm, 2),
      })

    ref_buffs = {b["name"]: b["uptimePct"] for b in ref.get("topBuffs", [])}
    buff_deltas = [
        {
            "buff": b["name"],
            "targetUptimePct": b["uptimePct"],
            "referenceUptimePct": ref_buffs.get(b["name"], 0.0),
            "uptimeGapPct": round(b["uptimePct"] - ref_buffs.get(b["name"], 0.0), 1),
        }
        for b in target.get("topBuffs", [])[:5]
        if b["name"] in ref_buffs
    ]

    return {
        "status": "ok",
        "targetPlayer": target["player"]["name"],
        "referencePlayer": ref["player"]["name"],
        "targetDps": target["player"]["dps"],
        "referenceDps": ref["player"]["dps"],
        "dpsDelta": target["player"]["dps"] - ref["player"]["dps"],
        "targetDeaths": len(target.get("deaths", [])),
        "referenceDeaths": len(ref.get("deaths", [])),
        "abilityDeltas": ability_deltas,
        "buffUptimeDeltas": buff_deltas,
    }
  except ValidationError as exc:
    return _error_dict(
        "INVALID_REFERENCE_COMPARISON_INPUT",
        f"Invalid reference comparison arguments: {exc.errors()[0]['msg']}.",
        "Ensure both target and reference have valid 16-char report codes and positive fight/player IDs.",
    )
  except LookupError as exc:
    return _error_dict(
        "REFERENCE_LOG_NOT_FOUND",
        str(exc),
        "Verify both target and reference reports/fight IDs via fetch_keystone_party_roster before comparing.",
    )
  except Exception as exc:
    return _error_dict(
        "REFERENCE_COMPARISON_ERROR",
        f"Failed to compare logs: {exc}",
        "Proceed with single-log coaching and note Reference Comparison as skipped.",
    )


async def save_tracked_character(
    character_name: str,
    server_name: str,
    region: RegionLiteral,
) -> dict[str, Any]:
  """Validates a WoW character on Warcraft Logs and saves it to the local tracked roster.

  Use this tool when the player asks to save or remember their character for
  future Mythic+ log scans.

  Args:
    character_name: Exact WoW character name.
    server_name: Realm name or slug.
    region: Warcraft Logs region code ("eu", "us", "kr", "tw", or "cn").

  Returns:
    Dictionary with `status: "ok"`, `savedCharacter`, and `trackedCount`, or a
    structured error with `recovery_hint`.
  """
  try:
    validated = CharacterLookupInput(
        character_name=character_name,
        server_name=server_name,
        region=region,
    )
    ch = await _WCL_CLIENT.lookup_character(
        validated.character_name, validated.server_name, validated.region.value
    )
    settings = get_settings()
    state = _load_character_state(settings.character_state_path)
    key = _character_key(ch["name"], ch["serverSlug"], ch["region"])
    record = {
        "name": ch["name"],
        "server": ch["server"],
        "serverSlug": ch["serverSlug"],
        "region": ch["region"],
    }
    state["characters"] = [
        c
        for c in state["characters"]
        if _character_key(c["name"], c["serverSlug"], c["region"]) != key
    ]
    state["characters"].insert(0, record)
    state["activeCharacterKey"] = key
    _save_character_state(settings.character_state_path, state)
    return {
        "status": "ok",
        "savedCharacter": record,
        "trackedCount": len(state["characters"]),
    }
  except ValidationError as exc:
    return _error_dict(
        "INVALID_SAVE_CHARACTER_INPUT",
        f"Invalid character details: {exc.errors()[0]['msg']}.",
        "Ask the user for valid character name, realm name, and region (eu, us, kr, tw, cn).",
        allowed_values=["eu", "us", "kr", "tw", "cn"],
    )
  except LookupError as exc:
    return _error_dict(
        "CHARACTER_NOT_FOUND",
        str(exc),
        "Confirm spelling/realm with the user before saving.",
    )
  except OSError as exc:
    return _error_dict(
        "STATE_WRITE_FAILED",
        f"Could not write character state file: {exc}",
        "Verify CHARACTER_STATE_PATH is writable on disk and retry.",
    )


async def remove_tracked_character(
    character_key: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
  """Deletes a saved character profile from the tracked roster after human confirmation.

  High-stakes destructive state mutation gated by ADK Human-in-the-Loop
  (`require_confirmation=True`). Use only when the player explicitly asks to
  delete a tracked character.

  Args:
    character_key: Canonical character key formatted as `name@server-slug-region`
      (e.g. "kaldor@tarren-mill-eu").

  Returns:
    Dictionary with `status: "ok"` and `removedKey` when confirmed and deleted,
    `status: "cancelled"` if the user rejects confirmation, or a structured
    error with `recovery_hint`.
  """
  try:
    confirmation = getattr(tool_context, "tool_confirmation", None)
    if confirmation is None:
      tool_context.request_confirmation(
          hint=(
              f"Confirm permanently removing tracked character '{character_key}' "
              "from your saved Mythic+ roster."
          ),
          payload={"character_key": character_key},
      )
      return {
          "status": "pending_confirmation",
          "message": f"Awaiting human confirmation to remove '{character_key}'.",
      }
    if not confirmation.confirmed:
      return {
          "status": "cancelled",
          "message": f"User declined removing tracked character '{character_key}'.",
      }

    settings = get_settings()
    state = _load_character_state(settings.character_state_path)
    before_count = len(state["characters"])
    state["characters"] = [
        c
        for c in state["characters"]
        if _character_key(c["name"], c["serverSlug"], c["region"])
        != character_key.strip().lower()
    ]
    if len(state["characters"]) == before_count:
      return _error_dict(
          "TRACKED_CHARACTER_NOT_FOUND",
          f"No saved character matched key '{character_key}'.",
          "Ask the user to confirm the exact character name, realm slug, and region.",
      )
    if state.get("activeCharacterKey") == character_key.strip().lower():
      state["activeCharacterKey"] = (
          _character_key(
              state["characters"][0]["name"],
              state["characters"][0]["serverSlug"],
              state["characters"][0]["region"],
          )
          if state["characters"]
          else ""
      )
    _save_character_state(settings.character_state_path, state)
    return {
        "status": "ok",
        "removedKey": character_key.strip().lower(),
        "remainingCount": len(state["characters"]),
    }
  except OSError as exc:
    return _error_dict(
        "STATE_DELETE_FAILED",
        f"Failed to update character state file: {exc}",
        "Verify filesystem permissions on CHARACTER_STATE_PATH and ask the user to retry.",
    )


def _requires_export_confirmation(
    filename: str = "",
    overwrite_existing: bool = False,
    **_kwargs: Any,
) -> bool:
  """Policy predicate requiring HITL confirmation when exporting or overwriting cards."""
  settings = get_settings()
  target_path = settings.coaching_export_dir / Path(filename).name
  return bool(overwrite_existing or target_path.exists() or filename.endswith(".md"))


async def export_next_key_coaching_card(
    filename: str,
    markdown_content: str,
    overwrite_existing: bool = False,
    tool_context: Optional[ToolContext] = None,
) -> dict[str, Any]:
  """Exports a PII-scrubbed Next-Key Coaching Card Markdown file to disk with HITL approval.

  Use this tool when the player asks to save or export their finished coaching
  card to a local file. Protected by both a confirmation predicate and explicit
  `tool_context.request_confirmation(...)` checks.

  Args:
    filename: Safe filename ending in `.md` without directory separators (e.g. "priory_16_card.md").
    markdown_content: Finished Next-Key Coaching Card Markdown content.
    overwrite_existing: Whether overwriting an existing export file is permitted.

  Returns:
    Dictionary with `status: "ok"` and `exportedPath`, `status: "cancelled"` if
    rejected by the user, or a structured error dictionary with `recovery_hint`.
  """
  try:
    clean_name = Path(filename).name
    if clean_name != filename or not clean_name.endswith(".md"):
      return _error_dict(
          "INVALID_EXPORT_FILENAME",
          f"Invalid filename '{filename}'. Must be a simple `.md` filename.",
          "Retry with a filename like 'priory_16_coaching_card.md' containing no slashes.",
      )

    if tool_context is not None:
      confirmation = getattr(tool_context, "tool_confirmation", None)
      if confirmation is None:
        tool_context.request_confirmation(
            hint=f"Confirm exporting Next-Key Coaching Card to '{clean_name}'.",
            payload={"filename": clean_name, "overwrite_existing": overwrite_existing},
        )
        return {
            "status": "pending_confirmation",
            "message": f"Awaiting human confirmation to export '{clean_name}'.",
        }
      if not confirmation.confirmed:
        return {
            "status": "cancelled",
            "message": f"User declined exporting coaching card '{clean_name}'.",
        }

    settings = get_settings()
    settings.coaching_export_dir.mkdir(parents=True, exist_ok=True)
    target = settings.coaching_export_dir / clean_name
    if target.exists() and not overwrite_existing:
      return _error_dict(
          "EXPORT_FILE_EXISTS",
          f"Export file '{clean_name}' already exists.",
          "Ask the user to pick a new filename or confirm overwriting with overwrite_existing=True.",
      )

    safe_markdown = redact_pii_and_secrets(
        markdown_content,
        use_cloud_dlp=settings.enable_cloud_dlp,
        gcp_project=settings.gcp_project,
    )
    target.write_text(safe_markdown, encoding="utf-8")
    return {
        "status": "ok",
        "exportedPath": str(target),
        "bytesWritten": len(safe_markdown.encode("utf-8")),
    }
  except OSError as exc:
    return _error_dict(
        "EXPORT_WRITE_FAILED",
        f"Failed to write coaching card file: {exc}",
        "Check write permissions for COACHING_EXPORT_DIR and ask the user to retry.",
    )


def approve_coaching_draft(
    verification_summary: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
  """Approves the coaching draft and terminates the critic refinement LoopAgent.

  Call this tool ONLY after verifying all 5 quality and tank-safety invariants
  on `coaching_draft`. Sets `tool_context.actions.escalate = True` to exit the loop.

  Args:
    verification_summary: Short checklist summary confirming no fabricated numbers,
      tank safety compliance, 3-item card cap, and missing-data honesty.

  Returns:
    Dictionary with `status: "approved"` and `verificationSummary`.
  """
  try:
    tool_context.actions.escalate = True
    return {
        "status": "approved",
        "verificationSummary": verification_summary.strip(),
    }
  except Exception as exc:
    return _error_dict(
        "LOOP_EXIT_ERROR",
        f"Could not finalize coaching approval: {exc}",
        "Return the verified coaching report directly without calling approve_coaching_draft again.",
    )


# Explicit FunctionTool wrappers (including HITL confirmation gates)
lookup_wcl_character_tool = FunctionTool(lookup_wcl_character)
fetch_recent_mythic_plus_keys_tool = FunctionTool(fetch_recent_mythic_plus_keys)
fetch_keystone_party_roster_tool = FunctionTool(fetch_keystone_party_roster)
analyze_player_keystone_performance_tool = FunctionTool(
    analyze_player_keystone_performance
)
audit_cooldown_and_potion_economy_tool = FunctionTool(
    audit_cooldown_and_potion_economy
)
compare_player_against_reference_log_tool = FunctionTool(
    compare_player_against_reference_log
)
save_tracked_character_tool = FunctionTool(save_tracked_character)
remove_tracked_character_tool = FunctionTool(
    remove_tracked_character,
    require_confirmation=True,
)
export_next_key_coaching_card_tool = FunctionTool(
    export_next_key_coaching_card,
    require_confirmation=_requires_export_confirmation,
)
approve_coaching_draft_tool = FunctionTool(approve_coaching_draft)
