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

const DEFAULT_STATE = {
  characters: [],
  activeCharacterKey: "",
  recentReferenceUrl: "",
};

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
  } catch {
    // Fall back to default state on corrupt JSON.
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

function errResult(message) {
  return {
    isError: true,
    content: [{ type: "text", text: message }],
    structuredContent: { error: message },
  };
}

const server = new McpServer(
  {
    name: "mplus-coach-ui",
    version: "1.0.0",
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
      "Open the interactive M+ Coach picker in the side pane to browse characters, recent Mythic+ keys, and party rosters, and launch coaching reviews with one click.",
    inputSchema: {
      reportCode: z.string().optional().describe("Optional 16-char WCL report code to pre-open."),
      fightID: z.number().int().positive().optional().describe("Optional fight ID to pre-select."),
      characterName: z.string().optional().describe("Optional character name to select."),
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
  async (args = {}) => {
    const state = loadState();
    return okResult("Opened M+ Coach picker panel.", {
      state,
      initialSelection: {
        reportCode: args.reportCode || null,
        fightID: args.fightID || null,
        characterName: args.characterName || null,
      },
    });
  }
);

// 3. App-only tools (visibility: ["app"]) — zero token cost to the model
const APP_ONLY_META = { ui: { visibility: ["app"] } };

server.registerTool(
  "wcl_get_state",
  {
    title: "Get saved M+ Coach state",
    description: "Returns saved characters and active selection.",
    inputSchema: {},
    _meta: APP_ONLY_META,
  },
  async () => {
    const state = loadState();
    return okResult("Loaded M+ Coach state.", { state });
  }
);

server.registerTool(
  "wcl_add_character",
  {
    title: "Add and validate WCL character",
    description: "Validates a character on Warcraft Logs and saves it to the picker.",
    inputSchema: {
      name: z.string().min(1),
      server: z.string().min(1),
      region: z.enum(["eu", "us", "kr", "tw", "cn"]),
    },
    _meta: APP_ONLY_META,
  },
  async ({ name, server: realm, region }) => {
    try {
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
    } catch (err) {
      return errResult(err instanceof Error ? err.message : String(err));
    }
  }
);

server.registerTool(
  "wcl_select_character",
  {
    title: "Select active character",
    description: "Sets the active saved character.",
    inputSchema: {
      key: z.string().min(1),
    },
    _meta: APP_ONLY_META,
  },
  async ({ key }) => {
    const state = loadState();
    state.activeCharacterKey = key;
    saveState(state);
    return okResult("Updated active character.", { state });
  }
);

server.registerTool(
  "wcl_remove_character",
  {
    title: "Remove saved character",
    description: "Removes a saved character from the picker.",
    inputSchema: {
      key: z.string().min(1),
    },
    _meta: APP_ONLY_META,
  },
  async ({ key }) => {
    const state = loadState();
    state.characters = state.characters.filter((c) => charKey(c) !== key);
    if (state.activeCharacterKey === key) {
      state.activeCharacterKey = state.characters[0] ? charKey(state.characters[0]) : "";
    }
    saveState(state);
    return okResult("Removed character.", { state });
  }
);

server.registerTool(
  "wcl_get_recent_keys",
  {
    title: "Fetch recent Mythic+ keys",
    description: "Fetches deduplicated recent Mythic+ keys for a character.",
    inputSchema: {
      name: z.string().min(1),
      serverSlug: z.string().min(1),
      region: z.string().min(2),
    },
    _meta: APP_ONLY_META,
  },
  async ({ name, serverSlug, region }) => {
    try {
      const result = await fetchRecentMythicPlusKeys(name, serverSlug, region, 15);
      return okResult(`Loaded ${result.keys.length} Mythic+ keys for ${name}.`, result);
    } catch (err) {
      return errResult(err instanceof Error ? err.message : String(err));
    }
  }
);

server.registerTool(
  "wcl_load_report",
  {
    title: "Load WCL report URL or code",
    description: "Parses a Warcraft Logs URL or 16-char code and lists its Mythic+ fights.",
    inputSchema: {
      input: z.string().min(1),
    },
    _meta: APP_ONLY_META,
  },
  async ({ input }) => {
    try {
      const parsed = parseReportInput(input);
      if (!parsed) {
        return errResult("Invalid Warcraft Logs URL or 16-character report code.");
      }
      const result = await fetchReportFights(parsed.code);
      return okResult(`Loaded report ${parsed.code}.`, {
        ...result,
        requestedFight: parsed.fight,
      });
    } catch (err) {
      return errResult(err instanceof Error ? err.message : String(err));
    }
  }
);

server.registerTool(
  "wcl_get_key_players",
  {
    title: "Fetch key party roster and stats",
    description: "Fetches the 5-player roster, specs, ilvl, DPS, HPS, deaths, and interrupts for a Mythic+ fight.",
    inputSchema: {
      reportCode: z.string().min(16).max(16),
      fightID: z.number().int().positive(),
    },
    _meta: APP_ONLY_META,
  },
  async ({ reportCode, fightID }) => {
    try {
      const result = await fetchKeyPlayers(reportCode, fightID);
      return okResult(`Loaded ${result.players.length} players for ${result.dungeon} +${result.keystoneLevel}.`, result);
    } catch (err) {
      return errResult(err instanceof Error ? err.message : String(err));
    }
  }
);

server.registerTool(
  "wcl_get_player_analysis",
  {
    title: "Fetch live player breakdown",
    description: "Fetches ability damage share, casts/CPM, buffs, deaths, damage taken, and instant highlights for one player in a Mythic+ fight.",
    inputSchema: {
      reportCode: z.string().min(16).max(16),
      fightID: z.number().int().positive(),
      playerID: z.number().int().positive(),
    },
    _meta: APP_ONLY_META,
  },
  async ({ reportCode, fightID, playerID }) => {
    try {
      const result = await fetchPlayerAnalysis(reportCode, fightID, playerID);
      return okResult(`Loaded live breakdown for ${result.player.name}.`, result);
    } catch (err) {
      return errResult(err instanceof Error ? err.message : String(err));
    }
  }
);

const transport = new StdioServerTransport();
await server.connect(transport);
