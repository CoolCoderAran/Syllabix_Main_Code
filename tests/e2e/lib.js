/* Shared Playwright harness for the e2e scripts (run by tests/e2e/test_*.py against a live server).
 *
 * Hermetic: all scripts come from our own server. The typeface (Google Fonts) is left out, and every other
 * request to somebody else is blocked and reported, so a run never depends on the network.
 *
 * Output protocol (parsed by tests/support/node.py): one "PASS name" / "FAIL name  [detail]" line per
 * check; exit code 1 if anything failed.
 *
 * With E2E_FULL_BROWSER=1 it is a complete Chromium instead of the slim one, which has no notifications, for example.
 *
 * After a failure, tests/e2e/.out/ has a picture of the page. With E2E_TRACE=1 also a recording of every
 * step before it: npx playwright show-trace tests/e2e/.out/<name>.zip */
const path = require("path");
const { chromium } = require("playwright");

let pass = 0, fail = 0;
function check(name, ok, detail) {
  ok ? pass++ : fail++;
  console.log((ok ? "PASS " : "FAIL ") + name + (!ok && detail !== undefined ? "  [" + String(detail).replace(/\s+/g, " ").slice(0, 400) + "]" : ""));
  return ok;
}

/** profile: a browser that remembers, like a student's own, also the pages for its Back button. (In the other kind no app can be installed.) */
async function open(base, viewport, { isMobile = false, javaScriptEnabled = true, args = [], userAgent, profile = false } = {}) {
  const program = { args, ...(process.env.E2E_FULL_BROWSER === "1" ? { channel: "chromium" } : {}), ...(profile ? { ignoreDefaultArgs: ["--disable-back-forward-cache"] } : {}) };
  const device = { viewport, isMobile, hasTouch: isMobile, javaScriptEnabled, deviceScaleFactor: 1, userAgent, timezoneId: "America/New_York", locale: "en-US" };
  const browser = profile ? null : await chromium.launch(program);
  const context = profile ? await chromium.launchPersistentContext("", { ...program, ...device }) : await browser.newContext(device);
  const problems = [];
  await context.route(/^https?:\/\//, async route => {
    const url = route.request().url();
    if (url.startsWith(base)) return route.continue();
    if (/fonts\.(googleapis|gstatic)\.com/.test(url)) return route.fulfill({ status: 200, contentType: "text/css", body: "" });
    problems.push("unexpected external request: " + url);
    return route.abort();
  });
  const page = await context.newPage();
  page.on("console", m => { if (m.type() === "error") problems.push("console error: " + m.text()); });
  page.on("pageerror", e => problems.push("page error: " + e.message));
  page.on("response", r => { if (r.url().startsWith(base) && r.status() >= 500) problems.push(`HTTP ${r.status()} ${r.url()}`); });
  page.on("dialog", d => d.accept());
  const tracing = process.env.E2E_TRACE === "1", failedBefore = fail;
  if (tracing) await context.tracing.start({ screenshots: true, snapshots: true });
  async function close(name) {
    const file = path.join(__dirname, ".out", name), failed = fail > failedBefore;
    if (failed) await page.screenshot({ path: file + ".png", fullPage: true }).catch(e => console.log("no picture: " + e));
    if (tracing) await context.tracing.stop(failed ? { path: file + ".zip" } : {});
    await (browser || context).close();
  }
  return { page, problems, close };
}

/** Problems collected since the last call (and clears them). */
function drain(problems) {
  const out = problems.splice(0, problems.length);
  return out;
}

/** No network in flight and two frames painted: late renders (charts, lists) have landed. */
async function settled(page) {
  await page.waitForLoadState("networkidle").catch(() => null);
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
}

async function api(page, method, url, body) {
  return page.evaluate(async ({ method, url, body }) => {
    const token = (document.querySelector('meta[name="csrf-token"]') || {}).content
               || (document.querySelector('input[name="csrf_token"]') || {}).value || "";
    const r = await fetch(url, { method, headers: { "Content-Type": "application/json", "X-CSRF-Token": token,
                                                    "X-Requested-With": "XMLHttpRequest" },
                                 body: body === undefined ? undefined : JSON.stringify(body) });
    let data = null;
    try { data = await r.json(); } catch (e) { /* not JSON */ }
    return { status: r.status, data };
  }, { method, url, body });
}

/** How much wider than the window the page is. (The body counts in pixels of its own: the interface size zooms it.) */
async function overflowX(page) {
  return page.evaluate(() => {
    const w = window.innerWidth;
    return Math.round(Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth * document.body.currentCSSZoom : 0) - w);
  });
}

function finish() {
  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
}

module.exports = { open, check, drain, api, overflowX, settled, finish };
