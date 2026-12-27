# Prompt: Build the Mythic+ Warcraft Logs Coach UI

Copy and paste everything below the divider into **Claude Code**, **Cursor**, **Codex**, **OpenCode**, **Windsurf**, or any other coding agent harness.

---

Build an interactive **Mythic+ Warcraft Logs Coach UI ("M+ Coach")** that lets me browse saved WoW characters, scan their recent Mythic+ runs, paste any Warcraft Logs URL/code, inspect the 5-player party roster with Details!-style class-colored DPS meters, click any player to view a live breakdown (damage share, casts/CPM, buff uptime, deaths, damage taken, and instant auto-highlights), and launch a deep `/mplus-wcl-coach` coaching review with one click.

## 1. Choose the Target Runtime for This Harness

Adapt the delivery surface to whichever harness you are running in:
- **If this harness supports MCP Apps (`ui://` resources with `text/html;profile=mcp-app`, e.g. Antigravity, Claude Desktop, MCP-App hosts):** Build a Node.js MCP server (`@modelcontextprotocol/sdk` + `@modelcontextprotocol/ext-apps`, bundled into a single self-contained HTML file via `esbuild`) with an `open_mplus_coach` entrypoint (`aux_pane` + `global` if supported) and app-only tools (`visibility: ["app"]`) so browsing logs costs zero LLM tokens. Use `app.sendMessage()` when the host advertises `message` capability, `app.updateModelContext()` when it advertises `updateModelContext`, and fall back to **Copy Coaching Prompt** to clipboard when opened in a global/standalone view without an attached chat.
- **If this harness is a CLI/IDE without MCP Apps (e.g. Claude Code, Codex, Cursor, OpenCode):** Build a zero-bloat local Node.js web app (`http://localhost:4173`) with an Express/native `http` backend that proxies Warcraft Logs GraphQL API v2 using `WCL_CLIENT_ID` and `WCL_CLIENT_SECRET` from `.env` (never expose secrets to the browser), plus a **Copy `/mplus-wcl-coach` Prompt** button (and optional CLI/deep-link hook if the harness supports it).

## 2. Warcraft Logs API v2 Data Layer (`src/wcl.mjs`)

Use Warcraft Logs OAuth2 Client Credentials (`POST https://www.warcraftlogs.com/oauth/token`) with in-memory token caching and GraphQL endpoint `POST https://www.warcraftlogs.com/api/v2/client`. Implement:

1. **Character Lookup & Persistence (`data/state.json`):**
   - Validate `(name, server, region)` via `characterData.character(...)`.
   - Normalize realm slugs cleanly (handle both hyphenated like `tarren-mill` and unhyphenated like `kiljaeden` fallback if the first lookup returns null).
   - Persist saved characters and the active character in `data/state.json`.
2. **Recent Mythic+ Keys:**
   - Query `character.recentReports(limit: 15)` and flatten fights where `keystoneLevel > 0`.
   - Sort newest-first and **deduplicate identical runs** uploaded by multiple party members (same `dungeon`, `keystoneLevel`, `kill`, and `startTime` within 3 minutes).
   - Support pasting any WCL report URL (`https://www.warcraftlogs.com/reports/<code>#fight=<id>`) or bare 16-char code to load its Mythic+ fights directly.
3. **Party Roster & Meters (`reportCode`, `fightID`):**
   - Query `fights`, `masterData.actors(type: "Player")`, and `table` for `DamageDone`, `Healing`, `Deaths`, and `Interrupts`.
   - Return all 5 players sorted by DPS with: `id`, `name`, `server`, `className`, `spec`, `ilvl`, `dps`, `totalDamage`, `hps`, `deaths`, `interrupts`, plus fight metadata (`dungeon`, `keystoneLevel`, `kill`, `keystoneBonus`, `durationMs`, `averageItemLevel`, WCL URL).
4. **Live Player Breakdown (`reportCode`, `fightID`, `playerID`):**
   - Query `table` for:
     - `DamageDone` (`sourceID: playerID`) → top 10 abilities with `total`, `dps`, `% share`, `uses`/`hits`, `crit%`.
     - `Casts` (`sourceID: playerID`) → top 18 casts with `total` and `cpm`.
     - `Buffs` (`targetID: playerID` — **note: Buffs/Debuffs MUST use `targetID`, not `sourceID`!**) → top 10 active buffs (< 99.5% uptime to filter permanent passives) with `uses` and `uptime%`.
     - `Deaths` (`sourceID: playerID`) → timestamp, `killingBlow`, `overkill`, `deathWindow`.
     - `DamageTaken` (`sourceID: playerID`) → top 6 damage-taken sources.
   - Generate 3 instant **Auto-Highlights** (zero LLM tokens):
     - Survivability status (0 deaths green pill, or death count + killing blow warning pill).
     - Combat potion economy (count non-healing combat potions vs. `floor(durationSec / 300)` ceiling).
     - Top 3 abilities combined damage share %.

## 3. UI & Visual Design Spec

Build a crisp, high-craft Mythic+ dashboard aesthetic (inspired by Raider.IO + Details! + Warcraft Logs) that respects host light/dark theme variables (with a rich dark obsidian `#0e1017` / indigo `#6366f1` / violet `#a855f7` default):

- **Header:** App badge (`M+`), title (`Mythic+ Coach`), `+ Character` toggle button, and `↻ Rescan` primary button.
- **Controls Bar:**
  - Saved character switcher pills (with live green dot on active character and `×` remove button).
  - Collapsible `+ Character` form (`Character`, `Realm`, `Region` selector `EU/US/KR/TW/CN`, `Save`).
  - Quick `Paste WCL report URL or 16-char code` input + `Load` button.
- **Responsive Layout:**
  - Wide screens (`>= 760px`): 2-column dashboard — **Left column (330px):** Recent Mythic+ Keys list with `All` / `Timed` filter; **Right column (`1fr`):** Party Roster card on top + Live Player Analysis card below.
  - Narrow side-pane (`< 760px`): Clean single-column stack.
- **Key List:**
  - Tiered color-coded keystone badges: `<15` emerald, `+15–17` sapphire blue, `+18–19` mythic violet, `+20+` legendary gold.
  - Dungeon name, duration (`mm:ss`), relative time (`25m ago`), and `Timed +1/+2/+3` or `%` badge.
  - Auto-selects the newest key and the active character on initial load.
- **Party Roster Card:**
  - Optional **Reference WCL URL** input (appended to the coaching prompt for side-by-side comparison).
  - **Details!-style proportional DPS bars** rendered behind each player row, tinted with authentic WoW class colors (`Mage #3FC7EB`, `Hunter #AAD372`, `DeathKnight #C41E3A`, `Paladin #F48CBA`, `Priest #E2E8F0`, `DemonHunter #A330C9`, `Druid #FF7C0A`, `Evoker #33937F`, `Monk #00FF98`, `Rogue #FFF468`, `Shaman #0070DD`, `Warlock #8788EE`, `Warrior #C69B6D`).
  - Tabular numerals (`font-variant-numeric: tabular-nums`) for DPS, HPS, deaths, and interrupts.
  - Clicking **any player row** (or `Analyze`) immediately loads their Live Player Analysis card.
  - Always-visible action button on every player: **`AI Coach`** (sends directly to chat when supported) or **`Copy Prompt`** (copies the exact `/mplus-wcl-coach Coach **<Name>** (<Spec> <Class>) in **<Dungeon> +<Key>** — Report \`<code>\`, Fight #<id>.` prompt to clipboard), plus **`Attach`** (when context attachment is supported) and **`WCL ↗`**.
- **Live Player Analysis Card:**
  - Player header (class-colored name, DPS, total damage, `WCL ↗`, `Deep AI Coach` / `Copy Coach Prompt`).
  - Auto-Highlights pills (green/red/indigo status dots).
  - 4 interactive tabs: **Damage** (class-colored proportional ability bars + crit%), **Casts & CPM** (2-column grid), **Buff Uptime** (violet uptime bars), and **Deaths & Dmg Taken** (killing blow callouts + red damage-taken bars).

## 4. Verification Before Finishing

1. Verify syntax and bundle/build with zero errors.
2. Smoke-test the backend/server startup and confirm WCL GraphQL queries return live data (or clean error messages if credentials are missing).
3. Give me the exact command or config snippet to launch and use it in this harness.
