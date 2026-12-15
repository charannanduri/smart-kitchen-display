// Checks the Worker's logic against live services: node test.mjs
// Train positions need a CTA Train Tracker key: CTA_TRAIN_KEY, or the repository's .env.
import { readFileSync } from "node:fs";
import { live, pyRound, ROUTES } from "./src/index.js";

const eq = (a, b, msg) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(`${msg}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };
eq([0.5, 1.5, 2.5, -0.5, 34.4, 34.6, -2.5].map(pyRound), [0, 2, 2, -0, 34, 35, -2], "pyRound matches Python");

// Find games on today's scoreboards to ask about, like the build would.
const games = [];
for (const lg of ["basketball/nba", "football/nfl", "hockey/nhl"]) {
  const d = await (await fetch(`https://site.api.espn.com/apis/site/v2/sports/${lg}/scoreboard`)).json();
  for (const e of d.events || []) {
    const c = e.competitions[0];
    const side = (k) => c.competitors.find((t) => t.homeAway === k);
    games.push({ id: e.id, lg, h: side("home").team.id, a: side("away").team.id,
                 _expect: { state: c.status.type.state, detail: c.status.type.shortDetail,
                            home: side("home").score, away: side("away").score } });
  }
}
const t0 = Date.now();
const r = await live({ games: games.map(({ _expect, ...g }) => g), wx: { lat: 41.88, lon: -87.63, unit: "F" } });
console.log(`${games.length} games + weather in ${Date.now() - t0} ms, ${JSON.stringify(r).length} bytes`);
let missing = 0, started = 0;
for (const g of games) {
  const s = r.v[`g:${g.id}:status`];
  if (g._expect.state === "pre") { if (s) throw new Error(`pre game ${g.id} should have no values`); continue; }
  started++;
  missing += !s;  // a source that fails is left out on purpose; the display keeps the build's value
  console.log(`  ${g.lg.padEnd(15)} ${g._expect.detail.padEnd(14)} -> ${JSON.stringify([r.v[`g:${g.id}:away`], r.v[`g:${g.id}:home`], s])}`);
}
if (missing > started / 4) throw new Error(`${missing} of ${started} games came back empty`);
console.log("  weather:", JSON.stringify([r.v["wx:temp"], r.v["wx:feels"]]));
if (!r.v["wx:temp"]) throw new Error("no weather");

// Train positions, as the maps ask for them.
let key = process.env.CTA_TRAIN_KEY;
if (!key) {
  try {
    key = (readFileSync(new URL("../.env", import.meta.url), "utf8").match(/^CTA_TRAIN_KEY=(.*)$/m) || [])[1];
  } catch { /* no .env */ }
}
key = (key || "").trim().replace(/^["']|["']$/g, "");
if (!key) {
  console.log("  positions: skipped (no CTA_TRAIN_KEY)");
} else {
  const t1 = Date.now();
  const p = await live({ pos: { key, rt: ROUTES } });
  if (!Array.isArray(p.pos)) throw new Error("no train positions");
  const per = {};
  for (const [lat, lon, hdg, rt] of p.pos) {
    if (!Number.isInteger(lat) || !Number.isInteger(lon) || lat < 4160000 || lat > 4215000 || lon < -8800000 ||
        lon > -8750000) throw new Error(`position out of the Chicago area: ${JSON.stringify([lat, lon, hdg, rt])}`);
    if (!Number.isInteger(hdg) || hdg < 0 || hdg > 359) throw new Error(`bad heading ${hdg}`);
    if (!ROUTES.includes(rt)) throw new Error(`unknown route ${rt}`);
    per[rt] = (per[rt] || 0) + 1;
  }
  // Blue and Red run all night, so there's always someone out there.
  if (!per.Blue && !per.Red) throw new Error(`no Red or Blue Line trains: ${JSON.stringify(per)}`);
  console.log(`  positions: ${p.pos.length} trains in ${Date.now() - t1} ms, ${JSON.stringify(p.pos).length} bytes,`,
              JSON.stringify(per));
  // the key can also come from "cta", and a bad key is left out rather than failing the reply
  const q = await live({ cta: { key: "nope", mapids: [] }, pos: { rt: ["Blue"] } });
  if (q.pos) throw new Error("a bad key should leave positions out");
}
console.log("ok");
