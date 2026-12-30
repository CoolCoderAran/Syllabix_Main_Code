# Design rules

Syllabix is for high school and college students: on a phone between two classes, on a laptop late in the evening. These are the
decisions about how its pages look and behave. Read them before changing a page.

They replace a first version that only counted how short a page was. The dashboard that came out of it was flat and empty, and it
was taken back. So the first rule is about looking.

## Before you change a page

1. **Look at it.** With the real font (Plus Jakarta Sans), in windows of 1440 × 780, 1920 × 950 and 390 × 760, in a dark theme and the
   light one, with a full semester and with an empty account. Then put before and after side by side.
2. **Change what was asked.** A bigger idea is shown as a picture first.
3. **Know what goes.** Before something is removed: who used it, and what made it good?

## The look

4. **One family.** Dashboard, calendar and Analytics belong together: large figures, cards, a side panel with small headings. A page
   may get shorter, but not flatter. Size shows what matters.
5. **Five slim cards, one row.** The figures on the dashboard stand side by side at every width, at most 80 pixels high. On a phone
   the labels get shorter, not the row longer.
6. **One place for a new task.** The bar “Say or type a task” is where it goes in. There is no second button for it beside the bar.
   It understands what the Planner's bar understands, typed or spoken, and the line below it says what that was, before and after.
7. **Room, not emptiness.** On a big screen the page keeps a width that is easy to read (1180 pixels) and stays in the middle.

## The side panel

8. **Closed until somebody opens it.** On a wide screen it then stays as the student leaves it. On a smaller one it is a drawer that
   never opens by itself.
9. **A nudge, not a nag.** One question leads to it: “Energy today?”, as a tab at the edge or as a slim row. It asks once a day.
   Answered, or closed without an answer, it is small and quiet until the next day. No pop-ups, no blinking, no counters.

## Energy

10. **One tap plans the day.** The level counts at once. One sentence says what happened, and Undo stands beside it.
11. **Low** keeps about half of today's study time: what is due today and the lightest of the rest. **Okay** keeps the plan. **High**
    keeps everything and adds the most important work in free gaps.
12. **What always holds.** Nothing moves past its deadline. Classes, events, the student's rules and the daily limit win over every
    level. No other plan fills a low day up again, and no text on the page argues with the level.
13. **No diary.** Only the latest level is stored. It is in no log, no statistic and no history, and it isn't sent to anybody.

## Everywhere

14. **Calm.** Late tasks aren't red, and nobody is counted down or shamed. Red is for errors, and for “no” in the comparison on the landing page.
15. **At once, and back again.** A change shows immediately. Whatever deletes, completes or plans something can be undone.
    Two things at the same time are possible, because a dentist doesn't care about Biology, but never by accident: whoever drags is refused, whoever
    types is asked once, and Syllabix itself never does it. A study block that collides says so instead of why it is there.
16. **For everyone.** All four themes, with colors only from the tokens in `static/hub.css`. Text has a contrast of at least 4.5:1.
    What is chosen or switched on says so with `aria-pressed`, `aria-selected`, `aria-checked` or `aria-current`: in the high contrast
    mode of Windows, which takes every background away, that is what gets a line around it.
    Everything works with a finger, with a keyboard and from 320 pixels on. Nothing depends on hovering, and hovering never looks
    like a choice. A student may pick another accent color, another typeface, more contrast and another size for everything: so a
    page measures the window by `--vh100` and `--vw100`, writes in `--typeface`, and divides a place on the screen (the mouse's, for
    example) by `AppPrefs.size()` before it goes into a style.

## Words

17. **One word for one thing.** The same thing has the same name on every page, in every message and in every mail:

    | We say | not |
    | --- | --- |
    | Syllabix AI (the chat, and what uses a language model); Syllabix (everything else) | Terra, Syllabix Intelligence |
    | log in, log out | sign in, sign out |
    | Plan my week, Rescue my week, Start focus | Rebalance week, Plan My Week, Start Focus |
    | demo (the app with a made-up semester, for visitors), example (what stands in the landing page’s planner at first) | sandbox, sample plan |
    | Best Fit (the order of the plan, in the Planner) | MCTS order |
    | done, course, badge, time zone, scheduling rules | complete, subject, achievement, timezone, Lisp rules |
    | reminder (what it says), notification (how a device shows it) | alert, push, ping |
    | 45 min, 1 h 15 min | 45m, 1.25 h |

    Buttons and headings are written like sentences; only pages (Focus Mode), themes and badges have names. American spelling, and
    ’ instead of '. No jargon: “the time you really need”, not “calibrated estimate”. The guide (`/docs`) may explain how things work.
    When a rule doesn’t work, the page says in plain words what happened and what to try. The engine’s own message is only for people who
    write code, and folded away.
18. **What a page says is true.** No promise that the app doesn't keep, no direction that leads nowhere, no sample whose numbers don't
    add up. When the code changes what is stored or sent, the privacy policy changes with it.
    **The landing page shows the app itself.** Its planner calculates (`backend/try_plan.py`), its pictures are taken of the app
    (`frontend/pictures.js`), and it mentions only what this server can do. No drawn screens, no invented figures, users or quotes.
    It opens with what every student knows, “Every assignment has a deadline. None have a plan.”, and the planner comes second.
    Its example makes room as soon as somebody goes into the field, and it can't be kept: an account begins with the student's own homework.
    One button at a time is filled, the one that comes next. After “Plan my week” the plan is in sight, on a phone as well.
    Its tone is formal: whole sentences, no contractions, no jokes. Its comparison (`templates/partials/comparison.html`) makes statements about
    other people's products: only what is documented, with sources and a date, and in doubt the green mark goes to the other product.
    **The public pages look like the app:** its default theme, buttons, fields and typeface (`static/landing-home.css`), and no color of their
    own. `tests/unit/test_public_look.py` compares both.

## One question, one answer

19. **Every page answers alike,** because each answer is worked out in one place, and a page asks there:

    | Question | Where |
    | --- | --- |
    | How long is the streak? | `backend/streaks.py` (one missed day a week is forgiven) |
    | What comes next? | `focus_cockpit.next_up` |
    | How full does a day get? | `backend/pace.py` (the usual pace; the daily limit only if a deadline needs it) |
    | What else is at this time? | `scheduling_data.busy_between`, and `inTheWayOf` in `static/calendar.js` while something is dragged |
    | When may study be planned? | `backend/study_hours.py` (days off, days with hours of their own, free time) |
    | What has the student set? | `backend/settings_store.py` |
    | What are they reminded of, when, in which words? | `backend/reminders.py` |
    | When does the week begin? | `timezones.week_start` |
    | How is a time, a length, a day written? | `backend/timezones.py` for the server, `SPText` in `static/prefs.js` for the scripts |
    | What did somebody type? | `backend/planner_nlp.py` and its twin `static/planner_nlp.js` |

    Always in the student's time zone and with the clock they chose, never by the clock or the language of the device.
20. **From our own server.** Scripts, styles, icons and sounds are ours, only the typefaces come from Google Fonts (Plus Jakarta Sans everywhere). Schools block the
    rest, and it is nobody's business who opens a page. A sound or a picture needs a license for public websites, and sounds are all
    equally loud (`static/audio/SOURCES.txt`).

## Voice

21. **Two ears.** In the bars on the dashboard and in the Planner the browser itself recognizes speech. In Syllabix AI, and only there,
    AssemblyAI does, which also tidies the text up. Without a key for it, the chat simply has no microphone.
22. **An honest microphone.** It listens only while its button is lit, and says where the recording goes. What was understood can be
    read before anything is saved or sent. Nothing is read aloud while it listens, or it would hear that.
23. **Nobody says it twice.** If something goes wrong, the recording is still there for “Try again”. Cancel throws it away. Whoever has
    little left of their hour a month sees that while they speak, not afterwards.

## Settings

24. **The app is good without them.** A default is what is right for most students. A setting is for where they really differ, not a way
    around a decision.
25. **One list.** A setting is an entry in `settings_store.SETTINGS`, a control in `templates/settings.html` and the one place in the app
    where it counts. What is valid, the limits of its field, the way back to its default and the download all follow from the entry.
    Its default is what the app does without it.
26. **No traps.** Where it can, a setting shows what it does before it is saved. Nothing counts before “Save changes”, and Undo takes it
    back. What nobody can take back, like deleted chats, asks first. Nothing a student turned off is lost, only hidden.
27. **Found in one go.** The page shows one section at a time, the most used first, the rest folded away. The search knows the words
    students would use, also those that aren't on the page. Every setting has an address (`/settings#focus_sound`), so a message that
    mentions one leads to it.

## Reminders

28. **Useful, then quiet.** A reminder says what is due, what begins or what is planned, and leads there. Nobody is called back (“We
    miss you”), nothing counts what was missed, and nothing is said twice. What belongs together comes in one message.
29. **On, until somebody turns it off.** Every kind has a switch and, where it makes sense, a time. A task and an event have “Remind me”.
    What the settings have turned off is locked everywhere else, with the reason and the way there, so no switch pretends to work.
30. **Asked once, and only after a press.** The browser's own question never comes by surprise. One message offers it, the bell keeps the
    offer, and that is all.
31. **Honest about the device.** Where notifications can't work, the bell says why and what to do, step by step for this kind of phone. The
    most important ones come by mail then: at most one a day, with a link that ends it.
32. **For one's own eyes.** The push services can't read a message, and whoever wants to hides what it is about.

## The app

33. **Offered, not pushed.** On a phone one card says that Syllabix can be an app. It waits until nothing else is in front, and on the
    landing page until somebody reads on. It lies below everything a student opens, and once it is closed it never comes back. The
    guide still knows the way.
34. **An honest button.** It says “Download” only where a press installs the app. Where no website can do that, on an iPhone for
    example, it says “Show me how”, and there are the steps for this phone.
35. **Nothing old.** A page shows what is true now. Whoever comes back to it, from the phone or the next morning, finds what has changed
    since (`SPShell.keepFresh`). Without a connection the app says so. It never shows a copy as if it were today's plan.

36. **A change arrives everywhere.** Whoever renames, finishes or deletes a task finds it so on every page, in the exported file and in a
    connected calendar. What is done needs no study time any more, so that time is free again; Undo brings it back (`backend/revisions.py`).
    And a result that is stored for later knows all that it depends on.

## When something goes wrong

37. **Nothing gets lost.** What a student has done or typed stays until the server has it, and never takes the place of something that
    just couldn't be loaded.
38. **Say it, and how to go on.** A list that didn't load isn't an empty one, and doesn't load for ever: it says so, with “Try again”. A switch
    that couldn't be saved goes back, with a word why. Nobody has to read an error number.
39. **Nothing stays behind.** Computers are shared. After logging out, no Back button shows that student's pages, and none brings a password
    back into its field. So browsers may only keep pages that are the same for everybody (`add_security_headers` in `backend/app.py`).
40. **A person before a plan.** Whoever writes to Syllabix AI that they are in danger or can't go on isn't turned away and gets no plan, but a
    warm answer, with an adult they trust, 988 and findahelpline.com in it. That comes before its scope and every coaching style (`IN_DANGER`
    in `backend/ai.py`). And below the message field it always says that it can make mistakes.

## What is tested

| Rules | Where |
| --- | --- |
| 5, 6, 8, 9 | `tests/e2e/energy.e2e.js` measures the page in a browser, from 320 to 1920 pixels |
| 7, 15, 18 | `tests/e2e/analytics.e2e.js`: no empty column on Analytics, and its card about the week ahead says what is so |
| 15, 16 | `tests/e2e/calendar_drag.e2e.js` moves events with a mouse and with a finger |
| 6 | `tests/e2e/jsdom/dashboard_rebalance.test.js`, and `tests/e2e/journey.e2e.js` compares both bars |
| 8, 9, 10 | `tests/e2e/jsdom/dashboard_panel.test.js` |
| 11, 12 | `tests/unit/test_energy.py`, and `tests/property/test_energy_invariants.py` for hundreds of awkward weeks |
| 12, 13, 15 | `tests/integration/test_energy_api.py` |
| 16 | `tests/e2e/a11y.e2e.js`, `tests/e2e/public.e2e.js` for the pages before the login, and `tests/unit/test_static_contract.py` for the colors |
| 17 | `tests/unit/test_wording.py` reads every text a student can see |
| 18 | `tests/integration/test_try_plan.py` and `tests/e2e/public.e2e.js` for the landing page, `tests/integration/test_public_pages.py` compares the legal pages with the code, `tests/integration/calendar/test_removing.py` a question with what then happens |
| 19 | `tests/integration/test_pages_agree.py` asks several pages the same question |
| 20 | `tests/unit/test_static_contract.py`, `tests/integration/test_static_files.py` |
| 21, 22, 23 | `tests/integration/test_voice.py`, `tests/e2e/voice.e2e.js` (with a real recorder), and the suites of the bars |
| 24, 25 | `tests/unit/test_settings_list.py`, `tests/integration/test_settings_page.py` (the page and the list say the same) and `tests/integration/test_settings_effects.py` |
| 33, 34 | `tests/e2e/jsdom/install.test.js` in every kind of browser, `tests/e2e/install.e2e.js` for what is on the screen |
| 35 | `tests/e2e/install.e2e.js` cuts the connection, `tests/e2e/jsdom/notify.test.js` has the service worker, and the suite of every page comes back to it after a while |
| 36 | `tests/integration/test_planner_api.py`, `tests/integration/test_revisions.py` for the history, `tests/integration/calendar/test_ai_calendar_outbox.py` for connected calendars |
| 37, 38 | The suites in `tests/e2e/jsdom/`: for each page a server that is away, slow or says no |
| 39 | `tests/integration/test_security.py`, and `tests/e2e/journey.e2e.js` presses the Back button |
| 40 | `tests/unit/test_ai_payloads.py` for what it is told, `tests/integration/test_ai_chat.py` for the page. No test asks the real model |
| 16, 26, 27 | `tests/e2e/settings.e2e.js` in a browser, at every size of the interface, and `tests/e2e/jsdom/settings.test.js` for every single control |

How the levels plan a day is in `backend/energy.py`, and what is stored in `backend/energy_api.py`.
