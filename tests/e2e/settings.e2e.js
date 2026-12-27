/* The settings in headless Chromium against a live Syllabix (tests/e2e/test_settings_browser.py): the page as a student uses it with
 * mouse, keyboard and finger, and what then is different on the other pages. (That each control saves what it shows, and what the
 * scripts of the focus timer and the chat do with their settings, is in tests/e2e/jsdom.)
 *   node tests/e2e/settings.e2e.js <base-url> <email> <email of another student, on a phone> <password> */
const { open, check, drain, api, overflowX, settled, finish } = require("./lib");
const [base, laptop, mobile, password] = process.argv.slice(2);
setTimeout(() => { console.log("FAIL watchdog: the settings hung"); process.exit(2); }, 170000).unref();
const PINK = "rgb(244, 114, 182)", GRAPHITE = "rgb(228, 228, 231)";

async function student(viewport, options = {}) {
  const opened = await open(base, viewport, options), { page } = opened;
  const login = async () => {
    await page.goto(base + "/login");
    await page.fill("#email", options.isMobile ? mobile : laptop);
    await page.fill("#password", password);
    await Promise.all([page.waitForURL(url => !/login/.test(url.pathname), { timeout: 20000 }), page.press("#password", "Enter")]);
  };
  await login();
  const see = async path => { await page.goto("about:blank"); await page.goto(base + path); await settled(page); };        // (about:blank: also if only the part behind # is new)
  const set = async changes => { const answer = await api(page, "POST", "/api/settings", { changes }); if (answer.status !== 200) throw new Error(JSON.stringify(answer)); };
  const sections = () => page.locator(".s-section:visible").evaluateAll(all => all.map(s => s.dataset.section).join());
  /** This one section is there now, or a moment later: the browser tells the page about a new address after the click. */
  const shows = name => page.waitForFunction(name => [...document.querySelectorAll(".s-section")].filter(s => s.getClientRects().length).map(s => s.dataset.section).join() === name, name, { timeout: 4000 }).then(() => true, () => false);
  const focused = () => page.evaluate(() => document.activeElement.id);
  const clean = name => { const found = drain(opened.problems); check(`${name}: a clean console`, !found.length, found.join(" | ")); };
  return { ...opened, login, see, set, sections, shows, focused, clean };
}

/* ---- the page ---- */
async function thePage() {
  const { page, problems, see, set, sections, shows, focused, clean, close } = await student({ width: 1440, height: 900 });
  try {
    await see("/settings");
    check("one section, and the list of all of them beside it", (await sections()) === "profile" && await page.locator("[data-nav]:visible").count() === 12, await sections());
    await page.click('[data-nav="appearance"]');
    check("a click opens another one, at its start", await shows("appearance") && page.url().endsWith("/settings#appearance") && await page.evaluate(() => scrollY) === 0 && (await focused()) === "h-appearance");
    await page.click('[data-nav="focus"]');
    await shows("focus");
    await page.goBack();
    check("the browser's back button goes back to the one before", await shows("appearance"), await sections());

    await page.getByRole("radio", { name: "Pink" }).click();
    const button = () => page.locator("#saveBtn").evaluate(b => getComputedStyle(b).backgroundColor);
    const turns = color => page.waitForFunction(c => getComputedStyle(document.querySelector("#saveBtn")).backgroundColor === c, color, { timeout: 4000 }).then(() => true, () => false);      // (it fades)
    check("a new color shows at once", await turns(PINK) && await page.isVisible("#saveTray"), await button());
    await page.keyboard.press("ArrowRight");
    check("...the arrow keys try the others", (await page.getByRole("radio", { name: "Graphite" }).getAttribute("aria-checked")) === "true" && await turns(GRAPHITE), await button());
    await page.keyboard.press("ArrowLeft");
    await turns(PINK);
    await page.click("#saveBtn");
    await page.locator(".toast.success").waitFor();
    await see("/dashboard");
    const accent = () => page.locator("#rebalanceBtn, .btn-primary").first().evaluate(b => getComputedStyle(b).backgroundColor);
    check("saved, it is the color of the other pages", (await accent()) === PINK, await accent());

    await see("/settings#appearance");
    check("the setting has a way back to its default", (await page.locator(".s-row-back:visible").getAttribute("title")) === "Back to The theme’s own");
    await page.locator(".s-row-back:visible").click();
    await page.keyboard.press("Control+s");
    await page.locator(".toast.success").waitFor();
    await see("/dashboard");
    check("...which counts everywhere again", (await accent()) !== PINK, await accent());

    await see("/settings#chime_times");
    check("a link leads to a single setting", (await sections()) === "focus" && (await focused()) === "f-chime_times" && await page.locator("#f-chime_times").evaluate(e => { const r = e.getBoundingClientRect(); return r.top > 80 && r.bottom < innerHeight; }));
    await page.fill("#f-chime_times", "9");
    await page.click('[data-nav="general"]');
    await shows("general");
    await page.click("#saveBtn");
    await page.locator('[data-row="chime_times"] .field-error:visible').waitFor();
    check("a mistake in another section: that one opens, at the mistake", (await sections()) === "focus" && (await focused()) === "f-chime_times" && (await page.locator('[data-row="chime_times"] .field-error').innerText()) === "Enter a number from 1 to 5.");
    drain(problems);                                     // the refusal above
    await page.click("#discardBtn");
    check("discarded, nothing is left to save", !(await page.isVisible("#saveTray")));

    await page.keyboard.press("Escape");
    await page.evaluate(() => document.activeElement.blur());
    await page.keyboard.press("/");
    await page.keyboard.type("calendars");
    check("the search goes through all sections", /^\d+ settings? for “calendars”$/.test(await page.locator("#searchStatus").innerText()) && (await sections()).includes("calendar"), await page.locator("#searchStatus").innerText());
    await page.keyboard.press("Escape");
    await see("/settings#scheduling");
    const week = page.locator(".week-day");
    await week.nth(1).locator("select").selectOption("own");
    await week.nth(1).locator("input").first().fill("16:00");
    const bar = await week.nth(1).locator(".week-bar i").first().evaluate(i => { const all = i.parentElement.getBoundingClientRect(), r = i.getBoundingClientRect(); return [(r.left - all.left) / all.width, (r.right - all.left) / all.width].map(x => Math.round(x * 24)).join("-"); });
    check("the bar of a day shows its hours", bar === "16-22", bar);
    await page.click("#saveBtn");
    await page.locator(".toast.success").waitFor();
    await page.reload();
    await settled(page);
    check("...which are still there after a reload", (await week.nth(1).locator("select").inputValue()) === "own" && (await week.nth(1).locator("input").first().inputValue()) === "16:00");
    await set({ day_hours: {} });
    clean("the page");
  } catch (err) {
    check("the page: to the end", false, err.stack || err);
  } finally {
    await close("settings-page");
  }
}

/* ---- how large everything is ---- */
async function theSize() {
  const { page, see, set, clean, close } = await student({ width: 1440, height: 780 });
  try {
    for (const [size, factor] of [["small", 0.92], ["default", 1], ["large", 1.1], ["xlarge", 1.25]]) {
      await set({ interface_size: size });
      await see("/calendar");
      const tall = await page.evaluate(() => [document.documentElement.scrollHeight, Math.round(document.querySelector("#rail").getBoundingClientRect().bottom), innerHeight]);
      check(`${size}: the calendar and the side bar are as high as the window`, tall[0] <= tall[2] && Math.abs(tall[1] - tall[2]) <= 1, tall.join());
      await page.evaluate(() => { SPCal.setView("day"); });
      await page.evaluate(() => { document.querySelector("#calView").scrollTop = 0; });
      const five = await page.evaluate(() => { const label = [...document.querySelectorAll(".wk-gutter span")].find(s => s.textContent === "5 AM").getBoundingClientRect(), col = document.querySelector(".wk-col").getBoundingClientRect(); return [col.right - 12, label.top + label.height / 2 + 3]; });
      await page.mouse.click(...five);
      check(`${size}: a click at 5 AM is an event at 5 AM`, (await page.inputValue("#evStart")) === "05:00", await page.inputValue("#evStart"));
      await see("/ai");
      const field = await page.locator("#userInput").boundingBox();
      check(`${size}: the message field of Syllabix AI is in the window`, field.y + field.height <= 780 && field.height > 20, JSON.stringify(field));
      await see("/analytics");
      const box = await page.evaluate(() => { const r = [...document.querySelectorAll("#anHub svg rect, #anHub svg path")].map(e => e.getBoundingClientRect()).find(r => r.width > 4 && r.height > 10 && r.top > 80 && r.bottom < innerHeight); return r && [r.left + r.width / 2, r.top + r.height / 2]; });
      if (box) {
        await page.mouse.move(...box);
        await page.mouse.move(box[0] + 1, box[1] + 1);
        const tip = await page.evaluate(() => { const t = document.querySelector(".an-tip"); if (!t || !t.getClientRects().length) return null; const r = t.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; });
        if (tip) check(`${size}: what a chart says stands beside the mouse`, tip[0] < box[0] + 40 && tip[2] > box[0] - 40 && Math.abs(tip[3] - box[1]) < 60 * factor && tip[2] <= 1441, [tip, box].join(" / "));
      }
      await see("/dashboard");
      await page.click("#tourBtn");
      await page.waitForFunction(() => { const p = document.querySelector(".driver-popover"); return p && p.getBoundingClientRect().height > 50; });
      await settled(page);
      const [bottom, top] = await page.evaluate(() => [document.querySelector("#dictation").getBoundingClientRect().bottom, document.querySelector(".driver-popover").getBoundingClientRect().top]);
      check(`${size}: the tour stands right below what it is about`, top - bottom > 5 && top - bottom < 45, `${Math.round(top - bottom)}px`);
    }
    await set({ interface_size: "default" });
    clean("the size");
  } catch (err) {
    check("the size: to the end", false, err.stack || err);
  } finally {
    await close("settings-size");
  }
}

/* ---- the other pages ---- */
async function whatFollows() {
  const { page, login, see, set, clean, close } = await student({ width: 1440, height: 900 });
  try {
    await set({ start_page: "calendar", keyboard_shortcuts: false, calendar_weekends: false, calendar_view: "week", event_minutes: 30, calendar_hours: "roomy", calendar_snap: 30 });
    await page.goto(base + "/settings#security");
    await Promise.all([page.waitForURL(base + "/login"), page.locator('[data-row="signout"] .sbtn').click()]);
    await login();
    check("after logging in, the chosen page opens", page.url() === base + "/calendar", page.url());
    await settled(page);
    const days = await page.locator(".wk-col").evaluateAll(all => all.map(c => new Date(c.dataset.day + "T12:00Z").getUTCDay()).join());
    check("the week has no weekend", days === "1,2,3,4,5", days);
    const wide = await page.locator(".wk-col").evaluateAll(all => all.map(c => Math.round(c.getBoundingClientRect().width)));
    check("...and its days share the room", wide.every(w => w === wide[0]) && wide[0] > 150, wide.join());
    await page.keyboard.press("n");
    await page.keyboard.press("?");
    check("without shortcuts, letters and signs do nothing", !(await page.isVisible("#eventModal")) && !(await page.isVisible("#shortcuts")));
    check("...and nothing speaks of them", !(await page.locator(".key-hint").first().isVisible()));
    await page.evaluate(() => { document.querySelector("#calView").scrollTop = 0; });
    const spot = await page.evaluate(() => { const c = document.querySelectorAll(".wk-col")[2].getBoundingClientRect(); return [c.right - 10, c.top + 3 * 72 + 4]; });
    await page.mouse.click(...spot);
    check("a click makes an event of the chosen length, where an hour is higher", (await page.inputValue("#evStart")) === "03:00" && (await page.inputValue("#evEnd")) === "03:30", `${await page.inputValue("#evStart")} to ${await page.inputValue("#evEnd")}`);
    await page.keyboard.press("Escape");
    await page.mouse.move(spot[0], spot[1] + 2 * 72 + 9);                   // from 5:10 to 6:20
    await page.mouse.down();
    await page.mouse.move(spot[0], spot[1] + 3 * 72 + 20, { steps: 6 });
    await page.mouse.up();
    check("drawing one jumps in the chosen steps", (await page.inputValue("#evStart")) === "05:00" && (await page.inputValue("#evEnd")) === "06:30", `${await page.inputValue("#evStart")} to ${await page.inputValue("#evEnd")}`);
    await set({ keyboard_shortcuts: true });
    await see("/calendar");
    await page.keyboard.press("n");
    check("with shortcuts, N makes a new event", await page.isVisible("#eventModal"));

    const PARTS = ["pending", "focus_today", "streak", "events_today", "completed", "reset", "events", "energy", "pressure", "pacing", "velocity", "next_up", "ai_tip"];
    const all = on => Object.fromEntries(PARTS.map(p => ["dashboard_show_" + p, on]));
    await see("/dashboard");
    const five = await page.locator(".metric:visible").evaluateAll(m => m.map(x => Math.round(x.getBoundingClientRect().width)));
    await set({ dashboard_show_streak: false, dashboard_show_completed: false });
    await see("/dashboard");
    const three = await page.locator(".metric:visible").evaluateAll(m => m.map(x => Math.round(x.getBoundingClientRect().width)));
    check("what is left of the bar shares the room", five.length === 5 && three.length === 3 && three.every(w => Math.abs(w - three[0]) <= 1) && three[0] > five[0] * 1.5, `${five} -> ${three}`);
    await set(all(false));
    await see("/dashboard");
    check("everything off: no bar, no nudge, and no hole", !(await page.locator(".metrics, #energyNudge").evaluateAll(e => e.some(x => x.getClientRects().length))) && await page.isVisible("#schedule"));
    await page.click('[aria-controls="inspector"]:visible');
    check("...and the side panel says why it is empty", /You’ve turned everything off/.test(await page.locator("#inspector").innerText()) && (await page.locator("#inspector .insp-section:visible").count()) === 0);
    await set(all(true));

    await see("/analytics");
    await page.locator('.an-range-btn[data-range="all"]:visible').first().click();
    const range = () => page.locator('.an-range-btn[aria-checked="true"]:visible').first().getAttribute("data-range");
    await see("/analytics");
    check("Analytics opens with what was looked at last", (await range()) === "all");
    await set({ analytics_range: "30d" });
    await see("/analytics");
    check("...or always with the same", (await range()) === "30d", await range());

    await set({ theme: "auto", night_theme: "glass" });
    const theme = () => page.getAttribute("html", "data-theme");
    await page.emulateMedia({ colorScheme: "dark" });
    await see("/planner");
    const night = await theme();
    await page.emulateMedia({ colorScheme: "light" });
    await page.waitForFunction(() => document.documentElement.dataset.theme === "modern");
    check("the theme goes along with the device, also while a page is open", night === "glass" && (await theme()) === "modern", night);

    await set({ theme: "obsidian", typeface: "device" });
    const other = [];
    for (const path of ["/dashboard", "/planner", "/calendar", "/ai", "/focus", "/analytics", "/settings", "/docs", "/weekly-reset"]) {
      await see(path);
      other.push(...await page.evaluate(p => [...new Set([...document.querySelectorAll("body *")].filter(e => e.getClientRects().length && /Jakarta/.test(getComputedStyle(e).fontFamily) && !e.closest(".typeface-syllabix")).map(e => `${p} ${e.tagName}.${e.className}`))], path));
    }
    check("another typeface is on every page, down to the last word", !other.length, other.slice(0, 5).join(" | "));
    await set({ typeface: "syllabix", analytics_range: "last", start_page: "dashboard", calendar_weekends: true, calendar_view: "last", event_minutes: 60, calendar_hours: "standard", calendar_snap: 15 });
    clean("the other pages");
  } catch (err) {
    check("the other pages: to the end", false, err.stack || err);
  } finally {
    await close("settings-follows");
  }
}

/* ---- on a phone ---- */
async function thePhone() {
  const { page, see, set, sections, shows, clean, close } = await student({ width: 390, height: 844 }, { isMobile: true });
  try {
    await see("/settings");
    check("phone: first the list of all sections", (await sections()) === "" && await page.locator("[data-nav]:visible").count() === 12);
    for (const name of await page.locator("[data-nav]").evaluateAll(all => all.map(a => a.dataset.nav))) {
      await page.locator(`[data-nav="${name}"]`).tap();
      check(`phone: ${name} takes the place of the list, and fits`, await shows(name) && !(await page.isVisible("#railNav")) && (await overflowX(page)) <= 1, `${await sections()}, ${await overflowX(page)}px too wide`);
      if (name === "profile") await page.goBack(); else await page.locator(".s-back:visible").tap();
      check("...and there is a way back", await shows("") && await page.isVisible("#railNav"));
    }
    for (const size of ["small", "xlarge"]) {
      await set({ interface_size: size });
      const wide = [];
      for (const name of await page.locator("[data-nav]").evaluateAll(all => all.map(a => a.dataset.nav))) {
        await see("/settings#" + name);
        if (!(await shows(name)) || (await overflowX(page)) > 1) wide.push(`${name}: ${await overflowX(page)}px`);
      }
      check(`phone: every section also fits with the size “${size}”`, !wide.length, wide.join());
    }
    await set({ interface_size: "default" });
    await see("/settings#planner");
    await page.locator('#f-default_priority [data-value="1"]').tap();
    const tray = await page.locator("#saveTray").boundingBox();
    check("phone: what isn't saved can be saved with a thumb", tray.x >= 0 && tray.x + tray.width <= 390 && tray.y + tray.height <= 844 && tray.y > 600, JSON.stringify(tray));
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    const last = await page.locator(".s-section:visible .s-row:visible").last().boundingBox();
    check("phone: ...and doesn't hide the last setting", last.y + last.height <= tray.y + 1, `${last.y + last.height} / ${tray.y}`);
    await page.locator("#discardBtn").tap();
    await page.fill("#settingsSearch", "password");
    check("phone: the search shows what it finds instead of the list", (await sections()).includes("security") && !(await page.isVisible("#railNav")));
    clean("phone");
  } catch (err) {
    check("phone: to the end", false, err.stack || err);
  } finally {
    await close("settings-phone");
  }
}

(async () => {
  await thePage();
  await Promise.all([theSize(), thePhone()]);
  await whatFollows();
  finish();
})();
