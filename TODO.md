# To-do

Ideas and agreed changes that are not built yet. Collected here so several can be done in one update.

## Planned

- **Floor change list ("Änderungen"): only the last 5, and a fresh start with each new plan.**
  Today: the last 30 changes per floor are kept (no time limit), the page shows 15, and deleting the plan only
  adds a "Plan gelöscht" entry.
  Change:
  - Show (and keep) only the **last 5 changes** per floor.
  - When a plan is saved via **"Plan bearbeiten"** or the whole plan is **deleted**, the list is **reset**:
    older entries disappear, and only this new action stays as the first entry, so it can still be undone
    with "Letzte Änderung rückgängig" (otherwise a mistaken delete could not be reversed).
  - No time-based deletion.

- **Floor calendar: "Tausch anbieten" (offer to swap).**
  Good faith: whoever offers selects their own days.
  - On the "Einmal tauschen" page: select days as usual → third button **"Tausch anbieten"** saves the offer.
  - Offered days get a **small yellow dot** in the calendar cell (same yellow as the machines' "reserviert"
    tag), on the floor calendar and the swap page; legend entry "Tausch angeboten". Others see the room from
    the day's colour/label and contact them in person.
  - Remove: select the days → **"Angebot zurücknehmen"**; removed automatically when those days are swapped or
    taken over, when they are in the past, or when a new plan gives the days to another room.
  - No comment field (kept minimal). Offers are not listed in "Änderungen" (only real changes are).

- **Section PINs for coordinator tools.**
  All coordinators share one Coordinator password; a PIN per section keeps e.g. a laundry coordinator from
  editing the activity gallery. Some honesty is still assumed.
  - **Residents: no change.** Everything residents can do stays open without any PIN.
  - Coordinator tools of a section appear only after "Koordination freischalten" (🔒) with that section's PIN.
    **Very important: the phone remembers it** (like the floor PINs: about a year, until the PIN is changed or
    the browser data is cleared), so a coordinator enters each PIN only once per phone. The phone stores only
    a derived access code, never the PIN itself. The PIN of one section opens nothing elsewhere.
  - Sections and what the PIN unlocks: Waschmaschinen (machines, reservation time, info text),
    Tauschschrank (remove items, tags, time limit, info text), Aktivitäten (categories, gallery, info texts),
    Hausdienste (duties, info text). Etagen keep their own floor PINs. Gästezimmer and Infos & Regeln are
    admin-only anyway. (Fahrradverleih too, if it is built.)
  - **Start PIN 1111 for every section.** Coordinators choose their own PIN: change it with the old PIN
    (Kerstin tells them to change it right away).
  - **Admin** opens all coordinator tools without PIN and can set/reset any section PIN without the old one.
  - Changing a PIN locks out phones that only knew the old one.

- **Laundry: the phone remembers your own machine and reservation (no PIN, no typing).**
  The machines work without the app, so nothing may make using the app harder than ignoring it.
  - Starting or reserving stays **one tap**. The phone quietly remembers "this is mine" (anonymous device code,
    like poll votes).
  - **Own booking:** "Früher beendet" / cancel reservation / start during your own reservation window work with
    one tap, as now.
  - **Someone else's booking:** the same buttons still work (reality must win: forgotten "beendet", dead phone,
    friend's phone), but ask first, e.g. "Das ist nicht deine Buchung. Trotzdem beenden?" or
    "Reserviert bis 18:20 – trotzdem starten?".
  - Limit: tied to phone + browser (ending on a laptop what was started on the phone asks once).

- **Anonymous message to the administration ("Nachricht an die Verwaltung").**
  Residents often do not speak up when they fear being judged.
  - **Sending (residents):** a page with text, photos (up to 4, like notes) or both, and "Senden".
    No name, no room number, no account or device information is stored with the message.
    Photos are re-saved on the phone before upload, which removes hidden photo data (GPS location, phone
    model); keep it that way and mention it on the page.
    Wording on the page stays honest, e.g. "Die Verwaltung sieht weder Namen noch Zimmernummer" (the web
    host's technical access log exists, so no promise of "absolutely untraceable").
  - **Admin inbox, three folders:**
    - **Neu:** incoming messages, newest first.
    - **To-do:** for things to handle; mark "Erledigt" or delete; items disappear automatically after **3 months**.
    - **Gelesen:** safety net only. Newest first, deleted automatically after **1 day** (in case "Gelesen" was
      tapped instead of "To-do"); from there a message can still be moved to To-do.
  - **Admin home page card:** "2 neue Nachrichten" (like the guest room requests).
  - **Spam/abuse protection:** limit on how many messages one phone can send per day; admin can delete
    anything immediately.
  - **No replies, no tickets or codes** (decided): changes should appear naturally, not as visible
    "message received" answers, so nobody feels watched.
  - **Who sees the inbox (decided):** all admin accounts (in practice Kerstin; the other admin accounts are
    for emergencies).
  - **Entry point for residents (decided):** "Mehr" menu + a tile under "Alle Bereiche" on the home page.

- **Dates for mini-activities, an "all mini-activities" filter, and the next activity on the home page.**
  - **Date (optional)** when creating a mini-activity; changeable later on its page ("Datum ändern" /
    "Datum entfernen"). Shown on cards and pages, e.g. "📅 Mo 1.12.".
  - **Filter on the Aktivitäten page:** [Nach Aktivität] (today's view) · [Nächster Termin] · [Zuletzt hinzugefügt].
    The last two list **all** mini-activities across categories, each card showing its category; tapping opens it.
    The same filter inside a category, then limited to that category. The phone remembers the chosen filter.
  - **"Nächster Termin" order:** today and later by date → without date → past ones last, marked "vorbei".
  - **Home page card:** "Nächste Aktivität: Movie Night · Mo 1.12." (links to it; "heute!" / "morgen");
    only upcoming dates; no card if none. Floor budgets (hidden mini-activities of the floors) never appear.
  - **Automatic clean-up (decided):** 3 days after its date a mini-activity is deleted automatically (the 3 days
    leave time to log receipts and settle the budget). It goes to a **"Papierkorb"** that only coordinators see
    (with the Aktivitäten section PIN), where it can be **restored for 1 day**; then it is gone for good, with
    notes, photos and budget entries. Mini-activities without a date are never deleted automatically.
  - **Time (decided):** optional time next to the date, e.g. "Mo 1.12. · 20:00" (date can be set without time).
  - **Who changes date/time (decided):** everyone, like notes (good faith).

- **Up to 10 documents (PDF) in "Infos & Regeln".**
  Today there is exactly one (the Hausordnung PDF; a new upload replaces it).
  - Up to **10 PDFs**, each with its own **title** (e.g. Hausordnung, Brandschutzordnung, Mülltrennung,
    WLAN-Anleitung). The existing Hausordnung PDF becomes the first document automatically.
  - Residents see a list of buttons "<Titel> (PDF) öffnen"; it opens in a new tab as now. Downloading stays
    indirect via the browser's/phone's own save or share button (decided: no separate download button).
  - **Admin only:** upload (PDF, up to about 8 MB each), rename, replace the file, delete, move up/down.
  - Storage: 10 × 8 MB at most = 80 MB of the free plan's 512 MB; fine, but keep the per-file limit.

- **"Zeitslots" in announcements (e.g. Kerstin's room checks).**
  Replaces doc/table links in WhatsApp that do not fit phone screens.
  - **Kerstin creates them in the announcement:** choose "Zeitslots" → day(s), time span (e.g. 9:00–19:00) and
    slot length (5 / 10 / 15 min); the portal generates the slots.
  - **Residents see a grid per day** (one tab per day): one row per hour ("9 Uhr", "10 Uhr", …), one column per
    slot. Column headers show only the start minute: **00 05 10 15 … 55**. Free = white, taken = grey,
    past slots disappear. Fits a phone in portrait without sideways scrolling.
  - **Taking a slot:** tap a free box → window "Mi 3.12. · 09:15–09:20", field **Zimmer** (room number only, no
    name; pre-filled if the phone knows "Mein Zimmer") → "Termin nehmen".
  - **Own slot highlighted** like "Mein Zimmer" in the Küchendienst calendar (coloured box, ✓, thick border), plus a
    bar at the top: "✓ Dein Termin: Mi 3.12. · 09:15 (503) [Freigeben]". The phone remembers your slot.
  - **Changing:** tap another free box → "Termin von 09:15 auf 10:40 verschieben?" → one tap (old slot is freed).
    **Cancelling:** "Freigeben" → confirm. **One slot per room** (a second slot always means moving).
  - **Phone forgot** (cleared data / other phone): tap your slot → enter the room number → "Freigeben"
    (light check, good faith). Others tapping a taken slot only see "09:15 · 503".
  - **Kerstin (admin):** can free or move any slot. Her views:
    1. **"Ablauf"**: only taken slots in time order per day ("09:00 503 · 09:05 512 …"), for the round; she can
       tap lines to mark them "erledigt" (only visible to her).
    2. **Print (A4 portrait):** table Zeit | Zimmer | Notizen (empty column for handwriting), one page per day.
    3. **"Als Excel herunterladen":** file with Tag, Uhrzeit, Zimmer, sorted by time (opens directly in Excel).
  - The slots disappear with the announcement.
  - **"Zimmer ohne Termin" (decided):** shown to Kerstin (admin only) **only when 5 or fewer rooms are still
    without a slot**, so it is a short reminder list near the end, not a huge list from the first day.
    Room list taken from the floors' current Küchendienst plans (rooms not in any plan cannot be listed).

- **"Eintragliste" (sign-up list) in notes and announcements.**
  A fourth type next to text, photo and poll; easier than a real table on phones.
  - The post asks one question (e.g. "Allergien / Unverträglichkeiten?", "Wer bringt was mit?", "Teilnehmende");
    below it a two-column list **Name | Antwort**.
  - **"+ Eintragen"** adds a line (name + answer). The phone remembers your own line: change or remove it with
    one tap; others may still correct lines (good faith).
  - **In announcements** residents can add their own line without being able to edit the announcement itself.
  - **Printable:** A4 portrait table **Name | Antwort | Notizen** (empty column for handwriting), via the
    browser's print button / "Als PDF speichern".

## On hold

- **Fahrradverleih (bike rental).** Most likely one or a few house bikes (left behind, managed by Lissy;
  fees go to upkeep): page with photo, calendar per bike, request with automatic price, Lissy confirms.
  Idea for later: private bikes with an owner PIN (owner confirms requests). Before building: ask Lissy how many
  bikes and prices between the flat rates (e.g. 3 weeks), and Kerstin whether private renting is okay.

## Done (launched 28.11.2026)

- Upvotes (▲) stored per device in the database (like poll votes), so they survive updates and restarts.
- Admin page: "Nutzung" (usage numbers) at the end of "Passwörter & Zugang", folded away.
- English version says "Coordinator" instead of "Dienstleiter" (login account name stays `dienstleiter`).
- **Etagen** (floors 2–5): Küchendienst calendar (rota with "continue from last week", one-off swaps and
  "takes over", re-check of swaps on plan changes, colours per room, undo), Mein Zimmer + home card,
  Küchendienst text, floor budget. No "next weeks" list, no week numbers.
  PIN rules: floors start without PIN; residents and Coordinators need the PIN to open a floor; Coordinators
  change it only with the old PIN; admins open every floor and set/reset PINs without the old one.

## Decided against

- **Downvotes on notes.** Small community where people know each other; a downvote reads as rejection.
  Upvotes plus polls cover the need (picking between options).
