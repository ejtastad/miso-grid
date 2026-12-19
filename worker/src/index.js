// Grid proxy for https://ejtastad.github.io/miso-grid/
//
// Every 5 minutes (cron) it fetches each grid operator's public real-time data, reduces it to the
// small shape the page draws, and stores it in KV. Page requests only read KV: GET /live/<grid>.
// Free-plan limits shape this: 10 ms of CPU per cron run, so the grids are split over two schedules
// (GROUPS, keyed by the cron string in wrangler.toml), and 1,000 KV writes a day, so each group is one
// value (2 x 288 = 576 writes a day, room for one more group).
//
// Why a proxy: NYISO and ISO-NE don't send CORS headers, so a browser page can't read them directly,
// and MISO's only source for today's 5-minute prices is a 9 MB file. Here MISO's price line is built up
// from its small "latest interval" feed instead, one point per run.
//
// Shape of each grid (times are UTC milliseconds, power in GW, prices in $/MWh):
//   {fuels: [...], mix: [[t, gw per fuel...]], load: [[t, actual|null, forecast|null]],
//    ws: [[t, windActual, windFcst, solarActual, solarFcst]] | null, hubs: [[name, price]],
//    mec: [[t, v]], snap: {demand, peak, mec, flow}, at: t}
// MISO itself carries only {mec}: the page reads MISO's own API directly for everything else.

const UA = {'User-Agent': 'Mozilla/5.0 (compatible; miso-grid page proxy; github.com/ejtastad/miso-grid)'};
// cron schedule (must match wrangler.toml) -> grids fetched and stored together under one KV key
const GROUPS = {'2-59/5 * * * *': ['nyiso'], '3-59/5 * * * *': ['isone', 'miso']};
const keyOf = (grid) => 'live:' + Object.values(GROUPS).findIndex((gs) => gs.includes(grid));
const DAY = 86400000;

// ---------- time helpers ----------
// offset of America/New_York from UTC (hours, 4 or 5) at a UTC instant
const nyFmt = new Intl.DateTimeFormat('en-US', {timeZone: 'America/New_York', hour: 'numeric', hourCycle: 'h23'});
const offCache = new Map();   // Intl is slow; offsets only change on the hour
function nyOffset(utcMs) {
  const k = Math.floor(utcMs / 3600000);
  let o = offCache.get(k);
  if (o === undefined) {
    const h = +nyFmt.format(new Date(k * 3600000));
    o = ((new Date(k * 3600000).getUTCHours() - h) % 24 + 24) % 24;
    offCache.set(k, o);
  }
  return o;
}
// "MM/DD/YYYY HH:MM[:SS]" Eastern prevailing time -> UTC ms. off5/off4: tz label when known.
const timeCache = new Map();   // each timestamp repeats once per zone or fuel
function nyTime(s, tz) {
  const k = tz ? s + tz : s;
  let t = timeCache.get(k);
  if (t === undefined) { t = nyTime1(s, tz); if (timeCache.size > 20000) timeCache.clear(); timeCache.set(k, t); }
  return t;
}
function nyTime1(s, tz) {
  const m = /(\d{2})\/(\d{2})\/(\d{4}) (\d{2}):(\d{2})/.exec(s);
  if (!m) return null;
  const naive = Date.UTC(+m[3], +m[1] - 1, +m[2], +m[4], +m[5]);
  const off = tz === 'EST' ? 5 : tz === 'EDT' ? 4 : nyOffset(naive + 5 * 3600000);
  return naive + off * 3600000;
}
const nyDate = (utcMs) => new Date(utcMs - nyOffset(utcMs) * 3600000).toISOString().slice(0, 10);
const ymdCompact = (d) => d.replaceAll('-', '');
const mdy = (d) => `${d.slice(5, 7)}/${d.slice(8, 10)}/${d.slice(0, 4)}`;
const r1 = (v) => Math.round(v * 1000) / 1000;   // GW to the MW
const r2 = (v) => Math.round(v * 100) / 100;
const median = (a) => { const s = a.slice().sort((x, y) => x - y), n = s.length; return n ? (n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2) : null; };

async function text(url, init) {
  const r = await fetch(url, {...init, headers: {...UA, ...(init && init.headers)}});
  if (!r.ok) throw new Error(`${r.status} ${url}`);
  return r.text();
}
// NYISO CSVs: some quoted, none with commas inside a field
function csv(t) {
  const lines = t.replaceAll('"', '').replaceAll('\r', '').trim().split('\n');
  return {head: lines[0].split(','), rows: lines.slice(1).map((l) => l.split(','))};
}

// ---------- NYISO (mis.nyiso.com, files per Eastern day) ----------
const NY_FUEL = {'Dual Fuel': 'Gas', 'Natural Gas': 'Gas', 'Nuclear': 'Nuclear', 'Hydro': 'Hydro', 'Wind': 'Wind',
  'Other Fossil Fuels': 'Oil', 'Other Renewables': 'Other'};
const NY_FUELS = ['Nuclear', 'Oil', 'Gas', 'Hydro', 'Other', 'Wind'];
const NY_ZONES = {CAPITL: 'Capital', CENTRL: 'Central', DUNWOD: 'Dunwoodie', GENESE: 'Genesee', 'HUD VL': 'Hudson Valley',
  LONGIL: 'Long Island', 'MHK VL': 'Mohawk Valley', MILLWD: 'Millwood', 'N.Y.C.': 'New York City', NORTH: 'North', WEST: 'West'};
async function nyiso(now) {
  const d = ymdCompact(nyDate(now)), base = 'https://mis.nyiso.com/public/csv/';
  const [fm, pr, pal, lf] = await Promise.all([`rtfuelmix/${d}rtfuelmix`, `realtime/${d}realtime_zone`, `pal/${d}pal`, `isolf/${d}isolf`]
    .map((f) => text(`${base}${f}.csv`)));

  const f = csv(fm), by = new Map();   // Time Stamp, Time Zone, Fuel Category, Gen MW
  for (const [ts, tz, cat, mw] of f.rows) {
    const t = nyTime(ts, tz), k = NY_FUEL[cat];
    if (t === null || !k) continue;
    if (!by.has(t)) by.set(t, Object.fromEntries(NY_FUELS.map((q) => [q, 0])));
    by.get(t)[k] += Math.max(0, +mw || 0) / 1000;
  }
  const mix = [...by].sort((a, b) => a[0] - b[0]).map(([t, v]) => [t, ...NY_FUELS.map((k) => r1(v[k]))]);

  // prices: NYISO's LBMP = energy + losses - congestion, so the system energy price is LBMP - losses + congestion
  const p = csv(pr), ix = (n) => p.head.indexOf(n);
  const iT = ix('Time Stamp'), iN = ix('Name'), iL = ix('LBMP ($/MWHr)'), iML = ix('Marginal Cost Losses ($/MWHr)'), iMC = ix('Marginal Cost Congestion ($/MWHr)');
  const pts = new Map();
  for (const r of p.rows) {
    if (!NY_ZONES[r[iN]]) continue;
    const t = nyTime(r[iT]);
    if (!pts.has(t)) pts.set(t, []);
    pts.get(t).push(r);
  }
  const times = [...pts.keys()].filter((t) => t <= now).sort((a, b) => a - b);   // the file also has NYISO's advisory 15-minute forecast
  const mec = times.map((t) => [t, r2(median(pts.get(t).map((r) => +r[iL] - +r[iML] + +r[iMC])))]);
  const lastP = times.length ? pts.get(times.at(-1)) : [];
  const hubs = lastP.map((r) => [NY_ZONES[r[iN]], r2(+r[iL])]).sort((a, b) => b[1] - a[1]);

  // demand: actual = sum of zones every 5 minutes; forecast = NYISO column, hourly, today only
  const a = csv(pal), sum = new Map();   // Time Stamp, Time Zone, Name, PTID, Load
  for (const [ts, tz, , , mw] of a.rows) { const t = nyTime(ts, tz); if (t !== null && mw !== '') sum.set(t, (sum.get(t) || 0) + +mw); }
  const actual = [...sum].sort((x, y) => x[0] - y[0]);
  // the last interval can be partly reported; drop it if it is well below the one before
  if (actual.length > 1 && actual.at(-1)[1] < 0.9 * actual.at(-2)[1]) actual.pop();
  const l = csv(lf), iNY = l.head.indexOf('NYISO'), today = nyDate(now);
  const fc = l.rows.map((r) => [nyTime(r[0]), +r[iNY]]).filter(([t]) => t !== null && nyDate(t) === today);
  const load = [...actual.map(([t, v]) => [t, r1(v / 1000), null]), ...fc.map(([t, v]) => [t, null, r1(v / 1000)])].sort((x, y) => x[0] - y[0]);

  return {fuels: NY_FUELS, mix, load, ws: null, hubs, mec,
    snap: {demand: actual.length ? actual.at(-1)[1] : undefined, peak: fc.length ? Math.max(...fc.map((q) => q[1])) : undefined,
      mec: mec.length ? mec.at(-1)[1] : undefined}};
}

// ---------- ISO-NE (iso-ne.com/ws/wsclient, the feed behind ISO Express) ----------
const NE_FUEL = {NaturalGas: 'Gas', Nuclear: 'Nuclear', Hydro: 'Hydro', Wind: 'Wind', Solar: 'Solar', Batteries: 'Battery',
  Coal: 'Coal', Oil: 'Oil', Wood: 'Other', Refuse: 'Other', LandfillGas: 'Other', Other: 'Other'};   // Renewables is a subtotal; NetImports is not generation
const NE_FUELS = ['Nuclear', 'Coal', 'Oil', 'Gas', 'Hydro', 'Other', 'Battery', 'Wind', 'Solar'];
const NE_ZONES = {'.H.INTERNAL_HUB': 'Mass Hub', '.Z.MAINE': 'Maine', '.Z.NEWHAMPSHIRE': 'New Hampshire', '.Z.VERMONT': 'Vermont',
  '.Z.CONNECTICUT': 'Connecticut', '.Z.RHODEISLAND': 'Rhode Island', '.Z.SEMASS': 'SE Mass.', '.Z.WCMASS': 'W/C Mass.', '.Z.NEMASSBOST': 'Boston'};
async function isone(now) {
  const day = mdy(nyDate(now));
  const ws = (type, extra = {}) => text('https://www.iso-ne.com/ws/wsclient', {
    method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'},
    body: new URLSearchParams({_nstmp_startDate: day, _nstmp_endDate: day, _nstmp_twodays: 'false', _nstmp_requestType: type, ...extra}),
  }).then((t) => JSON.parse(t)[0].data);
  const [fm, sl, lmp, list] = await Promise.all([ws('genfuelmix', {_nstmp_fuelType: 'all'}), ws('systemload'),
    ws('fiveminrtlmp', {_nstmp_chartTitle: 'x', _nstmp_zone0: '4000'}), ws('fiveminlmplist')]);

  const rows = fm.map((r) => ({t: Date.parse(r.BeginDate), r})).filter((q) => !isNaN(q.t)).sort((a, b) => a.t - b.t);
  const mix = rows.map(({t, r}) => {
    const v = Object.fromEntries(NE_FUELS.map((k) => [k, 0]));
    for (const [name, mw] of Object.entries(r)) if (NE_FUEL[name]) v[NE_FUEL[name]] += Math.max(0, +mw || 0) / 1000;
    return [t, ...NE_FUELS.map((k) => r1(v[k]))];
  });
  const lastImp = rows.findLast((q) => isFinite(parseFloat(q.r.NetImports)));   // the newest record sometimes lacks it

  const actual = (sl.actual || []).map((r) => [Date.parse(r.BeginDate), +r.Mw]).filter(([t, v]) => !isNaN(t) && v > 0);
  const fc = (sl.forecast || []).map((r) => [Date.parse(r.BeginDate), +r.Mw]).filter(([t]) => !isNaN(t));
  const load = [...actual.map(([t, v]) => [t, r1(v / 1000), null]), ...fc.map(([t, v]) => [t, null, r1(v / 1000)])].sort((x, y) => x[0] - y[0]);

  const mec = (lmp['4000'] || []).map((r) => [Date.parse(r.BeginDate), r2(+r.Energy)]).filter(([t, v]) => !isNaN(t) && isFinite(v)).sort((a, b) => a[0] - b[0]);
  const hubs = (list.prices || []).filter((p) => NE_ZONES[p.Location.$]).map((p) => [NE_ZONES[p.Location.$], r2(+p.LMP)]).sort((a, b) => b[1] - a[1]);

  return {fuels: NE_FUELS, mix, load, ws: null, hubs, mec,
    snap: {demand: actual.length ? actual.at(-1)[1] : undefined, peak: fc.length ? Math.max(...fc.map((q) => q[1])) : undefined,
      mec: mec.length ? mec.at(-1)[1] : undefined,
      flow: lastImp ? -parseFloat(lastImp.r.NetImports) : undefined}};   // MISO's sign: negative = net imports
}

// ---------- MISO: today's marginal energy cost, one point per run from the ~40 KB "Current" feed ----------
const MISO_NODE = 'MINN.HUB';
async function miso(now, prev) {
  const d = JSON.parse(await text('https://public-api.misoenergy.org/api/MarketPricing/GetRealTimeFiveMinExPost/Current'));
  const h = d.headers, row = d.data.find((r) => r[h.indexOf('CPNODE')] === MISO_NODE);
  const have = (prev && prev.mec) || [];
  if (!row) return {mec: have};
  const m = /(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(row[h.indexOf('INTERVAL')]);   // Eastern Standard Time all year
  const v = +row[h.indexOf('LMP')] - +row[h.indexOf('MLC')] - +row[h.indexOf('MCC')];
  if (!m || !isFinite(v)) return {mec: have};
  const t = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4] + 5, +m[5]);
  const mec = have.filter((p) => p[0] !== t && now - p[0] < 26 * 3600000);   // keep about a day, like the page
  mec.push([t, r2(v)]);
  mec.sort((a, b) => a[0] - b[0]);
  return {mec};
}

const SOURCES = {miso, nyiso, isone};

async function refresh(env, names) {
  const now = Date.now(), key = keyOf(names[0]);
  const prev = (await env.GRID.get(key, 'json')) || {grids: {}};
  const res = await Promise.allSettled(names.map((g) => SOURCES[g](now, prev.grids[g])));
  const out = {at: now, grids: {}, errors: {}};
  res.forEach((r, i) => {
    const g = names[i];
    if (r.status === 'fulfilled') out.grids[g] = {...r.value, at: now};
    else {
      out.errors[g] = String(r.reason && r.reason.message || r.reason).slice(0, 200);
      if (prev.grids[g] && now - prev.grids[g].at < DAY) out.grids[g] = prev.grids[g];   // keep the last good data, marked by its own time
    }
  });
  await env.GRID.put(key, JSON.stringify(out));
  return out;
}

const CORS = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Methods': 'GET, OPTIONS'};
function reply(body, status = 200, extra = {}) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), {status,
    headers: {'Content-Type': 'application/json; charset=utf-8', 'X-Content-Type-Options': 'nosniff', ...CORS, ...extra}});
}

export default {
  async fetch(req, env) {
    if (req.method === 'OPTIONS') return new Response(null, {status: 204, headers: CORS});
    if (req.method !== 'GET') return reply({error: 'GET only'}, 405);
    const url = new URL(req.url);
    const m = /^\/live\/([a-z]+)$/.exec(url.pathname);
    if (url.pathname === '/status') {   // when each grid last refreshed, and the last error of each group
      const all = await Promise.all(Object.values(GROUPS).map((gs) => env.GRID.get(keyOf(gs[0]), 'json')));
      return reply(all.map((a, i) => a ? {at: a.at, errors: a.errors, grids: Object.fromEntries(Object.entries(a.grids).map(([g, v]) => [g, v.at]))} : {group: i, data: null}),
        200, {'Cache-Control': 'no-store'});
    }
    if (!m || !SOURCES[m[1]]) return reply({error: 'not found; use /live/<grid>, grid = ' + Object.keys(SOURCES).join(', ')}, 404);
    const all = await env.GRID.get(keyOf(m[1]), 'json');
    const g = all && all.grids[m[1]];
    if (!g) return reply({error: 'no data yet'}, 503, {'Cache-Control': 'no-store'});
    return reply(g, 200, {'Cache-Control': 'public, max-age=60'});
  },
  async scheduled(event, env, ctx) {
    const names = GROUPS[event.cron];
    if (names) ctx.waitUntil(refresh(env, names));
  },
};
export {refresh, SOURCES, GROUPS};
