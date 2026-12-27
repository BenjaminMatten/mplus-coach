const TOKEN_URL = "https://www.warcraftlogs.com/oauth/token";
const API_URL = "https://www.warcraftlogs.com/api/v2/client";

let cachedToken = null;
let tokenExpiresAt = 0;

export function normalizeServerSlug(server) {
  return String(server || "")
    .trim()
    .toLowerCase()
    .replace(/'/g, "")
    .replace(/\s+/g, "-")
    .replace(/[^a-z0-9-]/g, "");
}

export function parseReportInput(input) {
  const raw = String(input || "").trim();
  if (!raw) return null;

  // Match full WCL URL
  const urlMatch = raw.match(/warcraftlogs\.com\/reports\/([A-Za-z0-9]{16})/i);
  if (urlMatch) {
    const fightMatch = raw.match(/[?#&]fight=(\d+|last)/i);
    return {
      code: urlMatch[1],
      fight: fightMatch ? (fightMatch[1] === "last" ? "last" : Number(fightMatch[1])) : null,
    };
  }

  // Bare 16-char report code
  if (/^[A-Za-z0-9]{16}$/.test(raw)) {
    return { code: raw, fight: null };
  }

  return null;
}

async function getAccessToken() {
  const now = Date.now();
  if (cachedToken && now < tokenExpiresAt - 60_000) {
    return cachedToken;
  }

  const clientId = process.env.WCL_CLIENT_ID;
  const clientSecret = process.env.WCL_CLIENT_SECRET;
  if (!clientId || !clientSecret) {
    throw new Error("Missing WCL_CLIENT_ID or WCL_CLIENT_SECRET environment variables.");
  }

  const basic = Buffer.from(`${clientId}:${clientSecret}`).toString("base64");
  const res = await fetch(TOKEN_URL, {
    method: "POST",
    headers: {
      Authorization: `Basic ${basic}`,
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: "grant_type=client_credentials",
  });

  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`WCL OAuth failed (${res.status}): ${text.slice(0, 200)}`);
  }

  const data = await res.json();
  cachedToken = data.access_token;
  tokenExpiresAt = now + (data.expires_in || 3600) * 1000;
  return cachedToken;
}

async function gql(query, variables = {}) {
  const token = await getAccessToken();
  const res = await fetch(API_URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query, variables }),
  });

  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`WCL GraphQL HTTP ${res.status}: ${text.slice(0, 200)}`);
  }

  const json = await res.json();
  if (json.errors?.length) {
    throw new Error(json.errors.map((e) => e.message).join("; "));
  }
  return json.data;
}

export async function lookupCharacter(name, server, region) {
  const slug = normalizeServerSlug(server);
  const altSlug = slug.replace(/-/g, "");
  const reg = String(region || "eu").trim().toLowerCase();

  const query = `
    query ($name: String!, $slug: String!, $region: String!) {
      characterData {
        character(name: $name, serverSlug: $slug, serverRegion: $region) {
          id
          name
          classID
          level
          server { name slug region { compactName slug } }
        }
      }
    }
  `;

  let data = await gql(query, { name: name.trim(), slug, region: reg });
  let ch = data?.characterData?.character;

  if (!ch && altSlug !== slug) {
    data = await gql(query, { name: name.trim(), slug: altSlug, region: reg });
    ch = data?.characterData?.character;
  }

  if (!ch) {
    throw new Error(`Character "${name}" on "${server}" (${reg.toUpperCase()}) not found on Warcraft Logs.`);
  }

  return {
    id: ch.id,
    name: ch.name,
    server: ch.server.name,
    serverSlug: ch.server.slug,
    region: ch.server.region.slug.toLowerCase(),
    classID: ch.classID,
    level: ch.level,
  };
}

export async function fetchRecentMythicPlusKeys(name, serverSlug, region, limit = 15) {
  const query = `
    query ($name: String!, $slug: String!, $region: String!, $limit: Int!) {
      characterData {
        character(name: $name, serverSlug: $slug, serverRegion: $region) {
          id
          name
          server { name slug region { compactName } }
          recentReports(limit: $limit) {
            data {
              code
              title
              startTime
              endTime
              owner { name }
              fights {
                id
                name
                startTime
                endTime
                kill
                difficulty
                keystoneLevel
                keystoneTime
                keystoneBonus
                fightPercentage
                encounterID
              }
            }
          }
        }
      }
    }
  `;

  const data = await gql(query, {
    name,
    slug: serverSlug,
    region: region.toLowerCase(),
    limit,
  });

  const ch = data?.characterData?.character;
  if (!ch) throw new Error(`Character ${name} (${serverSlug}-${region}) not found.`);

  const reports = ch.recentReports?.data || [];
  const rawKeys = [];

  for (const r of reports) {
    for (const f of r.fights || []) {
      if (!f.keystoneLevel || f.keystoneLevel <= 0) continue;
      const absStart = r.startTime + (f.startTime || 0);
      const durationMs = f.keystoneTime || Math.max(0, (f.endTime || 0) - (f.startTime || 0));
      rawKeys.push({
        reportCode: r.code,
        reportTitle: r.title,
        owner: r.owner?.name || "",
        fightID: f.id,
        dungeon: f.name,
        keystoneLevel: f.keystoneLevel,
        kill: Boolean(f.kill),
        keystoneBonus: f.keystoneBonus || 0,
        fightPercentage: f.fightPercentage ?? 100,
        durationMs,
        startTimeMs: absStart,
        encounterID: f.encounterID || 0,
      });
    }
  }

  // Sort newest first and deduplicate identical runs uploaded by multiple party members
  // (same dungeon + key level + kill status within 3 minutes of start time)
  rawKeys.sort((a, b) => b.startTimeMs - a.startTimeMs);
  const deduped = [];
  for (const k of rawKeys) {
    const dup = deduped.find(
      (d) =>
        d.dungeon === k.dungeon &&
        d.keystoneLevel === k.keystoneLevel &&
        d.kill === k.kill &&
        Math.abs(d.startTimeMs - k.startTimeMs) < 180_000
    );
    if (!dup) deduped.push(k);
  }

  return {
    character: {
      name: ch.name,
      server: ch.server.name,
      serverSlug: ch.server.slug,
      region: ch.server.region.compactName.toLowerCase(),
    },
    keys: deduped.slice(0, 30),
  };
}

export async function fetchReportFights(reportCode) {
  const query = `
    query ($code: String!) {
      reportData {
        report(code: $code) {
          code
          title
          startTime
          owner { name }
          fights {
            id
            name
            startTime
            endTime
            kill
            difficulty
            keystoneLevel
            keystoneTime
            keystoneBonus
            fightPercentage
            encounterID
          }
        }
      }
    }
  `;

  const data = await gql(query, { code: reportCode });
  const r = data?.reportData?.report;
  if (!r) throw new Error(`Report "${reportCode}" not found or is private.`);

  const keys = (r.fights || [])
    .filter((f) => f.keystoneLevel && f.keystoneLevel > 0)
    .map((f) => ({
      reportCode: r.code,
      reportTitle: r.title,
      owner: r.owner?.name || "",
      fightID: f.id,
      dungeon: f.name,
      keystoneLevel: f.keystoneLevel,
      kill: Boolean(f.kill),
      keystoneBonus: f.keystoneBonus || 0,
      fightPercentage: f.fightPercentage ?? 100,
      durationMs: f.keystoneTime || Math.max(0, (f.endTime || 0) - (f.startTime || 0)),
      startTimeMs: r.startTime + (f.startTime || 0),
      encounterID: f.encounterID || 0,
    }))
    .reverse();

  return {
    reportCode: r.code,
    title: r.title,
    owner: r.owner?.name || "",
    keys,
  };
}

export async function fetchKeyPlayers(reportCode, fightID) {
  const query = `
    query ($code: String!, $fightIDs: [Int!]) {
      reportData {
        report(code: $code) {
          code
          title
          startTime
          fights(fightIDs: $fightIDs) {
            id
            name
            startTime
            endTime
            kill
            keystoneLevel
            keystoneTime
            keystoneBonus
            rating
            averageItemLevel
            friendlyPlayers
          }
          masterData {
            actors(type: "Player") {
              id
              name
              server
              subType
            }
          }
          damageTable: table(dataType: DamageDone, fightIDs: $fightIDs)
          healingTable: table(dataType: Healing, fightIDs: $fightIDs)
          deathsTable: table(dataType: Deaths, fightIDs: $fightIDs)
          interruptsTable: table(dataType: Interrupts, fightIDs: $fightIDs)
        }
      }
    }
  `;

  const data = await gql(query, { code: reportCode, fightIDs: [Number(fightID)] });
  const r = data?.reportData?.report;
  if (!r || !r.fights?.length) {
    throw new Error(`Fight #${fightID} not found in report ${reportCode}.`);
  }

  const fight = r.fights[0];
  const durationMs = fight.keystoneTime || Math.max(1, fight.endTime - fight.startTime);
  const durationSec = durationMs / 1000;

  const actorsById = new Map();
  for (const a of r.masterData?.actors || []) {
    actorsById.set(a.id, a);
  }

  const dmgMap = new Map();
  for (const e of r.damageTable?.data?.entries || []) {
    dmgMap.set(e.id, {
      total: e.total || 0,
      dps: Math.round((e.total || 0) / durationSec),
      ilvl: e.itemLevel || 0,
      spec: e.icon || "",
    });
  }

  const healMap = new Map();
  for (const e of r.healingTable?.data?.entries || []) {
    healMap.set(e.id, {
      total: e.total || 0,
      hps: Math.round((e.total || 0) / durationSec),
    });
  }

  const deathMap = new Map();
  for (const e of r.deathsTable?.data?.entries || []) {
    deathMap.set(e.id, (deathMap.get(e.id) || 0) + 1);
  }

  const intMap = new Map();
  for (const e of r.interruptsTable?.data?.entries || []) {
    for (const det of e.details || []) {
      intMap.set(det.id, (intMap.get(det.id) || 0) + (det.total || 0));
    }
    if (e.id && e.total && !e.details) {
      intMap.set(e.id, (intMap.get(e.id) || 0) + e.total);
    }
  }

  const players = (fight.friendlyPlayers || []).map((pid) => {
    const actor = actorsById.get(pid) || { id: pid, name: `Player ${pid}`, server: "", subType: "Unknown" };
    const dmg = dmgMap.get(pid) || { total: 0, dps: 0, ilvl: 0, spec: "" };
    const heal = healMap.get(pid) || { total: 0, hps: 0 };
    const specClean = dmg.spec.includes("-") ? dmg.spec.split("-").slice(1).join("-") : dmg.spec;
    return {
      id: pid,
      name: actor.name,
      server: actor.server || "",
      className: actor.subType || "Unknown",
      spec: specClean || "",
      ilvl: dmg.ilvl || 0,
      dps: dmg.dps,
      totalDamage: dmg.total,
      hps: heal.hps,
      deaths: deathMap.get(pid) || 0,
      interrupts: intMap.get(pid) || 0,
    };
  });

  players.sort((a, b) => b.dps - a.dps);

  return {
    reportCode: r.code,
    fightID: fight.id,
    dungeon: fight.name,
    keystoneLevel: fight.keystoneLevel,
    kill: Boolean(fight.kill),
    keystoneBonus: fight.keystoneBonus || 0,
    durationMs,
    averageItemLevel: fight.averageItemLevel ? Math.round(fight.averageItemLevel) : 0,
    rating: fight.rating ? Math.round(fight.rating) : 0,
    url: `https://www.warcraftlogs.com/reports/${r.code}#fight=${fight.id}`,
    players,
  };
}

export async function fetchPlayerAnalysis(reportCode, fightID, playerID) {
  const pid = Number(playerID);
  const fid = Number(fightID);
  const query = `
    query ($code: String!, $fightIDs: [Int!], $pid: Int!) {
      reportData {
        report(code: $code) {
          code
          fights(fightIDs: $fightIDs) {
            id
            name
            startTime
            endTime
            kill
            keystoneLevel
            keystoneTime
            keystoneBonus
          }
          masterData {
            actors(type: "Player") {
              id
              name
              server
              subType
            }
          }
          damageTable: table(dataType: DamageDone, fightIDs: $fightIDs, sourceID: $pid)
          castsTable: table(dataType: Casts, fightIDs: $fightIDs, sourceID: $pid)
          buffsTable: table(dataType: Buffs, fightIDs: $fightIDs, targetID: $pid)
          deathsTable: table(dataType: Deaths, fightIDs: $fightIDs, sourceID: $pid)
          damageTakenTable: table(dataType: DamageTaken, fightIDs: $fightIDs, sourceID: $pid)
        }
      }
    }
  `;

  const data = await gql(query, { code: reportCode, fightIDs: [fid], pid });
  const r = data?.reportData?.report;
  if (!r || !r.fights?.length) {
    throw new Error(`Fight #${fightID} not found in report ${reportCode}.`);
  }

  const fight = r.fights[0];
  const durationMs = fight.keystoneTime || Math.max(1, fight.endTime - fight.startTime);
  const durationSec = durationMs / 1000;
  const durationMin = durationSec / 60;

  const actor = (r.masterData?.actors || []).find((a) => a.id === pid) || {
    id: pid,
    name: `Player ${pid}`,
    server: "",
    subType: "Unknown",
  };

  const dmgEntries = (r.damageTable?.data?.entries || [])
    .slice()
    .sort((a, b) => (b.total || 0) - (a.total || 0));
  const totalDamage = dmgEntries.reduce((s, e) => s + (e.total || 0), 0);

  const topAbilities = dmgEntries.slice(0, 10).map((e) => {
    const hits = e.hitCount || 0;
    const crits = e.critHitCount || 0;
    return {
      name: e.name || "Unknown",
      total: e.total || 0,
      dps: Math.round((e.total || 0) / durationSec),
      share: totalDamage > 0 ? Number((((e.total || 0) / totalDamage) * 100).toFixed(1)) : 0,
      uses: e.uses || 0,
      hits,
      critPct: hits > 0 ? Math.round((crits / hits) * 100) : null,
    };
  });

  const castEntries = (r.castsTable?.data?.entries || [])
    .slice()
    .sort((a, b) => (b.total || 0) - (a.total || 0));

  const casts = castEntries.slice(0, 18).map((e) => ({
    name: e.name || "Unknown",
    id: e.guid || 0,
    total: e.total || 0,
    cpm: Number(((e.total || 0) / durationMin).toFixed(1)),
  }));

  const potionKeywords = ["potion", "potential", "recklessness", "tempered", "draught"];
  const potions = castEntries
    .filter((e) => {
      const n = String(e.name || "").toLowerCase();
      return potionKeywords.some((k) => n.includes(k)) && !n.includes("healing");
    })
    .map((e) => ({ name: e.name, count: e.total || 0 }));

  const totalPotions = potions.reduce((s, p) => s + p.count, 0);

  const auraEntries = (r.buffsTable?.data?.auras || [])
    .filter((a) => (a.totalUptime || 0) > 0 && (a.totalUptime || 0) < durationMs * 0.995)
    .sort((a, b) => (b.totalUptime || 0) - (a.totalUptime || 0));

  const topBuffs = auraEntries.slice(0, 10).map((a) => ({
    name: a.name || "Unknown",
    uses: a.totalUses || 0,
    uptimePct: Number((((a.totalUptime || 0) / durationMs) * 100).toFixed(1)),
  }));

  const deaths = (r.deathsTable?.data?.entries || []).map((d) => ({
    timeSec: Number((((d.timestamp || fight.startTime) - fight.startTime) / 1000).toFixed(1)),
    killingBlow: d.killingBlow?.name || "Unknown",
    overkill: d.overkill || 0,
    windowMs: d.deathWindow || 0,
  }));

  const damageTaken = (r.damageTakenTable?.data?.entries || [])
    .slice()
    .sort((a, b) => (b.total || 0) - (a.total || 0))
    .slice(0, 6)
    .map((e) => ({
      name: e.name || "Unknown",
      total: e.total || 0,
      hits: e.hitCount || e.uses || 0,
    }));

  // Quick automated coaching highlights
  const highlights = [];
  if (deaths.length === 0) {
    highlights.push({ kind: "good", text: "0 deaths across the full key — clean survivability." });
  } else {
    highlights.push({
      kind: "warn",
      text: `${deaths.length} death${deaths.length > 1 ? "s" : ""} (killed by ${deaths.map((d) => d.killingBlow).join(", ")}) — dead DPS equals zero.`,
    });
  }

  const maxPotions = Math.max(1, Math.floor(durationSec / 300));
  if (totalPotions === 0) {
    highlights.push({ kind: "warn", text: `0 combat potions detected (~${maxPotions} possible in ${Math.round(durationMin)}m).` });
  } else if (totalPotions < maxPotions - 1) {
    highlights.push({
      kind: "warn",
      text: `Only ${totalPotions} combat potion${totalPotions === 1 ? "" : "s"} used (~${maxPotions}–${maxPotions + 1} possible in ${Math.round(durationMin)}m).`,
    });
  } else {
    highlights.push({ kind: "good", text: `${totalPotions} combat potions used — strong consumable economy.` });
  }

  if (topAbilities.length > 0) {
    const top3Share = topAbilities.slice(0, 3).reduce((s, a) => s + a.share, 0).toFixed(1);
    highlights.push({
      kind: "info",
      text: `Top 3 abilities (${topAbilities.slice(0, 3).map((a) => a.name).join(", ")}) drove ${top3Share}% of total damage.`,
    });
  }

  return {
    reportCode: r.code,
    fightID: fight.id,
    dungeon: fight.name,
    keystoneLevel: fight.keystoneLevel,
    durationMs,
    player: {
      id: actor.id,
      name: actor.name,
      server: actor.server || "",
      className: actor.subType || "Unknown",
      totalDamage,
      dps: Math.round(totalDamage / durationSec),
    },
    highlights,
    topAbilities,
    casts,
    potions,
    topBuffs,
    deaths,
    damageTaken,
    url: `https://www.warcraftlogs.com/reports/${r.code}#fight=${fight.id}&source=${pid}`,
  };
}
