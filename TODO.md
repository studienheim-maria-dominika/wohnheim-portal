# To-do

Ideas and agreed changes that are not built yet. Collected here so several can be done in one update.

## Planned

- **Hausdienste: no section PIN; the contact people edit their own entries.**
  House duties are just contact people (e.g. "Pflanzendienst – Mia, Zimmer 312"); there is no coordinator for
  them except the main admin, and it is easier if the people listed keep their info up to date themselves.
  - Remove the Hausdienste section PIN (and its row under "Bereichs-PINs"); Hausdienste no longer needs
    "Koordination freischalten".
  - **Everyone logged in** (residents too, good faith) can add a duty, **edit** an entry (duty name + contact;
    an edit button does not exist yet today, only add/remove) and remove one, with a confirmation before removing.
  - The intro text of the page stays editable by the admin.
  - Open question: should removing an entry also be open to everyone, or only editing/adding (removing by the admin)?

## On hold

- **Fahrradverleih (bike rental).** Most likely one or a few house bikes (left behind, managed by Lissy;
  fees go to upkeep): page with photo, calendar per bike, request with automatic price, Lissy confirms.
  Idea for later: private bikes with an owner PIN (owner confirms requests). Before building: ask Lissy how many
  bikes and prices between the flat rates (e.g. 3 weeks), and Kerstin whether private renting is okay.

## Done (launched 28.11.2026, second batch)

- Floor change list: last 5 changes, fresh start with each new or deleted plan (that action stays undoable).
- "Tausch anbieten": offered days get a yellow dot; removed when swapped/taken over, past, or reassigned.
- Section PINs for coordinator tools (Waschmaschinen, Tauschschrank, Aktivitäten, Hausdienste): start 1111,
  coordinators change with the old PIN, remembered on the phone; admins open everything and reset PINs.
- Laundry: the phone remembers your own machine/reservation; a question before ending or using someone else's.
- Anonymous messages to the administration: inbox Neu / To-do (3 months) / Gelesen (1 day), admin home card,
  5 messages per phone per day, date only (no time) shown.
- Mini-activities: optional date + time, filters (Nach Aktivität / Nächster Termin / Zuletzt hinzugefügt),
  "Nächste Aktivität" home card, removed 3 days after the date into a bin (restorable 1 day by coordinators).
- Up to 10 PDF documents in "Infos & Regeln" (the old Hausordnung PDF became the first).
- Zeitslots in announcements: grid per day, own slot highlighted, move/free, Ablauf for the admin with
  "erledigt", print (Zeit | Zimmer | Notizen) and Excel download; "Zimmer ohne Termin" when ≤ 5 remain.
- Eintragliste in notes and announcements: Name | answer, own line editable, print with a Notizen column.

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
