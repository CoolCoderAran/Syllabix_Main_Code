/* "Get the Syllabix app": the real install.js in jsdom, on the real dashboard and the real landing page, in every kind of browser there is
 * (as far as a page can tell). How it looks, and what a whole browser makes of it, is in tests/e2e/install.e2e.js.
 *   pytest tests/e2e -k jsdom   (needs: npm ci --prefix tests/e2e)        */
const { JSDOM, VirtualConsole } = require("jsdom");
const fs = require("fs"), path = require("path");
const S = path.join(__dirname, "..", "..", "..", "static") + "/";
const OUT = (process.env.SYLLABIX_JSDOM_FIXTURES || path.join(__dirname, ".out")) + "/";
setTimeout(() => { console.log("WATCHDOG: hung"); process.exit(2); }, 60000).unref();
let pass = 0, fail = 0;
const ok = (n, c, x) => { c ? pass++ : fail++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x !== undefined ? "  [" + JSON.stringify(x) + "]" : "")); };
const { heldPosts, pageClock, nextTurn } = require("./wait");
const read = file => fs.readFileSync(file, "utf8"), bare = html => html.replace(/<script [^>]*src="[^"]*"[^>]*><\/script>/g, "");
const DASHBOARD = bare(read(OUT + "dom_clear.html")), LANDING = bare(read(OUT + "home_page.html"));
const SIGNED_IN = ["theme-boot.js", "theme.js", "prefs.js", "shell.js", "toast.js", "notify.js", "install.js"], PUBLIC = ["install.js"];

const like = (system, rest) => `Mozilla/5.0 (${system}) ${rest}`;
const PIXEL = "Linux; Android 16; Pixel 9", KIT = "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0", IOS = "iPhone; CPU iPhone OS 18_6 like Mac OS X", APPLE = "AppleWebKit/605.1.15 (KHTML, like Gecko)";
const ANDROID = like(PIXEL, `${KIT} Mobile Safari/537.36`), SAMSUNG = like("Linux; Android 16; SAMSUNG SM-S931B", "AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/29.0 Chrome/136.0.0.0 Mobile Safari/537.36");
const FIREFOX = like("Android 16; Mobile; rv:145.0", "Gecko/145.0 Firefox/145.0"), IPHONE = like(IOS, `${APPLE} Version/26.1 Mobile/15E148 Safari/604.1`);
const ASKED = { sp_notify_asked: "1" };                   // whether this device should remind them (notify.js)

/** app: "standalone" (as iPhones say it) or "window" (as all others do). on: the page. scrolled: how far down they are on it, in pixels (the
 *  window has 768). A browser on an iPhone has no notifications, only an app has. */
function load({ agent = ANDROID, app = "", on = DASHBOARD, scrolled = 800, touch = 5, prefs = {}, storage = {}, noStorage = false, without = [], worker = async () => ({}) } = {}) {
  const errors = [], vc = new VirtualConsole(), landing = on === LANDING;
  vc.on("jsdomError", e => errors.push(e.message)); vc.on("error", e => errors.push(String(e)));
  const html = on.replace(/(<script type="application\/json" id="app-prefs">)(.*?)(<\/script>)/s, (_all, a, json, z) => a + JSON.stringify({ ...JSON.parse(json), ...prefs }) + z);
  const w = new JSDOM(html, { runScripts: "outside-only", url: "http://localhost" + (landing ? "/" : "/dashboard"), pretendToBeVisual: true, virtualConsole: vc }).window;
  Object.assign(w, { __errors: errors, __registered: [], __watched: [] });
  const has = (target, name, value) => Object.defineProperty(target, name, { value, configurable: true, writable: true });
  w.matchMedia = q => ({ matches: q.includes("standalone") && app === "window", addEventListener() {}, removeEventListener() {} });
  has(w.navigator, "userAgent", agent); has(w.navigator, "maxTouchPoints", touch); has(w.navigator, "userActivation", {}); has(w, "isSecureContext", true);
  if (/iPhone/.test(agent)) has(w.navigator, "standalone", app === "standalone");
  if (app || !/iPhone/.test(agent)) { w.Notification = class {}; w.Notification.permission = "default"; w.PushManager = class {}; }
  has(w.navigator, "serviceWorker", { register: url => { w.__registered.push(url); return worker(); }, getRegistration: async () => undefined, addEventListener() {}, controller: null });
  without.forEach(name => { if (name === "serviceWorker") delete w.navigator.serviceWorker; else delete w[name]; });
  w.scrollY = scrolled;
  w.ResizeObserver = class { constructor(run) { this.run = run; } observe(node) { w.__watched.push([node, this.run]); } };
  Object.defineProperty(w.HTMLElement.prototype, "offsetHeight", { get() { return this.hidden ? 0 : 150; } });
  Object.entries(storage).forEach(([key, value]) => w.localStorage.setItem(key, value));
  if (noStorage) Object.defineProperty(w, "localStorage", { get() { throw new Error("not allowed"); } });
  heldPosts(w, url => ({ error: "unexpected " + url }));
  pageClock(w);
  (landing ? PUBLIC : SIGNED_IN).forEach(file => w.eval(read(S + file)));
  /** The browser says that it is ready. Its question is answered by `answer("accepted" | "dismissed")`; `broken`: it can't be asked. */
  w.ready = ({ broken = false } = {}) => {
    let answer; const event = new w.Event("beforeinstallprompt", { cancelable: true });
    event.userChoice = new Promise(resolve => { answer = outcome => resolve({ outcome }); });
    event.asked = 0;
    event.prompt = async () => { event.asked++; if (broken) throw new Error("not allowed"); };
    w.dispatchEvent(event);
    return Object.assign(event, { answer });
  };
  return w;
}
const $ = (w, s) => w.document.querySelector(s), card = w => $(w, "#installBanner"), there = w => !card(w).hidden;
const button = w => [["Download", "#installGet"], ["Show me how", "#installHow"]].filter(([, id]) => !$(w, id).hidden).map(([name, id]) => ($(w, id).textContent.trim() === name ? name : "?")).join();
const steps = w => ["iphone", "android"].filter(phone => !$(w, `[data-steps=${phone}]`).hidden).join();
const closed = w => w.localStorage.getItem("sp_install_closed");
const toasts = w => [...w.document.querySelectorAll(".toast:not(.leaving) .toast-text")].map(t => t.textContent);
const turns = async () => { for (let i = 0; i < 4; i++) await nextTurn(); };

(async () => {
  /* ===== who sees it ===== */
  for (const [name, browser, expected] of [
    ["Safari on an iPhone", { agent: IPHONE }, "Show me how"],
    ["Chrome on an iPhone", { agent: like(IOS, `${APPLE} CriOS/143.0.0.0 Mobile/15E148 Safari/604.1`) }, "Show me how"],
    ["Firefox on an Android phone", { agent: FIREFOX }, "Show me how"],
    ["a page inside Instagram on an iPhone", { agent: like(IOS, `${APPLE} Mobile/15E148 Instagram 410.0.0.29.70`) }, ""],
    ["the Google app on an iPhone", { agent: like(IOS, `${APPLE} GSA/390.0.0 Mobile/15E148 Safari/604.1`) }, ""],
    ["Chrome on an Android phone, which has it already or can't", {}, ""],
    ["Firefox on an Android tablet", { agent: like("Android 16; Tablet; rv:145.0", "Gecko/145.0 Firefox/145.0") }, ""],
    ["Safari on an iPad", { agent: like("Macintosh; Intel Mac OS X 10_15_7", `${APPLE} Version/18.2 Safari/605.1.15`) }, ""],
    ["Firefox on a computer", { agent: like("X11; Linux x86_64; rv:145.0", "Gecko/20100101 Firefox/145.0"), touch: 0 }, ""],
    ["a guest of the demo on an iPhone", { agent: IPHONE, prefs: { demo: true } }, ""],
    ["an iPhone on which they have closed it", { agent: IPHONE, storage: { ...ASKED, sp_install_closed: "1" } }, ""],
    ["Syllabix on the Home Screen of an iPhone", { agent: IPHONE, app: "standalone" }, ""],
    ["an iPhone, before the login", { agent: IPHONE, on: LANDING }, "Show me how"],
  ]) {
    const w = load({ storage: ASKED, ...browser }); await turns();
    const atOnce = there(w); w.pass(3999); const early = there(w); w.pass(1); await turns();
    ok(`${name}: ${expected || "nothing"}`, !atOnce && !early && there(w) === !!expected && (!expected || button(w) === expected) && !w.__errors.length, [atOnce, early, there(w), button(w), w.__errors]);
  }
  for (const [name, browser, expected] of [
    ["Chrome on an Android phone", {}, true], ["Samsung Internet", { agent: SAMSUNG }, true], ["Chrome on an Android phone, before the login", { on: LANDING }, true],
    ["Chrome on an Android tablet", { agent: like(PIXEL, `${KIT} Safari/537.36`) }, false], ["Chrome on a computer", { agent: like("Windows NT 10.0; Win64; x64", `${KIT} Safari/537.36`), touch: 0 }, false],
    ["a guest of the demo", { prefs: { demo: true } }, false], ["the app itself", { app: "window" }, false],
  ]) {
    const w = load(browser), event = w.ready(); await turns();
    ok(`${name} is ready: ${expected ? "Download" : "nothing, and the browser does what it always does"}`, there(w) === expected && event.defaultPrevented === expected && (!expected || button(w) === "Download") && !event.asked && !w.__errors.length, [there(w), event.defaultPrevented, w.__errors]);
  }

  /* ===== Download ===== */
  for (const outcome of ["accepted", "dismissed"]) {
    const w = load(), event = w.ready();
    $(w, "#installGet").click(); $(w, "#installGet").click(); await turns();
    ok("a press asks the browser's own question, once", event.asked === 1 && there(w) && !steps(w) && closed(w) === null, [event.asked, there(w), steps(w)]);
    event.answer(outcome); await turns();
    ok(`...${outcome}: that was their answer`, !there(w) && closed(w) === "1" && !w.__errors.length);
    const again = w.ready();
    ok("...and nobody asks again, not even the browser", !there(w) && again.defaultPrevented);
  }
  {
    const w = load(); w.ready({ broken: true }); $(w, "#installGet").click(); await turns();
    ok("if the browser can't ask after all, there are the steps", there(w) && steps(w) === "android" && button(w) === "" && !w.__errors.length, [steps(w), button(w), w.__errors]);
    const own = load(); own.ready(); own.dispatchEvent(new own.Event("appinstalled"));
    ok("installed from the browser's menu: the card goes", !there(own) && closed(own) === "1");
  }

  /* ===== Show me how ===== */
  for (const [name, agent, phone, least] of [["iPhone", IPHONE, "iphone", /^Tap Share .*Scroll down and choose “Add to Home Screen”\..*log in\.$/], ["Firefox", FIREFOX, "android", /^Open the menu.*“Add app to Home screen” or “Install”.*Open Syllabix from there\.$/]]) {
    const w = load({ agent, storage: ASKED }); w.pass(4000); $(w, "#installHow").click();
    const list = $(w, `[data-steps=${phone}]`), text = [...list.children].map(li => li.textContent.replace(/\s+/g, " ").trim()).join(" ");
    ok(`${name}: three steps for this phone, instead of the button`, steps(w) === phone && list.children.length === 3 && least.test(text) && button(w) === "" && w.document.activeElement === list, [steps(w), text, button(w)]);
    ok("...they stay until somebody closes them, but don't come back", there(w) && closed(w) === "1");
    $(w, "#installClose").click();
    ok("...and the focus isn't lost with them", !there(w) && w.document.activeElement === $(w, "main") && !w.__errors.length);
  }

  /* ===== closing it ===== */
  {
    const w = load({ agent: IPHONE, on: LANDING }); w.pass(4000); $(w, "#questions a").focus(); $(w, "#installClose").click();
    ok("one press closes it for good, and the focus stays where it was", !there(w) && closed(w) === "1" && w.document.activeElement === $(w, "#questions a"));
    const blocked = load({ agent: IPHONE, noStorage: true, on: LANDING }); blocked.pass(4000); const came = there(blocked); $(blocked, "#installClose").click();
    ok("...also in a browser that stores nothing", came && !there(blocked) && !blocked.__errors.length, blocked.__errors);
  }

  /* ===== one thing at a time ===== */
  for (const [name, begin, end, browser] of [
    ["the welcome steps", w => { $(w, "#workspace").dataset.onboarding = "required"; }, w => { $(w, "#workspace").dataset.onboarding = "done"; }],
    ["a window", w => $(w, "#workspace").setAttribute("inert", ""), w => $(w, "#workspace").removeAttribute("inert")],
    ["a drawer", w => $(w, "#railOpen").click(), w => w.SPShell.closeRail()],
    ["the tour", w => w.document.body.classList.add("driver-active"), w => w.document.body.classList.remove("driver-active")],
    ["the shortcuts", w => $(w, "#shortcuts").setAttribute("open", ""), w => $(w, "#shortcuts").removeAttribute("open")],
    ["a message", w => { w.__toast = w.SPToast.show("Deleted “Essay”.", { seconds: Infinity }); }, w => { $(w, ".toast").remove(); }],
    ["the first screen of the landing page", w => { w.scrollY = 767; }, w => { w.scrollY = 768; }, { on: LANDING }],
    ["another tab", w => Object.defineProperty(w.document, "hidden", { value: true, configurable: true }), w => Object.defineProperty(w.document, "hidden", { value: false, configurable: true })],
  ]) {
    const w = load({ storage: ASKED, ...browser }); begin(w); w.ready(); w.ready(); w.pass(3000); w.pass(3000);
    const waited = !there(w); end(w); w.pass(2999); const early = there(w); w.pass(1);
    ok(`${name} is in front: it waits`, waited && !early && there(w) && button(w) === "Download" && !w.__errors.length, [waited, early, there(w), w.__errors]);
  }
  {
    const w = load({ agent: IPHONE, scrolled: 0 }); w.pass(4000); await turns();
    ok("iPhone: the card, also at the top of the dashboard, and not also the question about reminders, which need the app", there(w) && !toasts(w).length && w.localStorage.getItem("sp_notify_asked") === null, toasts(w));
    const both = load(); both.ready(); both.pass(4000); await turns();
    ok("Android: the question about reminders waits for another time while the card is there", there(both) && !toasts(both).length && both.localStorage.getItem("sp_notify_asked") === null, toasts(both));
    const first = load({ agent: FIREFOX }); first.pass(4000); await turns(); first.pass(3000); const waits = !there(first) && toasts(first).length === 1;
    $(first, ".toast").remove(); first.pass(3000);
    ok("Firefox, which would show both at the same time: one after the other", waits && there(first), [waits, toasts(first)]);
    const app = load({ agent: IPHONE, app: "standalone" }); app.pass(4000); await turns();
    ok("in the app there is only the question", !there(app) && toasts(app).length === 1, toasts(app));
  }

  /* ===== the page makes room ===== */
  {
    const w = load(); w.ready(); const [[node, run]] = w.__watched; run();
    ok("the page gets as much longer as the card is high", node === card(w) && w.document.documentElement.style.getPropertyValue("--install-height") === "174px", w.document.documentElement.style.cssText);
  }

  /* ===== the app ===== */
  for (const [name, browser, expected] of [
    ["an iPhone's", { agent: IPHONE, app: "standalone" }, 1], ["any other", { app: "window" }, 1], ["on the page before the login", { app: "window", on: LANDING }, 1], ["on a computer", { agent: like("Windows NT 10.0", KIT), app: "window" }, 1],
    ["with a browser that says no", { app: "window", worker: async () => { throw new Error("no"); } }, 1], ["without service workers", { app: "window", without: ["serviceWorker"] }, 0], ["but not in a browser", { agent: IPHONE }, 0],
  ]) {
    const w = load(browser); w.pass(9000); await turns();
    ok(`the app, ${name}: ${expected ? "a page for when there is no connection" : "nothing to register"}`, w.__registered.join() === (expected ? "/service-worker.js" : "") && there(w) === (name === "but not in a browser") && !w.__errors.length, [w.__registered, w.__errors]);
  }

  /* ===== the bar of the phone, above the page ===== */
  {
    const colors = {}, w = load({ app: "window" }), bar = () => $(w, 'meta[name="theme-color"]').content;
    ok("there is one color for it", w.document.querySelectorAll('meta[name="theme-color"]').length === 1);
    for (const { id } of w.AppTheme.list) { w.AppTheme.set(id, { persist: false }); colors[id] = bar(); }
    const css = read(S + "hub.css"), canvas = Object.fromEntries(Object.keys(colors).map(id => [id, css.match(new RegExp(`\\[data-theme="${id}"\\][^{]*\\{[^}]*?--bg-canvas: ([^;]+);`))[1]]));
    ok("...the one of the page, in every theme", JSON.stringify(colors) === JSON.stringify(canvas) && Object.keys(colors).length === 4, [colors, canvas]);
  }

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.log("FAIL crashed  [" + String(e && e.stack || e).slice(0, 700) + "]"); process.exit(1); });
