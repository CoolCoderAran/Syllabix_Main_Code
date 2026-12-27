/* The bell, this device's permission and "Remind me": the real notify.js in jsdom, on the real dashboard, in every kind of browser there is
 * (as far as a page can tell), and the real service-worker.js in a room of its own. What a whole browser does with both of them is in
 * tests/e2e/notifications.e2e.js.
 *   pytest tests/e2e -k jsdom   (needs: npm ci --prefix tests/e2e)        */
const { JSDOM, VirtualConsole } = require("jsdom");
const fs = require("fs"), path = require("path"), vm = require("vm");
const S = path.join(__dirname, "..", "..", "..", "static") + "/";
const OUT = (process.env.SYLLABIX_JSDOM_FIXTURES || path.join(__dirname, ".out")) + "/";
setTimeout(() => { console.log("WATCHDOG: hung"); process.exit(2); }, 60000).unref();
let pass = 0, fail = 0;
const ok = (n, c, x) => { c ? pass++ : fail++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x !== undefined ? "  [" + JSON.stringify(x) + "]" : "")); };
const { heldPosts, pageClock, until, nextTurn } = require("./wait");
const PAGE = fs.readFileSync(OUT + "dom_clear.html", "utf8").replace(/<script src="[^"]*"><\/script>/g, "");
const SCRIPTS = ["theme-boot.js", "theme.js", "prefs.js", "shell.js", "toast.js", "notify.js"].map(f => fs.readFileSync(S + f, "utf8"));
const HERE = Intl.DateTimeFormat().resolvedOptions().timeZone;               // (most tests are about a student at home)
const KEY = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4";

const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36";
const ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36";
const FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0";
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1";
const MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Safari/605.1.15";                       // an iPad says that, too
const CHROME_ON_IPAD = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143 Version/11.1.1 Safari/605.1.15";      // ("Request desktop site")
const NO_PUSH = ["PushManager", "Notification"];                                       // iPhones and iPads, except in an app on the Home Screen

/** known: what the server has written into the page. modern: does it have what came with iOS 16.4? asks: "granted", "denied" or "default" (closed without an answer), "callback": as an old Safari.
 *  subscribed: a subscription from before, made with this key. without: what this browser doesn't have. */
function load({ at = "/dashboard", known = {}, prefs = {}, agent = CHROME, touch = 0, modern = true, installed = false, permission = "default", asks = "granted", subscribed = null, without = [], secure = true,
                storage = {}, noService = false, noWorker = false, html = x => x } = {}) {
  const errors = [], vc = new VirtualConsole(), went = [];
  vc.on("jsdomError", e => /navigation/i.test(e.message) ? went.push(1) : errors.push(e.message)); vc.on("error", e => errors.push(String(e)));
  const bell = JSON.stringify({ key: KEY, on: false, student: 7, newest: 0, unread: 0, ...known }).replace(/"/g, "&quot;");
  const page = html(PAGE.replace(/data-bell="[^"]*"/, () => `data-bell="${bell}"`)
    .replace(/(<script type="application\/json" id="app-prefs">)(.*?)(<\/script>)/s, (_all, a, json, z) => a + JSON.stringify({ ...JSON.parse(json), timezone: HERE, ...prefs }) + z));
  const w = new JSDOM(page, { runScripts: "outside-only", url: "http://localhost" + at, pretendToBeVisual: true, virtualConsole: vc }).window, order = [];
  Object.assign(w, { __errors: errors, __went: went, __order: order, __shown: [], __built: [], __worker: {} });
  w.matchMedia = q => ({ matches: q.includes("standalone") ? installed : q.includes("min-width"), addEventListener() {}, removeEventListener() {} });
  Object.entries(storage).forEach(([key, value]) => w.localStorage.setItem(key, value));
  const has = (target, name, value) => Object.defineProperty(target, name, { value, configurable: true, writable: true });
  has(w, "isSecureContext", secure);
  has(w.navigator, "userAgent", agent);
  has(w.navigator, "maxTouchPoints", touch);
  if (modern) has(w.navigator, "userActivation", {});
  has(w.navigator, "clearAppBadge", async () => { order.push("badge cleared"); });
  w.Notification = class { constructor(title, options) { w.__built.push({ title, ...options }); } };
  w.Notification.permission = permission;
  w.Notification.requestPermission = callback => {
    order.push("asked");
    const now = asks === "callback" ? "granted" : asks;
    w.Notification.permission = now;
    if (asks !== "callback") return Promise.resolve(now);
    callback(now);
  };
  const made = key => ({ endpoint: "https://push.example/1", options: { applicationServerKey: key }, toJSON: () => ({ endpoint: "https://push.example/1", keys: { p256dh: "p", auth: "a" } }),
                         unsubscribe: async () => { order.push("unsubscribed"); w.__subscription = null; } });
  const bytes = text => Uint8Array.from(Buffer.from(text, "base64url")).buffer;
  w.__subscription = subscribed && made(bytes(subscribed));
  w.PushManager = class {};
  const registration = {
    pushManager: {
      getSubscription: async () => w.__subscription,
      subscribe: async options => { order.push("subscribed"); if (noService) throw new Error("push service error"); w.__options = options; return w.__subscription = made(options.applicationServerKey); }
    },
    showNotification: async (title, options) => { w.__shown.push({ title, ...options }); }
  };
  has(w.navigator, "serviceWorker", {
    register: async url => { order.push("registered " + url); if (noWorker) throw new Error("no worker"); return registration; }, ready: Promise.resolve(registration),
    getRegistration: async () => (noWorker ? undefined : registration), addEventListener: (type, run) => { w.__worker[type] = run; },
    controller: noWorker ? null : { postMessage: text => { order.push("said to the worker: " + text); } }
  });
  without.forEach(name => { if (name === "serviceWorker") delete w.navigator.serviceWorker; else delete w[name]; });
  heldPosts(w, url => ({ error: "unexpected " + url }));
  const get = w.fetch; w.__asked = 0;
  w.fetch = (url, o) => {
    if (url !== "/api/notifications") return get(url, o);
    w.__asked++;
    if (w.__down) return Promise.reject(new TypeError("Failed to fetch"));
    return w.__status ? Promise.resolve({ ok: false, status: w.__status, headers: { get: () => null }, json: async () => ({ error: "no" }) }) : get(url, o);
  };
  pageClock(w);
  const every = new Map(); let ids = 0;
  w.setInterval = (run, ms) => { every.set(++ids, { run, ms }); return ids; };
  w.clearInterval = id => every.delete(id);
  w.minute = () => { for (const t of [...every.values()]) if (t.ms === 60000) t.run(); };
  SCRIPTS.forEach(code => w.eval(code));
  return w;
}
const $ = (w, s) => w.document.querySelector(s), $$ = (w, s) => [...w.document.querySelectorAll(s)];
const settle = async w => { await nextTurn(); await until(() => !w.__loading); await nextTurn(); await nextTurn(); };
const post = async w => { await until(() => w.__posts.length); return w.__posts.shift() || { url: "nothing was sent", body: {}, answer() {}, cut() {} }; };
const toasts = w => $$(w, ".toast:not(.leaving)").map(t => t.querySelector(".toast-text").textContent);
const press = (w, label) => $$(w, ".toast:not(.leaving) .toast-action").find(b => b.textContent === label).click();
const state = w => w.SPNotify.state(), advice = w => { const { text, steps, button } = w.SPNotify.advice(); return [text, ...(steps || []), button || ""].join(" | "); };
const come = (w, back) => { Object.defineProperty(w.document, "hidden", { value: !back, configurable: true }); w.document.dispatchEvent(new w.Event("visibilitychange")); };
const notice = (id, more = {}) => ({ id, kind: "due_tomorrow", title: `Notice ${id}`, body: "", created_at: new Date().toISOString(), seen: false, ...more });
const today = () => new Date().toDateString();

(async () => {
  /* ===== what a browser can do, and what the student is told ===== */
  for (const [name, browser, expected, words] of [
    ["Chrome on a computer", {}, "off", /^Get your reminders on this device, also while Syllabix is closed\. Only your browser has to be running\. \| Turn on$/],
    ["Chrome on an Android phone", { agent: ANDROID, touch: 5 }, "off", /^Get your reminders on this device, also while Syllabix is closed\. \| Turn on$/],
    ["Firefox on a computer", { agent: FIREFOX }, "off", /Only your browser has to be running\. \| Turn on$/],
    ["Safari on a Mac", { agent: MAC }, "off", /^Get your reminders on this device, also while Syllabix is closed\. \| Turn on$/],
    ["Safari on an iPhone", { agent: IPHONE, touch: 5, without: NO_PUSH }, "install", /^On an iPhone, .*Tap Share.*\| Scroll down and choose “Add to Home Screen”\. \| Open Syllabix from there, log in, and tap the bell once more\. \| $/],
    ["Safari on an iPad, which says that it's a Mac", { agent: MAC, touch: 5, without: NO_PUSH }, "install", /^On an iPad, /],
    ["Chrome on an iPad, which says that it's an old Safari", { agent: CHROME_ON_IPAD, touch: 5, without: NO_PUSH }, "install", /^On an iPad, /],
    ["an iPhone from before iOS 16.4", { agent: IPHONE, touch: 5, modern: false, without: NO_PUSH }, "old", /iOS 16\.4 or newer.*Settings of your iPhone.*can come by mail/],
    ["an old iPad", { agent: MAC, touch: 5, modern: false, without: NO_PUSH }, "old", /iPadOS 16\.4 or newer/],
    ["Syllabix on the Home Screen of an iPhone", { agent: IPHONE, touch: 5, installed: true }, "off", /^Get your reminders on this device, also while Syllabix is closed\. \| Turn on$/],
    ["...of one that has no notifications there", { agent: IPHONE, touch: 5, installed: true, without: ["PushManager"] }, "unsupported", /not in a private window.*can come by mail/],
    ["a private window of Firefox", { agent: FIREFOX, without: ["PushManager"] }, "unsupported", /Chrome, Edge, Firefox and Safari have them/],
    ["a browser without service workers", { without: ["serviceWorker"] }, "unsupported", /This browser has no notifications/],
    ["an address without https", { secure: false }, "insecure", /begins with https/],
    ["a guest of the demo", { prefs: { demo: true }, known: { key: "" } }, "demo", /^In the demo your reminders stay here\. .* \| $/],
    ["a computer that has blocked them", { permission: "denied" }, "blocked", /^This browser blocks .*To allow them: \| Click the icon on the left of the address\. \| Allow/],
    ["an Android phone that has", { agent: ANDROID, permission: "denied" }, "blocked", /Tap the icon beside the address/],
    ["Safari on a Mac that has", { agent: MAC, permission: "denied" }, "blocked", /In the menu Safari, open Settings, then Websites/],
    ["an iPhone that has", { agent: IPHONE, touch: 5, installed: true, permission: "denied" }, "blocked", /Open the Settings of your iPhone, then Notifications, then Syllabix/],
    ["one that is turned on", { known: { on: true }, permission: "granted" }, "on", /^This device shows your reminders/],
    ["one that was, until the permission was taken back", { known: { on: true }, permission: "default" }, "off", /Turn on$/],
  ]) {
    const w = load(browser); await settle(w);
    ok(`${name}: ${expected}`, state(w) === expected && words.test(advice(w)) && !w.__errors.length, [state(w), advice(w), w.__errors]);
    $(w, "#bellBtn").click(); await settle(w);
    ok("...and the bell says the same", expected === "on" ? !$(w, ".bell-device") : $(w, ".bell-device p").textContent === w.SPNotify.advice().text && !!$(w, "#bellTurnOn") === (expected === "off") && $$(w, ".bell-device li").length === (w.SPNotify.advice().steps || []).length);
  }

  /* ===== turning a device on ===== */
  {
    const w = load({ touch: 1 }); let changes = 0; w.document.addEventListener("notify:change", () => changes++); await settle(w); w.__order.length = 0;
    $(w, "#bellBtn").click(); await settle(w);
    $(w, "#bellTurnOn").click();
    ok("the browser is asked in the same moment, before anything is waited for", w.__order.join() === "asked", w.__order);
    ok("meanwhile the button waits", $(w, "#bellTurnOn").disabled && $(w, "#bellTurnOn").textContent === "One moment…");
    const sent = await post(w);
    ok("then it subscribes, for visible notifications and with our key", w.__order.join() === "asked,registered /service-worker.js,subscribed" && w.__options.userVisibleOnly === true && Buffer.from(w.__options.applicationServerKey).toString("base64url") === KEY, w.__order);
    ok("the server gets its address and keys", sent.url === "/api/notifications/devices" && JSON.stringify(sent.body) === '{"endpoint":"https://push.example/1","keys":{"p256dh":"p","auth":"a"},"touch":false}' && !!sent.csrf, sent.body);
    sent.answer({ devices: [] }, 201); await settle(w);
    ok("done: it says so, and the offer is gone", state(w) === "on" && toasts(w).join() === "This device reminds you from now on." && !$(w, ".bell-device") && changes === 1, [state(w), toasts(w)]);
    ok("...and this browser knows whose it is", w.localStorage.getItem("sp_notify_student") === "7" && w.localStorage.getItem("sp_notify_checked") === today());
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  for (const [name, browser, words] of [
    ["the student says no", { asks: "denied" }, /^Your browser didn’t allow it\. Click the icon/],
    ["the question is closed", { asks: "default" }, /^Your browser needs your OK first\./],
    ["the push service can't be reached", { noService: true }, /^Your browser couldn’t reach its notification service\./],
    ["there is no worker", { noWorker: true }, /^Your browser couldn’t reach its notification service\./],
  ]) {
    const w = load(browser); await settle(w);
    $(w, "#bellBtn").click(); await settle(w); $(w, "#bellTurnOn").click(); await settle(w); await settle(w);
    ok(`${name}: the bell says why, and nothing is sent`, words.test($(w, ".bell-wrong").textContent) && $(w, ".bell-wrong").getAttribute("role") === "alert" && !w.__posts.length && state(w) !== "on" && !toasts(w).length, [$(w, ".bell-device").textContent, state(w)]);
  }
  {
    const w = load({ noService: true }); w.navigator.brave = {}; await settle(w);
    ok("Brave needs a setting of its own", /^In Brave, first turn on “Use Google services for push messaging”/.test(await w.SPNotify.turnOn()));
    const old = load({ asks: "callback" }); await settle(old);
    const answer = old.SPNotify.turnOn(); (await post(old)).answer({ devices: [] }, 201);
    ok("an old Safari answers in its own way", await answer === "" && state(old) === "on");
    const refused = load(); await settle(refused);
    const why = refused.SPNotify.turnOn(); (await post(refused)).answer({ error: "Syllabix doesn’t know where this browser gets its notifications from." }, 400);
    ok("what the server has against it is said in its words", await why === "Syllabix doesn’t know where this browser gets its notifications from." && state(refused) === "off");
    const again = load({ subscribed: KEY }); await settle(again);
    const same = again.SPNotify.turnOn(); (await post(again)).answer({ devices: [] }, 201); await same;
    ok("a subscription from before is used again", !again.__order.includes("subscribed"), again.__order);
    const other = load({ subscribed: KEY.slice(0, -4) + "AAAA" }); await settle(other);
    const fresh = other.SPNotify.turnOn(); (await post(other)).answer({ devices: [] }, 201); await fresh;
    ok("...unless it was made for another key", other.__order.filter(x => /subscribed/.test(x)).join() === "unsubscribed,subscribed", other.__order);
    await other.SPNotify.turnedOff(); await settle(other);
    ok("turned off: the browser forgets everything about it", state(other) === "off" && !other.__subscription && other.localStorage.getItem("sp_notify_student") === null);
    const none = load({ noWorker: true, permission: "granted", known: { on: true } }); await settle(none); await none.SPNotify.turnedOff();
    ok("...also if there is nothing to forget", state(none) === "off" && !none.__errors.length);
  }

  /* ===== repairing itself ===== */
  {
    const mine = { sp_notify_student: "7", sp_notify_checked: today(), sp_notify_met: "1" };
    const again = load({ permission: "granted", storage: mine }); await settle(again); again.pass(1500);
    const sent = await post(again); sent.answer({ devices: [] }, 201); await settle(again);
    ok("logged in again: this device is back without a question", sent.url === "/api/notifications/devices" && state(again) === "on" && !again.__order.includes("asked") && !toasts(again).length);
    for (const [name, browser] of [["another student, who hasn't allowed anything", { permission: "granted", storage: { ...mine, sp_notify_student: "8" } }], ["permission was taken back", { storage: mine }],
                                   ["it was looked after today already", { permission: "granted", known: { on: true }, storage: mine }]]) {
      const w = load(browser); await settle(w); w.pass(1500); await settle(w); await settle(w);
      ok(`${name}: nothing is done`, !w.__posts.length && !w.__order.some(x => /registered|subscribed/.test(x)), w.__order);
    }
    const daily = load({ permission: "granted", known: { on: true }, subscribed: KEY, storage: { ...mine, sp_notify_checked: "Mon Jan 01 2024" } }); await settle(daily); daily.pass(1500);
    (await post(daily)).answer({ devices: [] }, 201); await settle(daily);
    ok("once a day it makes sure that the server has the right address", daily.localStorage.getItem("sp_notify_checked") === today() && state(daily) === "on");
    const lost = load({ permission: "granted", storage: mine, noService: true }); await settle(lost); lost.pass(1500); await settle(lost); await settle(lost);
    ok("if that fails, the bell offers it again, and nobody is bothered", state(lost) === "off" && !toasts(lost).length && !lost.__errors.length);
    const long = { ...mine, sp_notify_checked: "Mon Jan 01 2024" }, gone = load({ permission: "granted", known: { on: true }, storage: long, noService: true }); await settle(gone);
    ok("the server thinks that it is on...", state(gone) === "on" && gone.__asked === 0); gone.pass(1500); await settle(gone); await settle(gone); gone.minute(); await settle(gone);
    ok("...but the browser has lost its address and gets no new one: then it is off, and the page asks for news itself", state(gone) === "off" && gone.__asked === 1, [state(gone), gone.__asked]);
    const flaky = load({ permission: "granted", known: { on: true }, subscribed: KEY, storage: long }); await settle(flaky); flaky.pass(1500); (await post(flaky)).cut(); await settle(flaky);
    ok("a connection that is down for a moment doesn't turn it off", state(flaky) === "on" && flaky.localStorage.getItem("sp_notify_checked") !== today() && !toasts(flaky).length, state(flaky));
  }

  /* ===== the bell ===== */
  {
    const w = load({ known: { unread: 2, newest: 11 } }), at = ms => new Date(Date.now() - ms).toISOString(), midnight = new Date().setHours(0, 0, 0, 0);
    w.__bell = { unread: 2, notices: [notice(11, { title: "<b>Essay</b>", body: "History <i>now</i>", created_at: at(20000) }), notice(10, { kind: "events", created_at: at(5 * 60000) }), notice(9, { kind: "from later", seen: true, created_at: new Date(midnight - 3600000).toISOString() }),
                                      notice(8, { kind: "weekly", seen: true, created_at: "2026-01-05T15:00:00Z" })] };
    await settle(w);
    ok("something is new: a dot, and a number for those who can't see it", !$(w, "#bellDot").hidden && $(w, "#bellBtn").getAttribute("aria-label") === "Notifications, 2 new");
    $(w, "#bellBtn").click();
    ok("it opens at once, and the focus goes in", !$(w, "#bellPanel").hidden && $(w, "#bellBtn").getAttribute("aria-expanded") === "true" && w.document.activeElement === $(w, "#bellPanel") && $(w, ".bell-empty").textContent === "Loading…");
    const read = await post(w); await settle(w);
    ok("what is on it counts as seen", read.url === "/api/notifications/read" && read.body.id === 11 && $(w, "#bellDot").hidden, read.body);
    read.answer({ success: true });
    const items = $$(w, ".bell-item");
    ok("each one leads to what it is about, and the new ones are marked", items.map(a => a.getAttribute("href")).join() === "/notifications/11,/notifications/10,/notifications/9,/notifications/8" && items.map(a => a.classList.contains("is-new")).join() === "true,true,false,false");
    ok("names are text", items[0].querySelector("strong").textContent === "<b>Essay</b>" && !items[0].querySelector("b, i"));
    const when = items.map(a => a.querySelector("small").textContent);
    ok("when it was, in a few words", when[0] === "Just now" && when[1] === "5 min ago" && /^Yesterday, 11:00 PM$/.test(when[2]) && /^Mon, Jan 5, \d+:00 [AP]M$/.test(when[3]), when);
    ok("each kind has its icon", items.map(a => a.querySelector("use").getAttribute("href")).join() === "#i-clock,#i-calendar-days,#i-bell,#i-refresh-cw");
    const tokyo = load({ prefs: { timezone: "Asia/Tokyo", time_format: "24h" } }); tokyo.__bell = { unread: 0, notices: [notice(1, { created_at: "2026-01-05T15:30:00Z", seen: true }), notice(2, { created_at: at(0), seen: true })] }; await settle(tokyo); $(tokyo, "#bellBtn").click(); await settle(tokyo);
    ok("...by the student's own clock and calendar, wherever this device is", $(tokyo, ".bell-item small").textContent === "Tue, Jan 6, 00:30", $(tokyo, ".bell-item small").textContent);
    {
      const here = process.env.TZ; process.env.TZ = "America/New_York";               // on November 1, 2026, a day has 25 hours there
      const longest = load({ prefs: { timezone: "America/New_York" } }), noon = Date.parse("2026-11-02T17:00:00Z"); longest.Date.now = () => noon; longest.eval("{ const Real = Date; Date = class extends Real { constructor(...a) { super(...(a.length ? a : [Real.now()])); } }; }");
      longest.__bell = { unread: 0, notices: [notice(1, { created_at: "2026-11-01T14:00:00Z", seen: true }), notice(2, { created_at: "2026-10-31T14:00:00Z", seen: true })] }; await settle(longest); $(longest, "#bellBtn").click(); await settle(longest);
      const says = $$(longest, ".bell-item small").map(e => e.textContent); if (here === undefined) delete process.env.TZ; else process.env.TZ = here;
      ok("...also when the clocks go back", says.join(" | ") === "Yesterday, 9:00 AM | Sat, Oct 31, 10:00 AM", says);
    }
    const unknown = load({ prefs: { timezone: "Europe/Nowhere" } }); unknown.__bell = { unread: 0, notices: [notice(1, { created_at: at(61 * 60000), seen: true })] }; await settle(unknown); $(unknown, "#bellBtn").click(); await settle(unknown);
    ok("...or by this device's, if the browser is too old to know theirs", /\d+:\d\d [AP]M$/.test($(unknown, ".bell-item small").textContent) && !unknown.__errors.length, unknown.__errors);
    const nothing = load(); nothing.__bell = 502; await settle(nothing); $(nothing, "#bellBtn").click(); await settle(nothing);
    ok("a list that can't be loaded doesn't load for ever", $(nothing, ".bell-empty").textContent === "Your reminders can’t be shown right now.", $(nothing, "#bellBody").textContent);
    nothing.__bell = { unread: 0, notices: [] }; nothing.document.dispatchEvent(new nothing.Event("visibilitychange")); await settle(nothing);
    ok("...and is there as soon as it can be", /^Nothing yet\./.test($(nothing, ".bell-empty").textContent), $(nothing, "#bellBody").textContent);
    const hour = load(); hour.__bell = { unread: 0, notices: [notice(1, { created_at: at(61 * 60000), seen: true })] }; await settle(hour); $(hour, "#bellBtn").click(); await settle(hour);
    ok("...an hour ago is a time", new Date(Date.now() - 61 * 60000).getDate() !== new Date().getDate() || /^\d+:\d\d [AP]M$/.test($(hour, ".bell-item small").textContent), $(hour, ".bell-item small").textContent);
    $(w, "#bellPanel").dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    ok("Esc closes it, and the focus goes back", $(w, "#bellPanel").hidden && w.document.activeElement === $(w, "#bellBtn"));
    $(w, "#bellBtn").click(); await settle(w); $(w, "#bellClose").click();
    ok("so does the button in its corner", $(w, "#bellPanel").hidden && w.document.activeElement === $(w, "#bellBtn"));
    $(w, "#bellBtn").click(); await settle(w); $(w, "#main").click();
    ok("...and a click beside it", $(w, "#bellPanel").hidden);
    $(w, "#bellBtn").click(); await settle(w); $(w, "#bellClose").dispatchEvent(new w.FocusEvent("focusout", { bubbles: true, relatedTarget: $(w, "#themeBtn") }));
    ok("...and going on with Tab", $(w, "#bellPanel").hidden);
    $(w, "#bellBtn").click(); $(w, "#bellBtn").click();
    ok("the bell itself closes it, too", $(w, "#bellPanel").hidden);
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load(); await settle(w);
    ok("a new student has a dot, because something can be turned on", !$(w, "#bellDot").hidden && $(w, "#bellBtn").getAttribute("aria-label") === "Notifications");
    $(w, "#bellBtn").click(); await settle(w);
    ok("nothing yet: it says so, and nothing is marked as seen", /^Nothing yet\./.test($(w, ".bell-empty").textContent) && !w.__posts.length && $(w, "#bellDot").hidden);
    const later = load({ storage: { sp_notify_met: "1" } }); await settle(later);
    ok("whoever has looked once has no dot any more", $(later, "#bellDot").hidden);
    $(later, "#bellBtn").click(); await settle(later); $(later, "#bellTurnOn").focus(); $(later, "#bellTurnOn").click(); (await post(later)).answer({ devices: [] }, 201); await settle(later);
    ok("the focus stays in the list when its button has gone", later.document.activeElement === $(later, "#bellPanel"));
  }

  /* ===== news while Syllabix is open ===== */
  {
    const w = load({ known: { newest: 5 }, storage: { sp_notify_met: "1" } }); await settle(w);
    ok("the page asks a moment after it was opened, not before", w.__asked === 0 && (w.pass(1500), await settle(w), w.__asked === 1));
    w.__bell = { unread: 1, notices: [notice(6, { title: "At 9:00 AM: Biology", body: "Room 204" }), notice(5)] };
    w.minute(); await settle(w);
    ok("and every minute: something new is said, what is old is not", toasts(w).join() === "At 9:00 AM: Biology (Room 204)" && !$(w, "#bellDot").hidden, toasts(w));
    press(w, "Open");
    ok("...with the way there", w.__went.length === 1);
    w.minute(); await settle(w);
    ok("only once", !toasts(w).length);
    w.__bell = { unread: 2, notices: [notice(8, { title: "Second" }), notice(7, { title: "First" }), notice(6)] };
    w.minute(); await settle(w);
    ok("two at once are one message", toasts(w).join() === "Second · First", toasts(w));
    press(w, "Open"); await settle(w);
    ok("...which opens the list", !$(w, "#bellPanel").hidden && !toasts(w).length);
    $(w, "#bellClose").click(); w.__posts.length = 0;
    w.__bell = { unread: 4, notices: [notice(12), notice(11), notice(10), notice(9)] };
    w.minute(); await settle(w);
    ok("many are only counted", toasts(w).join() === "4 new reminders. Notice 12", toasts(w));
    $(w, "#bellBtn").click(); await settle(w);
    ok("opening the bell is an answer to it", !toasts(w).length);
    w.__bell = { unread: 1, notices: [notice(13), notice(12, { seen: true })] }; w.minute(); await settle(w);
    ok("while the list is open, new ones wait behind it without a sound", $(w, ".bell-item").getAttribute("href") === "/notifications/13");
    const tab = load({ known: { newest: 5 }, storage: { sp_notify_met: "1", sp_notify_seen: "13" } }); tab.__bell = w.__bell; await settle(tab); tab.pass(1500); await settle(tab);
    ok("another tab doesn't say it again", !toasts(tab).length);
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load({ storage: { sp_notify_met: "1" } }); await settle(w); w.pass(1500); await settle(w);
    come(w, false); const before = w.__asked; w.minute(); await settle(w);
    ok("nobody asks while the page is in the background", w.__asked === before);
    w.__order.length = 0; come(w, true); await settle(w);
    ok("back again it asks at once, and the number on the app's icon goes", w.__asked === before + 1 && w.__order.join() === "badge cleared", w.__order);
    w.__down = true; w.minute(); await settle(w); w.__down = false; w.minute(); await settle(w);
    ok("without a connection it just goes on later", w.__asked === before + 3 && !toasts(w).length && !w.__errors.length);
    w.__status = 500; w.minute(); await settle(w); w.minute(); await settle(w);
    ok("...also when the server has a problem", w.__asked === before + 5);
    w.__status = 401; w.minute(); await settle(w); w.minute(); come(w, true); await settle(w);
    ok("logged out in another tab: it stops asking", w.__asked === before + 6);
    const on = load({ known: { on: true }, permission: "granted", storage: { sp_notify_met: "1", sp_notify_student: "7", sp_notify_checked: today() } }); await settle(on); on.pass(1500); on.minute(); await settle(on);
    ok("a device that gets them needn't ask", on.__asked === 0);
    on.__bell = { unread: 1, notices: [notice(3)] }; on.__worker.message({ data: { type: "syllabix-notice" } }); await settle(on);
    ok("...the service worker says when there is something, and the notification has said it already", on.__asked === 1 && !$(on, "#bellDot").hidden && !toasts(on).length);
    on.__worker.message({ data: { type: "other" } }); await settle(on);
    ok("...other messages are none", on.__asked === 1 && !on.__went.length);
    on.__worker.message({ data: { type: "syllabix-open", url: "/notifications/3" } });
    ok("...and it can send the page to where a tap was meant to lead", on.__went.length === 1);
    ok("only Safari needs to know that a page is there", !on.__order.some(x => /said to the worker/.test(x)) && load({ agent: IPHONE, touch: 5 }).__order.includes("said to the worker: here") && !load({ agent: MAC, noWorker: true }).__errors.length, on.__order);
  }

  /* ===== the question at the bottom ===== */
  {
    const w = load(); await settle(w); w.pass(4000); await settle(w);
    ok("a new student is asked once whether this device should remind them", toasts(w).join() === "Syllabix can remind you on this device, also while it’s closed." && !$(w, "#bellDot").hidden && w.localStorage.getItem("sp_notify_asked") === "1", toasts(w));
    press(w, "Turn on");
    ok("...and one press is enough", w.__order.includes("asked"));
    (await post(w)).answer({ devices: [] }, 201); await settle(w);
    ok("...done", state(w) === "on" && toasts(w).join() === "This device reminds you from now on.");
    const no = load({ asks: "denied" }); await settle(no); no.pass(4000); press(no, "Turn on"); await settle(no); await settle(no);
    ok("if the browser says no, the bell opens and explains it", !$(no, "#bellPanel").hidden && /didn’t allow it/.test($(no, ".bell-wrong").textContent));
    const pad = load({ agent: MAC, touch: 5, without: NO_PUSH }); await settle(pad); pad.pass(4000); press(pad, "Show me how"); await settle(pad);
    ok("on an iPad it shows how", !$(pad, "#bellPanel").hidden && $$(pad, ".bell-device li").length === 3);
    const phone = load({ agent: IPHONE, touch: 5, without: NO_PUSH }); await settle(phone); phone.pass(4000); await settle(phone);
    ok("on an iPhone the app is offered instead (install.test.js), and the bell still knows how", !toasts(phone).length && phone.localStorage.getItem("sp_notify_asked") === null && /Add to Home Screen/.test(advice(phone)), toasts(phone));
    const inert = html => html.replace('id="workspace"', 'id="workspace" inert'), tour = html => html.replace('<body class="', '<body class="driver-active '), welcome = html => html.replace(/data-onboarding="done"/, 'data-onboarding="required"'), dialog = html => html.replace("</body>", "<dialog open></dialog></body>");
    for (const [name, browser, first] of [["asked before", { storage: { sp_notify_asked: "1" } }], ["has opened the bell", { storage: { sp_notify_met: "1" } }], ["another page", { at: "/focus" }], ["the reminders are off", { prefs: { notify: false } }],
                                   ["blocked", { permission: "denied" }], ["a window is open", { html: inert }], ["a drawer is open", {}, w => $(w, "#railOpen").click()], ["the tour is on", { html: tour }], ["the first visit", { html: welcome }], ["a dialog is open", { html: dialog }], ["it is on", { known: { on: true }, permission: "granted" }]]) {
      const other = load(browser); await settle(other); if (first) first(other); other.pass(4000); await settle(other);
      ok(`${name}: no question`, !toasts(other).some(t => /can remind you/.test(t)), toasts(other));
    }
    const busy = load(); busy.__bell = { unread: 1, notices: [notice(1)] }; await settle(busy); busy.pass(1500); await settle(busy); busy.pass(2500); await settle(busy);
    ok("one message at a time: a reminder comes first", toasts(busy).join() === "Notice 1" && busy.localStorage.getItem("sp_notify_asked") === null, toasts(busy));
    const away = load(); await settle(away); come(away, false); away.pass(4000); await settle(away);
    ok("nobody is asked behind their back", !toasts(away).length && away.localStorage.getItem("sp_notify_asked") === null);
  }

  /* ===== the focus timer ===== */
  {
    const w = load({ permission: "granted" }), now = Date.now(); await settle(w);
    await w.SPNotify.show("Your break is over", "Ready?", now);
    ok("the page shows it the way Android wants it", w.__shown.length === 1 && !w.__built.length && w.__shown[0].title === "Your break is over" && w.__shown[0].tag === "syllabix-timer" && w.__shown[0].data.page === "/focus" && w.__shown[0].silent === false, w.__shown);
    const plain = load({ permission: "granted", noWorker: true, prefs: { notify_sound: false } }); await settle(plain); await plain.SPNotify.show("Your break is over", "Ready?", now);
    ok("without a service worker in the old way, and without sound if they like", plain.__built.length === 1 && plain.__built[0].silent === true);
    plain.Notification = Object.assign(function () { throw new TypeError("Illegal constructor"); }, { permission: "granted" }); await plain.SPNotify.show("a", "b", now);
    ok("...or not at all, but nothing breaks", !plain.__errors.length);
    for (const [name, browser] of [["the timer is silent", { permission: "granted", prefs: { notify_timer_end: false } }], ["all reminders are off", { permission: "granted", prefs: { notify: false } }], ["not allowed", {}], ["no notifications at all", { without: ["Notification"] }]]) {
      const off = load(browser); await settle(off); await off.SPNotify.show("a", "b", now);
      ok(`${name}: nothing is shown`, !off.__shown.length && !off.__built.length);
    }
    await w.SPNotify.show("Your break is over", "Ready?", now - 3 * 60000);
    ok("a page that has slept through it, like one on a locked phone, keeps quiet about it now", w.__shown.length === 1);
    const on = async () => { const w = load({ permission: "granted", known: { on: true }, storage: { sp_notify_student: "7", sp_notify_checked: today() } }); await settle(w); return w; };
    const push = (w, tag) => w.__worker.message({ data: { type: "syllabix-notice", tag } });
    let d = await on(), waits = d.SPNotify.show("Focus session complete", "Nice work.", now); await settle(d);
    ok("a device that is turned on waits for the server's", !d.__shown.length);
    push(d, "syllabix-timer"); d.pass(10000); await waits;
    ok("...and leaves it at that: Safari would show both", !d.__shown.length && !d.__built.length);
    d = await on(); waits = d.SPNotify.show("Focus session complete", "Nice work.", now); push(d, "syllabix-5"); d.pass(9999); await settle(d);
    ok("...another reminder in between isn't it", !d.__shown.length); d.pass(1); await waits;
    ok("...so if it doesn't come within ten seconds, the page says it", d.__shown.length === 1 && d.__shown[0].tag === "syllabix-timer");
    d = await on(); push(d, "syllabix-timer"); await d.SPNotify.show("Focus session complete", "Nice work.", now - 40000);
    ok("...if it was there first, there is nothing to wait for", !d.__shown.length);
    d = await on(); push(d, "syllabix-timer"); waits = d.SPNotify.show("Your break is over", "Ready?", Date.now() + 60000); d.pass(10000); await waits;
    ok("...the one for the session before doesn't count for the break", d.__shown.length === 1);
    w.SPNotify.onBreak(299.6); let sent = await post(w);
    ok("the server minds the break as well", sent.url === "/api/notifications/break" && sent.body.seconds === 300, sent.body); sent.cut();
    w.SPNotify.onBreak(null); sent = await post(w);
    ok("...until it is skipped", sent.body.seconds === null); sent.answer({ error: "no" }, 500); await settle(w);
    ok("...and it isn't the end of the world if that fails", !toasts(w).length && !w.__errors.length);
    const off = load({ prefs: { notify_timer_end: false } }); await settle(off); off.SPNotify.onBreak(300); await settle(off);
    ok("whoever doesn't want to hear about it doesn't tell the server", !off.__posts.length);
  }

  /* ===== "Remind me" ===== */
  {
    const w = load({ prefs: { notify_muted: ["Chess  Club"] } }); await settle(w);
    const draw = (given, prefs = {}) => { Object.assign(w.APP_PREFS, { notify: true, notify_due_tomorrow: true, notify_due_soon: true, notify_blocks: true, notify_events: true, notify_connected: true, due_soon_minutes: "120", blocks_minutes: "10", events_minutes: "15" }, prefs);
      const box = w.SPNotify.remind({ change: async () => {}, on: true, ...given }); $(w, "#main").append(box); return box; };
    const says = box => box.querySelector(".remind-when").textContent.replace(/\s+/g, " ").trim(), on = box => box.querySelector("[role=switch]").getAttribute("aria-checked");
    for (const [name, given, prefs, words, link] of [
      ["a task", { what: "task", due: true }, {}, "The evening before, and 2 h before it’s due. Change when", "notify_due_tomorrow"],
      ["a task, only the evening", { what: "task", due: true }, { notify_due_soon: false }, "The evening before. Change when", "notify_due_tomorrow"],
      ["a task, only shortly before", { what: "task", due: true }, { notify_due_tomorrow: false, due_soon_minutes: "30" }, "30 min before it’s due. Change when", "notify_due_soon"],
      ["a task, only its blocks", { what: "task", due: true }, { notify_due_tomorrow: false, notify_due_soon: false }, "Before each of its study blocks. Change when", "notify_blocks"],
      ["a task without a deadline", { what: "task", due: false }, {}, "Before each of its study blocks. Change when", "notify_due_tomorrow"],
      ["a study block", { what: "block" }, {}, "10 min before it begins. Change when", "notify_blocks"],
      ["an event", { what: "event", note: "It counts for all of them." }, {}, "15 min before it begins. It counts for all of them. Change when", "notify_events"],
      ["an event, at its start", { what: "event" }, { events_minutes: "0" }, "When it begins. Change when", "notify_events"],
    ]) {
      const box = draw(given, prefs);
      ok(`${name}: when it comes`, says(box) === words && on(box) === "true" && box.querySelector("a").getAttribute("href") === "/settings#" + link && !box.classList.contains("is-locked"), says(box));
    }
    for (const [name, given, prefs, words, link] of [
      ["all reminders off", { what: "event" }, { notify: false }, "Notifications are turned off in the settings. Open the settings", "notify"],
      ["events off", { what: "event" }, { notify_events: false }, "Events are turned off in the settings. Open the settings", "notify_events"],
      ["study blocks off", { what: "block" }, { notify_blocks: false }, "Study blocks are turned off in the settings. Open the settings", "notify_blocks"],
      ["everything about a task off", { what: "task", due: true }, { notify_due_tomorrow: false, notify_due_soon: false, notify_blocks: false }, "Deadlines and study blocks are turned off in the settings. Open the settings", "notify_due_tomorrow"],
      ["connected calendars off", { what: "event", connected: true }, { notify_connected: false }, "Events of connected calendars are turned off in the settings. Open the settings", "notify_connected"],
      ["its course off", { what: "task", due: true, course: "chess club" }, {}, "“chess club” is turned off in the settings. Open the settings", "notify_muted"],
    ]) {
      let changed = 0;
      const box = draw({ ...given, change: async () => { changed++; } }, prefs), toggle = box.querySelector("[role=switch]");
      toggle.click(); await settle(w);
      ok(`${name}: locked, with the reason and the way there`, says(box) === words && on(box) === "false" && toggle.getAttribute("aria-disabled") === "true" && box.classList.contains("is-locked") && box.querySelector("a").getAttribute("href") === "/settings#" + link && !changed, says(box));
    }
    const named = draw({ what: "event", name: "Chess club", course: "chess club", on: false });
    ok("an event that was turned off by its own switch can be turned on there again", !named.classList.contains("is-locked") && on(named) === "false");
    const own = draw({ what: "event" }, { notify_connected: false });
    ok("an event of one's own isn't one of a connected calendar", !own.classList.contains("is-locked"));
    let wanted = [], fails = false;
    const box = draw({ what: "event", change: async on => { wanted.push(on); if (fails) throw new Error("the server can’t be reached."); }, attributes: { "data-field": "remind" } }), toggle = box.querySelector("[role=switch]");
    ok("a switch with a name, a description and a place of its own", toggle.getAttribute("aria-label") === "Remind me" && $(w, "#" + toggle.getAttribute("aria-describedby")) === box.querySelector(".remind-when") && toggle.dataset.field === "remind");
    toggle.click(); toggle.click(); await settle(w);
    ok("a click changes it", wanted.join() === "false,true" && on(box) === "true");
    fails = true; toggle.click();
    ok("it shows at once...", on(box) === "false"); await settle(w);
    ok("...and goes back if that doesn't work", on(box) === "true" && toasts(w).pop() === "Couldn’t change that: the server can’t be reached.", toasts(w));
    ok("names count without spaces and capitals", w.SPNotify.isMuted(" chess club ") && !w.SPNotify.isMuted("chess") && !w.SPNotify.isMuted(""));
    const muting = w.SPNotify.mute("Biology", true), sent = await post(w);
    ok("a name goes to the server", sent.url === "/api/notifications/mute" && JSON.stringify(sent.body) === '{"name":"Biology","muted":true}');
    sent.answer({ success: true, muted: ["Biology", "Chess Club"] }); await muting;
    ok("...and counts on this page from then on", w.SPNotify.isMuted("biology"));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load({ html: html => html.replace(/<div class="bell"[\s\S]*?<div id="bellBody"><\/div>\s*<\/div>\s*<\/div>/, "") }); await settle(w);
    ok("a page without a bell is fine", !w.SPNotify && !w.__errors.length, w.__errors);
  }

  /* ===== the service worker ===== */
  const CODE = fs.readFileSync(S + "service-worker.js", "utf8");
  function worker({ pages = [], badge = true, focusFails = false, agent = CHROME, connected = true, ahead = true } = {}) {
    const heard = {}, did = { shown: [], badges: [], told: [], sentTo: [], opened: [], focused: [], fetched: [], subscribed: [], skipped: 0, claimed: 0, ahead: 0 };
    const page = url => ({ url: "https://sp.example" + url, postMessage: message => { message.type === "syllabix-notice" ? did.told.push(message.tag) : did.sentTo.push(`${url} -> ${message.url}`); },
                           focus: async () => { if (focusFails) throw new Error("no"); did.focused.push(url); } });
    const windows = pages.map(page), navigator = { userAgent: agent };
    if (badge) navigator.setAppBadge = async n => { did.badges.push(n); if (n === 13) throw new Error("no"); };
    const self = {
      addEventListener: (type, run) => { heard[type] = run; }, skipWaiting: () => { did.skipped++; }, navigator,
      clients: { matchAll: async () => windows, claim: () => { did.claimed++; }, openWindow: async url => { did.opened.push(url); } },
      registration: { navigationPreload: ahead ? { enable: async () => { did.ahead++; } } : undefined, showNotification: async (title, options) => { did.shown.push({ title, ...options }); }, pushManager: { subscribe: async options => { did.subscribed.push(options); return { toJSON: () => ({ endpoint: "new", keys: { p256dh: "p2", auth: "a2" } }) }; } } }
    };
    const FROM_SERVER = { it: "is what the server says" }, Response = class { constructor(body, init) { Object.assign(this, { body, ...init }); } };
    vm.runInNewContext(CODE, { self, URL, Promise, Response, fetch: async (url, options) => { did.fetched.push({ url, ...options }); if (!connected) throw new TypeError("Failed to fetch"); return FROM_SERVER; } });
    /** Something that a page asks for. Whatever the worker leaves alone goes straight to the server. */
    const ask = async (request, preloadResponse = Promise.resolve()) => { let given = "left alone"; heard.fetch({ request, preloadResponse, respondWith: promise => { given = promise; } }); return given; };
    const send = async (type, event = {}) => { const waits = []; heard[type]({ ...event, waitUntil: promise => waits.push(promise) }); await Promise.all(waits); return did; };
    return { heard, did, send, ask, FROM_SERVER, here: url => heard.message({ source: page(url) }), push: (text, notification) => send("push", { notification: notification || null, data: text === undefined ? null : { json: () => JSON.parse(text) } }) };
  }
  const NOTICE = { title: "Due tomorrow: Essay", body: "History", navigate: "https://sp.example/notifications/5", tag: "syllabix-5", silent: true, data: { url: "/notifications/5", page: "/planner?task=1", unread: 3 } };
  const MESSAGE = JSON.stringify({ web_push: 8030, mutable: true, notification: NOTICE });
  {
    const sw = worker({ pages: ["/planner", "/focus"] });
    await sw.send("install"); await sw.send("activate");
    ok("a new version is there at once, for every page that is open", sw.did.skipped === 1 && sw.did.claimed === 1);
    await sw.push(MESSAGE);
    const [shown] = sw.did.shown;
    ok("a message is shown", shown.title === "Due tomorrow: Essay" && shown.body === "History" && shown.tag === "syllabix-5" && shown.silent === true && shown.icon === "/static/icon-192.png" && shown.badge === "/static/badge-96.png" && JSON.stringify(shown.data) === '{"url":"/notifications/5","page":"/planner?task=1"}', shown);
    ok("...counted on the app's icon, and the pages hear of it", sw.did.badges.join() === "3" && sw.did.told.join() === "syllabix-5,syllabix-5");
    const safari = worker({ pages: ["/planner"], agent: IPHONE }); await safari.push(undefined, NOTICE);
    ok("a browser that has read it already shows it itself: once is enough", !safari.did.shown.length && safari.did.badges.join() === "3" && safari.did.told.join() === "syllabix-5");
    for (const [name, data] of [["nothing in it", undefined], ["something that can't be read", "{oops"], ["something empty", "{}"], ["something empty in it", '{"notification":{}}']]) {
      const other = worker(); await other.push(data);
      ok(`${name}: something is shown all the same, or Safari takes the permission away`, other.did.shown.length === 1 && other.did.shown[0].title === "Syllabix has a reminder for you" && other.did.shown[0].data.url === "/dashboard" && other.did.shown[0].silent === false);
    }
    const some = unread => JSON.stringify({ notification: { title: "a", data: { unread } } }), plain = worker({ badge: false }), grumpy = worker(), none = worker();
    await plain.push(some(2)); await grumpy.push(some(13)); await none.push(some(0));
    ok("a browser without numbers on icons, or with a problem there, shows it as well", plain.did.shown.length === 1 && grumpy.did.shown.length === 1 && !none.did.badges.length);
  }
  {
    const PAGE = { mode: "navigate", method: "GET" }, all = async (sw, ...requests) => (await Promise.all(requests.map(r => sw.ask(r)))).join();
    const sw = worker(); await sw.send("activate");
    ok("it keeps its hands off what a page asks for: files, data, forms", await all(sw, { mode: "no-cors", method: "GET" }, { mode: "cors", method: "GET" }, { mode: "same-origin", method: "POST" }, { mode: "navigate", method: "POST" }) === Array(4).fill("left alone").join() && !sw.did.fetched.length);
    ok("a page itself comes from the server, every time", await sw.ask(PAGE) === sw.FROM_SERVER && await sw.ask(PAGE) === sw.FROM_SERVER && sw.did.fetched.length === 2 && sw.did.fetched[0].url === PAGE && !/caches/.test(CODE));
    const early = {}, known = await sw.ask(PAGE, Promise.resolve(early));
    ok("...and only once if the browser has asked for it already", known === early && sw.did.fetched.length === 2);
    const safari = worker({ agent: IPHONE }), old = worker({ ahead: false }); await safari.send("activate"); await old.send("activate");
    ok("...which Chrome, Edge and Firefox do, not Safari or older ones", sw.did.ahead === 1 && safari.did.ahead === 0 && old.did.claimed === 1 && safari.did.claimed === 1);

    const offline = worker({ connected: false });
    for (const [name, answer] of [["without a connection", await offline.ask(PAGE)], ["...also if the browser finds that out", await sw.ask(PAGE, Promise.reject(new TypeError("Failed to fetch")))]]) {
      const w = new JSDOM(answer.body, { runScripts: "outside-only" }).window, page = w.document;
      ok(`${name} there is a page that says so`, answer.status === 503 && answer.headers["Content-Type"] === "text/html; charset=utf-8" && page.documentElement.lang === "en" && page.title === "No connection — Syllabix" && page.querySelector("h1").textContent === "No connection" &&
        page.querySelector("button").textContent === "Try again" && page.querySelector("button").getAttribute("onclick") === "location.reload()" && /"online", \(\) => location\.reload\(\)/.test(page.querySelector("script").textContent), answer);
      ok("...and needs nothing from anywhere", !page.querySelector("link, img, [src], [href]") && !/url\(|https?:/.test(answer.body));
    }
  }
  {
    const tap = async (options, data) => { const sw = worker(options); let closed = 0; await sw.send("notificationclick", { notification: { data, close: () => { closed++; } } }); return { ...sw.did, closed, sw }; };
    let did = await tap({ pages: ["/settings"] }, { url: "/notifications/5", page: "/planner" });
    ok("a tap opens a new window, and leaves the others alone", did.closed === 1 && did.opened.join() === "/notifications/5" && !did.focused.length && !did.sentTo.length);
    did.sw.here("/dashboard");
    ok("...which has opened what it should", !did.sentTo.length);
    did = await tap({ pages: ["/settings", "/focus?task_id=3"] }, { url: "/notifications/6", page: "/focus?task_id=3" });
    ok("a page that is open already comes to the front, and the server learns that it was seen", !did.opened.length && did.focused.join() === "/focus?task_id=3" && did.fetched[0].url === "/notifications/6" && did.fetched[0].redirect === "manual" && did.told.length === 2, did);
    did = await tap({ pages: ["/focus"] }, { url: "/focus", page: "/focus" });
    ok("...what the page has shown itself is no news to the server", did.focused.join() === "/focus" && !did.fetched.length);
    did = await tap({ pages: ["/focus"], focusFails: true }, { url: "/notifications/6", page: "/focus" });
    ok("a browser that doesn't let us bring it to the front opens a new one", did.opened.join() === "/notifications/6");
    did = await tap({ pages: ["/"] }, { url: "/dashboard", page: "" });
    ok("without a page of its own it is opened as it is", did.opened.join() === "/dashboard");

    /* An iPhone from before iOS 18.4: one window, and it may open at the start page instead of the one that was asked for */
    did = await tap({ pages: ["/dashboard"], agent: IPHONE }, { url: "/notifications/5", page: "/planner?task=1" });
    ok("iPhone: the page that is there goes where the tap leads", did.sentTo.join() === "/dashboard -> /notifications/5" && did.focused.join() === "/dashboard" && !did.opened.length, did);
    did = await tap({ pages: ["/dashboard"], agent: IPHONE, focusFails: true }, { url: "/notifications/5", page: "/planner?task=1" });
    ok("...also if it says that it can't come to the front, where it is already", did.sentTo.join() === "/dashboard -> /notifications/5" && !did.opened.length);
    did = await tap({ pages: ["/focus"], agent: IPHONE }, { url: "/notifications/6", page: "/focus" });
    ok("...the right page stays", !did.sentTo.length && did.focused.join() === "/focus" && did.fetched[0].url === "/notifications/6");
    did = await tap({ agent: IPHONE }, { url: "/notifications/5", page: "/planner?task=1" });
    ok("...without any it opens one", did.opened.join() === "/notifications/5" && !did.sentTo.length);
    did.sw.here("/dashboard");
    ok("...and if that is the wrong one, it hears where to go", did.sentTo.join() === "/dashboard -> /notifications/5", did.sentTo);
    did.sw.here("/settings");
    ok("...once", did.sentTo.length === 1);
    did = await tap({ agent: IPHONE }, { url: "/notifications/5", page: "/planner?task=1" }); did.sw.here("/planner?task=1"); did.sw.here("/dashboard");
    ok("...the right one hears nothing, and nor does the next", !did.sentTo.length, did.sentTo);
  }
  {
    const old = { endpoint: "old", options: { userVisibleOnly: true }, toJSON: () => ({ endpoint: "old", keys: { auth: "secret" } }) };
    let sw = worker(); await sw.send("pushsubscriptionchange", { oldSubscription: old });
    const [sent] = sw.did.fetched;
    ok("a new address goes to the server, with the old one and its secret", sw.did.subscribed[0] === old.options && sent.url === "/api/notifications/devices/renew" && sent.method === "POST" && sent.headers["Content-Type"] === "application/json" &&
      sent.body === '{"endpoint":"new","keys":{"p256dh":"p2","auth":"a2"},"old":"old","secret":"secret"}', sent);
    sw = worker(); await sw.send("pushsubscriptionchange", { oldSubscription: old, newSubscription: { toJSON: () => ({ endpoint: "given", keys: {} }) } });
    ok("...the one that the browser has made already, if there is one", !sw.did.subscribed.length && /"endpoint":"given"/.test(sw.did.fetched[0].body));
    sw = worker(); await sw.send("pushsubscriptionchange", {});
    ok("without the old one there is nothing to say: the next visit repairs it", !sw.did.fetched.length);
  }

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.log("FAIL crashed  [" + String(e && e.stack || e).slice(0, 700) + "]"); process.exit(1); });
