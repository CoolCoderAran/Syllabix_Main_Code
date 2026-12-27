/* Reminders on a student's devices, in Chromium against a live Syllabix (tests/e2e/test_notifications_browser.py): allowing them, getting one
 * while Syllabix is closed, tapping it, turning kinds off, and what that locks elsewhere. The message goes the whole way: this server encrypts
 * and signs it, a push service of our own (tests/support/push.py) takes it as strictly as Apple's, and here it is handed to the service worker.
 *
 * Only Google's servers can give a browser a real subscription, so ``subscribe`` gives one of our push service. And the slim Chromium that runs
 * on GitHub shows no notifications at all: there the service worker writes down what it would show. A complete Chromium shows the real ones.
 * GET <push-url>/tick?at=<time> makes the server look as if it was that time. How a Safari reads a message itself is in jsdom/notify.test.js.
 *   node tests/e2e/notifications.e2e.js <base-url> <push-url> <email> <email of another student, on a phone> <password> <noon today, where they live> */
const { open, check, drain, api, overflowX, settled, finish } = require("./lib");
const [base, push, laptop, mobile, password, noon] = process.argv.slice(2);
setTimeout(() => { console.log("FAIL watchdog: the notifications hung"); process.exit(2); }, 170000).unref();

const ask = async path => (await fetch(push + path)).json();
const at = (hour, minute = 0, day = 0) => new Date(Date.parse(noon) + ((hour - 12) * 60 + minute + day * 1440) * 60000).toISOString();
/** The clock of the server at another time of the day: how many messages went out? */
const tick = when => ask("/tick?at=" + encodeURIComponent(when));

const PIXEL = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36";
const IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1";

/** A browser in which somebody is logged in. `answer`: what they say when it asks whether Syllabix may show notifications. */
async function device(email, viewport, { answer = "granted", userAgent, isMobile, without = [], before } = {}) {
  const subscription = await ask("/browser"), opened = await open(base, viewport, { isMobile, userAgent }), { page } = opened, context = page.context();
  if (answer === "granted") await context.grantPermissions(["notifications"], { origin: base });
  await context.addInitScript(({ subscription, answer, without }) => {
    if (location.protocol === "about:") return;
    for (const name of without) delete window[name];
    if (window.Notification) {
      let now = localStorage.getItem("allowed") || "default";
      Object.defineProperty(Notification, "permission", { get: () => now });
      Notification.requestPermission = async () => { window.asked = (window.asked || 0) + 1; now = answer; localStorage.setItem("allowed", now); return now; };
    }
    if (window.ServiceWorkerRegistration) {                     // what the page itself shows
      const real = ServiceWorkerRegistration.prototype.showNotification;
      window.saidHere = [];
      ServiceWorkerRegistration.prototype.showNotification = async function (title, options) { await real.call(this, title, options).catch(() => null); window.saidHere.push({ title, ...options }); };
    }
    if (window.PushManager) {
      const made = options => ({ endpoint: subscription.endpoint, options, toJSON: () => ({ endpoint: subscription.endpoint, expirationTime: null, keys: subscription.keys }),
                                 unsubscribe: async () => { localStorage.removeItem("subscribed"); return true; } });
      const key = text => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0)).buffer;
      PushManager.prototype.subscribe = async options => { window.wanted = options; localStorage.setItem("subscribed", btoa(String.fromCharCode(...new Uint8Array(options.applicationServerKey)))); return made(options); };
      PushManager.prototype.getSubscription = async () => { const used = localStorage.getItem("subscribed"); return used ? made({ applicationServerKey: key(used) }) : null; };
    }
  }, { subscription, answer, without });
  if (before) await before(context);
  await page.goto(base + "/login");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await Promise.all([page.waitForURL(url => !/login/.test(url.pathname), { timeout: 20000 }), page.press("#password", "Enter")]);

  let sent = 0, cdp = null, registration = null;
  const worker = async () => {
    const found = context.serviceWorkers()[0] || await context.waitForEvent("serviceworker", { timeout: 8000 });
    await found.evaluate(async () => {
      if (self.shown) return;
      self.shown = [];
      const real = self.registration.showNotification.bind(self.registration), one = self.registration.getNotifications.bind(self.registration);
      let works = true, waiting = [];
      self.registration.showNotification = async (title, options) => {
        try { await real(title, options); } catch (_) { works = false; }
        self.shown.push({ title, ...options });
        waiting.splice(0).forEach(go => go());
      };
      self.untilMoreThan = async count => { while (self.shown.length <= count) await new Promise(go => waiting.push(go)); };
      /** On the screen now: a second one with the same tag has taken the place of the first. */
      self.onScreen = async () => works ? (await one()).map(n => ({ title: n.title, body: n.body, tag: n.tag, silent: n.silent, data: n.data }))
        : [...new Map(self.shown.map(n => [n.tag, n])).values()];
      self.badge = [];
      Object.defineProperty(self.navigator, "setAppBadge", { value: async n => { self.badge.push(n); } });
    });
    return found;
  };
  return {
    ...opened, context, worker,
    see: async path => { await page.goto("about:blank"); await page.goto(base + path); await settled(page); },
    clean: name => { const found = drain(opened.problems); check(`${name}: a clean console`, !found.length, found.join(" | ")); },
    /** What came for this device since the last time, and the service worker gets it as if nobody had Syllabix open. */
    async receive() {
      const all = await ask("/messages/" + subscription.name), fresh = all.slice(sent);
      sent = all.length;
      const sw = await worker();
      if (!cdp) {
        cdp = await context.newCDPSession(page);
        const found = new Promise(resolve => cdp.on("ServiceWorker.workerRegistrationUpdated", event => event.registrations.filter(r => !r.isDeleted).forEach(resolve)));
        await cdp.send("ServiceWorker.enable");
        registration = (await found).registrationId;
      }
      for (const message of fresh) {
        const before = await sw.evaluate(() => self.shown.length);
        await cdp.send("ServiceWorker.deliverPushMessage", { origin: base, registrationId: registration, data: JSON.stringify(message) });
        await sw.evaluate(count => self.untilMoreThan(count), before);
      }
      return fresh.map(({ notification }) => ({ ...notification, ...notification.data }));
    },
    shown: async () => (await worker()).evaluate(() => self.shown),
    onScreen: async () => (await worker()).evaluate(() => self.onScreen()),
    /** A tap on the last one that was shown: what is opened then, or which page comes to the front. (Browsers only do either after a real tap.) */
    tap: async () => (await worker()).evaluate(async () => {
      const last = self.shown[self.shown.length - 1], event = new ExtendableEvent("notificationclick"), did = { closed: false, opened: [], front: [] }, wait = [];
      Object.defineProperty(event, "notification", { value: { ...last, close() { did.closed = true; } } });
      event.waitUntil = promise => wait.push(promise);
      self.clients.openWindow = async url => { did.opened.push(url); return null; };
      WindowClient.prototype.focus = async function () { did.front.push(new URL(this.url).pathname); return this; };
      self.dispatchEvent(event);
      await Promise.all(wait);
      return did;
    })
  };
}

const text = (page, selector) => page.locator(selector).first().innerText();
const toast = (page, words) => page.locator(".toast", { hasText: words }).first().waitFor({ timeout: 8000 }).then(() => true, () => false);

/* ---- a laptop: from the first question to the settings that lock a switch ---- */
async function theLaptop() {
  const me = await device(laptop, { width: 1440, height: 900 }), { page } = me;
  try {
    await me.see("/dashboard");
    check("the bell has a dot until somebody has looked behind it", await page.isVisible("#bellDot"));
    check("nobody is asked without having pressed something", await page.evaluate(() => !window.asked));
    await page.click("#bellBtn");
    check("the bell opens a list, and offers this device", await page.isVisible("#bellPanel") && /also while Syllabix is closed/.test(await text(page, ".bell-device")));
    await page.keyboard.press("Escape");
    check("Esc closes it, and the focus is on the bell again", !await page.isVisible("#bellPanel") && await page.evaluate(() => document.activeElement.id) === "bellBtn");

    await page.click("#bellBtn");
    await page.click("#bellTurnOn");
    check("one press turns this device on", await toast(page, "reminds you from now on"));
    check("...the browser was asked once, for visible notifications and with the key of this server", await page.evaluate(() => window.asked === 1 && window.wanted.userVisibleOnly === true && window.wanted.applicationServerKey.length === 65));
    check("...and the offer is gone", !await page.locator(".bell-device").count());

    await me.see("/settings#notifications");
    await page.locator("#deviceList strong").waitFor();
    check("the settings know this device by name", /^Chrome on Linux \(this one\)$/.test(await text(page, "#deviceList strong")), await text(page, "#deviceList"));
    await page.click("#deviceTest");
    check("a test can be sent", await toast(page, "Sent."));
    const [test] = await me.receive();
    check("...it arrives and is shown", test.title === "It works" && (await me.onScreen()).some(n => n.title === "It works" && n.body === "This is how Syllabix reminds you."), JSON.stringify(await me.onScreen()));

    /* The evening: three things are due tomorrow. Nobody has the page in front of them. */
    check("at 5:59 PM there is nothing to say", await tick(at(17, 59)) === 0);
    check("at 6 PM one message goes out", await tick(at(18)) === 1);
    const [evening] = await me.receive();
    check("...about all that is due tomorrow", evening.title === "2 things are due tomorrow" && evening.body === "Essay outline and Lab report", JSON.stringify(evening));
    const [shown] = (await me.shown()).slice(-1);
    check("...with the icon of Syllabix, and the small one for Android", /icon-192\.png$/.test(shown.icon) && /badge-96\.png$/.test(shown.badge) && shown.silent === false);
    check("...and a number on the icon of the app", (await (await me.worker()).evaluate(() => self.badge)).length > 0);
    check("a minute later it isn't said again", await tick(at(18, 1)) === 0);

    const tapped = await me.tap(), [address] = tapped.opened;
    check("a tap opens it in a window of its own, so nothing that was open is lost", tapped.closed && /^\/notifications\/\d+$/.test(address) && !tapped.front.length, JSON.stringify(tapped));
    await me.see(address);
    check("...where it belongs", new URL(page.url()).pathname === "/planner", page.url());
    await page.click("#bellBtn");
    await page.locator(".bell-item").first().waitFor();
    check("the bell has it, too, as seen", /2 things are due tomorrow/.test(await text(page, ".bell-item")) && !await page.locator(".bell-item.is-new", { hasText: "2 things" }).count());
    await page.keyboard.press("Escape");

    /* "Remind me" on one task */
    const later = (await api(page, "GET", "/planner?json=1")).data.tasks.find(t => t.title === "Read chapter 7").id;
    await me.see("/planner?task=" + later);
    const remind = page.locator("#inspector .remind [role=switch]");
    await remind.waitFor();
    check("a task has a switch, and it is on", await remind.getAttribute("aria-checked") === "true" && /The evening before, and 2 h before it’s due/.test(await text(page, "#inspector .remind-when")));
    await remind.click();
    await toast(page, "No more reminders for “Read chapter 7”.");
    await page.waitForFunction(() => document.querySelector("#inspector .remind [role=switch]").getAttribute("aria-checked") === "false");
    await settled(page);
    check("turned off, it isn't announced", await tick(at(18, 0, 1)) === 0);
    await page.locator("#inspector .remind [role=switch]").click();
    await page.waitForFunction(() => document.querySelector("#inspector .remind [role=switch]").getAttribute("aria-checked") === "true");
    await settled(page);

    /* What the settings turn off is locked elsewhere */
    await me.see("/settings#notify_events");
    await page.locator("label.switch:has(#f-notify_events)").click();
    check("with a kind, its time is locked, and what depends on it", await page.isDisabled("#f-events_minutes") && await page.isDisabled("#f-notify_connected") && !await page.isDisabled("#f-blocks_minutes"));
    await page.locator("label.switch:has(#f-notify)").click();
    check("with all of them off, everything else is locked", await page.locator('[data-section="notifications"] input:not(:disabled), [data-section="notifications"] select:not(:disabled)').count() === 1);
    await page.locator("label.switch:has(#f-notify)").click();
    await page.click("#saveBtn");
    await toast(page, "Setting saved.");
    await me.see("/calendar");
    await page.evaluate(() => window.SPCal.openEditor({ item: window.SPCal.state.events.find(e => e.title === "Biology") }));
    const locked = page.locator("#evRemind [role=switch]");
    check("an event says that the settings have turned events off", /Events are turned off in the settings\./.test(await text(page, "#evRemind")) && await locked.getAttribute("aria-disabled") === "true" && await locked.getAttribute("aria-checked") === "false", await text(page, "#evRemind"));
    await locked.click({ force: true });
    check("...and its switch is locked", await locked.getAttribute("aria-checked") === "false");
    check("...with the way there", await page.locator("#evRemind a").getAttribute("href") === "/settings#notify_events");
    await api(page, "POST", "/api/settings", { changes: { notify_events: true } });
    await me.see("/calendar");
    await page.evaluate(() => window.SPCal.openEditor({ item: window.SPCal.state.events.find(e => e.title === "Biology") }));
    await page.locator("#evRemind [role=switch]").click();
    await page.waitForFunction(async () => (await (await fetch("/api/settings")).json()).settings.notify_muted.includes("Biology"), null, { timeout: 5000 });
    check("turned on again, a single one can be turned off", await page.locator("#evRemind [role=switch]").getAttribute("aria-checked") === "false");
    await me.see("/settings#notify_muted");
    check("...which the settings show and can take back", !await page.locator('#f-notify_muted input[value="Biology"]').isChecked() && await page.locator('#f-notify_muted input[value="History"]').isChecked());

    /* The focus timer: the page and the server say it with one voice */
    await me.see("/focus");
    await api(page, "POST", "/focus/start", { mode: "countdown", planned_minutes: 5 });
    check("the end of a session comes from the server", await tick(new Date(Date.now() + 5 * 60000 + 2000).toISOString()) >= 1);
    const timer = (await me.receive()).find(m => m.tag === "syllabix-timer");
    await page.evaluate(() => window.SPNotify.show("Focus session complete", "Nice work. Time for a break.", Date.now()));
    check("...so the page leaves it at that", timer && timer.title === "Focus session complete" && await page.evaluate(() => window.saidHere.length) === 0, JSON.stringify(timer));
    await page.evaluate(() => { window.SPNotify.show("Your break is over", "Ready for the next focus session?", Date.now() + 60000); });
    const own = await page.waitForFunction(() => window.saidHere[0], null, { timeout: 15000 }).then(found => found.jsonValue(), () => null);
    check("...and says it itself if nothing comes, in place of the last one", own && own.title === "Your break is over" && own.tag === timer.tag
          && (await me.onScreen()).filter(n => n.tag === "syllabix-timer").length === 1, JSON.stringify([own, await me.onScreen()]));
    const back = await me.tap();
    check("a tap on it goes back to the page with the timer, not to a second one", back.front.join() === "/focus" && !back.opened.length, JSON.stringify(back));
    me.clean("the laptop");

    /* Logged out, this browser is quiet */
    await me.see("/settings#security");
    await Promise.all([page.waitForURL(/login/), page.locator('form[action="/logout"] button', { hasText: "Log out" }).first().click()]);
    check("whoever logs out gets nothing more here", await tick(at(18, 0, 3)) === 0 && !(await me.receive()).length);
  } finally {
    await me.close("notifications-laptop");
  }
}

/* ---- phones and tablets ---- */
async function aPhone() {
  const me = await device(mobile, { width: 390, height: 844 }, { isMobile: true, userAgent: PIXEL }), { page } = me;
  try {
    await me.see("/dashboard");
    check("phone: a message offers it once", await toast(page, "Syllabix can remind you on this device"));
    await page.click("#bellBtn");
    const box = await page.locator("#bellPanel").boundingBox();
    check("phone: the list fits on the screen", box.x >= 0 && box.x + box.width <= 390 && await overflowX(page) <= 0, JSON.stringify(box));
    check("phone: opening the bell answers the message", await page.locator(".toast:not(.leaving)", { hasText: "Syllabix can remind you" }).count() === 0);
    await page.click("#bellTurnOn");
    check("phone: turned on with one tap", await toast(page, "reminds you from now on"));
    await me.see("/settings#devices");
    await page.locator("#deviceList strong").waitFor();
    check("phone: it has a name of its own", /^Chrome on Android phone/.test(await text(page, "#deviceList strong")), await text(page, "#deviceList"));
    check("phone: the settings fit", await overflowX(page) <= 0);
    check("phone: the evening comes here as well", await tick(at(18)) >= 1 && (await me.receive()).some(m => /tomorrow/.test(m.title)));
    await me.see("/dashboard");
    check("phone: it isn't offered a second time", !await page.waitForSelector(".toast:has-text('Syllabix can remind you')", { timeout: 4600 }).then(() => true, () => false));
    await me.see("/settings#devices");
    await page.locator("#deviceOff").click();
    check("phone: and can be turned off again", await toast(page, "No more reminders on that device.") && /None yet/.test(await text(page, "#deviceList")) && await page.isVisible("#deviceOn"));
    me.clean("the phone");
  } finally {
    await me.close("notifications-phone");
  }
}

async function theOthers() {
  /* Safari on an iPhone has no notifications until Syllabix is on the Home Screen. */
  const iphone = await device(mobile, { width: 393, height: 852 }, { isMobile: true, userAgent: IPHONE, without: ["PushManager", "Notification"] });
  try {
    await iphone.see("/dashboard");
    check("iPhone: the message knows that it takes a few steps", await toast(iphone.page, "Syllabix can remind you"));
    await iphone.page.locator(".toast-action", { hasText: "Show me how" }).click();
    const steps = await iphone.page.locator(".bell-device li").allInnerTexts();
    check("iPhone: and shows them", steps.length === 3 && /Add to Home Screen/.test(steps[1]) && !await iphone.page.locator("#bellTurnOn").count(), steps.join(" | "));
    iphone.clean("the iPhone");
  } finally {
    await iphone.close("notifications-iphone");
  }
  /* Blocked: then the page itself says what is new, as long as it is open. */
  const blocked = await device(mobile, { width: 820, height: 1180 }, { isMobile: true, answer: "denied", before: context => context.addInitScript(() => { if (location.protocol !== "about:") localStorage.setItem("allowed", "denied"); }) });
  try {
    await blocked.see("/planner");
    await blocked.page.click("#bellBtn");
    check("blocked: the bell says how to allow it", /blocks notifications/.test(await text(blocked.page, ".bell-device")) && await blocked.page.locator(".bell-device li").count() === 2);
    await blocked.page.keyboard.press("Escape");
    await ask("/soon");                                              // now there is something that begins in four minutes
    await blocked.page.evaluate(() => { document.dispatchEvent(new Event("visibilitychange")); });
    check("blocked: the page says it while it is open", await toast(blocked.page, "Study group"), await blocked.page.locator(".toast-region").innerText());
    blocked.clean("the tablet");
  } finally {
    await blocked.close("notifications-blocked");
  }
}

(async () => {
  await theLaptop();
  await aPhone();
  await theOthers();
  finish();
})().catch(error => { console.log("FAIL crashed  [" + String(error && error.stack || error).replace(/\s+/g, " ").slice(0, 600) + "]"); process.exit(1); });
