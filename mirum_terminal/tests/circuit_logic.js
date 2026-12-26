// Calls the circuit page's own arithmetic for the tests: a list of [name, arguments] comes in, a list of answers goes out.
const logic = require(process.argv[2]);
const wrap = (v) => v === undefined ? null : typeof v === "number" && !Number.isFinite(v) ? String(v) : v;
const text = require("fs").readFileSync(0, "utf8");
process.stdout.write(JSON.stringify(JSON.parse(text).map(([name, given]) => { try { return wrap(logic[name](...given)); } catch (e) { return { error: e.message }; } })));
