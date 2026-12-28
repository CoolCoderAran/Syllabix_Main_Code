/* "Migrate from To Do" in the browser (tests/e2e/test_todo_import_browser.py): a student on a phone with an empty planner
 * presses the tab -> Microsoft asks for the account -> the tasks are there -> once more, and nobody asks -> Undo.
 * This script is the page at Microsoft. The lists behind it are tests/support/microsoft_todo.py.
 *     node tests/e2e/todo_import.e2e.js <base-url> <email> <password>           */
const { open, check, drain, finish } = require("./lib");
const [base, email, password] = process.argv.slice(2);
setTimeout(() => { console.log("FAIL watchdog: the import hung"); process.exit(2); }, 90000).unref();

(async () => {
  const { page, problems, close } = await open(base, { width: 390, height: 760 }, { isMobile: true });
  const clean = step => { const p = drain(problems); check(`${step}: no console errors, page errors or 5xx`, p.length === 0, p.join(" | ")); };
  const toast = page.locator(".toast:not(.leaving) .toast-text"), action = name => page.locator(".toast:not(.leaving) .toast-action", { hasText: name });
  const status = page.locator("#plStatus"), titles = () => page.locator(".pl-row .pl-title").allInnerTexts(), sideways = () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  page.setDefaultTimeout(15000);
  let asked = null, allows = true, logins = 0;
  /* Microsoft: whoever has picked the account before is sent straight back. A code says what was asked for, so that the server can check it. */
  await page.route(/^https:\/\/login\.microsoftonline\.com\//, route => {
    const query = new URL(route.request().url()).search.slice(1);
    asked = Object.fromEntries(new URLSearchParams(query));
    const answer = allows ? { code: `M${++logins}.${Buffer.from(query).toString("base64")}` } : { error: "access_denied" };
    const back = `${asked.redirect_uri}?${new URLSearchParams({ state: asked.state, ...answer })}`;
    return asked.prompt ? route.fulfill({ contentType: "text/html", body: `<title>Pick an account</title><a href="${back.replace(/&/g, "&amp;")}">maya@outlook.example</a>` })
      : route.fulfill({ status: 302, headers: { location: back } });
  });
  try {
    await page.goto(base + "/login");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await Promise.all([page.waitForURL(/\/dashboard$/), page.click("form:not([data-demo]) button[type=submit]")]);
    await page.goto(base + "/planner");

    const offer = page.getByRole("button", { name: "Migrate from To Do", exact: true });
    await offer.waitFor();
    const box = await offer.boundingBox();
    check("it stands out in the row above the list, as wide as a phone and easy to hit", (await sideways()) <= 0 && box.width > 250 && box.height >= 36, JSON.stringify(box));
    await offer.tap();
    await page.getByRole("link", { name: "maya@outlook.example" }).waitFor();
    check("Microsoft is asked for reading tasks, and nothing that lasts", asked.scope === "User.Read Tasks.Read", asked.scope);
    await page.goBack();
    await page.locator("#plInput").waitFor();
    check("the Back button leads to a planner that isn’t waiting for anything", (await status.innerText()) === "" && (await titles()).length === 0);
    await offer.tap();
    await page.getByRole("link", { name: "maya@outlook.example" }).tap();
    await toast.waitFor();
    check("one press later the tasks are there", (await toast.innerText()) === "Imported 4 tasks with 2 steps from Microsoft To Do.", await toast.innerText());
    check("...in “All active”, all of them", (await titles()).sort().join() === "Call grandma,Lab report,Pay rent,Vocabulary" && await page.locator('.pl-view[data-view="active"][aria-selected="true"]').isVisible(), (await titles()).join());
    check("what couldn’t come along is said by name", (await status.innerText()) === "Microsoft account: maya@outlook.example. “Pay rent” repeats in a way that Syllabix doesn’t know, so it’s here once.", await status.innerText());
    check("the address is the one of the Planner again", page.url() === base + "/planner", page.url());
    clean("the first import");

    const sent = [];
    page.on("request", r => { if (r.method() === "POST") sent.push(new URL(r.url()).pathname); });
    await page.reload();
    await page.locator(".pl-view[data-view=active]").tap();
    await page.locator(".pl-row").first().waitFor();
    check("a reload imports nothing", !sent.some(path => path.includes("/import/")), sent.join());
    check("whoever has done it doesn’t see the tab again", (await page.locator("#plMigrate").count()) === 0 && await page.getByText("Import & export").isVisible());
    await page.locator(".pl-row", { hasText: "Lab report" }).locator(".pl-title").tap();
    await page.locator("#plInspBody").getByText("Draw the graph").first().waitFor();
    const note = await page.locator("#plInspBody textarea").first().inputValue();
    check("a task has its steps and its note, line by line", note === "Two pages.\nThe rubric (https://school.example/rubric)", note);
    await page.locator("#inspectorClose").tap();

    await page.locator("#plExport summary").tap();
    check("the menu fits on a phone", (await sideways()) <= 0 && (await page.locator(".pl-export-menu").boundingBox()).x >= 0);
    await page.getByRole("button", { name: "Migrate from To Do" }).tap();
    await toast.filter({ hasText: "Nothing new" }).waitFor();
    check("the second time nobody has to pick an account, and nothing comes twice", !asked.prompt && asked.login_hint === "maya@outlook.example" && (await toast.innerText()) === "Nothing new in Microsoft To Do.");
    await action("Use another account").tap();
    await page.getByRole("link", { name: "maya@outlook.example" }).waitFor();
    check("another account can be picked", asked.prompt === "select_account" && !asked.login_hint);
    allows = false;
    await page.goto(base + "/planner");
    await page.locator("#plExport summary").tap();
    await page.getByRole("button", { name: "Migrate from To Do" }).tap();
    await toast.filter({ hasText: "permission" }).waitFor();
    check("whoever doesn’t allow it is told so", await action("Try again").isVisible());
    drain(problems);                                                            // the browser logs the 403
  } catch (e) {
    check("the import: " + e.message.split("\n")[0], false, page.url());
  }
  await close("todo_import");
  finish();
})();
