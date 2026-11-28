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
