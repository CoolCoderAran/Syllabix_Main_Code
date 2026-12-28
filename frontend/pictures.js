/* The pictures on the landing and the sign-up page (static/pictures/, their sizes in templates/partials/pictures.html). They are taken of the app itself: of the live demo, and of new accounts that
 * plan a week like any student would. Run this whenever those views have changed, against a server that is running:
 *
 *     node frontend/pictures.js http://127.0.0.1:5000 static/pictures
 *
 * It needs Playwright (npm i -g playwright) and an internet connection for the typeface. Each picture is taken twice, for wide screens and for phones.
 * A name at the end takes only that one (rescue). PICTURES_SETUP can name a module that prepares the browser: {launch, context(context)}. */
const fs = require("fs"), path = require("path"), { chromium } = require("playwright");
const [base, folder] = process.argv.slice(2);
const sizes = {}, SIZES = { "": { viewport: { width: 1180, height: 1000 } }, "-phone": { viewport: { width: 390, height: 900 }, isMobile: true, hasTouch: true } };
const PASSWORD = "Pictures-" + Math.random().toString(36).slice(2) + "-A1!";

/* WebP, made by the browser itself. */
async function save(page, name, png) {
  const [body, width, height] = await page.evaluate(async data => {
    const image = new Image(); image.src = "data:image/png;base64," + data; await image.decode();
    const canvas = Object.assign(document.createElement("canvas"), { width: image.width, height: image.height });
    canvas.getContext("2d").drawImage(image, 0, 0);
    return [canvas.toDataURL("image/webp", 0.86).split(",")[1], image.width, image.height];
  }, png.toString("base64"));
  fs.writeFileSync(path.join(folder, name + ".webp"), Buffer.from(body, "base64"));
  sizes[name] = [width / 2, height / 2];
  console.log(`${name}.webp  ${width} x ${height}  ${Math.round(body.length * 0.75 / 1024)} KB`);
}

/* From the top of ``element`` to its end, or to that of ``last``, and no higher than ``height``. */
async function shoot(page, name, element, { last = element, height = 1e4, pad = 14 } = {}) {
  await page.mouse.move(0, 0);
  await page.evaluate(() => document.fonts.ready);
  await element.evaluate(e => scrollTo(0, e.getBoundingClientRect().top + scrollY - 200));
  await page.waitForTimeout(700);                                                 // charts and panels move into place
  const box = await element.boundingBox(), end = await last.boundingBox(), even = n => 2 * Math.floor(n / 2);
  const x = Math.max(0, Math.ceil(box.x - pad)), y = Math.ceil(box.y - pad);
  await save(page, name, await page.screenshot({ clip: { x, y, width: even(Math.min(box.x + box.width + pad, page.viewportSize().width) - x), height: even(Math.min(height, end.y + end.height + pad - y)) } }));
}

async function demo(page) {
  await page.goto(base + "/login");
  await Promise.all([page.waitForURL(/planner/), page.locator("form[data-demo] button").first().click()]);
  await page.addStyleTag({ content: ".demo-bar { display: none !important; }" });
}

/* A new account out of the planner on the landing page, as a visitor gets one. */
async function student(page, homework, busy) {
  await page.goto(base + "/");
  await page.fill("#tpHomework", homework);
  await page.fill("#tpBusy", busy);
  await page.click(".tp-go");
  await page.waitForFunction(n => document.querySelectorAll("#tpTasks li").length === n, homework.split("\n").length);
  await page.click("#tpKeep");
  await page.waitForURL(/signup/);
  await page.fill("#email", `pictures-${Date.now()}-${Math.random().toString(36).slice(2, 7)}@example.com`);
  await page.fill("#password", PASSWORD);
  await Promise.all([page.waitForURL(/dashboard/), page.press("#password", "Enter")]);
}
const add = async (page, task) => {
  const done = page.waitForResponse(r => /quick-add/.test(r.url()));
  await page.fill("#plInput", task);
  await page.press("#plInput", "Enter");
  await done;
};
const day = ahead => new Date(Date.now() + ahead * 864e5).toLocaleDateString("en-US", { weekday: "short" });

const PICTURES = {
  async why(page, phone) {
    await demo(page);
    await page.goto(base + "/planner");
    await page.locator('.pl-view[data-view="next7"]').click();
    await page.waitForSelector(".pl-row");
    const days = page.locator("#plList > *").filter({ has: page.locator(".pl-row") });
    await shoot(page, "why" + phone, days.first(), { last: days.nth(phone ? 0 : 1) });
  },
  async rescue(page, phone) {
    await student(page, `Chem lab report ${day(3)} 11:59pm 3h\nCalc problem set ${day(2)} 8pm 2h\nHistory essay ${day(4)} 5h\nRead Gatsby ${day(5)} 2h`, "practice mon/wed/fri 3:30-5:30");
    await page.goto(base + "/planner");
    await add(page, `Physics project ${day(4)} 5h p1`);
    await add(page, `Spanish presentation ${day(4)} 2h`);
    await page.goto(base + "/planner");
    await page.getByRole("button", { name: "Rescue my week" }).first().click();
    await page.waitForSelector("#plRescue .pl-plan");
    await shoot(page, "rescue" + phone, page.locator("#plRescue"), { pad: -1, height: phone ? 452 : 1e4 });
  },
  async pace(page, phone) {
    await demo(page);
    await page.goto(base + "/analytics");
    await page.waitForLoadState("networkidle");
    await shoot(page, "pace" + phone, page.locator("section, .card, .an-card, article").filter({ hasText: "How long things take" }).last(), { pad: -1 });
  },
  async week(page, phone) {
    if (phone) return;                                                            // next to the sign-up form, and phones don't show it
    await student(page, `Chem lab report ${day(3)} 11:59pm 3h\nCalc problem set ${day(2)} 8pm 90 min\nHistory essay ${day(6)} 4h\nRead Gatsby ${day(4)} 1h`, "practice mon/wed/fri 3:30-5:30");
    await page.goto(base + "/calendar");
    await page.waitForSelector("text=Study:");
    await page.evaluate(() => document.querySelectorAll("*").forEach(e => { if (e.scrollHeight > e.clientHeight + 300 && /auto|scroll/.test(getComputedStyle(e).overflowY)) e.scrollTop = e.scrollHeight * 14.6 / 24; }));
    await shoot(page, "week", page.locator("main").first(), { pad: 0, height: 640 });
  },
  async energy(page, phone) {
    await student(page, `Read Gatsby ${day(6)} 1h\nHistory essay ${day(6)} 3h\nBiology notes ${day(5)} 1h`, "");
    await page.locator(".nudge-tab, .nudge-row").locator("visible=true").first().click();
    await page.locator('.energy-level[data-level="low"]').click();
    await page.waitForFunction(() => document.querySelector('.energy-level[data-level="low"]').getAttribute("aria-pressed") === "true");
    await shoot(page, "energy" + phone, page.locator("#energy"), { pad: -2 });
  },
};

(async () => {
  fs.mkdirSync(folder, { recursive: true });
  const browser = await chromium.launch(process.env.PICTURES_SETUP ? require(path.resolve(process.env.PICTURES_SETUP)).launch : {}), only = process.argv[4];
  for (const [name, take] of Object.entries(PICTURES)) {
    for (const [phone, size] of Object.entries(SIZES)) {
      if (only && !(name + phone).startsWith(only)) continue;
      const context = await browser.newContext({ ...size, deviceScaleFactor: 2, reducedMotion: "reduce", locale: "en-US", timezoneId: "America/New_York" });
      if (process.env.PICTURES_SETUP) await require(path.resolve(process.env.PICTURES_SETUP)).context(context);
      const page = await context.newPage();
      await take(page, phone);
      await context.close();
    }
  }
  if (!only || only === "share") {
    const page = await (await browser.newContext({ viewport: { width: 1200, height: 630 }, locale: "en-US", timezoneId: "America/New_York", reducedMotion: "reduce" })).newPage();
    if (process.env.PICTURES_SETUP) await require(path.resolve(process.env.PICTURES_SETUP)).context(page.context());
    await page.goto(base + "/");                                                  // what a message with a link to Syllabix shows
    await page.waitForFunction(() => document.querySelectorAll(".lp-start.is-in").length === 4);
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(folder, "share.png") });
    if (only) { await browser.close(); return; }
    const lines = Object.entries(sizes).map(([name, size]) => `    '${name}': (${size.join(", ")}),`);
    fs.writeFileSync(path.join(__dirname, "..", "templates", "partials", "pictures.html"),
      "{# (width, height) of static/pictures/*.webp as they are shown; they have twice as many pixels. Written by frontend/pictures.js. #}\n{% set pictures = {\n" + lines.join("\n") + "\n} %}\n");
  }
  await browser.close();
})();
