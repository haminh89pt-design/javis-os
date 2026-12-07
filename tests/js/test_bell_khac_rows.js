// Local (owner, 22/11/2026): bell rows for unread chats in other brains survive the 0.691.1 bell-panel redesign.
// Runs bell-panel.js rows() and notifications.js catKhac() on each filter.
//   node tests/js/test_bell_khac_rows.js
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const dash = path.join(__dirname, "..", "..", "dashboard");
const bp = fs.readFileSync(path.join(dash, "bell-panel.js"), "utf8");
const no = fs.readFileSync(path.join(dash, "notifications.js"), "utf8");
const rowsSrc = bp.match(/ {2}function rows\(S, filtered\) \{[\s\S]*?\n {2}\}\n/);
assert.ok(rowsSrc, "rows() is in bell-panel.js");
const catSrc = no.match(/ {2}function catKhac\(k\) \{[^\n]*\}\n/);
assert.ok(catSrc, "catKhac() is in notifications.js");
assert.ok(/catKhac: catKhac/.test(no) && /moKhac: moKhac/.test(no) && /removeOther: removeOther/.test(no),
  "notifications.js hands catKhac, moKhac, removeOther to the panel");

const rows = new Function("A", "newsTs", rowsSrc[0] + "; return rows;");
const catKhac = new Function(catSrc[0] + "; return catKhac;")();
const A = { catOf: (x) => x.cat, catKhac: catKhac, chuaDoc: () => false };
const make = (f) => ({
  f, an: new Set(), items: [],
  thu: [{ id: 1, ts: 10, cat: "done" }],
  khac: [{ session_id: "a", ts: 30, asks: true }, { session_id: "b", ts: 20 }],
});
const r = rows(A, () => 0);

const all = r(make("all"), false);
assert.deepStrictEqual(all.map((x) => x.src), ["khac", "khac", "inbox"], "all: both other-brain chats, newest first");
assert.ok(all.filter((x) => x.src === "khac").every((x) => x.unread), "other-brain rows count as unread");
assert.deepStrictEqual(r(make("need"), false).map((x) => x.it.session_id || x.it.id), ["a"], "need: only the asking chat");
assert.deepStrictEqual(r(make("done"), false).map((x) => x.it.session_id || x.it.id), ["b", 1], "done: the answered chat");
assert.strictEqual(r(make("all"), true).filter((x) => x.src === "khac").length, 0, "filtered view has no other-brain rows");
console.log("ok   bell: other-brain chat rows by filter");
