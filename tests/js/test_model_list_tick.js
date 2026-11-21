// Tick-to-show model list: a provider with ticks shows only those (plus the selected one); no ticks shows all.
const fs = require("fs"), vm = require("vm"), path = require("path");
const src = fs.readFileSync(path.join(__dirname, "../../dashboard/model-list.js"), "utf8");
const store = {};
const win = { t: (k) => k };
const ctx = { window: win, localStorage: { getItem: (k) => store[k] || null, setItem: (k, v) => { store[k] = v; } },
  fetch: () => Promise.resolve({ json: () => Promise.resolve({ models: ["a", "b", "c"] }) }), console };
vm.createContext(ctx); vm.runInContext(src, ctx);
const ML = win.JavisModelList;
let bad = 0;
const check = (n, c) => { console.log((c ? "ok   " : "FAIL ") + n); if (!c) bad++; };
const P = [{ id: "x", label: "X", configured: true }];
const hidden = (h, id) => new RegExp('class="mb-item [^"]*mb-hid[^"]*" data-prov="x" data-model="' + id + '"').test(h);
(async () => {
  let h = await ML.render({ providers: P, expanded: "x" });
  check("no ticks: nothing hidden", !hidden(h, "a") && !hidden(h, "b") && !hidden(h, "c"));
  check("a pick bar is offered", h.includes('data-mbpick="x"'));
  store["javis.modelPicks"] = JSON.stringify({ x: ["b"] });
  h = await ML.render({ providers: P, expanded: "x" });
  check("ticked b stays visible", !hidden(h, "b"));
  check("unticked a and c are hidden", hidden(h, "a") && hidden(h, "c"));
  h = await ML.render({ providers: P, expanded: "x", selected: { provider: "x", model: "a" } });
  check("the selected model is never hidden", !hidden(h, "a"));
  if (bad) { console.log("THAT BAI " + bad); process.exit(1); }
  console.log("tick list: all pass");
})();
