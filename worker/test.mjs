// Checks the Worker's logic against live services: node test.mjs
import { live, pyRound } from "./src/index.js";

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
console.log("ok");
