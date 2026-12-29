// Grid proxy for https://ejtastad.github.io/miso-grid/
//
// Every 5 minutes (cron) it fetches each grid operator's public real-time data, reduces it to the
// small shape the page draws, and stores it in KV. Page requests only read KV: GET /live/<grid>.
// Free-plan limits shape this: 10 ms of CPU per cron run, so the grids are split over two schedules
// (GROUPS, keyed by the cron string in wrangler.toml), and 1,000 KV writes a day, so each group is one
// value (3 x 288 = 864 writes a day). More grids in an existing group cost no extra writes.
//
// Why a proxy: NYISO and ISO-NE don't send CORS headers, so a browser page can't read them directly,
// and MISO's only source for today's 5-minute prices is a 9 MB file. Here MISO's price line is built up
// from its small "latest interval" feed instead, one point per run.
//
// Shape of each grid (times are UTC milliseconds, power in GW, prices in $/MWh):
//   {fuels: [...], mix: [[t, gw per fuel...]], load: [[t, actual|null, forecast|null]],
//    ws: [[t, windActual, windFcst, solarActual, solarFcst]] | null, hubs: [[name, price]],
//    charge: [gw | null per mix row] (batteries charging; only where the source reports it), mec: [[t, v]], snap: {demand, peak, mec, flow}, at: t}
// MISO itself carries only {mec}: the page reads MISO's own API directly for everything else.

const UA = {'User-Agent': 'Mozilla/5.0 (compatible; miso-grid page proxy; github.com/ejtastad/miso-grid)'};
// cron schedule (must match wrangler.toml) -> grids fetched and stored together under one KV key
// sppPortal is written but not scheduled: portal.spp.org doesn't answer Cloudflare Workers (every request timed out
// on 2026-12-19, while the same requests work from elsewhere); SPP comes from EIA instead, like the regions
// without a market operator. EIA's data is hourly, so that group runs every 15 minutes (96 writes a day).
const EIA_GRIDS = {spp: 'CENT', pjm: 'MIDA', se: 'SE', car: 'CAR', fla: 'FLA', ten: 'TEN', nw: 'NW', sw: 'SW', all: 'US48'};
// EIA's 13 regions, named by this site's grids (each region is a little larger than its ISO), for the "All grids" breakdown
const EIA_REGIONS = {miso: 'MIDW', pjm: 'MIDA', spp: 'CENT', ercot: 'TEX', caiso: 'CAL', nyiso: 'NY', isone: 'NE',
  se: 'SE', car: 'CAR', fla: 'FLA', ten: 'TEN', nw: 'NW', sw: 'SW'};
const GROUPS = {'2-59/5 * * * *': ['nyiso'], '3-59/5 * * * *': ['isone', 'miso'], '4-59/5 * * * *': ['caiso', 'ercot'],
  '1-59/15 * * * *': Object.keys(EIA_GRIDS)};
const keyOf = (grid) => 'live:' + Object.values(GROUPS).findIndex((gs) => gs.includes(grid));
const SCHEDULED = new Set(Object.values(GROUPS).flat());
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

// ---------- any time zone: local wall time <-> UTC ----------
function zone(tz) {
  const f = new Intl.DateTimeFormat('en-US', {timeZone: tz, hour: 'numeric', hourCycle: 'h23'}), cache = new Map();
  const offset = (utcMs) => {   // hours behind UTC at this instant
    const k = Math.floor(utcMs / 3600000);
    let o = cache.get(k);
    if (o === undefined) { o = ((new Date(k * 3600000).getUTCHours() - +f.format(new Date(k * 3600000))) % 24 + 24) % 24; cache.set(k, o); }
    return o;
  };
  return {
    wall: (utcMs) => new Date(utcMs - offset(utcMs) * 3600000).toISOString(),   // local time as "YYYY-MM-DDTHH:MM..."
    date: (utcMs) => new Date(utcMs - offset(utcMs) * 3600000).toISOString().slice(0, 10),
    // local Y-M-D h:m -> UTC ms (the offset is read a few hours later, so it is right except in the DST hour)
    utc: (y, mo, d, h, mi) => { const naive = Date.UTC(y, mo - 1, d, h, mi); return naive + offset(naive + 8 * 3600000) * 3600000; },
  };
}
const PT = zone('America/Los_Angeles'), CT = zone('America/Chicago');
const isoOff = (s) => Date.parse(s.replace(' ', 'T').replace(/([+-]\d{2})(\d{2})$/, '$1:$2'));   // "2026-12-19 10:05:00-0600"
// merge new [t, ...] rows into kept ones (same t replaced), keep the local day of `now`, sorted
function mergeDay(old, add, now, z) {
  const by = new Map((old || []).map((r) => [r[0], r]));
  for (const r of add) by.set(r[0], r);
  const today = z.date(now);
  return [...by.values()].filter((r) => z.date(r[0]) === today).sort((a, b) => a[0] - b[0]);
}
const gw = (v) => r1(Math.max(0, +v || 0) / 1000);
const chargeOf = (net) => r1(Math.max(0, -net) / 1000);   // batteries' net output in MW -> GW of charging
// hourly averages of [t, v] points (time = start of the hour)
function hourly(pts) {
  const by = new Map();
  for (const [t, v] of pts) { if (v === null || v === undefined || !isFinite(v)) continue; const h = Math.floor(t / 3600000) * 3600000; const a = by.get(h) || [0, 0]; a[0] += +v; a[1]++; by.set(h, a); }
  return new Map([...by].map(([h, [sum, n]]) => [h, sum / n]));
}

// ---------- CAISO (caiso.com "Today's Outlook" CSVs + OASIS prices) ----------
const CA_FUEL = {Solar: 'Solar', Wind: 'Wind', Geothermal: 'Other', Biomass: 'Other', Biogas: 'Other', 'Small hydro': 'Hydro',
  'Large Hydro': 'Hydro', Coal: 'Coal', Nuclear: 'Nuclear', 'Natural Gas': 'Gas', Batteries: 'Battery', Other: 'Other'};
const CA_FUELS = ['Nuclear', 'Coal', 'Gas', 'Hydro', 'Other', 'Battery', 'Wind', 'Solar'];
const CA_HUBS = {'TH_NP15_GEN-APND': 'NP15 (north)', 'TH_SP15_GEN-APND': 'SP15 (south)', 'TH_ZP26_GEN-APND': 'ZP26 (central)'};
// the one CSV inside an OASIS zip (deflate)
async function unzip1(buf) {
  const v = new DataView(buf);
  if (v.getUint32(0, true) !== 0x04034b50) throw new Error('not a zip');
  const method = v.getUint16(8, true), nameLen = v.getUint16(26, true), extraLen = v.getUint16(28, true);
  let size = v.getUint32(18, true);
  const start = 30 + nameLen + extraLen;
  if (!size) {   // sizes in the data descriptor: read them from the central directory
    for (let i = buf.byteLength - 22; i >= 0; i--) if (v.getUint32(i, true) === 0x02014b50) { size = v.getUint32(i + 20, true); break; }
  }
  const data = new Uint8Array(buf, start, size);
  if (method === 0) return new TextDecoder().decode(data);
  const out = new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')));
  return out.text();
}
async function caiso(now, prev) {
  const day = PT.date(now), [y, mo, d] = day.split('-').map(Number);
  const loc = (hhmm) => { const [h, mi] = hhmm.split(':').map(Number); return PT.utc(y, mo, d, h, mi); };
  const g = (t) => t.replaceAll('\r', '').trim().split('\n').map((l) => l.split(','));
  const oasisT = (ms) => new Date(ms).toISOString().slice(0, 16).replaceAll('-', '') + '-0000';   // 20261219T08:00-0000
  const start = PT.utc(y, mo, d, 0, 0), end = Math.ceil((now + 3600000) / 3600000) * 3600000;
  const q = new URLSearchParams({queryname: 'PRC_INTVL_LMP', market_run_id: 'RTM', node: Object.keys(CA_HUBS).join(','),
    startdatetime: oasisT(start), enddatetime: oasisT(end), version: '1', resultformat: '6'});
  const [fs, dm, zip] = await Promise.all([text('https://www.caiso.com/outlook/current/fuelsource.csv'), text('https://www.caiso.com/outlook/current/demand.csv'),
    // OASIS allows about one request per 5 seconds; if it refuses, keep the last prices rather than lose the grid
    fetch('https://oasis.caiso.com/oasisapi/SingleZip?' + q, {headers: UA}).then((r) => (r.ok ? r.arrayBuffer() : null)).catch(() => null)]);

  const [fh, ...frows] = g(fs);
  let imp = null;
  const mix = [], charge = [], iB = fh.indexOf('Batteries');
  for (const r of frows) {
    if (!r[0] || r.length < fh.length) continue;
    const v = Object.fromEntries(CA_FUELS.map((k) => [k, 0]));
    let blank = true;
    fh.forEach((name, i) => { if (CA_FUEL[name] && r[i] !== '') { blank = false; v[CA_FUEL[name]] += Math.max(0, +r[i] || 0); } });
    if (blank) continue;
    const t = loc(r[0]);
    if (t > now) continue;
    mix.push([t, ...CA_FUELS.map((k) => r1(v[k] / 1000))]);
    charge.push(iB < 0 || r[iB] === '' ? null : chargeOf(+r[iB]));
    const ii = fh.indexOf('Imports'); if (ii >= 0 && r[ii] !== '') imp = +r[ii];
  }
  const [dh, ...drows] = g(dm), iDA = dh.indexOf('Day ahead forecast'), iCur = dh.indexOf('Current demand');
  const act = [], fc = [];
  drows.forEach((r, n) => {
    if (!r[0]) return;
    const t = n === drows.length - 1 && r[0] === '00:00' ? loc('00:00') + 86400000 : loc(r[0]);
    if (r[iCur]) act.push([t, +r[iCur]]);
    if (r[iDA]) fc.push([t, +r[iDA]]);
  });
  const fch = hourly(fc);
  const load = [...act.map(([t, v]) => [t, r1(v / 1000), null]), ...[...fch].map(([t, v]) => [t, null, r1(v / 1000)])].sort((a, b) => a[0] - b[0]);

  const pc = zip ? g(await unzip1(zip).catch(() => '')) : [[]], ph = pc[0], ix = (n) => ph.indexOf(n);
  const iS = ix('INTERVALSTARTTIME_GMT'), iN = ix('NODE'), iTy = ix('LMP_TYPE'), iV = ix('MW');
  const mecBy = new Map(), last = new Map();
  for (const r of pc.slice(1)) {
    const t = Date.parse(r[iS]);
    if (r[iTy] === 'MCE') { if (!mecBy.has(t)) mecBy.set(t, +r[iV]); }
    else if (r[iTy] === 'LMP') { const o = last.get(r[iN]); if (!o || t > o[0]) last.set(r[iN], [t, +r[iV]]); }
  }
  let mec = [...mecBy].sort((a, b) => a[0] - b[0]).map(([t, v]) => [t, r2(v)]);
  let hubs = [...last].map(([n, [, v]]) => [CA_HUBS[n] || n, r2(v)]).sort((a, b) => b[1] - a[1]);
  if (!mec.length && prev) ({mec, hubs} = prev);
  return {fuels: CA_FUELS, mix, charge, load, ws: null, hubs, mec,
    snap: {demand: act.length ? act.at(-1)[1] : undefined, peak: fc.length ? Math.max(...fc.filter(([t]) => PT.date(t) === day).map((q) => q[1])) : undefined,
      mec: mec.length ? mec.at(-1)[1] : undefined, flow: imp === null ? undefined : -imp}};
}

// ---------- ERCOT (ercot.com dashboards + real-time settlement point prices page) ----------
const ER_FUEL = {'Coal and Lignite': 'Coal', Hydro: 'Hydro', Nuclear: 'Nuclear', Other: 'Other', 'Power Storage': 'Battery',
  Solar: 'Solar', Wind: 'Wind', 'Natural Gas': 'Gas'};
const ER_FUELS = ['Nuclear', 'Coal', 'Gas', 'Hydro', 'Other', 'Battery', 'Wind', 'Solar'];
const ER_HUBS = {hbHouston: 'Houston', hbNorth: 'North', hbPan: 'Panhandle', hbSouth: 'South', hbWest: 'West'};
async function ercot(now, prev) {
  const base = 'https://www.ercot.com/api/1/services/read/dashboards/';
  // each feed may fail on its own (ERCOT has refused some of them to the Worker); a failed part keeps the last data
  const names = ['fuel-mix', 'supply-demand', 'combine-wind-solar', 'system-wide-prices'];
  const got = await Promise.allSettled(names.map((n) => text(base + n + '.json').then(JSON.parse)));
  const failed = names.filter((n, i) => got[i].status !== 'fulfilled');
  if (failed.length === names.length) throw got[0].reason;
  const [fm, sd, ws, spp] = got.map((r) => (r.status === 'fulfilled' ? r.value : null));
  const day = CT.date(now);
  if (!fm || !sd || !ws) {
    const keep = prev && CT.date(prev.at || 0) === day ? prev : {mix: [], load: [], ws: null, snap: {}};
    const part = await ercotParts(fm || {data: {}}, sd || {data: []}, ws, spp, day, prev);
    return {...part, mix: fm ? part.mix : keep.mix, charge: fm ? part.charge : keep.charge, load: sd ? part.load : keep.load, ws: ws ? part.ws : keep.ws,
      snap: {...part.snap, ...(sd ? {} : {demand: keep.snap.demand, peak: keep.snap.peak})}, warn: 'failed: ' + failed.join(', ')};
  }
  return {...(await ercotParts(fm, sd, ws, spp, day, prev)), ...(failed.length ? {warn: 'failed: ' + failed.join(', ')} : {})};
}
async function ercotParts(fm, sd, ws, spp, day, prev) {
  const net = new Map();   // batteries' net output
  const mix = Object.entries((fm.data || {})[day] || {}).map(([ts, f]) => {
    if (f['Power Storage']) net.set(isoOff(ts), +f['Power Storage'].gen || 0);
    const v = Object.fromEntries(ER_FUELS.map((k) => [k, 0]));
    for (const [name, o] of Object.entries(f)) if (ER_FUEL[name]) v[ER_FUEL[name]] += Math.max(0, +o.gen || 0);
    return [isoOff(ts), ...ER_FUELS.map((k) => r1(v[k] / 1000))];
  }).filter((r) => !isNaN(r[0])).sort((a, b) => a[0] - b[0]);

  const rows = (sd.data || []).map((r) => [isoOff(r.timestamp), +r.demand, !!r.forecast]).filter(([t, v]) => !isNaN(t) && v > 0 && CT.date(t) === day);
  const act = rows.filter((r) => !r[2]), fc = rows.filter((r) => r[2]);
  const load = [...act.map(([t, v]) => [t, r1(v / 1000), null]), ...fc.map(([t, v]) => [t, null, r1(v / 1000)])].sort((a, b) => a[0] - b[0]);

  const wsRows = !ws ? null : [ws.currentDay, ws.nextDay].flatMap((d) => Object.values((d && d.data) || {}))
    .map((r) => [+r.epoch - 3600000, r.actualWind, r.stwpf, r.actualSolar, r.stppf].map((v, i) => (i && (v === null || v === undefined) ? null : i ? r1(Math.max(0, +v) / 1000) : v)))
    .filter((r) => isFinite(r[0])).sort((a, b) => a[0] - b[0]);

  // real-time settlement point prices, every 15 minutes (interval = end of the interval, epoch ms)
  const rt = (spp && spp.rtSppData) || [];
  let pts = rt.map((r) => [+r.interval - 15 * 60000, r2(+r.hbHubAvg)]).filter(([t, v]) => isFinite(t) && isFinite(v) && CT.date(t) === day);
  const lastRow = rt.at(-1);
  let hubs = lastRow ? Object.entries(ER_HUBS).map(([k, n]) => [n, r2(+lastRow[k])]).filter((h) => isFinite(h[1])).sort((a, b) => b[1] - a[1]) : [];
  if (!pts.length && prev) ({mec: pts, hubs} = prev);   // keep the last prices if the feed failed
  const fcToday = fc.map((q) => q[1]);
  return {fuels: ER_FUELS, mix, charge: mix.map(([t]) => (net.has(t) ? chargeOf(net.get(t)) : null)), load, ws: wsRows, hubs, mec: pts.sort((a, b) => a[0] - b[0]),
    snap: {demand: act.length ? act.at(-1)[1] : undefined, peak: fcToday.length ? Math.max(...fcToday, ...act.map((q) => q[1])) : undefined,
      mec: pts.length ? pts.at(-1)[1] : undefined}};
}

// ---------- SPP (portal.spp.org charts + 5-minute LMP files); its mix chart covers only 2 hours, so the day is built up run by run ----------
const SP_FUEL = {Coal: 'Coal', 'Diesel Fuel Oil': 'Oil', Hydro: 'Hydro', 'Natural Gas': 'Gas', Nuclear: 'Nuclear', Solar: 'Solar',
  'Waste Disposal Services': 'Other', Wind: 'Wind', 'Waste Heat': 'Other', 'Energy Storage': 'Battery', Other: 'Other'};
const SP_FUELS = ['Nuclear', 'Coal', 'Oil', 'Gas', 'Hydro', 'Other', 'Battery', 'Wind', 'Solar'];
async function sppPortal(now, prev) {
  const chart = (name) => text(`https://portal.spp.org/chart-api/${name}/asChart`).then((t) => JSON.parse(t).response);
  // newest 5-minute LMP file: named by interval ending, Central time; try the last few in case it isn't posted yet
  const lmpFile = async () => {
    for (let back = 1; back <= 3; back++) {
      const w = CT.wall(Math.floor(now / 300000) * 300000 - back * 300000), d = w.slice(0, 10);
      const f = `RTBM-LMP-SL-${d.replaceAll('-', '')}${w.slice(11, 16).replace(':', '')}.csv`;
      const r = await fetch(`https://portal.spp.org/file-browser-api/download/rtbm-lmp-by-location?path=${encodeURIComponent(`/${d.slice(0, 4)}/${d.slice(5, 7)}/By_Interval/${d.slice(8, 10)}/${f}`)}`, {headers: UA});
      if (r.ok) return r.text();
    }
    return null;
  };
  // any part may fail on its own (SPP's portal sometimes times out); keep the last good data for that part
  const [gm, lf, lmp] = (await Promise.allSettled([chart('gen-mix'), chart('load-forecast'), lmpFile()])).map((r) => (r.status === 'fulfilled' ? r.value : null));
  if (!gm && !lf && !lmp) throw new Error('SPP portal unreachable');

  const add = !gm ? [] : gm.labels.map((lab, i) => {
    const v = Object.fromEntries(SP_FUELS.map((k) => [k, 0]));
    for (const ds of gm.datasets) if (SP_FUEL[ds.label]) v[SP_FUEL[ds.label]] += Math.max(0, +ds.data[i] || 0);
    return [Date.parse(lab), ...SP_FUELS.map((k) => r1(v[k] / 1000))];
  }).filter((r) => !isNaN(r[0]) && r.slice(1).some((x) => x > 0));
  const mix = mergeDay(prev && prev.mix, add, now, CT);

  const day = CT.date(now), L = lf ? lf.labels.map(Date.parse) : [], ser = (name) => (lf.datasets.find((d) => d.label === name) || {data: []}).data;
  const inDay = (t) => CT.date(t) === day, inWs = (t) => t >= CT.utc(+day.slice(0, 4), +day.slice(5, 7), +day.slice(8, 10), 0, 0) && t < now + 30 * 3600000;
  const pairs = (name, keep) => L.map((t, i) => [t, ser(name)[i]]).filter(([t, v]) => v !== null && v !== undefined && keep(t));
  const act = pairs('Actual Load', inDay), fc = hourly(pairs('Mid-Term Load Forecast', inDay));
  const load = [...act.map(([t, v]) => [t, r1(v / 1000), null]), ...[...fc].map(([t, v]) => [t, null, r1(v / 1000)])].sort((a, b) => a[0] - b[0]);
  const ha = (n) => hourly(pairs(n, inWs));
  const wa = ha('Actual Wind'), wf = ha('Mid-Term Wind Forecast'), sa = ha('Actual Solar'), sf = ha('Mid-Term Solar Forecast');
  const hours = [...new Set([...wa.keys(), ...wf.keys(), ...sa.keys(), ...sf.keys()])].sort((a, b) => a - b);
  const g1 = (m, h) => (m.has(h) ? gw(m.get(h)) : null);
  const ws = hours.map((h) => [h, g1(wa, h), g1(wf, h), g1(sa, h), g1(sf, h)]);

  let mec = (prev && prev.mec) || [], hubs = (prev && prev.hubs) || [];
  if (lmp) {
    const lines = lmp.split('\n'), head = lines[0].replace('\r', '').split(','), ix = (n) => head.indexOf(n);
    const hubRows = lines.filter((l) => l.includes('_HUB,')).map((l) => l.replace('\r', '').split(','));
    const north = hubRows.find((r) => r[ix('Settlement Location')] === 'SPPNORTH_HUB');
    if (north) {
      const t = Date.parse(north[ix('GMTIntervalEnd')].replace(/(\d{2})\/(\d{2})\/(\d{4}) /, '$3-$1-$2T') + 'Z') - 300000;
      mec = mergeDay(mec, [[t, r2(+north[ix('MEC')])]], now, CT);
    }
    const nice = {SPPNORTH_HUB: 'North hub', SPPSOUTH_HUB: 'South hub'};
    const got = hubRows.filter((r) => nice[r[ix('Settlement Location')]]).map((r) => [nice[r[ix('Settlement Location')]], r2(+r[ix('LMP')])]);
    if (got.length) hubs = got.sort((a, b) => b[1] - a[1]);
  }
  const fcv = [...fc.values()];
  if (!lf && prev) return {...prev, fuels: SP_FUELS, mix, hubs, mec, snap: {...prev.snap, mec: mec.length ? mec.at(-1)[1] : undefined}};
  return {fuels: SP_FUELS, mix, load, ws, hubs, mec,
    snap: {demand: act.length ? act.at(-1)[1] : undefined, peak: fcv.length ? Math.max(...fcv) : undefined, mec: mec.length ? mec.at(-1)[1] : undefined}};
}

// ---------- EIA-930 (api.eia.gov v2): hourly, every balancing region, no prices; needs the EIA_KEY secret ----------
// Times are UTC hour ENDING ("2026-12-19T05" = 04:00-05:00 UTC); stored as the hour's start.
const EIA_FUEL = {COL: 'Coal', NG: 'Gas', NUC: 'Nuclear', OIL: 'Oil', WAT: 'Hydro', PS: 'Hydro', SUN: 'Solar', SNB: 'Solar',
  WND: 'Wind', BAT: 'Battery', GEO: 'Other', OTH: 'Other', UNK: 'Other', OES: 'Other'};
const EIA_FUELS = ['Nuclear', 'Coal', 'Oil', 'Gas', 'Hydro', 'Other', 'Battery', 'Wind', 'Solar'];
const EIA_UA = {'User-Agent': 'grid-proxy/1.0 (+https://github.com/ejtastad/miso-grid)'};   // EIA refuses browser-like strings
async function eiaGet(env, route, region, types, startMs) {
  if (!env || !env.EIA_KEY) throw new Error('EIA_KEY secret is not set');
  const q = new URLSearchParams({api_key: env.EIA_KEY, frequency: 'hourly', 'data[0]': 'value', 
    start: new Date(startMs).toISOString().slice(0, 13), 'sort[0][column]': 'period', 'sort[0][direction]': 'asc', length: '5000'});
  for (const r of [].concat(region)) q.append('facets[respondent][]', r);
  for (const t of types) q.append(route === 'region-data' ? 'facets[type][]' : 'facets[fueltype][]', t);
  let r;
  try { r = await fetch(`https://api.eia.gov/v2/electricity/rto/${route}/data/?${q}`, {headers: EIA_UA}); }
  catch (e) { throw new Error(`EIA ${route}: network error`); }   // never put the URL (it holds the key) in an error
  if (!r.ok) throw new Error(`EIA ${route}: HTTP ${r.status}`);
  return (await r.json()).response.data;
}
const eiaT = (p) => Date.parse(p + ':00:00Z') - 3600000;
// CAISO (respondent CISO) reports its batteries to EIA as "other" (OTH; its BAT is empty): about +8 GW in the evening,
// -10 GW charging at midday. In sums that include it (US48, region CAL) its OTH is moved from Other to Battery.
async function cisoBattery(env, startMs) {
  const rows = await eiaGet(env, 'fuel-type-data', 'CISO', ['OTH'], startMs);
  return new Map(rows.filter((r) => r.value !== null).map((r) => [eiaT(r.period), +r.value || 0]));
}
// add one EIA row to an hour's fuel sums; bat = CAISO's battery MW that hour when the row's sum includes CAISO
function addFuel(m, r, bat) {
  const v = +r.value || 0;
  if (r.fueltype === 'OTH' && bat !== undefined) { m.Other += Math.max(0, v - bat); m.Battery += Math.max(0, bat); }
  else m[EIA_FUEL[r.fueltype]] += Math.max(0, v);
}
function eiaSource(region) {
  const one = eiaOne(region);
  if (region !== 'US48') return one;
  // Lower 48: also each region's mix in the latest hour every region has reported
  return async (now, prev, env) => {
    const d = await one(now, prev, env), from = (d.snap.latest || now) - 6 * 3600000;
    const [fuel, cb] = await Promise.all([eiaGet(env, 'fuel-type-data', Object.values(EIA_REGIONS), [], from), cisoBattery(env, from)]);
    const by = new Map();   // t -> region -> fuel sums
    for (const r of fuel) {
      const k = EIA_FUEL[r.fueltype], t = eiaT(r.period);
      if (!k || isNaN(t) || r.value === null) continue;
      if (!by.has(t)) by.set(t, {});
      const m = by.get(t); m[r.respondent] ||= Object.fromEntries(EIA_FUELS.map((f) => [f, 0]));
      addFuel(m[r.respondent], r, r.respondent === 'CAL' ? cb.get(t) : undefined);
    }
    const n = Object.keys(EIA_REGIONS).length;
    const t = [...by.keys()].filter((t) => Object.keys(by.get(t)).length === n).sort((a, b) => a - b).at(-1);
    if (t !== undefined) {
      d.regions = {t, rows: Object.fromEntries(Object.entries(EIA_REGIONS).map(([g, code]) => [g, EIA_FUELS.map((f) => r1(by.get(t)[code][f] / 1000))]))};
    }
    return d;
  };
}
function eiaOne(region) {
  return async (now, prev, env) => {
    const start = now - 36 * 3600000;
    const [fuel, reg, cb] = await Promise.all([eiaGet(env, 'fuel-type-data', region, [], start),
      eiaGet(env, 'region-data', region, ['D', 'DF', 'TI'], start), region === 'US48' ? cisoBattery(env, start) : null]);
    const by = new Map(), net = new Map(cb || []);   // net: batteries' output less charging, CAISO's included in US48
    for (const r of fuel) {
      const k = EIA_FUEL[r.fueltype], t = eiaT(r.period);
      if (!k || isNaN(t) || r.value === null) continue;
      if (r.fueltype === 'BAT') net.set(t, (net.get(t) || 0) + (+r.value || 0));
      if (!by.has(t)) by.set(t, Object.fromEntries(EIA_FUELS.map((f) => [f, 0])));
      addFuel(by.get(t), r, cb ? cb.get(t) : undefined);
    }
    // the last 24 hours reported (EIA runs hours behind, so "today" may be nearly empty)
    const times = [...by.keys()].sort((a, b) => a - b), last = times.at(-1);
    for (const [t, v] of net) if (by.has(t)) by.get(t).Battery = Math.max(0, v);   // as in the history: supply or charging, never both
    const mix = times.filter((t) => t > last - 24 * 3600000).map((t) => [t, ...EIA_FUELS.map((f) => r1(by.get(t)[f] / 1000))]);
    const ser = (type) => reg.filter((r) => r.type === type && r.value !== null).map((r) => [eiaT(r.period), +r.value]);
    const d = ser('D'), df = ser('DF'), ti = ser('TI');
    const from = mix.length ? mix[0][0] : now - 24 * 3600000;
    const load = [...d.filter(([t]) => t >= from).map(([t, v]) => [t, r1(v / 1000), null]),
      ...df.filter(([t]) => t >= from).map(([t, v]) => [t, null, r1(v / 1000)])].sort((a, b) => a[0] - b[0]);
    const dfNext = df.filter(([t]) => t > (d.length ? d.at(-1)[0] : 0));
    return {fuels: EIA_FUELS, mix, charge: mix.map(([t]) => (net.has(t) ? chargeOf(net.get(t)) : null)), load, ws: null, hubs: [], mec: [], hourly: true,
      snap: {demand: d.length ? d.at(-1)[1] : undefined, peak: df.length ? Math.max(...df.filter(([t]) => t >= from).map((q) => q[1])) : undefined,
        flow: ti.length ? ti.at(-1)[1] : undefined, latest: last}};   // EIA's interchange: positive = net exports
  };
}

const SOURCES = {miso, nyiso, isone, caiso, ercot, ...Object.fromEntries(Object.entries(EIA_GRIDS).map(([g, r]) => [g, eiaSource(r)]))};

async function refresh(env, names) {
  const now = Date.now(), key = keyOf(names[0]);
  const prev = (await env.GRID.get(key, 'json')) || {grids: {}};
  const res = await Promise.allSettled(names.map((g) => SOURCES[g](now, prev.grids[g], env)));
  const out = {at: now, grids: {}, errors: {}};
  res.forEach((r, i) => {
    const g = names[i];
    if (r.status === 'fulfilled') {
      const {warn, ...v} = r.value;
      out.grids[g] = {...v, at: now};
      if (warn) out.errors[g] = String(warn).slice(0, 200);
    }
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
    if (!m || !SCHEDULED.has(m[1])) return reply({error: 'not found; use /live/<grid>, grid = ' + [...SCHEDULED].join(', ')}, 404);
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
