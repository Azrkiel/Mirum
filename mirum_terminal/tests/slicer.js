// Runs backend/slicing/core.js for the tests. The first line of stdin is the code, as JSON. Each line after it is a job
// {id, steps: [[name, function, ...arguments]]}; an argument {"$": name} is an earlier result. Answers one line each.
"use strict";
let S = null;
const plain = (v) => v instanceof Uint8Array && v.length > 4096 ? { base64: Buffer.from(v).toString("base64") } : ArrayBuffer.isView(v) ? Array.from(v) : v;
const own = {
  mesh: (points, faces) => S.makeMesh(points, faces),
  shape: (mesh) => ({ volume: mesh.volume, size: mesh.size, closed: S.neighbours(mesh).closed }),
  filled: (solid, settings, cells) => { // volume of the sampled cells
    const g = S.sample(solid, settings, cells ?? S.cellsFor(solid.size, settings));
    let sum = 0;
    for (const v of g.all) sum += v;
    return sum / 255 * g.ax * g.ay * g.az;
  },
  bands: (solid, settings, cells) => { const g = S.sample(solid, settings, cells); return Array.from({ length: g.nz }, (_, k) => { let s = 0; for (let i = k * g.nx * g.ny; i < (k + 1) * g.nx * g.ny; i++) s += g.all[i]; return s / 255 * g.ax * g.ay; }); },
  face: (mesh, triangle) => S.faceAt(mesh, S.neighbours(mesh).across, triangle),
  long: (lines) => { let s = 0; for (let i = 0; i < lines.length; i += 4) s += Math.hypot(lines[i + 2] - lines[i], lines[i + 3] - lines[i + 1]); return s; },
  get: (thing, key) => thing[key],
  measuredMaterial: (s) => S.corrected(S.material(s.material), s.measured),
  file: async (...all) => ({ base64: Buffer.from(await S.threeMf(...all)).toString("base64") }),
  names: () => ({ materials: S.MATERIALS, patterns: Object.keys(S.PATTERNS), processes: Object.keys(S.PROCESSES), ups: S.UPS, spread: S.SPREAD,
    kept: Object.fromEntries(Object.entries(S.PATTERNS).map(([k, p]) => [k, Array.from({ length: 101 }, (_, i) => [p.flat(i / 100), p.up(i / 100)])])) }),
};
const lines = require("readline").createInterface({ input: process.stdin });
let queue = Promise.resolve();
lines.on("line", (line) => { queue = queue.then(() => work(line)); });
async function work(line) {
  if (!S) { S = new Function(JSON.parse(line) + "\nreturn MirumSlicing;")(); return; }
  const { steps } = JSON.parse(line), known = {};
  let reply;
  try {
    for (const [name, does, ...args] of steps) known[name] = await (own[does] ?? S[does])(...args.map(function look(a) { return a && a.$ ? known[a.$] : Array.isArray(a) ? a.map(look) : a && a.constructor === Object ? Object.fromEntries(Object.entries(a).map(([k, v]) => [k, look(v)])) : a; }));
    reply = { ok: plain(known[steps[steps.length - 1][0]]) };
  } catch (error) { reply = { error: error.message, kind: error.constructor.name }; }
  process.stdout.write(JSON.stringify(reply) + "\n");
}
