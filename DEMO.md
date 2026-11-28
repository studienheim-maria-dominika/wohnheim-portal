# Demo: Etagen (floors) with Küchendienst rota

This folder is a **demo**: the complete portal **plus the new "Etagen" section**, filled with made-up test data.
It runs only on this computer. **The live site is not changed in any way.**

## Start it

1. Unzip into a **new folder** (do not unzip over your existing portal folder).
2. In VS Code: **File → Open Folder…** and choose **this** demo folder (F5 always starts the folder that is open).
   Press **F5** → "DEMO portal (this PC only)", **or** open a terminal in this folder and run:

   ```
   py portal.py --port 8766
   ```

   (macOS/Linux: `python3 portal.py --port 8766`)
3. The browser (e.g. Edge) opens **http://127.0.0.1:8766**. Stop with **Ctrl+C** in the terminal.
   The demo uses its own address (port **8766**), so it never mixes with your normal copy (8765).
   Check: the header shows a yellow **DEMO** label (also on the login page). No label = you are looking at your normal copy.
   If Edge fills in a saved password, delete it and type the demo password.

**Show it on a phone** (same Wi-Fi): start with `py portal.py --port 8766 --lan` and type the address the terminal prints into the phone.

## Demo logins

| Who | Where | Password |
| --- | --- | --- |
| Residents | start page | `demo-bewohner` |
| Coordinator (Dienstleiter) | `/dienstleiter` | `demo-coordinator` |
| Administration | `/admin`, account `leitung` | `demo-leitung` |

## What to try

- **Etagen** (phone: "Mehr" menu; computer: top menu). Four floors:
  - **Etage 5:** rota running for weeks, with one swap and one "takes over" in the coming weeks.
  - **Etage 4:** rota running, with rooms 404a and 404b.
  - **Etage 3:** protected with the PIN **1234** (the phone remembers it after entering it once).
  - **Etage 2:** empty, to try creating a rota from scratch.
- **Mein Zimmer:** choose your room on a floor. Your days are outlined, the floor shows "Du bist dran …",
  and the **start page** shows a Küchendienst card ("Du bist diese Woche dran!" when it is your week).
- **Plan bearbeiten:** enter the number of rooms, the rooms in order and the start week, then check the
  preview. The rota continues from whoever had the week before. Example: on Etage 5, remove 506
  ("someone moved out") and see how the next weeks continue without restarting at 501.
- **Einmal tauschen:** tap days of two rooms → "Diese Tage tauschen", or tap days of one room and choose
  who takes them over.
- **Änderungen:** every change is listed; "Letzte Änderung rückgängig" undoes the latest one.
- **Etagenkasse:** the same budget tracker as in activities, one per floor (Etage 5 has sample entries).
- **As Coordinator:** edit "Was zum Küchendienst gehört" and set a floor PIN under "Einstellungen der Etage".

---

## Kurz auf Deutsch (für die Vorstellung)

Dieser Ordner ist eine **Vorschau**: das komplette Portal plus der neue Bereich **„Etagen“** mit
Küchendienst-Plan, Tausch-Funktion und Etagenkasse, gefüllt mit Beispieldaten. Er läuft nur auf diesem
Computer; die echte Seite bleibt unverändert. Starten mit `py portal.py --port 8766` (öffnet den Browser auf http://127.0.0.1:8766),
Anmeldung als Bewohner mit `demo-bewohner`. Etage 3 hat den PIN **1234**.
Wenn der Bereich gefällt, wird er in die echte Seite übernommen.
