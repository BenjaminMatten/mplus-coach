import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";

const CLASS_COLORS = {
  DeathKnight: "#C41E3A",
  DemonHunter: "#A330C9",
  Druid: "#FF7C0A",
  Evoker: "#33937F",
  Hunter: "#AAD372",
  Mage: "#3FC7EB",
  Monk: "#00FF98",
  Paladin: "#F48CBA",
  Priest: "#E2E8F0",
  Rogue: "#FFF468",
  Shaman: "#0070DD",
  Warlock: "#8788EE",
  Warrior: "#C69B6D",
};

const app = new App({ name: "M+ Coach", version: "1.1.0" }, {});

const ui = {
  charBar: document.getElementById("char-bar"),
  addForm: document.getElementById("add-form"),
  btnAddToggle: document.getElementById("btn-add-toggle"),
  btnRescan: document.getElementById("btn-rescan"),
  btnSaveChar: document.getElementById("btn-save-char"),
  inName: document.getElementById("in-name"),
  inRealm: document.getElementById("in-realm"),
  inRegion: document.getElementById("in-region"),
  urlForm: document.getElementById("url-form"),
  inUrl: document.getElementById("in-url"),
  btnLoadUrl: document.getElementById("btn-load-url"),
  statusBanner: document.getElementById("status-banner"),
  statusText: document.getElementById("status-text"),
  btnDismissStatus: document.getElementById("btn-dismiss-status"),
  rosterSlot: document.getElementById("roster-slot"),
  analysisSlot: document.getElementById("analysis-slot"),
  keysHeading: document.getElementById("keys-heading"),
  keyList: document.getElementById("key-list"),
  filterAll: document.getElementById("filter-all"),
  filterTimed: document.getElementById("filter-timed"),
};

let savedState = { characters: [], activeCharacterKey: "" };
let keys = [];
let keySourceLabel = "Recent Mythic+ Keys";
let filterMode = "all";
let selectedKey = null; // { reportCode, fightID }
let loadedRoster = null;
let selectedPlayerId = null;
let loadedAnalysis = null;
let analysisTab = "damage"; // damage | casts | buffs | survival
let refUrlValue = "";
let capabilities = {};

function charKey(c) {
  return `${String(c.name).toLowerCase()}@${String(c.serverSlug).toLowerCase()}-${String(c.region).toLowerCase()}`;
}

function getActiveChar() {
  return (
    savedState.characters.find((c) => charKey(c) === savedState.activeCharacterKey) ||
    savedState.characters[0] ||
    null
  );
}

function showStatus(msg, kind = "info") {
  ui.statusText.textContent = msg;
  ui.statusBanner.className = `status-banner show ${kind}`;
}

function clearStatus() {
  ui.statusBanner.className = "status-banner";
}

function fmtDuration(ms) {
  const sec = Math.max(0, Math.round((ms || 0) / 1000));
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function fmtSec(sec) {
  const s = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function fmtK(num) {
  const n = Number(num || 0);
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function fmtRelTime(ms) {
  if (!ms) return "";
  const diffMin = Math.round((Date.now() - ms) / 60000);
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return `${diffH}h ago`;
  const diffD = Math.round(diffH / 24);
  return `${diffD}d ago`;
}

function keyTierClass(lvl) {
  if (lvl >= 20) return "tier-gold";
  if (lvl >= 18) return "tier-purple";
  if (lvl >= 15) return "tier-blue";
  return "";
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildCoachPrompt(roster, player) {
  const refLine = refUrlValue ? `\nReference log to compare against: ${refUrlValue}` : "";
  return `/mplus-wcl-coach Coach **${player.name}** (${player.spec || ""} ${player.className || ""}) in **${roster.dungeon} +${roster.keystoneLevel}** — Report \`${roster.reportCode}\`, Fight #${roster.fightID}.${refLine}`;
}

async function copyTextFallback(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  }
}

async function triggerDeepCoach(roster, player) {
  const prompt = buildCoachPrompt(roster, player);
  if (capabilities?.message) {
    try {
      await app.sendMessage({
        role: "user",
        content: [{ type: "text", text: prompt }],
      });
      showStatus(`Sent full AI coaching request for ${player.name} to chat.`, "info");
      return;
    } catch (err) {
      showStatus(`Could not send message: ${err.message || err}`, "error");
      return;
    }
  }
  // Global view fallback (no active conversation in global view)
  const copied = await copyTextFallback(prompt);
  if (copied) {
    showStatus(
      `Copied coaching prompt for ${player.name}! Paste it in any chat — or open M+ Coach from the side pane (+) to send with 1 click.`,
      "info"
    );
  } else {
    showStatus(`Prompt ready: ${prompt}`, "info");
  }
}

function renderChars() {
  const active = getActiveChar();
  const activeKey = active ? charKey(active) : "";

  if (!savedState.characters.length) {
    ui.charBar.innerHTML = `<span style="color:var(--text-secondary);font-size:12px;">No saved characters — click + Character</span>`;
    return;
  }

  ui.charBar.innerHTML = savedState.characters
    .map((c) => {
      const k = charKey(c);
      const isAct = k === activeKey;
      return `
        <div class="char-pill ${isAct ? "active" : ""}" data-select="${esc(k)}">
          <span class="dot"></span>
          <span>${esc(c.name)} <span style="opacity:.65">· ${esc(c.server)} (${esc(c.region.toUpperCase())})</span></span>
          <span class="remove" data-remove="${esc(k)}" title="Remove">×</span>
        </div>
      `;
    })
    .join("");

  ui.charBar.querySelectorAll("[data-select]").forEach((el) => {
    el.addEventListener("click", async (ev) => {
      const rem = ev.target.closest("[data-remove]");
      if (rem) {
        ev.stopPropagation();
        await removeCharacter(rem.dataset.remove);
        return;
      }
      await selectCharacter(el.dataset.select);
    });
  });
}

function renderKeys() {
  ui.keysHeading.textContent = keySourceLabel;
  const visible = filterMode === "timed" ? keys.filter((k) => k.kill) : keys;

  if (!visible.length) {
    ui.keyList.innerHTML = `<div class="empty"><strong>No Mythic+ keys found</strong>Click Rescan or paste a Warcraft Logs report URL above.</div>`;
    return;
  }

  ui.keyList.innerHTML = visible
    .map((k) => {
      const isSel =
        selectedKey &&
        selectedKey.reportCode === k.reportCode &&
        selectedKey.fightID === k.fightID;
      const tier = keyTierClass(k.keystoneLevel);
      const badgeHtml = k.kill
        ? `<span class="badge timed">Timed${k.keystoneBonus > 0 ? ` +${k.keystoneBonus}` : ""}</span>`
        : `<span class="badge depleted">${Math.round(k.fightPercentage || 0)}%</span>`;

      return `
        <div class="key-row ${isSel ? "selected" : ""}" data-code="${esc(k.reportCode)}" data-fight="${k.fightID}">
          <div class="key-level ${tier}">+${k.keystoneLevel}</div>
          <div class="key-main">
            <div class="key-dungeon">${esc(k.dungeon)}</div>
            <div class="key-sub">
              <span>${fmtDuration(k.durationMs)}</span>
              <span>·</span>
              <span>${fmtRelTime(k.startTimeMs)}</span>
            </div>
          </div>
          <div>${badgeHtml}</div>
        </div>
      `;
    })
    .join("");

  ui.keyList.querySelectorAll(".key-row").forEach((row) => {
    row.addEventListener("click", () => {
      loadRoster(row.dataset.code, Number(row.dataset.fight));
    });
  });
}

function renderRoster(loading = false) {
  if (loading) {
    ui.rosterSlot.innerHTML = `
      <div class="card">
        <div class="empty"><span class="spinner"></span>Loading party roster & meters...</div>
      </div>
    `;
    return;
  }

  if (!loadedRoster) {
    ui.rosterSlot.innerHTML = `
      <div class="card">
        <div class="empty">
          <strong>Select a Mythic+ key to inspect the roster</strong>
          Click any key on the left (or paste a WCL report URL) to see DPS meters, deaths, and live player analysis.
        </div>
      </div>
    `;
    return;
  }

  const r = loadedRoster;
  const maxDps = Math.max(1, ...r.players.map((p) => p.dps || 0));
  const canMsg = Boolean(capabilities?.message);
  const canCtx = Boolean(capabilities?.updateModelContext);
  const canLink = Boolean(capabilities?.openLinks);

  ui.rosterSlot.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">
            <span>${esc(r.dungeon)}</span>
            <span class="key-level ${keyTierClass(r.keystoneLevel)}" style="padding:2px 7px;font-size:12px;">+${r.keystoneLevel}</span>
            ${
              r.kill
                ? `<span class="badge timed">Timed${r.keystoneBonus > 0 ? ` +${r.keystoneBonus}` : ""}</span>`
                : `<span class="badge depleted">Incomplete</span>`
            }
          </div>
          <div class="card-meta">
            ${fmtDuration(r.durationMs)} · Report ${esc(r.reportCode)} #${r.fightID}${
              r.averageItemLevel ? ` · Avg ilvl ${r.averageItemLevel}` : ""
            } · Click any player to inspect live breakdown
          </div>
        </div>
        <div style="display:flex;gap:5px;">
          ${canLink ? `<button class="sm" id="btn-open-wcl" title="Open on Warcraft Logs">WCL ↗</button>` : ""}
        </div>
      </div>

      <div class="ref-row">
        <input id="in-ref-url" type="text" placeholder="Optional reference WCL URL for side-by-side comparison..." value="${esc(refUrlValue)}" />
      </div>

      <div class="player-list">
        ${r.players
          .map((p) => {
            const color = CLASS_COLORS[p.className] || "#e8ecf4";
            const pct = Math.max(6, Math.round(((p.dps || 0) / maxDps) * 100));
            const isSel = selectedPlayerId === p.id;
            return `
              <div class="player-row ${isSel ? "active" : ""}" data-player-id="${p.id}" style="--class-color:${color};--pct:${pct}%">
                <div class="player-bar"></div>
                <div class="player-info">
                  <div class="player-top">
                    <span class="player-name">${esc(p.name)}</span>
                    <span class="player-spec">${esc(p.spec || p.className)}${p.ilvl ? ` · ${p.ilvl}` : ""}</span>
                  </div>
                  <div class="player-stats">
                    <span class="stat-dps">${fmtK(p.dps)} DPS</span>
                    <span>${fmtK(p.hps)} HPS</span>
                    <span class="stat-deaths ${p.deaths > 0 ? "bad" : "clean"}">${p.deaths} death${p.deaths === 1 ? "" : "s"}</span>
                    <span>${p.interrupts} int</span>
                  </div>
                </div>
                <div class="player-actions">
                  <button class="sm" data-inspect="${p.id}" title="View live ability, cast, buff & death breakdown">Analyze</button>
                  ${canCtx ? `<button class="sm" data-attach="${p.id}" title="Attach to next chat message">Attach</button>` : ""}
                  <button class="sm primary" data-coach="${p.id}" title="${canMsg ? "Run full AI coaching in chat" : "Copy /mplus-wcl-coach prompt"}">${canMsg ? "AI Coach" : "Copy Prompt"}</button>
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    </div>
  `;

  const refInput = document.getElementById("in-ref-url");
  if (refInput) {
    refInput.addEventListener("input", () => {
      refUrlValue = refInput.value.trim();
    });
  }

  document.getElementById("btn-open-wcl")?.addEventListener("click", () => {
    app.openLink({ url: r.url });
  });

  // Clicking anywhere on a player row loads their live analysis
  ui.rosterSlot.querySelectorAll(".player-row").forEach((row) => {
    row.addEventListener("click", (ev) => {
      if (ev.target.closest("button")) return;
      loadPlayerAnalysis(r.reportCode, r.fightID, Number(row.dataset.playerId));
    });
  });

  ui.rosterSlot.querySelectorAll("[data-inspect]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      loadPlayerAnalysis(r.reportCode, r.fightID, Number(btn.dataset.inspect));
    });
  });

  ui.rosterSlot.querySelectorAll("[data-coach]").forEach((btn) => {
    btn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const pid = Number(btn.dataset.coach);
      const p = r.players.find((x) => x.id === pid);
      if (p) await triggerDeepCoach(r, p);
    });
  });

  ui.rosterSlot.querySelectorAll("[data-attach]").forEach((btn) => {
    btn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const pid = Number(btn.dataset.attach);
      const p = r.players.find((x) => x.id === pid);
      if (!p) return;
      const ctxText = `Selected Mythic+ Log Context:\n- Report: ${r.reportCode} (Fight #${r.fightID})\n- Dungeon: ${r.dungeon} +${r.keystoneLevel} (${r.kill ? "Timed" : "Incomplete"}, ${fmtDuration(r.durationMs)})\n- Player: ${p.name} (${p.spec || ""} ${p.className || ""}, ilvl ${p.ilvl || "?"}, ${fmtK(p.dps)} DPS, ${p.deaths ?? 0} deaths, ${p.interrupts ?? 0} interrupts)${refUrlValue ? `\n- Reference Log: ${refUrlValue}` : ""}`;
      try {
        await app.updateModelContext({
          content: [
            {
              type: "text",
              text: ctxText,
              _meta: {
                "com.google.antigravity/ui": {
                  label: `${r.dungeon} +${r.keystoneLevel} · ${p.name}`,
                },
              },
            },
          ],
        });
        showStatus(`Attached ${p.name} (${r.dungeon} +${r.keystoneLevel}) to your next message.`, "info");
      } catch (err) {
        showStatus(`Could not attach context: ${err.message || err}`, "error");
      }
    });
  });
}

function renderAnalysis(loading = false) {
  if (loading) {
    ui.analysisSlot.innerHTML = `
      <div class="card">
        <div class="empty"><span class="spinner"></span>Analyzing player damage, casts, buffs & deaths...</div>
      </div>
    `;
    return;
  }

  if (!loadedAnalysis) {
    ui.analysisSlot.innerHTML = "";
    return;
  }

  const a = loadedAnalysis;
  const color = CLASS_COLORS[a.player.className] || "#6366f1";
  const canMsg = Boolean(capabilities?.message);
  const canLink = Boolean(capabilities?.openLinks);
  const rosterPlayer = loadedRoster?.players?.find((p) => p.id === a.player.id) || a.player;

  let tabBody = "";
  if (analysisTab === "damage") {
    const maxShare = Math.max(1, ...a.topAbilities.map((x) => x.share || 0));
    tabBody = `
      <div class="ability-list">
        ${a.topAbilities
          .map((ab) => {
            const pct = Math.max(4, Math.round((ab.share / maxShare) * 100));
            return `
              <div class="ability-row" style="--bar-color:${color};--pct:${pct}%">
                <div class="ability-bar"></div>
                <div class="ability-left">
                  <span class="ability-name">${esc(ab.name)}</span>
                  <span class="ability-sub">${ab.uses ? `${ab.uses} casts` : `${ab.hits} hits`}${ab.critPct != null ? ` · ${ab.critPct}% crit` : ""}</span>
                </div>
                <div class="ability-right">
                  <span>${fmtK(ab.total)}</span>
                  <span class="ability-share">${ab.share}%</span>
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  } else if (analysisTab === "casts") {
    tabBody = `
      <div class="grid-2">
        ${a.casts
          .map(
            (c) => `
          <div class="mini-stat">
            <span class="k" title="${esc(c.name)}">${esc(c.name)}</span>
            <span class="v">${c.total} <span style="color:var(--text-secondary);font-weight:500">(${c.cpm}/m)</span></span>
          </div>
        `
          )
          .join("")}
      </div>
    `;
  } else if (analysisTab === "buffs") {
    tabBody = a.topBuffs.length
      ? `
      <div class="ability-list">
        ${a.topBuffs
          .map(
            (b) => `
          <div class="ability-row" style="--bar-color:#a855f7;--pct:${Math.min(100, Math.round(b.uptimePct))}%">
            <div class="ability-bar"></div>
            <div class="ability-left">
              <span class="ability-name">${esc(b.name)}</span>
              <span class="ability-sub">${b.uses} procs</span>
            </div>
            <div class="ability-right">${b.uptimePct}%</div>
          </div>
        `
          )
          .join("")}
      </div>
    `
      : `<div class="empty">No active buff uptime data available.</div>`;
  } else if (analysisTab === "survival") {
    const deathsHtml = a.deaths.length
      ? a.deaths
          .map(
            (d) => `
          <div class="hl-pill warn">
            <span class="hl-dot"></span>
            <span><strong>@${fmtSec(d.timeSec)}</strong> — Killed by <strong>${esc(d.killingBlow)}</strong> (overkill ${fmtK(d.overkill)}, ${(d.windowMs / 1000).toFixed(2)}s window)</span>
          </div>
        `
          )
          .join("")
      : `<div class="hl-pill good"><span class="hl-dot"></span><span><strong>0 Deaths</strong> — Survived the entire key cleanly.</span></div>`;

    const dtMax = Math.max(1, ...a.damageTaken.map((d) => d.total || 0));
    const dtHtml = a.damageTaken
      .map(
        (d) => `
        <div class="ability-row" style="--bar-color:#f87171;--pct:${Math.max(5, Math.round((d.total / dtMax) * 100))}%">
          <div class="ability-bar"></div>
          <div class="ability-left">
            <span class="ability-name">${esc(d.name)}</span>
            <span class="ability-sub">${d.hits} hits</span>
          </div>
          <div class="ability-right">${fmtK(d.total)}</div>
        </div>
      `
      )
      .join("");

    tabBody = `
      <div class="highlights" style="margin-bottom:8px;">${deathsHtml}</div>
      <div class="section-title" style="margin-bottom:6px;">Top Damage Taken</div>
      <div class="ability-list">${dtHtml || `<div class="empty">No damage taken data.</div>`}</div>
    `;
  }

  ui.analysisSlot.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">
            <span style="color:${color}">${esc(a.player.name)}</span>
            <span style="font-size:12px;font-weight:600;color:var(--text-secondary)">${fmtK(a.player.dps)} DPS · ${fmtK(a.player.totalDamage)} dmg</span>
          </div>
          <div class="card-meta">${esc(a.dungeon)} +${a.keystoneLevel} · Live Warcraft Logs Breakdown</div>
        </div>
        <div style="display:flex;gap:6px;">
          ${canLink ? `<button class="sm" id="btn-player-wcl">WCL ↗</button>` : ""}
          <button class="sm primary" id="btn-deep-coach">${canMsg ? "Deep AI Coach" : "Copy Coach Prompt"}</button>
        </div>
      </div>

      <div class="highlights">
        ${a.highlights
          .map(
            (h) => `
          <div class="hl-pill ${h.kind}">
            <span class="hl-dot"></span>
            <span>${esc(h.text)}</span>
          </div>
        `
          )
          .join("")}
      </div>

      <div class="tabs">
        <button class="tab-btn ${analysisTab === "damage" ? "active" : ""}" data-tab="damage">Damage (${a.topAbilities.length})</button>
        <button class="tab-btn ${analysisTab === "casts" ? "active" : ""}" data-tab="casts">Casts & CPM</button>
        <button class="tab-btn ${analysisTab === "buffs" ? "active" : ""}" data-tab="buffs">Buff Uptime</button>
        <button class="tab-btn ${analysisTab === "survival" ? "active" : ""}" data-tab="survival">Deaths (${a.deaths.length}) & Dmg Taken</button>
      </div>

      <div>${tabBody}</div>
    </div>
  `;

  ui.analysisSlot.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      analysisTab = btn.dataset.tab;
      renderAnalysis(false);
    });
  });

  document.getElementById("btn-player-wcl")?.addEventListener("click", () => {
    app.openLink({ url: a.url });
  });

  document.getElementById("btn-deep-coach")?.addEventListener("click", async () => {
    if (loadedRoster) {
      await triggerDeepCoach(loadedRoster, rosterPlayer);
    }
  });
}

async function callTool(name, args = {}) {
  const res = await app.callServerTool({ name, arguments: args });
  if (res.isError) {
    const msg = res.structuredContent?.error || res.content?.[0]?.text || "Tool call failed";
    throw new Error(msg);
  }
  return res.structuredContent || {};
}

async function fetchKeysForActiveChar() {
  const ch = getActiveChar();
  if (!ch) {
    keys = [];
    renderKeys();
    return;
  }
  ui.btnRescan.disabled = true;
  ui.keyList.innerHTML = `<div class="empty"><span class="spinner"></span>Scanning recent keys for ${esc(ch.name)}...</div>`;
  clearStatus();
  try {
    const data = await callTool("wcl_get_recent_keys", {
      name: ch.name,
      serverSlug: ch.serverSlug,
      region: ch.region,
    });
    keys = data.keys || [];
    keySourceLabel = `Recent Keys · ${ch.name} (${ch.server})`;
    renderKeys();
    // Auto-select the newest key on first load for instant gratification
    if (!selectedKey && keys.length) {
      await loadRoster(keys[0].reportCode, keys[0].fightID);
    }
  } catch (err) {
    showStatus(err.message, "error");
    ui.keyList.innerHTML = `<div class="empty">Failed to load keys.</div>`;
  } finally {
    ui.btnRescan.disabled = false;
  }
}

async function loadRoster(reportCode, fightID) {
  selectedKey = { reportCode, fightID };
  selectedPlayerId = null;
  loadedAnalysis = null;
  renderKeys();
  renderRoster(true);
  renderAnalysis(false);
  clearStatus();
  try {
    loadedRoster = await callTool("wcl_get_key_players", { reportCode, fightID });
    renderRoster(false);
    // Auto-open live analysis for the active character (or top DPS)
    const activeChar = getActiveChar();
    const match =
      (activeChar &&
        loadedRoster.players.find(
          (p) => p.name.toLowerCase() === activeChar.name.toLowerCase()
        )) ||
      loadedRoster.players[0];
    if (match) {
      await loadPlayerAnalysis(reportCode, fightID, match.id);
    }
  } catch (err) {
    loadedRoster = null;
    renderRoster(false);
    showStatus(err.message, "error");
  }
}

async function loadPlayerAnalysis(reportCode, fightID, playerID) {
  selectedPlayerId = playerID;
  renderRoster(false);
  renderAnalysis(true);
  clearStatus();
  try {
    loadedAnalysis = await callTool("wcl_get_player_analysis", {
      reportCode,
      fightID,
      playerID,
    });
    renderAnalysis(false);
  } catch (err) {
    loadedAnalysis = null;
    renderAnalysis(false);
    showStatus(err.message, "error");
  }
}

async function selectCharacter(key) {
  try {
    const data = await callTool("wcl_select_character", { key });
    if (data.state) savedState = data.state;
    loadedRoster = null;
    loadedAnalysis = null;
    selectedKey = null;
    selectedPlayerId = null;
    renderChars();
    renderRoster(false);
    renderAnalysis(false);
    await fetchKeysForActiveChar();
  } catch (err) {
    showStatus(err.message, "error");
  }
}

async function removeCharacter(key) {
  if (!window.confirm(`Remove tracked character "${key}" from M+ Coach?`)) {
    return;
  }
  try {
    const data = await callTool("wcl_remove_character", { key, confirmed: true });
    if (data.state) savedState = data.state;
    selectedKey = null;
    loadedRoster = null;
    loadedAnalysis = null;
    renderChars();
    renderRoster(false);
    renderAnalysis(false);
    await fetchKeysForActiveChar();
  } catch (err) {
    showStatus(err.message, "error");
  }
}

// Event listeners
ui.btnAddToggle.addEventListener("click", () => {
  ui.addForm.classList.toggle("hidden");
  if (!ui.addForm.classList.contains("hidden")) ui.inName.focus();
});

ui.btnRescan.addEventListener("click", () => fetchKeysForActiveChar());
ui.btnDismissStatus.addEventListener("click", clearStatus);

ui.filterAll.addEventListener("click", () => {
  filterMode = "all";
  ui.filterAll.classList.add("active");
  ui.filterTimed.classList.remove("active");
  renderKeys();
});

ui.filterTimed.addEventListener("click", () => {
  filterMode = "timed";
  ui.filterTimed.classList.add("active");
  ui.filterAll.classList.remove("active");
  renderKeys();
});

ui.addForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  ui.btnSaveChar.disabled = true;
  clearStatus();
  try {
    const data = await callTool("wcl_add_character", {
      name: ui.inName.value.trim(),
      server: ui.inRealm.value.trim(),
      region: ui.inRegion.value,
    });
    if (data.state) savedState = data.state;
    ui.inName.value = "";
    ui.inRealm.value = "";
    ui.addForm.classList.add("hidden");
    selectedKey = null;
    renderChars();
    await fetchKeysForActiveChar();
  } catch (err) {
    showStatus(err.message, "error");
  } finally {
    ui.btnSaveChar.disabled = false;
  }
});

ui.urlForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = ui.inUrl.value.trim();
  if (!input) return;
  ui.btnLoadUrl.disabled = true;
  clearStatus();
  try {
    const data = await callTool("wcl_load_report", { input });
    keys = data.keys || [];
    keySourceLabel = `Report ${data.reportCode}${data.title ? ` · ${data.title}` : ""}`;
    renderKeys();
    if (keys.length) {
      const target =
        data.requestedFight && data.requestedFight !== "last"
          ? keys.find((k) => k.fightID === data.requestedFight) || keys[0]
          : keys[0];
      if (target) await loadRoster(target.reportCode, target.fightID);
    }
  } catch (err) {
    showStatus(err.message, "error");
  } finally {
    ui.btnLoadUrl.disabled = false;
  }
});

// Register MCP App handlers BEFORE connect()
app.onhostcontextchanged = (ctx) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

let initializedFromTool = false;

app.ontoolresult = async (result) => {
  const sc = result?.structuredContent;
  if (sc?.state) {
    savedState = sc.state;
    renderChars();
  }
  initializedFromTool = true;
  if (sc?.initialSelection?.reportCode && sc?.initialSelection?.fightID) {
    await loadRoster(sc.initialSelection.reportCode, sc.initialSelection.fightID);
  }
  await fetchKeysForActiveChar();
};

(async () => {
  await app.connect();
  capabilities = app.getHostCapabilities() || {};
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);

  if (!initializedFromTool) {
    try {
      const data = await callTool("wcl_get_state", {});
      if (data.state) savedState = data.state;
      renderChars();
      await fetchKeysForActiveChar();
    } catch (err) {
      showStatus(err.message, "error");
    }
  }
})();
