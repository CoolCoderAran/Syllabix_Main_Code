/* Settings page controller.
 *
 * Every control in settings.html carries data-setting="<key>". This file keeps a draft of all values, tracks what differs from the
 * last saved copy, saves through POST /api/settings and keeps the previews in step. What is valid, the server alone knows.
 *
 * One section shows at a time: the one in the address, /settings#focus. The name of a row or a setting is an address as well,
 * /settings#focus_sound. The search and "Changed by you" go through all sections at once.
 */
(function () {
    "use strict";

    // ------------------------------------------------------------------
    // Boot data and tiny helpers
    // ------------------------------------------------------------------
    const TEXT = window.SPText;                       // prefs.js: numbers, lengths and dates as on every page
    const boot = JSON.parse(document.getElementById("settings-data").textContent);
    const DEFAULTS = boot.defaults;                  // of the settings that can go back to one: not the student's name, for example
    let server = Object.assign({}, boot.settings);   // last saved values
    const draft = Object.assign({}, boot.settings);  // what the controls show now

    const $ = (selector, root) => (root || document).querySelector(selector);
    const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));
    const zone = () => TEXT.zone(server.timezone);                // days and times are the student's own, wherever this device is
    const dayOf = (at, options) => TEXT.date(new Date(at), { ...options, ...zone() });
    const csrfToken = () => (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    const pick = (from, keys) => Object.fromEntries(keys.map(key => [key, from[key]]));
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

    const main = $("#settingsMain"), shell = $("#settingsShell");
    const controls = new Map();   // key -> element (the week has two keys)
    const keysOf = el => el.dataset.setting.split(" ");
    $$("[data-setting]").forEach(el => keysOf(el).forEach(key => controls.set(key, el)));

    let saving = false;

    // ------------------------------------------------------------------
    // API
    // ------------------------------------------------------------------
    class ApiError extends Error {
        constructor(message, status, fields) {
            super(message);
            this.status = status;
            this.fields = fields || {};
        }
    }

    async function api(url, body, method) {
        const options = {
            method: method || (body === undefined ? "GET" : "POST"),
            headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRF-Token": csrfToken() }
        };
        if (body !== undefined) {
            options.headers["Content-Type"] = "application/json";
            options.body = JSON.stringify(body);
        }

        let response;
        try {
            response = await fetch(url, options);
        } catch (_) {
            throw new ApiError("Syllabix can’t be reached. Check your connection.", 0);
        }

        let payload = {};
        try { payload = await response.json(); } catch (_) { /* non-JSON error page */ }

        if (!response.ok) {                          // (logged out in another tab: toast.js says so, and nothing typed here is lost)
            throw new ApiError(
                payload.error || payload.message || "That didn’t work. Please try again.",
                response.status,
                payload.fields
            );
        }
        return payload;
    }

    // ------------------------------------------------------------------
    // Toasts and confirm dialog
    // ------------------------------------------------------------------
    function toast(message, type, undo) {
        window.SPToast.show(message, { kind: type, undo });
    }

    function confirmDialog({ title, body, okLabel, danger }) {
        const dialog = $("#confirmDialog");
        $("#confirmTitle").textContent = title;
        $("#confirmBody").textContent = body;
        const ok = $("#confirmOk");
        ok.textContent = okLabel || "Confirm";
        ok.className = "sbtn " + (danger === false ? "sbtn-primary" : "sbtn-danger");
        dialog.returnValue = "";
        return new Promise(resolve => {
            dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
            dialog.showModal();
        });
    }

    // ------------------------------------------------------------------
    // Reading and writing controls
    // ------------------------------------------------------------------
    const checkbox = {
        read: el => el.checked,
        write: (el, on) => { el.checked = Boolean(on); }
    };
    const choice = {                                 // a radiogroup of buttons
        read: el => ($('[aria-checked="true"]', el) || { dataset: {} }).dataset.value,
        write(el, value) {
            const buttons = $$('[role="radio"]', el), wanted = buttons.find(button => button.dataset.value === String(value));
            buttons.forEach(button => {
                button.setAttribute("aria-checked", String(button === wanted));
                button.tabIndex = button === (wanted || buttons[0]) ? 0 : -1;       // one stop in the tab order, also for an unknown value
            });
        }
    };
    const week = {                                   // work_days "0,1,2" and day_hours {"5": ["10:00", "18:00"]}, Monday = 0
        days: el => $$("[data-day]", el).map(row => ({ day: row.dataset.day, row, kind: $("select", row), times: $$("input", row) })),
        read(el, key) {
            const days = week.days(el);
            if (key === "work_days") return days.filter(d => d.kind.value !== "none").map(d => d.day).sort().join();
            return Object.fromEntries(days.filter(d => d.kind.value === "own").map(d => [d.day, d.times.map(time => time.value)]));
        },
        write(el) {
            week.days(el).forEach(({ day, kind, times }) => {
                const own = draft.day_hours[day];
                kind.value = !draft.work_days.split(",").includes(day) ? "none" : own ? "own" : "usual";
                times.forEach((time, i) => { time.value = own ? own[i] : ""; });
            });
        }
    };
    const names = {                                  // a check for each, and the setting is the list of those that are off
        read: el => $$("input", el).filter(box => !box.checked).map(box => box.value),
        write(el, off) {
            const boxes = () => $$("input", el), is = (box, name) => box.value.toLowerCase() === name.toLowerCase();
            off.filter(name => !boxes().some(box => is(box, name))).forEach(name => {
                const label = $("#nameCheck").content.cloneNode(true);
                $("input", label).value = name;
                $("span", label).append(name);
                el.append(label);
            });
            boxes().forEach(box => { box.checked = !off.some(name => is(box, name)); });
        }
    };
    const field = {
        read: el => el.value.trim(),
        write: (el, value) => { el.value = value; }
    };
    const kindOf = el => el.type === "checkbox" ? checkbox : el.matches(".week") ? week : el.matches(".checks") ? names : el.matches('[role="radiogroup"]') ? choice : field;

    function readControl(key) {
        const el = controls.get(key), value = kindOf(el).read(el, key);
        return typeof server[key] === "number" && value !== "" ? Number(value) : value;
    }

    function writeControl(key) {
        const el = controls.get(key);
        kindOf(el).write(el, draft[key]);
    }

    /** Other values for some settings, as if the student had put them in. They still have to be saved. */
    function fill(values) {
        Object.assign(draft, values);
        Object.keys(values).forEach(key => {
            if (!controls.has(key)) return;
            writeControl(key);
            clearErrors(rowOf(key));
        });
        refresh();
    }

    const isDirty = key => !same(draft[key], server[key]);
    const isChanged = key => key in DEFAULTS && !same(draft[key], DEFAULTS[key]);
    const dirtyKeys = () => [...controls.keys()].filter(isDirty);
    const rowOf = key => controls.get(key).closest(".s-row");
    const keysIn = root => $$("[data-setting]", root).flatMap(keysOf);
    const changedRows = root => $$(".s-row", root).filter(row => keysIn(row).some(isChanged));         // one row is one setting to a student
    const firstControl = row => $('a, button:not([tabindex="-1"]), input, select, textarea', $(".s-row-control", row));

    // ------------------------------------------------------------------
    // Errors
    // ------------------------------------------------------------------
    /** key: a setting, whose row has a line for it, or a field of a form with a line of its own (data-error-for). */
    function showError(key, message) {
        const line = $(`[data-error-for="${key}"]`) || $(".field-error", rowOf(key)), el = controls.get(key);
        line.textContent = message;
        line.hidden = false;
        if (!el) return;
        rowOf(key).classList.add("has-error");
        if (el.matches("input, select, textarea")) el.setAttribute("aria-invalid", "true");
    }

    function clearErrors(root) {
        $$(".field-error", root).forEach(line => { line.textContent = ""; line.hidden = true; });
        $$("[aria-invalid]", root).forEach(el => el.removeAttribute("aria-invalid"));
        [root, ...$$(".has-error", root)].forEach(el => el.classList.remove("has-error"));
    }

    // ------------------------------------------------------------------
    // Previews and summaries
    // ------------------------------------------------------------------
    const positive = (value, fallback) => (value > 0 ? value : fallback);                   // while something else is typed
    const minutesOf = hhmm => { const [h, m] = String(hhmm).split(":").map(Number); return h * 60 + m; };       // "" is not a number

    function clock(hhmm) {                           // in the format on this page, which needn't be saved yet
        if (draft.time_format === "24h" || !hhmm) return hhmm;
        const [h, m] = hhmm.split(":");
        return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`;
    }

    const NUMBER_WORDS = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];

    function renderCycle() {
        const focus = positive(draft.default_focus_mins, 25), short = positive(draft.break_mins, 5), long = positive(draft.long_break_mins, 15);
        const every = Math.min(10, Math.max(2, Math.round(positive(draft.long_break_every, 4))));

        const segments = [];
        for (let i = 1; i <= every; i++) {
            segments.push({ kind: "focus", minutes: focus });
            segments.push(i < every ? { kind: "break", minutes: short } : { kind: "long", minutes: long });
        }
        const total = segments.reduce((sum, s) => sum + s.minutes, 0);

        $("#cycleStrip").replaceChildren(...segments.map(segment => {
            const el = document.createElement("div");
            el.className = "seg seg-" + segment.kind;
            el.style.flexGrow = String(segment.minutes);
            el.style.flexBasis = "0";
            el.title = TEXT.duration(segment.minutes);
            if (segment.minutes / total >= 0.04) el.textContent = segment.minutes;          // (the sentence below says that they are minutes)
            return el;
        }));

        $("#cycleSummary").textContent =
            `${NUMBER_WORDS[every]} ${focus}-minute sessions with ${short}-minute breaks, ` +
            `then a ${long}-minute long break. One full cycle takes ${TEXT.duration(total)}.`;
    }

    /** When study may be planned on a day, as study_hours.windows has it: [[from, to]] in minutes. */
    function hoursOf(day) {
        if (!draft.work_days.split(",").includes(day)) return [];
        const [from, to] = (draft.day_hours[day] || [draft.work_start, draft.work_end]).map(minutesOf);
        const [restFrom, restTo] = [draft.rest_start, draft.rest_end].map(minutesOf);
        const spans = restFrom < restTo ? [[from, Math.min(to, restFrom)], [Math.max(from, restTo), to]] : [[from, to]];
        return spans.filter(([a, b]) => a < b);
    }

    function renderWeek() {
        const peak = [draft.peak_start, draft.peak_end].map(minutesOf);
        let total = 0;
        const span = ([from, to], cls) => {
            const el = document.createElement("i");
            el.className = cls;
            el.style.left = from / 14.4 + "%";
            el.style.width = (to - from) / 14.4 + "%";
            return el;
        };
        week.days($("#f-week")).forEach(({ day, row, kind }) => {
            const spans = hoursOf(day), best = spans.map(([a, b]) => [Math.max(a, peak[0]), Math.min(b, peak[1])]).filter(([a, b]) => a < b);
            total += spans.reduce((sum, [a, b]) => sum + b - a, 0);
            row.dataset.kind = kind.value;
            $(".week-hours", row).textContent = kind.value === "none" ? "Free" : `${clock(draft.work_start)} to ${clock(draft.work_end)}`;
            $(".week-bar", row).replaceChildren(...spans.map(s => span(s, "")), ...best.map(s => span(s, "is-best")));
        });
        $("#weekScale").replaceChildren(...[0, 6, 12, 18, 24].map(hour => {
            const el = document.createElement("span");
            el.textContent = draft.time_format === "24h" ? hour : clock(`${hour % 24}:00`).replace(":00", "");
            return el;
        }));
        $("#weekSummary").textContent = total ? `${TEXT.duration(total)} a week to plan in, and never more than ${TEXT.duration(positive(draft.max_daily_minutes, 240))} of it a day.`
            : "There is no time left to plan study in.";
    }

    function renderPlannerPreview() {
        const priority = { 1: "high", 2: "medium", 3: "low" }[draft.default_priority];
        $("#plannerPreview").textContent = `A new task starts as ${priority} priority, about ${TEXT.duration(positive(draft.default_task_minutes, 30))} long, ` +
            `due at ${clock(draft.default_due_time)} under “${draft.default_subject || "General"}”.`;
    }

    function renderTimezonePreview() {
        const el = $("#tzPreview"), zone = draft.timezone;
        if (!zone) { el.textContent = ""; return; }
        try {
            const text = new Intl.DateTimeFormat("en-US", {
                timeZone: zone, weekday: "short", hour: "numeric", minute: "2-digit", hourCycle: draft.time_format === "24h" ? "h23" : "h12", timeZoneName: "short"
            }).format(new Date());
            el.textContent = `It’s ${text} there right now.`;
        } catch (_) {
            el.textContent = "That time zone isn’t known. Start typing a city, like America/New_York.";
        }
    }

    /** What stands beside a control: On and Off, 60%, = 1 h 30 min, how much has been typed. */
    function renderNotes() {
        $$(".switch").forEach(label => { $(".switch-state", label).textContent = $("input", label).checked ? "On" : "Off"; });
        $$(".range-line").forEach(line => {
            const { value, min, max } = $("input", line);
            line.style.setProperty("--filled", (value - min) / (max - min) * 100 + "%");
            $("output", line).textContent = value + "%";
        });
        $$(".input-unit").forEach(box => {
            const minutes = /^min/.test($("span", box).textContent) && Number($("input", box).value);
            $("output", box).textContent = minutes >= 60 ? `= ${TEXT.duration(minutes)}` : "";
        });
        $("#aboutCount").textContent = `${draft.ai_about.length} / ${controls.get("ai_about").maxLength} characters`;
    }

    // ------------------------------------------------------------------
    // Marks: unsaved, changed, back to the default
    // ------------------------------------------------------------------
    /** The default of a setting as the page says it: "25 min", "Best Fit", "8:00 AM". Nothing for the week. */
    function inWords(key) {
        const el = controls.get(key), value = DEFAULTS[key];
        if (typeof value === "boolean") return value ? "on" : "off";
        if (typeof value === "object" || el.matches(".week")) return "";
        const option = $$("option, [role=radio]", el).find(o => (o.dataset.value || o.value) === String(value));
        if (option) return ($("span:last-child", option) || option).textContent.trim();
        if (el.type === "range") return value + "%";
        if (el.type === "number") return `${value} ${el.nextElementSibling.textContent}`;
        return (el.type === "time" ? clock(value) : value) || "none";
    }

    function wayBack(row, keys) {
        const words = [...new Set(keys.map(inWords))];
        return "Back to " + (keys.length < 3 && words.every(Boolean) ? words.join($("[type=time]", row) ? " to " : ", ") : "how it was at first");
    }

    function renderMarks() {
        const dirty = new Set(dirtyKeys());
        $$(".s-row").forEach(row => {
            const keys = keysIn(row), back = $(".s-row-back", row);
            row.classList.toggle("is-dirty", keys.some(key => dirty.has(key)));
            if (!back || (back.hidden = !keys.some(isChanged))) return;
            back.title = wayBack(row, keys);
            back.setAttribute("aria-label", `${$(".s-row-label", row).textContent}: ${back.title}`);
        });
        $$("[data-restore]").forEach(button => { button.disabled = !keysIn(scopeOf(button)).some(isChanged); });
        $$("[data-nav]").forEach(link => {
            const section = $(`[data-section="${link.dataset.nav}"]`);
            $(".dirty-dot", link).hidden = !section || !keysIn(section).some(key => dirty.has(key));
        });
        $$("details", main).forEach(fold => {
            const changed = changedRows(fold).length, count = $(".fold-count", fold);
            count.hidden = !changed;
            count.textContent = `${changed} changed`;
        });
        const changed = changedRows(main).length;
        $("#changedCount").textContent = changed;
        $("#onlyChanged").disabled = !changed && !onlyChanged();

        $("#saveTray").hidden = dirty.size === 0;
        $("#saveTrayText").textContent = TEXT.count(dirty.size, "unsaved change");
        $("#saveBtn").disabled = $("#discardBtn").disabled = saving;
        $("#saveBtn").textContent = saving ? "Saving…" : "Save changes";
    }

    /** Rows that only count while another setting is on, or is something. */
    function renderNeeds() {
        $$("[data-needs]").forEach(row => {
            const [key, value] = row.dataset.needs.split("=");
            row.classList.toggle("is-idle", value ? draft[key] !== value : !draft[key]);
        });
    }

    /** What another switch has locked can still be read, but not changed. */
    function renderLocks() {
        $$("[data-lock]").forEach(el => {
            const locked = el.dataset.lock.split(" ").some(key => !draft[key]);
            if (el.matches(".s-row")) el.classList.toggle("is-locked", locked);
            else (el.matches("input, select") ? [el] : $$("input", el)).forEach(control => { control.disabled = locked; });
        });
    }

    let shown = {};                                  // the themes on this page, so that it sets them only when they change
    function previewLook() {
        window.AppPrefs.apply(draft);
        const themes = pick(draft, ["theme", "night_theme"]);
        if (same(themes, shown)) return;
        shown = themes;
        window.AppTheme.set(draft.theme, { persist: false });       // the button at the top follows
    }
    /* The button at the top saves a theme by itself, so for this page it is the saved one. */
    document.addEventListener("themechange", event => {
        if (!event.detail.kept) return;
        server.theme = event.detail.theme;
        fill({ theme: event.detail.theme });
    });

    function refresh() {
        renderCycle();
        renderWeek();
        renderPlannerPreview();
        renderTimezonePreview();
        renderNotes();
        renderNeeds();
        renderLocks();
        renderMarks();
        renderSound();
        previewLook();
    }

    // ------------------------------------------------------------------
    // Control events
    // ------------------------------------------------------------------
    function changed(el) {
        keysOf(el).forEach(key => { draft[key] = readControl(key); });
        clearErrors(el.closest(".s-row"));
        refresh();
    }

    new Set(controls.values()).forEach(el => {
        if (kindOf(el) !== choice) {
            el.addEventListener("input", () => changed(el));
            return;
        }
        const buttons = $$('[role="radio"]', el);
        buttons.forEach((button, index) => {
            button.addEventListener("click", () => {
                choice.write(el, button.dataset.value);
                changed(el);
            });
            button.addEventListener("keydown", event => {
                const forward = ["ArrowRight", "ArrowDown"].includes(event.key);
                const backward = ["ArrowLeft", "ArrowUp"].includes(event.key);
                if (!forward && !backward) return;
                event.preventDefault();
                const next = buttons[(index + (forward ? 1 : -1) + buttons.length) % buttons.length];
                next.focus();
                next.click();
            });
        });
    });

    /* A day that gets hours of its own starts with the usual ones. (Before the listener above reads it: that one is on the whole week.) */
    $$("#f-week select").forEach(select => select.addEventListener("input", () => {
        const { kind, times } = week.days($("#f-week")).find(d => d.kind === select);
        if (kind.value === "own" && !times[0].value) [times[0].value, times[1].value] = [draft.work_start, draft.work_end];
    }));

    $$("[data-preset]").forEach(button => button.addEventListener("click", () => fill(JSON.parse(button.dataset.preset))));
    const scopeOf = button => button.dataset.restore === "all" ? main : button.closest(".s-section");
    $$("[data-restore]").forEach(button => button.addEventListener("click", () => {
        const scope = scopeOf(button), count = changedRows(scope).length;
        fill(pick(DEFAULTS, keysIn(scope).filter(isChanged)));
        toast(`${TEXT.count(count, "setting")} went back to how ${count === 1 ? "it was" : "they were"} at first. Save to keep that.`);
    }));
    $$(".s-row-back").forEach(button => button.addEventListener("click", () => {
        const row = button.closest(".s-row");
        fill(pick(DEFAULTS, keysIn(row).filter(isChanged)));
        firstControl(row).focus();                              // the button is gone
    }));

    // ------------------------------------------------------------------
    // Save and discard
    // ------------------------------------------------------------------
    /** The answer to a request that has sent some of the draft. What was changed again since then stays as it is. */
    function adopt(settings, sent) {
        const banner = $("#spvb");                              // it speaks of the address that waited until now
        if (banner && (settings.email !== server.email || settings.new_email !== server.new_email)) banner.hidden = true;
        server = settings;
        if ($("#loggedInAs")) $("#loggedInAs").textContent = settings.email || settings.username;
        const name = settings.display_name || settings.username;                    // as partials/app_rail.html has it
        $(".rail-account-name").textContent = name;
        showNewAddress();
        $(".rail-account .avatar").textContent = [...name][0].toUpperCase();
        Object.keys(window.APP_PREFS).forEach(key => { if (key in settings) window.APP_PREFS[key] = settings[key]; });      // as other pages get them
        fill(pick(settings, Object.keys(sent).filter(key => same(draft[key], sent[key]))));
    }

    /** An address that waits until the link that went there is opened. Until then the old one counts, and that is what the field shows. */
    let watching = false;
    function showNewAddress() {
        const line = $("#newAddress");
        if (!line) return;                                      // a guest, or somebody who logs in with Google and has no password yet
        line.hidden = !server.new_email;
        $("#newAddressIs").textContent = server.new_email;
        if (!server.new_email || watching) return;
        watching = true;
        window.SPShell.keepFresh(lookAgain, lookAgain);
    }

    /** The link is opened in another tab, or on the phone. Whoever comes back here finds that it has worked, and not an old address to save. */
    async function lookAgain() {
        const before = server;
        if (!before.new_email || saving) return;
        try {
            const { settings } = await api("/api/settings");
            if (server !== before || saving) return;            // something was saved in the meantime
            adopt(settings, pick(before, Object.keys(before).filter(key => !same(before[key], settings[key]))));
        } catch (_) { /* no connection: the page stays as it is */ }
    }

    /* What Undo can't take back: the email to a new address, a chat that was deleted. */
    const FINAL = ["email", "ai_keep_days"];

    /** Whoever has the address can have the account, so the server wants the password for a new one: then a window asks for it, and calls
     *  this again. */
    async function save(password) {
        const keys = dirtyKeys(), changes = pick(draft, keys), before = pick(server, keys), days = Number(draft.ai_keep_days);
        if (saving || !keys.length) return;
        if (keys.includes("ai_keep_days") && days && !password && !await confirmDialog({
            title: `Delete chats that are older than ${days} days?`,
            body: "Conversations without a message for so long are deleted now, for good, on every device. Tasks and events they created are kept.",
            okLabel: "Save and delete"
        })) return;

        clearErrors(main);
        saving = true;
        renderMarks();
        try {
            const result = await api("/api/settings", password ? { changes, password } : { changes });
            adopt(result.settings, changes);
            addressDialog.close();
            if (keys.includes("email") && server.new_email) {
                toast(result.confirmation_sent ? `Open the link we’ve sent to ${server.new_email}. Then that’s your address.`
                    : `Confirm ${server.new_email}, and it’s your address: the top of the next page has a link for that.`, "success");
            } else if (keys.includes("email")) {
                toast(`Your address is ${server.email} now. ` + (result.confirmation_sent ? "Open the link we’ve sent there to confirm it."
                    : "Please confirm it: the top of the next page has a link for that."), "success");
            } else {
                toast(keys.length === 1 ? "Setting saved." : `${keys.length} settings saved.`, "success", keys.some(key => FINAL.includes(key)) ? null : () => putBack(before));
            }
        } catch (error) {
            if (error.fields.email_password) {
                askForPassword(password && error.fields.email_password);
                return;
            }
            addressDialog.close();
            const wrong = Object.keys(error.fields).filter(key => controls.has(key));
            wrong.forEach(key => showError(key, error.fields[key]));
            toast(error.message, "error");
            if (wrong.length) reveal($(".s-row.has-error", main));
        } finally {
            saving = false;
            renderMarks();
        }
    }

    async function putBack(before) {
        try {
            const now = pick(server, Object.keys(before));
            adopt((await api("/api/settings", { changes: before })).settings, now);
            toast("Undone.", "success");
        } catch (error) {
            toast(error.message, "error");
        }
    }

    const addressDialog = $("#addressDialog");
    /** message: what was wrong with the one before. */
    function askForPassword(message) {
        if (message) {                                          // the window stays, for another try
            showError("email_password", message);
            $("#address-password").select();
            return;
        }
        $("#addressNew").textContent = draft.email;
        $("#address-password").value = "";
        clearErrors(addressDialog);
        addressDialog.showModal();
    }
    $("#addressForm").addEventListener("submit", event => {
        event.preventDefault();
        clearErrors(addressDialog);
        const password = $("#address-password").value;
        if (password) save(password);
        else showError("email_password", "Enter your password.");
    });
    $("#address-password").addEventListener("input", () => clearErrors(addressDialog));
    $("#addressCancel").addEventListener("click", () => addressDialog.close());
    if ($("#keepAddress")) $("#keepAddress").addEventListener("click", async () => {
        try {
            adopt((await api("/api/settings", { changes: { email: server.email } })).settings, {});
            toast(`Your address stays ${server.email}.`, "success");
        } catch (error) {
            toast(error.message, "error");
        }
    });

    $("#saveBtn").addEventListener("click", () => save());
    $("#discardBtn").addEventListener("click", () => {
        fill(pick(server, dirtyKeys()));
        toast("Changes discarded.");
    });

    window.addEventListener("beforeunload", event => {
        if (dirtyKeys().length) { event.preventDefault(); event.returnValue = ""; }
    });

    // ------------------------------------------------------------------
    // Timezone helpers
    // ------------------------------------------------------------------
    (function fillTimezones() {
        const list = $("#timezoneList");
        let zones = [];
        try { zones = Intl.supportedValuesOf("timeZone"); } catch (_) { /* older browser */ }
        if (!zones.includes("UTC")) zones = ["UTC"].concat(zones);
        list.append(...zones.map(zone => Object.assign(document.createElement("option"), { value: zone })));
    })();

    $("#detectTimezone").addEventListener("click", () => {
        try {
            const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
            if (!detected) throw new Error("none");
            fill({ timezone: detected });
            toast(`Detected ${detected}. Save to keep it.`);
        } catch (_) {
            toast("Your browser doesn’t say which time zone this is. Please type it.", "error");
        }
    });
    setInterval(renderTimezonePreview, 30000);

    // ------------------------------------------------------------------
    // Sounds
    // ------------------------------------------------------------------
    $("#testChime").addEventListener("click", () => {
        if (!draft.sound_volume) toast("The volume is at 0%.");
        else if (!window.SPChime.play(draft.sound_volume, positive(draft.chime_times, 1))) toast("Your browser couldn’t play the sound.", "error");
    });

    const ambient = new Audio(), listenButton = $("#testSound");
    ambient.loop = true;
    const listening = () => listenButton.getAttribute("aria-pressed") === "true";
    const soundFile = () => `/static/audio/${draft.focus_sound === "none" ? "rain" : draft.focus_sound}.mp3`;      // (rain, to try the volume with)
    function renderSound() {
        ambient.volume = draft.focus_sound_volume / 100;
        if (listening() && ambient.getAttribute("src") !== soundFile()) listen(true);
    }
    function listen(on) {
        listenButton.setAttribute("aria-pressed", String(on));
        listenButton.textContent = on ? "Stop" : "Listen";
        if (!on) { ambient.pause(); return; }
        ambient.src = soundFile();                              // not before: nobody else has to download it
        ambient.play().catch(error => {
            if (error.name === "AbortError") return;            // another sound, or Stop, before this one had begun
            listen(false);
            toast("That sound doesn’t play right now. Try another one.", "error");
        });
    }
    listenButton.addEventListener("click", () => listen(!listening()));

    // ------------------------------------------------------------------
    // Notifications on this device, and all others (notify.js does the work)
    // ------------------------------------------------------------------
    const device = { on: $("#deviceOn"), test: $("#deviceTest"), off: $("#deviceOff"), list: $("#deviceList"), steps: $("#deviceSteps") };
    let here = null;                                            // the number of this one in the list

    function renderDevice() {
        const on = window.SPNotify.state() === "on", { text, steps, button } = window.SPNotify.advice();
        $("#deviceText").textContent = text;
        device.steps.hidden = !steps;
        device.steps.replaceChildren(...(steps || []).map(step => Object.assign(document.createElement("li"), { textContent: step })));
        device.on.hidden = !button;
        device.test.hidden = device.off.hidden = !on;
    }

    const hintLine = text => Object.assign(document.createElement("li"), { className: "hint", textContent: text });

    function deviceLine(found) {
        const line = document.createElement("li"), name = document.createElement("strong"), state = document.createElement("span"), button = document.createElement("button");
        const day = at => dayOf(at, { month: "short", day: "numeric" });
        name.textContent = found.name + (found.here ? " (this one)" : "");
        state.textContent = found.failing ? "Didn’t answer lately" : found.last_ok_at ? `Last notification ${day(found.last_ok_at)}` : `Turned on ${day(found.created_at)}`;
        Object.assign(button, { type: "button", className: "sbtn sbtn-quiet", textContent: "Remove" });
        button.setAttribute("aria-label", `Remove ${found.name}`);
        button.addEventListener("click", () => takeOff(found.id, button));
        line.className = found.failing ? "is-off" : "";
        line.append(name, state, button);
        return line;
    }

    function showDevices({ devices }) {
        here = (devices.find(found => found.here) || {}).id || null;
        device.list.replaceChildren(...(devices.length ? devices.map(deviceLine) : [hintLine("None yet.")]));
    }

    async function loadDevices() {
        try { showDevices(await api("/api/notifications/devices")); } catch (_) { device.list.replaceChildren(hintLine("They can’t be shown right now.")); }
    }

    async function takeOff(id, button) {
        const thisOne = id === here;
        button.disabled = true;
        try {
            showDevices(await api(`/api/notifications/devices/${id}/remove`, {}));
            if (thisOne) await window.SPNotify.turnedOff();
            toast("No more reminders on that device.", "success");
        } catch (error) {
            toast(error.message, "error");
        } finally {
            button.disabled = false;
        }
    }

    device.on.addEventListener("click", async () => {
        const asked = window.SPNotify.turnOn();                 // before anything else: a browser only asks right after a click
        device.on.disabled = true;
        const wrong = await asked;
        device.on.disabled = false;
        renderDevice();
        toast(wrong || "This device reminds you from now on.", wrong ? "error" : "success");
    });
    device.off.addEventListener("click", () => takeOff(here, device.off));
    device.test.addEventListener("click", async () => {
        device.test.disabled = true;
        try {
            await api("/api/notifications/devices/test", {});
            toast("Sent. It should be here in a few seconds.", "success");
        } catch (error) {
            toast(error.message, "error");
            loadDevices();
        } finally {
            device.test.disabled = false;
        }
    });
    document.addEventListener("notify:change", () => { renderDevice(); loadDevices(); });

    // ------------------------------------------------------------------
    // Password
    // ------------------------------------------------------------------
    const passwordForm = $("#passwordForm");
    const pwRules = {            // as in settings_store.password_is_secure and auth.js: letters of every alphabet count
        len: value => value.length >= 12,
        upper: value => /\p{Lu}/u.test(value),
        lower: value => /\p{Ll}/u.test(value),
        digit: value => /\p{Nd}/u.test(value),
        symbol: value => /[^\p{L}\p{N}]/u.test(value)
    };

    $("#pw-new").addEventListener("input", event => {
        $$("#pwRules li").forEach(item => item.classList.toggle("met", pwRules[item.dataset.rule](event.target.value)));
    });
    passwordForm.addEventListener("input", event => clearErrors(event.target.closest(".stack-item")));

    $("#pwToggle").addEventListener("click", event => {
        const show = event.currentTarget.getAttribute("aria-pressed") !== "true";
        event.currentTarget.setAttribute("aria-pressed", String(show));
        event.currentTarget.textContent = show ? "Hide passwords" : "Show passwords";
        $$('input[type="password"], input[data-was-password]', passwordForm).forEach(input => {
            input.type = show ? "text" : "password";
            input.toggleAttribute("data-was-password", show);
        });
    });

    passwordForm.addEventListener("submit", async event => {
        event.preventDefault();
        clearErrors(passwordForm);

        const current = $("#pw-current").value;
        const next = $("#pw-new").value;
        const confirm = $("#pw-confirm").value;

        if (!current) { showError("current_password", "Enter your current password."); return; }
        if (!Object.values(pwRules).every(rule => rule(next))) {
            showError("new_password", "Use 12+ characters with upper and lower case letters, a number and a symbol.");
            return;
        }
        if (next !== confirm) { showError("confirm_password", "The new passwords don’t match."); return; }

        const submit = $("#passwordSubmit");
        submit.disabled = true;
        try {
            const result = await api("/api/settings/password", {
                current_password: current, new_password: next, confirm_password: confirm
            });
            passwordForm.reset();
            $$("#pwRules li").forEach(item => item.classList.remove("met"));
            toast(result.message, "success");
        } catch (error) {
            Object.entries(error.fields || {}).forEach(([key, message]) => showError(key, message));
            toast(error.message, "error");
        } finally {
            submit.disabled = false;
        }
    });

    $("#revokeSessions").addEventListener("click", async () => {
        const approved = await confirmDialog({
            title: "Log out other devices?",
            body: "Every other browser and device has to log in again. You stay logged in here.",
            okLabel: "Log out others"
        });
        if (!approved) return;
        try {
            const result = await api("/api/settings/sessions/revoke", {});
            toast(result.message, "success");
        } catch (error) {
            toast(error.message, "error");
        }
    });

    // ------------------------------------------------------------------
    // Data: usage, clearing, deleting
    // ------------------------------------------------------------------
    function fillMeter(meter, used, limit) {
        const percent = Math.min(100, Math.round((used / limit) * 100));
        $("span", meter).style.width = percent + "%";
        meter.setAttribute("aria-valuenow", String(percent));
        meter.classList.toggle("is-high", percent >= 80 && percent < 100);
        meter.classList.toggle("is-full", percent >= 100);
    }

    async function loadUsage() {
        const spoken = $("#voiceUsageText");                    // (only where the chat has a microphone)
        try {
            const usage = await api("/api/settings/usage");
            $$("[data-usage]").forEach(el => {
                const value = usage[el.dataset.usage];
                el.textContent = Number.isFinite(value) ? TEXT.number(value) : "—";
            });

            const used = usage.ai_requests_today, limit = usage.ai_daily_limit;
            fillMeter($("#aiMeter"), used, limit);
            $("#aiUsageText").textContent = `${used} of ${limit} requests used today. You get new ones at midnight.`;
            if (!spoken) return;
            fillMeter($("#voiceMeter"), usage.voice_seconds_used, usage.voice_seconds_limit);
            spoken.textContent = `${Math.ceil(usage.voice_seconds_used / 60)} of ${usage.voice_seconds_limit / 60} min used. You get a new hour on ${usage.voice_renews}.`;
        } catch (error) {
            [$("#aiUsageText"), spoken].filter(Boolean).forEach(text => { text.textContent = "That can’t be shown right now."; });
        }
    }

    /** Older versions kept conversations in this browser, for a few hours without the student's name. */
    function forgetOldChats() {
        try {
            [String(server.username).toLowerCase(), "default"].forEach(name => localStorage.removeItem("terra_chat_history_" + name));
        } catch (_) { /* a browser that stores nothing has nothing left either */ }
    }

    const WHAT = { "completed-tasks": "task", "focus-history": "focus session", "achievements": "badge", "chat-history": "conversation" };
    $$("[data-clear]").forEach(button => {
        button.addEventListener("click", async () => {
            const approved = await confirmDialog({
                title: button.dataset.title,
                body: button.dataset.body,
                okLabel: "Delete"
            });
            if (!approved) return;
            button.disabled = true;
            try {
                const result = await api(`/api/settings/data/${button.dataset.clear}`, { confirm: true });
                if (button.dataset.clear === "chat-history") forgetOldChats();
                toast(result.removed ? `${TEXT.count(result.removed, WHAT[button.dataset.clear])} deleted.` : "There was nothing to delete.", "success");
                loadUsage();
            } catch (error) {
                toast(error.message, "error");
            } finally {
                button.disabled = false;
            }
        });
    });

    // Delete account
    const deleteDialog = $("#deleteDialog");
    const deleteForm = $("#deleteForm");
    const deletePassword = $("#del-password");
    const deleteConfirm = $("#del-confirm");
    const deleteSubmit = $("#deleteSubmit");

    const syncDeleteButton = () => {
        deleteSubmit.disabled = !(deleteConfirm.value.trim() === "DELETE" && (deletePassword.value || "optional" in deletePassword.dataset));
    };
    deleteForm.addEventListener("input", event => { clearErrors(event.target.closest(".stack-item")); syncDeleteButton(); });

    $("#deleteAccountBtn").addEventListener("click", () => {
        deleteForm.reset();
        clearErrors(deleteForm);
        syncDeleteButton();
        deleteDialog.showModal();
    });
    $("#deleteCancel").addEventListener("click", () => deleteDialog.close());

    deleteForm.addEventListener("submit", async event => {
        event.preventDefault();
        clearErrors(deleteForm);
        deleteSubmit.disabled = true;
        try {
            const result = await api("/api/settings/delete-account", {
                password: deletePassword.value,
                confirmation: deleteConfirm.value.trim()
            });
            window.location.href = result.redirect || "/";
        } catch (error) {
            Object.entries(error.fields || {}).forEach(([key, message]) => showError(key, message));
            if (!error.fields || !Object.keys(error.fields).length) toast(error.message, "error");
            syncDeleteButton();
        }
    });

    // ------------------------------------------------------------------
    // Google Calendar
    // ------------------------------------------------------------------
    const gcal = {
        pill: $("#gcalPill"), detail: $("#gcalDetail"),
        connect: $("#gcalConnect"), sync: $("#gcalSync"), disconnect: $("#gcalDisconnect")
    };

    function setGcalState(state, label, detail, buttons) {
        gcal.pill.dataset.state = state;
        gcal.pill.textContent = label;
        gcal.detail.textContent = detail || "";
        gcal.connect.hidden = !buttons.includes("connect");
        gcal.sync.hidden = !buttons.includes("sync");
        gcal.disconnect.hidden = !buttons.includes("disconnect");
    }

    /** "Synced Dec 25, 5:28 PM", or what is wrong with it. */
    function calendarState(connection) {
        const at = connection.last_synced_at;
        if (connection.status !== "connected") return connection.last_error || "Needs your attention";
        return at ? `${connection.is_file ? "Imported" : "Synced"} ${dayOf(at, { month: "short", day: "numeric" })}, ${TEXT.time(new Date(at), zone())}` : "Not synced yet";
    }

    async function loadCalendars() {
        const list = $("#otherCalendars"), line = (cls, ...parts) => { const li = document.createElement("li"); li.className = cls; li.append(...parts); return li; };
        let found;
        try {
            found = await api("/api/calendar/connections");
        } catch (error) {
            setGcalState("warn", "Unknown", "That couldn’t be checked. Try again in a moment.", []);
            list.replaceChildren(line("hint", "They can’t be shown right now."));
            return;
        }
        const google = found.connections.find(c => c.provider === "google"), others = found.connections.filter(c => c.provider !== "google");
        if (google) {
            const fine = google.status === "connected";
            setGcalState(fine ? "on" : "warn", fine ? "Connected" : "Needs attention", calendarState(google), fine ? ["sync", "disconnect"] : ["connect", "disconnect"]);
        } else if (!found.providers.some(p => p.id === "google" && p.configured)) {
            setGcalState("off", "Unavailable", "Google Calendar can’t be connected here yet.", []);
        } else {
            setGcalState("off", "Not connected", "Google asks you whether that’s all right.", ["connect"]);
        }
        list.replaceChildren(...(others.length ? others.map(c => {
            const name = document.createElement("strong"), state = document.createElement("span");
            name.textContent = c.name;
            state.textContent = calendarState(c);
            return line(c.status === "connected" ? "" : "is-off", name, state);
        }) : [line("hint", "None yet.")]));
    }

    gcal.connect.addEventListener("click", () => { window.location.href = "/api/calendar/google/connect"; });

    gcal.sync.addEventListener("click", async () => {
        gcal.sync.disabled = true;
        gcal.sync.textContent = "Syncing…";
        try {
            const result = await api("/api/calendar/google/sync", {});
            toast(result.message, "success");
            loadUsage();
        } catch (error) {
            toast(error.message, "error");
        } finally {
            gcal.sync.disabled = false;
            gcal.sync.textContent = "Sync now";
            loadCalendars();
        }
    });

    gcal.disconnect.addEventListener("click", async () => {
        const approved = await confirmDialog({
            title: "Disconnect Google Calendar?",
            body: "What came from Google goes from Syllabix, what you made here stays. In Google Calendar nothing changes.",
            okLabel: "Disconnect"
        });
        if (!approved) return;
        try {
            await api("/api/calendar/google/disconnect", {});
            toast("Google Calendar disconnected.", "success");
        } catch (error) {
            toast(error.message, "error");
        }
        loadCalendars();
    });

    // ------------------------------------------------------------------
    // One section at a time
    // ------------------------------------------------------------------
    const sections = () => $$(".s-section", main);

    /** No name: on a phone the list of all sections (settings.css), elsewhere the first one beside it. */
    function show(name) {
        const open = sections().find(section => section.dataset.section === name), section = open || sections()[0];
        shell.dataset.open = open ? name : "";
        sections().forEach(other => { other.hidden = other !== section; });
        $$("[data-nav]").forEach(link => link.setAttribute("aria-current", String(link.dataset.nav === section.dataset.section)));
        document.title = (open ? $("h2", open).textContent + " · " : "") + "Settings — Syllabix";
        listen(false);
        return section;
    }

    /** Where a setting is: its section, open at its row, with the focus on it. */
    function reveal(row) {
        stopFiltering();
        history.replaceState(null, "", "#" + show(row.closest(".s-section").dataset.section).dataset.section);
        const fold = row.closest("details");
        if (fold) fold.open = true;
        row.scrollIntoView({ block: "center" });
        (firstControl(row) || $("h2", row.closest(".s-section"))).focus({ preventScroll: true });          // (a list may be empty)
        row.classList.remove("is-found");
        void row.offsetWidth;                                   // so that it lights up again the next time
        row.classList.add("is-found");
    }

    /** What the address says. */
    function go(event) {
        const name = location.hash.slice(1), row = name && $$(".s-row", main).find(r => r.dataset.row === name || keysIn(r).includes(name));
        if (row) { reveal(row); return; }
        stopFiltering();
        const section = show(name);
        if (!event) return;                                     // the page has just opened
        window.scrollTo(0, 0);
        $("h2", section).focus({ preventScroll: true });
    }
    window.addEventListener("hashchange", go);

    // ------------------------------------------------------------------
    // The search, and "Changed by you"
    // ------------------------------------------------------------------
    const searchInput = $("#settingsSearch"), changedButton = $("#onlyChanged");
    const onlyChanged = () => changedButton.getAttribute("aria-pressed") === "true";

    function filter() {
        const words = searchInput.value.toLowerCase().split(/\s+/).filter(Boolean), filtering = words.length > 0 || onlyChanged();
        const started = filtering && !shell.classList.contains("is-filtering");
        let found = 0;
        shell.classList.toggle("is-filtering", filtering);
        sections().forEach(section => {
            const changed = changedRows(section), title = $("h2", section).textContent.toLowerCase(), wholeSection = words.every(word => title.includes(word));
            $$(".s-row", section).forEach(row => {
                row.hidden = !(wholeSection || words.every(word => row.dataset.keywords.includes(word))) || (onlyChanged() && !changed.includes(row));
            });
            $$(".s-group", section).forEach(group => {
                group.hidden = !$(".s-row:not([hidden])", group);
                if (group.matches("details")) group.open = filtering;
            });
            const hits = $$(".s-row:not([hidden])", section).length;
            found += hits;
            section.hidden = !hits;
            $(`[data-nav="${section.dataset.section}"]`).classList.toggle("is-hidden", !hits);
        });
        const status = $("#searchStatus"), what = words.length ? ` for “${searchInput.value.trim()}”` : "";
        status.hidden = !filtering;
        status.textContent = found ? `${TEXT.count(found, onlyChanged() ? "changed setting" : "setting")}${what}` :
            onlyChanged() ? `Nothing${what} is changed.` : `Nothing matches${what.replace(" for", "")}. Try a broader word like “timer” or “password”.`;
        if (!filtering) show(shell.dataset.open);
        else if (started) window.scrollTo(0, 0);
    }

    function stopFiltering() {
        searchInput.value = "";
        changedButton.setAttribute("aria-pressed", "false");
        if (shell.classList.contains("is-filtering")) filter();
        renderMarks();
    }

    searchInput.addEventListener("input", filter);
    searchInput.addEventListener("keydown", event => { if (event.key === "Escape") { stopFiltering(); searchInput.blur(); } });
    changedButton.addEventListener("click", () => {
        changedButton.setAttribute("aria-pressed", String(!onlyChanged()));
        filter();
        renderMarks();
    });
    $("#railNav").addEventListener("click", stopFiltering);     // also when the address stays the same

    document.addEventListener("keydown", event => {
        const target = event.target;
        const typing = target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));

        if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
            event.preventDefault();
            searchInput.focus();
            searchInput.select();
        } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
            event.preventDefault();
            save();
        }
    });

    // ------------------------------------------------------------------
    // Go
    // ------------------------------------------------------------------
    $("#memberSince").textContent = server.member_since ? dayOf(server.member_since, { year: "numeric", month: "long", day: "numeric" }) : "—";
    loadUsage();
    loadCalendars();
    renderDevice();
    if (!window.APP_PREFS.demo) loadDevices();                  // (a guest has none)
    $$(".is-demo [data-own-account]").forEach(el => el.remove());      // everything above has what it needs, and the search won't find them
    showNewAddress();
    fill(pick(server, [...controls.keys()]));
    go();
})();
