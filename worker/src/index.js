// Kitchen Display live API, a Cloudflare Worker.
//
// GitHub Actions draws the pages every few minutes. Numbers that change by the
// minute come from here instead: the display POSTs the list of things on its
// pages (the server writes that list into the display's encrypted payload) and
// gets one small JSON reply.
//
//   POST /live   Authorization: Bearer <LIVE_TOKEN>
//   {"games": [{"id": "401910101", "lg": "basketball/nba", "h": "4", "a": "10"}],
//    "wx":    {"lat": 41.88, "lon": -87.63, "unit": "F"},
//    "cta":   {"key": "<CTA Train Tracker key>", "mapids": ["40380"]},
//    "pos":   {"key": "<CTA Train Tracker key>", "rt": ["Red", "Blue", "G"]}}
//
//   {"now": 1797212345,
//    "v":   {"g:401910101:away": ["53", 0], "g:401910101:home": ["55", 1],
//            "g:401910101:status": ["8:48 3rd", 1], "wx:temp": ["34°", 1], "wx:feels": ["26°", 1]},
//    "cta": {"30074|Brn": ["2026-12-13T16:44:00", ...]},
//    "pos": [[4187389, -8772566, 89, "Blue"], ...]}
//
// "pos" is where every train on those lines is: latitude and longitude in 1e-5
// degrees (integers, so the display needs no floating point to place them), heading
// in degrees (0 = north, clockwise) and the line, for the train maps (cta_map).
//
// Each value is [text, strong]: strong marks the leading score, a game in progress
// (drawn as a black capsule) and every weather value. A source that fails is left
// out, and the display keeps what the last build showed.
//
// Every 5 minutes (cron trigger) it also starts the GitHub build, because GitHub's
// own schedule is best effort and sometimes doesn't run at all.
//
// Secrets (wrangler secret put): LIVE_TOKEN; GITHUB_TOKEN, a fine-grained token for
// this repository with "Actions: read and write". Settings: wrangler.toml [vars].

const ESPN = "https://sports.core.api.espn.com/v2/sports/";
const UA = { "User-Agent": "kitchen-display-live/1" };

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/") return new Response("Kitchen Display live API\n");
    if (url.pathname !== "/live" || request.method !== "POST") return new Response("not found\n", { status: 404 });
    if (!env.LIVE_TOKEN || request.headers.get("Authorization") !== `Bearer ${env.LIVE_TOKEN}`) {
      return new Response("unauthorized\n", { status: 401 });
    }
    let want;
    try {
      want = await request.json();
    } catch {
      return new Response("bad request\n", { status: 400 });
    }
    return Response.json(await live(want), { headers: { "Cache-Control": "no-store" } });
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(triggerBuild(env).then((r) => console.log(`build: ${r}`)));
  },
};

export async function live(want) {
  const v = {};
  const out = { now: Math.floor(Date.now() / 1000), v };
  const jobs = [];
  for (const g of (want.games || []).slice(0, 24)) {
    jobs.push(game(g).then((r) => Object.assign(v, r)).catch((e) => console.log(`game ${g.id}: ${e}`)));
  }
  if (want.wx) {
    jobs.push(weather(want.wx).then((r) => Object.assign(v, r)).catch((e) => console.log(`weather: ${e}`)));
  }
  if (want.cta && want.cta.key && (want.cta.mapids || []).length) {
    jobs.push(trains(want.cta).then((r) => (out.cta = r)).catch((e) => console.log(`cta: ${e}`)));
  }
  const posKey = want.pos && (want.pos.key || (want.cta && want.cta.key));
  if (posKey) {
    jobs.push(positions(posKey, want.pos.rt).then((r) => (out.pos = r)).catch((e) => console.log(`pos: ${e}`)));
  }
  await Promise.all(jobs);
  return out;
}

async function json(url) {
  const r = await fetch(url, { headers: UA });
  if (!r.ok) throw new Error(`HTTP ${r.status} for ${url.split("?")[0]}`);
  return r.json();
}

// ---------------------------------------------------------------- games (ESPN)
// Mirrors Sports._status() and the score styling in kitchen/modules/sports.py.
export async function game(g) {
  const [sport, league] = String(g.lg).split("/");
  const id = encodeURIComponent(g.id);
  const base = `${ESPN}${sport}/leagues/${league}/events/${id}/competitions/${id}`;
  const [st, home, away] = await Promise.all([
    json(`${base}/status`),
    json(`${base}/competitors/${encodeURIComponent(g.h)}/score`),
    json(`${base}/competitors/${encodeURIComponent(g.a)}/score`),
  ]);
  const state = st.type && st.type.state;
  if (state !== "in" && state !== "post") return {};  // not started: the build's start time stays
  const detail = st.type.shortDetail || "";
  const hv = Number(home.value || 0), av = Number(away.value || 0);
  return {
    [`g:${g.id}:home`]: [home.displayValue ?? String(hv), hv > av ? 1 : 0],
    [`g:${g.id}:away`]: [away.displayValue ?? String(av), av > hv ? 1 : 0],
    [`g:${g.id}:status`]: state === "in"
      ? [detail.replaceAll(" - ", " "), 1]
      : [detail.includes("OT") ? detail.replaceAll("/", " ") : "Final", 0],
  };
}

// ------------------------------------------------------------ weather (Open-Meteo)
export async function weather(w) {
  const lat = Number(w.lat), lon = Number(w.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) throw new Error("bad location");
  const unit = w.unit === "C" ? "celsius" : "fahrenheit";
  const d = await json(
    "https://api.open-meteo.com/v1/forecast?current=temperature_2m,apparent_temperature" +
      `&latitude=${lat}&longitude=${lon}&temperature_unit=${unit}`,
  );
  const c = d.current || {};
  const out = {};
  if (c.temperature_2m != null) out["wx:temp"] = [deg(c.temperature_2m), 1];
  if (c.apparent_temperature != null) out["wx:feels"] = [deg(c.apparent_temperature), 1];
  return out;
}

// Python's round(): halves go to the even neighbour, so the Worker and the build agree.
export function pyRound(x) {
  const f = Math.floor(x);
  const diff = x - f;
  if (Math.abs(diff - 0.5) < 1e-9) return f % 2 === 0 ? f : f + 1;
  return Math.round(x);
}

function deg(x) {
  return `${pyRound(x) || 0}°`;  // "|| 0" turns -0 into 0
}

// ------------------------------------------------------------ trains (CTA)
async function trains(c) {
  const out = {};
  for (const id of c.mapids.slice(0, 8)) {
    const d = await json(
      "https://lapi.transitchicago.com/api/1.0/ttarrivals.aspx?outputType=JSON&max=40" +
        `&key=${encodeURIComponent(c.key)}&mapid=${encodeURIComponent(id)}`,
    );
    const t = d.ctatt || {};
    if (t.errCd !== "0") throw new Error(`CTA error ${t.errCd}: ${t.errNm}`);
    for (const e of t.eta || []) (out[`${e.stpId}|${e.rt}`] ||= []).push(e.arrT);
  }
  return out;
}

// Where the trains are (CTA Train Tracker "Locations"), for the maps.
export const ROUTES = ["Red", "Blue", "Brn", "G", "Org", "P", "Pink", "Y"];  // kitchen/live.py ROUTES

export async function positions(key, rt) {
  const want = (Array.isArray(rt) && rt.length ? rt : ROUTES).filter((r) => ROUTES.includes(r));
  const d = await json(
    "https://lapi.transitchicago.com/api/1.0/ttpositions.aspx?outputType=JSON" +
      `&key=${encodeURIComponent(key)}&rt=${want.join(",")}`,
  );
  const t = d.ctatt || {};
  if (t.errCd !== "0") throw new Error(`CTA error ${t.errCd}: ${t.errNm}`);
  const out = [];
  for (const route of [].concat(t.route || [])) {  // one route or train on its own isn't in a list
    const code = ROUTES.find((r) => r.toLowerCase() === String(route["@name"] || "").toLowerCase());
    if (!code) continue;
    for (const tr of [].concat(route.train || [])) {
      const lat = e5(tr.lat), lon = e5(tr.lon), h = Number.parseInt(tr.heading, 10);
      if (!inChicago(lat, lon)) continue;  // a train without a fix reports 0, 0
      out.push([lat, lon, Number.isFinite(h) ? ((h % 360) + 360) % 360 : 0, code]);
    }
  }
  return out;
}

// Around Chicago (kitchen/live.py in_chicago())
function inChicago(lat, lon) {
  return lat !== null && lon !== null && lat > 4150000 && lat < 4230000 && lon > -8810000 && lon < -8740000;
}

function e5(s) {
  const v = Number.parseFloat(s);
  return Number.isFinite(v) ? Math.round(v * 1e5) : null;
}

// ------------------------------------------------------------ build trigger (GitHub)
export async function triggerBuild(env) {
  if (!env.GITHUB_TOKEN || !env.GITHUB_REPO) return "not configured";
  const api = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${env.WORKFLOW || "render.yml"}`;
  const headers = {
    ...UA,
    Authorization: `Bearer ${env.GITHUB_TOKEN}`,
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  // Skip if a build started recently (a push, or GitHub's own schedule after all).
  const runs = await fetch(`${api}/runs?per_page=1`, { headers }).then((r) => r.json());
  const last = (runs.workflow_runs || [])[0];
  if (last) {
    const age = Date.now() - Date.parse(last.created_at);
    if (age < (last.status === "completed" ? 4 : 15) * 60_000) return `skipped (build ${Math.round(age / 1000)} s ago)`;
  }
  const r = await fetch(`${api}/dispatches`, {
    method: "POST",
    headers,
    body: JSON.stringify({ ref: env.BRANCH || "main" }),
  });
  if (r.status !== 204) throw new Error(`dispatch failed: HTTP ${r.status} ${await r.text()}`);
  return "started";
}
