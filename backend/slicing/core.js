// Slicing, weight and strength of one part, with no page and no network in it: docs/slicing.md says how it works.
// The 3D view runs this in the browser (and its strength part in a worker); the tests run the same text in Node.
// Lengths are mm, forces N, stresses MPa, masses g. "Print frame" is the part turned so that its layers stack along Z.
const MirumSlicing = ((MATERIALS) => {
"use strict";

class SliceError extends Error {}
const fail = (text) => { throw new SliceError(text); };
const clamp = (v, low, high) => v < low ? low : v > high ? high : v;

// ------------------------------------------------------------------ materials and settings

// How much of the solid material's stiffness and strength an infill keeps at density r (0 to 1), along the layers
// (flat) and across them (up), and in shear across them. Sources and checks: docs/slicing.md, "Infill".
const partly = (c) => (r) => c * r + (1 - c) * r ** 3;
const straight = (r) => r;
const PATTERNS = {
  "grid": { name: "Grid", bambu: "grid", flat: partly(1 / 4), up: straight },
  "gyroid": { name: "Gyroid", bambu: "gyroid", flat: partly(1 / 3), up: partly(1 / 3) },
  "cubic": { name: "Cubic", bambu: "cubic", flat: partly(1 / 3), up: partly(1 / 3) },
  "triangles": { name: "Triangles", bambu: "triangles", flat: partly(1 / 3), up: straight },
  "tri-hexagon": { name: "Tri-hexagon", bambu: "tri-hexagon", flat: partly(1 / 3), up: straight },
  "honeycomb": { name: "Honeycomb", bambu: "honeycomb", flat: partly(.1), up: straight, holds: (r) => r * (1.38 - .38 * r) },
  "rectilinear": { name: "Rectilinear", bambu: "zig-zag", flat: partly(.1), up: (r) => r * r },
};
// The share of the room inside that the infill really fills. Slicers draw two of a honeycomb's six walls twice, so it holds
// more than its setting says; the rest hold what they say.
const shareHeld = (s) => s.density >= 100 ? 1 : (PATTERNS[s.pattern].holds ?? straight)(s.density / 100);
// What each way of making a part lets you set. The infill lock is this table, not the page.
const PROCESSES = {
  "filament": { infill: true, patterns: Object.keys(PATTERNS), density: [5, 100], walls: [1, 12], skins: [1, 20], layer: [.08, .32],
    start: { pattern: "gyroid", density: 20, walls: 3, skins: 5, layer: .2 } },
  "powder-bed": { infill: true, patterns: ["gyroid", "cubic"], density: [15, 100], wall: [.8, 10],
    start: { pattern: "gyroid", density: 100, wall: 1.5 } },
  "none": { infill: false, start: {} },
};
const LINE = .45; // width of a printed line with a 0.4 mm nozzle, as Bambu Studio's standard profiles set it
const UPS = ["+Z", "-Z", "+X", "-X", "+Y", "-Y"];

// Share of (measured / predicted) force that the published tests in docs/slicing.md fell in, widened to round numbers.
// For what those tests do not cover, the wider range is a judgement and the page says so.
const SPREAD = { "filament": [.65, 1.6], "powder-bed": [.6, 1.4], "none": [.7, 1.3], "grain": [.5, 1.4], "layers": [.5, 1.4] };

function material(id) { return MATERIALS.find((m) => m.id === id) || fail(`There is no material called ${id}`); }

function ranged(value, [low, high], what) {
  const n = Number(value);
  if (!Number.isFinite(n) || n < low - 1e-9 || n > high + 1e-9) fail(`${what} has to be from ${low} to ${high}`);
  return n;
}

// The settings a part is made with, checked. Refuses infill settings for a material that is not printed.
function settle(asked) {
  const m = material(asked.material), process = PROCESSES[m.process], start = process.start, own = {};
  if (asked.measured) { // what the person's own test bars took, as a share of what the data sheet says
    own.measured = {};
    for (const way of ["main", "across"]) if (asked.measured[way] !== undefined) own.measured[way] = ranged(asked.measured[way], [.2, 3], "Your own strength against the data sheet's");
  }
  const up = process.infill ? asked.up ?? "+Z" : "+Z"; // only a printed part has layers
  if (!UPS.includes(up)) fail(`The print direction has to be one of ${UPS.join(", ")}`);
  if (!process.infill) {
    for (const key of ["pattern", "density", "walls", "wall", "skins", "layer"]) {
      if (asked[key] !== undefined && asked[key] !== null) fail(`${m.name} is not printed, so it has no infill or wall settings`);
    }
    const grain = m.grain ? asked.grain ?? "X" : null;
    if (m.grain && !["X", "Y", "Z"].includes(grain)) fail("The grain has to run along X, Y or Z");
    return { material: m.id, process: m.process, density: 100, up, grain, ...own };
  }
  const pattern = asked.pattern ?? start.pattern;
  if (!process.patterns.includes(pattern)) fail(`${m.name} cannot be made with the infill pattern ${pattern}`);
  const density = ranged(asked.density ?? start.density, process.density, "Infill density");
  const out = { material: m.id, process: m.process, pattern, density, up, ...own };
  if (m.process === "filament") {
    out.walls = Math.round(ranged(asked.walls ?? start.walls, process.walls, "The number of walls"));
    out.skins = Math.round(ranged(asked.skins ?? start.skins, process.skins, "The number of top and bottom layers"));
    out.layer = ranged(asked.layer ?? start.layer, process.layer, "Layer height");
    out.wall = wallThickness(out.walls, out.layer);
    out.skin = out.skins * out.layer;
  } else {
    out.wall = out.skin = ranged(asked.wall ?? start.wall, process.wall, "Wall thickness");
  }
  return out;
}

// Lines next to each other overlap a little, because a printed line has round sides (as slicers count it).
// The material with the strengths that the person measured. ``main`` is along the layers or the grain, ``across`` is across
// them. With only ``main`` known, a weaker spool is taken to hold together less well across its layers too.
function corrected(m, { main, across } = {}) {
  const one = main ?? 1, two = across ?? Math.min(1, one), by = (keys, share) => keys.filter((k) => m[k]).map((k) => [k, m[k] * share]);
  const flat = ["strength", "bending"], up = ["strength_z", "bending_z", "crush_z"];
  if (m.process === "none" && !m.grain) return { ...m, ...Object.fromEntries(by([...flat, ...up, "shear", "yields"], one)) };
  return { ...m, ...Object.fromEntries([...by(flat, m.grain ? two : one), ...by(up, m.grain ? one : two), ...by(["shear"], two), ...by(["yields"], one)]) };
}

function wallThickness(walls, layer) {
  const overlap = layer * (1 - Math.PI / 4);
  return LINE + (walls - 1) * (LINE - overlap);
}

// ------------------------------------------------------------------ the mesh

// Merges corners at the same place, drops triangles that have collapsed, and measures the result.
function makeMesh(points, faces) {
  const count = points.length / 3, slots = 1 << Math.ceil(Math.log2(Math.max(16, count * 2)));
  const table = new Int32Array(slots).fill(-1), of = new Uint32Array(count), kept = [];
  const bits = new Float64Array(1), words = new Uint32Array(bits.buffer);
  const hash = (v, h) => { bits[0] = v + 0; h = Math.imul(h ^ words[0], 0x9E3779B1); h = Math.imul(h ^ (h >>> 15) ^ words[1], 0x85EBCA77); return h ^ (h >>> 13); };
  for (let i = 0; i < count; i++) {
    const x = points[3 * i], y = points[3 * i + 1], z = points[3 * i + 2];
    let at = (hash(z, hash(y, hash(x, 17))) >>> 0) & (slots - 1);
    for (;; at = (at + 1) & (slots - 1)) {
      const k = table[at];
      if (k < 0) { table[at] = kept.length / 3; of[i] = kept.length / 3; kept.push(x, y, z); break; }
      if (kept[3 * k] === x && kept[3 * k + 1] === y && kept[3 * k + 2] === z) { of[i] = k; break; }
    }
  }
  const out = [];
  for (let f = 0; f < faces.length; f += 3) {
    const a = of[faces[f]], b = of[faces[f + 1]], c = of[faces[f + 2]];
    if (a !== b && b !== c && a !== c) out.push(a, b, c);
  }
  let f = Uint32Array.from(out), mended = false;
  if (f.length < 2e5 || !sound(f)) { // looking for halves that are inside out takes too long on the largest surfaces
    const better = mend(kept, f);
    mended = better.length !== f.length || better.some((v, i) => v !== f[i]);
    f = better;
  }
  return Object.assign(measure({ points: Float64Array.from(kept), faces: f }), { mended });
}

// Whether every edge is walked as often one way as the other, as on a surface that is closed and faces outwards all over.
function sound(f) {
  let sum = 0, other = 0;
  const mix = (v, by) => { v = Math.imul(v ^ (v >>> 15) ^ by, 0x85EBCA77); return Math.imul(v ^ (v >>> 13), 0xC2B2AE3D) ^ (v >>> 16); };
  for (let e = 0; e < f.length; e++) {
    const a = f[e], b = f[e % 3 === 2 ? e - 2 : e + 1];
    sum = sum + Math.imul(mix(a, 0x27D4EB2F), mix(b, 0x165667B1)) - Math.imul(mix(b, 0x27D4EB2F), mix(a, 0x165667B1)) | 0;
    other = other + Math.imul(mix(a, 0x1B873593), mix(b, 0x2545F491)) - Math.imul(mix(b, 0x1B873593), mix(a, 0x2545F491)) | 0;
  }
  return sum === 0 && other === 0;
}

// What slicers do with a surface that is not sound: walls inside the part, where two halves meet, are taken out,
// triangles that face the wrong way are turned round, and holes are closed. ``points`` gets the middles of the holes.
function mend(points, faces) {
  const same = new Map();
  for (let i = 0; i < faces.length; i += 3) {
    const key = [faces[i], faces[i + 1], faces[i + 2]].sort((a, b) => a - b).join();
    if (same.has(key)) same.delete(key); else same.set(key, i); // of two triangles in the same place neither is outside
  }
  const f = [];
  for (const i of same.values()) f.push(faces[i], faces[i + 1], faces[i + 2]);
  const count = f.length / 3, edges = new Map(), ends = (e) => [f[e], f[e % 3 === 2 ? e - 2 : e + 1]];
  for (let e = 0; e < f.length; e++) { const [a, b] = ends(e), key = a < b ? `${a},${b}` : `${b},${a}`; if (edges.has(key)) edges.get(key).push(e); else edges.set(key, [e]); }
  const pairs = Array.from({ length: f.length }, () => -1);
  for (const list of edges.values()) if (list.length === 2) { pairs[list[0]] = list[1]; pairs[list[1]] = list[0]; }

  // one way round for each connected piece
  const turned = new Int8Array(count), pieces = []; // 1 as it was, -1 turned
  const volume = (t) => { const [a, b, c] = [0, 1, 2].map((q) => 3 * f[3 * t + q]), p = points; return turned[t] * (p[a] * (p[b + 1] * p[c + 2] - p[b + 2] * p[c + 1]) + p[a + 1] * (p[b + 2] * p[c] - p[b] * p[c + 2]) + p[a + 2] * (p[b] * p[c + 1] - p[b + 1] * p[c])); };
  for (let seed = 0; seed < count; seed++) {
    if (turned[seed]) continue;
    const piece = [seed];
    let mixed = false, sum = 0;
    turned[seed] = 1;
    for (let at = 0; at < piece.length; at++) for (let q = 0; q < 3; q++) {
      const e = 3 * piece[at] + q, o = pairs[e];
      if (o < 0) continue;
      const t = Math.floor(o / 3), way = ends(e)[0] === ends(o)[0] ? -turned[piece[at]] : turned[piece[at]];
      if (way < 0 && turned[piece[at]] > 0) mixed = true;
      if (!turned[t]) { turned[t] = way; piece.push(t); }
    }
    const low = [1e300, 1e300, 1e300], high = [-1e300, -1e300, -1e300];
    for (const t of piece) {
      sum += volume(t);
      for (let q = 0; q < 9; q++) { const k = q % 3, v = points[3 * f[3 * t + Math.floor(q / 3)] + k]; if (v < low[k]) low[k] = v; if (v > high[k]) high[k] = v; }
    }
    pieces.push({ piece, mixed, sum, low, high });
  }
  // a piece that was inside out as a whole is a hollow if another one is around it. When all are, ``measure`` turns them
  const whole = pieces.some((o) => o.sum > 0 || o.mixed);
  for (const o of pieces) {
    const around = !o.mixed && pieces.some((b) => b !== o && b.sum > 0 && [0, 1, 2].every((k) => b.low[k] < o.low[k] && b.high[k] > o.high[k]));
    if (whole && o.sum < 0 && !around) for (const t of o.piece) turned[t] = -turned[t];
  }
  for (let t = 0; t < count; t++) if (turned[t] < 0) { const k = f[3 * t + 1]; f[3 * t + 1] = f[3 * t + 2]; f[3 * t + 2] = k; }

  // close each hole with a fan from its middle
  const onward = new Map();
  for (let e = 0; e < count * 3; e++) { const [a, b] = ends(e); if (edges.get(a < b ? `${a},${b}` : `${b},${a}`).length > 1) continue; if (!onward.has(b)) onward.set(b, []); onward.get(b).push(a); }
  for (const start of onward.keys()) while (onward.get(start).length) {
    const loop = [start];
    for (let at = onward.get(start).pop(); at !== undefined && at !== start; at = onward.get(at)?.pop()) loop.push(at);
    if (loop.length < 3) continue;
    const middle = points.length / 3;
    for (let k = 0; k < 3; k++) points.push(loop.reduce((t, v) => t + points[3 * v + k], 0) / loop.length);
    loop.forEach((v, i) => f.push(v, loop[(i + 1) % loop.length], middle));
  }
  return Uint32Array.from(f);
}

function measure(mesh) {
  const { points: p, faces: f } = mesh, low = [1e300, 1e300, 1e300], high = [-1e300, -1e300, -1e300];
  if (!f.length) fail("The part has no surface to slice");
  for (let i = 0; i < p.length; i++) { const k = i % 3; if (p[i] < low[k]) low[k] = p[i]; if (p[i] > high[k]) high[k] = p[i]; }
  let volume = 0;
  for (let i = 0; i < f.length; i += 3) {
    const a = 3 * f[i], b = 3 * f[i + 1], c = 3 * f[i + 2];
    const ax = p[a] - low[0], ay = p[a + 1] - low[1], az = p[a + 2] - low[2], bx = p[b] - low[0], by = p[b + 1] - low[1], bz = p[b + 2] - low[2],
      cx = p[c] - low[0], cy = p[c + 1] - low[1], cz = p[c + 2] - low[2];
    volume += (ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)) / 6;
  }
  if (volume < 0) { // inside out: turn every triangle round
    for (let i = 0; i < f.length; i += 3) { const t = f[i + 1]; f[i + 1] = f[i + 2]; f[i + 2] = t; }
    volume = -volume;
  }
  const size = high.map((v, k) => v - low[k]);
  if (!(volume > 0 && Math.min(...size) > 0)) fail("The part has no volume to slice");
  return Object.assign(mesh, { low, high, size, volume });
}

// The triangle on the other side of each edge, or -1. A mesh with a -1 has a hole or a bad edge.
function neighbours(mesh) {
  const f = mesh.faces, n = mesh.points.length / 3, across = new Int32Array(f.length).fill(-1), seen = new Map();
  for (let e = 0; e < f.length; e++) {
    const a = f[e], b = f[e % 3 === 2 ? e - 2 : e + 1], back = b * n + a, other = seen.get(back);
    if (other !== undefined) { across[e] = Math.floor(other / 3); across[other] = Math.floor(e / 3); seen.delete(back); }
    else seen.set(a * n + b, e);
  }
  return { across, closed: seen.size === 0 };
}

function normalOf(mesh, t) {
  const p = mesh.points, a = 3 * mesh.faces[3 * t], b = 3 * mesh.faces[3 * t + 1], c = 3 * mesh.faces[3 * t + 2];
  const ux = p[b] - p[a], uy = p[b + 1] - p[a + 1], uz = p[b + 2] - p[a + 2], vx = p[c] - p[a], vy = p[c + 1] - p[a + 1], vz = p[c + 2] - p[a + 2];
  const x = uy * vz - uz * vy, y = uz * vx - ux * vz, z = ux * vy - uy * vx, long = Math.hypot(x, y, z) || 1;
  return [x / long, y / long, z / long, long / 2];
}

// The face that a triangle belongs to: the flat one, or the whole curved one, such as the wall of a hole.
function faceAt(mesh, across, seed) {
  const start = normalOf(mesh, seed), area = new Map();
  const grow = (joins) => {
    const found = new Set([seed]), todo = [seed];
    while (todo.length) {
      const t = todo.pop(), n = normalOf(mesh, t);
      for (let k = 0; k < 3; k++) {
        const o = across[3 * t + k];
        if (o >= 0 && !found.has(o) && joins(n, normalOf(mesh, o))) { found.add(o); todo.push(o); }
      }
    }
    return found;
  };
  const sum = (set) => { let s = 0; for (const t of set) { if (!area.has(t)) area.set(t, normalOf(mesh, t)[3]); s += area.get(t); } return s; };
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const flat = grow((_, o) => dot(start, o) > .9998), smooth = grow((n, o) => dot(n, o) > .9);
  const chosen = sum(flat) > .3 * sum(smooth) ? flat : smooth;
  return Uint32Array.from(chosen).sort();
}

const TURNS = { // rows: where the print frame's X, Y and Z point in the part
  "+Z": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "-Z": [[1, 0, 0], [0, -1, 0], [0, 0, -1]],
  "+X": [[0, 1, 0], [0, 0, 1], [1, 0, 0]], "-X": [[0, 0, 1], [0, 1, 0], [-1, 0, 0]],
  "+Y": [[0, 0, 1], [1, 0, 0], [0, 1, 0]], "-Y": [[1, 0, 0], [0, 0, 1], [0, -1, 0]],
};
const apply = (r, v) => r.map((row) => row[0] * v[0] + row[1] * v[1] + row[2] * v[2]);
const undo = (r, v) => [0, 1, 2].map((k) => r[0][k] * v[0] + r[1][k] * v[1] + r[2][k] * v[2]);

// The part in the print frame, standing on Z = 0 with its corner at the origin. ``back`` takes a point to the part again.
function stand(mesh, up) {
  const r = TURNS[up], p = mesh.points, q = new Float64Array(p.length);
  for (let i = 0; i < p.length; i += 3) q.set(apply(r, [p[i], p[i + 1], p[i + 2]]), i);
  const out = measure({ points: q, faces: mesh.faces.slice() }), corner = out.low.slice();
  for (let i = 0; i < q.length; i++) q[i] -= corner[i % 3];
  out.low = [0, 0, 0]; out.high = out.size.slice(); out.turn = r;
  out.back = (v) => undo(r, v.map((x, k) => x + corner[k]));
  return out;
}

// ------------------------------------------------------------------ slices

// The outline of the part at each height, as directed segments [x0, y0, x1, y1] with the material on their left.
function outlines(mesh, heights) {
  const { points: p, faces: f } = mesh, n = heights.length, lists = heights.map(() => []);
  if (!n) return lists;
  for (let i = 0; i < f.length; i += 3) {
    const v = [3 * f[i], 3 * f[i + 1], 3 * f[i + 2]], z = [p[v[0] + 2], p[v[1] + 2], p[v[2] + 2]];
    const bottom = Math.min(...z), top = Math.max(...z);
    let first = 0, last = n;
    while (first < last) { const mid = (first + last) >> 1; if (heights[mid] < bottom) first = mid + 1; else last = mid; }
    for (let k = first; k < n && heights[k] < top; k++) {
      const h = heights[k];
      let from = null, to = null;
      for (let e = 0; e < 3; e++) { // a corner on the plane counts as above it, so every outline closes
        const a = e, b = (e + 1) % 3, belowA = z[a] < h, belowB = z[b] < h;
        if (belowA === belowB) continue;
        // from the same end whichever triangle asks, so both sides of an edge give the same point
        const swap = v[a] > v[b], s = swap ? b : a, o = swap ? a : b, t = (h - z[s]) / (z[o] - z[s]);
        const at = [p[v[s]] + t * (p[v[o]] - p[v[s]]), p[v[s] + 1] + t * (p[v[o] + 1] - p[v[s] + 1])];
        if (belowA) to = at; else from = at;
      }
      if (from && to && (from[0] !== to[0] || from[1] !== to[1])) lists[k].push(to[0], to[1], from[0], from[1]);
    }
  }
  return lists;
}

// Signed distance to an outline at the middles of a grid's cells, exact up to ``reach`` and cut off there; inside is
// positive. ``grid`` is {nx, ny, ax, ay}, starting at the origin. ``wide``, when given, gets how wide each cell is
// towards the outline nearest to it: ax, ay, or between them on a slope.
function distances(segments, grid, reach, wide = null) {
  const { nx, ny, ax, ay } = grid, d = new Float32Array(nx * ny).fill(reach), wind = new Int16Array(nx * ny + 1);
  for (let s = 0; s < segments.length; s += 4) {
    const x0 = segments[s], y0 = segments[s + 1], x1 = segments[s + 2], y1 = segments[s + 3], dx = x1 - x0, dy = y1 - y0, long = dx * dx + dy * dy;
    const j0 = Math.max(0, Math.ceil((Math.min(y0, y1) - reach) / ay - .5)), j1 = Math.min(ny - 1, Math.floor((Math.max(y0, y1) + reach) / ay - .5));
    for (let j = j0; j <= j1; j++) {
      const y = (j + .5) * ay;
      // only the cells of this row that can be within reach of the segment
      let ta = 0, tb = 1;
      if (dy !== 0) { const p = (y - reach - y0) / dy, q = (y + reach - y0) / dy; ta = clamp(Math.min(p, q), 0, 1); tb = clamp(Math.max(p, q), 0, 1); }
      const xa = x0 + ta * dx, xb = x0 + tb * dx;
      const i0 = Math.max(0, Math.ceil((Math.min(xa, xb) - reach) / ax - .5)), i1 = Math.min(nx - 1, Math.floor((Math.max(xa, xb) + reach) / ax - .5));
      for (let i = i0; i <= i1; i++) {
        const x = (i + .5) * ax, t = clamp(((x - x0) * dx + (y - y0) * dy) / long, 0, 1), far = Math.hypot(x - x0 - t * dx, y - y0 - t * dy);
        if (far < d[j * nx + i]) {
          d[j * nx + i] = far;
          if (wide) { const [u, v, size] = far > 1e-9 ? [x - x0 - t * dx, y - y0 - t * dy, far] : [dy, dx, Math.sqrt(long)]; wide[j * nx + i] = Math.hypot(ax * u, ay * v) / size; }
        }
      }
    }
    // each crossing of a row turns everything to its right by one
    const up = y1 > y0, a = up ? y0 : y1, b = up ? y1 : y0;
    for (let j = Math.max(0, Math.floor(a / ay - .5)); j < ny && (j + .5) * ay < b; j++) {
      if ((j + .5) * ay < a) continue; // the same test at both ends, or a row through a corner is counted twice or not at all
      const y = (j + .5) * ay, x = x0 + (y - y0) / dy * dx, i = Math.max(0, Math.ceil(x / ax - .5));
      if (i < nx) wind[j * nx + i] += up ? 1 : -1;
    }
  }
  for (let j = 0; j < ny; j++) {
    for (let i = 0, w = 0; i < nx; i++) { w += wind[j * nx + i]; if (w === 0) d[j * nx + i] = -d[j * nx + i]; }
  }
  return d;
}

// How much of each cell of a box grid is material, and how much of it is infill, both 0 to 255.
function sample(solid, settings, cells) {
  const [nx, ny, nz] = cells, size = solid.size, ax = size[0] / nx, ay = size[1] / ny, az = size[2] / nz, flat = nx * ny;
  const heights = Array.from({ length: nz }, (_, k) => (k + .5) * az), lists = outlines(solid, heights);
  const all = new Uint8Array(flat * nz), core = new Uint8Array(flat * nz), wall = settings.wall ?? 0;
  const most = Math.max(ax, ay), wide = new Float32Array(flat);
  const hollow = settings.density < 100;
  for (let k = 0; k < nz; k++) {
    const d = distances(lists[k], { nx, ny, ax, ay }, wall + 2 * most, wide.fill(most));
    for (let c = 0; c < flat; c++) { // a cell is full when the outline runs along its side, however long that side is
      all[k * flat + c] = 255 * clamp(.5 + d[c] / wide[c], 0, 1) + .5;
      if (hollow) core[k * flat + c] = 255 * clamp(.5 + (d[c] - wall) / wide[c], 0, 1) + .5;
    }
  }
  if (hollow) { // top and bottom skins: what lies within the skin's thickness of the open air above or below
    const reach = Math.ceil(settings.skin / az - 1e-9);
    for (let k = 0; k < nz; k++) for (let j = 1; j <= reach; j++) {
      const share = clamp(settings.skin / az - (j - 1), 0, 1);
      for (const o of [k - j, k + j]) for (let c = 0; c < flat; c++) {
        const at = k * flat + c;
        if (core[at] === 0) continue;
        const open = o < 0 || o >= nz ? 255 : 255 - all[o * flat + c], most = 255 - share * open;
        if (core[at] > most) core[at] = most;
      }
    }
  }
  return { nx, ny, nz, ax, ay, az, all, core };
}

// Cells for ``sample``: small enough for the walls, few enough for a browser.
function cellsFor(size, settings, most = 6e6) {
  const thin = Math.min(settings.wall ?? 1e9, Math.max(...size) / 60), want = clamp(thin, .2, 5);
  const grow = Math.max(1, Math.cbrt(size[0] * size[1] * size[2] / (want ** 3 * most)));
  return size.map((s) => clamp(Math.round(s / (want * grow)), 4, 900));
}

// Volumes and mass. ``solid`` comes from ``stand``.
function weigh(solid, settings, grid = sample(solid, settings, cellsFor(solid.size, settings))) {
  const cell = grid.ax * grid.ay * grid.az, m = material(settings.material);
  let core = 0, all = 0;
  for (let i = 0; i < grid.core.length; i++) { core += grid.core[i]; all += grid.all[i]; }
  const infillRoom = all ? Math.min(solid.volume, core / all * solid.volume) : 0, filled = infillRoom * shareHeld(settings);
  const used = solid.volume - infillRoom + filled;
  return { volume: solid.volume, used, room: infillRoom, mass: used / 1000 * m.density, solidMass: solid.volume / 1000 * m.density, cell };
}

// ------------------------------------------------------------------ one layer, for the picture

// Follows value = level through a grid of values; returns segments [x0, y0, x1, y1].
function contour(d, grid, level) {
  const { nx, ny, ax, ay } = grid, out = [];
  for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
    const a = d[j * nx + i] - level, b = d[j * nx + i + 1] - level, c = d[(j + 1) * nx + i + 1] - level, e = d[(j + 1) * nx + i] - level;
    const kind = (a > 0) | (b > 0) << 1 | (c > 0) << 2 | (e > 0) << 3;
    if (kind === 0 || kind === 15) continue;
    const x = (i + .5) * ax, y = (j + .5) * ay;
    const S = () => [x + ax * a / (a - b), y], E = () => [x + ax, y + ay * b / (b - c)], N = () => [x + ax * e / (e - c), y + ay], W = () => [x, y + ay * a / (a - e)];
    const add = (p, q) => out.push(p[0], p[1], q[0], q[1]);
    if (kind === 1 || kind === 14) add(W(), S()); else if (kind === 2 || kind === 13) add(S(), E()); else if (kind === 3 || kind === 12) add(W(), E());
    else if (kind === 4 || kind === 11) add(E(), N()); else if (kind === 6 || kind === 9) add(S(), N()); else if (kind === 7 || kind === 8) add(W(), N());
    else if (kind === 5) { add(W(), S()); add(E(), N()); } else { add(S(), E()); add(W(), N()); }
  }
  return out;
}

// Straight lines at an angle, ``gap`` apart, kept where ``inside(x, y)``.
function hatch(size, angle, gap, shift, inside, step, out) {
  const c = Math.cos(angle), s = Math.sin(angle), corners = [[0, 0], [size[0], 0], [0, size[1]], [size[0], size[1]]];
  const across = corners.map(([x, y]) => -s * x + c * y), along = corners.map(([x, y]) => c * x + s * y);
  const a0 = Math.min(...along), a1 = Math.max(...along);
  for (let n = Math.ceil((Math.min(...across) - shift) / gap); n * gap + shift < Math.max(...across); n++) {
    const o = n * gap + shift;
    let begun = null, last = a0;
    for (let t = a0; t <= a1 + step; t += step) {
      const ok = t <= a1 && inside(c * t - s * o, s * t + c * o);
      if (ok && begun === null) begun = t;
      if (!ok && begun !== null) { if (last > begun) out.push(c * begun - s * o, s * begun + c * o, c * last - s * o, s * last + c * o); begun = null; }
      last = t;
    }
  }
}

// The infill lines of one layer. Spacings follow Bambu Studio's (src/libslic3r/Fill), so the picture looks like its preview.
function infillLines(settings, size, z, index, inside, step, d, grid) {
  const r = settings.density / 100, w = settings.process === "filament" ? LINE : settings.wall, out = [], third = Math.PI / 3, turn = Math.PI / 4;
  const three = (a, b, c) => [a, b, c].forEach((shift, k) => hatch(size, turn + k * third, 3 * w / r, shift, inside, step, out));
  switch (settings.pattern) {
    case "rectilinear": hatch(size, index % 2 ? turn : -turn, w / r, 0, inside, step, out); break;
    case "grid": for (const a of [turn, -turn]) hatch(size, a, 2 * w / r, 0, inside, step, out); break;
    case "triangles": three(0, 0, 0); break;
    case "tri-hexagon": three(0, 0, 1.5 * w / r); break;
    case "cubic": { const s = z * Math.SQRT1_2; three(s, -s, s); break; }
    case "honeycomb": {
      const wide = w / r, side = wide / (Math.sqrt(3) / 2), short = wide / Math.sqrt(3), high = 2 * (side + short), add = (x0, y0, x1, y1) => {
        const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / step));
        for (let i = 0; i < n; i++) {
          const a = i / n, b = (i + 1) / n, p = [x0 + a * (x1 - x0), y0 + a * (y1 - y0)], q = [x0 + b * (x1 - x0), y0 + b * (y1 - y0)];
          if (inside(...p) && inside(...q)) out.push(...p, ...q);
        }
      };
      for (let x = -wide, i = 0; x < size[0] + wide; x += wide, i++) for (let y = -high; y < size[1] + high; y += high) {
        const a = i % 2 ? x + wide : x, b = i % 2 ? x : x + wide;
        add(b, y, a, y + short); add(a, y + short, a, y + short + side); add(a, y + short + side, b, y + 2 * short + side); add(b, y + 2 * short + side, b, y + high);
      }
      break;
    }
    case "gyroid": {
      const { nx, ny, ax, ay } = grid, g = new Float32Array(nx * ny), k = r * 2.44 / w, sz = Math.sin(k * z), cz = Math.cos(k * z);
      for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
        const x = k * (i + .5) * ax, y = k * (j + .5) * ay;
        g[j * nx + i] = Math.sin(x) * Math.cos(y) + Math.sin(y) * cz + sz * Math.cos(x);
      }
      const lines = contour(g, grid, 0);
      for (let i = 0; i < lines.length; i += 4) if (inside(lines[i], lines[i + 1]) && inside(lines[i + 2], lines[i + 3])) out.push(lines[i], lines[i + 1], lines[i + 2], lines[i + 3]);
    }
  }
  return out;
}

// What the printer lays down in one layer: walls, solid areas and infill, as segments, with the line width.
function layerLines(solid, settings, z) {
  const size = solid.size, step = clamp(Math.max(size[0], size[1]) / 700, .08, 2), nx = Math.ceil(size[0] / step) + 4, ny = Math.ceil(size[1] / step) + 4;
  const grid = { nx, ny, ax: step, ay: step }, filament = settings.process === "filament", width = filament ? LINE : settings.wall ?? 1;
  // the outline sits one and a half cells in from the grid's edge, so that lines at the edge close
  const inset = 1.5 * step, moved = (list) => Float64Array.from(list, (v) => v + inset);
  const near = settings.skin ? [1e-3, .5, .999].flatMap((t) => [z - t * settings.skin, z + t * settings.skin]) : [];
  const order = [z, ...near].map((h, i) => [h, i]).sort((a, b) => a[0] - b[0]), lists = outlines(solid, order.map(([h]) => h)), by = [];
  order.forEach(([, i], k) => { by[i] = moved(lists[k]); });
  const wall = settings.wall ?? 0, d = distances(by[0], grid, wall + 2 * step), walls = [], solidLines = [];
  if (settings.density >= 100 || !by[0].length) near.length = 0;
  let skin = null;
  if (near.length) {
    skin = new Uint8Array(nx * ny);
    for (let k = 1; k <= near.length; k++) { const e = distances(by[k], grid, step); for (let i = 0; i < e.length; i++) if (e[i] < 0) skin[i] = 1; }
  }
  if (filament) for (let n = 0; n < settings.walls; n++) walls.push(...contour(d, grid, LINE / 2 + n * (LINE - settings.layer * (1 - Math.PI / 4))));
  else walls.push(...by[0]);
  const cell = (x, y) => clamp(Math.floor(y / step), 0, ny - 1) * nx + clamp(Math.floor(x / step), 0, nx - 1);
  const box = [nx * step, ny * step], index = Math.floor(z / (settings.layer ?? 1)), full = settings.density >= 100;
  const inCore = (x, y) => { const c = cell(x, y); return d[c] > wall && !(skin && skin[c]); };
  const inSkin = (x, y) => { const c = cell(x, y); return d[c] > wall && (full || (skin && skin[c] === 1)); };
  if (filament) hatch(box, index % 2 ? Math.PI / 4 : -Math.PI / 4, LINE, 0, inSkin, step, solidLines);
  const infill = full ? [] : infillLines(settings, box, z, index, inCore, step, d, grid), out = (list) => Float32Array.from(list, (v) => v - inset);
  return { z, width, walls: out(walls), solid: out(solidLines), infill: out(infill) };
}

// ------------------------------------------------------------------ strength
// A finite element model on a grid of bricks. Each brick holds some solid material and some infill, the infill as a
// weaker, softer solid (PATTERNS). One newton is put on the loaded spot; the force that breaks the part follows from
// where the stress comes nearest to what the material can take. docs/slicing.md has the method and its checks.

const VOIGT = [[0, 0], [1, 1], [2, 2], [0, 1], [1, 2], [2, 0]];
const MIXES = 16; // steps between a brick of solid and one of infill

function inverse(a, n) { // of a small matrix, by Gauss-Jordan with row exchange
  const m = Float64Array.from(a), out = new Float64Array(n * n);
  for (let i = 0; i < n; i++) out[i * n + i] = 1;
  for (let c = 0; c < n; c++) {
    let best = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(m[r * n + c]) > Math.abs(m[best * n + c])) best = r;
    for (let k = 0; k < n; k++) {
      let t = m[c * n + k]; m[c * n + k] = m[best * n + k]; m[best * n + k] = t;
      t = out[c * n + k]; out[c * n + k] = out[best * n + k]; out[best * n + k] = t;
    }
    const pivot = m[c * n + c];
    for (let k = 0; k < n; k++) { m[c * n + k] /= pivot; out[c * n + k] /= pivot; }
    for (let r = 0; r < n; r++) {
      const by = m[r * n + c];
      if (r !== c && by !== 0) for (let k = 0; k < n; k++) { m[r * n + k] -= by * m[c * n + k]; out[r * n + k] -= by * out[c * n + k]; }
    }
  }
  return out;
}

// Stiffness (6 x 6, order VOIGT) of a material that is the same all round one axis.
function stiffness(flat, up, poisson, shear, axis) {
  const s = new Float64Array(36), others = [0, 1, 2].filter((k) => k !== axis);
  s[axis * 7] = 1 / up;
  for (const k of others) { s[k * 7] = 1 / flat; s[axis * 6 + k] = s[k * 6 + axis] = -poisson / Math.max(up, flat); }
  s[others[0] * 6 + others[1]] = s[others[1] * 6 + others[0]] = -poisson / flat;
  for (let v = 3; v < 6; v++) s[v * 7] = VOIGT[v].includes(axis) ? 1 / shear : 2 * (1 + poisson) / flat;
  return inverse(s, 6);
}

// What the part is made of, in the print frame: the solid, and the infill as a solid of its own.
function phases(settings) {
  const m = corrected(material(settings.material), settings.measured), axis = m.grain ? "XYZ".indexOf(settings.grain) : 2;
  const shear = m.shear_modulus ?? Math.min(m.modulus, m.modulus_z) / (2 * (1 + m.poisson));
  const solid = stiffness(m.modulus, m.modulus_z, m.poisson, shear, axis);
  if (settings.density >= 100) return { m, axis, solid, infill: solid };
  const p = PATTERNS[settings.pattern], r = shareHeld(settings), flat = p.flat(r), up = p.up(r);
  return { m, axis, solid, infill: stiffness(m.modulus * flat, m.modulus_z * up, m.poisson, shear * (p.up === straight ? up / 2 : flat), axis) };
}

const CORNERS = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]];

// Strain from the corner movements (6 x 24) and from the nine inner bending shapes (6 x 9) at a point of a brick.
function strains(at, h) {
  const b = new Float64Array(144), g = new Float64Array(54);
  const put = (m, width, col, d) => {
    m[col] += d[0]; m[width + col + 1] += d[1]; m[2 * width + col + 2] += d[2];
    m[3 * width + col] += d[1]; m[3 * width + col + 1] += d[0];
    m[4 * width + col + 1] += d[2]; m[4 * width + col + 2] += d[1];
    m[5 * width + col] += d[2]; m[5 * width + col + 2] += d[0];
  };
  CORNERS.forEach((c, n) => {
    const s = c.map((v) => 2 * v - 1), f = s.map((v, k) => 1 + v * at[k]);
    put(b, 24, 3 * n, [s[0] * f[1] * f[2] / (4 * h[0]), f[0] * s[1] * f[2] / (4 * h[1]), f[0] * f[1] * s[2] / (4 * h[2])]);
  });
  for (let k = 0; k < 3; k++) { const d = [0, 0, 0]; d[k] = -4 * at[k] / h[k]; put(g, 9, 3 * k, d); }
  return [b, g];
}

function times(a, b, n, m, w) { // (n x m) (m x w)
  const out = new Float64Array(n * w);
  for (let i = 0; i < n; i++) for (let k = 0; k < m; k++) { const v = a[i * m + k]; if (v !== 0) for (let j = 0; j < w; j++) out[i * w + j] += v * b[k * w + j]; }
  return out;
}
function flip(a, n, m) { const out = new Float64Array(n * m); for (let i = 0; i < n; i++) for (let j = 0; j < m; j++) out[j * n + i] = a[i * m + j]; return out; }

// A brick's stiffness, and the stress in the solid material at its eight corners. The inner shapes let one brick bend.
function brick(c, solid, h) {
  const q = 1 / Math.sqrt(3), weight = h[0] * h[1] * h[2] / 8, k = new Float64Array(576), mix = new Float64Array(24 * 9), inner = new Float64Array(81);
  const add = (into, more) => { for (let i = 0; i < into.length; i++) into[i] += weight * more[i]; };
  for (const x of [-q, q]) for (const y of [-q, q]) for (const z of [-q, q]) {
    const [b, g] = strains([x, y, z], h), bc = times(flip(b, 6, 24), c, 24, 6, 6), gc = times(flip(g, 6, 9), c, 9, 6, 6);
    add(k, times(bc, b, 24, 6, 24)); add(mix, times(bc, g, 24, 6, 9)); add(inner, times(gc, g, 9, 6, 9));
  }
  const bend = times(inverse(inner, 9), flip(mix, 24, 9), 9, 9, 24), less = times(mix, bend, 24, 9, 24);
  for (let i = 0; i < 576; i++) k[i] -= less[i];
  const stress = CORNERS.map((corner) => {
    const [b, g] = strains(corner.map((v) => 2 * v - 1), h), extra = times(g, bend, 6, 9, 24);
    for (let i = 0; i < 144; i++) b[i] -= extra[i];
    return times(solid, b, 6, 6, 24);
  });
  return { k, stress };
}

// The part as bricks: which ones there are, and how much solid and infill each holds.
function bricks(solid, settings, most) {
  const size = solid.size, fill = solid.volume / (size[0] * size[1] * size[2]);
  let h = Math.cbrt(solid.volume / most), n;
  for (;; h *= 1.06) { n = size.map((s) => Math.max(4, Math.round(s / h))); if (n[0] * n[1] * n[2] * Math.min(1, fill * 1.15) <= most) break; }
  const thin = Math.min(settings.wall ?? 1e9, h / 2), split = n.map((c, k) => clamp(Math.ceil(size[k] / c / thin), 1, 5));
  while (n[0] * split[0] * n[1] * split[1] * n[2] * split[2] > 1.2e7 && Math.max(...split) > 1) split[split.indexOf(Math.max(...split))]--;
  const grid = sample(solid, settings, n.map((c, k) => c * split[k])), count = n[0] * n[1] * n[2], all = new Float32Array(count), core = new Float32Array(count);
  const share = 1 / (255 * split[0] * split[1] * split[2]);
  for (let k = 0, at = 0; k < grid.nz; k++) for (let j = 0; j < grid.ny; j++) {
    const row = n[0] * (Math.floor(j / split[1]) + n[1] * Math.floor(k / split[2]));
    for (let i = 0; i < grid.nx; i++, at++) { const to = row + Math.floor(i / split[0]); all[to] += share * grid.all[at]; core[to] += share * grid.core[at]; }
  }
  return { n, h: size.map((s, k) => s / n[k]), all, core, grid };
}

// Cholesky factor of a dense matrix in place. A direction with no stiffness of its own is left out.
function factor(a, n) {
  let top = 0;
  for (let i = 0; i < n; i++) top = Math.max(top, a[i * n + i]);
  for (let j = 0; j < n; j++) {
    let d = a[j * n + j];
    for (let k = 0; k < j; k++) d -= a[j * n + k] ** 2;
    const good = d > 1e-9 * top, root = good ? Math.sqrt(d) : 0;
    a[j * n + j] = root;
    for (let i = j + 1; i < n; i++) {
      let v = good ? a[i * n + j] : 0;
      if (good) for (let k = 0, p = i * n, q = j * n; k < j; k++) v -= a[p + k] * a[q + k];
      a[i * n + j] = good ? v / root : 0;
    }
  }
}
function substitute(a, n, b) {
  for (let i = 0; i < n; i++) { let v = b[i]; for (let k = 0; k < i; k++) v -= a[i * n + k] * b[k]; b[i] = a[i * n + i] ? v / a[i * n + i] : 0; }
  for (let i = n - 1; i >= 0; i--) { const v = b[i] = a[i * n + i] ? b[i] / a[i * n + i] : 0; for (let k = 0; k < i; k++) b[k] -= a[i * n + k] * v; }
}

// The strength model of a part held at ``load.held`` (triangles) and pushed on ``load.pushed`` towards ``load.direction``.
function predict(mesh, settings, load, options = {}) {
  const solid = stand(mesh, settings.up), { n, h, all, core, grid } = bricks(solid, settings, options.bricks ?? 18000), [nx, ny, nz] = n;
  const { m, axis, solid: hard, infill } = phases(settings), least = .04;
  const long = Math.hypot(...load.direction);
  if (!(long > 0)) fail("Choose which way the force pushes");
  const towards = apply(solid.turn, load.direction.map((v) => v / long));

  // nodes: only the corners of bricks that hold something
  const nodeAt = (i, j, k) => i + (nx + 1) * (j + (ny + 1) * k), number = new Int32Array((nx + 1) * (ny + 1) * (nz + 1)).fill(-1);
  // a hard thing that pushes on a printed part is carried by its walls more than by the infill between them
  const softness = infill[21] / hard[21], deep = 1.5 * Math.max(settings.wall ?? 0, settings.skin ?? 0) + Math.max(...h);
  const stiff = (p, normal) => {
    const c = p.map((x, q) => Math.floor((x - normal[q] * deep) / h[q])), id = c[0] + nx * (c[1] + ny * c[2]);
    return c.every((x, q) => x >= 0 && x < n[q]) && all[id] >= least ? 1 - (1 - softness) * core[id] / all[id] : 1;
  };
  const spread = (triangles, near) => { // node -> area, for a patch of the surface
    const weights = new Map(), p = solid.points, step = Math.min(...h) / 2;
    for (const t of triangles) {
      const [a, b, c] = [0, 1, 2].map((q) => { const v = 3 * solid.faces[3 * t + q]; return [p[v], p[v + 1], p[v + 2]]; }), normal = normalOf(solid, t);
      const longest = Math.max(Math.hypot(...a.map((v, q) => v - b[q])), Math.hypot(...b.map((v, q) => v - c[q])), Math.hypot(...c.map((v, q) => v - a[q])));
      const parts = clamp(Math.ceil(longest / step), 1, 400), area = normal[3] / (parts * parts);
      for (let i = 0; i < parts; i++) for (let j = 0; j < 2 * (parts - i) - 1; j++) {
        const u = (i + (j % 2 ? 2 : 1) / 3) / parts, v = ((j >> 1) + (j % 2 ? 2 : 1) / 3) / parts;
        const at = a.map((x, q) => x + u * (b[q] - x) + v * (c[q] - x));
        if (near && Math.hypot(...at.map((x, q) => x - near.at[q])) > near.radius) continue;
        const inside = at.map((x, q) => x - normal[q] * .2 * h[q]), cell = inside.map((x, q) => clamp(Math.floor(x / h[q]), 0, n[q] - 1));
        const id = cell[0] + nx * (cell[1] + ny * cell[2]);
        if (all[id] >= least) {
          const share = area * stiff(at, normal);
          const f = at.map((x, q) => clamp(x / h[q] - cell[q], 0, 1));
          for (const o of CORNERS) {
            const w = o.reduce((s, side, q) => s * (side ? f[q] : 1 - f[q]), 1);
            if (w > 1e-9) { const k = nodeAt(cell[0] + o[0], cell[1] + o[1], cell[2] + o[2]); weights.set(k, (weights.get(k) ?? 0) + w * share); }
          }
        }
      }
    }
    return weights;
  };
  const held = spread(load.held), at = load.pushed.at ? apply(solid.turn, load.pushed.at).map((v, k) => v - apply(solid.turn, solid.back([0, 0, 0]))[k]) : null;
  const pushed = spread(load.pushed.triangles, load.pushed.radius ? { at, radius: load.pushed.radius } : null);
  if (load.pushed.triangles.length === load.held.length && load.held.every((t, i) => t === load.pushed.triangles[i])) fail("The held face and the loaded spot are the same. Choose another one");
  if (!held.size) fail("Choose the face that is held");
  if (!pushed.size) fail("The loaded spot is too small to work with. Make it larger");
  const typical = Math.max(...held.values()), fixed = new Set();
  for (const [k, w] of held) if (w > .15 * typical) fixed.add(k);
  // only what hangs together with the held face can carry load
  const present = new Uint8Array(all.length), todo = [], corners = (id) => { const i = id % nx, j = Math.floor(id / nx) % ny, k = Math.floor(id / (nx * ny)); return CORNERS.map((o) => nodeAt(i + o[0], j + o[1], k + o[2])); };
  // ``load.within`` [axis, x0, x1]: only what breaks between these counts
  const along = (k, q) => { const w = nx + 1, i = k % w, j = Math.floor(k / w) % (ny + 1), l = Math.floor(k / (w * (ny + 1))); return solid.back([i * h[0], j * h[1], l * h[2]])[q]; };
  for (let id = 0; id < all.length; id++) if (all[id] >= least && corners(id).some((k) => fixed.has(k))) { present[id] = 1; todo.push(id); }
  while (todo.length) {
    const id = todo.pop(), i = id % nx, j = Math.floor(id / nx) % ny, k = Math.floor(id / (nx * ny));
    for (const [o, ok] of [[-1, i > 0], [1, i < nx - 1], [-nx, j > 0], [nx, j < ny - 1], [-nx * ny, k > 0], [nx * ny, k < nz - 1]]) {
      if (ok && !present[id + o] && all[id + o] >= least) { present[id + o] = 1; todo.push(id + o); }
    }
  }
  const list = [];
  for (let id = 0; id < all.length; id++) if (present[id]) list.push(id);
  let count = 0;
  const cells = new Int32Array(8 * list.length), places = [];
  list.forEach((id, e) => corners(id).forEach((k, c) => { if (number[k] < 0) { number[k] = count++; places.push(k); } cells[8 * e + c] = number[k]; }));
  const where = (v) => { const k = places[v], w = (nx + 1) * (ny + 1); return [(k % (nx + 1)) * h[0], (Math.floor(k / (nx + 1)) % (ny + 1)) * h[1], Math.floor(k / w) * h[2]]; };

  const size = 3 * count, free = new Uint8Array(size).fill(1), force = new Float64Array(size), loaded = new Set();
  let area = 0;
  for (const [k, w] of pushed) if (number[k] >= 0 && !fixed.has(k)) area += w;
  if (!(area > 0)) fail("The loaded spot has to be somewhere else than the held face, on the same piece");
  for (const [k, w] of pushed) if (number[k] >= 0 && !fixed.has(k)) { loaded.add(number[k]); for (let q = 0; q < 3; q++) force[3 * number[k] + q] = w / area * towards[q]; }
  for (const k of fixed) if (number[k] >= 0) free.fill(0, 3 * number[k], 3 * number[k] + 3);

  // bricks of each mixture, worked out once
  const kinds = [], kind = new Uint8Array(list.length), scale = new Float64Array(list.length);
  list.forEach((id, e) => { scale[e] = all[id]; kind[e] = settings.density >= 100 ? 0 : Math.round(MIXES * clamp(core[id] / all[id], 0, 1)); });
  for (const q of new Set(kind)) kinds[q] = brick(hard.map((v, i) => v + q / MIXES * (infill[i] - v)), hard, h);

  const thin = h.indexOf(Math.min(...h)), stride = [1, nx + 1, (nx + 1) * (ny + 1)][thin], size1 = [nx, ny, nz][thin], next = new Int32Array(count).fill(-1);
  for (let v = 0; v < count; v++) if (Math.round(where(v)[thin] / h[thin]) < size1) next[v] = number[places[v] + stride];
  const u = solve({ cells, count, kinds, kind, scale, free, force, where, h, next, thin }, options);

  // stress of the solid material at the nodes, as the average of the bricks around each
  const stress = new Float64Array(6 * count), weight = new Float64Array(count), room = new Float64Array(count), inward = new Float64Array(3 * count), moved = new Float64Array(24);
  list.forEach((id, e) => {
    for (let c = 0; c < 8; c++) for (let q = 0; q < 3; q++) moved[3 * c + q] = u[3 * cells[8 * e + c] + q];
    const s = kinds[kind[e]].stress, w = scale[e];
    for (let c = 0; c < 8; c++) {
      const v = cells[8 * e + c], t = s[c];
      weight[v] += w; room[v] += w * kind[e] / MIXES;
      for (let q = 0; q < 3; q++) inward[3 * v + q] += w * (CORNERS[c][q] ? -1 : 1);
      for (let r = 0; r < 6; r++) { let sum = 0; for (let i = 0; i < 24; i++) sum += t[r * 24 + i] * moved[i]; stress[6 * v + r] += w * sum; }
    }
  });
  for (let v = 0; v < count; v++) for (let r = 0; r < 6; r++) stress[6 * v + r] /= weight[v];

  const stressAt = (p, out) => { // between the nodes, from those that exist; adds to ``out``
    const c = p.map((x, q) => clamp(Math.floor(x / h[q]), 0, n[q] - 1)), f = p.map((x, q) => clamp(x / h[q] - c[q], 0, 1));
    let sum = 0;
    const seen = CORNERS.map((o) => { const v = number[nodeAt(c[0] + o[0], c[1] + o[1], c[2] + o[2])], w = v < 0 ? 0 : o.reduce((t, side, q) => t * (side ? f[q] : 1 - f[q]), 1); sum += w; return [v, w]; });
    if (sum <= 0) return 0;
    for (const [v, w] of seen) if (w > 0) for (let r = 0; r < 6; r++) out[r] += w / sum * stress[6 * v + r];
    return 1;
  };
  const kept = settings.density >= 100 ? 1 : infill[0] / hard[0];
  const carries = (p) => { // how much of the solid material's load the spot can carry; 0 outside the part
    const i = Math.floor(p[0] / grid.ax), j = Math.floor(p[1] / grid.ay), k = Math.floor(p[2] / grid.az);
    if (i < 0 || j < 0 || k < 0 || i >= grid.nx || j >= grid.ny || k >= grid.nz) return 0;
    const c = i + grid.nx * (j + grid.ny * k);
    return grid.all[c] < 128 ? 0 : (grid.all[c] - (1 - kept) * grid.core[c]) / grid.all[c];
  };
  const step = Math.min(grid.ax, grid.ay, grid.az);
  // The mean stress across the part along a line through p, and how evenly the material lies along that line: 1 when it
  // is solid, 0 when it is all in two skins. Null when p is not in the part.
  const across = (p, d) => {
    const total = new Float64Array(6), one = new Float64Array(6), spots = [];
    let sum = 0, first = 0;
    for (const way of [1, -1]) for (let t = way > 0 ? 0 : step; ; t += step) {
      const q = p.map((x, i) => x + way * t * d[i]), w = carries(q);
      if (!w) break;
      one.fill(0);
      if (!stressAt(q, one)) break;
      for (let r = 0; r < 6; r++) total[r] += w * one[r];
      sum += w; first += w * way * t; spots.push([way * t, w]);
    }
    if (!sum) return null;
    let least = 0, square = 0, far = 0;
    for (const [t, w] of spots) { const y = Math.abs(t - first / sum); least += w * y; square += w * y * y; far = Math.max(far, y); }
    const even = spots.length < 3 ? 1 : clamp((((far + step / 2) * least) / square - 1) / .5, 0, 1);
    return { mean: total.map((x) => x / sum), even };
  };

  // Right at the held face and the loaded spot the model's stress says more about its bricks than about the part.
  const beside = new Uint8Array(count), touch = (v) => {
    const k = places[v], w = nx + 1, i = k % w, j = Math.floor(k / w) % (ny + 1), l = Math.floor(k / (w * (ny + 1)));
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (let c = -1; c <= 1; c++) {
      if (i + a < 0 || i + a > nx || j + b < 0 || j + b > ny || l + c < 0 || l + c > nz) continue;
      const o = number[nodeAt(i + a, j + b, l + c)];
      if (o >= 0) beside[o] = 1;
    }
  };
  loaded.forEach(touch);
  for (const k of fixed) if (number[k] >= 0) touch(number[k]);

  let worst = { use: 0 }, bends = 0;
  const order = [];
  for (let v = 0; v < count; v++) {
    if (beside[v] || load.within && !(along(places[v], load.within[0]) >= load.within[1] && along(places[v], load.within[0]) <= load.within[2])) continue;
    const here = stress.subarray(6 * v, 6 * v + 6), steep = Math.hypot(inward[3 * v], inward[3 * v + 1], inward[3 * v + 2]);
    const surface = steep > .15 * weight[v], inInfill = room[v] > .75 * weight[v];
    if (!surface && !inInfill) continue; // inside solid material the mean across the section covers it
    if (m.yields) bends = Math.max(bends, mises(here) / m.yields);
    order.push([used(m, axis, here, here)[0], v, surface]);
  }
  order.sort((a, b) => b[0] - a[0]);
  for (const [most, v, surface] of order) {
    if (most <= worst.use) break; // spreading the stress only lowers the use
    const here = stress.subarray(6 * v, 6 * v + 6), p = where(v), infillHere = !surface;
    let best = used(m, axis, here, here);
    if (surface) {
      const into = [0, 1, 2].map((q) => inward[3 * v + q]), size = Math.hypot(...into), d = into.map((x) => x / size), pull = strongest(here);
      const start = p.map((x, q) => x + .6 * step * Math.sign(Math.abs(d[q]) > .2 ? d[q] : 0)), lines = [];
      const cross = [d[1] * pull[2] - d[2] * pull[1], d[2] * pull[0] - d[0] * pull[2], d[0] * pull[1] - d[1] * pull[0]], along = d.reduce((t, x, q) => t + x * pull[q], 0);
      for (const line of [[1, 0, 0], [0, 1, 0], [0, 0, 1], cross, d.map((x, q) => x - along * pull[q])]) {
        const long = Math.hypot(...line);
        // stress evens out across the pull, never along it
        if (long > .2 && Math.abs(line.reduce((t, x, q) => t + x * pull[q], 0)) / long < .35) lines.push(line.map((x) => x / long));
      }
      for (const line of lines) {
        const run = across(start, line);
        if (run) { const found = used(m, axis, here, run.mean, run.even); if (found[0] < best[0]) best = found; }
      }
    }
    if (best[0] > worst.use) worst = { use: best[0], mode: best[1], at: p, infill: infillHere };
  }
  if (!(worst.use > 0)) fail("The force puts no stress on the part. Choose another spot or direction");
  let give = 0;
  for (let i = 0; i < size; i++) give += force[i] * u[i];
  const force_n = 1 / worst.use, spreadOf = m.grain ? SPREAD.grain : worst.mode === "layers" && m.process === "filament" ? SPREAD.layers : SPREAD[m.process];
  return { force: force_n, low: force_n * spreadOf[0], high: force_n * spreadOf[1], bends: m.yields ? Math.min(1 / bends, force_n) : null, at: solid.back(worst.at),
    mode: worst.mode, infill: worst.infill, give: give * force_n, bricks: list.length, rounds: u.rounds, brick: h };
}

// The direction of the largest pull or push in a stress.
function strongest(s) {
  const a = [[s[0], s[3], s[5]], [s[3], s[1], s[4]], [s[5], s[4], s[2]]], twice = a.map((r) => [0, 1, 2].map((j) => r[0] * a[0][j] + r[1] * a[1][j] + r[2] * a[2][j]));
  let v = [.62, .53, .58];
  for (let i = 0; i < 24; i++) { const w = twice.map((r) => r[0] * v[0] + r[1] * v[1] + r[2] * v[2]), long = Math.hypot(...w); if (!(long > 0)) break; v = w.map((x) => x / long); }
  return v;
}

function mises(s) {
  return Math.sqrt(Math.max(0, .5 * ((s[0] - s[1]) ** 2 + (s[1] - s[2]) ** 2 + (s[2] - s[0]) ** 2) + 3 * (s[3] ** 2 + s[4] ** 2 + s[5] ** 2)));
}

// How much of its strength the material uses: [share, how it breaks]. ``middle`` is the part of the stress that is the
// same all across, which counts against the tensile strength. The rest is bending. A solid bar takes more of that (the
// measured bending strength), because its outside can pass load on to its inside; two thin skins cannot (``even`` 0).
function used(m, axis, here, middle, even = 1) {
  const bent = (pull, bend) => pull + even * (bend - pull);
  const rest = here.map((v, i) => v - middle[i]), one = ways(m, axis, middle, m.strength, m.strength_z, false), two = ways(m, axis, rest, bent(m.strength, m.bending), bent(m.strength_z, m.bending_z), true);
  let best = [0, "material"];
  for (const way of Object.keys(one)) { const v = one[way] + two[way]; if (v > best[0]) best = [v, way]; }
  return best;
}

function ways(m, axis, s, flat, up, bending) {
  const a = axis, [b, c] = [0, 1, 2].filter((k) => k !== a), slip = VOIGT.reduce((t, pair, v) => v > 2 && pair.includes(a) ? t + s[v] ** 2 : t, 0);
  if (m.grain) {
    const v = VOIGT.findIndex((pair, i) => i > 2 && !pair.includes(a)), half = (s[b] + s[c]) / 2, round = Math.hypot((s[b] - s[c]) / 2, s[v]);
    return { grain: s[a] > 0 || bending ? Math.abs(s[a]) / up : -s[a] / m.crush_z, split: Math.hypot(Math.max(0, half + round) / flat, Math.sqrt(slip) / m.shear) };
  }
  if (m.process === "none") return { material: mises(s) / flat };
  return { material: mises(s) / flat, layers: Math.hypot(Math.max(0, s[a]) / up, Math.sqrt(slip) / m.shear) };
}

// Conjugate gradients, sped up in two ways: blocks of the part first move as stiff bodies (a small system solved
// exactly), and each line of nodes along the bricks' thinnest side is solved exactly, which flat bricks need.
function solve({ cells, count, kinds, kind, scale, free, force, where, h, next, thin }, options) {
  const size = 3 * count, bricksN = cells.length / 8, local = new Float64Array(24), dof = new Int32Array(24);
  const own = new Float64Array(9 * count), link = new Float64Array(9 * count); // each node's stiffness, and that to the next
  for (let e = 0; e < bricksN; e++) {
    const k = kinds[kind[e]].k;
    for (let c = 0; c < 8; c++) for (let d = 0; d < 8; d++) {
      const same = CORNERS[c].every((x, q) => q === thin || x === CORNERS[d][q]);
      if (!same || CORNERS[d][thin] < CORNERS[c][thin]) continue;
      const v = cells[8 * e + c], into = c === d ? own : link;
      for (let q = 0; q < 3; q++) for (let w = 0; w < 3; w++) if (free[3 * v + q] && free[3 * cells[8 * e + d] + w]) into[9 * v + 3 * q + w] += scale[e] * k[(3 * c + q) * 24 + 3 * d + w];
    }
  }
  for (let i = 0; i < size; i++) if (!free[i]) own[9 * Math.floor(i / 3) + 4 * (i % 3)] = 1;
  const lines = [], started = new Uint8Array(count).fill(1);
  for (let v = 0; v < count; v++) if (next[v] >= 0) started[next[v]] = 0;
  for (let v = 0; v < count; v++) if (started[v]) for (let o = v; o >= 0; o = next[o]) lines.push(o);
  for (const v of lines) { // factor: ``own`` becomes the inverse of what is left of each node after the ones before it
    const inv = inverse(own.subarray(9 * v, 9 * v + 9), 3), o = next[v];
    own.set(inv, 9 * v);
    if (o < 0) continue;
    const l = link.subarray(9 * v, 9 * v + 9), t = times(inv, l, 3, 3, 3), less = times(flip(l, 3, 3), t, 3, 3, 3);
    for (let i = 0; i < 9; i++) own[9 * o + i] -= less[i];
  }
  const alongLines = (r, z) => {
    z.set(r);
    for (const v of lines) {
      const o = next[v], a = 9 * v, b = 3 * v, x = z[b], y = z[b + 1], w = z[b + 2];
      const p = own[a] * x + own[a + 1] * y + own[a + 2] * w, q = own[a + 3] * x + own[a + 4] * y + own[a + 5] * w, s = own[a + 6] * x + own[a + 7] * y + own[a + 8] * w;
      z[b] = p; z[b + 1] = q; z[b + 2] = s;
      if (o >= 0) for (let i = 0; i < 3; i++) z[3 * o + i] -= link[a + i] * p + link[a + 3 + i] * q + link[a + 6 + i] * s;
    }
    for (let n = lines.length - 1; n >= 0; n--) {
      const v = lines[n], o = next[v], a = 9 * v, b = 3 * v;
      if (o < 0) continue;
      const x = z[3 * o], y = z[3 * o + 1], w = z[3 * o + 2];
      const p = link[a] * x + link[a + 1] * y + link[a + 2] * w, q = link[a + 3] * x + link[a + 4] * y + link[a + 5] * w, s = link[a + 6] * x + link[a + 7] * y + link[a + 8] * w;
      for (let i = 0; i < 3; i++) z[b + i] -= own[a + 3 * i] * p + own[a + 3 * i + 1] * q + own[a + 3 * i + 2] * s;
    }
  };
  const multiply = (x, y) => {
    y.fill(0);
    for (let e = 0; e < bricksN; e++) {
      const k = kinds[kind[e]].k, s = scale[e];
      for (let c = 0; c < 8; c++) { const v = 3 * cells[8 * e + c]; dof[3 * c] = v; dof[3 * c + 1] = v + 1; dof[3 * c + 2] = v + 2; local[3 * c] = s * x[v]; local[3 * c + 1] = s * x[v + 1]; local[3 * c + 2] = s * x[v + 2]; }
      for (let i = 0, a = 0; i < 24; i++) {
        let sum = 0;
        for (let j = 0; j < 24; j += 4, a += 4) sum += k[a] * local[j] + k[a + 1] * local[j + 1] + k[a + 2] * local[j + 2] + k[a + 3] * local[j + 3];
        y[dof[i]] += sum;
      }
    }
    for (let i = 0; i < size; i++) if (!free[i]) y[i] = 0;
  };

  // blocks: six ways to move each (three shifts, three turns)
  const spots = new Float64Array(size);
  for (let v = 0; v < count; v++) spots.set(where(v), 3 * v);
  const low = [1e300, 1e300, 1e300], high = [-1e300, -1e300, -1e300];
  for (let i = 0; i < size; i++) { const q = i % 3; low[q] = Math.min(low[q], spots[i]); high[q] = Math.max(high[q], spots[i]); }
  let edge = Math.cbrt(count * h[0] * h[1] * h[2] / 120), names, block = new Int32Array(count);
  for (;; edge *= 1.15) {
    names = new Map();
    const across = low.map((v, q) => Math.max(1, Math.ceil((high[q] - v) / edge)));
    for (let v = 0; v < count; v++) {
      let key = 0;
      for (let q = 0; q < 3; q++) key = key * 1000 + Math.min(across[q] - 1, Math.floor((spots[3 * v + q] - low[q]) / (high[q] - low[q] || 1) * across[q]));
      if (!names.has(key)) names.set(key, names.size);
      block[v] = names.get(key);
    }
    if (names.size <= 160) break;
  }
  const many = names.size, small = 6 * many, middles = new Float64Array(3 * many), counts = new Float64Array(many);
  for (let v = 0; v < count; v++) { counts[block[v]]++; for (let q = 0; q < 3; q++) middles[3 * block[v] + q] += spots[3 * v + q]; }
  for (let i = 0; i < middles.length; i++) middles[i] /= counts[Math.floor(i / 3)];
  const arm = new Float64Array(size);
  for (let i = 0; i < size; i++) arm[i] = (spots[i] - middles[3 * block[Math.floor(i / 3)] + i % 3]) / edge;
  const mode = (v, q, w) => w < 3 ? (q === w ? 1 : 0) : q === (w + 1) % 3 ? -arm[3 * v + (w + 2) % 3] : q === (w + 2) % 3 ? arm[3 * v + (w + 1) % 3] : 0;
  const shapes = new Float64Array(18 * count);
  for (let v = 0; v < count; v++) for (let q = 0; q < 3; q++) for (let w = 0; w < 6; w++) shapes[18 * v + 6 * q + w] = free[3 * v + q] ? mode(v, q, w) : 0;
  const coarse = new Float64Array(small * small), half = new Float64Array(24 * 6);
  for (let e = 0; e < bricksN; e++) {
    const k = kinds[kind[e]].k, s = scale[e];
    for (let d = 0; d < 8; d++) {
      const v = cells[8 * e + d], to = 6 * block[v];
      half.fill(0);
      for (let i = 0; i < 24; i++) for (let q = 0; q < 3; q++) { const a = s * k[i * 24 + 3 * d + q]; for (let w = 0; w < 6; w++) half[6 * i + w] += a * shapes[18 * v + 6 * q + w]; }
      for (let c = 0; c < 8; c++) {
        const o = cells[8 * e + c], from = 6 * block[o];
        for (let q = 0; q < 3; q++) for (let w = 0; w < 6; w++) { const a = shapes[18 * o + 6 * q + w]; if (a !== 0) for (let x = 0; x < 6; x++) coarse[(from + w) * small + to + x] += a * half[6 * (3 * c + q) + x]; }
      }
    }
  }
  factor(coarse, small);
  const rough = new Float64Array(small), settleDown = (r, z) => {
    rough.fill(0);
    for (let v = 0; v < count; v++) { const b = 6 * block[v]; for (let q = 0; q < 3; q++) { const a = r[3 * v + q]; if (a !== 0) for (let w = 0; w < 6; w++) rough[b + w] += a * shapes[18 * v + 6 * q + w]; } }
    substitute(coarse, small, rough);
    alongLines(r, z);
    for (let v = 0; v < count; v++) { const b = 6 * block[v]; for (let q = 0; q < 3; q++) { let a = z[3 * v + q]; for (let w = 0; w < 6; w++) a += shapes[18 * v + 6 * q + w] * rough[b + w]; z[3 * v + q] = free[3 * v + q] ? a : 0; } }
  };

  const x = new Float64Array(size), r = Float64Array.from(force, (v, i) => free[i] ? v : 0), z = new Float64Array(size), p = new Float64Array(size), y = new Float64Array(size);
  const dot = (a, b) => { let s = 0; for (let i = 0; i < size; i++) s += a[i] * b[i]; return s; };
  settleDown(r, z); p.set(z);
  let rho = dot(r, z), rounds = 0;
  const goal = 1e-5 * Math.sqrt(dot(r, r)), limit = options.rounds ?? 3000;
  while (rho > 0) {
    if (++rounds > limit) fail("The strength could not be worked out for this shape and load");
    multiply(p, y);
    const a = rho / dot(p, y);
    for (let i = 0; i < size; i++) { x[i] += a * p[i]; r[i] -= a * y[i]; }
    if (Math.sqrt(dot(r, r)) < goal) break;
    settleDown(r, z);
    const next = dot(r, z), b = next / rho;
    rho = next;
    for (let i = 0; i < size; i++) p[i] = z[i] + b * p[i];
  }
  x.rounds = rounds;
  return x;
}

// The surface at one end of the part along an axis (0 to 2): its flat end, or the tip when the end is round or pointed.
function endOf(mesh, axis, side) {
  const { points: p, faces: f } = mesh, edge = side < 0 ? mesh.low[axis] : mesh.high[axis], span = mesh.size[axis];
  const across = mesh.size.reduce((v, s, k) => k === axis ? v : v * s, 1);
  let found = [];
  for (const [reach, square] of [[.002, .9], [.02, .7], [.06, 0]]) {
    let area = 0;
    found = [];
    for (let t = 0; t < f.length / 3; t++) {
      if (![0, 1, 2].every((q) => Math.abs(p[3 * f[3 * t + q] + axis] - edge) <= reach * span)) continue;
      const n = normalOf(mesh, t);
      if (n[axis] * side >= square) { found.push(t); area += n[3] * Math.abs(n[axis]); }
    }
    if (area > .01 * across) return Uint32Array.from(found);
  }
  if (found.length) return Uint32Array.from(found);
  // a point or an edge at this end: what faces this way and reaches furthest
  const far = [];
  for (let t = 0; t < f.length / 3; t++) {
    const n = normalOf(mesh, t);
    if (n[axis] * side > 0) far.push([side * (p[3 * f[3 * t] + axis] + p[3 * f[3 * t + 1] + axis] + p[3 * f[3 * t + 2] + axis]), t, n[3] * n[axis] * side]);
  }
  far.sort((a, b) => b[0] - a[0]);
  let area = 0;
  for (const [, t, facing] of far) { found.push(t); area += facing; if (area > .01 * across) break; }
  return Uint32Array.from(found);
}

// ------------------------------------------------------------------ a test of the material
// Bars that a person can print or cut, and break with a bucket: laid on two supports and loaded in the middle, or pulled
// along. The long side is X, the bar is loaded towards -Z. ``up`` +X is a bar printed standing, so its layers are pulled apart.

const SPAN = 100; // between the supports, mm
const barSize = (id) => id === "xps" ? [120, 20, 10] : [120, 10, 4]; // a strip of foam as thin as that would break under an empty bucket
const TESTS = ["bend", "pull"];

function testBar(settings, test, { size = barSize(settings.material), span = SPAN, bricks } = {}) {
  if (!TESTS.includes(test)) fail(`The test has to be one of ${TESTS.join(", ")}`);
  const [long, wide, thick] = size, bend = test === "bend", past = 1.5 * thick, half = bend ? span / 2 : long / 2, p = [];
  // One half of the bar is enough: on two supports it bends as if held in the middle. The model holds it a little further on,
  // so that neither the hold nor an end wall is where the bar breaks.
  for (const z of [0, thick]) for (const y of [0, wide]) for (const x of [-past, half]) p.push(x, y, z);
  const mesh = makeMesh(p, BOX), end = (side) => endOf(mesh, 0, side), times = bend ? 2 : 1;
  const r = predict(mesh, settings, { held: end(-1), pushed: { triangles: end(1) }, direction: bend ? [0, 0, 1] : [1, 0, 0],
    within: bend ? [0, 0, half] : [0, .2 * half, .7 * half] }, { bricks });
  const share = bend ? (half - r.at[0]) / half : 1; // the bending is a little more in the middle than where it was read
  const force = times * share * r.force, stress = bend ? 3 * force * span / (2 * wide * thick * thick) : force / (wide * thick);
  return { ...r, force, low: times * share * r.low, high: times * share * r.high, bends: r.bends && times * share * r.bends, stress, size, span,
    at: [long / 2 + (bend ? r.at[0] : 0), r.at[1], r.at[2]] };
}
const BOX = [0, 2, 1, 1, 2, 3, 4, 5, 6, 5, 7, 6, 0, 1, 4, 1, 5, 4, 2, 6, 3, 3, 6, 7, 0, 4, 2, 2, 4, 6, 1, 3, 5, 3, 7, 5];

// A load to start from: held at one end of the part's longest side, pushed at the other, the way it bends most easily.
function startingLoad(mesh) {
  const long = mesh.size.indexOf(Math.max(...mesh.size)), others = [0, 1, 2].filter((k) => k !== long), thin = mesh.size[others[0]] < mesh.size[others[1]] ? others[0] : others[1];
  const area = (face) => face.reduce((t, o) => t + normalOf(mesh, o)[3], 0), low = endOf(mesh, long, -1), high = endOf(mesh, long, 1), side = area(low) >= area(high) ? -1 : 1;
  const direction = [0, 0, 0];
  direction[thin] = -1;
  return { axis: long, side, held: side < 0 ? low : high, pushed: { triangles: side < 0 ? high : low }, direction };
}

// ------------------------------------------------------------------ the 3MF file

const CRC = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? 0xEDB88320 ^ (n >>> 1) : n >>> 1; return n >>> 0; });
function crc(bytes) { let c = 0xFFFFFFFF; for (let i = 0; i < bytes.length; i++) c = CRC[(c ^ bytes[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; }

async function deflate(bytes) {
  if (typeof CompressionStream === "undefined") return null;
  return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer());
}

// A zip file of [name, text or bytes]. The date is fixed, so the same part gives the same file.
async function zip(files) {
  const out = [], index = [];
  let at = 0;
  for (const [name, data] of files) {
    const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data, title = new TextEncoder().encode(name), packed = await deflate(bytes);
    const small = packed && packed.length < bytes.length, body = small ? packed : bytes, sum = crc(bytes);
    const fields = (v, spot) => { v.setUint16(spot, 20, true); v.setUint16(spot + 2, 0x0800, true); v.setUint16(spot + 4, small ? 8 : 0, true); v.setUint16(spot + 6, 0, true); v.setUint16(spot + 8, 0x21, true);
      v.setUint32(spot + 10, sum, true); v.setUint32(spot + 14, body.length, true); v.setUint32(spot + 18, bytes.length, true); v.setUint16(spot + 22, title.length, true); };
    const head = new DataView(new ArrayBuffer(30)), entry = new DataView(new ArrayBuffer(46));
    head.setUint32(0, 0x04034b50, true); fields(head, 4);
    entry.setUint32(0, 0x02014b50, true); entry.setUint16(4, 20, true); fields(entry, 6); entry.setUint32(42, at, true);
    out.push(new Uint8Array(head.buffer), title, body); index.push(new Uint8Array(entry.buffer), title);
    at += 30 + title.length + body.length;
  }
  const end = new DataView(new ArrayBuffer(22)), long = index.reduce((s, b) => s + b.length, 0);
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true); end.setUint32(12, long, true); end.setUint32(16, at, true);
  const all = [...out, ...index, new Uint8Array(end.buffer)], whole = new Uint8Array(at + long + 22);
  let spot = 0;
  for (const b of all) { whole.set(b, spot); spot += b.length; }
  return whole;
}

const safe = (text) => String(text).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const short = (v) => String(+v.toFixed(5));

// The settings in Bambu Studio's names, as they stand on one part of a project.
function bambuSettings(s) {
  if (s.process !== "filament") return [];
  const full = s.density >= 100; // Bambu Studio takes 100% only with a pattern that can be solid
  return [["layer_height", short(s.layer)], ["wall_loops", s.walls], ["top_shell_layers", s.skins], ["bottom_shell_layers", s.skins], ["top_shell_thickness", 0], ["bottom_shell_thickness", 0],
    ["sparse_infill_density", `${short(s.density)}%`], ["sparse_infill_pattern", full ? "zig-zag" : PATTERNS[s.pattern].bambu]];
}

function describe(s) {
  const m = material(s.material);
  return s.process === "filament" ? `${m.name}, ${s.density}% ${PATTERNS[s.pattern].name.toLowerCase()} infill, ${s.walls} walls, ${s.skins} top and bottom layers, ${short(s.layer)} mm layers`
    : s.density >= 100 ? `${m.name}, solid` : `${m.name}, ${s.density}% ${PATTERNS[s.pattern].name.toLowerCase()} lattice inside a ${short(s.wall)} mm wall. This file holds the outer shape only`;
}

// The part as a 3MF, turned as it will be printed, with the print settings on it for Bambu Studio.
async function threeMf(mesh, settings, title) {
  if (settings.process === "none") fail(`${material(settings.material).name} is not printed, so there is no print file. Use the CAD file`);
  const solid = stand(mesh, settings.up), p = solid.points, f = solid.faces, corners = [], triangles = [];
  for (let i = 0; i < p.length; i += 3) corners.push(`<vertex x="${short(p[i])}" y="${short(p[i + 1])}" z="${short(p[i + 2])}"/>`);
  for (let i = 0; i < f.length; i += 3) triangles.push(`<triangle v1="${f[i]}" v2="${f[i + 1]}" v3="${f[i + 2]}"/>`);
  const name = safe(title), head = '<?xml version="1.0" encoding="UTF-8"?>\n', kept = bambuSettings(settings).map(([k, v]) => `  <metadata key="${k}" value="${v}"/>`);
  const centre = solid.size.map((v, k) => k < 2 ? short(128 - v / 2) : 0); // the middle of a 256 mm plate
  const model = `${head}<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <metadata name="Title">${name}</metadata>
 <metadata name="Application">Mirum</metadata>
 <metadata name="Description">${safe(describe(settings))}</metadata>
 <resources><object id="1" type="model" name="${name}"><mesh>
<vertices>${corners.join("\n")}</vertices>
<triangles>${triangles.join("\n")}</triangles>
 </mesh></object></resources>
 <build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 ${centre.join(" ")}"/></build>
</model>
`;
  const files = [["[Content_Types].xml", `${head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
 <Default Extension="config" ContentType="application/xml"/>
</Types>
`], ["_rels/.rels", `${head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
`], ["3D/3dmodel.model", model]];
  if (kept.length) files.push(["Metadata/model_settings.config", `${head}<config>
 <object id="1">
  <metadata key="name" value="${name}"/>
${kept.join("\n")}
  <part id="1" subtype="normal_part">
   <metadata key="name" value="${name}"/>
  </part>
 </object>
</config>
`]);
  return zip(files);
}

return { SliceError, PATTERNS, PROCESSES, MATERIALS, SPREAD, UPS, LINE, material, settle, wallThickness, makeMesh, measure, neighbours, normalOf, faceAt, stand,
  outlines, distances, sample, cellsFor, weigh, layerLines, endOf, startingLoad, predict, corrected, TESTS, barSize, testBar, SPAN, BOX, threeMf, zip };
})("MIRUM_MATERIALS");
