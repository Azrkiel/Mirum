// What the circuit page works out without touching the page: numbers, scales, curves, and the pictures of the drawing and the
// plots. A picture is a plain tree [tag, attributes, children or text], which the page turns into elements and the tests into text.
"use strict";
const circuitLogic = (() => {
  const PREFIX = [[1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"], [1e-15, "f"]];
  const UNIT = { ohm: "Ω" };

  // ---------------------------------------------------------------- numbers

  /** 0.0047 A is 4.7 mA. */
  function show(value, unit = "", digits = 4) {
    const name = UNIT[unit] ?? unit;
    if (!Number.isFinite(value)) return "no value";
    const size = Math.abs(value);
    if (size < 1e-15) return `0 ${name}`.trim();
    if (unit === "place" || unit === "dB" || unit === "°") return `${+value.toPrecision(digits)}${unit === "place" ? "" : ` ${unit}`}`;
    // Rounding can lift a number into the next prefix: 999.96 mV is 1 V.
    let k = PREFIX.findIndex(([f]) => size >= f * (1 - 1e-12));
    if (k < 0) k = PREFIX.length - 1;
    if (k > 0 && Math.abs(+(value / PREFIX[k][0]).toPrecision(digits)) >= 1000) k--;
    const [factor, letter] = PREFIX[k];
    return `${+(value / factor).toPrecision(digits)} ${letter}${name}`.trim();
  }

  const POWER = { t: 12, g: 9, meg: 6, k: 3, m: -3, u: -6, "µ": -6, "μ": -6, n: -9, p: -12, f: -15 };

  /** Reads 4.7k, 4k7, 10u, 1meg, 2.2 MΩ or 1e-6. A capital M is mega, a small one milli, as in KiCad. */
  function read(text) {
    const t = String(text).trim().replace(/\s+/g, "").replace(/(ohms?|Ω|Ω|[FHVAsW]|Hz)$/i, "");
    let m = /^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|[a-zµμ])?$/i.exec(t);
    if (m) return m[2] ? /e/i.test(m[1]) ? m[1] * `1e${power(m[2])}` : +`${m[1]}e${power(m[2])}` : +m[1];
    m = /^([+-]?\d+)(meg|[a-zµμ])(\d+)$/i.exec(t);
    return m ? +`${m[1]}.${m[3]}e${power(m[2])}` : NaN;
  }
  const power = (letter) => letter === "R" || letter === "r" ? 0 : letter === "M" ? 6 : POWER[letter.toLowerCase()];

  /** "1k, 2k2, 10k" or "1k to 10k in 4 steps". */
  function readMany(text, most = 8) {
    const range = /^\s*(\S+)\s+to\s+(\S+)\s+in\s+(\d+)(?:\s+steps?)?\s*$/i.exec(text);
    let all;
    if (range) {
      const [a, b, n] = [read(range[1]), read(range[2]), +range[3]];
      if (n < 1 || n >= most) throw new Error(`Take 1 to ${most - 1} steps`);
      all = Array.from({ length: n + 1 }, (_, i) => a > 0 && b > 0 ? a * (b / a) ** (i / n) : a + (b - a) * i / n);
      all[n] = b;
    } else all = text.split(/[,;]|\s+/).filter(Boolean).map(read);
    if (!all.length || all.some((v) => !Number.isFinite(v))) throw new Error("Write values like 1k, 2k2, 10k, or 1k to 10k in 4 steps");
    if (all.length > most) throw new Error(`Take up to ${most} values`);
    return all;
  }

  const E24 = [10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91];
  /** The values of a series in one decade, from 100 to 999. */
  function series(name) {
    const n = +name.slice(1);
    if (n <= 24) return E24.filter((_, i) => i % (24 / n) === 0).map((v) => v * 10);
    // IEC 60063 rounds the powers, but has 920 where they give 919.
    return Array.from({ length: n }, (_, i) => Math.round(100 * 10 ** (i / n))).map((v) => v === 919 ? 920 : v);
  }
  /** The value of the series next to `value`, by ratio. */
  function snap(value, name) {
    if (name === "any" || !(value > 0)) return value;
    const decade = 10 ** Math.floor(Math.log10(value) - 2 + 1e-9);
    const all = [...series(name), 1000];
    const best = all.reduce((a, b) => Math.abs(Math.log(b * decade / value)) < Math.abs(Math.log(a * decade / value)) ? b : a);
    return +(best * decade).toPrecision(3);
  }

  // ---------------------------------------------------------------- curves

  const place = (x, t) => { let a = 0, b = x.length; while (a < b) { const m = (a + b) >> 1; if (x[m] < t) a = m + 1; else b = m; } return a; };
  /** The value of a curve at `t`, on the straight line between two points. */
  function at(x, y, t) {
    if (!x.length) return NaN;
    if (x.length === 1 || t <= x[0]) return y[0];
    if (t >= x[x.length - 1]) return y[x.length - 1];
    const k = Math.max(place(x, t), 1), h = x[k] - x[k - 1];
    return h > 0 ? y[k - 1] + (y[k] - y[k - 1]) * (t - x[k - 1]) / h : y[k];
  }

  /** What a curve comes to between `from` and `to`. */
  function measure(x, y, from = x[0], to = x[x.length - 1]) {
    const inside = x.reduce((a, t, i) => (t > from && t < to && a.push(i), a), []);
    const xs = [from, ...inside.map((i) => x[i]), to], ys = [at(x, y, from), ...inside.map((i) => y[i]), at(x, y, to)];
    let area = 0, squares = 0, low = 0, high = 0;
    for (let i = 1; i < xs.length; i++) {
      const h = xs[i] - xs[i - 1], [a, b] = [ys[i - 1], ys[i]];
      area += h * (a + b) / 2;
      squares += h * (a * a + a * b + b * b) / 3;
      if (b < ys[low]) low = i;
      if (b > ys[high]) high = i;
    }
    const span = to - from;
    return { min: ys[low], minAt: xs[low], max: ys[high], maxAt: xs[high], swing: ys[high] - ys[low], mean: span > 0 ? area / span : ys[0], rms: span > 0 ? Math.sqrt(Math.max(squares / span, 0)) : Math.abs(ys[0]), area };
  }

  /** Few enough points for a screen `wide` columns wide: in every column the first, the lowest, the highest and the last. */
  function thin(x, y, from, to, wide, log = false) {
    const f = log ? Math.log : (v) => v, a = f(from), step = (f(to) - a) / wide, out = [];
    const first = Math.max(place(x, from) - 1, 0), last = Math.min(place(x, to) + 1, x.length);
    let column = null, box = [];
    const flush = () => { for (const i of [...new Set(box)].sort((p, q) => p - q)) if (Number.isFinite(y[i])) out.push([x[i], y[i]]); };
    for (let i = first; i < last; i++) {
      const c = Math.floor((f(x[i]) - a) / step);
      if (c !== column) { flush(); column = c; box = [i, i, i, i]; }
      if (y[i] < y[box[1]]) box[1] = i;
      if (y[i] > y[box[2]]) box[2] = i;
      box[3] = i;
    }
    flush();
    return out;
  }

  /** Round marks for an axis. */
  function ticks(low, high, wanted = 5) {
    if (!(high > low)) return [low];
    const raw = (high - low) / wanted, power = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 5, 10].map((m) => m * power).reduce((a, b) => Math.abs(Math.log(b / raw)) < Math.abs(Math.log(a / raw)) ? b : a);
    const out = [];
    for (let k = Math.ceil(low / step - 1e-9); k * step <= high + step * 1e-9; k++) out.push(+(k * step).toPrecision(12));
    return out;
  }
  function decades(low, high) {
    const out = [];
    for (let k = Math.ceil(Math.log10(low) - 1e-9); k <= Math.log10(high) + 1e-9; k++) out.push(+`1e${k}`);
    return out.length > 1 ? out : ticks(low, high);
  }
  /** The ends of a value axis, with a little air. A flat curve still gets a height. */
  function span(lists) {
    let low = Infinity, high = -Infinity;
    for (const l of lists) for (const v of l) if (Number.isFinite(v)) { if (v < low) low = v; if (v > high) high = v; }
    if (low > high) return [-1, 1];
    // What is left of rounding is no curve.
    const flat = high - low <= 1e-9 * Math.max(Math.abs(low), Math.abs(high)) || high - low < 1e-15;
    const air = flat ? Math.max(Math.abs(high) * 0.1, 1e-9) : (high - low) * 0.06;
    return [low - air, high + air];
  }

  // ---------------------------------------------------------------- the deck

  const ANALYSIS = /^\s*\.(op|dc|ac|tran|noise|pz|sp|tf|sens|disto)\b/i;
  /** These say themselves what they show. */
  const ALONE = /^\s*\.(noise|pz|sp|tf|sens)\b/i;
  const EXTRA = /^\s*\.(four|fft)\b/i; // these work on the run over time before them
  /** ".tran 1u 10m .four 1k V(out)" is one wish of two commands. */
  const commands = (wish) => wish.trim().split(/\s+(?=\.(?:four|fft)\b)/i);
  /** The analyses of a deck, each with what works on it. The first line of a deck is its title. */
  function analysesOf(deck) {
    const out = [];
    for (const l of deck.split(/\r?\n/).slice(1).map((t) => t.trim())) {
      if (ANALYSIS.test(l)) out.push(l);
      else if (EXTRA.test(l) && /^\.tran\b/i.test(out.at(-1) ?? "")) out[out.length - 1] += ` ${l}`;
    }
    return out;
  }
  /** The deck with other analyses. The first line is its title. */
  function withAnalyses(deck, wanted) {
    const lines = deck.split(/\r?\n/), out = [lines[0]];
    let dropped = false, end = -1;
    for (const l of lines.slice(1)) {
      if (dropped && /^\s*\+/.test(l)) continue;
      dropped = ANALYSIS.test(l) || EXTRA.test(l);
      if (dropped) continue;
      if (/^\s*\.end\s*$/i.test(l) && end < 0) end = out.length;
      out.push(l);
    }
    out.splice(end < 0 ? out.length : end, 0, ...wanted.flatMap(commands));
    return out.join("\n");
  }
  /** What to send to the engine for these analyses. */
  function request(base, analyses, more = {}) {
    const out = { protocol: "morpheus_circuit_v1", files: base.files, ...more };
    return base.schematic ? { ...out, schematic: base.schematic, analyses: analyses.flatMap(commands) } : { ...out, deck: withAnalyses(base.deck, analyses) };
  }

  /** The curves of a result for drawing: over frequency each signal becomes its size in dB and its angle. With `spectrum` it is
   * what the signals over time are made of. */
  function curves(result, spectrum = false) {
    if (!result.x) return { x: null, panels: [] };
    if (result.analysis === "noise") return noises(result);
    if (result.analysis === "sens") return slopes(result);
    if (result.analysis === "disto") return mixtures(result);
    const wave = ["ac", "sp"].includes(result.analysis);
    if (spectrum) {
      // The part that stands still has no place on an axis of decades.
      const { x: f, signals } = result.spectrum, size = (s) => s.values.map((v, i) => 20 * Math.log10(Math.max(Math.hypot(v, s.imaginary[i]), 1e-12))).slice(1);
      return { x: { name: f.name, unit: f.unit, values: f.values.slice(1), log: true }, panels: [{ unit: "dB", title: "Spectrum", curves: signals.map((s) => ({ name: s.name, y: size(s) })) }] };
    }
    const panels = new Map(), x = result.x;
    const put = (unit, title, s, y) => { if (!panels.has(title)) panels.set(title, { unit, title, curves: [] }); panels.get(title).curves.push({ name: s.name, y }); };
    for (const s of result.signals) {
      // Between its ports a circuit is told by S. The other tables are in the CSV.
      if (result.analysis === "sp" && !/^S_\d+_\d+$/.test(s.name)) continue;
      if (wave) {
        const im = s.imaginary?.length ? s.imaginary : s.values.map(() => 0);
        put("dB", "Size", s, s.values.map((v, i) => 20 * Math.log10(Math.max(Math.hypot(v, im[i]), 1e-300))));
        let before = 0;  // of the angles that mean the same, the one next to the point before
        put("°", "Angle", s, s.values.map((v, i) => { const a = Math.atan2(im[i], v) * 180 / Math.PI; return (before = i ? a + 360 * Math.round((before - a) / 360) : a); }));
      } else put(s.unit, TITLE[s.unit] ?? "Formulas", s, s.values);
    }
    return { x: { name: x.name, unit: x.unit, values: x.values, log: wave }, panels: [...panels.values()].map((p) => result.analysis === "sp" ? { ...p, named: true } : p) };
  }
  /** Noise reaches over many powers of ten. The parts that give the most stand beside the whole. */
  function noises(result) {
    const by = new Map(result.signals.map((s) => [s.name, s]));
    const some = result.totals.filter((t) => t.name.includes("(")).sort((a, b) => b.value - a.value).slice(0, 5).map((t) => t.name);
    const panel = (title, names) => ({ unit: "V/√Hz", title, log: true, named: true, curves: names.filter((n) => by.has(n)).map((n) => ({ name: n === "onoise" || n === "inoise" ? "all parts" : /\((.*)\)/.exec(n)[1], y: by.get(n).values })) });
    const panels = [panel("Noise at the output", ["onoise", ...some]), panel("The same noise, as if it came in at the source", ["inoise"])];
    for (const p of panels) p.unit = by.get("onoise").unit;
    return { x: { name: result.x.name, unit: result.x.unit, values: result.x.values, log: true }, panels };
  }

  /** How far one percent more of each value moves the output, the strongest first. Over frequency it is the most that it does. A value
   * of nothing has no percent, so for it the slope itself is told. */
  function weights(result) {
    const size = (s, i) => Math.hypot(s.slopes[i], s.imaginary?.[i] ?? 0);
    const rows = result.slopes.map((s) => {
      const slope = result.x ? Math.max(...s.slopes.map((_, i) => size(s, i))) : s.slopes[0];
      return { name: s.name, value: s.value, slope, percent: slope * s.value / 100 };
    });
    return rows.sort((a, b) => Math.abs(b.percent) - Math.abs(a.percent) || Math.abs(b.slope) - Math.abs(a.slope));
  }
  function slopes(result) {
    const strongest = weights(result).filter((w) => w.percent !== 0).slice(0, 6).map((w) => w.name), by = new Map(result.slopes.map((s) => [s.name, s]));
    const y = (s) => s.slopes.map((v, i) => Math.hypot(v, s.imaginary?.[i] ?? 0) * Math.abs(s.value) / 100);
    const panel = { unit: result.unit, title: `How far 1 % more of a value moves ${result.output}`, log: true, named: true, curves: strongest.map((name) => ({ name, y: y(by.get(name)) })) };
    return { x: { name: result.x.name, unit: result.x.unit, values: result.x.values, log: true }, panels: [panel] };
  }
  const MIXTURE = { "2f1": "Second harmonic", "3f1": "Third harmonic", "f1+f2": "Sum of the two, f1+f2", "f1-f2": "Difference of the two, f1-f2", "2f1-f2": "Third order, 2f1-f2" };
  /** What a circuit adds by itself, against the wave of the first frequency in the same signal. A signal to which it adds nothing is left
   * out beside others, because its place at the bottom would press them together. */
  function mixtures(result) {
    const first = new Map(result.products.find((p) => p.name === "f1").signals.map((s) => [s.name, s])), size = (s, i) => Math.hypot(s.values[i], s.imaginary?.[i] ?? 0);
    const curve = (s) => ({ name: s.name, y: s.values.map((_, i) => { const whole = size(first.get(s.name), i); return whole > 0 ? 20 * Math.log10(Math.max(size(s, i) / whole, 1e-15)) : NaN; }) });
    const heard = (all) => { const some = all.filter((c) => c.y.some((v) => v > -200)); return some.length ? some : all; };
    const panels = result.products.filter((p) => MIXTURE[p.name]).map((p) => ({ unit: "dB", title: MIXTURE[p.name], curves: heard(p.signals.map(curve)) }));
    return { x: { name: result.x.name, unit: result.x.unit, values: result.x.values, log: true }, panels };
  }

  const LEVELS = { 0: "low", 1: "high", U: "unknown" };
  /** What a digital net does: "1s" is driven high, "1r" is held high by a resistor, and "z" is driven by nothing. */
  const level = (state) => state.endsWith("z") ? "not driven" : LEVELS[state[0]] ?? "unknown";
  /** The level of a digital net at a time. */
  function levelAt(changes, t) {
    let now = changes[0]?.[1] ?? "Us";
    for (const [when, state] of changes) { if (when > t) break; now = state; }
    return level(now);
  }

  /** Poles and zeros as rows: where they are, their frequency, and what they mean. A pair is one row. */
  function roots(result) {
    const row = (what) => ([re, im]) => {
      const size = Math.hypot(re, im), pair = im !== 0;
      const place = pair ? `${show(re, "", 4)} ± ${show(Math.abs(im), "", 4)}j` : show(re, "", 4);
      const means = what === "Zero" ? "" : re >= 0 ? size ? "grows: not stable" : "keeps its value" : pair ? `swings, damping ${+(-re / size).toPrecision(3)}` : `fades in ${show(-1 / re, "s", 3)}`;
      return { what, place, frequency: show(size / (2 * Math.PI), "Hz"), means };
    };
    const once = (list) => list.filter(([, im]) => im >= 0).sort((a, b) => Math.hypot(...a) - Math.hypot(...b));
    return [...once(result.poles).map(row("Pole")), ...once(result.zeros).map(row("Zero"))];
  }
  /** The gain and the two resistances: ``[what, value, unit]``. Nothing flows through one that is null. */
  const transfer = (result, how) => [[`${result.output} for one more of ${result.input}`, how(result.gain, result.unit), result.unit], [`Resistance at ${result.input}`, how(result.input_ohms, "ohm"), "ohm"], [`Resistance at ${result.output}`, how(result.output_ohms, "ohm"), "ohm"]];
  const TITLE = { V: "Voltage", A: "Current", W: "Power" };

  function csv(result) {
    const cell = (t) => /[",\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t;
    const columns = [], head = [];
    if (result.x) { head.push(`${result.x.name} (${result.x.unit})`); columns.push(result.x.values); }
    const slopes = (result.slopes ?? []).map((s) => ({ ...s, unit: `${result.unit} for one more`, values: s.slopes }));
    const mixed = (result.products ?? []).flatMap((p) => p.signals.map((s) => ({ ...s, name: `${s.name} ${p.name}` })));
    for (const s of [...(result.signals ?? []), ...(result.x ? slopes : []), ...mixed]) {
      const unit = s.unit ? ` (${s.unit})` : "";
      if (s.imaginary?.length) { head.push(`${s.name} real${unit}`, `${s.name} imaginary${unit}`); columns.push(s.values, s.imaginary); }
      else { head.push(s.name + unit); columns.push(s.values); }
    }
    if (result.poles) {
      head.push("kind", "real (rad/s)", "imaginary (rad/s)");
      const all = [...result.poles.map((p) => ["pole", ...p]), ...result.zeros.map((p) => ["zero", ...p])];
      columns.push(...[0, 1, 2].map((k) => all.map((r) => r[k])));
    }
    if (slopes.length && !result.x) {
      head.push("value", "size", `slope of ${result.output} (${result.unit} for one more)`);
      columns.push(slopes.map((s) => cell(s.name)), slopes.map((s) => s.value), slopes.map((s) => s.values[0]));
    }
    if (result.analysis === "tf") {
      head.push("what", "value", "unit");
      const rows = transfer(result, (v) => v ?? "");
      columns.push(rows.map((r) => cell(r[0])), rows.map((r) => r[1]), rows.map((r) => r[2]));
    }
    const rows = [head.map(cell).join(",")];
    for (let i = 0; i < (columns[0]?.length ?? 0); i++) rows.push(columns.map((c) => c[i]).join(","));
    return rows.join("\r\n") + "\r\n";
  }

  // ---------------------------------------------------------------- the drawing

  const n = (v) => +v.toFixed(3);
  const ESCAPED = { slash: "/", backslash: "\\", lt: "<", gt: ">", colon: ":", dblquote: '"', quote: "'", brace: "{", tab: "\t", return: "\n", bar: "|" };
  /** A name as KiCad shows it: its files write some characters as {slash} and so on. */
  const shown = (name) => name.replace(/\{(\w+)\}/g, (all, word) => ESCAPED[word] ?? all);
  /** KiCad writes a line over a word as ~{word}. */
  function overlined(text) {
    const parts = [];
    let rest = text, m;
    while ((m = /~\{([^{}]*)\}/.exec(rest))) { if (m.index) parts.push(["tspan", {}, rest.slice(0, m.index)]); parts.push(["tspan", { "text-decoration": "overline" }, m[1]]); rest = rest.slice(m.index + m[0].length); }
    return parts.length ? [...parts, ...(rest ? [["tspan", {}, rest]] : [])] : text;
  }
  const RISE = { "1": -0.35, "0": 0.35, "-1": 1 };
  function words(t, kind) {
    const [x, y] = t.at, size = t.size * 1.25, up = t.upright ? { transform: `rotate(-90 ${n(x)} ${n(y)})` } : {};
    const lines = t.text.split("\n");
    return lines.map((l, i) => ["text", { x: n(x), y: n(y), dy: n(size * (RISE[t.rise] + (i - (t.rise === 1 ? lines.length - 1 : t.rise === 0 ? (lines.length - 1) / 2 : 0)) * 1.3)), "font-size": n(size), "text-anchor": ["start", "middle", "end"][t.anchor + 1], class: kind, ...up }, overlined(l)]);
  }
  const path = (points) => points.map(([x, y]) => `${n(x)},${n(y)}`).join(" ");

  /**
   * One sheet. `values` has what to write on it: { nets: Map(net number -> text), parts: Map(reference -> text) }.
   * What can be clicked has data-net or data-part.
   */
  function drawing(sheet, values = {}) {
    const out = [], wide = [];
    for (const b of sheet.buses) out.push(["polyline", { points: path(b), class: "bus" }]);
    const longest = new Map();
    for (const w of sheet.wires) {
      out.push(["polyline", { points: path(w.points), class: "wire", ...(w.net === undefined ? {} : { "data-net": w.net }) }]);
      if (w.net === undefined) continue;
      wide.push(["polyline", { points: path(w.points), class: "grab", "data-net": w.net }]);
      const [[a, b], [c, d]] = w.points, long = Math.hypot(c - a, d - b);
      if (!(longest.get(w.net)?.long >= long)) longest.set(w.net, { long, x: (a + c) / 2, y: (b + d) / 2, upright: Math.abs(d - b) > Math.abs(c - a) });
    }
    for (const [x, y] of sheet.dots) out.push(["circle", { cx: n(x), cy: n(y), r: 0.5, class: "dot" }]);
    for (const [x, y] of sheet.crosses) out.push(["path", { d: `M${n(x - 0.6)} ${n(y - 0.6)}l1.2 1.2m0 -1.2l-1.2 1.2`, class: "cross" }]);
    for (const p of sheet.parts) {
      const all = p.lines.flatMap((l) => l.points);
      const inside = [
        ...p.lines.map((l) => ["polyline", { points: path(l.points), class: `body ${l.fill}` }]),
        ...p.texts.flatMap((t) => words(t, "field")),
      ];
      if (p.simulated && all.length) {
        const [xs, ys] = [all.map((q) => q[0]), all.map((q) => q[1])], [x, y] = [Math.min(...xs), Math.min(...ys)];
        inside.push(["rect", { x: n(x - 0.5), y: n(y - 0.5), width: n(Math.max(...xs) - x + 1), height: n(Math.max(...ys) - y + 1), class: "grab" }]);
      }
      out.push(["g", { class: p.simulated || p.reference.startsWith("#") ? "part" : "part left-out", ...(p.simulated ? { "data-part": p.reference } : {}) }, inside]);
    }
    for (const b of sheet.boxes) out.push(["g", { class: "sheet", "data-sheet": b.sheet }, [["rect", { x: n(b.at[0]), y: n(b.at[1]), width: n(b.size[0]), height: n(b.size[1]) }], ...words({ text: b.name, at: b.at, anchor: -1, rise: 1, size: 1.27 }, "field"), ...b.pins.flatMap((t) => words(t, "field"))]]);
    for (const l of sheet.labels) out.push(...words({ ...l, rise: l.kind === "local" ? 1 : 0 }, "label"));
    for (const t of sheet.texts) out.push(...words(t, "note"));
    out.push(...wide);
    const tag = (text, x, y, kind, more) => { const w = text.length * 0.78 + 0.8; return ["g", { class: `tag ${kind}`, ...more }, [["rect", { x: n(x - w / 2), y: n(y - 0.95), width: n(w), height: 1.9, rx: 0.4 }], ["text", { x: n(x), y: n(y), dy: 0.45, "font-size": 1.25, "text-anchor": "middle" }, text]]]; };
    for (const [net, text] of values.nets ?? []) { const w = longest.get(net); if (w) out.push(w.upright ? tag(text, w.x + text.length * 0.39 + 1, w.y, "volts", { "data-net": net }) : tag(text, w.x, w.y + 1.5, "volts", { "data-net": net })); }
    for (const p of sheet.parts) {
      const text = values.parts?.get(p.reference);
      if (text === undefined || !p.pins.length) continue;
      const [x, y] = p.pins.reduce((a, q) => [a[0] + q.at[0] / p.pins.length, a[1] + q.at[1] / p.pins.length], [0, 0]);
      out.push(tag(text, x, y, "amps", { "data-part": p.reference }));
    }
    const [left, top, right, bottom] = sheet.bounds;
    return { tree: out, box: [left - 6, top - 6, right - left + 12, bottom - top + 12] };
  }

  // ---------------------------------------------------------------- the plots

  /** One panel. Curves are { name, y, color, dash, x? }. `view` is the part of the x axis that is shown. */
  function plot(panel, x, view, { width, height, last = true, cursors = [] }) {
    const edge = { left: 76, right: 32, top: 22, bottom: last ? 34 : 10 };
    const w = Math.max(width - edge.left - edge.right, 10), h = Math.max(height - edge.top - edge.bottom, 10);
    const f = x.log ? Math.log : (v) => v, a = f(view[0]), b = f(view[1]);
    const X = (v) => edge.left + (b > a ? (f(v) - a) / (b - a) : 0.5) * w;
    const thinned = panel.curves.map((c) => thin(c.x ?? x.values, c.y, view[0], view[1], Math.ceil(w), x.log));
    const inside = thinned.map((l) => l.filter(([t]) => t >= view[0] && t <= view[1]).map((p) => p[1]));
    const seen = inside.some((l) => l.length) ? inside : thinned.map((l) => l.map((p) => p[1]));
    const g = panel.log ? (v) => Math.log10(Math.max(v, 1e-300)) : (v) => v;
    const [low, high] = span(seen.map((l) => l.filter((v) => !panel.log || v > 0).map(g)));
    const Y = (v) => edge.top + (high - g(v)) / (high - low) * h;
    const out = [["text", { x: edge.left, y: 14, class: "axis-title" }, panel.unit ? `${panel.title} (${UNIT[panel.unit] ?? panel.unit})` : panel.title]];
    const marks = panel.log ? decades(10 ** low, 10 ** high) : ticks(low, high, Math.max(2, Math.floor(h / 32)));
    for (const v of marks) out.push(["line", { x1: edge.left, x2: edge.left + w, y1: n(Y(v)), y2: n(Y(v)), class: "grid" }], ["text", { x: edge.left - 8, y: n(Y(v)), dy: 4, "text-anchor": "end", class: "tick" }, show(v, panel.log ? "" : panel.unit)]);
    out.push(...across(x, view, X, edge, w, h, last));
    // Curves that stand in no list beside the plot are named above it.
    if (panel.named) {
      let at = edge.left + 7.3 * (out[0][2].length + 2);
      for (const c of panel.curves) {
        const end = at + 14 + 7.3 * (c.name.length + 2);
        if (end > width) break;
        out.push(["line", { x1: n(at), x2: n(at + 10), y1: 10, y2: 10, stroke: c.color, "stroke-width": 3 }], ["text", { x: n(at + 14), y: 14, class: "tick" }, c.name]);
        at = end;
      }
    }
    const lines = thinned.map((l, i) => ["polyline", { points: l.map(([t, v]) => `${X(t).toFixed(1)},${Y(v).toFixed(1)}`).join(" "), class: "curve", stroke: panel.curves[i].color, ...(panel.curves[i].dash ? { "stroke-dasharray": panel.curves[i].dash } : {}) }]);
    out.push(["g", { "clip-path": "inset(0)", class: "curves" }, [["svg", { x: edge.left, y: edge.top, width: w, height: h, viewBox: `${edge.left} ${edge.top} ${w} ${h}` }, lines]]]);
    for (const c of cursors) if (c.at >= view[0] && c.at <= view[1]) out.push(["line", { x1: n(X(c.at)), x2: n(X(c.at)), y1: edge.top, y2: edge.top + h, class: `cursor ${c.name}` }], ["text", { x: n(X(c.at)) + 4, y: edge.top + 12, class: "cursor-name" }, c.name.toUpperCase()]);
    const back = (px) => { const q = a + (b - a) * Math.min(Math.max((px - edge.left) / w, 0), 1); return x.log ? Math.exp(q) : q; };
    return { tree: out, back, X, Y, edge, w, h };
  }

  /** The marks of the axis that all panels share. */
  function across(x, view, X, edge, w, h, last) {
    const out = [];
    for (const v of x.log ? decades(...view) : ticks(...view, Math.max(2, Math.floor(w / 110)))) {
      if (v < view[0] || v > view[1]) continue;
      out.push(["line", { x1: n(X(v)), x2: n(X(v)), y1: edge.top, y2: edge.top + h, class: "grid" }]);
      if (last) out.push(["text", { x: n(X(v)), y: edge.top + h + 18, "text-anchor": "middle", class: "tick" }, show(v, x.unit)]);
    }
    return out;
  }

  const LANE = 26;
  /** Digital nets, one lane each: a line at the top is high, one at the bottom low, one in the middle is driven by nothing, and a
   * box is unknown. */
  function lanes(nets, x, view, { width, last = true, cursors = [] }) {
    const edge = { left: 76, right: 32, top: 22, bottom: last ? 34 : 10 };
    const w = Math.max(width - edge.left - edge.right, 10), h = Math.max(nets.length * LANE, 1), [a, b] = view;
    const X = (v) => edge.left + (b > a ? (v - a) / (b - a) : 0.5) * w;
    const out = [["text", { x: edge.left, y: 14, class: "axis-title" }, "Digital nets"], ...across({ ...x, log: false }, view, X, edge, w, h, last)];
    const rise = { high: 0.2, low: 0.8, "not driven": 0.5 };
    nets.forEach(({ name, changes, color }, i) => {
      const top = edge.top + i * LANE, y = (state) => n(top + LANE * (rise[level(state)] ?? 0.5));
      const short = name.length > 9 ? `${name.slice(0, 8)}…` : name;
      out.push(["text", { x: edge.left - 8, y: n(top + LANE / 2), dy: 4, "text-anchor": "end", class: "tick" }, [["title", {}, name], ["tspan", {}, short]]]);
      // Changes nearer than a point of the screen become one block.
      let d = "", from = Math.max(X(a), X(Math.max(changes[0]?.[0] ?? a, a))), now = changes[0]?.[1] ?? "Us", started = false;
      const until = (to) => {
        if (to <= from) return;
        if (level(now) === "unknown") { out.push(["rect", { x: n(from), y: n(top + LANE * 0.2), width: n(to - from), height: n(LANE * 0.6), class: "unknown" }]); started = false; }
        else { d += `${started ? "L" : "M"}${from.toFixed(1)} ${y(now)}L${to.toFixed(1)} ${y(now)}`; started = true; }
        from = to;
      };
      let dense = 0;
      const last = X(b);
      for (const [when, state] of changes) {
        if (when <= a) { now = state; continue; }
        if (when > b) break;
        const at = X(when);
        if (at - from < 1) { if (!dense) dense = from; now = state; from = at; continue; }
        if (dense) { out.push(["rect", { x: n(dense), y: n(top + LANE * 0.2), width: n(Math.max(from - dense, 1)), height: n(LANE * 0.6), class: "busy", fill: color }]); dense = 0; started = false; }
        until(at);
        now = state;
      }
      if (dense) { out.push(["rect", { x: n(dense), y: n(top + LANE * 0.2), width: n(Math.max(from - dense, 1)), height: n(LANE * 0.6), class: "busy", fill: color }]); started = false; }
      until(last);
      if (d) out.push(["path", { d, class: "curve", stroke: color }]);
    });
    for (const c of cursors) if (c.at >= a && c.at <= b) out.push(["line", { x1: n(X(c.at)), x2: n(X(c.at)), y1: edge.top, y2: edge.top + h, class: `cursor ${c.name}` }]);
    const back = (px) => a + (b - a) * Math.min(Math.max((px - edge.left) / w, 0), 1);
    return { tree: out, back, X, edge, w, h, height: h + edge.top + edge.bottom };
  }

  /** The tree as text, for the picture that is saved and for the tests. */
  function markup(tree) {
    const safe = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
    return tree.map(([tag, attributes, inner]) => `<${tag}${Object.entries(attributes).map(([k, v]) => ` ${k}="${safe(v)}"`).join("")}>${Array.isArray(inner) ? markup(inner) : safe(inner ?? "")}</${tag}>`).join("");
  }

  return { show, read, readMany, series, snap, at, measure, thin, ticks, decades, span, commands, analysesOf, withAnalyses, request, curves, csv, shown, drawing, plot, lanes, level, levelAt, roots, weights, transfer, ALONE, markup, overlined };
})();
if (typeof module !== "undefined") module.exports = circuitLogic;
