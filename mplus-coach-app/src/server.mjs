import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import {
  fetchKeyPlayers,
  fetchPlayerAnalysis,
  fetchRecentMythicPlusKeys,
  fetchReportFights,
  lookupCharacter,
  parseReportInput,
} from "./wcl.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..");
const STATE_PATH = path.join(ROOT_DIR, "data", "state.json");
const APP_HTML_PATH = process.env.MPLUS_APP_HTML || path.join(ROOT_DIR, "dist", "app.html");
const APP_URI = "ui://mplus-coach/app.html";

const RegionEnum = z.enum(["eu", "us", "kr", "tw", "cn"]);
const ReportCodeSchema = z
  .string()
  .regex(/^[A-Za-z0-9]{16}$/, "Must be a 16-character alphanumeric Warcraft Logs report code.");

const DEFAULT_STATE = {
  characters: [],
  activeCharacterKey: "",
  recentReferenceUrl: "",
};

const SENSITIVE_KEYS = new Set([
  "authorization",
  "token",
  "secret",
  "password",
  "api_key",
  "client_secret",
  "email",
]);

function redactValue(value) {
  if (typeof value === "string") {
    return value
      .replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[REDACTED_EMAIL]")
      .replace(/\b[A-Za-z][A-Za-z0-9]{2,15}#[0-9]{4,7}\b/g, "[REDACTED_BATTLETAG]")
      .replace(/\b(?:Bearer|Basic)\s+[A-Za-z0-9\-._~+/]+=*/gi, "[REDACTED_AUTH]");
  }
  if (Array.isArray(value)) return value.map(redactValue);
  if (value && typeof value === "object") {
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      out[k] = SENSITIVE_KEYS.has(k.toLowerCase()) ? "[REDACTED]" : redactValue(v);
    }
    return out;
  }
  return value;
}

function logJson(severity, eventType, message, fields = {}) {
  // Always write structured JSON logs to stderr so MCP stdio JSON-RPC on stdout stays clean.
  const entry = {
    timestamp: new Date().toISOString(),
    severity,
    logger: "mplus_coach_mcp_server",
    event_type: eventType,
    message: redactValue(message),
    ...redactValue(fields),
  };
  process.stderr.write(`${JSON.stringify(entry)}\n`);
}

function withObservedTool(toolName, handler) {
  return async (args = {}) => {
    const correlationId = crypto.randomUUID();
    const startMs = Date.now();
    logJson("INFO", "tool_intent", `Executing MCP tool ${toolName}`, {
      correlation_id: correlationId,
      tool_name: toolName,
      planned_args: args,
    });
    try {
      const result = await handler(args);
      const outcomeStatus = result?.isError ? "error" : "ok";
      logJson("INFO", "tool_outcome", `Completed MCP tool ${toolName}`, {
        correlation_id: correlationId,
        tool_name: toolName,
        outcome_status: outcomeStatus,
        latency_ms: Date.now() - startMs,
      });
      return result;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      logJson("ERROR", "tool_outcome", `MCP tool ${toolName} threw an error`, {
        correlation_id: correlationId,
        tool_name: toolName,
        outcome_status: "error",
        latency_ms: Date.now() - startMs,
        error_message: msg,
      });
      return errResult(
        msg,
        "Verify the Warcraft Logs report code, realm/region, and WCL credentials, then retry."
      );
    }
  };
}

function charKey(c) {
  return `${String(c.name).toLowerCase()}@${String(c.serverSlug).toLowerCase()}-${String(c.region).toLowerCase()}`;
}

function loadState() {
  try {
    if (fs.existsSync(STATE_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(STATE_PATH, "utf8"));
      if (parsed && Array.isArray(parsed.characters)) {
        return { ...DEFAULT_STATE, ...parsed };
      }
    }
  } catch (err) {
    logJson("WARNING", "state_load_fallback", "Corrupt state.json; falling back to defaults.", {
      error_message: err instanceof Error ? err.message : String(err),
    });
  }
  return structuredClone(DEFAULT_STATE);
}

function saveState(state) {
  fs.mkdirSync(path.dirname(STATE_PATH), { recursive: true });
  fs.writeFileSync(STATE_PATH, JSON.stringify(state, null, 2), "utf8");
}

function okResult(summaryText, structuredContent) {
  return {
    content: [{ type: "text", text: summaryText }],
    structuredContent,
  };
}

function errResult(message, recoveryHint = "Check the input parameters and retry.") {
  return {
    isError: true,
    content: [{ type: "text", text: `${message} Next step: ${recoveryHint}` }],
    structuredContent: {
      status: "error",
      error: message,
      recoveryHint,
    },
  };
}

const server = new McpServer(
  {
    name: "mplus-coach-ui",
    version: "2.0.0",
  },
  {
    capabilities: {
      resources: {},
      tools: {},
    },
  }
);

// 1. Register the UI HTML resource
server.registerResource(
  "mplus-coach-app",
  APP_URI,
  {
    title: "M+ Coach Picker",
    description: "Interactive Mythic+ Warcraft Logs key and player picker side panel.",
    mimeType: "text/html;profile=mcp-app",
    _meta: {
      ui: {
        prefersBorder: false,
      },
    },
  },
  async () => {
    const html = fs.existsSync(APP_HTML_PATH)
      ? fs.readFileSync(APP_HTML_PATH, "utf8")
      : "<!doctype html><html><body><p>Run npm run build:ui to build dist/app.html</p></body></html>";
    return {
      contents: [
        {
          uri: APP_URI,
          mimeType: "text/html;profile=mcp-app",
          text: html,
        },
      ],
    };
  }
);

// 2. Main entrypoint tool (aux_pane + global sidebar + model-callable)
server.registerTool(
  "open_mplus_coach",
  {
    title: "M+ Coach",
    description:
      "Open the interactive M+ Coach picker in the side pane to browse characters, recent Mythic+ keys, and party rosters, and launch coaching reviews with one click. Returns `{ state, initialSelection }`.",
    inputSchema: {
      reportCode: ReportCodeSchema.optional().describe(
        "Optional 16-char alphanumeric WCL report code to pre-open."
      ),
      fightID: z.number().int().positive().optional().describe("Optional positive fight ID to pre-select."),
      characterName: z.string().min(1).optional().describe("Optional character name to highlight."),
    },
    _meta: {
      ui: {
        resourceUri: APP_URI,
      },
      "com.google.antigravity/ui": {
        entrypoints: [
          { type: "aux_pane", title: "M+ Coach", hideFloatingComposer: true },
          { type: "global", title: "M+ Coach" },
        ],
      },
    },
  },
  withObservedTool("open_mplus_coach", async (args = {}) => {
    const state = loadState();
    return okResult("Opened M+ Coach picker panel.", {
      state,
      initialSelection: {
        reportCode: args.reportCode || null,
        fightID: args.fightID || null,
        characterName: args.characterName || null,
      },
    });
  })
);

// 3. App-only tools (visibility: ["app"]) — zero token cost to the model
const APP_ONLY_META = { ui: { visibility: ["app"] } };

server.registerTool(
  "wcl_get_state",
  {
    title: "Get saved M+ Coach state",
    description:
      "Loads the persisted saved character list and active character selection from local state.json. Returns `{ state: { characters, activeCharacterKey, recentReferenceUrl } }`.",
    inputSchema: {},
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_get_state", async () => {
    const state = loadState();
    return okResult("Loaded M+ Coach state.", { state });
  })
);

server.registerTool(
  "wcl_add_character",
  {
    title: "Add and validate WCL character",
    description:
      "Validates a WoW character on Warcraft Logs v2 and persists it to the local character picker. Returns `{ character, state }` or a guided error.",
    inputSchema: {
      name: z.string().min(1).describe("Exact WoW character name without realm suffix."),
      server: z.string().min(1).describe("WoW realm display name or slug (e.g. 'Tarren Mill')."),
      region: RegionEnum.describe("Warcraft Logs region code: eu, us, kr, tw, or cn."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_add_character", async ({ name, server: realm, region }) => {
    const ch = await lookupCharacter(name, realm, region);
    const state = loadState();
    const key = charKey(ch);
    const existingIdx = state.characters.findIndex((c) => charKey(c) === key);
    const record = {
      name: ch.name,
      server: ch.server,
      serverSlug: ch.serverSlug,
      region: ch.region,
    };
    if (existingIdx >= 0) {
      state.characters[existingIdx] = record;
    } else {
      state.characters.unshift(record);
    }
    state.activeCharacterKey = key;
    saveState(state);
    return okResult(`Saved ${ch.name} (${ch.server} - ${ch.region.toUpperCase()}).`, {
      character: record,
      state,
    });
  })
);

server.registerTool(
  "wcl_select_character",
  {
    title: "Select active character",
    description:
      "Sets the active saved character used for recent Mythic+ key scans. Returns `{ state }`.",
    inputSchema: {
      key: z
        .string()
        .min(1)
        .describe("Canonical saved character key formatted as `name@server-slug-region`."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_select_character", async ({ key }) => {
    const state = loadState();
    state.activeCharacterKey = key;
    saveState(state);
    return okResult("Updated active character.", { state });
  })
);

server.registerTool(
  "wcl_remove_character",
  {
    title: "Remove saved character",
    description:
      "Deletes a saved character from the local picker after explicit user confirmation (`confirmed: true`). Returns `{ state }`.",
    inputSchema: {
      key: z
        .string()
        .min(1)
        .describe("Canonical saved character key (`name@server-slug-region`) to delete."),
      confirmed: z
        .boolean()
        .optional()
        .describe("Must be true after explicit human confirmation before deleting state."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_remove_character", async ({ key, confirmed }) => {
    if (confirmed !== true) {
      return errResult(
        `Deletion of character '${key}' requires explicit human confirmation.`,
        "Prompt the user to confirm deletion and retry with confirmed=true."
      );
    }
    const state = loadState();
    state.characters = state.characters.filter((c) => charKey(c) !== key);
    if (state.activeCharacterKey === key) {
      state.activeCharacterKey = state.characters[0] ? charKey(state.characters[0]) : "";
    }
    saveState(state);
    return okResult("Removed character.", { state });
  })
);

server.registerTool(
  "wcl_get_recent_keys",
  {
    title: "Fetch recent Mythic+ keys",
    description:
      "Fetches deduplicated recent Mythic+ keystone runs for a character from Warcraft Logs v2. Returns `{ character, keys }`.",
    inputSchema: {
      name: z.string().min(1).describe("Exact WoW character name."),
      serverSlug: z.string().min(1).describe("Normalized Warcraft Logs realm slug (e.g. 'tarren-mill')."),
      region: RegionEnum.describe("Warcraft Logs region code: eu, us, kr, tw, or cn."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_get_recent_keys", async ({ name, serverSlug, region }) => {
    const result = await fetchRecentMythicPlusKeys(name, serverSlug, region, 15);
    return okResult(`Loaded ${result.keys.length} Mythic+ keys for ${name}.`, result);
  })
);

server.registerTool(
  "wcl_load_report",
  {
    title: "Load WCL report URL or code",
    description:
      "Parses a Warcraft Logs report URL or 16-char code and lists its Mythic+ keystone fights. Returns `{ reportCode, title, owner, keys, requestedFight }`.",
    inputSchema: {
      input: z
        .string()
        .min(1)
        .describe("Full warcraftlogs.com/reports URL or bare 16-character report code."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_load_report", async ({ input }) => {
    const parsed = parseReportInput(input);
    if (!parsed) {
      return errResult(
        "Invalid Warcraft Logs URL or 16-character report code.",
        "Paste a full https://www.warcraftlogs.com/reports/<code> URL or a 16-character alphanumeric code."
      );
    }
    const result = await fetchReportFights(parsed.code);
    return okResult(`Loaded report ${parsed.code}.`, {
      ...result,
      requestedFight: parsed.fight,
    });
  })
);

server.registerTool(
  "wcl_get_key_players",
  {
    title: "Fetch key party roster and stats",
    description:
      "Fetches the 5-player roster, specs, item levels, DPS, HPS, deaths, and interrupts for a Mythic+ fight. Returns `{ reportCode, fightID, dungeon, keystoneLevel, players }`.",
    inputSchema: {
      reportCode: ReportCodeSchema.describe("16-character alphanumeric WCL report code."),
      fightID: z.number().int().positive().describe("Positive integer fight ID inside the report."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_get_key_players", async ({ reportCode, fightID }) => {
    const result = await fetchKeyPlayers(reportCode, fightID);
    return okResult(`Loaded ${result.players.length} players for ${result.dungeon} +${result.keystoneLevel}.`, result);
  })
);

server.registerTool(
  "wcl_get_player_analysis",
  {
    title: "Fetch live player breakdown",
    description:
      "Fetches ability damage share, casts/CPM, buff uptime, deaths, damage taken, and automated highlights for one player in a Mythic+ fight. Returns `{ player, highlights, topAbilities, casts, potions, topBuffs, deaths, damageTaken }`.",
    inputSchema: {
      reportCode: ReportCodeSchema.describe("16-character alphanumeric WCL report code."),
      fightID: z.number().int().positive().describe("Positive integer fight ID inside the report."),
      playerID: z.number().int().positive().describe("Positive integer WCL actor ID for the target player."),
    },
    _meta: APP_ONLY_META,
  },
  withObservedTool("wcl_get_player_analysis", async ({ reportCode, fightID, playerID }) => {
    const result = await fetchPlayerAnalysis(reportCode, fightID, playerID);
    return okResult(`Loaded live breakdown for ${result.player.name}.`, result);
  })
);

const transport = new StdioServerTransport();
await server.connect(transport);
