// Runs the Pitching Grid page's own conditioning rules (copied out of its
// <script> at run time, not retyped) on the schedules in argv[3] (JSON
// {pitcher: {iso: text}}) and prints {pitcher: {iso: [code, rx]}}.
const fs = require("fs");
// Line endings depend on how git checked the file out.
const html = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const grab = (re) => { const m = html.match(re); if (!m) throw new Error("not found: " + re); return m[0]; };
function block(name) {
  const i = html.indexOf("function " + name + "(");
  if (i < 0) throw new Error("no function " + name);
  let depth = 0;
  for (let j = html.indexOf("{", i); j < html.length; j++) {
    if (html[j] === "{") depth++;
    else if (html[j] === "}" && --depth === 0) return html.slice(i, j + 1);
  }
  throw new Error("unbalanced " + name);
}
const src = [
  grab(/const KW=.*?;\n/s), grab(/const START=.*?;\n/), grab(/const PH=.*?;\n/), grab(/const LIFT=.*?;\n/),
  grab(/const key=.*?;\n/), grab(/const addD=.*?;\n/), grab(/const phase=.*?;\n/), grab(/const level=.*?;\n/),
  grab(/const pitches=.*?;\n/), grab(/const liftOf=.*?;\n/),
  "let throws={},codes={};", block("compute"), block("rx"),
  "module.exports={run:(all)=>{throws=all;const out={};for(const p in all){compute(p);out[p]={};" +
  "for(const k in codes[p]){if(!codes[p][k])continue;const [Y,M,D]=k.split('-').map(Number);" +
  "const d=new Date(Y,M-1,D);out[p][k]=[codes[p][k],rx(codes[p][k],d),liftOf(d)]}}return out}};",
].join("\n");
const m = { exports: {} };
new Function("module", src)(m);
process.stdout.write(JSON.stringify(m.exports.run(JSON.parse(fs.readFileSync(process.argv[3], "utf8")))));
