/* Syllabix as an app, in Chromium against a live server (tests/e2e/test_install_browser.py): the card that offers it on phones, and the app
 * itself, with and without a connection.
 *
 * The slim Chromium that runs on GitHub never says that a page can be installed, and has no windows for apps. There a stand-in says so, and a
 * page that calls itself an app, as on an iPhone, has to do. With E2E_FULL_BROWSER=1 all of it is real: the browser's word and its question, the
 * installation, the window. What the card does in every other kind of browser is in jsdom/install.test.js.
 *   node tests/e2e/install.e2e.js <base-url> <student's email> <password> */
const { open, check, drain, overflowX, settled, finish } = require("./lib");
const audit = require("./audit");
const [base, student, password] = process.argv.slice(2), REAL = process.env.E2E_FULL_BROWSER === "1";
setTimeout(() => { console.log("FAIL watchdog: the app hung"); process.exit(2); }, 150000).unref();

const PIXEL = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36";
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1";
const THEMES = ["obsidian", "modern", "glass", "midnight"], CARD = "#installBanner";
const calm = "*, *::before, *::after { transition: none !important; animation: none !important; scroll-behavior: auto !important; }";        // judge what stays, not a frame on the way
const none = (name, list) => check(name, list.length === 0, list.slice(0, 5).join(" | "));
const box = (page, selector) => page.locator(selector).first().boundingBox();

async function phone(viewport, userAgent, more = {}) {
  const opened = await open(base, viewport, { isMobile: true, userAgent, ...more }), { page } = opened;
  await page.addInitScript(audit);
  await page.addInitScript(() => { if (location.protocol !== "about:") localStorage.setItem("sp_notify_asked", "1"); });          // the question about reminders is another test's
  return { ...opened, clean: label => none(`${label}: a clean console`, drain(opened.problems)),
    see: async path => { await page.goto(base + path); await page.addStyleTag({ content: calm }); await settled(page); },
    login: async () => {
      await page.goto(base + "/login");
      await page.fill("#email", student);
      await page.fill("#password", password);
      await Promise.all([page.waitForURL(/\/dashboard$/, { timeout: 20000 }), page.press("#password", "Enter")]);
    } };
}
const further = page => page.evaluate(() => scrollTo(0, innerHeight * 1.5));                    // on the landing page: below its first screen
const card = (page, timeout = 9000) => page.waitForSelector(CARD, { timeout }).then(() => true, () => false);

/** The browser says that Syllabix can be installed. (A real one by itself, if it can.) */
const ready = page => REAL ? null : page.evaluate(() => {
  const event = new Event("beforeinstallprompt", { cancelable: true });
  event.prompt = async () => { window.pressed = (window.pressed || 0) + 1; };
  event.userChoice = new Promise(resolve => { window.choose = () => resolve({ outcome: "accepted" }); });
  dispatchEvent(event);
});

/** The card is all there and easy to hit, and hides nothing for good. (smallest: of a button, in pixels. One pixel is how a larger interface is rounded) */
async function fits(label, page, smallest = 44) {
  const { width, height } = page.viewportSize(), at = await box(page, CARD);
  check(`${label}: the card is on the screen, and leaves room above it`, at.x >= 8 && at.x + at.width <= width - 8 && at.y >= 60 && at.y + at.height <= height && at.width <= 440, JSON.stringify(at));
  const targets = await page.locator(CARD + " button:visible").evaluateAll(all => all.map(b => {
    const r = b.getBoundingClientRect();
    return b.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)) ? Math.round(Math.min(r.width, r.height)) : 0;
  }));
  check(`${label}: ...with buttons for a thumb`, targets.length >= 1 && targets.every(size => size >= smallest), targets);
  none(`${label}: ...and nothing in it or around it is cut off or crowded`, [...await page.evaluate(() => AUDIT.layout()), ...await page.evaluate(() => AUDIT.touch())].filter(f => !/lies under|wider than the screen/.test(f)));
  const wider = await overflowX(page), last = await page.evaluate(() => { scrollTo(0, 1e6); return Math.max(...[...document.querySelectorAll("main, footer")].map(e => e.getBoundingClientRect().bottom)); });
  check(`${label}: ...the end of the page can be read above it, and it isn't wider than the screen`, last <= (await box(page, CARD)).y + 1 && wider <= 1, `${last} of ${(await box(page, CARD)).y}, ${wider} wider`);
  await page.evaluate(() => scrollTo(0, 0));
}

async function android() {
  const me = await phone({ width: 390, height: 780 }, PIXEL, { profile: REAL, args: REAL ? ["--bypass-app-banner-engagement-checks"] : [] }), { page } = me;
  try {
    /* ---- before the login ---- */
    await me.see("/");
    const cdp = await page.context().newCDPSession(page);
    const [manifest, wrong] = [await cdp.send("Page.getAppManifest"), await cdp.send("Page.getInstallabilityErrors")];
    check("the browser finds nothing that speaks against installing it", !manifest.errors.length && !wrong.installabilityErrors.length && /site\.webmanifest/.test(manifest.url), JSON.stringify([manifest.errors, wrong]));
    await further(page);
    if (!REAL) check("until the browser is ready there is no card", !await page.isVisible(CARD));
    await ready(page);
    check("landing page: then there it is, with one button", await card(page) && (await page.locator(CARD + " button:visible").allInnerTexts()).map(t => t.trim()).join() === ",Download");
    await fits("landing page", page);
    none("landing page: ...readable", await page.evaluate(() => AUDIT.contrast()));
    me.clean("landing page");

    /* ---- in the workspace, in every theme, with everything else that opens there ---- */
    await me.login();
    await me.see("/dashboard");
    await ready(page);
    check("dashboard: the card is there, too", await card(page));
    await fits("dashboard", page);
    for (const theme of THEMES) {
      await page.evaluate(t => AppTheme.set(t, { persist: false }), theme);
      await settled(page);
      none(`${theme}: the card is readable`, await page.evaluate(() => AUDIT.contrast()));
      const [bar, canvas] = await page.evaluate(() => [document.querySelector("meta[name=theme-color]").content, getComputedStyle(document.documentElement).getPropertyValue("--bg-canvas").trim()]);
      check(`${theme}: the bar of the phone has the color of the page`, bar === canvas, `${bar} / ${canvas}`);
    }
    await page.evaluate(() => AppTheme.set("obsidian", { persist: false }));
    for (const [size, smallest] of [["small", 40], ["xlarge", 48]]) {
      await page.evaluate(s => document.documentElement.setAttribute("data-interface-size", s), size);
      await settled(page);
      await fits(`dashboard, ${size}`, page, smallest);
    }
    await page.evaluate(() => { document.documentElement.setAttribute("data-interface-size", "medium"); SPToast.show("Deleted “Essay”.", { undo() {}, seconds: 99 }); });
    await settled(page);
    check("messages come above it", await page.evaluate(() => { const [message, card] = [".toast", "#installBanner"].map(s => document.querySelector(s).getBoundingClientRect()); return message.bottom <= card.top; }));
    await page.click("#bellBtn");
    check("a long list in the bell opens in front of it", await page.evaluate(() => {
      const panel = document.querySelector("#bellPanel"), card = document.querySelector("#installBanner").getBoundingClientRect();
      panel.style.height = "600px";                             // as high as it gets
      return panel.getBoundingClientRect().bottom > card.top + 20 && document.elementFromPoint(card.left + 60, card.top + 10).closest("#bellPanel") === panel;
    }));
    await page.keyboard.press("Escape");
    const hidden = [];
    await page.evaluate(() => AUDIT.rest());
    for (let i = 0; i < 40; i++) {
      await page.keyboard.press("Tab");
      const problem = await page.evaluate(() => AUDIT.focus());
      if (problem === null) break;
      if (problem && !/under \S*toast/.test(problem)) hidden.push(problem);                 // (a message may lie on top: it goes by itself)
    }
    none("whatever the keyboard reaches is above the card, or in it", hidden);

    await me.see("/planner");
    await ready(page);
    check("planner: here as well", await card(page));
    await fits("planner", page);
    await page.locator(".pl-view[data-view=active]").click();
    await page.locator("#plList .pl-row").nth(1).waitFor();
    await page.evaluate(() => document.querySelectorAll(".pl-select").forEach((tick, i) => i < 2 && tick.click()));
    check("planner: the bar for several tasks has the place while it is needed", await page.isVisible("#batchBar") && !await page.isVisible(CARD));
    await page.click("#batchCancel");
    check("planner: ...and then the card has it again", !await page.isVisible("#batchBar") && await page.isVisible(CARD));

    /* ---- Download ---- */
    await page.click("#installGet");
    if (!REAL) {
      check("Download asks the browser's own question", await page.evaluate(() => window.pressed) === 1 && await page.isVisible(CARD));
      await page.evaluate(() => window.choose());
    }
    await page.waitForSelector(CARD, { state: "hidden" });
    check("...and whatever they answer, the card goes", await page.evaluate(() => localStorage.getItem("sp_install_closed")) === "1");
    me.clean("the Android phone");
    if (REAL) await installed(me, cdp);
  } finally {
    await me.close("install-android");
  }
}

/** Really installed: the app has a window of its own. (Chrome's question is answered with "no" when nobody can see it, so this is done for it.) */
async function installed({ page }, cdp) {
  const app = { manifestId: base + "/login" }, context = page.context();
  await cdp.send("PWA.install", app);
  await cdp.send("PWA.changeAppUserSettings", { ...app, displayMode: "standalone" });
  const [mine] = await Promise.all([context.waitForEvent("page"), cdp.send("PWA.launch", app)]);
  await mine.waitForURL(/\/dashboard$/);
  await mine.waitForLoadState();
  check("the installed app opens in a window of its own, logged in already", await mine.evaluate(() => matchMedia("(display-mode: standalone)").matches));
  await insideTheApp("the installed app", mine);
}

/** In the app there is no card, but there is a page for when there is no connection. */
async function insideTheApp(label, page) {
  await page.waitForFunction(() => navigator.serviceWorker.controller, null, { timeout: 20000 });
  check(`${label}: doesn't offer itself`, !await page.isVisible(CARD));
  await page.goto(base + "/planner");
  check(`${label}: with a connection everything is as always`, await page.locator("#plList").count() === 1 && await page.title() === "Planner — Syllabix", await page.title());
  await page.context().setOffline(true);
  const answer = await page.goto(base + "/calendar");
  const says = async () => await page.title() === "No connection — Syllabix" && /can’t be reached right now/.test(await page.innerText("p")) && await page.isVisible("button");
  check(`${label}: without one, a page says so`, answer.status() === 503 && await says(), `${answer.status()} ${await page.title()}`);
  const button = await box(page, "button"), at = page.viewportSize() || await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
  check(`${label}: ...which fits`, button.height >= 44 && button.y + button.height < at.height && await overflowX(page) <= 0, JSON.stringify(button));
  await Promise.all([page.waitForEvent("load"), page.click("button")]);
  check(`${label}: “Try again” tries again`, await says() && page.url() === base + "/calendar", page.url());
  await Promise.all([page.waitForFunction(() => document.title === "Calendar — Syllabix", null, { timeout: 15000 }), page.context().setOffline(false)]);
  check(`${label}: and as soon as there is one again, the page is there by itself`, page.url() === base + "/calendar");
}

async function iphone(label, viewport) {
  const me = await phone(viewport, IPHONE), { page } = me;
  try {
    await me.see("/");
    check(`${label}: the first screen of the landing page belongs to its buttons`, !await card(page, 4700) && await page.locator("form[data-demo] button").first().isVisible());
    await further(page);
    check(`${label}: after a moment, how to get it`, await card(page) && (await page.locator(CARD + " button:visible").allInnerTexts()).map(t => t.trim()).join() === ",Show me how");
    await fits(label, page);
    await page.tap("#installHow");
    const steps = (await page.locator(CARD + " li:visible").allInnerTexts()).map(t => t.replace(/\s+/g, " ").trim());
    check(`${label}: three steps`, steps.length === 3 && /^Tap Share/.test(steps[0]) && /Add to Home Screen/.test(steps[1]) && await page.locator(CARD + " li svg").first().isVisible(), steps.join(" | "));
    await fits(`${label}, the steps`, page);
    none(`${label}: ...readable`, await page.evaluate(() => AUDIT.contrast()));
    await page.tap("#installClose");
    check(`${label}: closed`, !await page.isVisible(CARD));
    await page.reload();
    await further(page);
    check(`${label}: ...for good`, !await card(page, 4700));
    me.clean(label);
  } finally {
    await me.close("install-" + label.replace(/\W+/g, "-"));
  }
}

async function anAppOnAnIPhone() {
  const me = await phone({ width: 393, height: 852 }, IPHONE), { page } = me;
  try {
    await page.addInitScript(() => Object.defineProperty(navigator, "standalone", { value: true }));
    await me.login();
    await insideTheApp("the app on an iPhone", page);
    none("the app on an iPhone: a clean console, but for the connection", drain(me.problems).filter(p => !/ERR_INTERNET_DISCONNECTED|HTTP 503|status of 503/.test(p)));

    /* The icon for Android has no corners of its own, because every phone cuts another shape out of it: at worst the circle in the middle. */
    const icon = await page.evaluate(async () => {
      const { icons } = await (await fetch("/static/site.webmanifest")).json(), image = new Image();
      image.src = icons.find(i => i.purpose === "maskable").src;
      await image.decode();
      const canvas = Object.assign(document.createElement("canvas"), { width: image.width, height: image.height }), brush = canvas.getContext("2d");
      brush.drawImage(image, 0, 0);
      const { data } = brush.getImageData(0, 0, image.width, image.height);
      let clear = 0, outside = 0, drawing = 0;
      for (let i = 0; i < data.length; i += 4) {
        const x = (i / 4) % image.width - image.width / 2, y = Math.floor(i / 4 / image.width) - image.height / 2;
        const drawn = data[i] > 240 && data[i + 1] > 190;                        // the white S and its yellow dot
        if (data[i + 3] < 255) clear++;
        if (drawn) { drawing++; if (Math.hypot(x, y) > image.width * 0.4) outside++; }
      }
      return { width: image.width, height: image.height, clear, outside, drawing };
    });
    check("the icon for Android fills its square, and nothing of the S is ever cut off", icon.width === 512 && icon.height === 512 && icon.clear === 0 && icon.outside === 0 && icon.drawing > 9000, JSON.stringify(icon));
  } finally {
    await me.close("install-app");
  }
}

(async () => {
  await Promise.all([android(), (async () => { await iphone("iPhone", { width: 393, height: 852 }); await iphone("small iPhone", { width: 320, height: 568 }); })(),
                     (async () => { await anAppOnAnIPhone(); await iphone("iPhone on its side", { width: 740, height: 360 }); })()]);
  finish();
})().catch(error => { console.log("FAIL crashed  [" + String(error && error.stack || error).replace(/\s+/g, " ").slice(0, 600) + "]"); process.exit(1); });
