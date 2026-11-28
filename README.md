# Dormitory portal

A small house portal: laundry machines, exchange shelf, guest rooms, house duties, news and rules, activities with shared budget.
Python 3.9 or newer. No packages, no internet connection, no account needed.

## Start

Open this folder in VS Code and press **F5** (choose "Portal (this PC only)"), or in a terminal in this folder:

| System | Command |
| --- | --- |
| Windows | `py portal.py` |
| macOS / Linux | `python3 portal.py` |

The browser opens <http://127.0.0.1:8765>. Stop the server with **Ctrl+C**.

Your existing `demo.sqlite3` is included. Your accounts and passwords keep working; new database columns are added automatically on the first start.
Only on a fresh database does the terminal print newly generated passwords for `residents`, `dienstleiter` and `leitung`. Save them.

| Account | What it can do |
| --- | --- |
| `residents` | Shared resident login (no personal name needed). |
| `dienstleiter` | Coordinators: manage Exchange Shelf, Washing Machines and Activities (each with its section PIN) and keep House Duties up to date. |
| `leitung` | Head administrator: everything, including Guest Room, Rules & News and passwords. |

Use separate browsers (or a private window) to try all three at once.

## Put it online

Live at **https://mariadominika.eu.pythonanywhere.com** (share **/app**). See **SETUP-PYTHONANYWHERE.md** for where everything is, installing changes, backups, the monthly click and the handover checklist.

## Test on your phone (before the site is public)

1. Put the phone on the **same Wi-Fi** as this PC (not mobile data, not a separate guest network).
2. Start the portal with `py portal.py --lan` (macOS/Linux: `python3 portal.py --lan`), or press F5 and choose **"Portal (test on my phone, same Wi-Fi)"**.
3. The terminal prints a line like `On your phone: http://192.168.1.23:8765`. Type that address into the phone's browser.
4. Windows asks about the firewall the first time: allow Python on **private networks**.
5. Optional: in the phone browser use *Add to Home Screen* so the portal opens like an app.

If the phone cannot connect: check the PC's network is set to "Private", turn off any VPN, and check that the router does not isolate Wi-Fi devices ("AP/client isolation").
`--lan` is for testing at home: the connection is not encrypted (http), so do not use it on a shared network.

## Options

`py portal.py --help` shows them all.

| Option | Meaning |
| --- | --- |
| `--lan` | Also accept visitors from your local network (phone test). |
| `--port 9000` | Use another port. |
| `--no-browser` | Do not open a browser window. |
| `--allow-host portal.example.org` | The site name visitors use once it is public (repeatable). |
| `--secure-cookies` | Mark cookies Secure. Use when the site is served over https. |
| `--trust-proxy` | Read the visitor address from `X-Forwarded-For` (only behind your own reverse proxy). |

## Where things are

```
portal.py            starts the portal (the code itself is in wohnheim/)
wsgi.py              connects the portal to a web host (PythonAnywhere)
demo.sqlite3         all data (accounts, photos, bookings, notes)
backups/             automatic copies of the database (made at start, newest 10 kept)
tests/               automatic checks (see "Checking changes" below)

wohnheim/sections/   one file per area: its pages and its forms
  home.py              Übersicht (home page, "Right now" cards)
  laundry.py           Waschmaschinen
  shelf.py             Tauschschrank
  guestroom.py         Gästezimmer
  news.py              Infos & Regeln: announcements, PDFs, polls, sign-up lists, time slots
  activities.py        Aktivitäten, mini-activities, their notes and cash book, the bin
  floors.py            Etagen: Küchendienst rota and swaps, Mein Zimmer, floor PIN
  duties.py            Hausdienste
  messages.py          Nachricht an die Verwaltung (anonymous messages)
  admin.py             Passwörter & Zugang, section PINs, usage numbers, editable texts
wohnheim/server.py   receives each request and passes it to the right section (list of all addresses)
wohnheim/texts.py    all German and English texts
wohnheim/layout.py   page frame, navigation, buttons and forms
wohnheim/posts.py    shared parts of announcements and notes (photos, polls, sign-up lists, time slots)
wohnheim/budget.py   the cash book used by mini-activities and floors
wohnheim/database.py tables, automatic upgrades, settings, backups
wohnheim/security.py logins, passwords, login limit, section and floor PINs
wohnheim/config.py   folders and server options
wohnheim/startup.py  done once at start (missing accounts, floors, tidying)

static/style.css     all colors and layout - edit the variables at the top
static/photo.js      forms, calendar, laundry and photo upload
static/app.js        small shared behaviour (kept form input, More menu, live home cards)
static/install.js    "Install the app" page (QR code, install button)
static/qrcode.js     QR code generator (MIT licence, Kazuhiko Arase)
static/sw.js         makes the portal installable, shows an offline page
static/fonts/        Outfit font (SIL Open Font License, see OFL-Outfit.txt)
static/icons/        app icons for "Add to Home Screen"
```

Changes to `style.css` and the scripts show up with a normal browser refresh. Changes to the Python files need a restart.

## Checking changes

Before putting a change online, run the automatic checks in this folder:

| System | Command |
| --- | --- |
| Windows | `py -m unittest` |
| macOS / Linux | `python3 -m unittest` |

They start a separate copy of the portal with an empty database (your `demo.sqlite3` is not touched), log in as
residents, Coordinator and admin, open every page and try the important buttons and permissions. After a few seconds
the last line says **OK**, or which check failed. Do not put a change online while a check fails.
When you add or change a feature, ask for a check for it to be added to `tests/test_portal.py` too.

To start with an empty portal, stop the server and move `demo.sqlite3` somewhere else; a fresh database and new passwords are created on the next start.
To go back to an earlier state, stop the server and copy a file from `backups/` over `demo.sqlite3`.

## What is new in this version

- The code is split into one file per area (see "Where things are"), with automatic checks in `tests/`.
- Deleted activities and mini-activities go to the bin and can be restored by coordinators for 1 day.
  Only coordinators and admins can delete whole activities; everyone can still delete mini-activities.
- Hausdienste: no section PIN. Coordinators add and edit entries, only admins remove them.
- Safety: a floor's cash box needs the floor PIN, the login limit cannot be dodged with faked addresses,
  links cannot lead to other websites, and PDFs with characters like "–" in their name open again.

- New look: calm neutral background, white cards with soft borders, section colours used as accents, sticky header and a lighter tab bar on phones (light and dark mode).
- Home page: compact "Right now" cards in solid section colours (white text, light on hover). The shelf card shows the two most recently added items. Residents no longer see a guest room card; administrators see "x requests".
- Notes and announcements: the title is italic and text-sized; edit, pin, vote and delete sit behind a small "…" menu in the top-right corner.
- Exchange shelf: "Put back" works for 15 minutes after an item is marked as taken.
- Anonymous messages to the administration (inbox with Neu / To-do / Gelesen).
- Zeitslots for room checks (grid, Ablauf, print, Excel) and Eintragliste (sign-up list) in posts.
- Up to 10 PDF documents in "Infos & Regeln". Mini-activities with date/time, filters and a "next activity" card.
- Coordinator tools protected per section with a PIN (start 1111); laundry remembers your own machine.
- Etagen (floors 2–5): Küchendienst calendar with rota, one-off swaps and undo, "Mein Zimmer" with a home-page card, Küchendienst text, floor budget, optional floor PIN.
- Notes and announcements: up to 4 photos (shrunk on the phone, tap to enlarge), an optional poll (one answer per line, everyone can tick several), clickable web addresses.
- Ready for the internet: runs on PythonAnywhere (wsgi.py), hidden from search engines, "Install the app" page with printable QR poster, offline screen, anonymous usage numbers for the administration.

- Phone: bottom tab bar (Home, Laundry, Shelf, Activities, More), larger tap targets, one-row header, dark mode that follows the phone setting.
- Desktop: one-row navigation that marks the current section in its colour.
- Home page: live "Right now" cards (machines free, newest news, shelf, guest room requests for administrators), refreshed every minute.
- Laundry: one tap starts a machine for 1 h, 1 h 30, ...; custom start time and length stay available.
- Exchange shelf: small thumbnails load first, "Recently taken" with **Put back** instead of deleting immediately.
- Forms: errors say what to check and "Back to the form" keeps what you typed.
- Speed: stylesheet and scripts are cached files, photos are cached, pages are compressed, several visitors are served at the same time.
- Security: too many wrong passwords pause logins for 10 minutes, logins survive a restart (residents stay signed in for 30 days, Dienstleiter 3 days, administrators 8 hours), unexpected host names are refused.
- German is the default when the phone or browser is set to German.
