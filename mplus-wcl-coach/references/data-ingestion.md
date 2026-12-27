# Warcraft Logs Data Ingestion Guide

Use this reference when resolving how to inspect a Mythic+ report, guiding the user to export clean data, or calling Warcraft Logs MCP tools.

## Option 1: Direct Warcraft Logs MCP Workflow

When an MCP server such as `warcraftlogs-mcp` (community server by iRockyZhou) or `wcl-mcp` (by vinylflamingo) is connected, use its tools instead of asking the user to copy-paste CSVs.

### Recommended Tool Sequence

1. **Aggregate overview first:** Call `get_player_analysis_context` for the target report code and player. Components can fail independently and emit warnings; treat partial failures gracefully rather than abandoning the entire review.
2. **Pull targeted tables when drilling down:**
   - `get_damage_done` (`playerID` maps to `sourceID`)
   - `get_casts` (`playerID` maps to `sourceID`)
   - `get_buffs` and `get_debuffs` (`playerID` maps to `targetID`)
   - `get_damage_taken`, `get_deaths`, and `get_dispels` (`playerID` maps to `sourceID`)
   - `get_combatant_info` (gear, stats, and talents)
3. **Pull opener and GCD timelines:** Call `get_events` on specific boss fights or problem trash pulls, continuing with `pagination.nextPageTimestamp` as cursor when bounded results paginate.
4. **Pull reference baselines (if available):** Use `get_encounter_rankings` or a user-supplied reference report code, matching the same spec, dungeon, and similar pull duration/key tier.

### Common MCP Pitfalls

- Filter parameter semantics matter: `buffs`/`debuffs` track who received the aura (`targetID`), while `damage_done`/`casts`/`damage_taken`/`deaths`/`dispels` track the acting player perspective (`sourceID`).
- Private parses require explicit authorization flags (`includePrivateLogs=true` where supported).
- Setup requirement for users building their own MCP config: register an API application at `https://www.warcraftlogs.com/api/clients/` to obtain `WCL_CLIENT_ID` and `WCL_CLIENT_SECRET`, and configure the server in their client MCP config (for example, `mcp_config.json` for Google Antigravity).

## Option 2: Manual Export Checklist (No MCP Access)

When the model cannot fetch a Warcraft Logs URL directly, ask the user for the smallest bundle needed for their goal:

### Minimal Context Block

- Spec and Hero Talent
- Dungeon and Key Level (plus timed or depleted delta)
- Group comp (tank, healer, 3 DPS) and externals (Bloodlust timings, Power Infusion, Augmentation buffs)
- Goal (overall key timing, boss damage, tank-safe damage, or comparing against a target run)

### Recommended Exports

- **Full-key triage and cooldown counts:** Select the full dungeon (or a specific boss fight) in Warcraft Logs and click **Export -> CSV** on:
  - **Damage Done** tab
  - **Casts** tab
  - **Buffs** (and **Debuffs** if DoT uptime matters) tabs
- **Deaths and survivability check (essential for tanks or deaths):** Export or screenshot **Deaths** and **Damage Taken**.
- **Opener and GCD gap deep dive:** CSV totals hide timing. Paste **Events -> Casts** for the target pull (first 20 seconds for openers, or full boss pull for downtime) or attach a **Casts Timeline** screenshot.
- **Reference comparison:** Pick a public log matching the same spec, dungeon, and similar key level / route pace (prefer realistic pull durations over #1 world MDI pulls). Export the same **Damage Done** and **Casts** CSVs for the reference player.
