// Run the Worker locally without wrangler: node worker/dev/local.mjs [port]
// In-memory KV; refreshes on start and every 5 minutes; prints the CPU time each grid's work takes
// (the free Workers plan allows 10 ms of CPU per cron run; waiting on the network doesn't count).
import http from 'node:http';
import worker, {refresh, GROUPS} from '../src/index.js';

const store = new Map();
const env = {GRID: {
  async get(k, type) { const v = store.get(k); return v === undefined ? null : type === 'json' ? JSON.parse(v) : v; },
  async put(k, v) { store.set(k, v); },
}};

// CPU time spent in our own code: wrap fetch so network waits are excluded
async function cpuOf(fn) {
  let cpu = 0, mark = process.cpuUsage();
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (...a) => { const u = process.cpuUsage(mark); cpu += u.user + u.system;
    const r = await realFetch(...a); const t = await r.text(); mark = process.cpuUsage();
    return new Response(t, {status: r.status, headers: r.headers}); };
  try { const v = await fn(); const u = process.cpuUsage(mark); cpu += u.user + u.system; return [v, cpu / 1000]; }
  finally { globalThis.fetch = realFetch; }
}

async function tick() {
  for (const names of Object.values(GROUPS)) {
    const [, ms] = await cpuOf(() => refresh(env, names));
    console.log(`${names.join(' + ')}: ${ms.toFixed(1)} ms CPU (Node counts its own network work too, so a Worker uses less)`);
  }
}

await tick();
console.log('second run (warm):');
await tick();
setInterval(tick, 5 * 60000);
const port = +process.argv[2] || 8787;
http.createServer(async (req, res) => {
  const r = await worker.fetch(new Request('http://localhost' + req.url, {method: req.method}), env);
  res.writeHead(r.status, Object.fromEntries(r.headers));
  res.end(await r.text());
}).listen(port, '127.0.0.1', () => console.log(`grid proxy on http://127.0.0.1:${port}/live/<grid>`));
