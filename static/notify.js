/* Notifications on every signed-in page: the bell at the top (partials/bell.html) with what there was to tell lately, and this browser's
 * part in the reminders that come while Syllabix is closed. (backend/reminder_clock.py sends those, service-worker.js shows them.)
 *   SPNotify.state()           can this browser show them, and does it? "on", "off", or why not (see advice)
 *   SPNotify.advice()          the same for the student: {text, steps, button}
 *   SPNotify.turnOn()          asks for permission and registers this browser. Only right after a tap or a click: no browser asks otherwise.
 *                              Gives back what went wrong, or nothing
 *   SPNotify.turnedOff()       this browser was taken off the list in the settings
 *   SPNotify.show(title, body, at)  the focus timer was over then: a notification by the page itself, if the server's doesn't come
 *   SPNotify.onBreak(seconds)  the server minds the timer of a break as well, because a page sleeps when the phone is locked. null: it is over
 *   SPNotify.remind({...})     the switch "Remind me" of a task or an event. It is locked while the settings have turned its kind off
 * document "notify:change" tells that this browser was turned on or off. */
(function () {
    "use strict";
    const bell = document.getElementById("bell");
    if (!bell) return;
    const $ = selector => bell.querySelector(selector), button = $("#bellBtn"), panel = $("#bellPanel"), dot = $("#bellDot");
    const PREFS = window.APP_PREFS || {}, known = JSON.parse(bell.dataset.bell);         // {key, on, student, newest, unread}
    const WORKER = "/service-worker.js", LOOK_EVERY = 60000, STAYS_SECONDS = 20, AT_FIRST = 1500, ASK_AFTER = 4000;
    const TIMER = "syllabix-timer", SERVER_HAS = 10000, STILL_NEW = 120000, CLOCKS_DIFFER = 5000;
    const HERE = "sp_notify_student", CHECKED = "sp_notify_checked", SEEN = "sp_notify_seen", MET = "sp_notify_met", ASKED = "sp_notify_asked";
    const UA = navigator.userAgent, TOUCH = navigator.maxTouchPoints > 1;
    const APPLE = /iPhone|iPod/.test(UA) ? "iPhone" : /iPad/.test(UA) || (/Macintosh/.test(UA) && TOUCH) ? "iPad" : "";
    const SAFARI = /AppleWebKit/.test(UA) && !/Chrom/.test(UA);
    const INSTALLED = navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
    let on = known.on, unread = known.unread, notices = null, missing = false, wrong = "", working = false, said = null, timerToldAt = 0;

    function store(key, value) {
        try {
            if (value === undefined) return localStorage.getItem(key);
            if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
        } catch (_) { /* a browser that stores nothing forgets, that is all */ }
        return null;
    }
    const make = (tag, className, ...inside) => { const node = document.createElement(tag); if (className) node.className = className; node.append(...inside.filter(Boolean)); return node; };
    const icon = name => { const box = document.createElement("template"); box.innerHTML = `<svg class="ic" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`; return box.content.firstChild; };

    async function send(url, body) {
        const token = document.querySelector('meta[name="csrf-token"]');
        const response = await fetch(url, body === undefined ? { headers: { "X-Requested-With": "XMLHttpRequest" } } : {
            method: "POST", body: JSON.stringify(body),
            headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": token ? token.content : "" }
        });
        const answer = await response.json().catch(() => ({}));
        if (!response.ok) throw Object.assign(new Error(answer.error || "That didn’t work. Please try again."), { status: response.status });
        return answer;
    }

    // ------------------------------------------------------------------
    // Can this browser do it?
    // ------------------------------------------------------------------
    /** Is it older than iOS or iPadOS 16.4? That brought this, too, and to every browser there. What they call themselves can't be trusted: an iPad
     *  says that it is a Mac, and Chrome there that it is Safari 11. */
    const tooOld = () => !("userActivation" in navigator);

    function state() {
        if (PREFS.demo) return "demo";
        if (!window.isSecureContext) return "insecure";
        if (!("serviceWorker" in navigator && "PushManager" in window && "Notification" in window)) {
            if (!APPLE) return "unsupported";
            return tooOld() ? "old" : INSTALLED ? "unsupported" : "install";
        }
        if (Notification.permission === "denied") return "blocked";
        return on && Notification.permission === "granted" ? "on" : "off";
    }

    function unblocking() {
        if (APPLE) return [`Open the Settings of your ${APPLE}, then Notifications, then Syllabix.`, "Allow notifications there, and come back."];
        if (SAFARI) return ["In the menu Safari, open Settings, then Websites, then Notifications.", "Choose Allow for this site, and reload this page."];
        if (/Android/.test(UA)) return ["Tap the icon beside the address, then Permissions.", "Allow notifications, and reload this page."];
        return ["Click the icon on the left of the address.", "Allow notifications there, and reload this page."];
    }

    function advice() {
        const instead = " You still see your reminders here, and what’s due tomorrow can come by mail.";
        const closed = "also while Syllabix is closed." + (SAFARI || /Android/.test(UA) ? "" : " Only your browser has to be running.");        // elsewhere the system takes them in
        return {
            on: { text: "This device shows your reminders, " + closed },
            off: { text: "Get your reminders on this device, " + closed, button: "Turn on" },
            blocked: { text: "This browser blocks notifications from Syllabix. To allow them:", steps: unblocking() },
            install: { text: `On an ${APPLE}, notifications need Syllabix on the Home Screen:`,
                       steps: ["Tap Share (in some versions it’s behind the three dots).", "Scroll down and choose “Add to Home Screen”.", "Open Syllabix from there, log in, and tap the bell once more."] },
            old: { text: `Notifications need ${APPLE === "iPad" ? "iPadOS" : "iOS"} 16.4 or newer. You can update it in the Settings of your ${APPLE}, under General.${instead}` },
            unsupported: { text: `This browser has no notifications. Chrome, Edge, Firefox and Safari have them, but not in a private window.${instead}` },
            insecure: { text: `Notifications only work at an address that begins with https.${instead}` },
            demo: { text: "In the demo your reminders stay here. With an account of your own they come to your phone, too." }
        }[state()];
    }

    // ------------------------------------------------------------------
    // This device, on and off
    // ------------------------------------------------------------------
    /** Older versions of Safari take a function and give nothing back. */
    const askPermission = () => new Promise(resolve => {
        const asked = Notification.requestPermission(resolve);
        if (asked) asked.then(resolve, () => resolve("denied"));
    });

    const ready = async () => { await navigator.serviceWorker.register(WORKER); return navigator.serviceWorker.ready; };

    const ourKey = () => Uint8Array.from(atob(known.key.replace(/-/g, "+").replace(/_/g, "/")), letter => letter.charCodeAt(0));
    /** Was it made for this server as it is now? It has another key if the site's owner has changed SECRET_KEY. */
    function fits(subscription) {
        const theirs = subscription.options && subscription.options.applicationServerKey;
        return !theirs || String(new Uint8Array(theirs)) === String(ourKey());
    }

    async function register() {
        const worker = await ready();
        let subscription = await worker.pushManager.getSubscription();
        if (subscription && !fits(subscription)) { await subscription.unsubscribe(); subscription = null; }
        if (!subscription) {
            on = false;                                     // without one nothing comes here, whatever the server thinks
            subscription = await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: ourKey() });
        }
        await send("/api/notifications/devices", { ...subscription.toJSON(), touch: TOUCH });
        store(HERE, String(known.student));
        store(CHECKED, today());
        changed(true);
    }

    async function turnOn() {
        const answer = await askPermission();               // first of all: Safari only asks as long as nothing else was waited for
        if (answer === "denied") return "Your browser didn’t allow it. " + unblocking().join(" ");
        if (answer !== "granted") return "Your browser needs your OK first. Try again, and choose Allow.";
        try {
            await register();
            return "";
        } catch (error) {
            if (error.status) return error.message;                             // from our server
            return navigator.brave ? "In Brave, first turn on “Use Google services for push messaging” in its settings, under Privacy."
                : "Your browser couldn’t reach its notification service. Check your connection, and try again.";
        }
    }

    async function turnedOff() {
        store(HERE, null);
        changed(false);
        const worker = await navigator.serviceWorker.getRegistration(WORKER), subscription = worker && await worker.pushManager.getSubscription();
        if (subscription) await subscription.unsubscribe();
    }

    function changed(now) {
        on = now;
        document.dispatchEvent(new CustomEvent("notify:change"));
        render();
        watch();
    }

    /** Once a day, and after logging in again: a browser may have lost its subscription, and the server forgets those that didn't answer. */
    const today = () => new Date().toDateString();
    async function repair() {
        if (store(HERE) !== String(known.student) || !["on", "off"].includes(state()) || Notification.permission !== "granted") return;
        if (on && store(CHECKED) === today()) return;
        try { await register(); } catch (_) { changed(on); }                    // if it isn't on any more, the bell offers it again
    }

    // ------------------------------------------------------------------
    // The bell
    // ------------------------------------------------------------------
    const ICONS = { due_tomorrow: "clock", due_soon: "clock", blocks: "timer", events: "calendar-days", morning: "sunrise", reviews: "brain", weekly: "refresh-cw", calendars: "plug-zap" };

    /** By the student's own clock and calendar: this device may be in another time zone. */
    function ago(at) {
        const minutes = Math.floor((Date.now() - Date.parse(at)) / 60000), TEXT = window.SPText, zone = TEXT.zone(PREFS.timezone);
        if (minutes < 1) return "Just now";
        if (minutes < 60) return `${minutes} min ago`;
        const then = new Date(at), dayOf = moment => Date.parse(TEXT.date(moment, zone)), days = Math.round((dayOf(new Date()) - dayOf(then)) / 86400000);
        return (days ? days === 1 ? "Yesterday, " : TEXT.date(then, { weekday: "short", month: "short", day: "numeric", ...zone }) + ", " : "") + TEXT.time(then, zone);
    }

    const isOpen = () => !panel.hidden;

    function deviceCard() {
        const now = state(), { text, steps, button: label } = advice();
        if (now === "on") return null;
        const card = make("div", "bell-device", make("p", "", text));
        if (steps) card.append(make("ol", "", ...steps.map(step => make("li", "", step))));
        if (label) {
            const press = make("button", "btn btn-primary btn-sm", working ? "One moment…" : label);
            press.type = "button";
            press.id = "bellTurnOn";
            press.disabled = working;
            press.addEventListener("click", begin);
            card.append(press);
        }
        if (wrong) card.append(Object.assign(make("p", "bell-wrong", wrong), { role: "alert" }));
        return card;
    }

    async function begin() {
        const asked = turnOn();                             // before anything is drawn anew
        wrong = "";
        working = true;
        render();
        wrong = await asked;
        working = false;
        render();
        if (!wrong) window.SPToast.show("This device reminds you from now on.", { kind: "success" });
        else if (!isOpen()) open(true);                     // it began with the question at the bottom of the page
    }

    function render() {
        dot.hidden = !unread && !(["off", "install"].includes(state()) && !store(MET));
        button.setAttribute("aria-label", unread ? `Notifications, ${unread} new` : "Notifications");
        if (!isOpen()) return;
        const inside = panel.contains(document.activeElement);
        const list = !notices ? make("p", "bell-empty", missing ? "Your reminders can’t be shown right now." : "Loading…") : !notices.length ? make("p", "bell-empty", "Nothing yet. What you’re reminded of shows up here, too.")
            : make("ul", "bell-list", ...notices.map(notice => {
                const link = make("a", "bell-item" + (notice.seen ? "" : " is-new"), icon(ICONS[notice.kind] || "bell"),
                                  make("span", "", make("strong", "", notice.title), make("span", "", notice.body), make("small", "", ago(notice.created_at))));
                link.href = `/notifications/${notice.id}`;
                return make("li", "", link);
            }));
        $("#bellBody").replaceChildren(...[deviceCard(), list].filter(Boolean));
        if (inside && !panel.contains(document.activeElement)) panel.focus({ preventScroll: true });          // what had the focus was drawn anew
    }

    function open(show) {
        panel.hidden = !show;
        button.setAttribute("aria-expanded", String(show));
        if (!show) return;
        if (said) said.close();                             // what it says is in here
        store(MET, "1");
        render();
        panel.focus({ preventScroll: true });
        refresh(true);
    }
    function close(back) {
        if (!isOpen()) return;
        open(false);
        if (back) button.focus();
    }
    button.addEventListener("click", () => open(!isOpen()));
    $("#bellClose").addEventListener("click", () => close(true));
    bell.addEventListener("keydown", event => {
        if (event.key !== "Escape" || !isOpen()) return;
        event.stopPropagation();                            // it closes this, and nothing behind it
        close(true);
    });
    bell.addEventListener("focusout", event => { if (event.relatedTarget && !bell.contains(event.relatedTarget)) close(); });
    document.addEventListener("click", event => { if (event.target.isConnected && !event.target.closest("#bell")) close(); });

    /** What is new? If this device doesn't show notifications, the page says it. `looking`: the student has the list before their eyes. */
    async function refresh(looking) {
        let answer;
        try { answer = await send("/api/notifications"); } catch (error) {
            if ([401, 403].includes(error.status)) stop();                      // logged out in another tab (toast.js says so)
            missing = true;
            render();
            return;
        }
        missing = false;
        const last = Math.max(known.newest, Number(store(SEEN)) || 0), fresh = answer.notices.filter(notice => notice.id > last && !notice.seen);
        notices = answer.notices;
        unread = answer.unread;
        if (fresh.length) store(SEEN, String(fresh[0].id));                     // (another tab doesn't have to say it again)
        if (looking && isOpen()) {
            if (unread) send("/api/notifications/read", { id: notices[0].id }).catch(() => null);
            render();                                                           // with the new ones marked for this time
            unread = 0;
            dot.hidden = true;
        } else {
            render();
            if (fresh.length && state() !== "on" && !document.hidden) say(fresh);
        }
    }

    function say(fresh) {
        const [first] = fresh, many = fresh.length > 2;
        said = window.SPToast.show(many ? `${fresh.length} new reminders. ${first.title}` : fresh.map(n => n.title + (n.body ? ` (${n.body})` : "")).join(" · "), {
            seconds: STAYS_SECONDS, label: "Open", run: () => { if (fresh.length > 1) open(true); else window.location.href = `/notifications/${first.id}`; }
        });
    }

    let timer = null, stopped = false;
    function watch() {
        clearInterval(timer);
        if (!stopped && !document.hidden && state() !== "on") timer = setInterval(refresh, LOOK_EVERY);      // else the service worker says when
    }
    function stop() { stopped = true; clearInterval(timer); }

    document.addEventListener("visibilitychange", () => {
        watch();
        if (document.hidden) return;
        seen();
        if (!stopped) refresh();
    });
    const seen = () => { if (navigator.clearAppBadge) navigator.clearAppBadge().catch(() => null); };        // the number on the app's icon

    /** Once in every browser, and not while something else is in front. The bell keeps a dot until it was opened for the first time. On an iPhone
     *  that needs the app first, install.js asks for that. */
    function ask() {
        const now = state();
        if (said || store(MET) || store(ASKED) || !(now === "off" || now === "install" && APPLE === "iPad") || !PREFS.notify || !/^\/(dashboard|planner)\/?$/.test(location.pathname)) return;
        if (document.hidden || window.SPShell.isBusy() || document.querySelector("#installBanner:not([hidden])")) return;
        store(ASKED, "1");
        said = window.SPToast.show("Syllabix can remind you on this device, also while it’s closed.", {
            seconds: STAYS_SECONDS, label: now === "off" ? "Turn on" : "Show me how", run: now === "off" ? begin : () => open(true)
        });
    }

    // ------------------------------------------------------------------
    // The focus timer
    // ------------------------------------------------------------------
    const timerCounts = () => PREFS.notify && PREFS.notify_timer_end;

    /** The server says it at the same moment, also to a phone in a pocket. So this is for a device that isn't turned on, and for when nothing comes from
     *  there. If it does later, it takes the place of this one: it has the same tag and the same words. */
    async function show(title, body, at) {
        if (!timerCounts() || !("Notification" in window) || Notification.permission !== "granted") return;
        if (Date.now() - at > STILL_NEW) return;                                // the page was asleep, and now they have it before their eyes
        const told = () => timerToldAt > at - CLOCKS_DIFFER;
        if (state() === "on" && !told()) await new Promise(go => setTimeout(go, SERVER_HAS));
        if (told()) return;
        const options = { body, tag: TIMER, icon: "/static/icon-192.png", badge: "/static/badge-96.png", silent: PREFS.notify_sound === false,
                          data: { url: "/focus", page: "/focus" } };
        try {
            await (await ready()).showNotification(title, options);             // the only way on Android
        } catch (_) {
            try { new Notification(title, options); } catch (__) { /* this browser won't */ }
        }
    }

    function onBreak(seconds) {
        if (timerCounts()) send("/api/notifications/break", { seconds: seconds === null ? null : Math.max(1, Math.round(seconds)) }).catch(() => null);
    }

    // ------------------------------------------------------------------
    // "Remind me"
    // ------------------------------------------------------------------
    const plain = name => String(name || "").replace(/\s+/g, " ").trim().toLowerCase();
    const isMuted = name => plain(name) !== "" && (PREFS.notify_muted || []).some(muted => plain(muted) === plain(name));

    async function mute(name, muted) {
        PREFS.notify_muted = (await send("/api/notifications/mute", { name, muted })).muted;
    }

    const KINDS = { task: ["notify_due_tomorrow", "notify_due_soon", "notify_blocks"], block: ["notify_blocks"], event: ["notify_events"] };
    const NAMES = { task: "Deadlines and study blocks", block: "Study blocks", event: "Events" };

    /** Why the settings have the last word here: {text, link}, or null. */
    function lock({ what, course, name, connected }) {
        if (!PREFS.notify) return { text: "Notifications are turned off in the settings.", link: "notify" };
        if (!KINDS[what].some(kind => PREFS[kind])) return { text: `${NAMES[what]} are turned off in the settings.`, link: KINDS[what][0] };
        if (connected && !PREFS.notify_connected) return { text: "Events of connected calendars are turned off in the settings.", link: "notify_connected" };
        if (isMuted(course) && plain(course) !== plain(name)) return { text: `“${course}” is turned off in the settings.`, link: "notify_muted" };
        return null;
    }

    function when(what, due) {
        const before = minutes => (Number(minutes) ? `${window.SPText.duration(Number(minutes))} before` : "");
        if (what === "task") {
            const times = due && [PREFS.notify_due_tomorrow && "the evening before", PREFS.notify_due_soon && `${before(PREFS.due_soon_minutes)} it’s due`].filter(Boolean).join(", and ");
            return times ? times[0].toUpperCase() + times.slice(1) + "." : "Before each of its study blocks.";
        }
        const time = before(what === "block" ? PREFS.blocks_minutes : PREFS.events_minutes);
        return time ? `${time} it begins.` : "When it begins.";
    }

    /** `on`: as it is now. `change(on)` does it, and may give a promise: if that fails, the switch goes back and the reason is said. `due`: does the
     *  task have a deadline? `name`: of an event, if this is the switch for all with this name. `note`: more about what it counts for. */
    function remind({ what, course, name, connected, due, on: wanted, change, note, attributes }) {
        const locked = lock({ what, course, name, connected }), box = make("div", "remind" + (locked ? " is-locked" : ""));
        const toggle = make("button", "mini-switch"), words = make("p", "remind-when"), id = "remindWhen" + Math.random().toString(36).slice(2);
        const settings = Object.assign(make("a", "", locked ? "Open the settings" : "Change when"), { href: `/settings#${locked ? locked.link : KINDS[what].find(kind => PREFS[kind])}` });
        const draw = () => toggle.setAttribute("aria-checked", String(!locked && wanted));
        words.id = id;
        words.append(...(locked ? [icon("lock"), locked.text + " "] : [when(what, due) + " " + (note ? note + " " : "")]), settings);
        Object.assign(toggle, { type: "button" });
        Object.entries({ role: "switch", "aria-label": "Remind me", "aria-describedby": id, ...(locked ? { "aria-disabled": "true" } : {}), ...attributes }).forEach(([key, value]) => toggle.setAttribute(key, value));
        toggle.addEventListener("click", async () => {
            if (locked) return;
            wanted = !wanted;
            draw();
            try { await change(wanted); } catch (error) {
                wanted = !wanted;
                draw();
                window.SPToast.error("Couldn’t change that: " + error.message);
            }
        });
        draw();
        box.append(make("div", "remind-line", toggle, make("span", "", "Remind me")), words);
        return box;
    }

    // ------------------------------------------------------------------
    // Go
    // ------------------------------------------------------------------
    window.SPNotify = { state, advice, turnOn, turnedOff, show, onBreak, isMuted, mute, remind };
    if ("serviceWorker" in navigator) {
        navigator.serviceWorker.addEventListener("message", ({ data }) => {
            if (data.type === "syllabix-open") window.location.href = data.url;             // the tap on a notification was meant to lead there
            if (data.type !== "syllabix-notice") return;
            if (data.tag === TIMER) timerToldAt = Date.now();
            refresh(isOpen());
        });
        if (SAFARI && navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage("here");
    }
    render();
    seen();
    watch();
    setTimeout(() => { repair(); if (state() !== "on") refresh(); }, AT_FIRST);
    setTimeout(ask, ASK_AFTER);
})();
