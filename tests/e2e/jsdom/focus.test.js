/* Focus Mode: the real study.js, shell.js and toast.js in jsdom, on the real page of a student with study blocks and finished sessions.
 * The clock is the test's: it jumps while the page sleeps, as with a closed laptop. The server only answers a change when the test says so.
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
const API = JSON.parse(read("focus_api.json")), PAGE = read("focus_page.html"), PLANNER = read("focus_pill.html");
const script = f => fs.readFileSync(S + f, "utf8");
const MINUTE = 60000, HOUR = 60 * MINUTE;
const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");

/** opts: prefs, storage (what the browser remembers), active (the session on the server), search, worker, offline, away (addresses that answer
 *  with an error page), slow (what is loaded waits for w.__release()) */
function load(opts = {}, page = PAGE, scripts = ["theme-boot.js", "theme.js", "prefs.js", "shell.js", "toast.js", "notify.js", "study.js"]) {
  const errors = [], vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(e.message)); vc.on("error", e => errors.push(String(e)));
  const html = page.replace(/<script src="[^"]*"><\/script>/g, "").replace(/(<script type="application\/json" id="app-prefs">)(.*?)(<\/script>)/s,
    (_all, a, json, z) => a + JSON.stringify({ ...JSON.parse(json), sound_enabled: false, ...opts.prefs }) + z);
  const w = new JSDOM(html, { runScripts: "dangerously", url: "http://localhost/focus" + (opts.search || ""), pretendToBeVisual: true, virtualConsole: vc }).window;
  w.__errors = errors; w.__asked = []; w.__active = opts.active || null; w.__notes = opts.notes || ""; w.__told = []; w.__away = opts.away || [];
  w.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
  w.HTMLMediaElement.prototype.play = function () { this.__plays = true; return this.__broken ? Promise.reject(new Error("no sound")) : Promise.resolve(); };
  w.HTMLMediaElement.prototype.pause = function () { this.__plays = false; };
  Object.defineProperty(w.HTMLMediaElement.prototype, "paused", { get() { return !this.__plays; } });
  Object.entries(opts.storage || {}).forEach(([k, v]) => w.localStorage.setItem(k, v));
  if (opts.worker) w.Worker = class { constructor(url) { this.url = url; w.__worker = this; } terminate() { this.over = true; } };
  if (opts.told) w.Notification = Object.assign(class { constructor(title) { w.__told.push(title); } }, { permission: "granted" });
  heldPosts(w, (url) => { w.__asked.push(url); if (w.__offline) throw new TypeError("Failed to fetch");
    if (w.__away.includes(url)) return 502;
    return url === "/focus/active" ? { active: w.__active } : url === "/focus/notes" ? { note: w.__notes } : API[url] || { error: "unexpected " + url }; });
  const get = w.fetch; w.fetch = (...a) => { try { return get(...a); } catch (e) { w.__loading = 0; return Promise.reject(e); } };
  pageClock(w);
  const every = new Map(); let ids = 0;
  w.setInterval = (run, ms) => { every.set(++ids, { run, ms }); return ids; };
  w.clearInterval = (id) => every.delete(id);
  w.__ticking = () => [...every.values()].some(t => t.ms === 1000);
  w.eval(`(() => { const Real = Date; let shift = ${opts.clock || 0}; window.__jump = ms => { shift += ms; };
    window.Date = class extends Real { constructor(...a) { if (a.length) super(...a); else super(Real.now() + shift); } static now() { return Real.now() + shift; } }; })()`);
  /** so much later; every timer that is due runs once, as after a sleep */
  w.later = (ms) => { w.__jump(ms); for (const t of [...every.values()]) if (t.ms <= ms) t.run(); };
  if (opts.offline) w.__offline = true;
  if (opts.slow) w.__delay = true;
  scripts.forEach(f => { const tag = w.document.createElement("script"); tag.textContent = script(f); w.document.body.append(tag); });      // (the test can look into them)
  return w;
}
const $ = (w, s) => w.document.querySelector(s), $$ = (w, s) => [...w.document.querySelectorAll(s)], text = (w, s) => $(w, s).textContent.trim().replace(/\s+/g, " ");
const settle = async (w) => { await nextTurn(); await until(() => !w.__loading); await nextTurn(); await nextTurn(); await nextTurn(); };
/** the oldest change of this kind that waits for an answer */
const post = async (w, url) => {
  const at = () => w.__posts.findIndex(p => p.url.endsWith("/focus/" + url));
  await until(() => at() >= 0, 800);
  return at() >= 0 ? w.__posts.splice(at(), 1)[0] : { url: "nothing was sent to " + url, body: {}, answer() {}, cut() {} };
};
const shows = (w) => [$(w, "#focusCockpit").dataset.state, text(w, "#phaseLabel"), text(w, "#timerDisplay")].join(" | ");
const ring = (w) => Math.round(parseFloat($(w, "#fxRingBar").style.strokeDasharray));
const remembered = (w) => Object.fromEntries(Object.keys(w.localStorage).map(k => [k, w.localStorage.getItem(k)]));
const come = (w, back) => { Object.defineProperty(w.document, "hidden", { value: !back, configurable: true }); w.document.dispatchEvent(new w.Event("visibilitychange")); };
/** what the server knows about a session that began so many ms ago */
const session = (ago, more = {}) => ({ ...API.active, started_at: iso(Date.now() - ago), paused_at: null, total_paused_seconds: 0, now: iso(Date.now()), ...more });
/** press Start focus and let the server begin a session of so many minutes */
async function start(w, minutes = 25) {
  $(w, "#btnPrimary").click();
  const sent = await post(w, "start"), now = iso(w.Date.now() - (w.__skew || 0));
  sent.answer({ ...API.started, started_at: now, now, planned_minutes: minutes });
  await settle(w);
  return sent;
}
const beat = async (w, data) => { w.later(30000); const sent = await post(w, "heartbeat"); sent.answer({ success: true, drift: null, session: data }); await settle(w); return sent; };

(async () => {
  /* ===== the end is announced (notify.js knows more about how) ===== */
  {
    const w = load({ told: true, prefs: { notify_timer_end: true, auto_start_breaks: true } }); await settle(w); await start(w);
    w.later(24 * MINUTE); await settle(w);
    ok("nothing is announced before the end", !w.__told.length);
    w.later(1 * MINUTE + 1000); const over = await post(w, "complete"); await settle(w);
    ok("the end of a session is", w.__told.join() === "Focus session complete", w.__told);
    over.answer({ success: true, minutes: 25 }); await settle(w);
    w.later(5 * MINUTE + 1000); await settle(w);
    ok("...and that of the break", w.__told.join() === "Focus session complete,Your break is over", w.__told);
    const quiet = load({ told: true, prefs: { notify_timer_end: false } }); await settle(quiet); await start(quiet);
    quiet.later(25 * MINUTE + 1000); await post(quiet, "complete"); await settle(quiet);
    ok("...unless the student doesn't want that", !quiet.__told.length);
  }

  /* ===== the timer goes by the clock ===== */
  {
    const w = load({ told: true, prefs: { notify_timer_end: true, auto_start_breaks: true, auto_start_focus: true } }); await settle(w);
    ok("an idle page shows the length of a session", shows(w) === "idle | Focus time | 25:00" && text(w, "#fxRingSub") === "25 min", shows(w));
    const sent = await start(w);
    ok("Start focus begins a session", sent.url === "/focus/start" && sent.body.planned_minutes === 25 && /^running \| Focus time \| 2[45]:/.test(shows(w)) && text(w, "#fxRingSub") === "of 25 min", shows(w));
    w.later(10 * MINUTE);
    ok("ten minutes with the lid closed are ten minutes", / \| 1[45]:\d\d$/.test(shows(w)) && ring(w) === 40, [shows(w), ring(w)]);
    w.later(20 * MINUTE);
    const over = await post(w, "complete"); await settle(w);
    ok("...and the end is not missed. After five minutes it is no news any more", over.url === "/focus/complete" && !w.__told.length, [over.url, w.__told]);
    over.answer({ success: true, minutes: 25 }); await settle(w);
    ok("the break starts by itself if the student wants that", shows(w) === "break | Break | 05:00" && text(w, "#fxRingSub") === "break", shows(w));
    ok("what was done is said in words", text(w, "#fxStatus") === "25 min of focus logged.", text(w, "#fxStatus"));
    w.later(3 * MINUTE);
    ok("a break goes by the clock as well", / \| 02:00$/.test(shows(w)) && ring(w) === 60, [shows(w), ring(w)]);
    const w2 = load({ storage: remembered(w), clock: 33 * MINUTE + 60000 }); await settle(w2);
    ok("the page is loaded again: the break goes on where it was", /^break \| Break \| 0[01]:\d\d$/.test(shows(w2)) && w2.__ticking() && text(w2, "#btnEnd") === "Skip break", shows(w2));
    w2.later(2 * MINUTE);
    ok("...and ends", shows(w2) === "idle | Focus time | 25:00" && !("sp_focus_break" in remembered(w2)), shows(w2));
    w.later(34 * MINUTE); await settle(w);
    ok("34 minutes with the lid closed end a break of 5 minutes, without a word about it now", shows(w) === "idle | Focus time | 25:00" && !w.__told.length, [shows(w), w.__told]);
    ok("...but no session begins for somebody who may not be there", !w.__posts.some(p => p.url === "/focus/start") && !w.__ticking());
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load({ prefs: { auto_start_breaks: true, auto_start_focus: true } }); await settle(w); await start(w);
    w.later(25 * MINUTE); (await post(w, "complete")).answer({ success: true, minutes: 25 }); await settle(w);
    w.later(5 * MINUTE + 2000);
    ok("a break that has just ended starts the next session if the student wants that", (await post(w, "start")).url === "/focus/start");
  }
  {
    const w = load({ storage: { sp_focus_break: JSON.stringify({ ends_at: Date.now() - MINUTE, seconds: 300, long: false }) } }); await settle(w);
    ok("a break that ended while the page was closed is over", shows(w) === "idle | Focus time | 25:00" && !("sp_focus_break" in remembered(w)), shows(w));
    const w2 = load({ storage: { sp_focus_break: JSON.stringify({ ends_at: Date.now() + 9 * MINUTE, seconds: 900, long: true }) } }); await settle(w2);
    ok("a long break is a long break after a reload", shows(w2) === "break | Long break | 09:00" && ring(w2) === 40, [shows(w2), ring(w2)]);
    $(w2, "#btnEnd").click();
    ok("...and can be skipped for good", shows(w2) === "idle | Focus time | 25:00" && !("sp_focus_break" in remembered(w2)), shows(w2));
  }
  {
    const w = load({ worker: true }); await settle(w); await start(w);
    ok("the ticks come from a worker, which a browser doesn't slow down in the background", w.__worker.url === "/static/ticker.js" && !w.__ticking());
    w.__jump(5 * MINUTE); w.__worker.onmessage({ data: 0 });
    ok("...and move the time", / \| (20:00|19:5\d)$/.test(shows(w)), shows(w));
    $(w, "#btnPause").click();
    ok("...until there is nothing to count", w.__worker.over === true);
    (await post(w, "pause")).answer({ success: true, paused_at: iso(w.Date.now()) }); await settle(w);
    $(w, "#btnPrimary").click(); (await post(w, "resume")).answer({ success: true, total_paused_seconds: 0 }); await settle(w);
    w.__worker.onerror();
    ok("a browser that refuses the worker counts by itself", w.__ticking());
  }

  /* ===== one session, two devices ===== */
  {
    const w = load(); await settle(w); await start(w);
    const id = API.started.session_id, on = (more) => ({ ...API.active, id, started_at: iso(Date.now()), paused_at: null, total_paused_seconds: 0, planned_minutes: 25, now: iso(w.Date.now()), ...more });
    let sent = await beat(w, on());
    ok("a session tells the server that it is still there", sent.url === "/focus/heartbeat" && sent.body.session_id === id && sent.body.active_seconds >= 29, sent.body);
    ok("...without asking for the figures below each time", w.__asked.filter(u => u === "/get_study_stats").length === 1, w.__asked);
    w.later(5 * MINUTE); await settle(w); w.__posts = [];
    await beat(w, on({ paused_at: iso(w.Date.now() - 3 * MINUTE) }));
    ok("paused on the phone: the laptop stops, too, with the time left there", /^paused \| Focus time \| 2[12]:/.test(shows(w)) && !w.__ticking() && /^Paused in another tab/.test(text(w, "#fxStatus")), [shows(w), text(w, "#fxStatus")]);
    await beat(w, on({ total_paused_seconds: 240 }));
    ok("resumed on the phone: it goes on here", /^running/.test(shows(w)) && w.__ticking() && /you resumed it/.test(text(w, "#fxStatus")), [shows(w), text(w, "#fxStatus")]);
    await beat(w, on({ total_paused_seconds: 240, planned_minutes: 40 }));
    ok("five minutes more there are five minutes more here", text(w, "#fxRingSub") === "of 40 min", text(w, "#fxRingSub"));

    w.later(30000); const early = await post(w, "heartbeat");
    $(w, "#btnPause").click(); const paused = await post(w, "pause");
    early.answer({ success: true, session: on({ total_paused_seconds: 240, planned_minutes: 40 }), drift: null }); await settle(w);
    ok("an answer from before the student pressed Pause is out of date", /^paused/.test(shows(w)) && paused.url === "/focus/pause", shows(w));
    paused.answer({ success: true, paused_at: iso(w.Date.now()) }); await settle(w);
    $(w, "#btnPrimary").click();
    (await post(w, "resume")).answer({ error: "Focus session is not paused.", code: "SESSION_NOT_PAUSED" }, 409); await settle(w);
    sent = await post(w, "heartbeat");
    ok("resumed there and here at once: the page asks what is right", sent.url === "/focus/heartbeat", sent.url);
    sent.answer({ success: true, session: on({ total_paused_seconds: 250, planned_minutes: 40 }), drift: null }); await settle(w);
    ok("...and follows", /^running/.test(shows(w)), shows(w));
    $(w, "#btnPause").click();
    (await post(w, "pause")).answer({ error: "Something went wrong. Please try again." }, 500); await settle(w);
    (await post(w, "heartbeat")).answer({ success: true, session: on({ total_paused_seconds: 250, planned_minutes: 40 }), drift: null }); await settle(w);
    ok("a pause that the server couldn't save says so", /^running/.test(shows(w)) && text(w, "#fxStatus") === "Something went wrong. Please try again.", [shows(w), text(w, "#fxStatus")]);

    w.__posts = []; come(w, false); come(w, true); sent = await post(w, "heartbeat");
    ok("back at the laptop, it looks at once", sent.url === "/focus/heartbeat", sent.url);
    sent.answer({ error: "This focus session has already ended.", code: "SESSION_NOT_ACTIVE" }, 409); await settle(w);
    ok("ended on the phone: it is over here", shows(w) === "idle | Focus time | 25:00" && /^This session was ended/.test(text(w, "#fxStatus")) && !w.__ticking(), [shows(w), text(w, "#fxStatus")]);
    w.later(2000); w.__active = session(2 * MINUTE); come(w, false); come(w, true); await settle(w);
    ok("started on the phone: it is here when the student comes back", /^running \| Focus time \| 2[23]:/.test(shows(w)), shows(w));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load({ search: "?task_id=" + API.task }); await settle(w);
    $(w, "#btnPrimary").click(); w.__active = session(3 * MINUTE, { title: "Another one", task_id: null });
    (await post(w, "start")).answer({ error: "A Focus session is already active.", code: "FOCUS_ALREADY_ACTIVE" }, 409); await settle(w);
    ok("a session that runs elsewhere already is taken over", /^running/.test(shows(w)) && /running already/.test(text(w, "#fxStatus")), [shows(w), text(w, "#fxStatus")]);
    const w2 = load({ search: "?task_id=" + API.task, active: session(3 * MINUTE, { task_id: null }) }); await settle(w2);
    ok("whoever comes for another task hears why it isn't that one", /^You’re still in this session/.test(text(w2, "#fxStatus")), text(w2, "#fxStatus"));
  }
  {
    const w = load({ active: session(10 * MINUTE), clock: 7 * MINUTE }); await settle(w);
    ok("a device whose clock is seven minutes fast shows the same time", / \| (15:0\d|14:5\d)$/.test(shows(w)), shows(w));
    const w2 = load({ clock: -HOUR }); w2.__skew = -HOUR; await settle(w2); await start(w2);
    ok("...and one that is an hour slow starts with all of it", / \| (25:00|24:5\d)$/.test(shows(w2)), shows(w2));
    w2.later(5 * MINUTE);
    ok("...and counts down", / \| (20:00|19:5\d)$/.test(shows(w2)), shows(w2));
  }
  {
    const w = load(); await settle(w); await start(w); w.later(2 * MINUTE); await settle(w);
    w.__posts = []; $(w, "#btnPause").click(); (await post(w, "pause")).cut(); await settle(w);
    w.later(MINUTE); await settle(w);
    const again = await post(w, "pause");
    ok("a pause without a connection is sent before anything else", again.url === "/focus/pause" && JSON.parse(w.localStorage.sp_focus_pending).length === 1, again.url);
    again.cut(); await settle(w);
    ok("...and nothing from the server undoes it meanwhile", /^paused/.test(shows(w)) && !w.__posts.some(p => /heartbeat/.test(p.url)), [shows(w), w.__posts.map(p => p.url)]);
    const w2 = load({ storage: remembered(w), offline: true, clock: 3 * MINUTE }); await settle(w2); (await post(w2, "pause")).cut(); await settle(w2);
    ok("offline, the session is still there after a reload", /^paused \| Focus time \| (23:00|22:5\d)$/.test(shows(w2)) && /You’re offline/.test(text(w2, "#fxStatus")), [shows(w2), text(w2, "#fxStatus")]);
  }

  /* ===== what comes next ===== */
  {
    const w = load(); await settle(w);
    const rows = $$(w, ".fx-qitem").map(r => r.querySelector(".fx-qtitle").textContent + " | " + r.querySelector(".fx-qlabel").textContent + " | " + r.querySelector(".fx-qest").textContent);
    ok("the list shows how long the planned block is, not the estimate", rows[0] === `Call family | ${API["/focus/cockpit"].queue[0].label} | 20 min`, rows);
    ok("a list has an arrow", $(w, "#taskSelect").className.includes("fx-select") && $(w, "#modeSelect").className.includes("fx-select"));
    ok("the lengths of the presets are in words", $$(w, "#modeSelect option").map(o => o.textContent).join() === "Pomodoro: 25 min, 5 min break,Deep work: 90 min, 15 min break,Quick burst: 15 min, 3 min break,Exam crunch: 50 min, 10 min break,Your own times");
    const w2 = load({ search: "?task_id=" + API.task }); w2.eval(`API_TASK = ${JSON.stringify(API.with_task)}`); await settle(w2);
    w2.eval("FX.task = API_TASK.task; renderTaskChrome()");
    ok("what the focus sessions say about a task is a sentence, as in the Planner", text(w2, "#fxCalib") === API.with_task.task.calibration.text && /^You usually need \d h \d+ min for this, not 1 h \(1 focus session in English Literature\)\.$/.test(text(w2, "#fxCalib")), text(w2, "#fxCalib"));
  }

  /* ===== below: figures, sessions, notepad, sounds ===== */
  {
    const w = load({ notes: "Ask about the lab" }); await settle(w);
    ok("the figures are written like everywhere else", [text(w, "#currentStreak"), text(w, "#bestStreak"), text(w, "#goalProgressText"), text(w, "#totalMinutes")].join() === "1 day,1 day,0 min of 2 h,43 h 18 min",
      [text(w, "#currentStreak"), text(w, "#bestStreak"), text(w, "#goalProgressText"), text(w, "#totalMinutes")]);
    ok("...with a comma in thousands", (() => { API["/get_study_stats"].total_sessions = 2598; w.eval("loadStats()"); return true; })() && await until(() => text(w, "#totalSessions") === "2,598"), text(w, "#totalSessions"));
    const rows = $$(w, "#sessionHistory > li");
    ok("a session says what it was, how long and when", [text(w, "#sessionHistory strong"), text(w, "#sessionHistory .fx-history-head span")].join(" | ") === "Essay | Flowtime · 1 h 15 min · Mon, Jan 4", text(w, "#sessionHistory .fx-history-head"));
    ok("a short note can be read", rows[0].querySelector("p.fx-history-note").textContent === "Good start", rows[0].innerHTML);
    const long = rows[1].querySelector("details");
    ok("a long one opens", long.querySelector("summary").textContent === "First line" && long.querySelector("p").textContent === "First line\nand a second one", rows[1].innerHTML);
    ok("without a note there is none", !rows[2].querySelector(".fx-history-note") && /^General focus/.test(rows[2].textContent.trim()), rows[2].textContent);

    const pad = $(w, "#brainDumpNotes"), write = (v) => { pad.value = v; pad.dispatchEvent(new w.Event("input", { bubbles: true })); };
    ok("the notepad has what was written last time", pad.value === "Ask about the lab" && $(w, "#tabNotes").hidden);
    $(w, "#fxTabNotes").click();
    ok("its tab opens it", !$(w, "#tabNotes").hidden && $(w, "#tabHistory").hidden && $(w, "#fxTabNotes").getAttribute("aria-selected") === "true");
    write("Buy index cards"); w.dispatchEvent(new w.Event("pagehide"));
    let sent = await post(w, "notes");
    ok("leaving at once loses nothing", sent.url === "/focus/notes" && sent.body.note === "Buy index cards" && w.__kept === true, [sent.url, sent.body, w.__kept]);
    sent.answer({ success: true, note: "Buy index cards" }); await settle(w);
    write("Buy index cards and pens"); w.eval("saveFocusNotes()"); sent = await post(w, "notes"); sent.cut(); await settle(w);
    ok("without a connection it says so", /^You’re offline/.test(text(w, "#notesState")) && $(w, "#notesState").classList.contains("is-error"), text(w, "#notesState"));
    w.__notes = "from the phone"; w.later(2000); come(w, false); (await post(w, "notes")).answer({ success: true, note: pad.value }); await settle(w); come(w, true); await settle(w);
    ok("what was saved here and changed on the phone since is shown", pad.value === "from the phone", pad.value);
    write("typing…"); w.later(2000); w.__notes = "newer"; w.eval("loadFocusNotes()"); await settle(w);
    ok("...but never over something that is being written", pad.value === "typing…", pad.value);

    const sound = (name) => $(w, `.fx-sound[data-sound="${name}"]`), plays = () => $$(w, "audio").filter(a => !a.paused).map(a => a.id).join();
    ok("sounds are chosen in one place", $$(w, "[data-sound]").length === 7 && !$(w, ".ambient-btn"));
    sound("rain").click(); await settle(w);
    ok("a sound plays", plays() === "audioRain", plays());
    sound("cafe").click(); await settle(w);
    ok("...only one", plays() === "audioCafe", plays());
    w.document.body.dispatchEvent(new w.KeyboardEvent("keydown", { key: "m", bubbles: true }));
    ok("M mutes it", plays() === "" && /^Muted/.test(text(w, "#fxStatus")), [plays(), text(w, "#fxStatus")]);
    w.document.body.dispatchEvent(new w.KeyboardEvent("keydown", { key: "m", bubbles: true }));
    ok("...and brings it back", plays() === "audioCafe", plays());
    sound("").click(); await settle(w);
    ok("silence is silence", plays() === "", plays());
    $(w, "#audioFire").__broken = true; sound("fire").click(); await settle(w);
    ok("a sound that doesn't play says so", /^That sound doesn’t play/.test(text(w, "#fxStatus")), text(w, "#fxStatus"));
    ok("no script errors", !w.__errors.length, w.__errors);
  }

  /* ===== nothing that was done is lost ===== */
  {
    const pad = (w) => $(w, "#brainDumpNotes"), write = (w, v) => { pad(w).value = v; pad(w).dispatchEvent(new w.Event("input", { bubbles: true })); };
    const w = load({ notes: "Ask about the lab", away: ["/focus/notes"] }); await settle(w);
    write(w, "Buy pens"); w.eval("saveFocusNotes()"); let sent = await post(w, "notes");
    ok("a notepad that couldn't be loaded never writes over what is stored", sent.body.add === true && sent.body.note === "Buy pens", sent.body);
    write(w, "Buy blue pens"); sent.answer({ success: true, note: "Ask about the lab\nBuy pens" }); await settle(w);
    ok("...it goes below that, also what was changed meanwhile", pad(w).value === "Ask about the lab\nBuy blue pens", pad(w).value);
    w.eval("saveFocusNotes()"); sent = await post(w, "notes");
    ok("...and from then on all of it is saved as usual", sent.body.note === "Ask about the lab\nBuy blue pens" && !sent.body.add, sent.body);
    sent.answer({}, 502); await settle(w);
    ok("a server that is away for a moment: it says so in words", text(w, "#notesState") === "Not saved yet. That didn’t work. Please try again.", text(w, "#notesState"));
    w.pass(15000); sent = await post(w, "notes");
    ok("...and it is tried again", sent.body.note === "Ask about the lab\nBuy blue pens", sent.body);
    sent.answer({ success: true, note: sent.body.note }); await settle(w);
    ok("...until it is saved", text(w, "#notesState") === "Saved" && !$(w, "#notesState").classList.contains("is-error"));

    const slow = load({ notes: "From yesterday", slow: true }); await nextTurn(); write(slow, "Quick thought"); slow.__release(); await settle(slow);
    ok("somebody who types before the notes are there keeps what they have typed", pad(slow).value === "Quick thought", pad(slow).value);
    slow.dispatchEvent(new slow.Event("pagehide")); sent = await post(slow, "notes");
    ok("...and what was there before", sent.body.add === true && sent.body.note === "Quick thought", sent.body);

    const twice = load(); await settle(twice); $(twice, "#btnPrimary").click(); $(twice, "#btnPrimary").click(); await nextTurn();
    ok("two quick clicks on Start focus start one session", twice.__posts.filter(p => p.url === "/focus/start").length === 1, twice.__posts.map(p => p.url));
    (await post(twice, "start")).answer({ error: "Not now." }, 503); await settle(twice); $(twice, "#btnPrimary").click();
    ok("...and after a refusal it can be pressed again", (await post(twice, "start")).url === "/focus/start");

    const kept = () => (JSON.parse(done.localStorage.sp_focus_pending || "[]")).map(p => p.url).join(), again = async (...answer) => { done.dispatchEvent(new done.Event("online")); (await post(done, "complete")).answer(...answer); await settle(done); };
    const done = load(); await settle(done); await start(done); done.later(25 * MINUTE); (await post(done, "complete")).answer({}, 502); await settle(done);
    ok("a finished session that the server can't take right now is kept", kept() === "/focus/complete" && /^Saved on this device\./.test(text(done, "#fxStatus")), [kept(), text(done, "#fxStatus")]);
    await again({}, 503); ok("...also if it still can't", kept() === "/focus/complete", kept());
    await again({ error: "Please log in again.", code: "AUTH_REQUIRED" }, 401); ok("...or if the student has logged out in another tab", kept() === "/focus/complete", kept());
    await again({ success: true, minutes: 25 }); ok("...and counts as soon as it can", kept() === "", kept());
    const ended = load(); await settle(ended); await start(ended); ended.later(25 * MINUTE); (await post(ended, "complete")).answer({}, 502); await settle(ended);
    ended.__active = session(25 * MINUTE, { id: API.started.session_id, planned_minutes: 25 }); $(ended, "#btnEnd").click(); await settle(ended); ended.later(2000); come(ended, false); come(ended, true); (await post(ended, "complete")).answer({}, 502); await settle(ended);
    ok("...meanwhile it doesn't begin again, although the server still thinks that it is running", /^idle/.test(shows(ended)) && !ended.localStorage.sp_focus_live && !ended.__posts.some(p => p.url === "/focus/complete"), [shows(ended), ended.__posts.map(p => p.url)]);
    const late = load(); await settle(late); await start(late); late.later(25 * MINUTE); (await post(late, "complete")).answer({}, 502); await settle(late); $(late, "#btnEnd").click(); await settle(late);
    late.__active = session(25 * MINUTE, { id: API.started.session_id, planned_minutes: 25 }); late.later(2000); late.__delay = true; late.dispatchEvent(new late.Event("online")); sent = await post(late, "complete");
    await nextTurn(); late.__release(1); await nextTurn(); await nextTurn();                     // (/healthz: the server is there)
    late.__active = null; sent.answer({ success: true, minutes: 25 }); await nextTurn(); await nextTurn(); late.__release(); await settle(late);
    ok("...nor when the server hears of it at the same moment", /^idle/.test(shows(late)) && !late.localStorage.sp_focus_live && !late.__posts.some(p => p.url === "/focus/complete"), [shows(late), late.__posts.map(p => p.url)]);
    const old = (days) => ({ sp_focus_pending: JSON.stringify([{ url: "/focus/complete", payload: { session_id: 1 }, at: iso(Date.now() - days * 24 * HOUR) }]) });
    const over = load({ storage: old(0) }); (await post(over, "complete")).answer({ error: "This focus session has already ended." }, 409); await settle(over);
    const stuck = load({ storage: old(2) }); (await post(stuck, "complete")).answer({}, 500); await settle(stuck);
    ok("what is over already, or hasn't worked for days, doesn't keep the rest waiting", !over.localStorage.sp_focus_pending && !stuck.localStorage.sp_focus_pending, [over.localStorage.sp_focus_pending, stuck.localStorage.sp_focus_pending]);

    const live = JSON.stringify({ session_id: 5, started_at: iso(Date.now() - 3 * MINUTE), total_paused_seconds: 0, paused_at: null, planned_minutes: 25, kind: "pomodoro", mode: "pomodoro", task_id: null });
    const away = load({ storage: { sp_focus_live: live }, away: ["/focus/active"] }); await settle(away);
    ok("a page that is loaded while the server is away goes on with its session", /^running \| Focus time \| (22:0|21:5)/.test(shows(away)) && !!away.localStorage.sp_focus_live, shows(away));
    ok("...and says why", text(away, "#fxStatus") === "Syllabix can’t be reached right now. The session goes on here and is saved later.", text(away, "#fxStatus"));

    const list = (w) => text(w, "#fxQueueList"), lost = load({ away: ["/focus/cockpit"] }); await settle(lost);
    ok("a list that didn't load doesn't say that there is nothing", list(lost) === "Your tasks didn’t load. Try again", list(lost));
    { const full = API["/focus/cockpit"]; API["/focus/cockpit"] = { ...full, queue: [] }; lost.__away = []; $(lost, "#fxQueueList button").click(); await settle(lost); API["/focus/cockpit"] = full;
      ok("...if there really is nothing, it says that", /^Nothing scheduled\./.test(list(lost)), list(lost)); lost.__away = ["/focus/cockpit"]; await lost.eval("loadCockpit(null)"); await settle(lost); }
    lost.__away = []; $(lost, "#fxQueueList button").click(); await settle(lost);
    ok("...and can be loaded once more", $$(lost, ".fx-qitem").length === API["/focus/cockpit"].queue.length, list(lost));

    const past = load({ away: ["/get_recent_sessions"] }); await settle(past);
    ok("...nor does the history load for ever", text(past, "#sessionHistory") === "Your sessions can’t be shown right now.", text(past, "#sessionHistory"));
    past.__away = []; past.later(2000); come(past, false); come(past, true); await settle(past);
    ok("...and it is there as soon as it can be", $$(past, "#sessionHistory > li").length === API["/get_recent_sessions"].length && !/right now/.test(text(past, "#sessionHistory")), text(past, "#sessionHistory"));
    past.__away = ["/get_recent_sessions"]; past.later(2000); come(past, false); come(past, true); await settle(past);
    ok("...what is there stays when it can't be renewed", $$(past, "#sessionHistory > li").length === API["/get_recent_sessions"].length);
    const step = load({ search: "?task_id=" + API.task }); await settle(step); step.eval(`FX.task = { ...${JSON.stringify(API.with_task.task)}, subtasks: [{ id: 77, title: "Outline", completed: false }] }; renderContext()`);
    $(step, "#fxSubs input").click(); await until(() => step.__posts.some(p => p.url === "/planner/toggle/77")); const ticked = step.__posts.find(p => p.url === "/planner/toggle/77");
    ok("ticking a step says that it is done, not that it is the other way round", !!ticked && ticked.body.completed === true, ticked && ticked.body);

    const queue = API["/focus/cockpit"], open = load(); await settle(open); API["/focus/cockpit"] = { ...queue, queue: [{ ...queue.queue[0], title: "Since then" }] };
    open.later(5 * MINUTE); open.pass(5 * MINUTE); await settle(open); API["/focus/cockpit"] = queue;
    ok("a page that just stays open finds out what has changed", list(open).startsWith("Since then"), list(open));
    const back = load(); await settle(back); API["/focus/cockpit"] = { ...queue, queue: [{ ...queue.queue[0], title: "Added on the phone" }] };
    back.later(2000); come(back, false); come(back, true); await settle(back);
    ok("back on the page, the list is the one of now", list(back).startsWith("Added on the phone"), list(back));
    API["/focus/cockpit"] = { ...queue, queue: [{ ...queue.queue[0], title: "Five minutes later" }] }; back.later(5 * MINUTE); back.pass(5 * MINUTE); await settle(back);
    ok("...also if it was open all the time", list(back).startsWith("Five minutes later"), list(back));
    API["/focus/cockpit"] = { ...queue, queue: [{ ...queue.queue[0], title: "And ten" }] }; back.later(5 * MINUTE); back.pass(5 * MINUTE); await settle(back); API["/focus/cockpit"] = queue;
    ok("...for however long", list(back).startsWith("And ten"), list(back));

    const rest = load({ prefs: { focus_timer: "countdown" }, search: "?task_id=" + API.task }); await settle(rest); await start(rest, 45); rest.later(45 * MINUTE); (await post(rest, "complete")).answer({ success: true, minutes: 45 }); await settle(rest);
    API["/focus/cockpit"] = { ...queue, task: API.with_task.task }; await rest.eval(`loadCockpit(${API.task})`); await settle(rest); API["/focus/cockpit"] = queue;
    ok("after a countdown the break is still offered when the task is loaded again", /^break-idle \| Break \|/.test(shows(rest)), shows(rest));
    ok("no script errors", ![w, slow, twice, done, late, over, stuck, away, lost, step, back, rest].some(v => v.__errors.length), [w, slow, twice, done, over, stuck, away, lost, step, back, rest].map(v => v.__errors));
  }

  /* ===== after a session ===== */
  {
    const w = load({ search: "?task_id=" + API.task }); await settle(w);
    w.eval(`FX.task = ${JSON.stringify(API.with_task.task)}; openCheckin(7, FX.task, 75)`);
    ok("the window after a session says how long it was", text(w, "#fxCheckinKicker") === "1 h 15 min logged", text(w, "#fxCheckinKicker"));
    $(w, '.fx-outcome[data-outcome="done"]').click(); $(w, "#fxCheckinForm").dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
    const sent = await post(w, "checkin");
    sent.answer({ success: true, outcome: "done", task_completed: true, followup: null, review: null, velocity: { before: { minutes: 60 }, after: { minutes: 75 } } }); await settle(w);
    ok("...and what has been learned from it in words", text(w, "#fxStatus") === "Marked done. A task like this now gets 1 h 15 min in new plans, not 1 h.", text(w, "#fxStatus"));
  }

  /* ===== every other page knows about the session ===== */
  {
    const shell = (opts) => load(opts, PLANNER.replace(/data-session="[^"]*"/, () => `data-session="${JSON.stringify(opts.active || null).replace(/"/g, "&quot;")}"`), ["theme-boot.js", "theme.js", "prefs.js", "shell.js", "toast.js"]);
    const pill = (w) => $(w, "#focusPill").hidden ? "hidden" : text(w, "#focusPill");
    let w = shell({});
    ok("no session, no sign of one", pill(w) === "hidden");
    w = shell({ active: session(12.5 * MINUTE, { planned_minutes: 25, title: "Essay" }) });
    ok("a running session shows how much time is left", pill(w) === "13 min left" && $(w, "#focusPill").getAttribute("aria-label") === "Focus session on “Essay”: 13 min left. Back to Focus Mode", [pill(w), $(w, "#focusPill").getAttribute("aria-label")]);
    w.later(5 * MINUTE);
    ok("...a little later, less", pill(w) === "8 min left", pill(w));
    w.later(9 * MINUTE);
    ok("...and when it is over, once with a word", pill(w) === "Time’s up" && $$(w, ".toast").length === 1 && /^Your focus time is over/.test(text(w, ".toast-text")), [pill(w), $$(w, ".toast").length]);
    w.later(9 * MINUTE);
    ok("...not again", $$(w, ".toast").length === 1);
    w.__active = null; come(w, false); come(w, true); await settle(w);
    ok("finished elsewhere: it goes", pill(w) === "hidden", pill(w));
    w.__active = session(HOUR + 30000, { planned_minutes: null, title: null }); w.dispatchEvent(Object.assign(new w.Event("storage"), { key: "sp_focus_live" })); await settle(w);
    ok("started in another tab: it comes, an open-ended one with the time so far", pill(w) === "1 h", pill(w));
    w.__active = session(HOUR, { paused_at: iso(Date.now() - 50 * MINUTE), planned_minutes: 25 }); w.dispatchEvent(Object.assign(new w.Event("storage"), { key: "sp_demo_focus_live" })); await settle(w);
    ok("a pause is a pause", pill(w) === "Paused", pill(w));
    ok("a session from yesterday is none", pill(shell({ active: session(13 * HOUR, { planned_minutes: null }) })) === "hidden");
    ok("a wrong clock doesn't matter here either", pill(shell({ active: session(10 * MINUTE, { planned_minutes: 25 }), clock: 8 * MINUTE })) === "15 min left");
    const d = shell({ active: session(MINUTE, { planned_minutes: 25 }) }); $(d, "body").insertAdjacentHTML("beforeend", '<a id="startIt" data-no-session>Start focus</a>'); d.later(5000);
    ok("...and nothing says Start focus meanwhile", $(d, "#startIt").hidden);
    ok("no script errors", !w.__errors.length && !d.__errors.length, [w.__errors, d.__errors]);
  }

  /* ===== what the student has set (Settings → Focus timer) ===== */
  {
    const kind = (w) => $(w, ".fx-kind[aria-checked=true]").dataset.kind, length = (w) => shows(w).split(" | ").pop();
    const names = (w) => $$(w, "#modeSelect option").map(o => o.textContent);
    const w = load({ prefs: { default_focus_mins: 30, break_mins: 6, deepwork_mins: 80, deepwork_break: 20, quickburst_mins: 12, quickburst_break: 2, examcrunch_mins: 45, examcrunch_break: 9 } }); await settle(w);
    ok("the timers have the lengths of the settings", names(w).slice(0, 4).join() === "Pomodoro: 30 min, 6 min break,Deep work: 80 min, 20 min break,Quick burst: 12 min, 2 min break,Exam crunch: 45 min, 9 min break", names(w));
    for (const [timer, prefs, shown, is] of [["pomodoro", {}, "25:00", "pomodoro"], ["deepwork", { deepwork_mins: 80 }, "1:20:00", "pomodoro"], ["quickburst", {}, "15:00", "pomodoro"],
                                             ["examcrunch", {}, "50:00", "pomodoro"], ["countdown", { countdown_mins: 35 }, "35:00", "countdown"], ["flowtime", {}, "00:00", "flowtime"]]) {
      const v = load({ prefs: { focus_timer: timer, ...prefs }, storage: { sp_focus_kind: '"countdown"' } }); await settle(v);
      ok(`opens with: ${timer}`, length(v) === shown && kind(v) === is, [length(v), kind(v)]);
    }
    const first = load(); await settle(first); $(first, '[data-kind="flowtime"]').click();
    const again = load({ storage: remembered(first) }); await settle(again);
    ok("opens with the one of last time if the student wants that", kind(again) === "flowtime", kind(again));
    ok("no script errors", !w.__errors.length, w.__errors);
  }
  {
    const w = load({ prefs: { extend_mins: 1, focus_full_view: false, timer_in_title: true } }), title = w.document.title; await settle(w);
    ok("the button for more time says how much", text(w, "#fxPlus5") === "+1 min" && $(w, "#fxPlus5").title === "Add 1 minute");
    await start(w);
    ok("the full view stays away", !$(w, "body").classList.contains("fx-zen") && $(w, "#fxZenBtn").getAttribute("aria-pressed") === "false");
    ok("the tab shows the time that is left", /^2[45]:\d\d focus — Syllabix$/.test(w.document.title), w.document.title);
    $(w, "#fxPlus5").click();
    const sent = await post(w, "extend"); sent.answer({ success: true, planned_minutes: 26, drift: null }); await settle(w);
    ok("...and adds that much", sent.body.minutes === 1 && text(w, "#fxStatus") === "1 minute more. This session now takes 26 min.", [sent.body, text(w, "#fxStatus")]);
    w.later(27 * MINUTE); (await post(w, "complete")).answer({ success: true, minutes: 26 }); await settle(w);
    ok("...the tab has its name back afterwards", w.document.title === title, w.document.title);
    const v = load(); await settle(v); await start(v);
    ok("as it was: full view, and the tab keeps its name", $(v, "body").classList.contains("fx-zen") && v.document.title === title, v.document.title);
  }
  {
    const asked = async (prefs) => {
      const w = load({ prefs }); await settle(w); w.eval(`FX.task = ${JSON.stringify(API.with_task.task)}`); await start(w); w.later(25 * MINUTE);
      (await post(w, "complete")).answer({ success: true, minutes: 25 }); await settle(w);
      return !$(w, "#fxCheckin").hidden;
    };
    ok("after a session it asks how it went", await asked({}));
    ok("...but not a student who doesn't want that", !(await asked({ focus_checkin: false })));
    const warned = async (prefs) => {
      const w = load({ prefs }); await settle(w); await start(w); w.later(30000);
      (await post(w, "heartbeat")).answer({ success: true, drift: { drift: true, triggered: true, message: "Biology starts at 4:00 PM.", can_shift: true, conflict: { start: "x" } }, session: null }); await settle(w);
      return !$(w, "#fxDrift").hidden;
    };
    ok("a session that runs into the next thing: it says so", await warned({}));
    ok("...but not to a student who doesn't want that", !(await warned({ focus_overrun: false })));
  }
  {
    const playing = (w) => $$(w, "audio").filter(a => !a.paused).map(a => a.id).join(), end = async (w) => { w.later(25 * MINUTE); (await post(w, "complete")).answer({ success: true, minutes: 25 }); await settle(w); };
    const w = load({ prefs: { focus_sound: "rain", focus_sound_volume: 40 } }); await settle(w);
    ok("silence until the session begins", playing(w) === "");
    await start(w);
    ok("the sound of the settings begins with it, as loud as set", playing(w) === "audioRain" && $(w, "#audioRain").volume === 0.4, [playing(w), $(w, "#audioRain").volume]);
    await end(w);
    ok("...and ends with it", playing(w) === "");
    await start(w); $(w, '[data-sound="cafe"]').click(); await settle(w);
    ok("another one can still be picked, at the same volume", playing(w) === "audioCafe" && $(w, "#audioCafe").volume === 0.4);
    await end(w);
    ok("...and that one stays, as it was picked by hand", playing(w) === "audioCafe");
    const v = load({ prefs: { focus_sound: "rain" } }); await settle(v); $(v, '[data-sound="fire"]').click(); await settle(v); await start(v);
    ok("a sound that plays already isn't replaced", playing(v) === "audioFire");
    const s = load({ prefs: { focus_sound: "rain" } }); await settle(s); $(s, "#btnPrimary").click();
    ok("it begins with the click itself, or Safari wouldn't play it", playing(s) === "audioRain" && s.__posts.length === 1, playing(s));
    (await post(s, "start")).cut(); await settle(s);
    ok("...and stops if there is no session after all", playing(s) === "" && /offline/.test(text(s, "#fxStatus")), [playing(s), text(s, "#fxStatus")]);
  }
  {
    const chimes = async (prefs) => {
      const w = load({ prefs: { sound_enabled: true, ...prefs } }), notes = []; let loudest = 0;
      const setter = { setValueAtTime() {}, exponentialRampToValueAtTime(v) { loudest = Math.max(loudest, v); } };
      w.AudioContext = class { constructor() { this.currentTime = 0; } createOscillator() { return { frequency: {}, connect() {}, start(t) { notes.push(t); }, stop() {} }; } createGain() { return { gain: setter, connect() {} }; } close() {} };
      const tag = w.document.createElement("script"); tag.textContent = script("chime.js"); w.document.body.append(tag);
      await settle(w); await start(w); w.later(25 * MINUTE); (await post(w, "complete")).answer({ success: true, minutes: 25 }); await settle(w);
      ok("no script errors", !w.__errors.length, w.__errors);
      return [notes.length, Math.round(loudest * 100) / 100, Math.max(0, ...notes) > 2];
    };
    ok("the chime rings once: three notes", (await chimes({ sound_volume: 60 })).join() === "3,0.18,false", await chimes({ sound_volume: 60 }));
    ok("...or as often and as loud as the student wants", (await chimes({ sound_volume: 100, chime_times: 3 })).join() === "9,0.3,true", await chimes({ sound_volume: 100, chime_times: 3 }));
    ok("...or not at all", (await chimes({ sound_enabled: false }))[0] === 0 && (await chimes({ sound_volume: 0 }))[0] === 0);
  }
  {
    const wake = (w, refuse) => { w.__locks = []; Object.defineProperty(w.navigator, "wakeLock", { value: { request: async (what) => {
      await nextTurn();                                                 // (browsers take a moment)
      if (refuse) throw new Error("the battery is low"); const lock = { what, released: false, release() { this.released = true; } }; w.__locks.push(lock); return lock; } } }); };
    const held = (w) => w.__locks.filter(l => !l.released).length;
    const w = load({ prefs: { keep_awake: true } }); wake(w); await settle(w);
    ok("the screen may go dark before the session", held(w) === 0);
    await start(w);
    ok("it stays on while the timer runs", held(w) === 1 && w.__locks[0].what === "screen");
    come(w, false); await settle(w); come(w, true); await settle(w);
    ok("...also after another tab was looked at", held(w) === 1, w.__locks);
    w.later(MINUTE); await settle(w);
    ok("...with one lock, not one for every second", held(w) === 1 && w.__locks.length === 2, w.__locks.length);
    $(w, "#btnPause").click(); (await post(w, "pause")).answer({ success: true, paused_at: iso(Date.now()) }); await settle(w);
    ok("a pause lets it go dark", held(w) === 0 && /^paused/.test(shows(w)), [held(w), shows(w)]);
    $(w, "#btnPrimary").click(); (await post(w, "resume")).answer({ success: true, total_paused_seconds: 0 }); await settle(w);
    w.eval("isRunning = false; updateButtonUI(); isRunning = true; updateButtonUI(); updateButtonUI(); isRunning = false; updateButtonUI();"); await settle(w);
    ok("...also if that happens before the browser has answered", held(w) === 0, w.__locks);
    w.eval("isRunning = true; updateButtonUI(); updateButtonUI();"); await settle(w);
    ok("...and two reasons to ask are one lock", held(w) === 1, w.__locks);
    const v = load(); wake(v); await settle(v); await start(v);
    ok("nobody else's screen is kept on", v.__locks.length === 0);
    const low = load({ prefs: { keep_awake: true } }); wake(low, true); await settle(low); await start(low);
    ok("a browser that refuses doesn't stop the timer", /^running/.test(shows(low)) && !low.__errors.length, low.__errors);
  }
  {
    const press = (w, key, code = "") => w.document.body.dispatchEvent(new w.KeyboardEvent("keydown", { key, code, bubbles: true, cancelable: true }));
    const w = load({ prefs: { keyboard_shortcuts: false } }); await settle(w); await start(w);
    press(w, " ", "Space"); await settle(w);
    ok("without shortcuts the space bar doesn't pause", !w.__posts.some(p => /pause/.test(p.url)) && /^running/.test(shows(w)));
    press(w, "Escape");
    ok("...but Esc still leads out of the full view", !$(w, "body").classList.contains("fx-zen"));
    const v = load(); await settle(v); await start(v); press(v, " ", "Space");
    ok("with them it does", (await post(v, "pause")).url === "/focus/pause");
  }
  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})();
