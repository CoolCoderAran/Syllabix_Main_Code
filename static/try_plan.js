/* The planner on the landing page (templates/home.html). It sends what the visitor has typed to POST /try-plan, where the app's own reader
 * and scheduler work it out (backend/try_plan.py), and draws the answer: a calendar on wide screens, a list on small ones.
 * A press on a day keeps it free and plans the rest again. "Keep this plan" takes everything along to the sign-up. */
(function () {
    "use strict";
    var box = document.getElementById("try");
    if (!box) return;
    var $ = function (id) { return document.getElementById(id); };
    var form = $("tpForm"), homework = $("tpHomework"), week = $("tpWeek"), says = $("tpSays"), problem = $("tpProblem"), tasks = $("tpTasks"), keep = $("tpKeep");
    var go = form.querySelector(".tp-go"), label = go.querySelector("span"), LABEL = label.textContent;
    var still = window.matchMedia("(prefers-reduced-motion: reduce)").matches, off = [], before = null, sent = null, asked = 0;

    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }
    function typed() {
        var here = "";
        try { here = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (e) { /* UTC then */ }
        return { homework: homework.value, free_from: $("tpFree").value, busy: $("tpBusy").value, off: off, timezone: here };
    }

    /* A page that was open for hours has an old token. The front page has a new one, and nothing that was typed is lost. */
    async function post(body, again) {
        var res = await fetch(box.dataset.url, {
            method: "POST", credentials: "same-origin", body: JSON.stringify(body),
            headers: { "Content-Type": "application/json", "X-CSRF-Token": box.dataset.csrf, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" }
        });
        var data = await res.json().catch(function () { return {}; });
        if (res.status === 403 && data.code === "CSRF_FAILED" && !again) {
            var page = new DOMParser().parseFromString(await (await fetch("/", { credentials: "same-origin" })).text(), "text/html").getElementById("try");
            if (page) { box.dataset.csrf = page.dataset.csrf; return post(body, true); }
        }
        return { ok: res.ok && data.success, data: data };
    }

    async function plan() {
        var number = ++asked, body = typed();
        go.disabled = keep.disabled = true;
        label.textContent = "Planning…";
        var answer = await post(body).catch(function () { return { ok: false, data: { error: "Couldn’t reach Syllabix. Check your connection and try again." } }; });
        if (number !== asked) return;                       // a newer question is on its way
        go.disabled = false;
        label.textContent = LABEL;
        if (!answer.ok) {
            problem.textContent = answer.data.error || "That didn’t work. Please try again.";
            keep.disabled = !sent;
            return;
        }
        sent = body;
        problem.textContent = answer.data.problems.join(" ");
        draw(answer.data);
        keep.disabled = false;
    }

    function draw(plan) {
        tasks.replaceChildren.apply(tasks, plan.tasks.map(function (task, i) {
            var row = el("li");
            row.dataset.c = i;
            row.append(el("strong", "", task.title), el("span", "", [task.due, task.minutes + (task.guessed ? "?" : "")].filter(Boolean).join(" · ")));
            if (task.guessed) row.title = "You didn’t say how long it takes, so this is a guess. Add “2h”, for example.";
            return row;
        }));

        off = off.filter(function (date) { return plan.days.some(function (day) { return day.off && day.date === date; }); });

        // The hours that are needed: from the first thing on any day to the last.
        var all = plan.days.flatMap(function (day) { return day.items; });
        var from = Math.floor(Math.min.apply(null, [15 * 60].concat(all.map(function (i) { return i.from; }))) / 60);
        var to = Math.ceil(Math.max.apply(null, [21 * 60].concat(all.map(function (i) { return Math.min(i.to, 1440); }))) / 60);
        var hours = to - from, at = function (minutes) { return Math.max(0, Math.min(100, (minutes - from * 60) / hours / 0.6)) + "%"; };
        week.style.setProperty("--hours", hours);

        var scale = el("div", "tp-hours"), marks = [];
        scale.setAttribute("aria-hidden", "true");
        for (var h = from; h < to; h += hours > 9 ? 2 : 1) marks.push(h);
        marks.forEach(function (hour) {
            var mark = el("span", "tp-hour", (hour % 12 || 12) + (hour < 12 ? " AM" : " PM"));
            mark.style.top = at(hour * 60);
            scale.append(mark);
        });

        var now = {};
        week.replaceChildren.apply(week, [scale].concat(plan.days.map(function (day) {
            var column = el("section", "tp-day" + (day.off ? " is-off" : "")), head = el("button", "tp-head", day.name + " " + day.number), slots = el("div", "tp-slots");
            head.type = "button";
            head.setAttribute("aria-pressed", String(day.off));
            head.setAttribute("aria-label", "Keep " + day.long + " free");
            head.append(el("small", "", day.off ? "free" : day.today ? "today" : "keep free"));
            head.addEventListener("click", function () {
                off = day.off ? off.filter(function (d) { return d !== day.date; }) : off.concat(day.date);
                plan_(day.date);
            });
            marks.forEach(function (hour) { var line = el("i", "tp-rule"); line.style.top = at(hour * 60); slots.append(line); });
            if (day.school !== null && day.school > from * 60) { var school = el("i", "tp-school", "School"); school.style.height = at(day.school); slots.append(school); }
            day.items.forEach(function (item) {
                var study = item.kind === "study", slot = el("div", "tp-slot" + (study ? "" : " is-busy") + (item.late ? " is-late" : "")), key = [day.date, item.task, item.from].join();
                slot.append(el("b", "", item.title), el("small", "tp-long", item.time), el("small", "tp-short", item.time.replace(/ [AP]M/g, "").replace(" – ", "–")));
                slot.title = item.title + (item.part ? ", part " + item.part : "") + "\n" + item.time + (study ? "\n" + item.why : "");
                slot.style.top = at(item.from);
                slot.style.height = "calc(" + at(item.to).slice(0, -1) + "% - " + at(item.from).slice(0, -1) + "% - 2px)";
                if (study) {
                    slot.dataset.c = item.task;
                    now[key] = true;
                    if (before && !before[key]) slot.classList.add("is-new");
                }
                slots.append(slot);
            });
            if (day.today) { var line = el("i", "tp-now"); line.style.top = at(plan.now); if (plan.now > from * 60 && plan.now < to * 60) slots.append(line); }
            if (!day.items.length) slots.append(el("p", "tp-none", day.off ? "Kept free." : "Nothing planned."));
            column.append(head, slots);
            return column;
        })));
        before = now;

        starts(plan);
        says.classList.toggle("is-tight", !plan.good);
        says.replaceChildren(plan.summary, el("small", "", off.length ? "Select the day again to use it after all." : "Select a day to keep it free, and Syllabix reschedules the rest."));
    }

    /* The first screen: when each assignment of the example begins. One after the other, once. */
    function starts(plan) {
        var cells = [].slice.call(document.querySelectorAll("#starts .lp-start:not(.is-set)")), first = {};
        if (!cells.length) return;
        plan.days.forEach(function (day) {
            day.items.forEach(function (item) { if (item.kind === "study" && !first[item.task]) first[item.task] = day.name + " " + item.time.split(" – ")[0].replace(":00", ""); });
        });
        cells.forEach(function (cell) { cell.classList.add("is-set"); });
        function fill() {
            cells.forEach(function (cell, i) {
                if (first[i]) window.setTimeout(function () { cell.firstChild.textContent = first[i]; cell.classList.add("is-in"); }, still ? 0 : 700 + i * 420);
            });
        }
        if (still || !window.IntersectionObserver) return fill();
        new IntersectionObserver(function (seen, watch) {               // on a phone the table comes later
            if (seen.some(function (entry) { return entry.isIntersecting; })) { watch.disconnect(); fill(); }
        }, { threshold: 0.6 }).observe(document.getElementById("starts"));
    }

    /* The same after a press on a day: the focus stays on that day, although the week is drawn anew. */
    async function plan_(date) {
        var number = [].indexOf.call(week.querySelectorAll(".tp-head"), document.activeElement);
        await plan();
        var heads = week.querySelectorAll(".tp-head");
        if (number >= 0 && heads[number]) heads[number].focus({ preventScroll: true });
    }

    form.addEventListener("submit", async function (e) {
        e.preventDefault();
        off = [];
        await plan();
        if (!problem.textContent) keep.scrollIntoView({ block: "nearest" });        // on a phone the plan is below what was typed
    });
    $("tpFree").addEventListener("change", plan);
    homework.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); }
    });
    keep.addEventListener("click", async function () {
        if (!sent) return;
        keep.disabled = true;
        keep.textContent = "One moment…";
        var answer = await post(Object.assign({}, sent, { keep: true })).catch(function () { return { ok: false, data: {} }; });
        if (answer.ok) { window.location.assign(answer.data.redirect); return; }
        keep.disabled = false;
        keep.textContent = "Keep this plan";
        problem.textContent = answer.data.error || "Couldn’t reach Syllabix. Check your connection and try again.";
    });
    window.addEventListener("pageshow", function (event) {
        if (event.persisted) { keep.disabled = false; keep.textContent = "Keep this plan"; }        // the back button brought this page back
    });
    plan();
})();
