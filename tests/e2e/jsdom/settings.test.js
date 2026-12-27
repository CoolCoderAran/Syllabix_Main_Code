/* The settings page: the real settings.js, theme.js, shell.js and toast.js in jsdom, on the real pages of a student with a password,
 * a Google calendar and a school feed that broke, of one who logs in with Google, and of one whose new address waits to be confirmed.
 * The server only answers when the test says so.
 *   pytest tests/e2e -k jsdom   (needs: npm ci --prefix tests/e2e)        */
const { JSDOM, VirtualConsole } = require("jsdom");
const fs = require("fs"), path = require("path");
const S = path.join(__dirname, "..", "..", "..", "static") + "/";
const OUT = (process.env.SYLLABIX_JSDOM_FIXTURES || path.join(__dirname, ".out")) + "/";
setTimeout(() => { console.log("WATCHDOG: hung"); process.exit(2); }, 60000).unref();
let pass = 0, fail = 0;
const ok = (n, c, x) => { c ? pass++ : fail++; console.log((c ? "PASS " : "FAIL ") + n + (!c && x !== undefined ? "  [" + JSON.stringify(x) + "]" : "")); };
const { heldPosts, pageClock, until, nextTurn } = require("./wait");
const read = (name) => fs.readFileSync(OUT + name, "utf8");
const API = JSON.parse(read("settings_api.json")), PAGES = { password: read("settings_page.html"), google: read("settings_google.html"), waits: read("settings_waits.html") };
const SCRIPTS = ["theme-boot.js", "theme.js", "prefs.js", "shell.js", "shortcuts.js", "toast.js", "notify.js", "chime.js", "settings.js"].map(f => fs.readFileSync(S + f, "utf8"));

/** saved: what this student has saved already. at: the address behind #. dark: how the device looks */
function load(page = "password", { saved = {}, at = "", dark = false } = {}) {
  const errors = [], vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message)); vc.on("error", e => errors.push(String(e)));
  const html = PAGES[page].replace(/<script src="[^"]*"><\/script>/g, "")
    .replace(/(<script type="application\/json" id="settings-data">)(.*?)(<\/script>)/s, (_all, a, json, z) => { const data = JSON.parse(json); Object.assign(data.settings, saved); return a + JSON.stringify(data) + z; })
    .replace(/(<script type="application\/json" id="app-prefs">)(.*?)(<\/script>)/s, (_all, a, json, z) => a + JSON.stringify({ ...JSON.parse(json), ...saved }) + z);
  const w = new JSDOM(html, { runScripts: "outside-only", url: "http://localhost/settings" + at, pretendToBeVisual: true, virtualConsole: vc }).window;
  w.__errors = errors;
  w.matchMedia = (q) => ({ matches: q.includes("color-scheme: light") ? !dark : true, addEventListener() {}, removeEventListener() {} });
  w.scrollTo = () => {};
  w.Notification = { permission: "default", requestPermission: async () => w.Notification.permission = w.__noNews ? "denied" : "granted" };
  w.HTMLMediaElement.prototype.play = function () { this.__plays = true; return w.__noSound ? Promise.reject(new Error("no sound")) : Promise.resolve(); };
  w.HTMLMediaElement.prototype.pause = function () { this.__plays = false; };
  w.Element.prototype.scrollIntoView = function () {};
  Object.assign(w.HTMLDialogElement.prototype, { showModal() { this.open = true; }, close(value) { this.open = false; if (value !== undefined) this.returnValue = value; this.dispatchEvent(new w.Event("close")); } });      // jsdom has none
  w.__asked = [];
  heldPosts(w, (url) => { w.__asked.push(url); return url === "/api/settings/usage" ? API.usage : url === "/api/calendar/connections" ? API.connections : url === "/api/notifications/devices" ? { devices: w.__devices || [] }
    : url === "/healthz" ? { status: "ok" } : url === "/api/settings" ? { settings: w.__now } : { error: "unexpected " + url }; });
  pageClock(w);
  SCRIPTS.forEach(code => w.eval(code));
  return w;
}
const $ = (w, s) => w.document.querySelector(s), $$ = (w, s) => [...w.document.querySelectorAll(s)];
const post = async (w) => { await until(() => w.__posts.length); return w.__posts.shift() || { url: "nothing was sent", body: { changes: {} }, answer() {}, cut() {} }; };
const settle = async (w) => { await nextTurn(); await until(() => !w.__loading); await nextTurn(); await nextTurn(); };
const type = (w, sel, text) => { const f = $(w, sel); f.value = text; f.dispatchEvent(new w.Event("input", { bubbles: true })); };
const pick = (from, keys) => Object.fromEntries(keys.map(k => [k, from[k]]));
const submit = (w, sel) => $(w, sel).dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
const toasts = (w) => $$(w, ".toast:not(.leaving)").map(t => t.querySelector(".toast-text").textContent);
const pill = (w, theme) => { $(w, "#themeBtn").click(); $(w, `[data-theme-choice="${theme}"]`).click(); };
const looks = (w) => [$(w, "#themeName").textContent, w.document.documentElement.dataset.theme, $(w, '#f-theme [aria-checked="true"]').dataset.value].join();
const unsaved = (w) => !$(w, "#saveTray").hidden;
const row = (w, key) => $(w, `[data-setting~="${key}"]`).closest(".s-row"), says = (w, key) => row(w, key).querySelector(".field-error").textContent;
const put = (w, key, value) => { const f = $(w, "#f-" + key); if (f.type === "checkbox") f.click(); else if (f.matches("[role=radiogroup]")) f.querySelector(`[data-value="${value}"]`).click(); else type(w, "#f-" + key, value); };
const holds = (w, key) => { const f = $(w, "#f-" + key); return f.type === "checkbox" ? f.checked : f.matches("[role=radiogroup]") ? f.querySelector("[aria-checked=true]").dataset.value : f.value; };
const open = (w) => $$(w, ".s-section:not([hidden])").map(s => s.dataset.section).join();
const visit = async (w, name) => { w.location.hash = name; w.dispatchEvent(new w.Event("hashchange")); await nextTurn(); };
const back = (w, key) => row(w, key).querySelector(".s-row-back");
const answer = (w, changes) => ({ success: true, settings: { ...API.settings, ...changes } });

(async () => {
  /* ===== the theme: the button at the top and the tiles are one thing ===== */
  {
    const w = load(); await settle(w);
    ok("the page opens in the student's theme, with nothing unsaved", looks(w) === "Calm Obsidian,obsidian,obsidian" && !unsaved(w), looks(w));
    pill(w, "glass");
    ok("the button at the top changes the tile as well", looks(w) === "Glassmorphism,glass,glass" && !unsaved(w), looks(w));
    (await post(w)).answer(answer(w, { theme: "glass" })); await settle(w);
    $(w, '#f-time_format [data-value="24h"]').click();
    ok("...and the page stays like that when something else is changed", looks(w) === "Glassmorphism,glass,glass" && unsaved(w), looks(w));
    $(w, "#discardBtn").click();
    $(w, '#f-theme [data-value="midnight"]').click();
    ok("a tile shows the theme at once, on the button too, and isn't saved yet", looks(w) === "Midnight Cyber,midnight,midnight" && unsaved(w) && !w.__posts.length, looks(w));
    $(w, "#discardBtn").click();
    ok("discarded: the one before it", looks(w) === "Glassmorphism,glass,glass" && !unsaved(w), looks(w));
    $(w, '#f-theme [data-value="modern"]').click(); $(w, "#saveBtn").click();
    let sent = await post(w);
    ok("saved with the button below", JSON.stringify(sent.body) === '{"changes":{"theme":"modern"}}', sent.body);
    sent.answer(answer(w, { theme: "modern" })); await settle(w);
    pill(w, "glass");
    sent = await post(w);
    ok("...after which the button at the top still saves the one from before", sent.body.changes.theme === "glass", sent.body);
    for (const t of ["midnight", "obsidian", "modern", "obsidian"]) pill(w, t);
    ok("several quick choices: one request at a time", !w.__posts.length);
    sent.answer(answer(w, { theme: "glass" })); sent = await post(w);
    ok("...and then the last one", sent.body.changes.theme === "obsidian" && looks(w) === "Calm Obsidian,obsidian,obsidian", [sent.body, looks(w)]);
    sent.answer(answer(w, { theme: "obsidian" })); await settle(w);
    ok("...which stays", !w.__posts.length && looks(w) === "Calm Obsidian,obsidian,obsidian", looks(w));
    pill(w, "glass"); (await post(w)).cut(); await settle(w); pill(w, "modern");
    ok("one that couldn't be saved doesn't stop the next", (await post(w)).body.changes.theme === "modern" && looks(w) === "Modern Light,modern,modern");
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== a new address ===== */
  {
    const w = load(), box = () => $(w, "#addressDialog").open, field = "#address-password"; await settle(w);
    type(w, "#f-display_name", "Maya R."); $(w, "#saveBtn").click();
    let sent = await post(w);
    ok("other settings need no password", !box() && !("password" in sent.body) && sent.body.changes.display_name === "Maya R.");
    sent.answer(answer(w, { display_name: "Maya R." })); await settle(w);
    type(w, "#f-email", ` ${API.saved.settings.email} `); $(w, "#saveBtn").click();
    sent = await post(w);
    ok("a new address is sent without its spaces", !box() && sent.body.changes.email === API.saved.settings.email && !("password" in sent.body), sent.body);
    sent.answer(API.asked, 403); await until(box);
    ok("...and the server wants the password first", box() && $(w, "#addressNew").textContent === API.saved.settings.email && $(w, '[data-error-for="email_password"]').hidden && toasts(w).join() === "Setting saved.", toasts(w));
    submit(w, "#addressForm"); await nextTurn();
    ok("...an empty one isn't sent", box() && !w.__posts.length && $(w, '[data-error-for="email_password"]').textContent === "Enter your password.");
    $(w, "#addressCancel").click();
    ok("...cancel keeps what was typed", !box() && unsaved(w) && $(w, "#f-email").value.trim() === API.saved.settings.email);
    $(w, "#saveBtn").click(); (await post(w)).answer(API.asked, 403); await until(box); type(w, field, "nope"); submit(w, "#addressForm");
    sent = await post(w);
    ok("...it goes along with the address", sent.body.password === "nope" && sent.body.changes.email === API.saved.settings.email, sent.body);
    sent.answer(API.wrong, 403); await settle(w);
    ok("a wrong one: the window stays open and says so", box() && $(w, '[data-error-for="email_password"]').textContent === "That’s not your password." && toasts(w).join() === "Setting saved.", toasts(w));
    type(w, field, "right"); submit(w, "#addressForm");
    (await post(w)).answer({ ...API.saved, settings: { ...API.saved.settings, display_name: "Maya R." } }); await settle(w);
    ok("the right one: saved, and the page shows the new address everywhere", !box() && !unsaved(w) && $(w, "#loggedInAs").textContent === API.saved.settings.email && $(w, "#newAddress").hidden);
    ok("...and says what comes next", toasts(w).pop() === `Your address is ${API.saved.settings.email} now. Open the link we’ve sent there to confirm it.`, toasts(w));
    ok("...without an Undo: the mail is on its way", !$$(w, ".toast:not(.leaving)").pop().querySelector(".toast-action"));
    type(w, "#f-email", "taken@example.com"); $(w, "#saveBtn").click(); (await post(w)).answer(API.asked, 403); await until(box); type(w, field, "right"); submit(w, "#addressForm");
    (await post(w)).answer({ error: "Some settings need attention.", fields: { email: "That email is already used by another account." } }, 400); await settle(w);
    ok("an address somebody else has: it says so at the field", !box() && says(w, "email") === "That email is already used by another account." && unsaved(w), says(w, "email"));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load("waits"), { email: old, new_email: next } = API.waits.settings, line = () => !$(w, "#newAddress").hidden && $(w, "#newAddressIs").textContent; await settle(w);
    ok("a new address that waits: the field has the one that counts, and below it stands what is missing", line() === next && $(w, "#f-email").value === old && $(w, "#loggedInAs").textContent === old && !unsaved(w), [line(), $(w, "#f-email").value]);
    ok("...as the banner says at the top, with a button to send the link again", $(w, "#spvb .spvb-msg").textContent.includes(`We’ve sent a link to ${next}. Until you open it, ${old} stays your address.`), $(w, "#spvb .spvb-msg").textContent);
    $(w, "#keepAddress").click(); (await post(w)).cut(); await settle(w);
    ok("“Keep the old one” without a connection: it still waits", line() === next && !$(w, "#spvb").hidden && toasts(w).length === 1, toasts(w));
    $(w, "#keepAddress").click(); let sent = await post(w);
    ok("...it asks for the old address, and no password", JSON.stringify(sent.body) === JSON.stringify({ changes: { email: old } }), sent.body);
    sent.answer(API.stays); await settle(w);
    ok("...then nothing waits any more, at the top neither", line() === false && $(w, "#spvb").hidden && toasts(w).pop() === `Your address stays ${old}.`, toasts(w));
    type(w, "#f-email", next); $(w, "#saveBtn").click(); (await post(w)).answer(API.asked, 403); await until(() => $(w, "#addressDialog").open);
    ok("the window for the password says that a link is on its way first", /^We’ll send a link to \S+\. Once you’ve opened it/.test($(w, "#addressForm p").textContent) && $(w, "#addressSubmit").textContent === "Send the link", $(w, "#addressForm p").textContent);
    type(w, "#address-password", "right"); submit(w, "#addressForm"); (await post(w)).answer(API.waits); await settle(w);
    ok("...and afterwards the page says the same, and still shows the old one", line() === next && $(w, "#f-email").value === old && !unsaved(w) && toasts(w).pop() === `Open the link we’ve sent to ${next}. Then that’s your address.`, [line(), toasts(w)]);
    type(w, "#f-email", next); $(w, "#saveBtn").click(); (await post(w)).answer({ ...API.waits, confirmation_sent: false }); await settle(w);
    ok("...also if no mail could go out just now", toasts(w).pop() === `Confirm ${next}, and it’s your address: the top of the next page has a link for that.`, toasts(w));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load("waits"), { email: old, new_email: next } = API.waits.settings, comeBack = async () => { w.document.dispatchEvent(new w.Event("visibilitychange")); await settle(w); await settle(w); }; await settle(w);
    type(w, "#f-display_name", "Typed"); w.__now = API.waits.settings; await comeBack();
    ok("somebody who comes back before the link was opened finds the same", !$(w, "#newAddress").hidden && $(w, "#f-email").value === old && w.__asked.includes("/api/settings"), w.__asked);
    w.__now = { ...API.waits.settings, email: next, new_email: "", time_format: "24h" }; await comeBack();
    ok("...and afterwards the new address, also at the top", $(w, "#newAddress").hidden && $(w, "#spvb").hidden && $(w, "#f-email").value === next && $(w, "#loggedInAs").textContent === next, $(w, "#f-email").value);
    ok("...with nothing to save but what was typed here", $(w, "#saveTrayText").textContent === "1 unsaved change" && $(w, "#f-display_name").value === "Typed" && holds(w, "time_format") === "24h", $(w, "#saveTrayText").textContent);
    w.__asked.length = 0; await comeBack();
    ok("...from then on nobody asks any more", !w.__asked.includes("/api/settings") && !w.__errors.length, [w.__asked, w.__errors]);
  }
  {
    const w = load("google"); await settle(w);
    ok("without a password there is nothing to type, but a way to one", !$(w, "input#f-email") && /set a password first/.test($(w, '[data-row="email"]').textContent) && !!$(w, '[data-row="email"] a[href="/forgot-password"]') && $(w, "#passwordForm").hidden);
    ok("...and the page works", !w.__errors.length, w.__errors);
  }

  /* ===== the rest ===== */
  {
    const w = load(); await settle(w);
    type(w, "#pw-new", "éÀ٣ prüfung-lang");
    ok("the password check knows letters and digits of every alphabet, as the server does", $$(w, "#pwRules li").every(li => li.classList.contains("met")), $$(w, "#pwRules li.met").map(li => li.dataset.rule));
    type(w, "#pw-new", "Passwordé123");
    ok("...and an “é” is no symbol", $$(w, "#pwRules li:not(.met)").map(li => li.dataset.rule).join() === "symbol");
    ok("Google Calendar says when it was synced", $(w, "#gcalPill").textContent === "Connected" && /^Synced [A-Z][a-z]{2} \d+, \d+:\d\d (AM|PM)$/.test($(w, "#gcalDetail").textContent) && !$(w, "#gcalSync").hidden, $(w, "#gcalDetail").textContent);
    { const synced = API.connections.connections[0].last_synced_at; API.connections.connections[0].last_synced_at = "2026-01-05T15:30:00Z";
      const w = load("password", { saved: { timezone: "Asia/Tokyo", time_format: "24h", member_since: "2026-01-05T15:30:00Z" } }); w.__devices = [{ id: 1, name: "Safari on iPhone", created_at: "2026-01-05T15:30:00Z", last_ok_at: null, failing: false, here: false }]; w.document.dispatchEvent(new w.CustomEvent("notify:change")); await settle(w);
      ok("...by the student's own clock and calendar, wherever this device is", [$(w, "#gcalDetail").textContent, $(w, "#memberSince").textContent, $(w, "#deviceList span").textContent].join(" | ") === "Synced Jan 6, 00:30 | January 6, 2026 | Turned on Jan 6",
        [$(w, "#gcalDetail").textContent, $(w, "#memberSince").textContent, $(w, "#deviceList").textContent]);
      API.connections.connections[0].last_synced_at = synced; }
    { const w = load(); await settle(w); put(w, "display_name", "zoë Miller"); $(w, "#saveBtn").click(); (await post(w)).answer(answer(w, { display_name: "zoë Miller" })); await settle(w);
      ok("a new name is in the side bar at once", $(w, ".rail-account-name").textContent === "zoë Miller" && $(w, ".rail-account .avatar").textContent === "Z", $(w, ".rail-account").textContent);
      put(w, "display_name", ""); $(w, "#saveBtn").click(); (await post(w)).answer(answer(w, { display_name: "" })); await settle(w);
      ok("...and without one the account's own is", $(w, ".rail-account-name").textContent === API.settings.username, $(w, ".rail-account").textContent); }
    ok("the picture of a focus cycle has plain numbers, with their unit for the mouse", $$(w, "#cycleStrip .seg").slice(0, 2).map(s => [s.textContent, s.title].join("|")).join() === "25|25 min,|5 min" && !/\dm\b/.test($(w, "#cycleStrip").textContent), $(w, "#cycleStrip").textContent);
    ok("the other calendars are listed, with what is wrong with them", $$(w, "#otherCalendars li").map(li => li.textContent).join() === "Canvas" + API.feed_error && $(w, "#otherCalendars li").classList.contains("is-off"), $(w, "#otherCalendars").textContent);
    ok("the use of the day", $(w, "#aiUsageText").textContent === "0 of 50 requests used today. You get new ones at midnight.");
    const meter = async (seconds) => { Object.assign(API.usage, { voice_seconds_used: seconds, voice_renews: "February 1" }); const w = load(); await settle(w); const m = $(w, "#voiceMeter"); return [$(w, "#voiceUsageText").textContent, m.getAttribute("aria-valuenow"), $(w, "#voiceMeter span").style.width, m.className].join(" | "); };
    ok("what was spoken this month, at the very bottom of Syllabix AI", (await meter(725)) === "13 of 60 min used. You get a new hour on February 1. | 20 | 20% | meter" && $$(w, '[data-section="ai"] .s-row').pop().dataset.row === "voice_usage", await meter(725));
    ok("...nothing yet", (await meter(0)).startsWith("0 of 60 min used."));
    ok("...nearly all, and all of it", / 90 .*is-high$/.test(await meter(3240)) && /^60 of 60 .* 100 .*is-full$/.test(await meter(3600)), [await meter(3240), await meter(3600)]);
    const google = load("google"); await settle(google);
    ok("...only where there is a microphone", !$(google, "#voiceMeter") && /^0 of 50/.test($(google, "#aiUsageText").textContent) && !google.__errors.length, google.__errors);
    const { usage } = API; delete API.usage;
    const down = load(); await settle(down); API.usage = usage;
    ok("...if it can't be shown, it says so", $(down, "#voiceUsageText").textContent === "That can’t be shown right now." && $(down, "#aiUsageText").textContent === "That can’t be shown right now.", $(down, "#voiceUsageText").textContent);
    for (const [what, removed, says] of [["completed-tasks", 3, "3 tasks deleted."], ["achievements", 1, "1 badge deleted."], ["chat-history", 0, "There was nothing to delete."]]) {
      $(w, `[data-clear="${what}"]`).click(); $(w, "#confirmDialog").close("ok");
      const sent = await post(w); sent.answer({ success: true, removed }); await until(() => toasts(w).includes(says));
      ok(`cleared: “${says}”`, sent.url === "/api/settings/data/" + what && toasts(w).includes(says), toasts(w));
    }
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== a tab that has been logged out ===== */
  {
    const w = load(); await settle(w);
    type(w, "#f-display_name", "Maya R."); $(w, "#saveBtn").click();
    (await post(w)).answer({ error: "This page is out of date. Reload it, then try again.", code: "CSRF_FAILED" }, 403, { "X-Page-Outdated": "1" });
    await until(() => toasts(w).length > 1);
    const says = "You’ve logged out or in again since you opened this page. Reload it to go on.";
    ok("says what has happened, with a button that helps", toasts(w).includes(says) && $$(w, ".toast-action").map(b => b.textContent).join() === "Reload", toasts(w));
    ok("...and keeps what was typed", $(w, "#f-display_name").value === "Maya R." && unsaved(w));
    w.pass(60000);
    ok("...it stays until it is used", toasts(w).join() === says, toasts(w));
    $(w, "#saveBtn").click(); (await post(w)).answer({ error: "Again." }, 403, { "X-Page-Outdated": "1" }); await until(() => toasts(w).includes("Again."));
    ok("...and comes only once", toasts(w).filter(t => t === says).length === 1);
  }

  /* ===== one section at a time ===== */
  {
    const w = load(); await settle(w);
    const names = $$(w, "[data-nav]").map(a => a.dataset.nav);
    ok("without an address: the first section, and on a phone the list", open(w) === "profile" && $(w, "#settingsShell").dataset.open === "" && w.document.title === "Settings — Syllabix", open(w));
    for (const name of names) {
      await visit(w, "#" + name);
      const title = $(w, `[data-section="${name}"] h2`);
      ok(`#${name} opens its section and nothing else`, open(w) === name && $(w, "[data-nav][aria-current=true]").dataset.nav === name && w.document.title === title.textContent + " · Settings — Syllabix" && w.document.activeElement === title, [open(w), w.document.title]);
    }
    await visit(w, "");
    ok("back to the list", $(w, "#settingsShell").dataset.open === "");
    await visit(w, "#%E0%A4%A");
    ok("an address that is none does no harm", open(w) === "profile");
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    let w = load("password", { at: "#extend_mins" }); await settle(w);
    ok("the address of a setting: its section is open, and its fold", open(w) === "focus" && row(w, "extend_mins").closest("details").open && w.document.activeElement.id === "f-extend_mins" && w.location.hash === "#focus", [open(w), w.location.hash]);
    w = load("password", { at: "#dashboard_show_streak" }); await settle(w);
    ok("...also for one that shares its row", open(w) === "dashboard");
  }

  /* ===== every control: read, saved, and back ===== */
  {
    const w = load(); await settle(w);
    const { settings, defaults } = JSON.parse($(w, "#settings-data").textContent), other = {};
    ok("a new account has changed nothing", $(w, "#changedCount").textContent === "0" && $(w, "#onlyChanged").disabled && $$(w, ".s-row-back:not([hidden])").length === 0 && !unsaved(w), $(w, "#changedCount").textContent);
    /* What a switch locks can't be changed once it is off, so those that lock something come last, and the one that locks them all at the very end. */
    const locks = key => key === "notify" ? 2 : $$(w, `[data-lock~="${key}"]`).length ? 1 : 0;
    for (const key of Object.keys(defaults).sort((a, b) => locks(a) - locks(b))) {
      if (["work_days", "day_hours", "ai_keep_days", "notify_muted"].includes(key)) continue;           // (they are looked at below)
      const f = $(w, "#f-" + key), now = holds(w, key);
      const choices = f.matches("select") ? [...f.options].map(o => o.value) : f.matches("[role=radiogroup]") ? [...f.querySelectorAll("[role=radio]")].map(b => b.dataset.value) : null;
      const next = choices ? choices.find(c => c !== now) : f.type === "time" ? "13:15" : f.type === "date" ? "2027-01-11" : ["number", "range"].includes(f.type) ? String(Number(f.min) + (Number(now) === Number(f.min) ? Number(f.step) : 0)) : "Something else";
      put(w, key, next); await nextTurn();
      other[key] = f.type === "checkbox" ? !settings[key] : typeof settings[key] === "number" ? Number(next) : next;
    }
    const total = Object.keys(other).length, rows = new Set(Object.keys(other).map(key => row(w, key))).size, counted = () => $(w, "#changedCount").textContent;
    ok("every one can be changed", $(w, "#saveTrayText").textContent === `${total} unsaved changes` && counted() === String(rows) && total > 85 && rows > 60, [$(w, "#saveTrayText").textContent, counted()]);
    $(w, "#onlyChanged").click();
    ok("...the list of them has as many as the button says", $(w, "#searchStatus").textContent === `${rows} changed settings`, [$(w, "#searchStatus").textContent, counted()]);
    $(w, "#onlyChanged").click();
    ok("...each says that it isn't saved, and has a way back", $$(w, ".s-row.is-dirty").length === $$(w, ".s-row-back:not([hidden])").length && $$(w, "[data-nav] .dirty-dot:not([hidden])").length === 9, [$$(w, ".s-row.is-dirty").length, $$(w, ".s-row-back:not([hidden])").length, $$(w, "[data-nav] .dirty-dot:not([hidden])").length]);
    $(w, "#saveBtn").click();
    let sent = await post(w);
    ok("...and all of them are sent, as what they are", JSON.stringify(Object.entries(sent.body.changes).sort()) === JSON.stringify(Object.entries(other).sort()), Object.entries(sent.body.changes).filter(([k, v]) => other[k] !== v));
    ok("...while it says so", $(w, "#saveBtn").disabled && $(w, "#saveBtn").textContent === "Saving…");
    sent.answer(answer(w, other)); await until(() => toasts(w).includes(`${total} settings saved.`));
    ok("saved: nothing is left to save, and they all count as changed", !unsaved(w) && counted() === String(rows) && toasts(w).join() === `${total} settings saved.`, toasts(w));
    ok("...the other pages of this tab know it at once", w.APP_PREFS.calendar_view === other.calendar_view && w.APP_PREFS.message_seconds === other.message_seconds && !("ai_about" in w.APP_PREFS));
    $$(w, ".toast-action").find(b => b.textContent === "Undo").click();
    sent = await post(w);
    ok("Undo sends what was there before", JSON.stringify(Object.entries(sent.body.changes).sort()) === JSON.stringify(Object.entries(pick(settings, Object.keys(other))).sort()), sent.body.changes);
    sent.answer(answer(w, {})); await until(() => toasts(w).includes("Undone."));
    ok("...and it is as it was", $(w, "#changedCount").textContent === "0" && !unsaved(w) && Object.keys(other).every(k => String(holds(w, k)) === String(settings[k])), Object.keys(other).filter(k => String(holds(w, k)) !== String(settings[k])));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load(); await settle(w);
    put(w, "extend_mins", "10"); $(w, "#saveBtn").click();
    const sent = await post(w); put(w, "extend_mins", "12"); put(w, "late_days", "5");
    sent.answer(answer(w, { extend_mins: 10 })); await settle(w);
    ok("what is typed while it saves is kept", holds(w, "extend_mins") === "12" && holds(w, "late_days") === "5" && $(w, "#saveTrayText").textContent === "2 unsaved changes", [holds(w, "extend_mins"), $(w, "#saveTrayText").textContent]);
    $(w, "#discardBtn").click();
    ok("discard goes back to what is saved", holds(w, "extend_mins") === "10" && holds(w, "late_days") === "3" && !unsaved(w) && toasts(w).includes("Changes discarded."));
  }

  /* ===== back to the default ===== */
  {
    const w = load("password", { saved: { default_focus_mins: 50, work_start: "06:00", theme: "glass", typeface: "device", sound_enabled: false, day_hours: { 5: ["10:00", "18:00"] }, review_target: 95, ai_language: "es", deepwork_mins: 80, focus_sound: "rain", rest_start: "18:00", rest_end: "19:00" }, at: "#focus" }); await settle(w);
    const label = (key) => back(w, key).title;
    ok("the way back says where to", [label("default_focus_mins"), label("work_start"), label("theme"), label("typeface"), label("sound_enabled"), label("review_target"), label("ai_language"), label("deepwork_mins"), label("rest_start"), label("day_hours")].join("; ") ===
      "Back to 25 min; Back to 8:00 AM to 10:00 PM; Back to Calm Obsidian; Back to Syllabix; Back to on; Back to 90%; Back to The one I write in; Back to 90 min focus, 15 min break; Back to none; Back to how it was at first",
      [label("default_focus_mins"), label("work_start"), label("theme"), label("typeface"), label("sound_enabled"), label("review_target"), label("ai_language"), label("deepwork_mins"), label("rest_start"), label("day_hours")]);
    ok("...to a screen reader with the name of the setting", back(w, "default_focus_mins").getAttribute("aria-label") === "Focus length: Back to 25 min");
    back(w, "default_focus_mins").click();
    ok("one goes back, and the focus stays there", holds(w, "default_focus_mins") === "25" && unsaved(w) && back(w, "default_focus_mins").hidden && w.document.activeElement.id === "f-default_focus_mins", w.document.activeElement.id);
    $(w, '[data-restore="focus"]').click();
    ok("a section goes back, the others stay", holds(w, "deepwork_mins") === "90" && holds(w, "sound_enabled") === true && holds(w, "work_start") === "06:00" && $(w, '[data-restore="focus"]').disabled, holds(w, "work_start"));
    ok("...and says what it did", toasts(w).pop() === "3 settings went back to how they were at first. Save to keep that.", toasts(w));
    $(w, '[data-restore="all"]').click();
    ok("all of them", $(w, "#changedCount").textContent === "0" && holds(w, "theme") === "obsidian" && $(w, '[data-day="5"] select').value === "usual" && $(w, '[data-restore="all"]').disabled);
    $(w, "#saveBtn").click();
    const sent = (await post(w)).body.changes;
    ok("...is saved like everything else", Object.keys(sent).length === 12 && JSON.stringify(sent.day_hours) === "{}" && !("display_name" in sent), sent);
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== mistakes ===== */
  {
    const w = load("password", { at: "#planner" }); await settle(w);
    put(w, "deepwork_mins", ""); put(w, "late_days", "99"); put(w, "default_subject", "Bio");
    $(w, "#saveBtn").click();
    const sent = await post(w);
    ok("an empty number is sent as nothing, and the server says what is wrong", sent.body.changes.deepwork_mins === "" && sent.body.changes.late_days === 99);
    sent.answer({ error: "Some settings need attention.", fields: { deepwork_mins: "Enter a whole number.", late_days: "Enter a number from 1 to 30." } }, 400); await settle(w);
    ok("...at the settings, the first of them in sight", says(w, "late_days") === "Enter a number from 1 to 30." && says(w, "deepwork_mins") === "Enter a whole number." && open(w) === "planner" && w.document.activeElement.id === "f-late_days" && $(w, "#f-late_days").getAttribute("aria-invalid") === "true", [open(w), w.document.activeElement.id]);
    ok("...and nothing is lost", $(w, "#saveTrayText").textContent === "3 unsaved changes" && toasts(w).pop() === "Some settings need attention.");
    put(w, "late_days", "9");
    ok("the message goes with the next change", says(w, "late_days") === "" && !$(w, "#f-late_days").hasAttribute("aria-invalid"));
    $(w, "#saveBtn").click(); (await post(w)).answer({ error: "Some settings need attention.", fields: { deepwork_mins: "Enter a whole number." } }, 400); await settle(w);
    ok("one in another section and in a fold: both open", open(w) === "focus" && row(w, "deepwork_mins").closest("details").open && w.location.hash === "#focus", open(w));
    put(w, "sound_enabled"); put(w, "chime_times", "77");
    ok("a setting that doesn't count now is out of the way", row(w, "chime_times").classList.contains("is-idle"));
    $(w, "#saveBtn").click(); (await post(w)).answer({ error: "Some settings need attention.", fields: { chime_times: "Enter a number from 1 to 5." } }, 400); await settle(w);
    ok("...but comes back with its mistake", row(w, "chime_times").classList.contains("has-error"));
    $(w, "#saveBtn").click(); (await post(w)).cut(); await settle(w);
    ok("no connection: everything stays as it is", unsaved(w) && toasts(w).pop() === "Syllabix can’t be reached. Check your connection.");
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== the study week ===== */
  {
    const w = load(); await settle(w);
    const day = (n) => $(w, `[data-day="${n}"]`), kind = (n, value) => { const s = day(n).querySelector("select"); s.value = value; s.dispatchEvent(new w.Event("input", { bubbles: true })); };
    const time = (n, i, value) => { const f = day(n).querySelectorAll("input")[i]; f.value = value; f.dispatchEvent(new w.Event("input", { bubbles: true })); };
    const bars = (n) => [...day(n).querySelectorAll(".week-bar i:not(.is-best)")].map(b => [parseFloat(b.style.left) * 14.4, parseFloat(b.style.width) * 14.4].map(Math.round).join("+")).join();
    const best = (n) => [...day(n).querySelectorAll(".week-bar .is-best")].map(b => [parseFloat(b.style.left) * 14.4, parseFloat(b.style.width) * 14.4].map(Math.round).join("+")).join();
    ok("every day has the usual hours", day(0).querySelector(".week-hours").textContent === "8:00 AM to 10:00 PM" && bars(0) === "480+840" && best(0) === "540+180" && $(w, "#weekSummary").textContent === "98 h a week to plan in, and never more than 4 h of it a day.", [bars(0), best(0), $(w, "#weekSummary").textContent]);
    kind(6, "none");
    ok("a day without study", bars(6) === "" && day(6).querySelector(".week-hours").textContent === "Free" && /^84 h/.test($(w, "#weekSummary").textContent), $(w, "#weekSummary").textContent);
    kind(5, "own");
    ok("a day with its own hours starts with the usual ones", [...day(5).querySelectorAll("input")].map(f => f.value).join() === "08:00,22:00" && day(5).dataset.kind === "own");
    time(5, 0, "10:00"); time(5, 1, "14:00");
    ok("...and shows what is typed", bars(5) === "600+240" && best(5) === "600+120", [bars(5), best(5)]);
    put(w, "rest_start", "12:00"); put(w, "rest_end", "13:00");
    ok("the free time is cut out of every day", bars(0) === "480+240,780+540" && bars(5) === "600+120,780+60", [bars(0), bars(5)]);
    $(w, "#saveBtn").click();
    const sent = await post(w);
    ok("both halves of the week are sent", sent.body.changes.work_days === "0,1,2,3,4,5" && JSON.stringify(sent.body.changes.day_hours) === '{"5":["10:00","14:00"]}', sent.body.changes);
    sent.answer({ error: "Some settings need attention.", fields: { day_hours: "Saturday: Finish time must be after the start time." } }, 400); await settle(w);
    ok("a mistake in it is said below it", says(w, "day_hours") === "Saturday: Finish time must be after the start time." && w.document.activeElement.closest("[data-day]") !== null);
    kind(5, "usual"); kind(5, "own");
    ok("its hours come back when it gets its own again", [...day(5).querySelectorAll("input")].map(f => f.value).join() === "10:00,14:00");
    back(w, "day_hours").click();
    ok("the whole week goes back at once", bars(6) === "480+240,780+540" && day(5).dataset.kind === "usual");
    $$(w, "[data-preset]").find(b => b.textContent === "After school").click();
    ok("a preset fills several at once", holds(w, "work_start") === "15:30" && bars(0) === "930+360" && bars(6) === "600+120,780+300" && day(6).dataset.kind === "own", [bars(0), bars(6)]);
    put(w, "time_format", "24h");
    ok("times are in the chosen format", day(0).querySelector(".week-hours").textContent === "15:30 to 21:30" && $$(w, "#weekScale span").map(s => s.textContent).join() === "0,6,12,18,24", $$(w, "#weekScale span").map(s => s.textContent));
    for (let n = 0; n < 7; n++) kind(n, "none");
    ok("nothing left: it says so", $(w, "#weekSummary").textContent === "There is no time left to plan study in.");
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== search, and what the student has changed ===== */
  {
    const w = load("password", { saved: { late_days: 7, focus_checkin: false, deepwork_mins: 80 } }); await settle(w);
    const rows = () => $$(w, ".s-section:not([hidden]) .s-row:not([hidden])").filter(r => !r.closest("[hidden]")).map(r => r.dataset.row), status = () => $(w, "#searchStatus").hidden ? "" : $(w, "#searchStatus").textContent;
    type(w, "#settingsSearch", "  Chime ");
    ok("the search finds a setting by a word", rows().join() === "sound_enabled,sound_volume,chime_times" && status() === "3 settings for “Chime”", [rows(), status()]);
    ok("...with its group and section, and no others", open(w) === "focus" && $$(w, ".s-group:not([hidden])").length === 1 && $$(w, "[data-nav]:not(.is-hidden)").map(a => a.dataset.nav).join() === "focus");
    type(w, "#settingsSearch", "gray");
    ok("...or by a word that isn't on the page", rows().join() === "accent", rows());
    type(w, "#settingsSearch", "quick burst");
    ok("...also in a fold", rows().join() === "focus_timer,quickburst_mins" && $(w, "details").open, rows());
    type(w, "#settingsSearch", "calendar");
    ok("the name of a section finds all of it", ["calendar_view", "event_minutes", "google"].every(r => rows().includes(r)));
    type(w, "#settingsSearch", "qwertz");
    ok("nothing found: it says so", rows().length === 0 && status() === "Nothing matches “qwertz”. Try a broader word like “timer” or “password”.", status());
    $(w, "#settingsSearch").dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    ok("Esc ends the search", open(w) === "profile" && status() === "" && $(w, "#settingsSearch").value === "" && !$(w, "details").open);
    $(w, "#onlyChanged").click();
    ok("only what the student has changed", rows().join() === "late_days,focus_checkin,deepwork_mins" && status() === "3 changed settings" && open(w) === "planner,focus", [rows(), status()]);
    type(w, "#settingsSearch", "deep");
    ok("...and in that a word", rows().join() === "deepwork_mins" && status() === "1 changed setting for “deep”", [rows(), status()]);
    type(w, "#settingsSearch", "newsletter");
    ok("...or nothing", rows().length === 0 && status() === "Nothing for “newsletter” is changed.", status());
    $(w, '[data-nav="focus"]').click(); await visit(w, "#focus");
    ok("a section of the list ends both", open(w) === "focus" && $(w, "#onlyChanged").getAttribute("aria-pressed") === "false" && status() === "");
    ok("a fold says how many are changed in it", $(w, ".fold-count").textContent === "1 changed" && !$(w, ".fold-count").hidden);
    w.document.body.dispatchEvent(new w.KeyboardEvent("keydown", { key: "/", bubbles: true, cancelable: true }));
    ok("/ goes to the search", w.document.activeElement.id === "settingsSearch");
    put(w, "late_days", "4"); w.document.dispatchEvent(new w.KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true, cancelable: true }));
    ok("Ctrl S saves", (await post(w)).body.changes.late_days === 4);
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== the look, before it is saved ===== */
  {
    const w = load("password", { dark: true }), html = w.document.documentElement; await settle(w);
    put(w, "theme", "auto"); put(w, "night_theme", "midnight");
    ok("“Like my device” shows what that is now", html.dataset.theme === "midnight" && !row(w, "night_theme").classList.contains("is-idle"), html.dataset.theme);
    put(w, "accent", "pink"); put(w, "typeface", "readable"); put(w, "interface_size", "large"); put(w, "high_contrast"); put(w, "reduce_motion"); put(w, "keyboard_shortcuts");
    ok("everything else, too", [html.dataset.accent, html.dataset.typeface, html.dataset.interfaceSize, html.dataset.highContrast, html.dataset.reduceMotion, html.dataset.keyboardShortcuts].join() === "pink,readable,large,true,true,false" && !w.__posts.length);
    $(w, "#discardBtn").click();
    ok("discarded: as before", html.dataset.theme === "obsidian" && [html.dataset.accent, html.dataset.typeface, html.dataset.interfaceSize, html.dataset.highContrast].join() === "theme,syllabix,default,false" && row(w, "night_theme").classList.contains("is-idle"));
    const day = load("password", { saved: { theme: "auto" } }); await settle(day);
    ok("by day it is Modern Light", day.document.documentElement.dataset.theme === "modern" && $(day, "#themeName").textContent === "Modern Light", day.document.documentElement.dataset.theme);
  }

  /* ===== sounds, messages, chats ===== */

  /* ===== notifications ===== */
  {
    const w = load("password", { at: "#notifications" }); await settle(w);
    const off = key => $(w, "#f-" + key).disabled, lockedRows = () => $$(w, ".s-row.is-locked").map(r => r.dataset.row);
    ok("everything is on at first, and nothing is locked", ["notify", "notify_due_tomorrow", "notify_events", "quiet_hours", "notify_details"].every(k => holds(w, k)) && !lockedRows().length && !off("due_tomorrow_at"));
    put(w, "notify_due_tomorrow");
    ok("a kind that is off locks its time, and nothing else", off("due_tomorrow_at") && !off("notify_due_tomorrow") && !off("due_soon_minutes") && !lockedRows().length);
    put(w, "notify_events");
    ok("...events also what depends on them", off("events_minutes") && off("notify_connected") && lockedRows().join() === "notify_connected", lockedRows());
    put(w, "notify");
    const all = $$(w, '[data-section="notifications"] input, [data-section="notifications"] select');
    ok("with all of them off everything is locked, but can be read", all.filter(el => !el.disabled).map(el => el.id).join() === "f-notify" && lockedRows().length === 15 && holds(w, "notify_blocks"), [all.filter(el => !el.disabled).map(el => el.id), lockedRows().length]);
    put(w, "notify_blocks");
    ok("...a click does nothing then", holds(w, "notify_blocks"));
    put(w, "notify");
    ok("on again: only the two that were off are off", !off("notify_blocks") && off("due_tomorrow_at") && off("events_minutes") && !off("quiet_start"));
    $(w, "#saveBtn").click();
    const sent = await post(w);
    ok("only those two are sent", JSON.stringify(Object.entries(sent.body.changes).sort()) === JSON.stringify([["notify_due_tomorrow", false], ["notify_events", false]]), sent.body.changes);
    sent.answer(answer(w, sent.body.changes)); await settle(w);
    put(w, "quiet_end", "22:00"); $(w, "#saveBtn").click();
    (await post(w)).answer({ error: "Some settings need attention.", fields: { quiet_end: "That would be the whole day." } }, 400); await settle(w);
    ok("what the server doesn't take is said where it is", says(w, "quiet_end") === "That would be the whole day.");
    ok("the focus timer has a way here", $(w, '[data-row="focus_notify"] a').getAttribute("href") === "#notify_timer_end");
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load("password", { saved: { notify_muted: ["Biology", "Chess club"] }, at: "#notify_muted" }); await settle(w);
    const boxes = () => $$(w, "#f-notify_muted input"), box = name => boxes().find(b => b.value === name), silent = () => boxes().filter(b => !b.checked).map(b => b.value).join();
    ok("a check for every name, also one that is no course", silent() === "Biology,Chess club" && $(w, "#changedCount").textContent === "1", [silent(), boxes().map(b => b.value)]);
    box("Chess club").click();
    $(w, "#saveBtn").click();
    const sent = await post(w);
    ok("a click changes the list", JSON.stringify(sent.body.changes) === '{"notify_muted":["Biology"]}', sent.body.changes);
    sent.answer(answer(w, { notify_muted: ["Biology"] })); await settle(w);
    box("Chess club").click(); box("Chess club").click();
    ok("there and back is no change", !unsaved(w));
    back(w, "notify_muted").click();
    ok("the way back turns all of them on", silent() === "" && unsaved(w));
    $(w, "#discardBtn").click();
    ok("discarded: as before", silent() === "Biology" && !unsaved(w));
    const markup = load("password", { saved: { notify_muted: ["<img src=x onerror=1>"] } }); await settle(markup);
    ok("a name is text", !$(markup, "#f-notify_muted img") && $$(markup, "#f-notify_muted input").some(b => b.value === "<img src=x onerror=1>"));
  }
  {
    const listed = (more = {}) => [{ id: 4, name: "Safari on iPhone", created_at: "2026-12-01T10:00:00Z", last_ok_at: "2026-12-26T23:00:00Z", failing: false, here: false },
                                   { id: 9, name: "Chrome on Windows", created_at: "2026-12-20T10:00:00Z", last_ok_at: null, failing: false, here: true, ...more }];
    const w = load("password", { at: "#this_device" }); w.__devices = listed({ here: false, failing: true }); await settle(w);
    const said = { state: "off", advice: { text: "Get your reminders here.", button: "Turn on" }, off: 0 };
    const news = async () => { w.document.dispatchEvent(new w.CustomEvent("notify:change")); await settle(w); };
    w.SPNotify.state = () => said.state; w.SPNotify.advice = () => said.advice; w.SPNotify.turnedOff = async () => { said.off++; said.state = "off"; };
    await news();
    const lines = () => $$(w, "#deviceList li").map(li => [...li.childNodes].map(n => n.textContent).join(" | "));
    ok("the devices are listed, with what is known about each", lines()[0] === "Safari on iPhone | Last notification Dec 26 | Remove" && lines()[1] === "Chrome on Windows | Didn’t answer lately | Remove" && !!$(w, "#deviceList .is-off"), lines());
    ok("this one can be turned on", $(w, "#deviceText").textContent === "Get your reminders here." && !$(w, "#deviceOn").hidden && $(w, "#deviceTest").hidden && $(w, "#deviceOff").hidden);
    w.SPNotify.turnOn = async () => "Your browser didn’t allow it."; $(w, "#deviceOn").click(); await settle(w);
    ok("...if the browser lets us, or it says why not", toasts(w).pop() === "Your browser didn’t allow it." && !$(w, "#deviceOn").disabled && !unsaved(w), toasts(w));
    w.__devices = listed();
    w.SPNotify.turnOn = async () => { said.state = "on"; said.advice = { text: "This device shows them." }; await news(); return ""; };
    $(w, "#deviceOn").click(); await settle(w); await settle(w);
    ok("turned on: it is in the list, and there is a test", toasts(w).pop() === "This device reminds you from now on." && lines()[1] === "Chrome on Windows (this one) | Turned on Dec 20 | Remove" && $(w, "#deviceOn").hidden && !$(w, "#deviceTest").hidden, lines());
    $(w, "#deviceTest").click(); let sent = await post(w);
    ok("a test", sent.url === "/api/notifications/devices/test" && $(w, "#deviceTest").disabled);
    sent.answer({ success: true }); await settle(w);
    ok("...is on its way", toasts(w).pop() === "Sent. It should be here in a few seconds." && !$(w, "#deviceTest").disabled);
    $(w, "#deviceTest").click(); (await post(w)).answer({ error: "Try again in a minute." }, 502); await settle(w);
    ok("...or it says why not", toasts(w).pop() === "Try again in a minute.");
    $$(w, "#deviceList button")[0].click(); sent = await post(w);
    ok("another one can be taken off the list", sent.url === "/api/notifications/devices/4/remove");
    sent.answer({ devices: listed().slice(1) }); await settle(w);
    ok("...and this one doesn't mind", lines().length === 1 && said.off === 0 && toasts(w).pop() === "No more reminders on that device.");
    $(w, "#deviceOff").click(); (await post(w)).answer({ error: "Not now." }, 500); await settle(w);
    ok("if that doesn't work, it says so and all stays", toasts(w).pop() === "Not now." && said.off === 0 && !$(w, "#deviceOff").disabled);
    $(w, "#deviceOff").click(); sent = await post(w);
    ok("this one can be turned off here", sent.url === "/api/notifications/devices/9/remove");
    sent.answer({ devices: [] }); await settle(w);
    ok("...the browser forgets it, too", said.off === 1 && lines().join() === "None yet.", lines());
    const guest = load("password", { saved: { demo: true } }); await settle(guest);
    ok("a guest of the demo has no devices to ask for", w.__asked.includes("/api/notifications/devices") && guest.__asked.includes("/api/settings/usage") && !guest.__asked.includes("/api/notifications/devices"), guest.__asked);
    said.advice = { text: "On an iPhone:", steps: ["Tap Share.", "Choose “Add to Home Screen”."] }; await news();
    ok("where it takes a few steps, they are there", $$(w, "#deviceSteps li").length === 2 && $(w, "#deviceOn").hidden && !$(w, "#deviceSteps").hidden);
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load("password", { saved: { focus_sound: "fire", focus_sound_volume: 30 } }), players = []; await settle(w);
    const Player = w.HTMLMediaElement.prototype.play; w.HTMLMediaElement.prototype.play = function () { players.push([this.getAttribute("src"), this.volume].join(" ")); return Player.call(this); };
    $(w, "#testSound").click(); await settle(w);
    ok("Listen plays the chosen sound as loud as set", players.join() === "/static/audio/fire.mp3 0.3" && $(w, "#testSound").textContent === "Stop", players);
    put(w, "focus_sound", "cafe"); await settle(w);
    ok("...goes along with another choice", players.pop() === "/static/audio/cafe.mp3 0.3", players);
    await visit(w, "#general");
    ok("...and ends in another section", $(w, "#testSound").textContent === "Listen");
    w.__noSound = true; $(w, "#testSound").click(); await settle(w);
    ok("a sound that doesn't play: it says so", $(w, "#testSound").textContent === "Listen" && toasts(w).pop() === "That sound doesn’t play right now. Try another one.");
    const rung = []; w.SPChime.play = (volume, times) => { rung.push([volume, times].join()); return rung.length < 2; };
    put(w, "sound_volume", "80"); put(w, "chime_times", "3"); $(w, "#testChime").click();
    ok("the chime can be tried as it is set", rung.join() === "80,3");
    $(w, "#testChime").click();
    ok("...without a sound device it says so", toasts(w).pop() === "Your browser couldn’t play the sound.");
    put(w, "sound_volume", "0"); $(w, "#testChime").click();
    ok("...at 0% as well", rung.length === 2 && toasts(w).pop() === "The volume is at 0%.");
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load("password", { saved: { message_seconds: 12 } }); await settle(w);
    w.SPToast.show("Hello"); w.SPToast.error("Oh no"); w.pass(11900);
    ok("messages stay as long as set", toasts(w).join() === "Hello,Oh no");
    w.pass(200);
    ok("...and then go, errors later", toasts(w).join() === "Oh no", toasts(w));
    w.pass(7200);
    ok("...", toasts(w).length === 0, toasts(w));
  }
  {
    const w = load(); await settle(w);
    put(w, "ai_keep_days", "30"); $(w, "#saveBtn").click(); await until(() => $(w, "#confirmDialog").open);
    ok("chats that would be deleted: it asks first", $(w, "#confirmTitle").textContent === "Delete chats that are older than 30 days?" && !w.__posts.length);
    $(w, "#confirmDialog").close("cancel"); await nextTurn();
    ok("...no: nothing is saved, and the choice stays to be changed", !w.__posts.length && unsaved(w));
    $(w, "#saveBtn").click(); await until(() => $(w, "#confirmDialog").open); $(w, "#confirmDialog").close("ok");
    const sent = await post(w); sent.answer(answer(w, { ai_keep_days: "30" })); await until(() => toasts(w).length);
    ok("...yes: saved, without an Undo that couldn't bring them back", sent.body.changes.ai_keep_days === "30" && toasts(w).join() === "Setting saved." && !$(w, ".toast-action"));
    put(w, "ai_keep_days", "forever"); $(w, "#saveBtn").click();
    ok("keeping them for longer needs no question", (await post(w)).body.changes.ai_keep_days === "forever" && !$(w, "#confirmDialog").open);
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
