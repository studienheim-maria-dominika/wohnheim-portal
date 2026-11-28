# To-do

Ideas and agreed changes that are not built yet. Collected here so several can be done in one update.

## Planned

- **Upvotes (▲) stored per device, like poll votes.**
  Today the "who already upvoted" list for notes and announcements lives only in the server's memory
  (`session_votes` in `portal.py`) and is tied to the login session. After every reload/update, or after
  logging out and in, the same person can upvote again.
  Change: record upvotes in the database per anonymous voter cookie (same `voter` id and `poll_votes`-style
  table as polls), show "already upvoted" from there, and keep the existing `votes` counts.

- **Admin page: "Nutzung" (usage numbers) last and folded away.**
  On "Passwörter & Zugang" the usage box is currently the first section and always open, which gets in the way.
  Change: move it to the end of the page as a collapsible section (like the other drawers): only the title
  "Nutzung" shows, and the numbers expand when it is tapped. (In `portal.py`, the `/admin` page: remove the
  `usage_html` panel at the top and append it as a `drawer-box` after the account forms.)

- **"Dienstleiter" in English on the English version.**
  The English texts still say "Dienstleiter" (header badge, login page "Dienstleiter Access", the switch links
  on the login page, "Change Dienstleiter Password", "Change and log out Dienstleiter", "Back to Dienstleiter").
  Change: use **"Coordinator"** in all of these (decided), e.g. "Coordinator Access", "Change Coordinator
  Password", "Back to Coordinator". Only the displayed text changes: the login
  account name stays `dienstleiter`, and the German version keeps "Dienstleiter".

## Demo (not for the live site until approved)

**Status: built** on branch `floors-demo` (demo zip with test data sent). Waiting for Kerstin. If approved: merge `floors-demo` into `main` (without `DEMO.md`/`tools/`), then `git pull` + Reload on PythonAnywhere.

- **"Etagen" (floors) with Küchendienst calendar and budget tracker**: build on a separate branch
  `floors-demo`, never on `main`. Deliver as a **zip**: the complete current portal + this feature + made-up
  test data, run locally with `py portal.py` (opens in the browser; `--lan` to show it on a phone).
  If Kerstin approves: merge into `main`, then `git pull` + Reload on PythonAnywhere. If not: delete the branch.

  **Structure**
  - New section "Etagen" (tab/More menu): floors 2, 3, 4, 5.
  - Each floor: Küchendienst calendar + budget tracker (same as the one in activities, one per floor)
    + a Küchendienst info text (plain text with `- ` bullets, **not** a tickable checklist).
  - Optional 4-digit PIN per floor (off by default), remembered on the phone after the first entry.
  - Floor text and PIN are set/changed by the **Coordinator** login (`dienstleiter`) and the admin.
  - **Changed after the demo (do this for the live version):**
    - **PIN applies to everyone, Coordinators included.** No login opens a floor without its PIN, so
      coordinators of other areas cannot look into a floor's business. (Today Coordinator/Admin skip the PIN.)
    - **Changing the PIN needs the old PIN** (form: old PIN + new PIN), done from inside the floor.
    - Start state: no PIN or a default PIN `1111` (see open questions); after the floor coordinator sets
      their own PIN, everyone needs it.
    - **Open questions (ask before building):**
      1. Start with **no PIN** or with **1111**? (With 1111 everyone knows the start PIN too, so either way the
         floor coordinator should change it right away.)
      2. **Forgotten PIN:** may the admin (`leitung`) reset a floor's PIN back to the start state, without
         seeing the floor's contents? Otherwise a forgotten PIN locks the floor for good.
      3. Once the PIN is required for everyone: who may edit the Küchendienst text and change the PIN,
         anyone who opened the floor with the PIN, or only Coordinators who also know it?

  **Calendar**
  - Starts as a plain empty month calendar. Browsing up to 12 months ahead (and back to the first plan).
    Nothing is stored per week: each month is calculated from the plan when opened.
  - **Plan bearbeiten:** number of rooms → that many lines → names in order (free text, usually room numbers
    like 503, 506a) → start date (Mondays only, pre-filled with next Monday) → save.
    - Same number of rooms as now: lines pre-filled with the current order. Different number: lines empty,
      filled from scratch; each line suggests existing names while typing (same spelling).
    - Weeks before the start date keep the old plan. From the start date the order is a circle that
      **continues from whoever had the week before** (if that room is gone: the next one from the old order
      that still exists). For the very first plan, the first line starts.
    - Field "In der Startwoche dran" pre-filled with that room, changeable if ever needed.
    - Preview before saving: "Ab Mo 7.12.: 504 → 505 → 507 → …".
  - **Einmal tauschen:** swap specific days or whole weeks once between two rooms (or one room covers days for
    another). Those days take the other room's colour; the first day of each run shows the room name.
  - One-off swaps after a new plan's start date are re-checked by **name** (case/space-insensitive): still
    fitting → kept; not fitting → removed. The preview lists both before saving.
  - Colours follow the room name everywhere (also in a new plan). The first day of each duty run shows the name.
  - "Heute" marked. No "next weeks" list and no week numbers (KW) anywhere: the calendar alone, kept uncluttered.
  - Change list with **Rückgängig** (undo); deleting/replacing the whole plan only after a clear confirmation.

  **Mein Zimmer + home page**
  - Each phone remembers floor + room (chosen once on the floor page, changeable).
  - Floor page: "Diese Woche: 504 · Du bist dran: 12.–18. Jan", own days highlighted ("Mein Zimmer" filter).
  - Home page card (only on phones with a chosen floor): "Küchendienst Etage 5: diese Woche 504";
    highlighted "Du bist diese Woche dran!" / "Du bist dran ab Montag" in the week before.

## Decided against

- **Downvotes on notes.** Small community where people know each other; a downvote reads as rejection.
  Upvotes plus polls cover the need (picking between options).
