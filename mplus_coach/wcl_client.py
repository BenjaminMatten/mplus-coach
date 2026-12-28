"""Async Warcraft Logs GraphQL API v2 client with retry/backoff & local demo mode.

When `WCL_CLIENT_ID` and `WCL_CLIENT_SECRET` are configured (via `.env` locally
or Google Cloud Secret Manager in GCP), queries the live Warcraft Logs v2 API.
When credentials are omitted in local development (`MPLUS_DEMO_MODE=auto`),
serves realistic synthetic Mythic+ keystone fixtures so the full multi-agent
coaching workflow, evals, and CLI run out-of-the-box without external keys.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from typing import Any, Optional

from mplus_coach.config import Settings, get_settings
from mplus_coach.telemetry import get_tracer

logger = logging.getLogger("mplus_coach.wcl_client")

TOKEN_URL = "https://www.warcraftlogs.com/oauth/token"
API_URL = "https://www.warcraftlogs.com/api/v2/client"
WCL_URL_PATTERN = re.compile(r"warcraftlogs\.com/reports/([A-Za-z0-9]{16})", re.I)
WCL_CODE_PATTERN = re.compile(r"^[A-Za-z0-9]{16}$")
FIGHT_PARAM_PATTERN = re.compile(r"[?#&]fight=(\d+|last)", re.I)

POTION_KEYWORDS = ("potion", "potential", "recklessness", "tempered", "draught")

# Realistic synthetic fixtures used when WCL credentials are not configured locally.
_DEMO_CHARACTERS: dict[str, dict[str, Any]] = {
    "kaldor@tarren-mill-eu": {
        "id": 901244,
        "name": "Kaldor",
        "server": "Tarren Mill",
        "serverSlug": "tarren-mill",
        "region": "eu",
        "classID": 8,
        "className": "Mage",
        "spec": "Frost",
        "role": "dps",
        "level": 80,
    },
    "ironbastion@tarren-mill-eu": {
        "id": 901299,
        "name": "Ironbastion",
        "server": "Tarren Mill",
        "serverSlug": "tarren-mill",
        "region": "eu",
        "classID": 2,
        "className": "Paladin",
        "spec": "Protection",
        "role": "tank",
        "level": 80,
    },
}

_DEMO_REPORTS: dict[str, dict[str, Any]] = {
    "DEMO1234567890AB": {
        "reportCode": "DEMO1234567890AB",
        "title": "Weekly +16 Priory & Floodgate Push",
        "owner": "Kaldor",
        "fights": {
            4: {
                "fightID": 4,
                "dungeon": "Priory of the Sacred Flame",
                "keystoneLevel": 16,
                "kill": True,
                "keystoneBonus": 1,
                "durationMs": 1_842_000,  # 30m 42s
                "averageItemLevel": 636,
                "rating": 3420,
                "players": [
                    {
                        "id": 101,
                        "name": "Kaldor",
                        "server": "Tarren Mill",
                        "className": "Mage",
                        "spec": "Frost",
                        "role": "dps",
                        "ilvl": 637,
                        "dps": 1_940_000,
                        "totalDamage": 3_573_480_000,
                        "hps": 48_000,
                        "deaths": 2,
                        "interrupts": 14,
                    },
                    {
                        "id": 102,
                        "name": "Ironbastion",
                        "server": "Tarren Mill",
                        "className": "Paladin",
                        "spec": "Protection",
                        "role": "tank",
                        "ilvl": 636,
                        "dps": 985_000,
                        "totalDamage": 1_814_370_000,
                        "hps": 612_000,
                        "deaths": 2,
                        "interrupts": 31,
                    },
                    {
                        "id": 103,
                        "name": "Sylvara",
                        "server": "Tarren Mill",
                        "className": "Hunter",
                        "spec": "Marksmanship",
                        "role": "dps",
                        "ilvl": 638,
                        "dps": 2_180_000,
                        "totalDamage": 4_015_560_000,
                        "hps": 39_000,
                        "deaths": 0,
                        "interrupts": 11,
                    },
                ],
                "analyses": {
                    101: {
                        "player": {
                            "id": 101,
                            "name": "Kaldor",
                            "server": "Tarren Mill",
                            "className": "Mage",
                            "spec": "Frost",
                            "role": "dps",
                            "totalDamage": 3_573_480_000,
                            "dps": 1_940_000,
                        },
                        "topAbilities": [
                            {"name": "Ice Lance", "total": 1_215_000_000, "dps": 659_609, "share": 34.0, "uses": 395, "hits": 790, "critPct": 68},
                            {"name": "Glacial Spike", "total": 786_165_000, "dps": 426_800, "share": 22.0, "uses": 92, "hits": 184, "critPct": 91},
                            {"name": "Comet Storm", "total": 571_756_000, "dps": 310_400, "share": 16.0, "uses": 46, "hits": 644, "critPct": 49},
                            {"name": "Frozen Orb", "total": 464_552_000, "dps": 252_200, "share": 13.0, "uses": 24, "hits": 1180, "critPct": 41},
                        ],
                        "casts": [
                            {"name": "Ice Lance", "id": 30455, "total": 395, "cpm": 12.9},
                            {"name": "Frostbolt", "id": 116, "total": 268, "cpm": 8.7},
                            {"name": "Flurry", "id": 44614, "total": 144, "cpm": 4.7},
                            {"name": "Glacial Spike", "id": 199786, "total": 92, "cpm": 3.0},
                            {"name": "Comet Storm", "id": 153595, "total": 46, "cpm": 1.5},
                            {"name": "Frozen Orb", "id": 84714, "total": 24, "cpm": 0.8},
                            {"name": "Icy Veins", "id": 12472, "total": 11, "cpm": 0.4},
                            {"name": "Tempered Potion", "id": 431932, "total": 2, "cpm": 0.1},
                            {"name": "Spymaster's Web", "id": 444959, "total": 5, "cpm": 0.2},
                        ],
                        "potions": [{"name": "Tempered Potion", "count": 2}],
                        "topBuffs": [
                            {"name": "Icy Veins", "uses": 11, "uptimePct": 44.5},
                            {"name": "Slick Ice", "uses": 11, "uptimePct": 42.1},
                            {"name": "Winter's Chill", "uses": 144, "uptimePct": 61.3},
                            {"name": "Bloodlust", "uses": 3, "uptimePct": 6.5},
                        ],
                        "deaths": [
                            {"timeSec": 512.4, "killingBlow": "Sacred Toll", "overkill": 410_000, "windowMs": 1400},
                            {"timeSec": 1288.7, "killingBlow": "Blinding Light", "overkill": 290_000, "windowMs": 900},
                        ],
                        "damageTaken": [
                            {"name": "Sacred Toll", "total": 18_400_000, "hits": 12},
                            {"name": "Blinding Light", "total": 9_600_000, "hits": 3},
                            {"name": "Heat Wave", "total": 7_100_000, "hits": 9},
                        ],
                        "majorCooldowns": [
                            {"name": "Icy Veins", "baseCdSec": 120, "actualCasts": 11, "theoreticalMax": 15},
                            {"name": "Frozen Orb", "baseCdSec": 60, "actualCasts": 24, "theoreticalMax": 31},
                            {"name": "Spymaster's Web", "baseCdSec": 120, "actualCasts": 5, "theoreticalMax": 15},
                        ],
                        "hasOpenerTimeline": False,
                    },
                    102: {
                        "player": {
                            "id": 102,
                            "name": "Ironbastion",
                            "server": "Tarren Mill",
                            "className": "Paladin",
                            "spec": "Protection",
                            "role": "tank",
                            "totalDamage": 1_814_370_000,
                            "dps": 985_000,
                        },
                        "topAbilities": [
                            {"name": "Shield of the Righteous", "total": 598_742_000, "dps": 325_050, "share": 33.0, "uses": 212, "hits": 890, "critPct": 34},
                            {"name": "Avenger's Shield", "total": 453_592_000, "dps": 246_250, "share": 25.0, "uses": 164, "hits": 492, "critPct": 31},
                            {"name": "Consecration", "total": 344_730_000, "dps": 187_150, "share": 19.0, "uses": 128, "hits": 2400, "critPct": 28},
                        ],
                        "casts": [
                            {"name": "Shield of the Righteous", "id": 53600, "total": 212, "cpm": 6.9},
                            {"name": "Avenger's Shield", "id": 31935, "total": 164, "cpm": 5.3},
                            {"name": "Ardent Defender", "id": 31850, "total": 9, "cpm": 0.3},
                            {"name": "Guardian of Ancient Kings", "id": 86659, "total": 3, "cpm": 0.1},
                            {"name": "Avenging Wrath", "id": 31884, "total": 12, "cpm": 0.4},
                        ],
                        "potions": [],
                        "topBuffs": [
                            {"name": "Shield of the Righteous", "uses": 212, "uptimePct": 76.4},
                            {"name": "Consecration", "uses": 128, "uptimePct": 88.2},
                            {"name": "Ardent Defender", "uses": 9, "uptimePct": 4.1},
                        ],
                        "deaths": [
                            {"timeSec": 348.2, "killingBlow": "Pierce Armor (Melee)", "overkill": 1_240_000, "windowMs": 620},
                            {"timeSec": 1102.5, "killingBlow": "Fervent Strike", "overkill": 890_000, "windowMs": 810},
                        ],
                        "damageTaken": [
                            {"name": "Melee", "total": 148_000_000, "hits": 412},
                            {"name": "Pierce Armor", "total": 42_500_000, "hits": 18},
                            {"name": "Fervent Strike", "total": 31_200_000, "hits": 14},
                        ],
                        "majorCooldowns": [
                            {"name": "Avenging Wrath", "baseCdSec": 120, "actualCasts": 12, "theoreticalMax": 15},
                            {"name": "Ardent Defender", "baseCdSec": 120, "actualCasts": 9, "theoreticalMax": 15},
                        ],
                        "hasOpenerTimeline": False,
                    },
                },
            }
        },
    },
    "REF1234567890XYZ": {
        "reportCode": "REF1234567890XYZ",
        "title": "Reference +16 Priory Clean 2-Chest",
        "owner": "Frostpro",
        "fights": {
            2: {
                "fightID": 2,
                "dungeon": "Priory of the Sacred Flame",
                "keystoneLevel": 16,
                "kill": True,
                "keystoneBonus": 2,
                "durationMs": 1_710_000,  # 28m 30s
                "averageItemLevel": 637,
                "rating": 3560,
                "players": [
                    {
                        "id": 201,
                        "name": "Frostpro",
                        "server": "Kazzak",
                        "className": "Mage",
                        "spec": "Frost",
                        "role": "dps",
                        "ilvl": 637,
                        "dps": 2_380_000,
                        "totalDamage": 4_069_800_000,
                        "hps": 52_000,
                        "deaths": 0,
                        "interrupts": 16,
                    }
                ],
                "analyses": {
                    201: {
                        "player": {
                            "id": 201,
                            "name": "Frostpro",
                            "server": "Kazzak",
                            "className": "Mage",
                            "spec": "Frost",
                            "role": "dps",
                            "totalDamage": 4_069_800_000,
                            "dps": 2_380_000,
                        },
                        "topAbilities": [
                            {"name": "Ice Lance", "total": 1_465_128_000, "dps": 856_800, "share": 36.0, "uses": 462, "hits": 924, "critPct": 72},
                            {"name": "Glacial Spike", "total": 936_054_000, "dps": 547_400, "share": 23.0, "uses": 108, "hits": 216, "critPct": 94},
                            {"name": "Comet Storm", "total": 691_866_000, "dps": 404_600, "share": 17.0, "uses": 54, "hits": 756, "critPct": 51},
                            {"name": "Frozen Orb", "total": 529_074_000, "dps": 309_400, "share": 13.0, "uses": 29, "hits": 1410, "critPct": 43},
                        ],
                        "casts": [
                            {"name": "Ice Lance", "id": 30455, "total": 462, "cpm": 16.2},
                            {"name": "Frostbolt", "id": 116, "total": 295, "cpm": 10.4},
                            {"name": "Flurry", "id": 44614, "total": 165, "cpm": 5.8},
                            {"name": "Glacial Spike", "id": 199786, "total": 108, "cpm": 3.8},
                            {"name": "Comet Storm", "id": 153595, "total": 54, "cpm": 1.9},
                            {"name": "Frozen Orb", "id": 84714, "total": 29, "cpm": 1.0},
                            {"name": "Icy Veins", "id": 12472, "total": 14, "cpm": 0.5},
                            {"name": "Tempered Potion", "id": 431932, "total": 6, "cpm": 0.2},
                            {"name": "Spymaster's Web", "id": 444959, "total": 13, "cpm": 0.5},
                        ],
                        "potions": [{"name": "Tempered Potion", "count": 6}],
                        "topBuffs": [
                            {"name": "Icy Veins", "uses": 14, "uptimePct": 62.4},
                            {"name": "Slick Ice", "uses": 14, "uptimePct": 59.8},
                            {"name": "Winter's Chill", "uses": 165, "uptimePct": 74.0},
                            {"name": "Bloodlust", "uses": 3, "uptimePct": 7.0},
                        ],
                        "deaths": [],
                        "damageTaken": [
                            {"name": "Sacred Toll", "total": 11_200_000, "hits": 10},
                        ],
                        "majorCooldowns": [
                            {"name": "Icy Veins", "baseCdSec": 120, "actualCasts": 14, "theoreticalMax": 15},
                            {"name": "Frozen Orb", "baseCdSec": 60, "actualCasts": 29, "theoreticalMax": 29},
                            {"name": "Spymaster's Web", "baseCdSec": 120, "actualCasts": 13, "theoreticalMax": 15},
                        ],
                        "hasOpenerTimeline": False,
                    }
                },
            }
        },
    },
}


def normalize_server_slug(server: str) -> str:
  """Converts a WoW realm display name into a Warcraft Logs server slug."""
  slug = server.strip().lower().replace("'", "")
  slug = re.sub(r"\s+", "-", slug)
  return re.sub(r"[^a-z0-9-]", "", slug)


def parse_report_input(raw_input: str) -> Optional[dict[str, Any]]:
  """Extracts a 16-character WCL report code and optional fight ID from a URL or code."""
  raw = (raw_input or "").strip()
  if not raw:
    return None
  url_match = WCL_URL_PATTERN.search(raw)
  if url_match:
    fight_match = FIGHT_PARAM_PATTERN.search(raw)
    fight_val: Any = None
    if fight_match:
      fight_val = (
          "last" if fight_match.group(1).lower() == "last" else int(fight_match.group(1))
      )
    return {"code": url_match.group(1), "fight": fight_val}
  if WCL_CODE_PATTERN.match(raw):
    return {"code": raw, "fight": None}
  return None


class WarcraftLogsClient:
  """Async Warcraft Logs GraphQL v2 client with token caching, retries, and demo fallback."""

  def __init__(self, settings: Optional[Settings] = None) -> None:
    self._settings = settings or get_settings()
    self._cached_token: Optional[str] = None
    self._token_expires_at: float = 0.0

  @property
  def is_demo_mode(self) -> bool:
    return self._settings.use_demo_wcl

  async def _get_access_token(self) -> str:
    now = time.monotonic()
    if self._cached_token and now < self._token_expires_at - 60:
      return self._cached_token

    client_id = self._settings.wcl_client_id
    client_secret = self._settings.wcl_client_secret
    if not client_id or not client_secret:
      raise RuntimeError(
          "Missing WCL_CLIENT_ID or WCL_CLIENT_SECRET credentials."
      )

    import httpx  # Lazy import so offline stdlib unit tests can import module cleanly

    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    tracer = get_tracer()
    with tracer.start_as_current_span("wcl.oauth.token"):
      async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            TOKEN_URL,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials"},
        )
        if resp.status_code >= 400:
          raise RuntimeError(f"WCL OAuth failed with HTTP {resp.status_code}.")
        payload = resp.json()
        self._cached_token = payload["access_token"]
        self._token_expires_at = now + float(payload.get("expires_in", 3600))
        return self._cached_token

  async def _gql(
      self,
      query: str,
      variables: dict[str, Any],
      operation_name: str,
      max_attempts: int = 3,
  ) -> dict[str, Any]:
    import httpx

    tracer = get_tracer()
    last_error: Optional[Exception] = None
    for attempt in range(1, max_attempts + 1):
      with tracer.start_as_current_span(
          f"wcl.graphql.{operation_name}",
          attributes={"wcl.attempt": attempt},
      ):
        try:
          token = await self._get_access_token()
          async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                API_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={"query": query, "variables": variables},
            )
          if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_attempts:
            await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
            continue
          if resp.status_code >= 400:
            raise RuntimeError(f"WCL GraphQL HTTP {resp.status_code}")
          body = resp.json()
          if body.get("errors"):
            messages = "; ".join(e.get("message", "Unknown GQL error") for e in body["errors"])
            raise ValueError(messages)
          return body.get("data") or {}
        except (httpx.TimeoutException, httpx.TransportError) as exc:
          last_error = exc
          if attempt < max_attempts:
            await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
            continue
          raise RuntimeError(f"WCL network error after {max_attempts} attempts: {exc}") from exc
    raise RuntimeError(f"WCL GraphQL request failed: {last_error}")

  async def lookup_character(
      self, name: str, server: str, region: str
  ) -> dict[str, Any]:
    """Looks up a WoW character on Warcraft Logs (or synthetic local demo catalog)."""
    slug = normalize_server_slug(server)
    reg = region.strip().lower()
    if self.is_demo_mode:
      key = f"{name.strip().lower()}@{slug}-{reg}"
      if key in _DEMO_CHARACTERS:
        return {"source": "demo_fixture", **_DEMO_CHARACTERS[key]}
      raise LookupError(
          f"Demo character '{name}' on '{server}' ({reg.upper()}) not found. "
          "Available demo characters: Kaldor (Tarren Mill, EU), Ironbastion (Tarren Mill, EU)."
      )

    query = """
      query ($name: String!, $slug: String!, $region: String!) {
        characterData {
          character(name: $name, serverSlug: $slug, serverRegion: $region) {
            id name classID level
            server { name slug region { compactName slug } }
          }
        }
      }
    """
    data = await self._gql(
        query,
        {"name": name.strip(), "slug": slug, "region": reg},
        operation_name="lookup_character",
    )
    ch = (data.get("characterData") or {}).get("character")
    alt_slug = slug.replace("-", "")
    if not ch and alt_slug != slug:
      data = await self._gql(
          query,
          {"name": name.strip(), "slug": alt_slug, "region": reg},
          operation_name="lookup_character_fallback",
      )
      ch = (data.get("characterData") or {}).get("character")
    if not ch:
      raise LookupError(
          f"Character '{name}' on '{server}' ({reg.upper()}) was not found on Warcraft Logs."
      )
    return {
        "source": "warcraftlogs_v2",
        "id": ch["id"],
        "name": ch["name"],
        "server": ch["server"]["name"],
        "serverSlug": ch["server"]["slug"],
        "region": ch["server"]["region"]["slug"].lower(),
        "classID": ch.get("classID", 0),
        "level": ch.get("level", 80),
    }

  async def fetch_recent_keys(
      self, name: str, server_slug: str, region: str, limit: int = 15
  ) -> dict[str, Any]:
    """Fetches deduplicated recent Mythic+ keystone runs for a character."""
    if self.is_demo_mode:
      demo_ch = await self.lookup_character(name, server_slug, region)
      report = _DEMO_REPORTS["DEMO1234567890AB"]
      fight = report["fights"][4]
      return {
          "source": "demo_fixture",
          "character": demo_ch,
          "keys": [
              {
                  "reportCode": report["reportCode"],
                  "reportTitle": report["title"],
                  "fightID": fight["fightID"],
                  "dungeon": fight["dungeon"],
                  "keystoneLevel": fight["keystoneLevel"],
                  "kill": fight["kill"],
                  "keystoneBonus": fight["keystoneBonus"],
                  "durationMs": fight["durationMs"],
              }
          ],
      }

    query = """
      query ($name: String!, $slug: String!, $region: String!, $limit: Int!) {
        characterData {
          character(name: $name, serverSlug: $slug, serverRegion: $region) {
            id name
            server { name slug region { compactName } }
            recentReports(limit: $limit) {
              data {
                code title startTime
                owner { name }
                fights {
                  id name startTime endTime kill keystoneLevel
                  keystoneTime keystoneBonus fightPercentage encounterID
                }
              }
            }
          }
        }
      }
    """
    data = await self._gql(
        query,
        {
            "name": name.strip(),
            "slug": normalize_server_slug(server_slug),
            "region": region.strip().lower(),
            "limit": limit,
        },
        operation_name="fetch_recent_keys",
    )
    ch = (data.get("characterData") or {}).get("character")
    if not ch:
      raise LookupError(f"Character '{name}' ({server_slug}-{region}) not found.")

    raw_keys: list[dict[str, Any]] = []
    for report in (ch.get("recentReports") or {}).get("data") or []:
      for fight in report.get("fights") or []:
        if not fight.get("keystoneLevel"):
          continue
        abs_start = (report.get("startTime") or 0) + (fight.get("startTime") or 0)
        duration_ms = fight.get("keystoneTime") or max(
            0, (fight.get("endTime") or 0) - (fight.get("startTime") or 0)
        )
        raw_keys.append({
            "reportCode": report["code"],
            "reportTitle": report.get("title", ""),
            "fightID": fight["id"],
            "dungeon": fight.get("name", "Unknown Dungeon"),
            "keystoneLevel": fight["keystoneLevel"],
            "kill": bool(fight.get("kill")),
            "keystoneBonus": fight.get("keystoneBonus") or 0,
            "durationMs": duration_ms,
            "startTimeMs": abs_start,
        })

    raw_keys.sort(key=lambda item: item["startTimeMs"], reverse=True)
    deduped: list[dict[str, Any]] = []
    for item in raw_keys:
      is_dup = any(
          d["dungeon"] == item["dungeon"]
          and d["keystoneLevel"] == item["keystoneLevel"]
          and d["kill"] == item["kill"]
          and abs(d["startTimeMs"] - item["startTimeMs"]) < 180_000
          for d in deduped
      )
      if not is_dup:
        deduped.append(item)

    return {
        "source": "warcraftlogs_v2",
        "character": {
            "name": ch["name"],
            "server": ch["server"]["name"],
            "serverSlug": ch["server"]["slug"],
            "region": ch["server"]["region"]["compactName"].lower(),
        },
        "keys": deduped[:20],
    }

  async def fetch_key_players(self, report_code: str, fight_id: int) -> dict[str, Any]:
    """Fetches the 5-player roster and high-level meters for a Mythic+ fight."""
    if self.is_demo_mode or report_code in _DEMO_REPORTS:
      report = _DEMO_REPORTS.get(report_code)
      if not report or fight_id not in report["fights"]:
        raise LookupError(
            f"Demo fight #{fight_id} not found in report '{report_code}'. "
            "Available demo fights: DEMO1234567890AB fight 4, REF1234567890XYZ fight 2."
        )
      fight = report["fights"][fight_id]
      return {
          "source": "demo_fixture",
          "reportCode": report_code,
          "fightID": fight["fightID"],
          "dungeon": fight["dungeon"],
          "keystoneLevel": fight["keystoneLevel"],
          "kill": fight["kill"],
          "keystoneBonus": fight["keystoneBonus"],
          "durationMs": fight["durationMs"],
          "averageItemLevel": fight["averageItemLevel"],
          "rating": fight["rating"],
          "url": f"https://www.warcraftlogs.com/reports/{report_code}#fight={fight_id}",
          "players": fight["players"],
      }

    query = """
      query ($code: String!, $fightIDs: [Int!]) {
        reportData {
          report(code: $code) {
            code title startTime
            fights(fightIDs: $fightIDs) {
              id name startTime endTime kill keystoneLevel keystoneTime
              keystoneBonus rating averageItemLevel friendlyPlayers
            }
            masterData { actors(type: "Player") { id name server subType } }
            damageTable: table(dataType: DamageDone, fightIDs: $fightIDs)
            healingTable: table(dataType: Healing, fightIDs: $fightIDs)
            deathsTable: table(dataType: Deaths, fightIDs: $fightIDs)
            interruptsTable: table(dataType: Interrupts, fightIDs: $fightIDs)
          }
        }
      }
    """
    data = await self._gql(
        query,
        {"code": report_code, "fightIDs": [fight_id]},
        operation_name="fetch_key_players",
    )
    report = (data.get("reportData") or {}).get("report")
    if not report or not report.get("fights"):
      raise LookupError(f"Fight #{fight_id} not found in report '{report_code}'.")

    fight = report["fights"][0]
    duration_ms = fight.get("keystoneTime") or max(
        1, (fight.get("endTime") or 0) - (fight.get("startTime") or 0)
    )
    duration_sec = duration_ms / 1000.0
    actors = {a["id"]: a for a in (report.get("masterData") or {}).get("actors") or []}
    dmg = {
        e["id"]: e
        for e in ((report.get("damageTable") or {}).get("data") or {}).get("entries") or []
    }
    heal = {
        e["id"]: e
        for e in ((report.get("healingTable") or {}).get("data") or {}).get("entries") or []
    }
    deaths: dict[int, int] = {}
    for entry in ((report.get("deathsTable") or {}).get("data") or {}).get("entries") or []:
      deaths[entry["id"]] = deaths.get(entry["id"], 0) + 1

    players = []
    for pid in fight.get("friendlyPlayers") or []:
      actor = actors.get(pid, {"name": f"Player {pid}", "server": "", "subType": "Unknown"})
      d_entry = dmg.get(pid, {})
      h_entry = heal.get(pid, {})
      icon = str(d_entry.get("icon") or "")
      spec = icon.split("-", 1)[1] if "-" in icon else icon
      players.append({
          "id": pid,
          "name": actor["name"],
          "server": actor.get("server") or "",
          "className": actor.get("subType") or "Unknown",
          "spec": spec,
          "ilvl": d_entry.get("itemLevel") or 0,
          "dps": round((d_entry.get("total") or 0) / duration_sec),
          "totalDamage": d_entry.get("total") or 0,
          "hps": round((h_entry.get("total") or 0) / duration_sec),
          "deaths": deaths.get(pid, 0),
      })
    players.sort(key=lambda p: p["dps"], reverse=True)
    return {
        "source": "warcraftlogs_v2",
        "reportCode": report["code"],
        "fightID": fight["id"],
        "dungeon": fight["name"],
        "keystoneLevel": fight.get("keystoneLevel") or 0,
        "kill": bool(fight.get("kill")),
        "keystoneBonus": fight.get("keystoneBonus") or 0,
        "durationMs": duration_ms,
        "averageItemLevel": round(fight.get("averageItemLevel") or 0),
        "rating": round(fight.get("rating") or 0),
        "url": f"https://www.warcraftlogs.com/reports/{report['code']}#fight={fight['id']}",
        "players": players,
    }

  async def fetch_player_analysis(
      self, report_code: str, fight_id: int, player_id: int
  ) -> dict[str, Any]:
    """Fetches detailed ability, cast/CPM, buff uptime, death, and damage-taken breakdown."""
    if self.is_demo_mode or report_code in _DEMO_REPORTS:
      report = _DEMO_REPORTS.get(report_code)
      if not report or fight_id not in report["fights"]:
        raise LookupError(f"Demo fight #{fight_id} not found in report '{report_code}'.")
      fight = report["fights"][fight_id]
      analysis = fight["analyses"].get(player_id)
      if not analysis:
        valid_ids = [str(pid) for pid in fight["analyses"]]
        raise LookupError(
            f"Demo player ID {player_id} not found in {report_code} fight #{fight_id}. "
            f"Valid player IDs: {', '.join(valid_ids)}."
        )
      return {
          "source": "demo_fixture",
          "reportCode": report_code,
          "fightID": fight_id,
          "dungeon": fight["dungeon"],
          "keystoneLevel": fight["keystoneLevel"],
          "durationMs": fight["durationMs"],
          "url": f"https://www.warcraftlogs.com/reports/{report_code}#fight={fight_id}&source={player_id}",
          **analysis,
      }

    # Note: Buffs/Debuffs MUST filter by targetID while DamageDone/Casts/Deaths use sourceID.
    query = """
      query ($code: String!, $fightIDs: [Int!], $pid: Int!) {
        reportData {
          report(code: $code) {
            code
            fights(fightIDs: $fightIDs) {
              id name startTime endTime kill keystoneLevel keystoneTime keystoneBonus
            }
            masterData { actors(type: "Player") { id name server subType } }
            damageTable: table(dataType: DamageDone, fightIDs: $fightIDs, sourceID: $pid)
            castsTable: table(dataType: Casts, fightIDs: $fightIDs, sourceID: $pid)
            buffsTable: table(dataType: Buffs, fightIDs: $fightIDs, targetID: $pid)
            deathsTable: table(dataType: Deaths, fightIDs: $fightIDs, sourceID: $pid)
            damageTakenTable: table(dataType: DamageTaken, fightIDs: $fightIDs, sourceID: $pid)
          }
        }
      }
    """
    data = await self._gql(
        query,
        {"code": report_code, "fightIDs": [fight_id], "pid": player_id},
        operation_name="fetch_player_analysis",
    )
    report = (data.get("reportData") or {}).get("report")
    if not report or not report.get("fights"):
      raise LookupError(f"Fight #{fight_id} not found in report '{report_code}'.")

    fight = report["fights"][0]
    duration_ms = fight.get("keystoneTime") or max(
        1, (fight.get("endTime") or 0) - (fight.get("startTime") or 0)
    )
    duration_sec = duration_ms / 1000.0
    duration_min = duration_sec / 60.0

    actors = (report.get("masterData") or {}).get("actors") or []
    actor = next(
        (a for a in actors if a["id"] == player_id),
        {"id": player_id, "name": f"Player {player_id}", "server": "", "subType": "Unknown"},
    )
    dmg_entries = sorted(
        ((report.get("damageTable") or {}).get("data") or {}).get("entries") or [],
        key=lambda e: e.get("total") or 0,
        reverse=True,
    )
    total_damage = sum(e.get("total") or 0 for e in dmg_entries)
    top_abilities = []
    for entry in dmg_entries[:10]:
      hits = entry.get("hitCount") or 0
      crits = entry.get("critHitCount") or 0
      top_abilities.append({
          "name": entry.get("name") or "Unknown",
          "total": entry.get("total") or 0,
          "dps": round((entry.get("total") or 0) / duration_sec),
          "share": round(((entry.get("total") or 0) / total_damage) * 100, 1) if total_damage else 0.0,
          "uses": entry.get("uses") or 0,
          "hits": hits,
          "critPct": round((crits / hits) * 100) if hits else None,
      })

    cast_entries = sorted(
        ((report.get("castsTable") or {}).get("data") or {}).get("entries") or [],
        key=lambda e: e.get("total") or 0,
        reverse=True,
    )
    casts = [
        {
            "name": e.get("name") or "Unknown",
            "id": e.get("guid") or 0,
            "total": e.get("total") or 0,
            "cpm": round((e.get("total") or 0) / duration_min, 1),
        }
        for e in cast_entries[:18]
    ]
    potions = [
        {"name": e.get("name") or "Potion", "count": e.get("total") or 0}
        for e in cast_entries
        if any(k in str(e.get("name") or "").lower() for k in POTION_KEYWORDS)
        and "healing" not in str(e.get("name") or "").lower()
    ]
    auras = [
        a
        for a in ((report.get("buffsTable") or {}).get("data") or {}).get("auras") or []
        if 0 < (a.get("totalUptime") or 0) < duration_ms * 0.995
    ]
    auras.sort(key=lambda a: a.get("totalUptime") or 0, reverse=True)
    top_buffs = [
        {
            "name": a.get("name") or "Unknown",
            "uses": a.get("totalUses") or 0,
            "uptimePct": round(((a.get("totalUptime") or 0) / duration_ms) * 100, 1),
        }
        for a in auras[:10]
    ]
    deaths = [
        {
            "timeSec": round(
                ((d.get("timestamp") or fight.get("startTime") or 0) - (fight.get("startTime") or 0))
                / 1000.0,
                1,
            ),
            "killingBlow": (d.get("killingBlow") or {}).get("name") or "Unknown",
            "overkill": d.get("overkill") or 0,
            "windowMs": d.get("deathWindow") or 0,
        }
        for d in ((report.get("deathsTable") or {}).get("data") or {}).get("entries") or []
    ]
    damage_taken = sorted(
        ((report.get("damageTakenTable") or {}).get("data") or {}).get("entries") or [],
        key=lambda e: e.get("total") or 0,
        reverse=True,
    )[:6]

    return {
        "source": "warcraftlogs_v2",
        "reportCode": report["code"],
        "fightID": fight["id"],
        "dungeon": fight["name"],
        "keystoneLevel": fight.get("keystoneLevel") or 0,
        "durationMs": duration_ms,
        "player": {
            "id": actor["id"],
            "name": actor["name"],
            "server": actor.get("server") or "",
            "className": actor.get("subType") or "Unknown",
            "totalDamage": total_damage,
            "dps": round(total_damage / duration_sec),
        },
        "topAbilities": top_abilities,
        "casts": casts,
        "potions": potions,
        "topBuffs": top_buffs,
        "deaths": deaths,
        "damageTaken": [
            {
                "name": e.get("name") or "Unknown",
                "total": e.get("total") or 0,
                "hits": e.get("hitCount") or e.get("uses") or 0,
            }
            for e in damage_taken
        ],
        "hasOpenerTimeline": False,
        "url": f"https://www.warcraftlogs.com/reports/{report['code']}#fight={fight['id']}&source={player_id}",
    }
