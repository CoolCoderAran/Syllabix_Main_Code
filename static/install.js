/* "Get the Syllabix app" on phones: a card at the bottom of the landing page, the dashboard and the Planner (partials/install_banner.html).
 * Syllabix is an app as it is (site.webmanifest, service-worker.js). This is the way to have it on the Home Screen.
 *
 * Chrome, Edge, Samsung Internet and Opera on Android say when they are ready ("beforeinstallprompt": after a tap and about half a minute,
 * and never if it is there already). Then "Download" installs it. No website can do that on an iPhone, and Firefox doesn't say anything, so
 * there the button is "Show me how".
 *
 * It comes only while nothing else is in front of the page, and on the landing page only below its first screen, which has the buttons to begin
 * with. Once it is closed it stays closed. The guide (/docs) knows the way, too. */
(function () {
    "use strict";
    const $ = id => document.getElementById(id), banner = $("installBanner"), UA = navigator.userAgent, CLOSED = "sp_install_closed";
    const COMES_AFTER = 4000, LOOKS_AGAIN = 3000;

    if (navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches) {         // this is the app
        if ("serviceWorker" in navigator) navigator.serviceWorker.register("/service-worker.js").catch(() => null);         // for when there is no connection
        return;
    }
    const iphone = /iPhone|iPod/.test(UA), android = /Android/.test(UA) && /Mobile/.test(UA);
    if (!(iphone || android) || (window.APP_PREFS || {}).demo) return;

    /** Those that can do it but don't say so. (Browsers inside other apps, like Instagram's, can't, and don't call themselves Safari.) */
    const silent = iphone ? /Safari\//.test(UA) && !/GSA\//.test(UA) : /Firefox\//.test(UA);
    let ready = null, waiting = false;                          // ready: the browser's own question, for when the button is pressed

    const closed = () => { try { return localStorage.getItem(CLOSED) !== null; } catch (_) { return false; } };
    function remember() { try { localStorage.setItem(CLOSED, "1"); } catch (_) { /* a browser that stores nothing asks again */ } }

    const busy = () => (window.SPShell ? window.SPShell.isBusy() : window.scrollY < window.innerHeight) || document.hidden || document.querySelector(".toast");
    function offer() {
        if (waiting || closed() || !banner.hidden) return;
        if (busy()) {
            waiting = true;
            setTimeout(() => { waiting = false; offer(); }, LOOKS_AGAIN);
            return;
        }
        $("installGet").hidden = !ready;
        $("installHow").hidden = !!ready;
        banner.hidden = false;
    }
    function close() {
        const focused = banner.contains(document.activeElement), main = document.querySelector("main");
        remember();
        banner.hidden = true;
        if (focused) { main.tabIndex = -1; main.focus({ preventScroll: true }); }        // or it would be lost
    }
    function showSteps() {
        const steps = banner.querySelector(iphone ? "[data-steps=iphone]" : "[data-steps=android]");
        remember();                                             // they know now: it stays until they close it, but doesn't come back
        $("installGet").hidden = $("installHow").hidden = true;
        steps.hidden = false;
        steps.focus({ preventScroll: true });
    }

    window.addEventListener("beforeinstallprompt", event => {
        event.preventDefault();                                 // no other banner of the browser's own
        ready = event;
        offer();
    });
    window.addEventListener("appinstalled", close);
    $("installClose").addEventListener("click", close);
    $("installHow").addEventListener("click", showSteps);
    $("installGet").addEventListener("click", async () => {
        const question = ready;
        ready = null;                                           // it can be asked only once
        if (!question) return;
        try {
            await question.prompt();
            await question.userChoice;                          // whichever it is: that was their answer
            close();
        } catch (_) { showSteps(); }
    });
    /** The page gets as much longer as the card is high, and messages come above it (install.css). */
    new ResizeObserver(() => document.documentElement.style.setProperty("--install-height", banner.offsetHeight + 24 + "px")).observe(banner);
    if (silent) setTimeout(offer, COMES_AFTER);
})();
