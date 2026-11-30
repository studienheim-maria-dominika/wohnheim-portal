# To-do

Ideas and agreed changes that are not built yet. Collected here so several can be done in one update.

## Planned

(nothing at the moment)

## On hold

- **Fahrradverleih (bike rental).** Most likely one or a few house bikes (left behind, managed by Lissy;
  fees go to upkeep): page with photo, calendar per bike, request with automatic price, Lissy confirms.
  Idea for later: private bikes with an owner PIN (owner confirms requests). Before building: ask Lissy how many
  bikes and prices between the flat rates (e.g. 3 weeks), and Kerstin whether private renting is okay.

## Done (not live yet)

- Storage: backups once a day with the newest 3 kept (was every 6 hours, 10 kept), the database file is shrunk
  once a day so deleted photos free their space, and a "Speicherplatz" box on the admin page (warning from 70 %).

## Done (branch `reorganize`, not live yet)

- Code split into one file per area (`wohnheim/`), automatic checks in `tests/`.
- Activities bin: deleted activities and mini-activities can be restored by coordinators for 1 day;
  only coordinators (with PIN) and admins delete whole activities.
- Hausdienste: no section PIN; coordinators add and edit, only the admin removes entries and edits the intro.
- Safety fixes: floor PIN also protects the floor's cash box, login limit behind the proxy, no links to other
  websites through "next", PDFs whose name contains e.g. "–" open again.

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
