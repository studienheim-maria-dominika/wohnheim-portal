# Running the portal online (PythonAnywhere, free)

## Where everything is

| What | Where |
| --- | --- |
| **The live portal** | <https://mariadominika.eu.pythonanywhere.com> |
| **Link to share / QR poster** | <https://mariadominika.eu.pythonanywhere.com/app> |
| **Hosting account** | <https://eu.pythonanywhere.com>, username `mariadominika` (EU servers in Frankfurt, free plan) |
| **The code** | <https://github.com/studienheim-maria-dominika/wohnheim-portal> (public: no passwords, no residents' data) |
| **The live data** | the file `/home/mariadominika/claude-dorm-portal/demo.sqlite3` on PythonAnywhere (accounts, photos, bookings, notes) |

Everyone with the link can open the **login page**; everything else needs a password.
Search engines are told not to list the site. Clock times always use German time.

**Logging in to PythonAnywhere:** always use **eu**.pythonanywhere.com. The account does not exist on www.pythonanywhere.com.

---

## Regular tasks

### Every month: keep it running (important)

On the free plan the site stops unless someone confirms it once a month.
PythonAnywhere emails the account address before that happens.

> Log in at <https://eu.pythonanywhere.com> → **Web** tab → click the **"Run until 1 month from today"** button. That's all.

Tip: add a repeating monthly reminder in the dorm Gmail's Google Calendar, so it does not depend on one person remembering.
If the site has stopped anyway, the same button starts it again: nothing is lost.

### Installing changes

Changes to the code are made on GitHub (e.g. with Claude Code). Only put changes live whose automatic checks
pass (`python3 -m unittest`, see README.md). To put them live:

1. On PythonAnywhere open **Consoles** → **Bash** and save a copy of the data and the current version:

   ```bash
   cd ~/claude-dorm-portal && cp demo.sqlite3 ~/demo-before-update.sqlite3 && git rev-parse HEAD > ~/version-before-update.txt
   ```

2. Get the new version:

   ```bash
   git pull
   ```

3. **Web** tab → **Reload**. Open the site and click through what changed.

This only updates code files. The live data (`demo.sqlite3`) and the `backups` folder are never touched.

**Something wrong after an update? Go back to the version before (takes a minute, the data stays as it is):**

```bash
cd ~/claude-dorm-portal && git checkout $(cat ~/version-before-update.txt)
```

Then **Web** tab → **Reload**. Later, to follow the newest version again: `git checkout main && git pull`.
Only if the data itself got damaged: copy `~/demo-before-update.sqlite3` back over `demo.sqlite3` and **Reload**
(anything entered since the update is lost then).

### Backups

- The portal copies its database into `claude-dorm-portal/backups/` automatically (once a day, newest 3 kept, so about 3 days back).
  Before that it shrinks the database file once a day, so space from deleted photos is given back.
- Once a month, also download `demo.sqlite3` in **Files** and keep it somewhere outside PythonAnywhere.
- **Restore:** upload a backup copy, rename it to `demo.sqlite3` (replacing the old one), then **Reload**.
  **Never replace `demo.sqlite3` otherwise**: that file holds all the live data.

### Usage numbers

Signed in as `leitung`, open **Passwörter & Zugang**. The **Nutzung** box shows anonymous monthly counts
(sign-ins, laundry starts, shelf items, bookings, notes). Use them to show whether the portal is used,
e.g. before asking for paid hosting.

### Section PINs (coordinator tools)

Coordinator tools of Waschmaschinen, Tauschschrank and Aktivitäten each need a section PIN
(start: **1111**). Coordinators unlock with "Koordination freischalten" (the phone remembers it) and change the
PIN there with the old one. **New coordinators or a forgotten PIN:** sign in as `leitung` →
Passwörter & Zugang → **Bereichs-PINs** → enter a new PIN for the section (no old PIN needed).

### Anonymous messages

Residents send them via "Nachricht an die Verwaltung". Admins see them under Passwörter & Zugang →
**Nachrichten** (and as a card on the home page): Neu, To-do (deleted automatically after 3 months),
Gelesen (deleted after 1 day).

### Floor PINs (Etagen)

Floors start without a PIN. A floor coordinator sets one inside the floor under **Einstellungen der Etage**;
after that, residents and Coordinators need it to open the floor, and changing it needs the old PIN.
**Forgotten PIN:** sign in as `leitung` (admins open every floor without PIN), open the floor →
Einstellungen der Etage → enter a new PIN (or leave it empty to remove the PIN) → save.

### Passwords

Signed in as `leitung` → **Passwörter & Zugang**: change the residents' password (e.g. each semester),
the Dienstleiter password and your own. Changing a password signs out everyone who used it.

---

## Setting it up from scratch

Only needed if the portal has to be rebuilt (new account, other host). About 15 minutes, €0.

1. **Account:** <https://eu.pythonanywhere.com> → **Pricing & signup** → **Create a Beginner account** (free).
   Use a neutral username (it becomes the web address) and an email address the dorm keeps.
2. **Get the code:** **Consoles** → **Bash**:

   ```bash
   git clone https://github.com/studienheim-maria-dominika/wohnheim-portal.git claude-dorm-portal
   ```

3. **Web app:** **Web** tab → **Add a new web app** → **Next** → **Manual configuration** → newest **Python 3** → **Next**.
4. Click the link next to **WSGI configuration file**, delete everything in it and paste
   (replace `USERNAME` with the account's username):

   ```python
   import sys
   path = "/home/USERNAME/claude-dorm-portal"
   if path not in sys.path:
       sys.path.insert(0, path)
   from wsgi import application
   ```

   Click **Save**.
5. **Web** tab → **Force HTTPS** on → green **Reload** button.
6. **Passwords:** a fresh portal writes new passwords for `residents`, `dienstleiter` and `leitung` into the
   **server log** (Web tab → *Log files* → *server log*). Sign in at `/admin` as `leitung` and set your own
   under **Passwörter & Zugang**.
   To keep the old data instead, upload the saved `demo.sqlite3` into the `claude-dorm-portal` folder before step 5.
7. **Share:** open `/app` → **QR-Poster drucken**, and post the new `/app` link in the WhatsApp group.
   A new address means everyone has to re-add the app to their home screen.

## Limits of the free plan

- About 512 MB of storage. Photos are shrunk on upload, taken shelf items are deleted after 15 minutes, and the
  database file is shrunk once a day, so this lasts a long time. Signed in as `leitung`, **Passwörter & Zugang** →
  **Speicherplatz** shows how much the portal uses; from 70 % it opens by itself with a warning. Then delete photos
  that are no longer needed (old activity galleries, guest room or announcement photos) or old PDFs.
  **Files** shows the exact total of the whole account. On a bigger plan, set the environment variable
  `PORTAL_DISK_LIMIT_MB` (e.g. `1024`) so the percentage stays right.
- The address stays `….eu.pythonanywhere.com`. A custom address such as `wohnheim.donboscoschwestern.de`
  needs a paid plan (or other hosting) later.

---

## Handover checklist (when the person running it moves out)

- [ ] PythonAnywhere login (eu.pythonanywhere.com, `mariadominika` + password) is given to the next person or the dorm management.
- [ ] GitHub login (account `studienheim-maria-dominika`) is handed over too.
- [ ] Both accounts use an email address the dorm keeps (the dorm Gmail).
- [ ] Passwords for `leitung`, `dienstleiter` and `residents` are handed over (or changed after the handover).
- [ ] The next person knows the monthly "Run until 1 month from today" click (and the calendar reminder is on the dorm account).
- [ ] A recent copy of `demo.sqlite3` is saved outside PythonAnywhere.
