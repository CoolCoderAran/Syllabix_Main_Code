/* The pages that everybody can open, in headless Chromium (tests/e2e/test_public_browser.py): readable, nothing cut off, usable with a
 * thumb and with the keyboard; the planner on the landing page, the menu on phones and the newsletter form work, and a plan comes along into an account.
 *   node tests/e2e/public.e2e.js <base-url> */
const { open, check, drain, settled, finish } = require("./lib");
const audit = require("./audit");
const base = process.argv[2];
setTimeout(() => { console.log("FAIL watchdog: the public pages hung"); process.exit(2); }, 150000).unref();

const SIZES = [["desktop", { width: 1440, height: 900 }], ["phone", { width: 390, height: 844 }], ["small phone", { width: 320, height: 640 }]];
const PAGES = ["/", "/about", "/privacy", "/terms", "/contact", "/login", "/signup", "/forgot-password"];
const HEADINGS = { "/": "#why h2", "/about": "h1", "/privacy": "h1", "/terms": "h1" };
const calm = "*, *::before, *::after { transition: none !important; animation: none !important; } html { scroll-behavior: auto !important; }";
const none = (name, list) => check(name, list.length === 0, list.slice(0, 5).join(" | "));
const seen = (page, text) => page.getByText(text).first().isVisible();

/** The planner on the landing page. It is the real one, so what it says has to be so. */
async function planner(page, label) {
  const slots = () => page.evaluate(() => [...document.querySelectorAll(".tp-day")].map(d => [d.querySelector(".tp-head").getAttribute("aria-pressed"), d.querySelectorAll(".tp-slot:not(.is-busy)").length]));
  const says = () => page.locator("#tpSays").innerText(), total = days => days.reduce((sum, d) => sum + d[1], 0);
  check(`${label}: the page opens with why, and the planner comes second`, await page.evaluate(() => [...document.querySelectorAll("main > section")].findIndex(s => s.id === "try")) === 1
    && (await page.locator("h1").innerText()).replace(/\s+/g, " ") === "Every assignment has a deadline. None have a plan.");
  await page.waitForSelector(".tp-slot");
  let days = await slots();
  await page.locator("#starts").scrollIntoViewIfNeeded();
  await page.waitForFunction(() => document.querySelectorAll("#starts .lp-start.is-in").length === 4);
  const starts = await page.evaluate(() => [...document.querySelectorAll("#starts tbody tr")].map((row, i) => {
    const day = [...document.querySelectorAll(".tp-day")].find(d => d.querySelector(`.tp-slot[data-c="${i}"]`)), slot = day.querySelector(`.tp-slot[data-c="${i}"]`);
    return [row.lastElementChild.textContent, day.querySelector(".tp-head").firstChild.textContent.slice(0, 3) + " " + slot.title.split("\n")[1].split(" – ")[0].replace(":00", "")];
  }));
  check(`${label}: every assignment gets its start time there, the same as in the plan`, starts.length === 4 && starts.every(([said, is]) => said === is), JSON.stringify(starts));
  check(`${label}: the example is planned at once`, /^13 study blocks, 10 h in total\. Every deadline is met\./.test(await says()) && total(days) === 13, await says() + JSON.stringify(days));
  const busiest = days.findIndex((d, i) => i > 0 && d[1] > 0);
  await page.locator(".tp-head").nth(busiest).press("Enter");
  await page.getByText(/ is free\. /).waitFor();
  days = await slots();
  check(`${label}: a press on a day keeps it free, and nothing gets lost`, days[busiest].join() === "true,0" && total(days) >= 13, JSON.stringify(days));
  check(`${label}: ...and the keyboard stays on that day`, await page.evaluate(n => document.activeElement === document.querySelectorAll(".tp-head")[n], busiest));
  await page.locator(".tp-head").nth(busiest).click();
  await page.getByText(/^13 study blocks/).waitFor();

  const fields = () => page.evaluate(() => ["tpHomework", "tpBusy"].map(id => document.getElementById(id).value));
  const filled = () => page.evaluate(() => [...document.querySelectorAll(".tp .btn-primary")].filter(b => b.checkVisibility()).map(b => b.textContent).join());
  const example = await fields();
  check(`${label}: the example can't be kept, and says that it is one`, !(await page.locator("#tpKeep").isVisible()) && /This is an example\./.test(await says()) && await filled() === "Plan my week", await filled());
  await page.getByRole("button", { name: "Enter my own" }).click();
  check(`${label}: one press makes room for one's own homework`, (await fields()).join() === "," && await page.evaluate(() => document.activeElement.id) === "tpHomework", (await fields()).join());
  await page.keyboard.press("Control+Enter");
  await page.getByText("Enter at least one assignment.").waitFor();
  check(`${label}: without homework it says what is missing, and the plan stays`, total(await slots()) === 13);
  await page.locator("#tpFree").focus();
  check(`${label}: ...and the example comes back if nothing was typed`, (await fields()).join() === example.join() && example.every(Boolean), (await fields()).join());
  await page.fill("#tpHomework", `Robotics log <b>x</b> in 3 days 2h\nVocab`);
  await page.fill("#tpBusy", "no mornings");
  await page.click(".tp-go");
  await page.getByText("“no mornings” needs a start and an end").waitFor();
  const understood = (await page.locator("#tpTasks").innerText()).replace(/\s+/g, " ");
  check(`${label}: one's own homework, with what wasn't said or understood`, /Robotics log <b>x<\/b> .* 2 h Vocab 30 min\?/.test(understood), understood);
  check(`${label}: ...can be kept, and that is what comes next`, await filled() === "Keep this plan" && !(await page.locator("#tpOwn").isVisible()), await filled());
  await page.fill("#tpBusy", "");
  await page.click(".tp-go");
  const inSight = await page.waitForFunction(() => !document.querySelector("#tpProblem").textContent
    && [...document.querySelectorAll(".tp-slot:not(.is-busy)")].filter(s => { const box = s.getBoundingClientRect(); return box.height && box.top > 56 && box.bottom < innerHeight; }).length >= 3).catch(() => null);
  check(`${label}: ...and the plan is in sight, not below what was typed`, inSight);
  const more = page.locator(".tp-more"), days_ = page.locator(".tp-day");
  if (label !== "desktop") {
    const shown = async () => (await days_.evaluateAll(all => all.map(d => d.checkVisibility()))).filter(Boolean).length;
    const few = await shown();
    await more.click();
    check(`${label}: the other days are one press away, and the keyboard goes on there`, few < 7 && await shown() === 7 && !(await more.count()) && await page.evaluate(n => document.activeElement === document.querySelectorAll(".tp-head")[n], few), few);
  }
  await page.locator("#tpHomework").press("End");
  await page.keyboard.type("!");
  check(`${label}: after a change, planning comes first again`, await filled() === "Plan my week", await filled());
  await page.route("**/try-plan", route => route.abort(), { times: 1 });
  await page.click(".tp-go");
  await page.getByText("Couldn’t reach Syllabix.").waitFor();
  check(`${label}: without a connection it says so, and the plan stays`, total(await slots()) >= 3 && await page.locator("#tpKeep").isEnabled());
  await page.evaluate(() => { document.getElementById("try").dataset.csrf = "of this morning"; });
  await page.click(".tp-go");
  await page.waitForFunction(() => !/reach/.test(document.querySelector("#tpProblem").innerText) && !document.querySelector(".tp-go").disabled);
  check(`${label}: a page from this morning still works`, total(await slots()) >= 3 && !/expired|CSRF/.test(await page.locator("#tpProblem").innerText()));
  const pictures = await page.evaluate(async () => { const all = [...document.querySelectorAll("main img")]; all.forEach(i => { i.loading = "eager"; }); await Promise.all(all.map(i => i.decode())); return all.map(i => [i.alt.length > 20, i.naturalWidth > 600]); });
  check(`${label}: the pictures of the app are there, and described`, pictures.length === 4 && pictures.flat().every(Boolean), JSON.stringify(pictures));
  await page.evaluate(() => scrollTo(0, 0));
}

/** On a slow connection somebody types, or a password manager fills in, before the script is there. It used to empty the fields. */
async function early(page, label) {
  for (const path of ["/login", "/signup"]) {
    let go;
    const gate = new Promise(resolve => { go = resolve; });
    await page.route("**/alpine.min.js*", async route => { await gate; await route.continue(); }, { times: 1 });
    await page.goto(base + path, { waitUntil: "commit" });
    await page.fill("#email", "ada@school.edu");
    await page.fill("#password", "Str0ng-Passw0rd!");
    go();
    await page.waitForFunction(() => window.Alpine && document.querySelector(".auth-eye").getAttribute("aria-label"));
    await settled(page);
    const kept = await page.evaluate(() => ["#email", "#password"].map(id => document.querySelector(id).value).join());
    check(`${label} ${path}: what was typed before the script came is still there`, kept === "ada@school.edu,Str0ng-Passw0rd!", kept);
  }
}

/** From the landing page into an account, and the plan is on its calendar. */
async function keep(page, label) {
  await page.goto(base + "/");
  await page.waitForSelector(".tp-slot");
  await page.fill("#tpHomework", (await page.inputValue("#tpHomework")).replace("Calculus problem set", "Algebra worksheet"));
  await page.click(".tp-go");
  await page.locator("#tpKeep:enabled").waitFor();                               // the plan is drawn. Count it now: the button leaves the page
  const planned = await page.evaluate(() => document.querySelectorAll(".tp-slot").length), ours = await page.evaluate(() => document.querySelectorAll(".tp-slot:not(.is-busy)").length);
  await page.click("#tpKeep");
  await page.waitForURL(/\/signup$/);
  check(`${label}: the plan waits on the page of the sign-up, without the commitments of the example`, planned === ours && await seen(page, `Your plan will be added to your account: 4 tasks and ${ours} study blocks.`), [planned, ours].join());
  await page.fill("#email", `keeps-${label.replace(" ", "-")}@e2e.test`);
  await page.fill("#password", "Str0ng-Passw0rd!");
  await Promise.all([page.waitForURL(/\/dashboard$/), page.press("#password", "Enter")]);
  check(`${label}: no welcome steps stand in front of it`, !(await page.locator("#onboarding").isVisible()));
  await page.goto(base + "/planner");
  await page.locator('.pl-view[data-view="next7"]').click();
  await page.waitForSelector(".pl-row");
  const rows = (await page.locator("#plList").innerText()).replace(/\s+/g, " ");
  check(`${label}: every task has its time and the reason for it`, ["Chemistry lab report", "Algebra worksheet", "History essay draft", "Literature reading"].every(t => rows.includes(t)) && (rows.match(/before it’s due/g) || []).length === 4, rows);
  check(`${label}: ...as many as before`, planned >= 10, planned);
}

async function newsletter(page, label, problems) {
  const field = page.locator("#newsletter-email"), box = await field.boundingBox();
  check(`${label}: the newsletter field is one for a finger`, box.height >= 44 && box.width >= 180, JSON.stringify(box));
  const size = parseFloat(await field.evaluate(e => getComputedStyle(e).fontSize));
  if (label !== "desktop") check(`${label}: ...and iPhones don't zoom in on it`, size >= 16, size);
  await field.fill("not an address");
  await page.getByRole("button", { name: "Subscribe" }).click();
  await page.getByText("Enter a valid email address").waitFor();
  await field.fill(`public-${label.replace(" ", "-")}@e2e.test`);
  await page.route("**/subscribe", route => route.fulfill({ status: 502, contentType: "text/html", body: "<h1>Bad gateway</h1>" }), { times: 1 });
  await page.getByRole("button", { name: "Subscribe" }).click();
  await page.getByText(/That didn’t work|Couldn’t reach/).waitFor();
  const said = await page.locator("#newsletter-status").innerText();
  check(`${label}: a server that says no isn't blamed on the connection`, said === "That didn’t work. Please try again in a few minutes.", said);
  drain(problems);                                                              // (the refusal is in the console)
  await page.getByRole("button", { name: "Subscribe" }).click();
  await page.getByText("on the list").waitFor();
  check(`${label}: somebody subscribes without leaving the page`, page.url() === base + "/", page.url());
}

/** Whoever has reached the last row of the comparison still sees what the columns are. */
async function comparison(page, label) {
  const at = await page.evaluate(() => { const row = document.querySelector(".lp-compare .is-ours"); scrollTo({ top: row.getBoundingClientRect().top + scrollY - innerHeight + 130, behavior: "instant" });
    const head = document.querySelector(".lp-compare thead th:last-child").getBoundingClientRect(), bar = document.querySelector("header").getBoundingClientRect(), own = row.getBoundingClientRect(); return [head.top - bar.bottom, own.top - head.bottom, own.top, innerHeight].map(Math.round); });
  check(`${label}: the comparison keeps the names of its columns in sight`, at[0] >= -2 && at[0] <= 2 && at[1] > 0 && at[2] < at[3], at.join());
  await page.evaluate(() => scrollTo({ top: 0, behavior: "instant" }));
}

async function menu(page, label) {
  const button = page.getByRole("button", { name: "Menu" }), list = page.locator("#mobile-menu");
  const state = async () => [await list.isVisible(), await button.getAttribute("aria-expanded")].join();
  const closed = await state();
  await button.click();
  check(`${label}: the menu opens`, closed === "false,false" && await state() === "true,true" && await list.getByText("Comparison", { exact: true }).isVisible(), await state());
  await page.keyboard.press("Escape");
  check(`${label}: Escape closes it and goes back to its button`, await state() === "false,false" && await button.evaluate(b => b === document.activeElement), await state());
  await button.click();
  await page.locator("main").dispatchEvent("click");
  check(`${label}: a tap beside it closes it`, await state() === "false,false", await state());
}

/** Tab to a link that is just under the bar on top: the browser thinks it can be seen, unless the page says how much the bar covers. */
async function underTheBar(page, label) {
  await page.evaluate(() => AUDIT.rest());
  const link = await page.evaluate(() => {
    const all = [...document.querySelectorAll("main a[href], main button, footer a[href]")].filter(e => e.checkVisibility());
    const at = all.findIndex((e, i) => i > 2 && e.getBoundingClientRect().top + scrollY > 900);
    all[at - 1].focus({ preventScroll: true });
    scrollTo(0, all[at].getBoundingClientRect().top + scrollY - 15);
    return all[at].textContent.trim();
  });
  await page.keyboard.press("Tab");
  const at = await page.evaluate(() => [document.activeElement.textContent.trim(), AUDIT.focus()]);
  check(`${label}: the bar on top doesn't hide what the keyboard has reached`, at[0] === link && at[1] === "", JSON.stringify([link, ...at]));
}

async function keyboard(page, label) {
  await page.evaluate(() => AUDIT.rest());
  const bad = new Set(), met = new Set();
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press("Tab");
    const problem = await page.evaluate(() => AUDIT.focus()), name = await page.evaluate(() => (document.activeElement.textContent || document.activeElement.name || "").trim().slice(0, 30));
    if (problem) bad.add(problem);
    met.add(name);
  }
  check(`${label}: the keyboard shows where it is`, met.size > 5 && !bad.size, [...bad].slice(0, 3).join(" | ") || [...met].join(" | "));
  await page.evaluate(() => { AUDIT.met = new Set(); });
  for (let i = 0; i < 60; i++) {                                                  // and back: now what comes next is above, where the bar is
    await page.keyboard.press("Shift+Tab");
    const problem = await page.evaluate(() => AUDIT.focus());
    if (problem) bad.add(problem);
  }
  none(`${label}: ...also on the way back`, [...bad]);
}

(async () => {
  await Promise.all(SIZES.map(async ([label, viewport]) => {
    const { page, problems, close } = await open(base, viewport, { isMobile: label !== "desktop" });
    await page.addInitScript(audit);
    for (const path of PAGES) {
      await page.goto(base + path);
      await page.addStyleTag({ content: calm });
      await settled(page);
      if (path === "/") { await planner(page, label); await comparison(page, label); }
      none(`${label} ${path}: readable, nothing cut off`, await page.evaluate(() => [...AUDIT.contrast(), ...AUDIT.layout()]));
      if (label !== "desktop") none(`${label} ${path}: everything can be tapped`, await page.evaluate(() => AUDIT.touch()));
      const icons = await page.evaluate(() => [...document.querySelectorAll("svg use")].filter(u => !document.querySelector(u.getAttribute("href"))).map(u => u.getAttribute("href")));
      none(`${label} ${path}: no empty icon`, icons);
      if (label === "desktop") await keyboard(page, `${label} ${path}`);
      if (label === "desktop" && HEADINGS[path]) {
        const edges = await page.evaluate(heading => ["header a", heading, "footer a[href='/']"].map(s => Math.round(document.querySelector(s).getBoundingClientRect().left)), HEADINGS[path]);
        check(`${label} ${path}: header, text and footer start at the same edge`, new Set(edges).size === 1, edges.join());
      }
      if (["/about", "/privacy", "/terms"].includes(path)) await underTheBar(page, `${label} ${path}`);
      if (label !== "desktop" && ["/", "/privacy"].includes(path)) await menu(page, `${label} ${path}`);
      if (path === "/") await newsletter(page, label, problems);
      none(`${label} ${path}: a clean console, and nobody else's server`, drain(problems));
    }
    if (label === "desktop") await early(page, label);
    await keep(page, label);
    await close("public-" + label.replace(" ", "-"));
  }));
  finish();
})().catch(e => { console.log("FAIL crashed: " + (e.stack || e)); process.exit(1); });
