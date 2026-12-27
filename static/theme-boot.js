/* Runs in <head>, before first paint, so there is never a flash of the wrong theme.
 * Order of trust: the server-rendered data-theme (the account's saved choice), then this browser's last choice, then the default.
 * "auto" follows the device: Modern Light, or the student's dark theme when the device is dark. Retired themes (nordic) and anything
 * unknown fall back to Calm Obsidian. Keep in sync with settings_store.THEMES and theme.js.
 * The bar of the phone above the page has the color of the page, too, which matters most in the app (install.js). */
(function () {
    var canvas = { obsidian: "#09090B", modern: "#F8FAFC", glass: "#0F172A", midnight: "#000000" };      // --bg-canvas in hub.css
    var root = document.documentElement;
    var theme = root.getAttribute("data-theme");
    if (theme === "auto") theme = window.matchMedia("(prefers-color-scheme: light)").matches ? "modern" : root.getAttribute("data-night-theme");
    if (!canvas[theme]) {
        try { theme = localStorage.getItem("appTheme"); } catch (e) { theme = null; }
    }
    if (!canvas[theme]) theme = "obsidian";
    root.setAttribute("data-theme", theme);
    var bar = document.createElement("meta"), paint = function () { bar.content = canvas[root.getAttribute("data-theme")]; };
    bar.name = "theme-color";
    paint();
    document.head.appendChild(bar);
    document.addEventListener("themechange", paint);
    if (root.getAttribute("data-typeface") === "readable") {        // everybody else needn't load it
        var typeface = document.createElement("link");
        typeface.rel = "stylesheet";
        typeface.href = "https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible+Next:wght@400;500;600;700;800&display=swap";
        document.head.appendChild(typeface);
    }
})();
