/* The part of Syllabix that is awake while no page of it is open: it shows the notifications that backend/reminder_clock.py sends, and
 * opens the right page when one is tapped. (static/notify.js registers it, and static/install.js in the app.) It keeps no copies of pages or
 * files, so nobody ever sees something old because of it. Only if a page can't be loaded, it says so itself.
 *
 * The messages are "declarative" ones (https://w3c.github.io/push-api/#declarative-push-message): Safari, since version 18.4, shows them and
 * opens their address by itself, and this script only hears about it. That is good, because with an older one on an iPhone, openWindow may open
 * the start page instead of the one it was given (https://bugs.webkit.org/show_bug.cgi?id=263687). */
"use strict";

const SAFARI = /AppleWebKit/.test(self.navigator.userAgent) && !/Chrom/.test(self.navigator.userAgent);       // and every other browser on an iPhone or iPad

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(Promise.all([self.clients.claim(), ahead()])));

const pages = () => self.clients.matchAll({ type: "window", includeUncontrolled: true });
const address = page => { const at = new URL(page.url); return at.pathname + at.search; };
const tellPages = async tag => { (await pages()).forEach(page => page.postMessage({ type: "syllabix-notice", tag })); };        // the bell there looks again

self.addEventListener("push", event => {
    let told = event.notification;                              // the browser has read it already and shows it
    if (!told) try { told = event.data.json().notification; } catch (_) { /* something is shown all the same: a browser that sees nothing takes the permission away */ }
    const { title = "Syllabix has a reminder for you", body = "", tag = "syllabix", silent = false, data } = told || {};
    const { url = "/dashboard", page = "", unread = 0 } = data || {};
    event.waitUntil(Promise.all([
        event.notification ? null : self.registration.showNotification(title, {
            body, silent,
            tag,                                                // the same tag: it takes the place of the one before, without a second sound
            icon: "/static/icon-192.png",
            badge: "/static/badge-96.png",                      // the small one in the status bar of an Android phone
            data: { url, page }
        }),
        unread && self.navigator.setAppBadge ? self.navigator.setAppBadge(unread).catch(() => null) : null,
        tellPages(tag)
    ]));
});

self.addEventListener("notificationclick", event => {
    event.notification.close();
    event.waitUntil(open(event.notification.data));
});

let wanted = null;                                              // where the last tap should lead

/** A page that is open already comes to the front, so that a running focus timer isn't there twice. Any other stays as it is, with whatever
 *  is being typed in it, and there is a new one. */
async function open({ url, page }) {
    const all = await pages(), there = all.find(client => address(client) === page);
    try {
        if (there) {
            await there.focus();
            if (url !== page) await fetch(url, { redirect: "manual" });         // so that the server knows it was seen
            return tellPages();
        }
    } catch (_) { /* some browsers don't let us */ }
    if (SAFARI && all.length) {                                 // an app on the Home Screen has a single window: the page there goes by itself
        all[0].postMessage({ type: "syllabix-open", url });
        return all[0].focus().catch(() => null);
    }
    wanted = SAFARI ? { url, page } : null;
    return self.clients.openWindow(url);
}

/** Every page says when it is there. If Safari has opened the wrong one after a tap, it hears where to go. */
self.addEventListener("message", event => {
    if (wanted && address(event.source) !== wanted.page) event.source.postMessage({ type: "syllabix-open", url: wanted.url });
    wanted = null;
});

/* ---- a page without a connection. A browser has a button to load it again, but an app on the Home Screen has none, so this page has one. */
const NO_CONNECTION = `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#09090B">
<title>No connection — Syllabix</title>
<style>
body { margin: 0; background: radial-gradient(60% 45% at 50% 20%, rgba(99, 102, 241, 0.22), transparent 70%) #09090b; color: #a1a1aa; font: 15px/1.6 system-ui, sans-serif; }
main { box-sizing: border-box; min-height: 100vh; display: grid; place-content: center; justify-items: center; gap: 14px; padding: 24px; text-align: center; }
h1 { margin: 0; color: #fafafa; font-size: 28px; line-height: 1.2; letter-spacing: -0.03em; }
p { margin: 0; max-width: 34ch; }
button { min-height: 44px; margin-top: 10px; padding: 0 22px; border: 0; border-radius: 10px; background: #fafafa; color: #09090b; font: inherit; font-weight: 600; cursor: pointer; }
button:focus-visible { outline: 2px solid #818cf8; outline-offset: 3px; }
</style>
</head>
<body>
<main>
<h1>No connection</h1>
<p>Syllabix can’t be reached right now. Check your internet connection. Everything you’ve saved is still there.</p>
<button type="button" onclick="location.reload()">Try again</button>
</main>
<script>addEventListener("online", () => location.reload());</script>
</body>
</html>`;

/** The browser may ask for the page while this script is still waking up. (Not Safari, where that is younger than the rest and less proven.) */
const ahead = () => (!SAFARI && self.registration.navigationPreload ? self.registration.navigationPreload.enable() : null);

self.addEventListener("fetch", event => {
    if (event.request.mode === "navigate" && event.request.method === "GET") event.respondWith(load(event));        // nothing else goes through here
});

async function load(event) {
    try { return await event.preloadResponse || await fetch(event.request); } catch (_) {
        return new Response(NO_CONNECTION, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
    }
}

/* Now and then a push service gives a browser another address, perhaps weeks after Syllabix was last open. */
self.addEventListener("pushsubscriptionchange", event => event.waitUntil(renew(event)));

async function renew({ oldSubscription: old, newSubscription }) {
    if (!old) return;                                           // not every browser says which one it was. Then the next visit repairs it
    const fresh = newSubscription || await self.registration.pushManager.subscribe(old.options);
    await fetch("/api/notifications/devices/renew", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...fresh.toJSON(), old: old.endpoint, secret: old.toJSON().keys.auth })
    });
}
