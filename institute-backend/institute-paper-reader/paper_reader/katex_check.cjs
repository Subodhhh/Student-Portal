// node kcheck.cjs KATEX_DIR tex.json -> JSON list of formulas KaTeX cannot render
const katex = require(process.argv[2]);
const list = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const bad = [];
for (const f of list) {
  try { katex.renderToString(f.tex, { displayMode: f.display, throwOnError: true, strict: "ignore", trust: false }); }
  catch (e) { bad.push({ q: f.q, err: String(e.message).slice(0, 120) }); }
}
console.log(JSON.stringify(bad));
