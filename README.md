# Mythic+ Warcraft Logs Coach (`mplus-coach`)

A portable **World of Warcraft Mythic+ AI Coaching Skill**, **Interactive Log Inspector UI**, and **UI Builder Prompt** powered by the **Warcraft Logs GraphQL API v2** and **MCP**.

Works with **Claude Code**, **Codex**, **Cursor**, **OpenCode**, **Windsurf**, and **Google Antigravity**.

---

## Quick Download

Download the ready-to-drop portable bundle (skill + UI builder prompt + optional MCP wrapper):
- **[downloads/mplus-wcl-coach-portable.zip](downloads/mplus-wcl-coach-portable.zip)**

---

## Repository Structure

```text
mplus-coach/
├── README.md
├── UI_BUILDER_PROMPT.md                    # Copy-paste prompt to build the M+ Coach UI in any harness
├── downloads/
│   └── mplus-wcl-coach-portable.zip        # Single-file portable bundle
├── mplus-wcl-coach/                        # Agent Skill (drop into your harness's skills folder)
│   ├── SKILL.md
│   └── references/
│       ├── data-ingestion.md
│       └── coaching-rubrics.md
├── scripts/
│   └── warcraftlogs-mcp-wrapper.mjs        # Optional stdio proxy for MCP clients that ignore structuredContent
└── mplus-coach-app/                        # Reference MCP App UI (side-pane / sidebar log & player picker)
    ├── package.json
    ├── scripts/build-ui.mjs
    └── src/
        ├── server.mjs
        ├── wcl.mjs
        ├── template.html
        └── ui.js
```

---

## 1. Install the Coaching Skill

Copy the `mplus-wcl-coach/` folder into your AI harness's skills directory:

| Harness | Global Skills Path | Project Skills Path |
| --- | --- | --- |
| **Claude Code** | `~/.claude/skills/mplus-wcl-coach/` | `.claude/skills/mplus-wcl-coach/` |
| **Codex / OpenCode / Agent Skills** | `~/.agents/skills/mplus-wcl-coach/` | `.agents/skills/mplus-wcl-coach/` |
| **Cursor** | `~/.cursor/skills/mplus-wcl-coach/` | `.cursor/skills/mplus-wcl-coach/` |
| **Google Antigravity** | `~/.gemini/config/skills/mplus-wcl-coach/` | `.agents/skills/mplus-wcl-coach/` |

### What the Skill Coaches
- **Triage & Health Check:** Overall vs. boss DPS, active combat time, deaths, interrupts, and external buffs (e.g. Power Infusion).
- **Side-by-Side Reference Comparison:** Active-time-normalized CPM, spell share, and root-cause attribution (Volume/ABC vs. Buff Uptime vs. Burst Alignment vs. Route Variance).
- **Cooldown, Hold & Consumable Economy:** Theoretical ceiling vs. actual casts, wasteful holds (> 20–30s), clipped sends on dying packs, trinket/potion/Lust alignment, and a dungeon-specific rule of thumb.
- **Boss Opener & GCD Gap Audit:** First 15–20s sequencing, canceled casts, GCD gaps > 1.7s, and a clean 12-global opener.
- **Role-Safe Tank Optimization:** Checks Deaths and Damage Taken before recommending offensive globals.
- **Next-Key Coaching Card:** Strictly capped at 3 high-ROI changes with exact Trigger, Habit, and Warcraft Logs verification metric.

---

## 2. Connect Warcraft Logs MCP

1. Create a free Warcraft Logs API v2 client at <https://www.warcraftlogs.com/api/clients/> to obtain `WCL_CLIENT_ID` and `WCL_CLIENT_SECRET`.
2. Add `warcraftlogs-mcp@latest` to your harness's MCP configuration (e.g. `mcp_config.json`, `.mcp.json`, or `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "warcraftlogs": {
      "command": "npx",
      "args": ["-y", "warcraftlogs-mcp@latest"],
      "env": {
        "WCL_CLIENT_ID": "<YOUR_CLIENT_ID>",
        "WCL_CLIENT_SECRET": "<YOUR_CLIENT_SECRET>"
      }
    }
  }
}
```

### Troubleshooting `structuredContent`
`warcraftlogs-mcp@latest` returns its payload in MCP's `structuredContent` field. If your harness's MCP client only passes standard `content` text blocks to the model (returning `"Structured Warcraft Logs evidence is available in structuredContent."`), launch it through the included zero-dependency wrapper:

```json
{
  "mcpServers": {
    "warcraftlogs": {
      "command": "node",
      "args": ["/absolute/path/to/scripts/warcraftlogs-mcp-wrapper.mjs"],
      "env": {
        "WCL_CLIENT_ID": "<YOUR_CLIENT_ID>",
        "WCL_CLIENT_SECRET": "<YOUR_CLIENT_SECRET>"
      }
    }
  }
}
```

---

## 3. Build or Run the Interactive M+ Coach UI

### Option A: Build for Any Harness (Claude Code, Cursor, Codex, OpenCode, etc.)
Paste **[UI_BUILDER_PROMPT.md](UI_BUILDER_PROMPT.md)** into your coding agent. It automatically adapts to build either:
- A native **MCP App** (`ui://` single-file side-pane / sidebar UI), or
- A standalone **`localhost` web dashboard** with a 1-click **Copy `/mplus-wcl-coach` Prompt** button.

### Option B: Run the Included Reference MCP App (`mplus-coach-app/`)
```bash
cd mplus-coach-app
npm install
npm run build:ui
```
Then add `mplus-coach-ui` to your MCP config:
```json
{
  "mcpServers": {
    "mplus-coach-ui": {
      "command": "node",
      "args": ["/absolute/path/to/mplus-coach-app/src/server.mjs"],
      "env": {
        "WCL_CLIENT_ID": "<YOUR_CLIENT_ID>",
        "WCL_CLIENT_SECRET": "<YOUR_CLIENT_SECRET>"
      }
    }
  }
}
```
