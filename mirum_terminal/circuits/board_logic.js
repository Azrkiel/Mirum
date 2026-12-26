// What the board page works out without touching the page: the picture of the board, as a plain tree of [tag, attributes, children or
// text], and what stands beside it. Lengths are millimetres from the lower left corner of the board, with y upwards.
"use strict";
const boardLogic = (() => {
  const mm = (v) => String(+v.toFixed(4));

  /** The side of the board that is seen: from the bottom, left and right change places. */
  const seenFrom = (look, back) => { const [w, h] = look.size; return ([x, y]) => [back ? w - x : x, h - y]; };

  /** A closed way of lines, bows and circles as an SVG path. */
  function outline(way, to) {
    const at = (p) => to(p).map(mm).join(" ");
    let d = "";
    for (const [i, piece] of way.pieces.entries()) {
      if (piece.circle) {
        const { at: [x, y], radius: r } = piece.circle;
        return `M${at([x - r, y])}A${mm(r)} ${mm(r)} 0 1 0 ${at([x + r, y])}A${mm(r)} ${mm(r)} 0 1 0 ${at([x - r, y])}Z`;
      }
      const ends = piece.line ?? piece.arc;
      if (i === 0) d = `M${at(ends[0])}`;
      if (piece.line) { d += `L${at(ends[1])}`; continue; }
      const [a, m, b] = piece.arc.map(to), r = radius(a, m, b);
      const turns = (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0]);
      // The middle point lies on the longer way round when the angle there is below a right one.
      const large = (a[0] - m[0]) * (b[0] - m[0]) + (a[1] - m[1]) * (b[1] - m[1]) > 0;
      d += Number.isFinite(r) ? `A${mm(r)} ${mm(r)} 0 ${+large} ${+(turns > 0)} ${b.map(mm).join(" ")}` : `L${b.map(mm).join(" ")}`;
    }
    return `${d}Z`;
  }
  function radius(a, m, b) {
    const far = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]);
    const area = Math.abs((m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0])) / 2;
    return area < 1e-12 ? Infinity : far(a, m) * far(m, b) * far(b, a) / (4 * area);
  }

  /** The copper of one layer: one path for each net, kind and width, so that a large board stays a small tree. */
  function copper(sheet, to) {
    const groups = new Map();
    for (const p of sheet.pieces) {
      const key = `${p.net} ${p.of} ${p.radius} ${p.corners.length > 2}`;
      if (!groups.has(key)) groups.set(key, { net: p.net, of: p.of, radius: p.radius, filled: p.corners.length > 2, d: [] });
      const [first, ...rest] = p.corners.map((c) => to(c).map(mm).join(" "));
      groups.get(key).d.push(`M${first}${rest.length ? `L${rest.join("L")}` : "h0"}${rest.length > 1 ? "Z" : ""}`);
    }
    const rank = { fill: 0, drawing: 1, track: 2, via: 3, pad: 4 };
    return [...groups.values()].sort((a, b) => rank[a.of] - rank[b.of]).map((g) => ["path", {
      class: `copper ${g.of}${g.filled ? " filled" : ""}`, d: g.d.join(""), "stroke-width": mm(2 * g.radius), "data-net": g.net }]);
  }

  /** The whole picture. `shown` says which layers, and whether the names and the bodies of parts are there. */
  function picture(look, { back = false, layers = look.copper.map(() => true), names = true, bodies = true } = {}) {
    const to = seenFrom(look, back), all = look.outline.map((w) => outline(w, to)).join("");
    const order = look.copper.map((_, i) => i).filter((i) => layers[i]);
    if (!back) order.reverse(); // the nearest layer is drawn last
    const last = look.copper.length - 1, side = (i) => i === 0 ? "top" : i === last ? "bottom" : `inner inner${i}`;
    const tree = [["path", { class: "plate", d: all }]];
    for (const i of order) tree.push(["g", { class: `layer ${side(i)}` }, copper(look.copper[i], to)]);
    const holes = look.holes.map((h) => { const [a, b] = [to(h.at), to(h.to ?? h.at)]; return ["path", { class: `hole${h.via ? " via" : ""}`, d: `M${a.map(mm).join(" ")}${h.to ? `L${b.map(mm).join(" ")}` : "h0"}`, "stroke-width": mm(h.width) }]; });
    tree.push(["g", { class: "holes" }, holes]);
    if (bodies || names) {
      const here = look.parts.filter((p) => p.back === back);
      tree.push(["g", { class: "parts" }, here.map((p) => part(p, to, bodies, names))]);
    }
    return { tree, box: [-2, -2, look.size[0] + 4, look.size[1] + 4] };
  }

  function part(p, to, bodies, names) {
    const c = p.corners.map(to), inner = [];
    const [x, y] = [0, 1].map((k) => (c[0][k] + c[2][k]) / 2), wide = [0, 1].map((k) => Math.max(...c.map((q) => q[k])) - Math.min(...c.map((q) => q[k])));
    if (bodies) {
      inner.push(p.round ? ["circle", { class: "body", cx: mm(x), cy: mm(y), r: mm(wide[0] / 2) }] : ["polygon", { class: "body", points: c.map((q) => q.map(mm).join(",")).join(" ") }]);
    }
    if (names) {
      const upright = wide[1] > 1.4 * wide[0], room = upright ? wide[1] : wide[0], size = Math.max(0.7, Math.min(1.6, room / (0.62 * p.name.length), Math.min(...wide) * 0.8));
      inner.push(["text", { x: mm(x), y: mm(y), "font-size": mm(size), ...(upright ? { transform: `rotate(-90 ${mm(x)} ${mm(y)})` } : {}) }, p.name]);
    }
    return ["g", { "data-part": p.name }, inner];
  }

  // One hue from dark to light, for a dark page: the more, the lighter.
  const STEPS = ["#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#257de0", "#338ced", "#519ced", "#6aabf1", "#84b9f3", "#9dc8f7", "#b6d5f8", "#cce3fd"];
  const MAPS = { below: { title: "Voltage lost", unit: "V" }, amps_per_mm: { title: "Current per mm of width", unit: "A" } };

  /** The top of the scale. A few squares at a corner carry far more current than the rest and would leave it dark, so 1 in 200 may
   * be above it. */
  function scale(fills, what) {
    const all = fills.flatMap((f) => f.map[what].filter((v) => v !== null)).sort((a, b) => a - b);
    return all.length ? (what === "below" ? all.at(-1) : all[Math.floor((all.length - 1) * 0.995)]) || 1 : 1;
  }

  /** The filled copper of the nearest layer that is shown, as squares in the color of their value. Squares of one color that touch in
   * a row are one piece. */
  function heat(look, fills, what, { back = false, layers } = {}) {
    const able = fills.filter((f) => f.map && (!layers || layers[f.layer])).map((f) => f.layer), nearest = back ? Math.max(...able) : Math.min(...able);
    const here = fills.filter((f) => f.map && f.layer === nearest);
    const to = seenFrom(look, back), top = scale(here, what), ways = STEPS.map(() => ""), tree = [];
    for (const { map, layer } of here) {
      const { from: [x0, y0], step, columns } = map, values = map[what];
      ways.fill("");
      const color = (v) => v === null || v === undefined ? -1 : Math.min(Math.floor(v / top * STEPS.length), STEPS.length - 1);
      for (let k = 0; k < values.length; k += columns) {
        const y = y0 - (k / columns + 0.5) * step;
        for (let i = 0; i < columns;) {
          const c = color(values[k + i]);
          let j = i + 1;
          while (j < columns && color(values[k + j]) === c) j++;
          if (c >= 0) ways[c] += `M${to([x0 + i * step, y]).map(mm).join(" ")}L${to([x0 + j * step, y]).map(mm).join(" ")}`;
          i = j;
        }
      }
      // A little wider than the rows are apart, or fine lines show between them.
      tree.push(["g", { class: "heat", "data-layer": layer }, ways.map((d, c) => ["path", { d, stroke: STEPS[c], "stroke-width": mm(step * 1.04) }]).filter(([, a]) => a.d)]);
    }
    return { tree, top, steps: STEPS, layer: here.length ? nearest : null, ...MAPS[what] };
  }

  /** What stands in the table of filled areas, the largest loss first. */
  function fillRows(fills, names, show) {
    return [...fills].sort((a, b) => b.lost - a.lost).map((f) => ({ net: f.net, layer: names(f.layer), lost: show(f.lost, "V", 3), most: `${show(f.amps_per_mm, "A", 3)}/mm`, warmer: f.warmer < 0.05 ? "0 K" : `${+f.warmer.toPrecision(2)} K`, at: f.at }));
  }

  const ANSWERS = { works: "Works", needs_an_expert: "Needs an expert", cannot_be_told: "Cannot be told", fails: "Fails" };
  /** What stands in the table of nets, the ones with trouble first. */
  function rows(nets, show) {
    const rank = { fails: 0, needs_an_expert: 1, cannot_be_told: 2, works: 3 };
    const range = (v) => !v ? "" : Math.abs(v[1] - v[0]) < 1e-9 + 1e-6 * Math.abs(v[1]) ? show(v[1], "V", 3) : `${show(v[0], "V", 3)} to ${show(v[1], "V", 3)}`;
    return [...nets].sort((a, b) => rank[a.answer] - rank[b.answer] || (a.name < b.name ? -1 : 1)).map((n) => ({
      name: n.name, answer: ANSWERS[n.answer], bad: n.answer === "fails", volts: range(n.volts), amps: n.amps === undefined ? "" : show(n.amps, "A", 3),
      warmer: n.warmer === undefined ? "" : n.warmer < 0.05 ? "0 K" : `${+n.warmer.toPrecision(2)} K`, why: (n.why ?? []).join(" ") }));
  }

  /** One sentence for the top of the page, and whether it is good news. */
  function verdict(data) {
    const count = (v) => data.checks.filter((c) => c.verdict === v).length, failed = count("failed"), open = count("undecided"), n = data.checks.length;
    const some = (k, one, many) => k === 1 ? one : many;
    if (data.automatic && !data.automatic.finished && data.automatic.open) return { good: false, text: `${data.automatic.open} ${some(data.automatic.open, "connection", "connections")} found no way on this board.` };
    if (n) {
      if (failed) return { good: false, text: `${failed} of ${n} checks ${some(failed, "does", "do")} not hold.` };
      if (open) return { good: false, text: `${open} of ${n} checks could not be decided.` };
      return { good: true, text: n === 1 ? "The check holds." : `All ${n} checks hold.` };
    }
    if (data.faults.length) return { good: false, text: `${data.faults.length} ${some(data.faults.length, "fault", "faults")} on this board.` };
    if (data.tested && data.answer !== "works") return { good: false, text: data.says };
    return { good: true, text: data.tested ? "No fault, and every net stands its voltage and current." : "The rule check found no fault." };
  }

  return { picture, outline, rows, verdict, heat, fillRows };
})();
if (typeof module !== "undefined") module.exports = boardLogic;
