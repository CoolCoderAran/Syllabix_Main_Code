/* Theme switcher shared by the workspace and any page that wants one.
 *   AppTheme.set("glass")   apply now, remember in localStorage, save to the account. "auto" follows the device (settings page)
 *   AppTheme.get()          the theme that shows
 *   AppTheme.list           [{id, name, hint}]
 * Fires a "themechange" event on document so widgets can update their labels. Its detail is {theme, kept}: kept is false for a
 * preview, set(id, { persist: false }), which the settings page shows before anything is saved. */
(function () {
    "use strict";
    var LIST = [
        { id: "obsidian", name: "Calm Obsidian", hint: "Deep, quiet dark" },
        { id: "modern",   name: "Modern Light",  hint: "Clean and bright" },
        { id: "glass",    name: "Glassmorphism", hint: "Frosted gradient" },
        { id: "midnight", name: "Midnight Cyber", hint: "True black, cyan" }
    ];
    var root = document.documentElement, wanted = null, saving = false, light = window.matchMedia("(prefers-color-scheme: light)");

    function isValid(id) { return id === "auto" || LIST.some(function (t) { return t.id === id; }); }
    function get() { return root.getAttribute("data-theme") || "obsidian"; }

    function set(id, opts) {
        if (!isValid(id)) id = "obsidian";
        var shown = id !== "auto" ? id : light.matches ? "modern" : root.getAttribute("data-night-theme");
        root.setAttribute("data-theme", shown);
        try { localStorage.setItem("appTheme", shown); } catch (e) { /* private mode */ }
        var keep = !(opts && opts.persist === false);
        if (keep) { wanted = id; save(); }
        document.dispatchEvent(new CustomEvent("themechange", { detail: { theme: id, kept: keep } }));
    }
    light.addEventListener("change", function () { if ((window.APP_PREFS || {}).theme === "auto") set("auto", { persist: false }); });

    /* The page has changed already. One request at a time, so that of several quick choices the last one stays. If it can't be
       saved, this browser still remembers it, and the next choice tries again. */
    function save() {
        var prefs = window.APP_PREFS, id = wanted;
        if (saving || !window.AppPrefs || !prefs || !prefs.authenticated || prefs.theme === id) return;
        saving = true;
        window.AppPrefs.save({ theme: id }).catch(function () { wanted = null; }).then(function () {
            saving = false;
            if (wanted && wanted !== id) save();
        });
    }

    window.AppTheme = { list: LIST, get: get, set: set, isValid: isValid };
})();


