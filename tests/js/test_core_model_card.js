/* Javis Core's model on the chat model chip (0.461.0). Since 2026-11-05 its card is the ordinary agent editor, whose
 * Model field is the same Javis Core pin; the separate card script (core-model.js) is gone.
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const ROOT = path.resolve(__dirname, "..", "..");
let fails = 0;
function check(name, cond, extra) { console.log((cond ? "ok   " : "FAIL ") + name + (cond ? "" : "  [" + extra + "]")); if (!cond) fails++; }

const mp = fs.readFileSync(path.join(ROOT, "dashboard", "model-picker.js"), "utf8");
check("the chat model bar tells the page when Javis Core's pin changes", mp.includes('"javis:core-model"') && mp.includes("coreChanged()"), "");

// Owner 04/11/2026: "the Core pin does not hold, changing the main chat's model changes Core too". One cause: after a
// message in an UNPINNED Core chat, noteStamped() drew the main model as this chat's pin (pin icon on the chip), as for
// a normal chat. The server never stamps a Core chat (it runs on Core's pin or the main model), so the chip lied.
(async () => {
  function el() {
    const cls = new Set();
    return { textContent: "", title: "", hidden: false, innerHTML: "", dataset: {}, style: {},
      classList: { toggle: (c, on) => { if (on) cls.add(c); else cls.delete(c); }, contains: (c) => cls.has(c) },
      setAttribute() {}, querySelector: () => null, insertBefore() {}, has: (c) => cls.has(c) };
  }
  const els = { mbModelTxt: el(), mbOpen: el() };
  let meta = {};
  let releasePin;
  let releaseMeta;
  let holdMeta = false;
  const events = {};
  const resp = (d) => Promise.resolve({ ok: true, json: () => Promise.resolve(d) });
  const sb = {
    console, Promise, setTimeout, FormData, CustomEvent: function (n, o) { this.type = n; this.detail = (o || {}).detail; },
    document: { addEventListener() {}, getElementById: (id) => els[id] || null, activeElement: null,
                createElement: () => el() },
    fetch: (u, options) => {
      if (options && options.method === "POST") {
        return new Promise(resolve => { releasePin = () => {
          meta = { ...meta, pinned_provider: options.body.get("provider"), pinned_model: options.body.get("model") };
          resolve({ ok: true });
        }; });
      }
      if (u === "/settings") return resp({ model: {
        providers: [{ id: "anthropic-cli", label: "Claude Code", configured: true }],
        main: { provider: "anthropic-cli", model: "opus" }, routing: { defaults: {} },
      } });
      if (holdMeta && u.endsWith("/meta")) {
        holdMeta = false;
        const oldMeta = meta;
        return new Promise(resolve => { releaseMeta = () => resolve(resp(oldMeta)); });
      }
      return resp(meta);
    },
  };
  sb.window = sb;
  sb.t = (k) => k;
  sb.addEventListener = (name, fn) => { events[name] = fn; };
  sb.dispatchEvent = () => {};
  sb.matchMedia = () => ({ matches: false });
  let sid = "CORE1";
  sb.JavisSessions = { current: () => sid, brain: () => "brain" };
  vm.createContext(sb);
  vm.runInContext(fs.readFileSync(path.join(ROOT, "dashboard", "model-picker.js"), "utf8"), sb);
  meta = { id: "CORE1", channel: "agent:javis-core", agent_slug: "javis-core", agent_reasoning: "medium" };
  await sb.initModelBar();
  sb.JavisModelBar.noteStamped("CORE1");
  check("an unpinned Javis Core chat is not drawn as pinned after a message", !els.mbOpen.has("is-pinned"), "is-pinned set");
  sid = "MAIN1";
  meta = { id: "MAIN1", channel: "web" };
  await sb.initModelBar();
  sb.JavisModelBar.noteStamped("MAIN1");
  check("a normal chat still shows the model it was stamped with", els.mbOpen.has("is-pinned"), "no pin on a normal chat");
  const changed = (reason) => events["javis:sessions-changed"]({ detail: { reason } });
  const bar = sb.JavisModelBar;
  const model = () => bar.hienTai().model;
  sb.JavisModelList = { models: async () => ["sonnet", "haiku"] };
  sid = null;
  await changed("new");
  await bar.chon("sonnet");
  await changed();
  check("a history refresh keeps the model picked before the first message", model() === "sonnet", model());
  sid = "FIRST";
  bar.claimPending(sid);
  await Promise.resolve();
  const pin = bar.waitForPin(sid);
  check("first send can wait for the model POST", !!pin && !!releasePin, "missing pending write");
  const refresh = changed();
  check("the chip keeps the selected model while its save is pending", model() === "sonnet", model());
  releasePin();
  await pin;
  await refresh;
  sid = null;
  await changed("new");
  sid = "FIRST";
  await changed("open");
  check("reopening the saved conversation restores its own model", model() === "sonnet", model());

  holdMeta = true;
  const stale = changed();
  const choose = bar.chon("haiku");
  await new Promise(resolve => setImmediate(resolve));
  releasePin();
  await choose;
  releaseMeta();
  await stale;
  check("a late read cannot undo a newer model selection", model() === "haiku", model());
  sid = null;
  await changed("new");
  check("a truly new chat starts on the main model", model() === "opus", model());
  await bar.chon("sonnet");
  await changed("new");
  check("a new chat also clears the choice from a previous empty chat", model() === "opus", model());
  if (fails) { console.log("\nFAILED " + fails); process.exit(1); }
  console.log("\nOK - test_core_model_card");
})();

