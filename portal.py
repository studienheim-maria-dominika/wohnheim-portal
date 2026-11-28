"""Local Dormitory demo. Run with python3 portal.py (Python 3.9+)."""
import argparse
import base64
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
import traceback
import webbrowser
from datetime import date, datetime, timedelta
from html import escape
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

# The house is in Germany: show and read clock times in German time (summer/winter time included),
# even when the web host's computer runs on UTC. Change with the PORTAL_TZ environment variable.
os.environ["TZ"] = os.environ.get("PORTAL_TZ", "Europe/Berlin")
if hasattr(time, "tzset"):   # Linux/macOS (the web host). On Windows the PC's own clock setting is used.
    time.tzset()

ROOT = Path(__file__).resolve().parent
DEMO_MODE = (ROOT / "DEMO.md").exists()   # demo copies carry DEMO.md: they show a yellow DEMO label
STATIC = ROOT / "static"
BACKUPS = ROOT / "backups"
BEDDING_FEE = 10
TAKEN_GRACE_SECS = 15 * 60   # a shelf item marked "taken" can be put back for this long

# ---- Server settings. Change them with command-line options (python3 portal.py --help),
# ---- or with the PORTAL_* environment variables, not by editing this file.
PORT = int(os.environ.get("PORTAL_PORT", "8765"))
BIND = "127.0.0.1"          # "0.0.0.0" with --lan
LAN_MODE = False            # --lan: also accept requests addressed to this PC's local network address
EXTRA_HOSTS = {h.strip().lower() for h in os.environ.get("PORTAL_ALLOWED_HOSTS", "").split(",") if h.strip()}
SECURE_COOKIES = os.environ.get("PORTAL_SECURE_COOKIES") == "1"   # set when the site is served over https
TRUST_PROXY = os.environ.get("PORTAL_TRUST_PROXY") == "1"         # read the visitor address from X-Forwarded-For
ORIGIN = "http://127.0.0.1:%d" % PORT


def _split_host(value):
    value = (value or "").strip().lower()
    if value.startswith("["):
        name, _, rest = value[1:].partition("]")
        return name, rest[1:] if rest.startswith(":") else ""
    name, _, port = value.partition(":")
    return name, port


def host_allowed(value):
    """Accept only host names we expect. This blocks DNS-rebinding style attacks on the local server."""
    name, port = _split_host(value)
    if not name or port not in ("", str(PORT)):
        return False
    if name in ("localhost", "127.0.0.1", "::1") or name in EXTRA_HOSTS or value.strip().lower() in EXTRA_HOSTS:
        return True
    if not LAN_MODE:
        return False
    try:
        ip = ipaddress.ip_address(name)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return name.endswith(".local") or "." not in name


def local_path(dest, fallback="/"):
    """Only follow 'next' addresses on this site: '/x', never '//x' or '/\\x' (browsers read both as another website)."""
    dest = dest or ""
    if not dest.startswith("/") or dest.startswith("//") or "\\" in dest or any(ord(c) < 32 for c in dest):
        return fallback
    return dest


def origin_allowed(origin, host):
    parts = urlparse(origin or "")
    return parts.scheme in ("http", "https") and parts.netloc.lower() == (host or "").strip().lower()


# ---- Login throttling: too many wrong passwords from one address pauses logins from it.
LOGIN_WINDOW = 600
LOGIN_MAX_FAILS = 6
_login_fails = {}


def login_wait(ip):
    now = time.time()
    hits = [x for x in _login_fails.get(ip, []) if now - x < LOGIN_WINDOW]
    if hits:
        _login_fails[ip] = hits
    else:
        _login_fails.pop(ip, None)
    if len(hits) >= LOGIN_MAX_FAILS:
        return int(LOGIN_WINDOW - (now - hits[0])) + 1
    return 0


def login_failed(ip):
    if len(_login_fails) > 2000:
        _login_fails.clear()
    _login_fails.setdefault(ip, []).append(time.time())


def login_succeeded(ip):
    _login_fails.pop(ip, None)


def session_ttl(name):
    """Residents stay logged in on their phone for 30 days, Dienstleiter for 3, administrators for 8 hours."""
    if name == "residents":
        return 30 * 86400
    if name == "dienstleiter":
        return 3 * 86400
    return 8 * 3600


DB_LOCK = threading.RLock()
STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".txt": "text/plain; charset=utf-8",
}
STATIC_ALIASES = {
    "/manifest.webmanifest": "manifest.webmanifest",
    "/apple-touch-icon.png": "icons/apple-touch-icon.png",
    "/favicon.ico": "icons/favicon.png",
    "/robots.txt": "robots.txt",
    "/sw.js": "sw.js",
}
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

DEFAULT_TAGS = [
    ("kitchenware", "Kitchenware", "Küchensachen"),
    ("clothes", "Clothes", "Kleidung"),
    ("jewelry", "Jewelry & Accessories", "Schmuck & Accessoires"),
    ("bags", "Bags", "Taschen"),
    ("decor", "Room Decoration", "Zimmerdeko"),
    ("books", "Books", "Bücher"),
    ("crafts", "Arts & Crafts", "Basteln & Kunst"),
    ("knickknacks", "Knick-knacks", "Kleinkram"),
    ("stationery", "Stationery", "Schreibwaren"),
    ("other", "Other", "Sonstiges"),
]

DEFAULT_SETTINGS = {
    "mini_notes_hint": (
        "Everyone can post notes, vote (▲) on times or ideas, pin key info, and edit any note (e.g. add your name to Participants).",
        "Alle können Notizen schreiben, abstimmen (▲), wichtige Infos anpinnen und jede Notiz bearbeiten (z. B. eigenen Namen bei Teilnehmende ergänzen).",
    ),
    "calendar_hint": (
        "Click a free night to start, then click your check-out date (checkout is before 10:00 AM, so a check-out date can also be the next guest's check-in date).",
        "Klicke auf eine freie Nacht als Anreise und danach auf dein Abreisedatum (Check-out ist vor 10:00 Uhr, daher kann ein Abreisetag gleichzeitig der Anreisetag der nächsten Buchung sein).",
    ),
    "shelf_intro": (
        "Items currently on the 5th-floor shelf. Click an item for its description or to mark it as taken.",
        "Gegenstände im Tauschschrank (5. Stock). Klicke auf ein Foto für die Beschreibung oder um es als mitgenommen zu markieren.",
    ),
    "post_item_hint": (
        "Anonymous posting. Only include your name/room in the description if an item is too large for the 5th-floor shelf.",
        "Anonymes Einstellen. Gib Name/Zimmernummer nur in der Beschreibung an, falls etwas zu groß für den Schrank im 5. Stock ist.",
    ),
    "guest_rules": (
        "- Check-in is after 12:00 PM (noon); check-out is before 10:00 AM (so the check-out day is free for the next guest's check-in).\n"
        "- Please clean the room thoroughly before leaving.\n"
        "- If you use dormitory bed sheets/bedding, please strip the beds and place the used bedding in the designated bin in the basement (Keller).",
        "- Check-in ab 12:00 Uhr, Check-out vor 10:00 Uhr (damit der Abreisetag direkt wieder für neue Anreisen buchbar ist).\n"
        "- Bitte hinterlasse das Zimmer vor der Abreise sauber.\n"
        "- Falls Bettwäsche vom Wohnheim genutzt wird: Bitte Betten abziehen und die benutzte Bettwäsche in den vorgesehenen Behälter im Keller legen.",
    ),
    "booking_thanks": (
        "Your requested dates are now marked as pending on this room's calendar. "
        "Please check WhatsApp for confirmation from Kerstin. "
        "Once approved, please transfer the payment to: [Placeholder: Dormitory Bank / PayPal details here].",
        "Deine gewählten Nächte sind im Kalender dieses Zimmers jetzt als angefragt markiert. "
        "Bitte schau auf WhatsApp nach der Bestätigung durch Kerstin. "
        "Nach der Bestätigung überweise den Betrag bitte an: [Platzhalter: Bankverbindung / PayPal-Daten hier eintragen].",
    ),
    "duties_intro": (
        "Contact persons for our shared house duties.",
        "Ansprechpersonen für unsere gemeinsamen Hausdienste.",
    ),
    "shelf_max_days": ("60", "60"),
    "laundry_rules": (
        "- Enter your start time (defaults to now) and cycle duration to mark a machine as occupied.\n"
        "- If your laundry finishes early, please press 'Ended early' so others know it is free.\n"
        "- While a machine is running, one person can click 'Reserve next' to hold a grace window after the cycle ends.",
        "- Gib deine Startzeit (Standard: jetzt) und die Programmdauer ein, um eine Maschine als belegt zu markieren.\n"
        "- Wenn deine Wäsche früher fertig ist, klicke bitte auf ‚Früher beendet‘, damit andere Bescheid wissen.\n"
        "- Während eine Maschine läuft, kann eine Person ‚Als Nächste reservieren‘ klicken, um nach Programmende ein Zeitfenster zu reservieren.",
    ),
    "laundry_grace_mins": ("10", "10"),
    "house_rules_text": (
        "- Quiet hours are from 22:00 to 07:00.\n"
        "- Please keep shared kitchens, hallways, and the laundry room tidy.\n"
        "- Make sure the front entrance door is locked at night.",
        "- Nachtruhe gilt von 22:00 bis 07:00 Uhr.\n"
        "- Bitte Gemeinschaftsküchen, Flure und Waschküche sauber halten.\n"
        "- Die Hauseingangstür nachts bitte verschlossen halten.",
    ),
    "activities_intro": (
        "Choose an activity category to plan mini-activities, share notes, and track group expenses.",
        "Wähle eine Aktivitäts-Kategorie, um Mini-Aktivitäten zu planen, Notizen zu teilen und Gruppenausgaben zu verwalten.",
    ),
    "activity_gallery_hint": (
        "Share photos of baked goods, crafts, or event setups (please only upload photos without faces until confirmed with administration).",
        "Teilt hier Fotos von Gebäck, Bastelarbeiten oder Dekoration (bitte vorerst nur Fotos ohne Gesichter hochladen).",
    ),
}

ADMIN_ONLY_SETTINGS = {"mini_notes_hint", "calendar_hint", "guest_rules", "booking_thanks", "house_rules_text"}
GENERAL_SETTINGS = set(DEFAULT_SETTINGS.keys()) - ADMIN_ONLY_SETTINGS

PLACEHOLDER_ROOM_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 500">
  <rect width="800" height="500" fill="#fff4e0"/>
  <rect x="60" y="90" width="680" height="320" rx="24" fill="#ff9f00" opacity="0.22"/>
  <rect x="140" y="250" width="520" height="90" rx="14" fill="#ff9f00"/>
  <rect x="170" y="200" width="180" height="60" rx="12" fill="#ffffff" stroke="#000000" stroke-width="4"/>
  <rect x="370" y="200" width="180" height="60" rx="12" fill="#ffffff" stroke="#000000" stroke-width="4"/>
  <rect x="140" y="325" width="24" height="45" fill="#000000"/>
  <rect x="636" y="325" width="24" height="45" fill="#000000"/>
</svg>""".encode("utf-8")

db = sqlite3.connect(ROOT / "demo.sqlite3", check_same_thread=False, timeout=15)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, password TEXT);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, name TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS usage (month TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (month, kind));
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    title TEXT,
    image BLOB,
    description TEXT DEFAULT '',
    tags TEXT NOT NULL,
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rooms (
    id INTEGER PRIMARY KEY,
    floor TEXT NOT NULL,
    max_guests INTEGER NOT NULL,
    price REAL NOT NULL,
    image BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY,
    room_id INTEGER DEFAULT 1,
    name TEXT,
    arrival TEXT,
    departure TEXT,
    guests INTEGER,
    bedding INTEGER DEFAULT 0,
    total_price REAL DEFAULT 0,
    notes TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    approved_at INTEGER DEFAULT 0,
    paid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS duties (id INTEGER PRIMARY KEY, duty TEXT, contact TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, en TEXT DEFAULT '', de TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS tags (key TEXT PRIMARY KEY, en TEXT NOT NULL, de TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS machines (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'washer',
    status TEXT NOT NULL DEFAULT 'free',
    start_ts INTEGER DEFAULT 0,
    end_ts INTEGER DEFAULT 0,
    reserved INTEGER DEFAULT 0,
    pending_until INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    pinned INTEGER DEFAULT 0,
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS documents (
    key TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    data BLOB NOT NULL,
    updated_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    image BLOB NOT NULL,
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS activity_photos (
    id INTEGER PRIMARY KEY,
    activity_id INTEGER NOT NULL,
    image BLOB NOT NULL,
    caption TEXT DEFAULT '',
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mini_activities (
    id INTEGER PRIMARY KEY,
    activity_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    max_participants INTEGER NOT NULL DEFAULT 10,
    image BLOB NOT NULL,
    contribution REAL DEFAULT 0,
    starting_balance REAL DEFAULT 0,
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mini_notes (
    id INTEGER PRIMARY KEY,
    mini_id INTEGER NOT NULL,
    title TEXT DEFAULT '',
    body TEXT NOT NULL,
    pinned INTEGER DEFAULT 0,
    votes INTEGER DEFAULT 0,
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mini_members (
    id INTEGER PRIMARY KEY,
    mini_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    paid INTEGER DEFAULT 0,
    paid_date TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mini_logs (
    id INTEGER PRIMARY KEY,
    mini_id INTEGER NOT NULL,
    log_date TEXT NOT NULL,
    person TEXT NOT NULL,
    took_out REAL DEFAULT 0,
    put_back REAL DEFAULT 0,
    items_json TEXT DEFAULT '[]',
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS mini_log_photos (
    id INTEGER PRIMARY KEY,
    log_id INTEGER NOT NULL,
    image BLOB NOT NULL
);
""")

# Safely upgrade existing demo.sqlite3 without resetting passwords, items, or bookings
item_cols = {r[1] for r in db.execute("PRAGMA table_info(items)")}
booking_cols = {r[1] for r in db.execute("PRAGMA table_info(bookings)")}
with db:
    if "votes" not in {r[1] for r in db.execute("PRAGMA table_info(announcements)")}:
        db.execute("ALTER TABLE announcements ADD COLUMN votes INTEGER NOT NULL DEFAULT 0")
    mini_cols = {r[1] for r in db.execute("PRAGMA table_info(mini_activities)")}
    for col, decl in (("event_date", "TEXT NOT NULL DEFAULT ''"), ("event_time", "TEXT NOT NULL DEFAULT ''"),
                      ("deleted_at", "INTEGER NOT NULL DEFAULT 0"), ("keep", "INTEGER NOT NULL DEFAULT 0")):
        if col not in mini_cols:
            db.execute(f"ALTER TABLE mini_activities ADD COLUMN {col} {decl}")
    if "deleted_at" not in {r[1] for r in db.execute("PRAGMA table_info(activities)")}:
        db.execute("ALTER TABLE activities ADD COLUMN deleted_at INTEGER NOT NULL DEFAULT 0")
    m_cols = {r[1] for r in db.execute("PRAGMA table_info(machines)")}
    for col in ("owner", "res_owner"):   # anonymous device code of who started / reserved (no names)
        if col not in m_cols:
            db.execute(f"ALTER TABLE machines ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    for table in ("announcements", "mini_notes"):
        cols_t = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if "poll" not in cols_t:
            db.execute(f"ALTER TABLE {table} ADD COLUMN poll TEXT NOT NULL DEFAULT ''")
        if "signup" not in cols_t:   # Eintragliste: label of the answer column ('' = no list)
            db.execute(f"ALTER TABLE {table} ADD COLUMN signup TEXT NOT NULL DEFAULT ''")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS floors (id INTEGER PRIMARY KEY, mini_id INTEGER, pin TEXT NOT NULL DEFAULT '',
        info TEXT NOT NULL DEFAULT '', info_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS kd_plans (id INTEGER PRIMARY KEY AUTOINCREMENT, floor INTEGER NOT NULL, start TEXT NOT NULL,
        names TEXT NOT NULL, first INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS kd_swaps (id INTEGER PRIMARY KEY AUTOINCREMENT, floor INTEGER NOT NULL, grp INTEGER NOT NULL,
        day TEXT NOT NULL, room TEXT NOT NULL, orig TEXT NOT NULL, label TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS kd_swaps_day ON kd_swaps(floor, day);
    CREATE TABLE IF NOT EXISTS signup_entries (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, note_id INTEGER NOT NULL,
        name TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS slot_sets (id INTEGER PRIMARY KEY AUTOINCREMENT, ann_id INTEGER NOT NULL, minutes INTEGER NOT NULL,
        created_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS slots (id INTEGER PRIMARY KEY AUTOINCREMENT, set_id INTEGER NOT NULL, day TEXT NOT NULL, start TEXT NOT NULL,
        room TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '', done INTEGER NOT NULL DEFAULT 0);
    CREATE INDEX IF NOT EXISTS slots_set ON slots(set_id, day, start);
    CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, filename TEXT NOT NULL,
        data BLOB NOT NULL, position INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS anon_msgs (id INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new', created_at INTEGER NOT NULL, status_at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS anon_rate (day TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, key));
    CREATE TABLE IF NOT EXISTS section_pins (key TEXT PRIMARY KEY, pin TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS kd_offers (floor INTEGER NOT NULL, day TEXT NOT NULL, room TEXT NOT NULL, PRIMARY KEY (floor, day));
    CREATE TABLE IF NOT EXISTS kd_colors (floor INTEGER NOT NULL, name TEXT NOT NULL, color INTEGER NOT NULL, PRIMARY KEY (floor, name));
    CREATE TABLE IF NOT EXISTS kd_log (id INTEGER PRIMARY KEY AUTOINCREMENT, floor INTEGER NOT NULL, created_at INTEGER NOT NULL,
        summary TEXT NOT NULL, snapshot TEXT NOT NULL);
    """)
    db.execute("CREATE TABLE IF NOT EXISTS note_photos (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, "
               "note_id INTEGER NOT NULL, image BLOB NOT NULL, thumb BLOB, created_at INTEGER NOT NULL DEFAULT 0)")
    db.execute("CREATE INDEX IF NOT EXISTS note_photos_note ON note_photos(kind, note_id)")
    db.execute("CREATE TABLE IF NOT EXISTS poll_votes (kind TEXT NOT NULL, note_id INTEGER NOT NULL, opt INTEGER NOT NULL, "
               "voter TEXT NOT NULL, PRIMARY KEY (kind, note_id, opt, voter))")
    if "description" not in item_cols:
        db.execute("ALTER TABLE items ADD COLUMN description TEXT DEFAULT ''")
    if "thumb" not in item_cols:
        db.execute("ALTER TABLE items ADD COLUMN thumb BLOB")
    if "taken_at" not in item_cols:
        db.execute("ALTER TABLE items ADD COLUMN taken_at INTEGER NOT NULL DEFAULT 0")
    if "tags" not in item_cols:
        db.execute("ALTER TABLE items ADD COLUMN tags TEXT DEFAULT 'other'")
    if "created_at" not in item_cols:
        db.execute("ALTER TABLE items ADD COLUMN created_at INTEGER DEFAULT 0")
    db.execute("UPDATE items SET created_at = ? WHERE created_at IS NULL OR created_at = 0", (int(time.time()),))

    if "room_id" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN room_id INTEGER DEFAULT 1")
    if "bedding" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN bedding INTEGER DEFAULT 0")
    if "total_price" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN total_price REAL DEFAULT 0")
    if "notes" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN notes TEXT DEFAULT ''")
    if "status" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN status TEXT DEFAULT 'pending'")
    if "paid" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN paid INTEGER NOT NULL DEFAULT 0")
    if "approved_at" not in booking_cols:
        db.execute("ALTER TABLE bookings ADD COLUMN approved_at INTEGER DEFAULT 0")
        db.execute("UPDATE bookings SET approved_at = id WHERE status = 'approved' AND (approved_at IS NULL OR approved_at = 0)")
    for k, (en_v, de_v) in DEFAULT_SETTINGS.items():
        db.execute("INSERT OR IGNORE INTO settings(key, en, de) VALUES (?,?,?)", (k, en_v, de_v))

    if not db.execute("SELECT 1 FROM tags").fetchone():
        for k, en_v, de_v in DEFAULT_TAGS:
            db.execute("INSERT INTO tags(key, en, de) VALUES (?,?,?)", (k, en_v, de_v))

    if not db.execute("SELECT 1 FROM rooms").fetchone():
        db.execute(
            "INSERT INTO rooms(floor, max_guests, price, image) VALUES (?,?,?,?)",
            ("Guest room in 3rd floor / Gästezimmer 3. Stock", 2, 15, b""),
        )
        db.execute(
            "INSERT INTO rooms(floor, max_guests, price, image) VALUES (?,?,?,?)",
            ("Guest room in 5th floor / Gästezimmer 5. Stock", 3, 20, b""),
        )

    if not db.execute("SELECT 1 FROM machines").fetchone():
        db.execute("INSERT INTO machines(name, kind) VALUES (?,?)", ("Machine 1", "dryer"))
        db.execute("INSERT INTO machines(name, kind) VALUES (?,?)", ("Machine 2", "washer"))
        db.execute("INSERT INTO machines(name, kind) VALUES (?,?)", ("Machine 3", "washer"))


# Anonymous monthly counters (no names, no addresses) so the administration can see whether the portal is used.
USAGE_ACTIONS = {
    "/machine-start": "laundry", "/item": "shelf_add", "/take-item": "shelf_taken",
    "/book": "guest_booking", "/mini-note-add": "notes", "/add-mini-activity": "notes",
}
USAGE_KINDS = ["login_residents", "login_staff", "laundry", "shelf_add", "shelf_taken", "guest_booking", "notes"]


def count_usage(kind):
    try:
        with db:
            db.execute("INSERT INTO usage(month, kind, n) VALUES (?,?,1) ON CONFLICT(month, kind) DO UPDATE SET n = n + 1",
                       (date.today().strftime("%Y-%m"), kind))
    except sqlite3.Error:
        pass  # statistics must never break the portal


def usage_html(t):
    months = [r[0] for r in db.execute("SELECT DISTINCT month FROM usage ORDER BY month DESC LIMIT 6")]
    if not months:
        return f'<p class="usage-empty">{esc(t["usage_empty"])}</p>'
    data = {(r["month"], r["kind"]): r["n"] for r in db.execute(
        "SELECT month, kind, n FROM usage WHERE month >= ?", (months[-1],))}
    head = "".join(f'<th scope="col">{m[5:]}/{m[2:4]}</th>' for m in months)
    rows = "".join(
        f'<tr><th scope="row">{esc(t["usage_" + k])}</th>' + "".join(f"<td>{data.get((m, k), 0)}</td>" for m in months) + "</tr>"
        for k in USAGE_KINDS)
    return (f'<p class="usage-hint">{esc(t["usage_hint"])}</p><div class="usage-scroll"><table class="usage-table">'
            f'<thead><tr><td></td>{head}</tr></thead><tbody>{rows}</tbody></table></div>')


def digest(value, salt):
    return hashlib.scrypt(value.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()


def setpass(name, value):
    salt = secrets.token_hex(16)
    db.execute("INSERT OR REPLACE INTO accounts VALUES (?,?)", (name, salt + "." + digest(value, salt)))


def valid(name, value):
    row = db.execute("SELECT password FROM accounts WHERE name=?", (name,)).fetchone()
    if not row:
        return False
    salt, key = row[0].split(".")
    return hmac.compare_digest(key, digest(value, salt))


had_any_accounts = bool(db.execute("SELECT 1 FROM accounts").fetchone())
with db:
    for account in ("residents", "dienstleiter", "leitung"):
        if not db.execute("SELECT 1 FROM accounts WHERE name=?", (account,)).fetchone():
            pw = secrets.token_urlsafe(10)
            setpass(account, pw)
            print(account, "password:", pw, flush=True)
    if not had_any_accounts and not db.execute("SELECT 1 FROM duties").fetchone():
        db.execute(
            "INSERT INTO duties(duty,contact) VALUES (?,?)",
            ("Plant Care / Pflanzendienst", "Mia (Example) · Note in foyer mailbox"),
        )

class SessionStore:
    """Login sessions live in the database (token stored hashed), so restarting the server keeps people logged in."""

    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def get(self, token, default=("", 0)):
        if not token:
            return default
        row = db.execute("SELECT name, expires FROM sessions WHERE token=?", (self._key(token),)).fetchone()
        return (row["name"], row["expires"]) if row else default

    def __setitem__(self, token, value):
        name, until = value
        with db:
            db.execute("INSERT OR REPLACE INTO sessions(token, name, expires) VALUES (?,?,?)", (self._key(token), name, int(until)))

    def pop(self, token, default=None):
        with db:
            db.execute("DELETE FROM sessions WHERE token=?", (self._key(token),))
        return default

    def revoke_account(self, name):
        with db:
            db.execute("DELETE FROM sessions WHERE name=?", (name,))

    def purge(self):
        with db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (int(time.time()),))


sessions = SessionStore()
sessions.purge()
with db:
    db.execute("DELETE FROM items WHERE taken_at > 0 AND taken_at < ?", (int(time.time()) - TAKEN_GRACE_SECS,))

TEXT = {
    "en": {
        "brand": "Dormitory",
        "kicker": "DORMITORY PORTAL &nbsp; / &nbsp; LOCAL DEMO",
        "footer": "Dormitory portal",
        "welcome": "Welcome home.",
        "please_login": "Please log in.",
        "admin": "Administration",
        "dienstleiter": "Coordinator",
        "residents": "Residents",
        "resident_access": "Resident Access",
        "dienstleiter_access": "Coordinator Access",
        "admin_account": "Admin account",
        "password": "Password",
        "login": "Log in",
        "logout": "Log out",
        "overview": "Overview",
        "shelf": "Exchange Shelf",
        "guest_room": "Guest Room",
        "house_duties": "House Duties",
        "admin_settings": "Passwords & Access",
        "card_admin_desc": "",
        "our_house": "Our House.",
        "card_shelf_desc": "",
        "card_guest_desc": "",
        "card_duties_desc": "",
        # Editable notices
        "edit_msg_btn": "Edit message",
        "msg_en_label": "Message in English",
        "msg_de_label": "Message in German",
        "msg_bullet_hint": "Tip: Start lines with '- ' to format them as bullet points.",
        # Exchange Shelf
        "filter_btn": "Filter by tag",
        "filter_active": "Filter active",
        "apply_filter": "Apply filter",
        "show_all": "Show all",
        "no_items": "No items are currently on the exchange shelf.",
        "no_filtered_items": "No items match the selected tags.",
        "post_item": "Add new item",
        "photo_label": "Upload photo * (object only, no faces)",
        "item_title": "Add name *",
        "item_desc": "Add description (optional, max. 100 words)",
        "item_desc_ph": "Condition, size, color, or room number if too large for the shelf...",
        "select_tags": "Add tag * (choose from menu)",
        "choose_tags_menu": "Choose from menu...",
        "publish": "Post",
        "back_shelf": "← Back to Exchange Shelf",
        "posted_today": "Placed on shelf today",
        "posted_days": "On shelf for {days} day(s)",
        "overdue_badge": "{days}+ days on shelf",
        "taken_btn": "Taken (I picked it up)",
        "taken_confirm": "Did you physically take this item from the 5th-floor shelf? This will remove the listing; you can undo it for 15 minutes.",
        "remove": "Remove",
        "manage_shelf_admin": "Manage tags & alert threshold",
        "shelf_days_label": "Highlight items after how many days on shelf?",
        "add_tag_title": "Add new tag",
        "tag_en_label": "Tag name (English) *",
        "tag_de_label": "Tag name (German) *",
        "add_tag_btn": "Add tag",
        "existing_tags_title": "Current tags",
        "remove_tag_confirm": "Delete this tag from the menu?",
        # Guest Room
        "guest_rules_title": "Guest Room Rules & Information",
        "no_rooms": "No guest rooms are currently listed.",
        "send_booking_btn": "Send booking request",
        "book_room_admin_btn": "Book / View calendar",
        "back_guest_rooms": "← Back to Guest Rooms",
        "admin_auto_approve_note": "Admin mode: Bookings you submit here are automatically approved and marked as occupied on the calendar.",
        "legend_free": "Free",
        "legend_pending": "Pending",
        "legend_occupied": "Occupied",
        "checkin_label": "Check-in date *",
        "checkout_label": "Check-out date *",
        "nights_selected": "Selected stay",
        "night_singular": "night",
        "night_plural": "nights",
        "guests_count": "Number of guests *",
        "bedding_option": "Request bed sheets / bedding (+10 €)",
        "sum_to_pay": "Sum to pay",
        "resident_name_room": "Your name & room number *",
        "resident_name_ph": "e.g. Anna M., Room 412",
        "admin_name_ph": "e.g. Anna M., Room 412 or Administration",
        "special_requests": "Special requests (optional, max. 100 words)",
        "special_requests_ph": "Arrival time, extra pillow, questions for Kerstin...",
        "send_request_submit": "Send request",
        "book_directly_btn": "Save as occupied",
        "request_recorded": "Booking request sent.",
        "admin_requests_drawer": "View requests",
        "admin_approved_drawer": "Approved bookings",
        "booking_unpaid": "Unpaid",
        "admin_add_room_drawer": "Add guest room",
        "admin_thanks_msg_drawer": "Confirmation & payment message",
        "status_pending": "Pending",
        "status_approved": "Occupied (Approved)",
        "approve_btn": "Approve",
        "reject_btn": "Reject",
        "free_dates_btn": "Cancel & free dates",
        "cancel_booking_confirm": "Cancel this approved booking and free its dates on the calendar?",
        "bedding_yes": "Bedding (+10 €)",
        "bedding_no": "Own bedding",
        "no_requests": "No pending guest room requests.",
        "no_approved": "No approved bookings currently saved.",
        "sort_label": "Sort by:",
        "sort_soonest": "Soonest date",
        "sort_latest_approved": "Latest approved",
        "edit_room_btn": "Edit room",
        "replace_photo_label": "Replace photo (optional)",
        "save_changes": "Save changes",
        "admin_rooms_hint": "Add a photo, a room name, the guest limit and the nightly rate.",
        "room_floor_label": "Floor / Room location *",
        "room_floor_ph": "e.g. Guest room in 3rd floor",
        "room_max_label": "Max guests *",
        "room_price_label": "Price per night (€) *",
        "room_photo_label": "Room photo *",
        "room_preview_label": "Listing preview",
        "add_room_btn": "Add guest room",
        "remove_room_confirm": "Remove this guest room and all its bookings from the portal?",
        # Washing Machines
        "laundry": "Washing Machines",
        "card_laundry_desc": "",
        "laundry_rules_title": "Laundry Room · How It Works",
        "no_machines": "No machines are currently listed.",
        "machine_washer": "Washing Machine",
        "machine_dryer": "Dryer",
        "status_free": "Free",
        "status_machine_occ": "Occupied",
        "status_machine_pend": "Pending (Reserved)",
        "free_at_time": "Free at {time}",
        "ends_at_time": "Ends {time}",
        "reserved_next_short": "reserved next",
        "pending_until_time": "Reserved until {time}",
        "time_left": "Time left",
        "start_time_label": "Start time *",
        "duration_label": "Cycle duration *",
        "hours_short": "h",
        "mins_short": "min",
        "ends_at_preview": "Free again at",
        "start_machine_btn": "Start / Block machine",
        "ended_early_btn": "Ended early",
        "reserve_next_btn": "Reserve next",
        "reserved_badge": "Next slot reserved",
        "cancel_reserve_btn": "Cancel reservation",
        "pending_hint": "Reserved for the next person. Enter your start time and duration to claim it, otherwise it resets to free.",
        "manage_laundry_admin": "Manage machines & grace period",
        "grace_mins_label": "Reservation grace period after cycle ends (minutes)",
        "add_machine_title": "Add machine",
        "machine_name_label": "Machine name / number *",
        "machine_name_ph": "e.g. Machine 4",
        "machine_kind_label": "Machine type *",
        "add_machine_btn": "Add machine",
        "edit_machine_btn": "Edit machine",
        "remove_machine_confirm": "Remove this machine from the portal?",
        # House Rules & Notifs
        "rules_nav": "Rules & News",
        "rules_card_title": "Announcements & House Rules",
        "card_rules_desc": "",
        "announcements_heading": "Announcements",
        "no_announcements": "No announcements at the moment.",
        "pinned_badge": "Important",
        "pin_btn": "Pin as important",
        "unpin_btn": "Unpin",
        "add_announcement_title": "Add announcement",
        "ann_title_label": "Headline *",
        "ann_body_label": "Message *",
        "ann_pin_label": "Pin to top / Mark as important",
        "publish_ann_btn": "Post announcement",
        "remove_ann_confirm": "Delete this announcement?",
        "house_rules_drawer": "House Rules (click to expand)",
        "open_rules_pdf": "Open House Rules (PDF)",
        "manage_rules_pdf": "House Rules PDF (Admin)",
        "pdf_upload_label": "Upload or replace PDF (max. 8 MB)",
        "upload_pdf_btn": "Save PDF",
        "remove_pdf_btn": "Remove PDF",
        "pdf_current": "Current file",
        "pdf_invalid": "Please select a valid PDF file under 8 MB.",
        # Activities & Mini-Activities
        "activities_nav": "Activities",
        "activities_title": "Activities",
        "card_activities_desc": "",
        "no_activities": "No activity boards yet. Create the first category below!",
        "add_activity_drawer": "Add new activity category",
        "act_photo_label": "Cover photo * (generic photo)",
        "act_name_label": "Activity / Category name *",
        "act_name_ph": "e.g. Baking & Cooking, Movie Nights, Arts & Crafts",
        "add_activity_btn": "Create activity",
        "open_activity_btn": "Open board",
        "delete_activity_btn": "Delete activity",
        "remove_activity_confirm": "Delete this entire activity with all its mini-activities, photos, notes and budget logs? Coordinators can restore it from the bin for 1 day.",
        "back_activities": "← Back to Activities",
        "mini_activities_heading": "Mini-Activities",
        "no_minis": "No mini-activities created yet. Add one below!",
        "create_mini_drawer": "Create mini-activity",
        "mini_photo_label": "Photo *",
        "mini_name_label": "Mini-activity name *",
        "mini_name_ph": "e.g. Christmas Cookies Baking",
        "mini_max_label": "Max number of participants *",
        "create_mini_btn": "Create mini-activity",
        "max_participants_badge": "Max {max} participants",
        "open_mini_btn": "Open mini-activity",
        "delete_mini_btn": "Delete mini-activity",
        "remove_mini_confirm": "Delete this mini-activity with all its notes and budget entries? Coordinators can restore it from the bin for 1 day.",
        "act_gallery_heading": "Activity Photo Gallery",
        "no_act_photos": "No photos uploaded to this activity gallery yet.",
        "add_gallery_photo_drawer": "Add photo to gallery",
        "gal_photo_label": "Select photo *",
        "gal_caption_label": "Short caption (optional)",
        "gal_caption_ph": "e.g. Cinnamon stars batch #1",
        "upload_gal_btn": "Upload photo",
        "remove_photo_confirm": "Delete this photo from the gallery?",
        # Mini-Activity Workspace (Notes + Budget Tracker)
        "back_activity": "← Back to {name}",
        "starter_note_title": "Participants / Teilnehmende",
        "starter_note_body": "Participants: ",
        "mini_notes_heading": "Shared Notes & Coordination",
        "no_mini_notes": "No notes posted yet.",
        "add_note_drawer": "Post a new note",
        "note_title_label": "Topic / Title (optional)",
        "note_title_ph": "e.g. Meeting time, Ingredients to bring, Agreed contribution",
        "note_body_label": "Note *",
        "note_body_ph": "Write details, times, ingredients, or participant names...",
        "note_pin_label": "Pin note to top",
        "post_note_btn": "Post note",
        "edit_note_btn": "Edit",
        "upvote_title": "Vote for this note",
        "remove_note_confirm": "Delete this note?",
        # Mini-Activity Budget Tracker
        "tracker_heading": "Shared Budget & Expense Tracker",
        "tracker_balance_title": "Current Cash Box Balance",
        "tracker_contrib_lbl": "Contributions",
        "tracker_paid_count": "{paid}/{total} paid ({rate} each)",
        "tracker_net_spent_lbl": "Net Spent",
        "tracker_net_sub": "Took out − Put back",
        "tracker_carry_lbl": "Carried Over",
        "tracker_carry_sub": "Starting balance",
        "tracker_settings_drawer": "Set agreed contribution & starting balance",
        "tracker_rate_label": "Contribution per person (€)",
        "tracker_start_label": "Carried-over starting balance (€)",
        "tracker_save_settings": "Save budget settings",
        "tracker_members_heading": "Participant Contributions",
        "tracker_members_hint": "Click a person's card to toggle Paid / Unpaid.",
        "tracker_paid_badge": "✓ Paid",
        "tracker_unpaid_badge": "+ {rate}",
        "tracker_paid_on": "Paid {rate} ({date})",
        "tracker_click_pay": "Click to mark {rate} paid",
        "tracker_add_member_ph": "Add participant name...",
        "tracker_add_member_btn": "+ Add Person",
        "tracker_edit_members_btn": "Edit / Remove Names",
        "tracker_log_drawer": "Log Expense & Receipt",
        "tracker_log_date": "Date (DD/MM/YYYY) *",
        "tracker_log_person": "Participant name *",
        "tracker_log_person_ph": "e.g. Nesila",
        "tracker_took_out": "Took Out (€)",
        "tracker_put_back": "Put Back / Change (€)",
        "tracker_fund_change": "Fund change",
        "tracker_items_total": "Itemized total",
        "tracker_items_heading": "Expenses Breakdown (optional)",
        "tracker_add_item_btn": "+ Add Item",
        "tracker_item_ph": "Item (e.g. Flour, butter, sugar)",
        "tracker_receipts_label": "Receipt photo(s) (up to 4)",
        "tracker_save_log_btn": "Save Entry & Update Balance",
        "tracker_logs_heading": "Expense & Receipt Logs",
        "tracker_no_logs": "No expenses logged yet.",
        "tracker_log_summary": "took out {out}, put back {back}",
        "tracker_no_items_listed": "No itemized breakdown listed",
        "tracker_expenses_prefix": "Expenses",
        "tracker_view_receipt": "View",
        "tracker_delete_log_confirm": "Delete this expense entry? The balance will automatically recalculate.",
        "close_modal": "Close ✕",
        # House Duties & Passwords
        "remove_entry": "Remove entry",
        "no_duties": "No house duties are currently listed.",
        "add_duty": "Add a duty",
        "duty_label": "Duty",
        "contact_label": "Contact person and how to reach them",
        "save": "Save",
        "to": "to",
        "guests": "Guests",
        "change_resident_pw": "Change Resident Password",
        "change_dienstleiter_pw": "Change Coordinator Password",
        "new_shared_pw": "New shared password",
        "change_logout_residents": "Change and log out residents",
        "change_logout_dienstleiter": "Change and log out Coordinators",
        "your_pw": "Your Password",
        "current_pw": "Current password",
        "new_pw": "New password",
        "change_pw": "Change password",
        "create_admin": "Create Admin Account",
        "account_name": "Account name",
        "initial_pw": "Initial password",
        "create_account": "Create account",
        "revoke_access": "Revoke access",
        "page_unavailable": "Page not available.",
        "photo_too_large": "Photo too large.",
        "login_failed": "Login failed.",
        "back_residents": "Back to Resident Access",
        "back_dienstleiter": "Back to Coordinator login",
        "go_admin": "Go to Administration",
        "check_input": "Check your input.",
        "check_input_body": "Please make sure all required fields are filled, selected dates are free, and text fields stay within limits.",
        "back_overview": "Back to Overview",
    },
    "de": {
        "brand": "Wohnheim",
        "kicker": "WOHNHEIMPORTAL &nbsp; / &nbsp; LOKALE DEMO",
        "footer": "Wohnheim-Portal",
        "welcome": "Willkommen im Haus.",
        "please_login": "Bitte anmelden.",
        "admin": "Verwaltung",
        "dienstleiter": "Dienstleiter",
        "residents": "Bewohnerinnen",
        "resident_access": "Zugang für Bewohnerinnen",
        "dienstleiter_access": "Zugang für Dienstleiter",
        "admin_account": "Administrationskonto",
        "password": "Passwort",
        "login": "Anmelden",
        "logout": "Abmelden",
        "overview": "Übersicht",
        "shelf": "Tauschschrank",
        "guest_room": "Gästezimmer",
        "house_duties": "Hausdienste",
        "admin_settings": "Passwörter & Zugang",
        "card_admin_desc": "",
        "our_house": "Unser Haus.",
        "card_shelf_desc": "",
        "card_guest_desc": "",
        "card_duties_desc": "",
        # Editable notices
        "edit_msg_btn": "Text bearbeiten",
        "msg_en_label": "Nachricht auf Englisch",
        "msg_de_label": "Nachricht auf Deutsch",
        "msg_bullet_hint": "Tipp: Zeilen mit '- ' beginnen, um Aufzählungspunkte zu erstellen.",
        # Exchange Shelf
        "filter_btn": "Nach Etiketten filtern",
        "filter_active": "Filter aktiv",
        "apply_filter": "Filter anwenden",
        "show_all": "Alle anzeigen",
        "no_items": "Derzeit stehen keine Gegenstände im Tauschschrank.",
        "no_filtered_items": "Keine Gegenstände passen zu den gewählten Etiketten.",
        "post_item": "Neuen Gegenstand hinzufügen",
        "photo_label": "Foto hochladen * (nur Gegenstand, keine Gesichter)",
        "item_title": "Name hinzufügen *",
        "item_desc": "Beschreibung hinzufügen (optional, max. 100 Wörter)",
        "item_desc_ph": "Zustand, Größe, Farbe oder Zimmernummer bei großen Gegenständen...",
        "select_tags": "Etikett hinzufügen * (aus Menü wählen)",
        "choose_tags_menu": "Aus Menü wählen...",
        "publish": "Veröffentlichen",
        "back_shelf": "← Zurück zum Tauschschrank",
        "posted_today": "Heute eingestellt",
        "posted_days": "Seit {days} Tag(en) im Schrank",
        "overdue_badge": "Über {days} Tage im Schrank",
        "taken_btn": "Mitgenommen (Eintrag entfernen)",
        "taken_confirm": "Hast du diesen Gegenstand physisch aus dem Tauschschrank im 5. Stock mitgenommen? Der Eintrag wird entfernt (15 Minuten lang rückgängig zu machen).",
        "remove": "Entfernen",
        "manage_shelf_admin": "Etiketten & Zeitlimit verwalten",
        "shelf_days_label": "Gegenstände markieren ab wie vielen Tagen im Schrank?",
        "add_tag_title": "Neues Etikett hinzufügen",
        "tag_en_label": "Etikett-Name (Englisch) *",
        "tag_de_label": "Etikett-Name (Deutsch) *",
        "add_tag_btn": "Etikett hinzufügen",
        "existing_tags_title": "Vorhandene Etiketten",
        "remove_tag_confirm": "Dieses Etikett wirklich aus dem Menü löschen?",
        # Guest Room
        "guest_rules_title": "Gästezimmer · Regeln & Hinweise",
        "no_rooms": "Derzeit sind keine Gästezimmer eingetragen.",
        "send_booking_btn": "Buchungsanfrage senden",
        "book_room_admin_btn": "Buchen / Kalender ansehen",
        "back_guest_rooms": "← Zurück zu den Gästezimmern",
        "admin_auto_approve_note": "Verwaltungsmodus: Deine Buchung wird sofort bestätigt und direkt als belegt eingetragen.",
        "legend_free": "Frei",
        "legend_pending": "Angefragt",
        "legend_occupied": "Belegt",
        "checkin_label": "Anreisedatum *",
        "checkout_label": "Abreisedatum *",
        "nights_selected": "Gewählter Aufenthalt",
        "night_singular": "Nacht",
        "night_plural": "Nächte",
        "guests_count": "Anzahl der Gäste *",
        "bedding_option": "Bettwäsche anfordern (+10 €)",
        "sum_to_pay": "Gesamtbetrag",
        "resident_name_room": "Dein Name & Zimmernummer *",
        "resident_name_ph": "z. B. Anna M., Zimmer 412",
        "admin_name_ph": "z. B. Anna M., Zimmer 412 oder Verwaltung",
        "special_requests": "Besondere Wünsche (optional, max. 100 Wörter)",
        "special_requests_ph": "Ankunftszeit, zusätzliches Kissen, Fragen an Kerstin...",
        "send_request_submit": "Anfrage absenden",
        "book_directly_btn": "Als belegt speichern",
        "request_recorded": "Buchungsanfrage gesendet.",
        "admin_requests_drawer": "Anfragen ansehen",
        "admin_approved_drawer": "Bestätigte Buchungen",
        "booking_unpaid": "Offen",
        "admin_add_room_drawer": "Gästezimmer hinzufügen",
        "admin_thanks_msg_drawer": "Bestätigungs- & Zahlungstext",
        "status_pending": "Angefragt",
        "status_approved": "Belegt (Bestätigt)",
        "approve_btn": "Bestätigen",
        "reject_btn": "Ablehnen",
        "free_dates_btn": "Stornieren & freigeben",
        "cancel_booking_confirm": "Diese bestätigte Buchung stornieren und die Nächte im Kalender wieder freigeben?",
        "bedding_yes": "Mit Bettwäsche (+10 €)",
        "bedding_no": "Eigene Bettwäsche",
        "no_requests": "Keine offenen Gästezimmer-Anfragen.",
        "no_approved": "Derzeit keine bestätigten Buchungen gespeichert.",
        "sort_label": "Sortieren nach:",
        "sort_soonest": "Nächstes Datum",
        "sort_latest_approved": "Zuletzt bestätigt",
        "edit_room_btn": "Zimmer bearbeiten",
        "replace_photo_label": "Neues Foto (optional)",
        "save_changes": "Änderungen speichern",
        "admin_rooms_hint": "Bitte Foto, Zimmername, maximale Gästezahl und Preis pro Nacht angeben.",
        "room_floor_label": "Etage / Zimmerbezeichnung *",
        "room_floor_ph": "z. B. Gästezimmer im 3. Stock",
        "room_max_label": "Max. Gäste *",
        "room_price_label": "Preis pro Nacht (€) *",
        "room_photo_label": "Foto vom Zimmer *",
        "room_preview_label": "Vorschau der Anzeige",
        "add_room_btn": "Gästezimmer hinzufügen",
        "remove_room_confirm": "Dieses Gästezimmer samt Buchungen wirklich entfernen?",
        # Washing Machines
        "laundry": "Wasch­maschinen",
        "card_laundry_desc": "",
        "laundry_rules_title": "Waschküche · So funktioniert's",
        "no_machines": "Derzeit sind keine Maschinen eingetragen.",
        "machine_washer": "Waschmaschine",
        "machine_dryer": "Trockner",
        "status_free": "Frei",
        "status_machine_occ": "Belegt",
        "status_machine_pend": "Reserviert (Wartefenster)",
        "free_at_time": "Wieder frei um {time} Uhr",
        "ends_at_time": "Endzeit: {time} Uhr",
        "reserved_next_short": "reserviert",
        "pending_until_time": "Reserviert bis {time} Uhr",
        "time_left": "Verbleibend",
        "start_time_label": "Startzeit *",
        "duration_label": "Programmdauer *",
        "hours_short": "Std.",
        "mins_short": "Min.",
        "ends_at_preview": "Wieder frei um",
        "start_machine_btn": "Maschine starten / belegen",
        "ended_early_btn": "Früher beendet",
        "reserve_next_btn": "Als Nächste reservieren",
        "reserved_badge": "Nächster Durchgang reserviert",
        "cancel_reserve_btn": "Reservierung aufheben",
        "pending_hint": "Für die nächste Person reserviert. Startzeit und Dauer eingeben zum Belegen, sonst wird sie wieder frei.",
        "manage_laundry_admin": "Maschinen & Reservierungszeit verwalten",
        "grace_mins_label": "Reservierungs-Zeitfenster nach Programmende (Minuten)",
        "add_machine_title": "Maschine hinzufügen",
        "machine_name_label": "Maschinenname / Nummer *",
        "machine_name_ph": "z. B. Maschine 4",
        "machine_kind_label": "Gerätetyp *",
        "add_machine_btn": "Maschine hinzufügen",
        "edit_machine_btn": "Maschine bearbeiten",
        "remove_machine_confirm": "Diese Maschine wirklich entfernen?",
        # House Rules & Notifs
        "rules_nav": "Infos & Regeln",
        "rules_card_title": "Ankün­digungen & Haus­ordnung",
        "card_rules_desc": "",
        "announcements_heading": "Ankündigungen",
        "no_announcements": "Derzeit gibt es keine Ankündigungen.",
        "pinned_badge": "Wichtig",
        "pin_btn": "Als wichtig anpinnen",
        "unpin_btn": "Nicht mehr anpinnen",
        "add_announcement_title": "Ankündigung hinzufügen",
        "ann_title_label": "Überschrift *",
        "ann_body_label": "Nachricht *",
        "ann_pin_label": "Oben anpinnen / Als wichtig markieren",
        "publish_ann_btn": "Ankündigung veröffentlichen",
        "remove_ann_confirm": "Diese Ankündigung wirklich löschen?",
        "house_rules_drawer": "Hausordnung (zum Aufklappen klicken)",
        "open_rules_pdf": "Hausordnung öffnen (PDF)",
        "manage_rules_pdf": "Hausordnung-PDF (Verwaltung)",
        "pdf_upload_label": "PDF hochladen oder ersetzen (max. 8 MB)",
        "upload_pdf_btn": "PDF speichern",
        "remove_pdf_btn": "PDF entfernen",
        "pdf_current": "Aktuelle Datei",
        "pdf_invalid": "Bitte wähle eine gültige PDF-Datei unter 8 MB.",
        # Activities & Mini-Activities
        "activities_nav": "Aktivitäten",
        "activities_title": "Aktivitäten",
        "card_activities_desc": "",
        "no_activities": "Noch keine Aktivitäten vorhanden. Erstelle unten die erste Kategorie!",
        "add_activity_drawer": "Neue Aktivitäts-Kategorie hinzufügen",
        "act_photo_label": "Titelbild * (allgemeines Foto)",
        "act_name_label": "Aktivität / Kategoriename *",
        "act_name_ph": "z. B. Backen & Kochen, Filmabende, Basteln",
        "add_activity_btn": "Aktivität erstellen",
        "open_activity_btn": "Board öffnen",
        "delete_activity_btn": "Aktivität löschen",
        "remove_activity_confirm": "Diese gesamte Aktivität samt aller Mini-Aktivitäten, Fotos, Notizen und Ausgaben löschen? Koordinatorinnen können sie 1 Tag lang aus dem Papierkorb wiederherstellen.",
        "back_activities": "← Zurück zu den Aktivitäten",
        "mini_activities_heading": "Mini-Aktivitäten",
        "no_minis": "Noch keine Mini-Aktivitäten erstellt. Füge unten eine hinzu!",
        "create_mini_drawer": "Mini-Aktivität erstellen",
        "mini_photo_label": "Foto *",
        "mini_name_label": "Name der Mini-Aktivität *",
        "mini_name_ph": "z. B. Weihnachtsplätzchen backen",
        "mini_max_label": "Max. Anzahl Teilnehmende *",
        "create_mini_btn": "Mini-Aktivität erstellen",
        "max_participants_badge": "Max. {max} Teilnehmende",
        "open_mini_btn": "Mini-Aktivität öffnen",
        "delete_mini_btn": "Mini-Aktivität löschen",
        "remove_mini_confirm": "Diese Mini-Aktivität samt aller Notizen und Kassen-Einträge löschen? Koordinatorinnen können sie 1 Tag lang aus dem Papierkorb wiederherstellen.",
        "act_gallery_heading": "Fotogalerie der Aktivität",
        "no_act_photos": "In dieser Galerie wurden noch keine Fotos hochgeladen.",
        "add_gallery_photo_drawer": "Foto zur Galerie hinzufügen",
        "gal_photo_label": "Foto auswählen *",
        "gal_caption_label": "Kurze Bildunterschrift (optional)",
        "gal_caption_ph": "z. B. Zimtsterne erste Runde",
        "upload_gal_btn": "Foto hochladen",
        "remove_photo_confirm": "Dieses Foto wirklich aus der Galerie löschen?",
        # Mini-Activity Workspace (Notes + Budget Tracker)
        "back_activity": "← Zurück zu {name}",
        "starter_note_title": "Teilnehmende / Participants",
        "starter_note_body": "Teilnehmende: ",
        "mini_notes_heading": "Gemeinsame Notizen & Planung",
        "no_mini_notes": "Noch keine Notizen vorhanden.",
        "add_note_drawer": "Neue Notiz schreiben",
        "note_title_label": "Thema / Überschrift (optional)",
        "note_title_ph": "z. B. Treffpunkt & Uhrzeit, Zutatenliste, Vereinbarter Beitrag",
        "note_body_label": "Notiz *",
        "note_body_ph": "Details, Uhrzeiten, Zutaten oder Namen der Teilnehmenden eintragen...",
        "note_pin_label": "Notiz oben anpinnen",
        "post_note_btn": "Notiz veröffentlichen",
        "edit_note_btn": "Bearbeiten",
        "upvote_title": "Für diese Notiz stimmen",
        "remove_note_confirm": "Diese Notiz wirklich löschen?",
        # Mini-Activity Budget Tracker
        "tracker_heading": "Gemeinsame Kasse & Ausgaben-Tracker",
        "tracker_balance_title": "Aktueller Kassenstand",
        "tracker_contrib_lbl": "Beiträge",
        "tracker_paid_count": "{paid}/{total} bezahlt (je {rate})",
        "tracker_net_spent_lbl": "Netto ausgegeben",
        "tracker_net_sub": "Entnommen − Zurückgelegt",
        "tracker_carry_lbl": "Übertrag",
        "tracker_carry_sub": "Startguthaben",
        "tracker_settings_drawer": "Vereinbarten Beitrag & Startguthaben festlegen",
        "tracker_rate_label": "Beitrag pro Person (€)",
        "tracker_start_label": "Übertragenes Startguthaben (€)",
        "tracker_save_settings": "Kassen-Einstellungen speichern",
        "tracker_members_heading": "Beiträge der Teilnehmenden",
        "tracker_members_hint": "Klicke auf einen Namen, um Bezahlt / Offen umzuschalten.",
        "tracker_paid_badge": "✓ Bezahlt",
        "tracker_unpaid_badge": "+ {rate}",
        "tracker_paid_on": "{rate} bezahlt ({date})",
        "tracker_click_pay": "Klicken, um {rate} als bezahlt zu markieren",
        "tracker_add_member_ph": "Name hinzufügen...",
        "tracker_add_member_btn": "+ Person hinzufügen",
        "tracker_edit_members_btn": "Namen bearbeiten / entfernen",
        "tracker_log_drawer": "Ausgabe & Kassenbon eintragen",
        "tracker_log_date": "Datum (TT/MM/JJJJ) *",
        "tracker_log_person": "Name der Person *",
        "tracker_log_person_ph": "z. B. Nesila",
        "tracker_took_out": "Entnommen (€)",
        "tracker_put_back": "Zurückgelegt / Wechselgeld (€)",
        "tracker_fund_change": "Kassenänderung",
        "tracker_items_total": "Summe Einzelposten",
        "tracker_items_heading": "Aufschlüsselung der Einkäufe (optional)",
        "tracker_add_item_btn": "+ Artikel hinzufügen",
        "tracker_item_ph": "Artikel (z. B. Mehl, Butter, Zucker)",
        "tracker_receipts_label": "Kassenbon-Foto(s) (bis zu 4)",
        "tracker_save_log_btn": "Eintrag speichern & Kasse aktualisieren",
        "tracker_logs_heading": "Ausgaben- & Beleg-Verlauf",
        "tracker_no_logs": "Noch keine Ausgaben eingetragen.",
        "tracker_log_summary": "hat {out} entnommen, {back} zurückgelegt",
        "tracker_no_items_listed": "Keine Einzelposten angegeben",
        "tracker_expenses_prefix": "Einkäufe",
        "tracker_view_receipt": "Ansehen",
        "tracker_delete_log_confirm": "Diesen Eintrag wirklich löschen? Der Kassenstand wird automatisch neu berechnet.",
        "close_modal": "Schließen ✕",
        # House Duties & Passwords
        "remove_entry": "Eintrag entfernen",
        "no_duties": "Derzeit sind keine Hausdienste eingetragen.",
        "add_duty": "Dienst eintragen",
        "duty_label": "Dienst",
        "contact_label": "Ansprechperson und Kontaktweg",
        "save": "Save",
        "to": "bis",
        "guests": "Gäste",
        "change_resident_pw": "Hauszugang ändern",
        "change_dienstleiter_pw": "Dienstleiter-Passwort ändern",
        "new_shared_pw": "Neues gemeinsames Passwort",
        "change_logout_residents": "Ändern und Bewohnerinnen abmelden",
        "change_logout_dienstleiter": "Ändern und Dienstleiter abmelden",
        "your_pw": "Eigenes Passwort",
        "current_pw": "Bisheriges Passwort",
        "new_pw": "Neues Passwort",
        "change_pw": "Passwort ändern",
        "create_admin": "Verwaltungskonto anlegen",
        "account_name": "Kontoname",
        "initial_pw": "Startpasswort",
        "create_account": "Konto anlegen",
        "revoke_access": "Zugriff entziehen",
        "page_unavailable": "Page not available.",
        "photo_too_large": "Foto zu groß.",
        "login_failed": "Anmeldung fehlgeschlagen.",
        "back_residents": "Zurück zum Hauszugang",
        "back_dienstleiter": "Zurück zu Dienstleiter",
        "go_admin": "Zur Verwaltung",
        "check_input": "Eingaben prüfen.",
        "check_input_body": "Bitte fülle alle Pflichtfelder aus, wähle freie Nächte und halte Freitexte innerhalb der Grenzen.",
        "back_overview": "Zur Übersicht",
    },
}
TEXT["de"]["save"] = "Speichern"
TEXT["de"]["page_unavailable"] = "Seite nicht verfügbar."

TEXT["en"].update({
    "skip_to_content": "Skip to content",
    "install_title": "Install the app",
    "install_nav": "Install app",
    "install_lead": "Put the portal on your home screen: it then opens like an app, without the browser bar. No app store needed.",
    "install_qr_title": "Scan to open the portal",
    "install_btn": "Install now",
    "install_print": "Print QR poster",
    "install_done": "The app is installed. You can find it on your home screen.",
    "install_ios_steps": ["Open this page in Safari.", "Tap the Share button (square with arrow).", "Choose \u201cAdd to Home Screen\u201d, then \u201cAdd\u201d."],
    "install_android_steps": ["Open this page in Chrome.", "Tap \u201cInstall now\u201d above, or the menu \u22ee then \u201cInstall app\u201d / \u201cAdd to Home screen\u201d.", "Confirm with \u201cInstall\u201d."],
    "poster_title": "Laundry, exchange shelf, guest room & news on your phone",
    "poster_text": "Scan the code, sign in with the residents\u2019 password and add the portal to your home screen.",
    "usage_title": "Usage",
    "usage_hint": "Anonymous counts per month (no names), so you can see whether the portal is used.",
    "usage_empty": "No usage recorded yet.",
    "usage_login_residents": "Resident sign-ins",
    "usage_login_staff": "Staff sign-ins",
    "usage_laundry": "Laundry starts",
    "usage_shelf_add": "Shelf items added",
    "usage_shelf_taken": "Shelf items taken",
    "usage_guest_booking": "Guest room bookings",
    "usage_notes": "Notes & mini-activities",
    "nav_main": "Main navigation",
    "tab_home": "Home",
    "tab_laundry": "Laundry",
    "tab_shelf": "Shelf",
    "tab_activities": "Activities",
    "tab_more": "More",
    "home_right_now": "Right now",
    "home_all_sections": "All sections",
    "home_laundry_free": "{free} of {total} free",
    "home_news_none": "No announcements yet.",
    "home_shelf_latest": "Latest added",
    "note_actions": "Actions",
    "note_photos_label": "Photos (optional, up to 4)",
    "poll_label": "Poll (optional)",
    "poll_ph": "Saturday 2 pm\nSunday 4 pm",
    "poll_hint": "One answer per line (2 to 8). Everyone can tap all answers that suit them.",
    "poll_voters_one": "1 person voted",
    "poll_voters_many": "{n} people voted",
    "poll_multi": "tap all that suit you",
    "home_guest_requests_one": "1 request",
    "home_guest_requests_many": "{n} requests",
    "home_shelf_empty": "The shelf is empty.",
    "recent_taken_title": "Recently taken ({n})",
    "recent_taken_hint": "Taken items stay here for 15 minutes, so a mistaken click can be undone.",
    "taken_left": "{mins} min left to undo",
    "put_back_btn": "Put back on shelf",
    "taken_notice": "This item was marked as taken. If that was a mistake, put it back.",
    "quick_start": "Start now for",
    "custom_start": "Other start time or length",
    "check_input_field": "Please check: {fields}.",
    "check_input_conflict": "Those nights are no longer free. Go back and choose other dates.",
    "back_to_form": "Back to the form",
    "too_many_logins": "Too many failed logins. Try again in {mins} minute(s).",
    "server_error": "Something went wrong.",
    "server_error_body": "The action could not be completed. Go back and try again; if it keeps happening, tell the Administration.",
})
TEXT["de"].update({
    "skip_to_content": "Zum Inhalt springen",
    "install_title": "App installieren",
    "install_nav": "App installieren",
    "install_lead": "Lege das Portal auf deinen Startbildschirm: Es öffnet sich dann wie eine App, ohne Browserleiste. Kein App Store nötig.",
    "install_qr_title": "Scannen, um das Portal zu öffnen",
    "install_btn": "Jetzt installieren",
    "install_print": "QR-Poster drucken",
    "install_done": "Die App ist installiert. Du findest sie auf deinem Startbildschirm.",
    "install_ios_steps": ["Öffne diese Seite in Safari.", "Tippe auf Teilen (Quadrat mit Pfeil).", "Wähle \u201eZum Home-Bildschirm\u201c und dann \u201eHinzufügen\u201c."],
    "install_android_steps": ["Öffne diese Seite in Chrome.", "Tippe oben auf \u201eJetzt installieren\u201c oder im Menü \u22ee auf \u201eApp installieren\u201c / \u201eZum Startbildschirm hinzufügen\u201c.", "Mit \u201eInstallieren\u201c bestätigen."],
    "poster_title": "Waschmaschinen, Tauschschrank, Gästezimmer & Infos auf dem Handy",
    "poster_text": "Code scannen, mit dem Bewohner-Passwort anmelden und das Portal auf den Startbildschirm legen.",
    "usage_title": "Nutzung",
    "usage_hint": "Anonyme Zahlen pro Monat (keine Namen), damit ihr seht, ob das Portal genutzt wird.",
    "usage_empty": "Noch keine Nutzung erfasst.",
    "usage_login_residents": "Anmeldungen Bewohner",
    "usage_login_staff": "Anmeldungen Dienst/Verwaltung",
    "usage_laundry": "Waschgänge gestartet",
    "usage_shelf_add": "Gegenstände eingestellt",
    "usage_shelf_taken": "Gegenstände mitgenommen",
    "usage_guest_booking": "Gästezimmer-Buchungen",
    "usage_notes": "Notizen & Mini-Aktivitäten",
    "nav_main": "Hauptmenü",
    "tab_home": "Start",
    "tab_laundry": "Waschen",
    "tab_shelf": "Schrank",
    "tab_activities": "Aktivitäten",
    "tab_more": "Mehr",
    "home_right_now": "Gerade jetzt",
    "home_all_sections": "Alle Bereiche",
    "home_laundry_free": "{free} von {total} frei",
    "home_news_none": "Noch keine Mitteilungen.",
    "home_shelf_latest": "Zuletzt hinzugefügt",
    "note_actions": "Aktionen",
    "note_photos_label": "Fotos (optional, bis zu 4)",
    "poll_label": "Umfrage (optional)",
    "poll_ph": "Samstag 14 Uhr\nSonntag 16 Uhr",
    "poll_hint": "Eine Antwort pro Zeile (2 bis 8). Alle können jede Antwort antippen, die passt.",
    "poll_voters_one": "1 Person hat abgestimmt",
    "poll_voters_many": "{n} Personen haben abgestimmt",
    "poll_multi": "Mehrfachauswahl möglich",
    "home_guest_requests_one": "1 Anfrage",
    "home_guest_requests_many": "{n} Anfragen",
    "home_shelf_empty": "Der Schrank ist leer.",
    "recent_taken_title": "Kürzlich mitgenommen ({n})",
    "recent_taken_hint": "Mitgenommene Gegenstände bleiben 15 Minuten hier, damit ein versehentlicher Klick rückgängig gemacht werden kann.",
    "taken_left": "Noch {mins} Min. rückgängig machbar",
    "put_back_btn": "Zurück in den Schrank",
    "taken_notice": "Dieser Gegenstand wurde als mitgenommen markiert. Falls das ein Versehen war, lege ihn zurück.",
    "quick_start": "Jetzt starten für",
    "custom_start": "Andere Startzeit oder Dauer",
    "check_input_field": "Bitte prüfen: {fields}.",
    "check_input_conflict": "Diese Nächte sind nicht mehr frei. Geh zurück und wähle andere Termine.",
    "back_to_form": "Zurück zum Formular",
    "too_many_logins": "Zu viele fehlgeschlagene Anmeldungen. Versuche es in {mins} Minute(n) erneut.",
    "server_error": "Etwas ist schiefgelaufen.",
    "server_error_body": "Die Aktion konnte nicht abgeschlossen werden. Geh zurück und versuche es erneut; wenn es weiter passiert, melde es der Verwaltung.",
})


def get_setting_pair(key):
    row = db.execute("SELECT en, de FROM settings WHERE key=?", (key,)).fetchone()
    if row:
        return row["en"], row["de"]
    return DEFAULT_SETTINGS.get(key, ("", ""))


def get_setting(key, lang):
    en_v, de_v = get_setting_pair(key)
    return de_v if lang == "de" else en_v


def get_shelf_max_days():
    en_v, _ = get_setting_pair("shelf_max_days")
    try:
        return max(1, int(en_v))
    except ValueError:
        return 60


def get_laundry_grace_mins():
    en_v, _ = get_setting_pair("laundry_grace_mins")
    try:
        return max(1, min(120, int(en_v)))
    except ValueError:
        return 10


def machine_title(m, lang):
    t = TEXT[lang]
    kind_lbl = t["machine_dryer"] if m["kind"] == "dryer" else t["machine_washer"]
    return f"{m['name']} ({kind_lbl})"


def machine_svg(kind):
    if kind == "dryer":
        return (
            '<svg class="machine-icon" viewBox="0 0 80 80" aria-hidden="true">'
            '<rect x="14" y="10" width="52" height="60" rx="8" fill="#ffffff" stroke="#000000" stroke-width="3.5"/>'
            '<line x1="14" y1="24" x2="66" y2="24" stroke="#000000" stroke-width="3"/>'
            '<circle cx="24" cy="17" r="2.5" fill="#000000"/><circle cx="32" cy="17" r="2.5" fill="#000000"/>'
            '<rect x="46" y="14.5" width="12" height="5" rx="2" fill="#ff4d8d"/>'
            '<circle cx="40" cy="47" r="16" fill="#ffe6f0" stroke="#000000" stroke-width="3.5"/>'
            '<path d="M33 43 Q37 39 40 43 T47 43 M33 51 Q37 47 40 51 T47 51" fill="none" stroke="#ff4d8d" stroke-width="2.5" stroke-linecap="round"/>'
            '</svg>'
        )
    return (
        '<svg class="machine-icon" viewBox="0 0 80 80" aria-hidden="true">'
        '<rect x="14" y="10" width="52" height="60" rx="8" fill="#ffffff" stroke="#000000" stroke-width="3.5"/>'
        '<line x1="14" y1="24" x2="66" y2="24" stroke="#000000" stroke-width="3"/>'
        '<circle cx="24" cy="17" r="2.5" fill="#000000"/><circle cx="32" cy="17" r="2.5" fill="#000000"/>'
        '<rect x="46" y="14.5" width="12" height="5" rx="2" fill="#ff4d8d"/>'
        '<circle cx="40" cy="47" r="16" fill="#e5faff" stroke="#000000" stroke-width="3.5"/>'
        '<path d="M26 48 Q33 43 40 48 T54 48 A14 14 0 0 1 26 48 Z" fill="#00d0ff" opacity="0.65"/>'
        '</svg>'
    )


def fmt_clock(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def sync_machines():
    now = int(time.time())
    grace_secs = get_laundry_grace_mins() * 60
    rows = list(db.execute("SELECT * FROM machines"))
    for m in rows:
        if m["status"] == "occupied" and now >= (m["end_ts"] or 0):
            if m["reserved"]:
                pend_end = (m["end_ts"] or now) + grace_secs
                if now >= pend_end:
                    db.execute("UPDATE machines SET status='free', start_ts=0, end_ts=0, reserved=0, pending_until=0 WHERE id=?", (m["id"],))
                else:
                    db.execute("UPDATE machines SET status='pending', start_ts=0, end_ts=0, reserved=0, pending_until=? WHERE id=?", (pend_end, m["id"]))
            else:
                db.execute("UPDATE machines SET status='free', start_ts=0, end_ts=0, reserved=0, pending_until=0 WHERE id=?", (m["id"],))
        elif m["status"] == "pending" and now >= (m["pending_until"] or 0):
            db.execute("UPDATE machines SET status='free', start_ts=0, end_ts=0, reserved=0, pending_until=0 WHERE id=?", (m["id"],))


URL_RE = re.compile(r"(https?://[^\s<>\"']+|www\.[^\s<>\"']+\.[^\s<>\"']+)", re.I)


def linkify(raw):
    """Escape text and turn web addresses into links (new tab). Long addresses are shortened on screen."""
    out, last = [], 0
    for m in URL_RE.finditer(raw or ""):
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:!?)]}\u201c\u201d\u2019":
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break
            trail = url[-1] + trail
            url = url[:-1]
        if len(url) < 5:
            continue
        href = url if url.lower().startswith("http") else "https://" + url
        shown = re.sub(r"^https?://(www\.)?", "", url, flags=re.I)
        if len(shown) > 42:
            shown = shown[:40] + "\u2026"
        out.append(esc(raw[last:m.start()]))
        out.append(f'<a class="text-link" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow">{esc(shown)}</a>{esc(trail)}')
        last = m.start() + len(m.group(0))
    out.append(esc((raw or "")[last:]))
    return "".join(out)


NOTE_PHOTO_MAX = 4


def _jpeg(raw, limit):
    if not raw or len(raw) > limit:
        return None
    try:
        data = base64.b64decode(raw, validate=True)
    except ValueError:
        return None
    return data if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9") else None


def parse_note_photos(data):
    """Photos attached to a new note: up to 4 JPEGs (already shrunk on the phone), each with an optional small copy."""
    photos, thumbs = data.get("photos", []), data.get("thumbs", [])
    if len(photos) > NOTE_PHOTO_MAX:
        raise ValueError("photos")
    out = []
    for i, raw in enumerate(photos):
        image = _jpeg(raw, 3000000)
        if image is None:
            raise ValueError("photos")
        out.append((image, _jpeg(thumbs[i], 800000) if i < len(thumbs) else None))
    return out


def save_note_photos(kind, note_id, photos):
    for image, thumb in photos:
        db.execute("INSERT INTO note_photos(kind, note_id, image, thumb, created_at) VALUES (?,?,?,?,?)",
                   (kind, note_id, image, thumb, int(time.time())))


def note_photos_html(kind, note_id):
    ids = [r[0] for r in db.execute("SELECT id FROM note_photos WHERE kind=? AND note_id=? ORDER BY id", (kind, note_id))]
    if not ids:
        return ""
    cells = "".join(f'<a class="note-photo" href="/note-foto/{i}"><img src="/note-foto/{i}?t=1" alt="" loading="lazy" decoding="async"></a>'
                    for i in ids)
    return f'<div class="note-photos n{len(ids)}">{cells}</div>'


def upvoted_ids(kind, voter):
    """Notes this phone/browser has upvoted (kind 'up-mini' or 'up-ann'), stored like poll votes."""
    if not voter:
        return set()
    return {r[0] for r in db.execute("SELECT note_id FROM poll_votes WHERE kind=? AND voter=?", (kind, voter))}


def toggle_upvote(kind, note_id, voter):
    """Add or take back this device's upvote. Returns +1 or -1 for the note's counter."""
    key = (kind, note_id, 0, voter)
    if db.execute("SELECT 1 FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key).fetchone():
        db.execute("DELETE FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key)
        return -1
    db.execute("INSERT INTO poll_votes(kind, note_id, opt, voter) VALUES (?,?,?,?)", key)
    return 1


POLL_MAX_OPTIONS = 8


def parse_poll(raw):
    """Poll options from the 'one answer per line' box: 2 to 8 distinct lines, or none at all."""
    opts = []
    for line in (raw or "").splitlines():
        line = line.strip().lstrip("-*\u2022 ").strip()
        if line and line.lower() not in (o.lower() for o in opts):
            opts.append(line[:80])
    if not opts:
        return ""
    if len(opts) < 2 or len(opts) > POLL_MAX_OPTIONS:
        raise ValueError("poll")
    return json.dumps(opts, ensure_ascii=False)


def signup_html(kind, row, t, voter):
    """Eintragliste: Name | answer, '+ Eintragen', own lines editable with one tap, printable."""
    label = row["signup"] if "signup" in row.keys() else ""
    if not label:
        return ""
    rows = list(db.execute("SELECT * FROM signup_entries WHERE kind=? AND note_id=? ORDER BY id", (kind, row["id"])))
    hidden = f'<input type="hidden" name="kind" value="{kind}"><input type="hidden" name="note_id" value="{row["id"]}">'

    def fields(name="", answer=""):
        return (f'<input name="name" maxlength="40" required value="{esc(name)}" placeholder="{esc(t["su_name"])}" aria-label="{esc(t["su_name"])}">'
                f'<input name="answer" maxlength="120" value="{esc(answer)}" placeholder="{esc(label)}" aria-label="{esc(label)}">')
    trs = ""
    for e in rows:
        own = bool(voter) and e["owner"] == voter
        ask = "" if own else f'onsubmit="return confirm({esc(json.dumps(t["su_not_yours"]))})"'
        edit = (f'<details class="su-edit"><summary aria-label="{esc(t["edit_note_btn"])}" title="{esc(t["edit_note_btn"])}">✎</summary>'
                + form("signup-save", hidden + f'<input type="hidden" name="id" value="{e["id"]}">' + fields(e["name"], e["answer"])
                       + button(t["save"], "btn-sm"), extra=ask + ' class="su-form"')
                + form("signup-delete", hidden + f'<input type="hidden" name="id" value="{e["id"]}">' + button(t["remove"], "btn-secondary btn-sm su-del"),
                       extra=ask)
                + "</details>")
        trs += (f'<tr class="{"mine" if own else ""}"><td>{esc(e["name"])}</td><td>{linkify(e["answer"])}</td><td class="su-tools">{edit}</td></tr>')
    table = (f'<table class="su-table"><thead><tr><th>{esc(t["su_name"])}</th><th>{esc(label)}</th><th></th></tr></thead>'
             f'<tbody>{trs}</tbody></table>') if trs else ""
    add = (f'<details class="su-add"><summary>+ {esc(t["su_add"])}</summary>'
           + form("signup-save", hidden + fields() + button(t["su_add"], "btn-sm"), extra='class="su-form"') + "</details>")
    printable = f'<a class="su-print" href="/liste/{kind}/{row["id"]}">{esc(t["su_print"])}</a>' if rows else ""
    return f'<div class="signup">{table}<div class="su-bar">{add}{printable}</div></div>'


def poll_html(kind, row, t, voter, mini_id=None):
    try:
        opts = json.loads(row["poll"] or "[]")
    except (ValueError, TypeError, IndexError, KeyError):
        return ""
    if not opts:
        return ""
    counts = [0] * len(opts)
    mine = set()
    voters = set()
    for r in db.execute("SELECT opt, voter FROM poll_votes WHERE kind=? AND note_id=?", (kind, row["id"])):
        if 0 <= r["opt"] < len(opts):
            counts[r["opt"]] += 1
            voters.add(r["voter"])
            if voter and r["voter"] == voter:
                mine.add(r["opt"])
    top = max(counts) or 1
    hidden = f'<input type="hidden" name="kind" value="{kind}"><input type="hidden" name="id" value="{row["id"]}">'
    if mini_id is not None:
        hidden += f'<input type="hidden" name="mini_id" value="{mini_id}">'
    items = ""
    for i, label in enumerate(opts):
        chosen = i in mine
        lead = " lead" if counts[i] and counts[i] == max(counts) else ""
        items += form("poll-vote", hidden + f'<input type="hidden" name="opt" value="{i}">'
                      f'<button class="poll-option{lead}" aria-pressed="{str(chosen).lower()}" style="--p:{round(100 * counts[i] / top)}%">'
                      f'<span class="poll-check" aria-hidden="true"></span><span class="poll-label">{esc(label)}</span>'
                      f'<span class="poll-count">{counts[i]}</span></button>')
    n = len(voters)
    summary = t["poll_voters_one"] if n == 1 else t["poll_voters_many"].format(n=n)
    return (f'<div class="poll">{items}<p class="poll-meta">{esc(summary)} · {esc(t["poll_multi"])}</p></div>')


def render_message_html(raw):
    lines = [ln.rstrip() for ln in (raw or "").splitlines()]
    out = []
    in_list = False
    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        if stripped.startswith(("- ", "* ", "• ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{linkify(stripped[2:].strip())}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<p>{linkify(stripped)}</p>")
    if in_list:
        out.append("</ul>")
    return "".join(out)


def message_block(key, lang, can_edit, next_path, wrapper_cls=""):
    t = TEXT[lang]
    en_v, de_v = get_setting_pair(key)
    active_txt = de_v if lang == "de" else en_v
    rendered = render_message_html(active_txt)
    if not rendered and not can_edit:
        return ""
    editor = ""
    if can_edit:
        editor = (
            f'<details class="inline-edit">'
            + icon_control("edit", t["edit_msg_btn"], tag="summary")
            + form(
                "save-setting",
                f'<input type="hidden" name="key" value="{esc(key)}">'
                f'<input type="hidden" name="next" value="{esc(next_path)}">'
                f'<label>{esc(t["msg_en_label"])}<textarea name="en" rows="3" maxlength="2000">{esc(en_v)}</textarea></label>'
                f'<label>{esc(t["msg_de_label"])}<textarea name="de" rows="3" maxlength="2000">{esc(de_v)}</textarea></label>'
                f'<small class="edit-hint">{esc(t["msg_bullet_hint"])}</small>'
                + button(t["save"]),
                extra='class="inline-edit-form"',
            )
            + "</details>"
        )
    if wrapper_cls:
        return f'<div class="{wrapper_cls}">{rendered}{editor}</div>'
    return f'<div class="editable-msg">{rendered}{editor}</div>'


def get_tags_map():
    rows = db.execute("SELECT key, en, de FROM tags ORDER BY rowid ASC").fetchall()
    return {r["key"]: (r["en"], r["de"]) for r in rows}


def tag_label(key, lang, tags_map):
    pair = tags_map.get(key)
    if not pair:
        return key
    return pair[1] if lang == "de" else pair[0]


def parse_tags(raw, tags_map):
    return [k for k in (raw or "").split(",") if k in tags_map]


def tag_pills_html(raw, lang, tags_map):
    keys = parse_tags(raw, tags_map)
    if not keys:
        return ""
    return '<div class="tag-list">' + "".join(
        f'<span class="tag-pill">{esc(tag_label(k, lang, tags_map))}</span>' for k in keys
    ) + "</div>"


def fmt_eur(amount):
    val = float(amount)
    return f"{int(val)} €" if val.is_integer() else f"{val:.2f} €"

def fmt_date(val):
    if not val:
        return ""
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val).strftime("%d.%m.%Y")
    s = str(val).strip()[:10]
    parts = s.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return f"{parts[2]}.{parts[1]}.{parts[0]}"
    return s


def parse_eur(raw):
    cleaned = str(raw or "").replace("€", "").strip().replace(",", ".")
    if not cleaned:
        return 0.0
    val = float(cleaned)
    if val < 0 or val > 100000:
        raise ValueError()
    return round(val, 2)


def fmt_money(amount, signed=False):
    val = round(float(amount or 0), 2)
    prefix = "+" if signed and val > 0 else ("-" if val < 0 else "")
    return f"{prefix}{abs(val):.2f} €".replace(".", ",")


def room_subtitle(room, lang):
    guests_word = "guests" if lang == "en" else "Gäste"
    night_word = "/night" if lang == "en" else "/Nacht"
    return f"Max. {room['max_guests']} {guests_word} · {fmt_eur(room['price'])}{night_word}"


def cleanup_expired_bookings():
    today_iso = date.today().isoformat()
    if db.in_transaction:
        db.execute("DELETE FROM bookings WHERE departure IS NOT NULL AND departure != '' AND departure < ?", (today_iso,))
    else:
        with db:
            db.execute("DELETE FROM bookings WHERE departure IS NOT NULL AND departure != '' AND departure < ?", (today_iso,))

def room_has_conflict(room_id, arrival, departure):
    cleanup_expired_bookings()
    rows = db.execute(
        "SELECT arrival, departure FROM bookings WHERE room_id=? AND status IN ('pending', 'approved')",
        (room_id,),
    ).fetchall()
    for r in rows:
        try:
            a = date.fromisoformat(r["arrival"])
            d = date.fromisoformat(r["departure"])
            if a < departure and d > arrival:
                return True
        except ValueError:
            continue
    return False


def delete_mini_cascade(mini_id):
    log_ids = [r[0] for r in db.execute("SELECT id FROM mini_logs WHERE mini_id=?", (mini_id,))]
    for lid in log_ids:
        db.execute("DELETE FROM mini_log_photos WHERE log_id=?", (lid,))
    db.execute("DELETE FROM mini_logs WHERE mini_id=?", (mini_id,))
    db.execute("DELETE FROM mini_members WHERE mini_id=?", (mini_id,))
    db.execute("DELETE FROM poll_votes WHERE kind IN ('mini','up-mini') AND note_id IN (SELECT id FROM mini_notes WHERE mini_id=?)", (mini_id,))
    db.execute("DELETE FROM note_photos WHERE kind='mini' AND note_id IN (SELECT id FROM mini_notes WHERE mini_id=?)", (mini_id,))
    db.execute("DELETE FROM signup_entries WHERE kind='mini' AND note_id IN (SELECT id FROM mini_notes WHERE mini_id=?)", (mini_id,))
    db.execute("DELETE FROM mini_notes WHERE mini_id=?", (mini_id,))
    db.execute("DELETE FROM mini_activities WHERE id=?", (mini_id,))


def delete_activity_cascade(act_id):
    mini_ids = [r[0] for r in db.execute("SELECT id FROM mini_activities WHERE activity_id=?", (act_id,))]
    for mid in mini_ids:
        delete_mini_cascade(mid)
    db.execute("DELETE FROM activity_photos WHERE activity_id=?", (act_id,))
    db.execute("DELETE FROM activities WHERE id=?", (act_id,))


def esc(s):
    return escape(str(s), quote=True)


def field(label, key, kind="text", extra=""):
    return f'<label>{label}<input type="{kind}" name="{key}" required {extra}></label>'


def button(label, cls=""):
    c = f' class="{cls}"' if cls else ""
    return f"<button{c}>{label}</button>"


def form(action, body, extra=""):
    return f'<form method="post" action="/{action}" {extra}>{body}</form>'


ICON_PATHS = {
    "edit": "M4 16 16 4l4 4L8 20l-5 1z M13 7l4 4",
    "trash": "M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7",
    "pin": "M9 3h9l-2 6 3 4-6 1-6 7 3-9-4-3 4-1z",
    "vote": "M4 18 12 5l8 13z",
}


def icon_control(kind, label, *, tag="button", attrs="", count=None, pressed=None):
    label = esc(label)
    state = "" if pressed is None else f' aria-pressed="{str(bool(pressed)).lower()}"'
    number = "" if count is None else f'<span>{int(count)}</span>'
    return (f'<{tag} class="micro-action {kind}" aria-label="{label}" title="{label}" {attrs}{state}>'
            f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICON_PATHS[kind]}"/></svg>'
            f'{number}</{tag}>')


def note_card(row, t, voted, *, mini_id=None, manage=True, voter="", extra=""):
    mini = mini_id is not None
    prefix = "mini-note" if mini else "announcement"
    key = row["id"]
    fields = f'<input type="hidden" name="id" value="{key}">'
    if mini:
        fields += f'<input type="hidden" name="mini_id" value="{mini_id}">'
    actions = form(prefix + "-vote", fields + icon_control("vote", t["upvote_title"], count=row["votes"], pressed=voted))
    editor = ""
    pinned = bool(row["pinned"])
    if manage:
        editor_id = f"edit-{prefix}-{key}"
        actions += icon_control("edit", t["edit_note_btn"], attrs=f'type="button" popovertarget="{editor_id}"')
        required_title = "" if mini else "required"
        edit_fields = (
            f'<label>{esc(t["note_title_label"] if mini else t["ann_title_label"])}'
            f'<input name="title" maxlength="120" value="{esc(row["title"] or "")}" {required_title}></label>'
            f'<label>{esc(t["note_body_label"] if mini else t["ann_body_label"])}'
            f'<textarea name="body" maxlength="2000" required>{esc(row["body"])}</textarea></label>'
        )
        editor = (f'<div popover id="{editor_id}" class="note-editor">'
                  + form(prefix + "-edit", fields + edit_fields + button(t["save_changes"]))
                  + f'<button type="button" popovertarget="{editor_id}" popovertargetaction="hide">{esc(t["close_modal"])}</button></div>')
        actions += form("mini-note-pin" if mini else "toggle-pin-announcement",
                        fields + icon_control("pin", t["unpin_btn"] if pinned else t["pin_btn"], pressed=pinned))
        confirm = esc(json.dumps(t["remove_note_confirm" if mini else "remove_ann_confirm"]))
        actions += form("mini-note-delete" if mini else "remove-announcement", fields + icon_control("trash", t["remove"]),
                        extra=f'onsubmit="return confirm({confirm})"')
    stamp = datetime.fromtimestamp(row["created_at"] or time.time()).strftime("%d.%m.%Y")
    badge = f'<span class="ann-pin-badge">{esc(t["pinned_badge"])}</span>' if pinned else ""
    votes = int(row["votes"] or 0)
    tally = (f'<span class="note-votes{" voted" if voted else ""}" title="{esc(t["upvote_title"])}">'
             f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICON_PATHS["vote"]}"/></svg>{votes}</span>') if votes else ""
    title = f'<h3>{esc(row["title"])}</h3>' if row["title"] else ""
    menu = (f'<details class="note-menu"><summary aria-label="{esc(t["note_actions"])}" title="{esc(t["note_actions"])}">'
            f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12h.01 M12 12h.01 M19 12h.01"/></svg></summary>'
            f'<div class="note-tools">{actions}</div></details>')
    poll = poll_html("mini" if mini else "ann", row, t, voter, mini_id) + signup_html("mini" if mini else "ann", row, t, voter)
    return (f'<article class="ann-card{" pinned" if pinned else ""}" id="note-{"mini" if mini else "ann"}-{key}">'
            f'<div class="ann-meta">{badge}<small>{stamp}</small>{tally}</div>'
            f'{menu}{title}' + (f'<p class="ann-body">{linkify(row["body"])}</p>' if (row["body"] or "").strip() else "")
            + f'{note_photos_html("mini" if mini else "ann", key)}{poll}{extra}{editor}</article>')


def panel(title, body, cls=""):
    c = f' class="{cls}"' if cls else ""
    return f"<section{c}><h2>{title}</h2>{body}</section>"


FIELD_LABELS = {
    "name": ("Name", "Name"),
    "arrival": ("Check-in date", "Anreisedatum"),
    "departure": ("Check-out date", "Abreisedatum"),
    "guests": ("Number of guests", "Anzahl Gäste"),
    "title": ("Title", "Titel"),
    "body": ("Text", "Text"),
    "password": ("Password", "Passwort"),
    "old": ("Current password", "Aktuelles Passwort"),
    "start_time": ("Start time", "Startzeit"),
    "hours": ("Duration", "Dauer"),
    "minutes": ("Duration", "Dauer"),
    "image": ("Photo", "Foto"),
    "price": ("Price", "Preis"),
    "max_guests": ("Maximum guests", "Maximale Gästezahl"),
    "floor": ("Room name", "Zimmername"),
    "duty": ("Duty", "Dienst"),
    "contact": ("Contact", "Kontakt"),
    "person": ("Person", "Person"),
    "log_date": ("Date", "Datum"),
    "max_participants": ("Maximum participants", "Maximale Teilnehmerzahl"),
    "en": ("English text", "Englischer Text"),
    "de": ("German text", "Deutscher Text"),
    "filename": ("File", "Datei"),
    "poll": ("Poll answers: 2 to 8 lines", "Umfrage-Antworten: 2 bis 8 Zeilen"),
    "photos": ("Photos: up to 4 (JPEG, PNG or WebP)", "Fotos: höchstens 4 (JPEG, PNG oder WebP)"),
    "names": ("Rooms: every line filled, no name twice", "Zimmer: jede Zeile ausfüllen, kein Name doppelt"),
    "start": ("Start week", "Startwoche"),
    "days": ("Days", "Tage"),
    "swap_two": ("For a swap, tap days of exactly two different rooms", "Für einen Tausch Tage von genau zwei verschiedenen Zimmern antippen"),
    "cover_same": ("Choose only days that do not already belong to that room", "Nur Tage wählen, die nicht schon zu diesem Zimmer gehören"),
    "pin": ("PIN: 4 digits", "PIN: 4 Ziffern"),
    "pin_old": ("The current PIN is not correct", "Der bisherige PIN stimmt nicht"),
    "pin_wrong": ("The PIN is not correct", "Der PIN stimmt nicht"),
    "event_date": ("Date / time", "Datum / Uhrzeit"),
    "slots": ("Time slots: days, from/to time and length", "Zeitslots: Tage, Uhrzeit von/bis und Länge"),
    "slot_room_missing": ("Room number", "Zimmernummer"),
    "slot_taken": ("This slot was just taken by someone else. Please choose another one",
                   "Dieser Termin wurde gerade von jemand anderem genommen. Bitte wähle einen anderen"),
    "slot_room": ("This room already has a slot. Change it from the phone that took it, or ask the administration",
                  "Dieses Zimmer hat schon einen Termin. Ändere ihn auf dem Handy, mit dem er genommen wurde, oder frag die Verwaltung"),
    "slot_room_wrong": ("The room number does not match this slot", "Die Zimmernummer passt nicht zu diesem Termin"),
    "msg_limit": ("Too many messages from this phone today. Please try again tomorrow",
                  "Heute wurden von diesem Handy schon zu viele Nachrichten gesendet. Bitte morgen noch einmal"),
}

NAV_ITEMS = [
    ("home", "/", "overview"),
    ("rules", "/regeln", "rules_nav"),
    ("guest", "/gast", "guest_room"),
    ("duties", "/dienste", "house_duties"),
    ("activities", "/aktivitaeten", "activities_nav"),
    ("laundry", "/wasch", "laundry"),
    ("shelf", "/objekte", "shelf"),
    ("floors", "/etagen", "floors_nav"),
    ("message", "/nachricht", "msg_nav"),
]
SECTION_PREFIXES = (
    ("/regeln", "rules"), ("/gast", "guest"), ("/danke", "guest"), ("/dienste", "duties"),
    ("/aktivitaeten", "activities"), ("/mini", "activities"), ("/wasch", "laundry"),
    ("/objekte", "shelf"), ("/admin", "admin"), ("/etagen", "floors"), ("/nachricht", "message"),
)
TAB_ICONS = {
    "home": "M3 11.5 12 4l9 7.5 M5.5 10v10h13V10 M10 20v-5.5h4V20",
    "laundry": "M6 3h12a1.5 1.5 0 0 1 1.5 1.5v15A1.5 1.5 0 0 1 18 21H6a1.5 1.5 0 0 1-1.5-1.5v-15A1.5 1.5 0 0 1 6 3z M4.5 8h15 M12 18a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M8 5.5h.01 M11 5.5h.01",
    "shelf": "M4 4.5h16v15H4z M4 12h16 M9 8.2h6 M9 15.8h6",
    "activities": "M4.5 5.5h15v14h-15z M4.5 10h15 M8.5 3.5v4 M15.5 3.5v4 M9 14h.01 M12 14h.01 M15 14h.01",
    "more": "M5.5 12h.01 M12 12h.01 M18.5 12h.01",
    "guest": "M3 19V6 M3 15h18v4 M21 15v-3.5a2.5 2.5 0 0 0-2.5-2.5H11v6 M6.5 12.5a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6z",
    "duties": "M9 5h11 M9 12h11 M9 19h11 M3.5 5l1.2 1.2L7 4 M3.5 12l1.2 1.2L7 11 M3.5 19l1.2 1.2L7 18",
    "rules": "M4 10v4 M4 10l12-5v14L4 14 M16 9.5a3 3 0 0 1 0 5 M7 14.5l1.2 5h3l-1-4.2",
    "message": "M4 5h16v11H9l-5 4z M8 9.5h8 M8 12.5h5",
    "floors": "M4 21V4.5h10V21 M14 9h6v12 M2.5 21h19 M7 8h.01 M10.5 8h.01 M7 11.5h.01 M10.5 11.5h.01 M7 15h.01 M10.5 15h.01 M17 13h.01 M17 16.5h.01",
    "admin": "M12 3l7.5 3v5.5c0 4.6-3.2 8.3-7.5 9.5-4.3-1.2-7.5-4.9-7.5-9.5V6z M9.5 12l1.8 1.8 3.4-3.6",
}
CHEVRON = '<svg class="chev" aria-hidden="true" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>'


def nav_section(path):
    if path == "/":
        return "home"
    for prefix, key in SECTION_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return key
    return ""


def _link(url, label, active, cls=""):
    cur = ' aria-current="page"' if active else ""
    klass = (cls + (" active" if active else "")).strip()
    attr = ' class="%s"' % klass if klass else ""
    return '<a href="%s"%s%s>%s</a>' % (url, attr, cur, esc(label))


def site_nav(t, section, show_admin):
    items = list(NAV_ITEMS) + ([("admin", "/admin", "admin_settings")] if show_admin else [])
    links = "".join(_link(url, t[label], key == section) for key, url, label in items)
    return '<nav class="site-nav" aria-label="%s">%s</nav>' % (esc(t["nav_main"]), links)


def tab_bar(t, section, show_admin):
    cells = ""
    for key, url, label in (("home", "/", "tab_home"), ("laundry", "/wasch", "tab_laundry"),
                            ("shelf", "/objekte", "tab_shelf"), ("activities", "/aktivitaeten", "tab_activities")):
        cur = ' aria-current="page"' if key == section else ""
        cells += ('<a class="tab tab-%s" href="%s"%s><svg aria-hidden="true" viewBox="0 0 24 24"><path d="%s"/></svg>'
                  '<span>%s</span></a>' % (key, url, cur, TAB_ICONS[key], esc(t[label])))
    more = [("floors", "/etagen", "floors_nav"), ("rules", "/regeln", "rules_nav"), ("guest", "/gast", "guest_room"),
            ("duties", "/dienste", "house_duties")]
    if show_admin:
        more.append(("admin", "/admin", "admin_settings"))
    more.append(("message", "/nachricht", "msg_nav"))
    more.append(("install", "/app", "install_nav"))
    sheet = "".join(_link(url, t[label], key == section) for key, url, label in more)
    active = " active" if section in ("floors", "rules", "guest", "duties", "admin", "message") else ""
    cells += ('<details class="more-menu%s"><summary class="tab tab-more"><svg aria-hidden="true" viewBox="0 0 24 24">'
              '<path d="%s"/></svg><span>%s</span></summary><div class="more-sheet">%s</div></details>'
              % (active, TAB_ICONS["more"], esc(t["tab_more"]), sheet))
    return '<div class="tabbar" role="navigation" aria-label="%s">%s</div>' % (esc(t["nav_main"]), cells)


def asset_url(name):
    try:
        version = "%x" % (STATIC / name).stat().st_mtime_ns
    except OSError:
        version = "0"
    return "/static/%s?v=%s" % (name, version)


def asset_script(name):
    return '<script src="%s"></script>' % asset_url(name)


def fmt_dur(minutes, t):
    h, m = divmod(int(minutes), 60)
    if h and m:
        return "%d %s %d" % (h, t["hours_short"], m)
    if h:
        return "%d %s" % (h, t["hours_short"])
    return "%d %s" % (m, t["mins_short"])


def purge_taken_items():
    """Items marked as taken stay recoverable for 15 minutes, then they are removed for good."""
    db.execute("DELETE FROM items WHERE taken_at > 0 AND taken_at < ?", (int(time.time()) - TAKEN_GRACE_SECS,))


def taken_items_html(t):
    now = int(time.time())
    rows = list(db.execute("SELECT id, title, taken_at FROM items WHERE taken_at > ? ORDER BY taken_at DESC",
                           (now - TAKEN_GRACE_SECS,)))
    if not rows:
        return ""
    out = ""
    for r in rows:
        left = max(1, -(-(r["taken_at"] + TAKEN_GRACE_SECS - now) // 60))
        when = t["taken_left"].format(mins=left)
        out += (
            f'<li><img src="/foto/{r["id"]}?t=1" alt="" loading="lazy" decoding="async">'
            f'<span class="taken-title"><strong>{esc(r["title"])}</strong><span class="taken-when">{esc(when)}</span></span>'
            + form("restore-item", f'<input type="hidden" name="id" value="{r["id"]}">' + button(esc(t["put_back_btn"]), "btn-secondary btn-sm"))
            + "</li>"
        )
    return (
        f'<details class="drawer-box taken-box"><summary>{esc(t["recent_taken_title"].format(n=len(rows)))}</summary>'
        f'<div class="drawer-body"><p>{esc(t["recent_taken_hint"])}</p><ul class="taken-list">{out}</ul></div></details>'
    )


def home_dashboard(t, lang, is_admin, myfloor=""):
    """The 'Right now' cards on the home page: laundry, news, shelf and guest room at a glance."""
    machines = list(db.execute("SELECT * FROM machines ORDER BY id ASC"))
    free = sum(1 for m in machines if m["status"] == "free")
    rows = ""
    for m in machines:
        st = m["status"]
        reserved = st == "occupied" and m["reserved"]
        if reserved:
            state = t["ends_at_time"].format(time=fmt_clock(m["end_ts"]))
        elif st == "occupied":
            state = t["free_at_time"].format(time=fmt_clock(m["end_ts"]))
        elif st == "pending":
            state = t["pending_until_time"].format(time=fmt_clock(m["pending_until"]))
        else:
            state = t["status_free"]
        dots = '<span class="dot" aria-hidden="true"></span>'
        tag = ""
        if reserved:
            dots = '<span class="dots" aria-hidden="true"><span class="dot"></span><span class="dot next"></span></span>'
            tag = f'<span class="m-next">{esc(t["reserved_next_short"])}</span>'
        rows += (f'<li class="{st}{" reserved" if reserved else ""}">{dots}'
                 f'<span class="m-name">{esc(machine_title(m, lang))}</span><span class="m-state">{tag}{esc(state)}</span></li>')
    if machines:
        laundry_body = (f'<p class="live-big">{esc(t["home_laundry_free"].format(free=free, total=len(machines)))}</p>'
                        f'<ul class="machine-dots">{rows}</ul>')
    else:
        laundry_body = f'<p>{esc(t["no_machines"])}</p>'
    laundry = f'<a class="live-card live-laundry" href="/wasch"><h3>{esc(t["laundry"])}</h3>{laundry_body}</a>'

    ann = db.execute("SELECT title, body, pinned FROM announcements ORDER BY pinned DESC, id DESC LIMIT 1").fetchone()
    if ann:
        excerpt = " ".join((ann["body"] or "").split())
        if len(excerpt) > 120:
            excerpt = excerpt[:117].rstrip() + "…"
        pin = f'<span class="live-pin">{esc(t["pinned_badge"])}</span>' if ann["pinned"] else ""
        news_body = f'<p class="live-big">{pin}{esc(ann["title"])}</p><p class="live-text">{esc(excerpt)}</p>'
    else:
        news_body = f'<p class="live-text">{esc(t["home_news_none"])}</p>'
    news = f'<a class="live-card live-news" href="/regeln"><h3>{esc(t["rules_nav"])}</h3>{news_body}</a>'

    recent = list(db.execute("SELECT id, title FROM items WHERE taken_at = 0 ORDER BY id DESC LIMIT 2"))
    if recent:
        thumbs = "".join(
            f'<li><img src="/foto/{r["id"]}?t=1" alt="" loading="lazy" decoding="async"><span>{esc(r["title"])}</span></li>'
            for r in recent)
        shelf_body = f'<p class="live-big">{esc(t["home_shelf_latest"])}</p><ul class="live-thumbs">{thumbs}</ul>'
    else:
        shelf_body = f'<p class="live-text">{esc(t["home_shelf_empty"])}</p>'
    shelf = f'<a class="live-card live-shelf" href="/objekte"><h3>{esc(t["shelf"])}</h3>{shelf_body}</a>'

    # Guest room: residents book from the Guest Room page; only administrators get a card (open requests).
    guest = ""
    if is_admin:
        cleanup_expired_bookings()
        pending = db.execute("SELECT COUNT(*) FROM bookings WHERE status = 'pending'").fetchone()[0]
        label = t["home_guest_requests_one"] if pending == 1 else t["home_guest_requests_many"].format(n=pending)
        extra = " attention" if pending else ""
        guest = (f'<a class="live-card live-guest{extra}" href="/gast"><h3>{esc(t["guest_room"])}</h3>'
                 f'<p class="live-big">{esc(label)}</p></a>')
    else:
        shelf = shelf.replace('class="live-card live-shelf"', 'class="live-card live-shelf wide"', 1)
    kd = kd_home_card(t, lang, myfloor, date.today()) if myfloor else ""
    today = date.today()
    nxt = db.execute("SELECT m.id, m.title, m.event_date, m.event_time FROM mini_activities m JOIN activities a ON m.activity_id = a.id "
                     "WHERE m.deleted_at = 0 AND a.deleted_at = 0 AND m.event_date >= ? ORDER BY m.event_date, CASE WHEN m.event_time = '' THEN '99:99' "
                     "ELSE m.event_time END LIMIT 1", (today.isoformat(),)).fetchone()
    next_act = ""
    if nxt:
        when = fmt_event(nxt["event_date"], nxt["event_time"], lang, today, t)
        soon = " attention" if nxt["event_date"] == today.isoformat() else ""
        next_act = (f'<a class="live-card live-act{soon}" href="/mini/{nxt["id"]}"><h3>{esc(t["ev_next"])}</h3>'
                    f'<p class="live-big">{esc(nxt["title"])}</p><p class="live-text">📅 {esc(when)}</p></a>')
    msgs = ""
    if is_admin:
        new = db.execute("SELECT COUNT(*) FROM anon_msgs WHERE status='new'").fetchone()[0]
        if new:
            label = t["msg_home_one"] if new == 1 else t["msg_home_many"].format(n=new)
            msgs = (f'<a class="live-card live-msg attention" href="/admin/nachrichten"><h3>{esc(t["msg_inbox"])}</h3>'
                    f'<p class="live-big">{esc(label)}</p></a>')
    return f'<div class="live-grid">{msgs}{kd}{next_act}{laundry}{news}{shelf}{guest}</div>'


def install_page_html(t):
    """'Install the app' page: QR code to print or show, and short instructions for iPhone and Android."""
    steps_ios = "".join(f"<li>{esc(x)}</li>" for x in t["install_ios_steps"])
    steps_android = "".join(f"<li>{esc(x)}</li>" for x in t["install_android_steps"])
    return (
        f'<p class="install-lead">{esc(t["install_lead"])}</p>'
        f'<div class="install-grid">'
        f'<section class="install-qr-card"><h2>{esc(t["install_qr_title"])}</h2>'
        f'<div id="install-qr" class="install-qr" aria-label="{esc(t["install_qr_title"])}"></div>'
        f'<p class="install-url" id="install-url"></p>'
        f'<div class="install-actions"><button type="button" id="install-btn" hidden>{esc(t["install_btn"])}</button>'
        f'<button type="button" id="install-print" class="btn-secondary">{esc(t["install_print"])}</button></div>'
        f'<p class="install-done" id="install-done" hidden>{esc(t["install_done"])}</p></section>'
        f'<section><h2>iPhone (Safari)</h2><ol class="install-steps">{steps_ios}</ol></section>'
        f'<section><h2>Android (Chrome)</h2><ol class="install-steps">{steps_android}</ol></section>'
        f'</div>'
        f'<div class="install-poster" aria-hidden="true"><p class="poster-kicker">{esc(t["brand"])}</p>'
        f'<h2>{esc(t["poster_title"])}</h2><div id="poster-qr" class="poster-qr"></div>'
        f'<p class="poster-url" id="poster-url"></p><p class="poster-text">{esc(t["poster_text"])}</p></div>'
        + asset_script("qrcode.js") + asset_script("install.js")
    )


def page(title, body, nav="", lang="en", current_path="/", compact_title=False, level="", topnav="", tabbar=""):
    t = TEXT[lang]
    path_only = urlparse(current_path or "/").path
    next_q = quote(current_path or "/", safe="/?=&")
    en_cls = ' class="active" aria-current="true"' if lang == "en" else ""
    de_cls = ' class="active" aria-current="true"' if lang == "de" else ""
    switcher = (
        f'<span class="lang-switch" role="group" aria-label="Language">'
        f'<a href="/lang?set=de&next={next_q}" lang="de" hreflang="de"{de_cls}>DE</a>'
        f'<a href="/lang?set=en&next={next_q}" lang="en" hreflang="en"{en_cls}>EN</a>'
        f"</span>"
    )
    role_badge = ""
    if level == "dienstleiter":
        role_badge = f'<span class="role-badge dienstleiter">{esc(t["dienstleiter"])}</span>'
    elif level == "admin":
        role_badge = f'<span class="role-badge admin">{esc(t["admin"])}</span>'

    demo_badge = '<span class="demo-badge" title="Demo / Testdaten">DEMO</span>' if DEMO_MODE else ""
    header_right = f'<div class="header-actions">{demo_badge}{role_badge}{switcher}{nav}</div>'
    if path_only.startswith("/objekte"):
        theme_cls = "theme-1"
    elif path_only.startswith("/gast") or path_only.startswith("/danke"):
        theme_cls = "theme-2"
    elif path_only.startswith("/dienste"):
        theme_cls = "theme-3"
    elif path_only.startswith("/wasch"):
        theme_cls = "theme-5"
    elif path_only.startswith("/regeln"):
        theme_cls = "theme-6"
    elif path_only.startswith("/aktivitaeten") or path_only.startswith("/mini"):
        theme_cls = "theme-7"
    elif path_only.startswith("/etagen"):
        theme_cls = "theme-3"
    elif path_only.startswith("/dienstleiter"):
        theme_cls = "theme-dienstleiter"
    elif path_only.startswith("/admin"):
        theme_cls = "theme-4"
    else:
        theme_cls = ""
    classes = [theme_cls] if theme_cls else []
    if tabbar:
        classes.append("has-tabbar")
    body_attrs = []
    if classes:
        body_attrs.append(f'class="{" ".join(classes)}"')
    if level:
        body_attrs.append(f'data-role="{esc(level)}"')
    body_tag = f"<body {' '.join(body_attrs)}>" if body_attrs else "<body>"
    h1_cls = ' class="compact-title"' if compact_title else ""
    brand_icon = ('<span class="brand-mark"><svg class="brand-icon" aria-hidden="true" viewBox="0 0 24 24">'
                  '<path d="M3 11.5 12 4l9 7.5 M5.5 10v10h13V10 M10 20v-5.5h4V20"/></svg></span>')
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        f'<meta name="color-scheme" content="light dark"><meta name="robots" content="noindex, nofollow">'
        f'<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">'
        f'<meta name="theme-color" content="#111318" media="(prefers-color-scheme: dark)">'
        f'<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes">'
        f'<meta name="apple-mobile-web-app-title" content="{esc(t["brand"])}">'
        f'<link rel="manifest" href="/manifest.webmanifest">'
        f'<link rel="icon" type="image/png" href="/static/icons/icon-192.png">'
        f'<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        f'<link rel="preload" href="/static/fonts/outfit-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>'
        f'<link rel="stylesheet" href="{asset_url("style.css")}">'
        f"<title>{esc(title)} · {t['brand']}</title></head>"
        f"{body_tag}<a class=\"skip-link\" href=\"#main\">{esc(t['skip_to_content'])}</a>"
        f'<header class="site-header"><a class="brand" href="/">{brand_icon}<span>{t["brand"]}</span></a>{header_right}</header>'
        f"{topnav}"
        f'<main id="main"><h1{h1_cls}>{esc(title)}</h1>{body}</main>'
        f"<footer>{t['footer']} · <a href=\"/app\">{esc(t['install_nav'])}</a></footer>{tabbar}{asset_script('app.js')}</body></html>"
    )


def tracker_html(mini, mini_id, t, summary=None):
    """Shared budget & expense tracker (mini-activities and floors). Returns (tracker drawer, receipt lightbox)."""
    # 2. Integrated Budget & Expense Tracker
    rate = float(mini["contribution"] or 0)
    carry_over = float(mini["starting_balance"] or 0)
    members = list(db.execute("SELECT * FROM mini_members WHERE mini_id=? ORDER BY id ASC", (mini_id,)))
    logs = list(db.execute("SELECT * FROM mini_logs WHERE mini_id=? ORDER BY id DESC", (mini_id,)))

    paid_members = [m for m in members if m["paid"]]
    contributions_total = round(len(paid_members) * rate, 2)
    total_took_out = round(sum(float(l["took_out"] or 0) for l in logs), 2)
    total_put_back = round(sum(float(l["put_back"] or 0) for l in logs), 2)
    net_spent = round(total_took_out - total_put_back, 2)
    current_balance = round(carry_over + contributions_total - net_spent, 2)

    rate_str = fmt_money(rate)
    paid_sub = t["tracker_paid_count"].format(paid=len(paid_members), total=len(members), rate=rate_str)

    balance_card = (
        f'<div class="tracker-balance-card">'
        f'<div class="tracker-bal-hero">'
        f'<div class="tracker-bal-kicker">{esc(t["tracker_balance_title"])}</div>'
        f'<div class="tracker-bal-amount">{esc(fmt_money(current_balance))}</div>'
        f'</div>'
        f'<div class="tracker-bal-grid">'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_contrib_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(contributions_total))}</div>'
        f'<div class="tracker-stat-sub">{esc(paid_sub)}</div></div>'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_net_spent_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(net_spent))}</div>'
        f'<div class="tracker-stat-sub">{esc(t["tracker_net_sub"])}</div></div>'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_carry_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(carry_over))}</div>'
        f'<div class="tracker-stat-sub">{esc(t["tracker_carry_sub"])}</div></div>'
        f"</div></div>"
    )

    rate_input_val = f"{rate:.2f}".replace(".", ",")
    carry_input_val = f"{carry_over:.2f}".replace(".", ",")
    settings_drawer = (
        f'<details class="drawer-box">'
        f"<summary>{esc(t['tracker_settings_drawer'])}</summary>"
        f'<div class="drawer-body">'
        + form(
            "mini-budget-settings",
            f'<input type="hidden" name="mini_id" value="{mini_id}">'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_rate_label"])}<input type="text" inputmode="decimal" name="contribution" value="{esc(rate_input_val)}" required></label>'
            f'<label>{esc(t["tracker_start_label"])}<input type="text" inputmode="decimal" name="starting_balance" value="{esc(carry_input_val)}" required></label>'
            f"</div>"
            + button(t["tracker_save_settings"], "btn-sm"),
        )
        + "</div></details>"
    )

    member_cards = []
    for mem in members:
        is_paid = bool(mem["paid"])
        m_cls = "tracker-member-btn paid" if is_paid else "tracker-member-btn"
        date_txt = (
            f"✓ {fmt_date(mem['paid_date'])}" if (is_paid and mem["paid_date"])
            else (t["tracker_paid_badge"] if is_paid else t["tracker_unpaid_badge"].format(rate=rate_str))
        )
        member_cards.append(
            f'<div class="tracker-member-item">'
            + form(
                "mini-member-toggle",
                f'<input type="hidden" name="id" value="{mem["id"]}">'
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                f'<button type="submit" class="{m_cls}">'
                f'<div class="tracker-mem-name">{esc(mem["name"])}</div>'
                f'<div class="tracker-mem-date">{esc(date_txt)}</div>'
                f"</button>",
                extra='class="tracker-toggle-form"',
            )
            + form(
                "mini-member-remove",
                f'<input type="hidden" name="id" value="{mem["id"]}">'
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                f'<button type="submit" class="tracker-mem-del" title="{esc(t["remove"])}">✕</button>',
                extra='class="tracker-del-form"',
            )
            + "</div>"
        )

    members_grid_html = (
        f'<div class="tracker-members-grid">{"".join(member_cards)}</div>'
        if member_cards
        else ""
    )

    add_member_form = form(
        "mini-member-add",
        f'<input type="hidden" name="mini_id" value="{mini_id}">'
        f'<div class="tracker-add-row">'
        f'<input type="text" name="name" maxlength="60" placeholder="{esc(t["tracker_add_member_ph"])}" required>'
        f'<button type="submit">{esc(t["tracker_add_member_btn"])}</button>'
        f"</div>",
    )

    today_ddmmyyyy = date.today().strftime("%d/%m/%Y")
    datalist_opts = "".join(f'<option value="{esc(mem["name"])}"></option>' for mem in members)

    log_expense_drawer = (
        f'<details class="drawer-box">'
        f"<summary>{esc(t['tracker_log_drawer'])}</summary>"
        f'<div class="drawer-body">'
        + form(
            "mini-log-add",
            f'<input type="hidden" name="mini_id" value="{mini_id}">'
            f'<input type="hidden" name="items_json" id="tracker-items-json" value="[]">'
            f'<input type="hidden" name="receipts_json" id="tracker-receipts-json" value="[]">'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_log_date"])}<input type="text" name="log_date" value="{today_ddmmyyyy}" maxlength="20" required></label>'
            f'<label>{esc(t["tracker_log_person"])}<input type="text" name="person" list="mini-member-list" maxlength="80" placeholder="{esc(t["tracker_log_person_ph"])}" required></label>'
            f"</div>"
            f'<datalist id="mini-member-list">{datalist_opts}</datalist>'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_took_out"])}<input type="text" inputmode="decimal" name="took_out" id="tracker-took-out" placeholder="10,00"></label>'
            f'<label>{esc(t["tracker_put_back"])}<input type="text" inputmode="decimal" name="put_back" id="tracker-put-back" placeholder="2,50"></label>'
            f"</div>"
            f'<div id="tracker-formula-preview" class="tracker-formula-bar" '
            f'data-change-lbl="{esc(t["tracker_fund_change"])}" data-items-lbl="{esc(t["tracker_items_total"])}">'
            f'<span>{esc(t["tracker_fund_change"])}: <strong>0,00 €</strong></span>'
            f'<span> | </span>'
            f'<span>{esc(t["tracker_items_total"])}: <strong>0,00 €</strong></span>'
            f"</div>"
            f'<div class="tracker-items-block">'
            f'<div class="tracker-items-head">'
            f'<span class="field-title">{esc(t["tracker_items_heading"])}</span>'
            f'<button type="button" id="tracker-add-item-btn" class="btn-secondary btn-sm">{esc(t["tracker_add_item_btn"])}</button>'
            f"</div>"
            f'<div id="tracker-item-rows" data-placeholder="{esc(t["tracker_item_ph"])}"></div>'
            f"</div>"
            f'<label>{esc(t["tracker_receipts_label"])}'
            f'<input type="file" id="tracker-receipt-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
            f'<div id="tracker-receipt-previews" class="tracker-thumb-row"></div>'
            + f'<button type="submit" id="tracker-log-submit">{esc(t["tracker_save_log_btn"])}</button>',
            extra='id="tracker-log-form"',
        )
        + "</div></details>"
    )

    log_cards = []
    for lg in logs:
        net_val = round(float(lg["put_back"] or 0) - float(lg["took_out"] or 0), 2)
        net_cls = "tracker-net-badge neg" if net_val < 0 else "tracker-net-badge pos"
        try:
            parsed_items = json.loads(lg["items_json"] or "[]")
        except ValueError:
            parsed_items = []
        if parsed_items:
            items_txt = ", ".join(
                f"{esc(it.get('name') or 'Item')} ({esc(fmt_money(it.get('amount', 0)))})"
                for it in parsed_items
            )
        else:
            items_txt = esc(t["tracker_no_items_listed"])

        photos = list(db.execute("SELECT id FROM mini_log_photos WHERE log_id=? ORDER BY id ASC", (lg["id"],)))
        thumbs_html = ""
        if photos:
            cap_prefix = f"{lg['log_date']} · {lg['person']}"
            thumbs_html = '<div class="tracker-thumb-row">' + "".join(
                f'<button type="button" class="tracker-thumb-btn js-lightbox-trigger" '
                f'data-src="/receipt-foto/{p["id"]}" data-caption="{esc(cap_prefix)}">'
                f'<img src="/receipt-foto/{p["id"]}" alt="Receipt">'
                f'<span>{esc(t["tracker_view_receipt"])}</span></button>'
                for p in photos
            ) + "</div>"

        summary_line = t["tracker_log_summary"].format(
            out=fmt_money(lg["took_out"]),
            back=fmt_money(lg["put_back"]),
        )
        log_cards.append(
            f'<article class="tracker-log-card">'
            f'<div class="tracker-log-top">'
            f'<div><div class="tracker-log-date">{esc(fmt_date(lg["log_date"]))}</div>'
            f'<div class="tracker-log-person"><strong>{esc(lg["person"])}</strong> — {esc(summary_line)}</div></div>'
            f'<div class="tracker-log-right">'
            f'<span class="{net_cls}">{esc(fmt_money(net_val, signed=True))}</span>'
            f"</div></div>"
            f'<div class="tracker-log-items"><strong>{esc(t["tracker_expenses_prefix"])}:</strong> {items_txt}</div>'
            f"{thumbs_html}"
            f"</article>"
        )

    logs_feed_html = (
        f'<div class="ann-list">{"".join(log_cards)}</div>'
        if log_cards
        else f"<p>{esc(t['tracker_no_logs'])}</p>"
    )

    tracker_section = (
        f'<details class="drawer-box tracker-collapse">'
        f"<summary>{esc(t['tracker_heading'])}</summary>"
        f'<div class="tracker-panel">'
        f"{balance_card}"
        f"{settings_drawer}"
        f'<div class="tracker-box">'
        f"<h3>{esc(t['tracker_members_heading'])}</h3>"
        f"<p>{esc(t['tracker_members_hint'])}</p>"
        f"{members_grid_html}"
        f"{add_member_form}"
        f"</div>"
        f"{log_expense_drawer}"
        f'<div class="tracker-box">'
        f"<h3>{esc(t['tracker_logs_heading'])}</h3>"
        f"{logs_feed_html}"
        f"</div>"
        f"</div>"
        f"</details>"
    )

    lightbox_modal = (
        f'<div id="receipt-modal" class="lightbox-backdrop hidden">'
        f'<div class="lightbox-box">'
        f'<div class="lightbox-top">'
        f'<span id="receipt-modal-caption"></span>'
        f'<button type="button" id="receipt-modal-close" class="btn-secondary btn-sm">{esc(t["close_modal"])}</button>'
        f"</div>"
        f'<img id="receipt-modal-img" src="" alt="Receipt">'
        f"</div></div>"
    )

    if summary is not None:
        tracker_section = tracker_section.replace(f"<summary>{esc(t['tracker_heading'])}</summary>", f"<summary>{esc(summary)}</summary>", 1)
    return tracker_section, lightbox_modal


# =========================================================
# FLOORS (Etagen): Küchendienst calendar, floor budget, PIN
# =========================================================
FLOORS = (2, 3, 4, 5)
KD_HUES = (210, 28, 150, 330, 265, 48, 188, 0, 100, 295, 232, 15, 170, 310, 75, 250)
KD_AHEAD_MONTHS = 12
WEEKDAYS = {"de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"), "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")}
MONTHS = {
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}


def kd_norm(name):
    """Room names are compared as text, ignoring upper/lower case and extra spaces ('503A ' == '503a')."""
    return " ".join((name or "").split()).lower()


def monday_of(d):
    return d - timedelta(days=d.weekday())


def kd_short(d, lang):
    wd = WEEKDAYS[lang][d.weekday()]
    return f"{wd} {d.day}.{d.month}." if lang == "de" else f"{wd} {d.day}/{d.month}"


def kd_range(a, b, lang):
    if lang == "de":
        return f"{a.day}.{a.month}.–{b.day}.{b.month}."
    return f"{a.day}/{a.month}–{b.day}/{b.month}"


SECTIONS = ("laundry", "shelf", "activities", "duties")
SECTION_PATHS = {"laundry": "/wasch", "shelf": "/objekte", "activities": "/aktivitaeten", "duties": "/dienste"}
SECTION_SETTINGS = {
    "shelf_intro": "shelf", "post_item_hint": "shelf", "shelf_max_days": "shelf",
    "laundry_rules": "laundry", "laundry_grace_mins": "laundry",
    "activities_intro": "activities", "activity_gallery_hint": "activities",
    "duties_intro": "duties",
}


def ensure_section_pins():
    """Every coordinator section starts with PIN 1111 (coordinators change it to their own)."""
    for key in SECTIONS:
        if not db.execute("SELECT 1 FROM section_pins WHERE key=?", (key,)).fetchone():
            salt = secrets.token_hex(8)
            db.execute("INSERT INTO section_pins(key, pin) VALUES (?,?)", (key, f"{salt}.{pin_digest('1111', salt)}"))


def section_pin(key):
    row = db.execute("SELECT pin FROM section_pins WHERE key=?", (key,)).fetchone()
    return row["pin"] if row else ""


def section_pass(key):
    """Value of the 'this phone unlocked the coordinator tools' cookie; changes whenever the PIN changes."""
    return hashlib.sha256(("section-ok:" + key + ":" + section_pin(key)).encode()).hexdigest()[:24]


def pin_matches(record, pin):
    salt, _, digest_v = (record or "").partition(".")
    return bool(record) and hmac.compare_digest(pin_digest(pin, salt), digest_v)


MINI_KEEP_DAYS = 3        # a dated mini-activity stays 3 days after its date ("vorbei"), then goes to the bin
MINI_BIN_SECS = 86400     # coordinators can restore it from the bin for 1 day


def mini_cleanup():
    now = int(time.time())
    cutoff = (date.today() - timedelta(days=MINI_KEEP_DAYS)).isoformat()
    db.execute("UPDATE mini_activities SET deleted_at=? WHERE activity_id > 0 AND deleted_at = 0 AND keep = 0 "
               "AND event_date != '' AND event_date < ?", (now, cutoff))
    for r in list(db.execute("SELECT id FROM mini_activities WHERE deleted_at > 0 AND deleted_at < ?", (now - MINI_BIN_SECS,))):
        delete_mini_cascade(r["id"])
    for r in list(db.execute("SELECT id FROM activities WHERE deleted_at > 0 AND deleted_at < ?", (now - MINI_BIN_SECS,))):
        delete_activity_cascade(r["id"])


def fmt_event(d_str, t_str, lang, today, t):
    """'heute · 20:00', 'morgen', 'Mo 1.12. · 20:00' (empty if no date)."""
    if not d_str:
        return ""
    try:
        d = date.fromisoformat(d_str)
    except ValueError:
        return ""
    if d == today:
        txt = t["ev_today"]
    elif d == today + timedelta(days=1):
        txt = t["ev_tomorrow"]
    else:
        txt = (f"{WEEKDAYS[lang][d.weekday()]} {d.day}.{d.month}." if lang == "de"
               else f"{WEEKDAYS[lang][d.weekday()]} {d.day}/{d.month}")
        if d.year != today.year:
            txt += f"{d.year}" if lang == "de" else f"/{d.year}"
    return txt + (f" · {t_str}" if t_str else "")


def parse_event(data):
    """Optional date (YYYY-MM-DD) and time (HH:MM) of a mini-activity; a time needs a date."""
    d = data.get("event_date", [""])[0].strip()
    tm = data.get("event_time", [""])[0].strip()
    if d:
        try:
            date.fromisoformat(d)
        except ValueError:
            raise ValueError("event_date")
    if tm and not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", tm):
        raise ValueError("event_date")
    return (d, tm if d else "")


def mini_sorted(rows, view, today):
    if view == "new":
        return sorted(rows, key=lambda m: -m["id"])
    iso = today.isoformat()
    upcoming = sorted([m for m in rows if m["event_date"] and m["event_date"] >= iso],
                      key=lambda m: (m["event_date"], m["event_time"] or "99:99"))
    undated = sorted([m for m in rows if not m["event_date"]], key=lambda m: -m["id"])
    past = sorted([m for m in rows if m["event_date"] and m["event_date"] < iso], key=lambda m: m["event_date"], reverse=True)
    return upcoming + undated + past


def mini_card_html(m, t, lang, today, category=None):
    """Card of a mini-activity: photo, title, date ('vorbei' when past), optional category, trash."""
    when = fmt_event(m["event_date"], m["event_time"], lang, today, t)
    past = bool(m["event_date"]) and m["event_date"] < today.isoformat()
    date_html = (f'<p class="mini-when{" past" if past else ""}">📅 {esc(when)}'
                 + (f' <span class="mini-past">{esc(t["ev_past"])}</span>' if past else "") + "</p>") if when else ""
    cat_html = f'<p class="item-meta mini-cat">{esc(category)}</p>' if category else ""
    confirm_rm = esc(json.dumps(t["remove_mini_confirm"]))
    return (f'<article class="room-card act-card{" is-past" if past else ""}">'
            f'<img src="/mini-foto/{m["id"]}" alt="{esc(m["title"])}" loading="lazy">'
            f'<div class="room-card-body">'
            f'<div class="act-card-text">{cat_html}<h3><a class="card-link" href="/mini/{m["id"]}">{esc(m["title"])}</a></h3>{date_html}</div>'
            f'<div class="act-card-actions">'
            + form("remove-mini-activity",
                   f'<input type="hidden" name="id" value="{m["id"]}"><input type="hidden" name="activity_id" value="{m["activity_id"]}">'
                   + icon_control("trash", t["remove"]), extra=f'onsubmit="return confirm({confirm_rm})"')
            + "</div></div></article>")


def mini_view_bar(t, base, view, with_cat):
    opts = ([("cat", t["view_by_cat"])] if with_cat else []) + [("soon", t["view_soon"]), ("new", t["view_new"])]
    return '<div class="booking-sort-bar mini-views">' + "".join(
        f'<a class="sort-pill{" active" if k == view else ""}" href="{base}?view={k}">{esc(label)}</a>' for k, label in opts) + "</div>"


DOCS_MAX = 10


def pdf_from_form(data):
    raw = data.get("pdf_b64", [""])[0]
    if not raw or len(raw) > 11500000:
        raise ValueError("filename")
    try:
        pdf = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ValueError("filename")
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("filename")
    name = (data.get("filename", [""])[0].strip() or "Dokument.pdf")[:140]
    return name, pdf


ANON_PER_DAY = 5          # messages one phone (and one internet address) may send per day
ANON_READ_KEEP = 86400   # "Gelesen" is only a safety net: 1 day
ANON_TODO_KEEP = 90 * 86400


def anon_purge():
    """Read messages disappear after 1 day, to-do items after 3 months (with their photos)."""
    now = int(time.time())
    old = [r[0] for r in db.execute(
        "SELECT id FROM anon_msgs WHERE (status='read' AND status_at < ?) OR (status='todo' AND status_at < ?)",
        (now - ANON_READ_KEEP, now - ANON_TODO_KEEP))]
    for i in old:
        anon_delete(i)


def anon_delete(msg_id):
    db.execute("DELETE FROM note_photos WHERE kind='msg' AND note_id=?", (msg_id,))
    db.execute("DELETE FROM anon_msgs WHERE id=?", (msg_id,))


def anon_rate_ok(keys):
    """Daily limit per phone / internet address. Stored as one-way hashes, never linked to a message."""
    day = date.today().isoformat()
    db.execute("DELETE FROM anon_rate WHERE day < ?", (day,))
    hashed = [hashlib.sha256((day + ":" + k).encode()).hexdigest() for k in keys if k]
    for h in hashed:
        row = db.execute("SELECT n FROM anon_rate WHERE day=? AND key=?", (day, h)).fetchone()
        if row and row["n"] >= ANON_PER_DAY:
            return False
    for h in hashed:
        db.execute("INSERT INTO anon_rate(day, key, n) VALUES (?,?,1) ON CONFLICT(day, key) DO UPDATE SET n = n + 1", (day, h))
    return True


def ensure_floors():
    """Create the four floors (and a hidden budget tracker for each) the first time."""
    for f in FLOORS:
        if not db.execute("SELECT 1 FROM floors WHERE id=?", (f,)).fetchone():
            cur = db.execute(
                "INSERT INTO mini_activities(activity_id, title, max_participants, image, contribution, starting_balance, created_at) "
                "VALUES (0, ?, 0, ?, 0, 0, ?)", (f"Etage {f}", b"", int(time.time())))
            db.execute("INSERT INTO floors(id, mini_id) VALUES (?,?)", (f, cur.lastrowid))


def floor_row(f):
    return db.execute("SELECT * FROM floors WHERE id=?", (f,)).fetchone()


def floor_of_mini(mini_id):
    row = db.execute("SELECT id FROM floors WHERE mini_id=?", (mini_id,)).fetchone()
    return row["id"] if row else None


def tracker_dest(mini_id):
    """After a budget action, go back to where the tracker is shown (mini-activity or floor page)."""
    f = floor_of_mini(mini_id)
    return f"/etagen/{f}#kasse" if f else f"/mini/{mini_id}"


def pin_digest(pin, salt):
    return hashlib.sha256((salt + ":" + pin).encode()).hexdigest()


def floor_pass(floor):
    """Value of the 'this phone may open the floor' cookie; changes whenever the PIN changes."""
    return hashlib.sha256(("floor-ok:" + (floor["pin"] or "")).encode()).hexdigest()[:24]


# ---- plans ----
def kd_plans(f):
    out = []
    for r in db.execute("SELECT * FROM kd_plans WHERE floor=? ORDER BY start", (f,)):
        names = json.loads(r["names"])
        if names:
            out.append({"start": date.fromisoformat(r["start"]), "names": names, "first": r["first"]})
    return out


def kd_plan_at(plans, monday):
    current = None
    for p in plans:
        if p["start"] <= monday:
            current = p
    return current


def kd_week_room(plans, monday):
    p = kd_plan_at(plans, monday)
    if not p:
        return None
    weeks = (monday - p["start"]).days // 7
    return p["names"][(p["first"] + weeks) % len(p["names"])]


def kd_overrides(f, first_day=None, last_day=None):
    sql, args = "SELECT * FROM kd_swaps WHERE floor=?", [f]
    if first_day:
        sql += " AND day >= ?"
        args.append(first_day.isoformat())
    if last_day:
        sql += " AND day <= ?"
        args.append(last_day.isoformat())
    return {r["day"]: r for r in db.execute(sql, args)}


def kd_offers(f, plans, overrides, first_day, last_day, today):
    """Days on which the room on duty offers to swap ("Tausch angeboten"). An offer only counts while the day is
    not past and still belongs to the room that offered it."""
    out = set()
    for r in db.execute("SELECT day, room FROM kd_offers WHERE floor=? AND day >= ? AND day <= ?",
                        (f, max(first_day, today).isoformat(), last_day.isoformat())):
        d = date.fromisoformat(r["day"])
        if kd_norm(kd_room_on(plans, overrides, d) or "") == kd_norm(r["room"]):
            out.add(r["day"])
    return out


def kd_room_on(plans, overrides, d):
    o = overrides.get(d.isoformat())
    return o["room"] if o else kd_week_room(plans, monday_of(d))


def kd_default_first(plans, names, start):
    """Who starts the new plan: the room after whoever had the week before (so the rotation just continues)."""
    prev = kd_week_room(plans, start - timedelta(days=7))
    if prev is None:
        return 0
    keys = [kd_norm(n) for n in names]
    if kd_norm(prev) in keys:
        return (keys.index(kd_norm(prev)) + 1) % len(names)
    old = kd_plan_at(plans, start - timedelta(days=7))
    if old:  # last week's room is no longer in the list: take the next one from the old order that still is
        old_keys = [kd_norm(n) for n in old["names"]]
        i = old_keys.index(kd_norm(prev))
        for step in range(1, len(old_keys) + 1):
            k = old_keys[(i + step) % len(old_keys)]
            if k in keys:
                return keys.index(k)
    return 0


def kd_check_swaps(f, plans, new_plan):
    """Which one-off swaps on/after the new start date still fit the new plan (kept) and which do not (removed)."""
    later = [p for p in plans if p["start"] < new_plan["start"]] + [new_plan]
    keys = {kd_norm(n) for n in new_plan["names"]}
    groups = {}
    for r in db.execute("SELECT * FROM kd_swaps WHERE floor=? AND day >= ?", (f, new_plan["start"].isoformat())):
        groups.setdefault(r["grp"], []).append(r)
    kept, removed = [], []
    for grp, rows in sorted(groups.items()):
        fits = all(kd_norm(kd_week_room(later, monday_of(date.fromisoformat(r["day"])))) == kd_norm(r["orig"])
                   and kd_norm(r["room"]) in keys for r in rows)
        (kept if fits else removed).append((grp, rows[0]["label"]))
    return kept, removed


# ---- colours ----
def kd_hues(f):
    return {r["name"]: KD_HUES[r["color"] % len(KD_HUES)] for r in db.execute("SELECT name, color FROM kd_colors WHERE floor=?", (f,))}


def kd_assign_colors(f, names):
    """Give each room a colour the first time it appears; a room keeps its colour in every later plan."""
    have = {r["name"]: r["color"] for r in db.execute("SELECT name, color FROM kd_colors WHERE floor=?", (f,))}
    in_use = {have[kd_norm(n)] for n in names if kd_norm(n) in have}
    for n in names:
        k = kd_norm(n)
        if k in have:
            continue
        free = [i for i in range(len(KD_HUES)) if i not in in_use]
        c = free[0] if free else len(have) % len(KD_HUES)
        db.execute("INSERT INTO kd_colors(floor, name, color) VALUES (?,?,?)", (f, k, c))
        have[k] = c
        in_use.add(c)


def kd_hue(hues, name):
    k = kd_norm(name)
    if k in hues:
        return hues[k]
    return KD_HUES[int(hashlib.md5(k.encode()).hexdigest(), 16) % len(KD_HUES)]


# ---- change history (undo) ----
def kd_snapshot(f):
    return json.dumps({
        "plans": [dict(r) for r in db.execute("SELECT start, names, first, created_at FROM kd_plans WHERE floor=?", (f,))],
        "swaps": [dict(r) for r in db.execute("SELECT grp, day, room, orig, label FROM kd_swaps WHERE floor=?", (f,))],
    })


def kd_log(f, summary):
    """Remember how the floor's calendar looked before this change, so it can be undone."""
    db.execute("INSERT INTO kd_log(floor, created_at, summary, snapshot) VALUES (?,?,?,?)",
               (f, int(time.time()), summary[:300], kd_snapshot(f)))
    db.execute("DELETE FROM kd_log WHERE floor=? AND id NOT IN (SELECT id FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 5)", (f, f))


def kd_undo(f):
    row = db.execute("SELECT * FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 1", (f,)).fetchone()
    if not row:
        return False
    snap = json.loads(row["snapshot"])
    db.execute("DELETE FROM kd_plans WHERE floor=?", (f,))
    db.execute("DELETE FROM kd_swaps WHERE floor=?", (f,))
    for p in snap["plans"]:
        db.execute("INSERT INTO kd_plans(floor, start, names, first, created_at) VALUES (?,?,?,?,?)",
                   (f, p["start"], p["names"], p["first"], p["created_at"]))
    for s in snap["swaps"]:
        db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (?,?,?,?,?,?)",
                   (f, s["grp"], s["day"], s["room"], s["orig"], s["label"]))
    db.execute("DELETE FROM kd_log WHERE id=?", (row["id"],))
    return True


# ---- what the pages show ----
def kd_my_duty(plans, overrides, room, today):
    """(first day, last day) of the next run of days for this room, starting today; within 12 months."""
    if not room:
        return None
    key = kd_norm(room)
    d, end = today, today + timedelta(days=370)
    while d <= end:
        if kd_norm(kd_room_on(plans, overrides, d) or "") == key:
            start = d
            while kd_norm(kd_room_on(plans, overrides, d + timedelta(days=1)) or "") == key and d < end:
                d += timedelta(days=1)
            return start, d
        d += timedelta(days=1)
    return None


def kd_status(f, room, today):
    """Short status for the floor page and the home card."""
    plans = kd_plans(f)
    overrides = kd_overrides(f, today - timedelta(days=7), today + timedelta(days=380))
    now_room = kd_room_on(plans, overrides, today)
    mine = kd_my_duty(plans, overrides, room, today) if room else None
    return plans, overrides, now_room, mine


def kd_cell(d, room, prev_room, hues, *, outside=False, today=None, mine_key="", first_visible=False, pick=False, lang="de",
            offered=False):
    cls = ["kd-day"]
    style = ""
    tag = ""
    if outside:
        cls.append("out")
    if room:
        style = f' style="--h:{kd_hue(hues, room)}"'
        if kd_norm(room) != kd_norm(prev_room or "") or first_visible:
            tag = f'<span class="kd-tag">{esc(room)}</span>'
        if mine_key and kd_norm(room) == mine_key:
            cls.append("mine")
    else:
        cls.append("none")
    if today and d == today:
        cls.append("today")
    num_txt = (f"{d.day}.{d.month}." if lang == "de" else f"{d.day}/{d.month}") if (pick and (d.day == 1 or first_visible)) else str(d.day)
    num = f'<span class="kd-num">{num_txt}</span>'
    if offered:
        num += '<span class="kd-offer" aria-hidden="true"></span>'
        cls.append("offered")
    if pick:
        past = today and d < today
        label_txt = f"{kd_short(d, lang)} {room or ''}".strip()
        return (f'<label class="{" ".join(cls)}{" past" if past else ""}"{style}>'
                f'<input type="checkbox" name="days" value="{d.isoformat()}"{" disabled" if (past or not room) else ""} '
                f'aria-label="{esc(label_txt)}">{num}{tag}</label>')
    return f'<div class="{" ".join(cls)}"{style}>{num}{tag}</div>'


def kd_month_html(f, year, month, lang, my_room, today):
    plans = kd_plans(f)
    hues = kd_hues(f)
    first = date(year, month, 1)
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    grid_start, grid_end = monday_of(first), monday_of(last) + timedelta(days=6)
    overrides = kd_overrides(f, grid_start - timedelta(days=1), grid_end)
    offered = kd_offers(f, plans, overrides, grid_start, grid_end, today)
    head = "".join(f"<span>{w}</span>" for w in WEEKDAYS[lang])
    cells, prev = "", kd_room_on(plans, overrides, grid_start - timedelta(days=1))
    d = grid_start
    mine_key = kd_norm(my_room) if my_room else ""
    seen = []
    while d <= grid_end:
        room = kd_room_on(plans, overrides, d)
        if d.month == month:
            kd_seen(seen, room)
        cells += kd_cell(d, room, prev, hues, outside=d.month != month, today=today, mine_key=mine_key,
                         first_visible=(d == first), lang=lang, offered=d.isoformat() in offered)
        prev = room
        d += timedelta(days=1)
    return (f'<div class="kd-cal"><div class="kd-head">{head}</div><div class="kd-grid">{cells}</div></div>'
            + kd_legend_html(f, seen, lang if offered else None))


def kd_pick_html(f, lang, today, weeks):
    """Selectable days (this week + the next weeks), for one-off swaps. Spans months without paging."""
    plans = kd_plans(f)
    hues = kd_hues(f)
    start = monday_of(today)
    end = start + timedelta(days=7 * weeks - 1)
    overrides = kd_overrides(f, start - timedelta(days=1), end)
    offered = kd_offers(f, plans, overrides, start, end, today)
    head = "".join(f"<span>{w}</span>" for w in WEEKDAYS[lang])
    rows, prev = "", kd_room_on(plans, overrides, start - timedelta(days=1))
    seen = []
    for w in range(weeks):
        monday = start + timedelta(days=7 * w)
        row = ""
        for i in range(7):
            d = monday + timedelta(days=i)
            room = kd_room_on(plans, overrides, d)
            if d >= today:
                kd_seen(seen, room)
            row += kd_cell(d, room, prev, hues, today=today, first_visible=(w == 0 and i == 0), pick=True, lang=lang,
                           offered=d.isoformat() in offered)
            prev = room
        rows += row
    return (f'<div class="kd-cal kd-pick"><div class="kd-head">{head}</div><div class="kd-grid">{rows}</div></div>'
            + kd_legend_html(f, seen, lang if offered else None))


def kd_legend_html(f, rooms, offer_lang=None):
    """Colour key for the rooms that appear in the days shown (in their order of appearance)."""
    if not rooms:
        return ""
    hues = kd_hues(f)
    offer = (f'<span class="kd-legend-offer"><b></b>{esc(TEXT[offer_lang]["kd_offered"])}</span>' if offer_lang else "")
    return '<div class="kd-legend">' + "".join(
        f'<span style="--h:{kd_hue(hues, n)}"><i></i>{esc(n)}</span>' for n in rooms) + offer + "</div>"


def kd_seen(seen, room):
    if room and all(kd_norm(room) != kd_norm(x) for x in seen):
        seen.append(room)


def kd_home_card(t, lang, cookie_value, today):
    """Home page card for phones that chose 'my floor': who has kitchen duty this week."""
    try:
        f_str, room = cookie_value.split(":", 1)
        f = int(f_str)
    except (ValueError, AttributeError):
        return ""
    if f not in FLOORS:
        return ""
    room = unquote(room)
    plans, overrides, now_room, mine = kd_status(f, room, today)
    if not plans:
        return ""
    big = t["kd_home_now"].format(room=now_room) if now_room else t["kd_none_now"]
    extra = ""
    attention = ""
    if mine and mine[0] <= today:
        extra = f'<p class="live-big">{esc(t["kd_you_now"])}</p>'
        attention = " attention"
    elif mine and mine[0] <= today + timedelta(days=7):
        extra = f'<p class="live-text">{esc(t["kd_you_soon"].format(when=kd_short(mine[0], lang)))}</p>'
    return (f'<a class="live-card live-kd{attention}" href="/etagen/{f}"><h3>{esc(t["kd_home_title"].format(floor=f))}</h3>'
            f'<p class="live-big">{esc(big)}</p>{extra}</a>')


# =========================================================
# TIME SLOTS in announcements (e.g. room checks)
# =========================================================
SLOT_LENGTHS = (5, 10, 15)
SLOT_MAX = 1000


def slots_create(ann_id, data):
    """Generate the slots chosen in the announcement form: up to 3 days, a time span and a slot length."""
    days = []
    for raw in data.get("slot_day", []):
        raw = raw.strip()
        if raw:
            try:
                days.append(date.fromisoformat(raw))
            except ValueError:
                raise ValueError("slots")
    if not days:
        return
    try:
        minutes = int(data.get("slot_len", ["5"])[0])
        h1, m1 = (int(x) for x in data.get("slot_from", [""])[0].split(":"))
        h2, m2 = (int(x) for x in data.get("slot_to", [""])[0].split(":"))
    except ValueError:
        raise ValueError("slots")
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if minutes not in SLOT_LENGTHS or not 0 <= start < end <= 24 * 60:
        raise ValueError("slots")
    days = sorted(set(days))
    starts = list(range(start, end - minutes + 1, minutes))
    if not starts or len(starts) * len(days) > SLOT_MAX:
        raise ValueError("slots")
    cur = db.execute("INSERT INTO slot_sets(ann_id, minutes, created_at) VALUES (?,?,?)", (ann_id, minutes, int(time.time())))
    for d in days:
        for st in starts:
            db.execute("INSERT INTO slots(set_id, day, start) VALUES (?,?,?)", (cur.lastrowid, d.isoformat(), f"{st // 60:02d}:{st % 60:02d}"))


def slots_delete_for(ann_id):
    for r in list(db.execute("SELECT id FROM slot_sets WHERE ann_id=?", (ann_id,))):
        db.execute("DELETE FROM slots WHERE set_id=?", (r["id"],))
        db.execute("DELETE FROM slot_sets WHERE id=?", (r["id"],))


def slot_day_label(d, lang):
    return f"{WEEKDAYS[lang][d.weekday()]} {d.day}.{d.month}." if lang == "de" else f"{WEEKDAYS[lang][d.weekday()]} {d.day}/{d.month}"


def slot_day_full(d, lang):
    return (f"{WEEKDAYS[lang][d.weekday()]} {d.day:02d}.{d.month:02d}.{d.year}" if lang == "de"
            else f"{WEEKDAYS[lang][d.weekday()]} {d.day:02d}/{d.month:02d}/{d.year}")


def slot_end(start, minutes):
    h, m = (int(x) for x in start.split(":"))
    total = h * 60 + m + minutes
    return f"{total // 60 % 24:02d}:{total % 60:02d}"


def slot_is_past(day_iso, start, minutes, now):
    end_h, end_m = (int(x) for x in slot_end(start, minutes).split(":"))
    if day_iso < now.date().isoformat():
        return True
    return day_iso == now.date().isoformat() and (end_h * 60 + end_m) <= now.hour * 60 + now.minute and end_h * 60 + end_m != 0


def slots_html(ann_id, t, lang, voter, room_hint, is_admin):
    """Grid per day (tabs): one row per hour, one column per slot; own slot highlighted."""
    sset = db.execute("SELECT * FROM slot_sets WHERE ann_id=?", (ann_id,)).fetchone()
    if not sset:
        return ""
    now = datetime.now()
    mins = sset["minutes"]
    rows = list(db.execute("SELECT * FROM slots WHERE set_id=? ORDER BY day, start", (sset["id"],)))
    mine = next((r for r in rows if voter and r["owner"] == voter), None)
    by_day = {}
    for r in rows:
        by_day.setdefault(r["day"], []).append(r)
    days = [d for d in by_day if not all(slot_is_past(d, r["start"], mins, now) for r in by_day[d])]
    sid = sset["id"]
    out = f'<div class="slots" data-set="{sid}">'
    if mine:
        d = date.fromisoformat(mine["day"])
        out += (f'<div class="slot-mine-bar">✓ {esc(t["slot_yours"])}: <strong>{esc(slot_day_label(d, lang))} · {mine["start"]}'
                f' ({esc(mine["room"])})</strong>'
                + form("slot-free", f'<input type="hidden" name="id" value="{mine["id"]}">' + button(t["slot_free_btn"], "btn-secondary btn-sm"),
                       extra=f'onsubmit="return confirm({esc(json.dumps(t["slot_free_confirm"]))})"') + "</div>")
    if not days:
        out += f'<p class="kd-empty">{esc(t["slot_over"])}</p>'
    cols = 60 // mins
    out += '<div class="slot-tabs">'
    for i, day_iso in enumerate(days):
        d = date.fromisoformat(day_iso)
        out += (f'<input type="radio" name="slotday-{sid}" id="slotday-{sid}-{i}" class="slot-tab-input"{" checked" if i == 0 else ""}>'
                f'<label for="slotday-{sid}-{i}" class="slot-tab">{esc(slot_day_label(d, lang))}</label>')
    out += '</div><div class="slot-days">'
    for i, day_iso in enumerate(days):
        d = date.fromisoformat(day_iso)
        cells = {r["start"]: r for r in by_day[day_iso]}
        hours = sorted({int(r["start"][:2]) for r in by_day[day_iso]})
        head = '<span></span>' + "".join(f"<span>{c * mins:02d}</span>" for c in range(cols))
        grid = ""
        for h in hours:
            row_cells = ""
            any_open = False
            for c in range(cols):
                key = f"{h:02d}:{c * mins:02d}"
                r = cells.get(key)
                if not r or slot_is_past(day_iso, key, mins, now):
                    row_cells += '<span class="slot none"></span>'
                    continue
                any_open = True
                label = f"{slot_day_label(d, lang)} · {key}–{slot_end(key, mins)}"
                if r["room"]:
                    own = voter and r["owner"] == voter
                    row_cells += (f'<button type="button" class="slot {"mine" if own else "taken"}" data-id="{r["id"]}" '
                                  f'data-info="{esc(key)} · {esc(r["room"])}" data-own="{1 if own else 0}" '
                                  f'aria-label="{esc(label)}: {esc(r["room"])}">{"✓" if own else ""}</button>')
                else:
                    row_cells += (f'<button type="button" class="slot free" data-id="{r["id"]}" data-label="{esc(label)}" '
                                  f'aria-label="{esc(label)}: {esc(t["slot_free_word"])}"></button>')
            if any_open:
                grid += f'<span class="slot-hour">{h} {esc(t["slot_oclock"])}</span>{row_cells}'
        out += (f'<div class="slot-day" data-tab="slotday-{sid}-{i}"><div class="slot-grid" style="--cols:{cols}">'
                f'<div class="slot-head">{head}</div><div class="slot-body">{grid}</div></div></div>')
    out += "</div>"
    # dialog to take/move a slot + info line for taken slots
    out += (f'<p class="slot-info" hidden></p>'
            + form("slot-free", '<input type="hidden" name="id" class="slot-forgot-id">'
                   f'<label>{esc(t["slot_forgot_label"])}<input name="room" maxlength="12" required></label>'
                   + button(t["slot_free_btn"], "btn-secondary btn-sm"), extra='class="slot-forgot" hidden')
            + f'<dialog class="slot-dialog"><form method="post" action="/slot-take">'
            f'<input type="hidden" name="id" class="slot-take-id"><p class="slot-dialog-title"></p>'
            f'<p class="slot-move-q" hidden data-q="{esc(t["slot_move_q"])}" data-from="{esc(mine["start"] if mine else "")}"></p>'
            f'<label>{esc(t["slot_room_label"])}<input name="room" maxlength="12" required value="{esc(mine["room"] if mine else room_hint)}" autocomplete="off"></label>'
            f'<div class="admin-btn-row"><button class="slot-take-btn" data-take="{esc(t["slot_take_btn"])}" data-move="{esc(t["slot_move_btn"])}">{esc(t["slot_take_btn"])}</button>'
            f'<button type="button" class="btn-secondary slot-cancel">{esc(t["close_modal"])}</button></div></form></dialog>')
    if is_admin:
        out += f'<p class="slot-admin"><a class="btn-secondary btn-sm" href="/ablauf/{sid}">{esc(t["slot_ablauf"])}</a></p>'
    return out + "</div>"


def slot_rooms_known():
    """Room names from the floors' current kitchen-duty plans (for 'Zimmer ohne Termin')."""
    names = {}
    monday = monday_of(date.today())
    for f in FLOORS:
        p = kd_plan_at(kd_plans(f), monday)
        for n in (p["names"] if p else []):
            names.setdefault(kd_norm(n), n)
    return names


FLOOR_TEXT = {
    "en": {
        "floors_nav": "Floors",
        "floors_title": "Floors",
        "floors_intro": "Kitchen duty rota and floor budget for each floor.",
        "floor_name": "Floor {floor}",
        "floor_card_desc": "Kitchen duty & floor budget",
        "kd_home_title": "Kitchen duty · Floor {floor}",
        "kd_home_now": "This week: {room}",
        "kd_none_now": "No kitchen duty planned this week",
        "kd_you_now": "It's your turn this week!",
        "kd_you_soon": "Your turn from {when}",
        "kd_heading": "Kitchen duty",
        "kd_this_week": "This week",
        "kd_your_turn": "Your turn",
        "kd_no_plan": "No rota yet. Create one with “Edit rota”: enter the rooms in order and the first week.",
        "kd_edit_plan": "Edit rota",
        "kd_swap_once": "Swap once",
        "kd_changes": "Changes",
        "kd_no_changes": "No changes yet.",
        "kd_undo": "Undo last change",
        "kd_undo_confirm": "Undo the last change to the kitchen duty rota?",
        "kd_today": "Today",
        "kd_prev": "Previous month",
        "kd_next": "Next month",
        "kd_my_room": "My room",
        "kd_pick_room": "– choose room –",
        "kd_my_room_hint": "Is this your floor? Choose your room once: your days are highlighted and the home page shows your kitchen duty.",
        "kd_my_room_set": "My room: {room}",
        "kd_change": "change",
        "kd_forget": "This is not my floor",
        "kd_save": "Save",
        "kd_info_heading": "What kitchen duty means",
        "kd_info_empty": "No description yet.",
        "kd_info_edit": "Edit text",
        "kd_info_hint": "Tip: start lines with '- ' for bullet points.",
        "kd_budget": "Floor budget",
        "kd_settings": "Floor settings",
        "kd_pin_label": "PIN for this floor (4 digits, leave empty for no PIN)",
        "kd_pin_save": "Save PIN",
        "msg_nav": "Anonymous message",
        "su_create_label": "Sign-up list (optional): what should people enter?",
        "su_create_ph": "e.g. Allergy, What I bring, Room + time",
        "su_create_hint": "Adds a list Name | your column below the post. Everyone adds their own line.",
        "su_name": "Name",
        "su_add": "Add yourself",
        "su_print": "Print list",
        "su_back": "← Back to the post",
        "su_not_yours": "This is not your line. Change it anyway?",
        "slot_create": "Add time slots (e.g. room check)",
        "slot_create_hint": "Residents pick one slot per room in a compact grid. Leave the days empty for no slots.",
        "slot_day_n": "Day {n}",
        "slot_from": "From",
        "slot_to": "To",
        "slot_len": "Slot length",
        "slot_yours": "Your slot",
        "slot_free_btn": "Free slot",
        "slot_free_confirm": "Really free this slot?",
        "slot_over": "All slots are over.",
        "slot_oclock": "h",
        "slot_free_word": "free",
        "slot_forgot_label": "Is this your slot? Enter your room number to free it",
        "slot_move_q": "Move your slot from {from} to this time?",
        "slot_room_label": "Room",
        "slot_take_btn": "Take slot",
        "slot_move_btn": "Move slot",
        "slot_ablauf": "Schedule (taken slots)",
        "slot_back": "← Back to the announcement",
        "slot_count": "slots taken",
        "slot_print": "Print",
        "slot_excel": "Download as Excel",
        "slot_done_hint": "Tap a line to mark it as done (only visible to you).",
        "slot_none_taken": "No slots taken yet.",
        "slot_col_time": "Time",
        "slot_col_room": "Room",
        "slot_col_notes": "Notes",
        "slot_missing": "Rooms without a slot:",
        "doc_heading": "Documents",
        "doc_manage": "Manage documents",
        "doc_title_label": "Title",
        "doc_title_ph": "e.g. Fire safety rules",
        "doc_replace": "Replace file",
        "doc_delete_confirm": "Delete this document?",
        "doc_full": "10 documents is the maximum. Delete one to add another.",
        "ev_date_label": "Date (optional)",
        "ev_time_label": "Time (optional)",
        "ev_today": "today",
        "ev_tomorrow": "tomorrow",
        "ev_past": "over",
        "ev_next": "Next activity",
        "ev_none": "No date yet",
        "ev_add": "add date",
        "ev_change": "change",
        "ev_clear": "Remove date",
        "ev_autodelete_hint": "3 days after the date this mini-activity is removed automatically (coordinators can restore it for 1 day).",
        "view_by_cat": "By activity",
        "view_soon": "Next date",
        "view_new": "Latest added",
        "bin_title": "Bin",
        "bin_hint": "Deleted activities and mini-activities, and mini-activities removed automatically 3 days after their date. They can be restored for 1 day, then they are gone for good.",
        "bin_whole_activity": "whole activity",
        "bin_restore": "Restore",
        "msg_tile": "Message to the administration",
        "msg_title": "Anonymous message to the administration",
        "msg_intro": "Something bothering you, or an idea you would rather not say in person? Write to the administration anonymously.",
        "msg_p1": "No name and no room number are sent, and nothing about your phone is stored with the message.",
        "msg_p2": "Photos are cleaned on your phone before sending (hidden data such as location is removed).",
        "msg_p3": "There is no reply, so nobody can trace it back. Changes simply happen.",
        "msg_text_label": "Your message",
        "msg_text_ph": "What would you like to tell the administration?",
        "msg_send": "Send anonymously",
        "msg_sent_title": "Thank you!",
        "msg_sent_text": "Your message has arrived anonymously.",
        "msg_another": "Write another message",
        "msg_inbox": "Messages",
        "msg_f_new": "New",
        "msg_f_todo": "To-do",
        "msg_f_read": "Read",
        "msg_to_todo": "To-do",
        "msg_to_read": "Read",
        "msg_done": "Done",
        "msg_delete_confirm": "Delete this message?",
        "msg_todo_hint": "To-do items disappear automatically after 3 months.",
        "msg_read_hint": "Read messages stay here for 1 day only (in case “Read” was tapped by mistake), then they are deleted.",
        "msg_empty": "No messages here.",
        "msg_back_admin": "← Back to administration",
        "msg_home_one": "1 new message",
        "msg_home_many": "{n} new messages",
        "m_your_laundry": "your laundry",
        "m_your_reservation": "your reservation",
        "m_not_yours_end": "This is not your booking. End it anyway?",
        "m_not_yours_unreserve": "This is not your reservation. Cancel it anyway?",
        "m_not_yours_start": "Reserved until {time} for someone else. Start anyway?",
        "sec_unlock": "Unlock coordination",
        "sec_unlock_hint": "Coordinator tools of this section (e.g. editing texts and settings) need the section PIN. This phone remembers it.",
        "sec_unlocked": "Coordination unlocked · change PIN",
        "sec_new_pin": "New PIN (4 digits)",
        "sec_lock_again": "Lock again on this phone",
        "sec_admin_title": "Section PINs (coordinators)",
        "sec_admin_hint": "Each section's coordinator tools need its PIN (start: 1111). Here you can set a new PIN without the old one, e.g. for new coordinators or a forgotten PIN.",
        "sec_names": {"laundry": "Washing machines", "shelf": "Exchange shelf", "activities": "Activities", "duties": "House duties"},
        "kd_pin_old": "Current PIN",
        "kd_pin_admin_hint": "As administration you can set a new PIN without the current one (e.g. if it was forgotten).",
        "kd_pin_on": "This floor is protected with a PIN.",
        "kd_pin_off": "This floor has no PIN.",
        "kd_pin_title": "Floor {floor} is protected",
        "kd_pin_prompt": "Enter the floor PIN. This phone remembers it.",
        "kd_pin_open": "Open",
        "kd_pin_wrong": "Wrong PIN. Please try again.",
        "kd_locked": "PIN",
        "kd_delete_plan": "Delete the whole rota",
        "kd_delete_confirm": "Really delete the whole kitchen duty rota of this floor, including all swaps? (It can be undone under “Changes”.)",
        "kd_back_floor": "← Back to floor {floor}",
        "kd_back_floors": "← All floors",
        "kd_plan_title": "Edit rota · Floor {floor}",
        "kd_plan_intro": "Enter how many rooms take part, then the rooms in their order (usually room numbers, e.g. 503 or 506a). From the start week on, the rota repeats in this order.",
        "kd_plan_count": "Number of rooms",
        "kd_plan_names": "Rooms in order",
        "kd_plan_room": "Room {n}",
        "kd_plan_start": "From which week on?",
        "kd_this_week_sfx": "this week",
        "kd_next_week_sfx": "next week",
        "kd_plan_samecount": "Same number as now: the current order is filled in, change only what is different.",
        "kd_plan_newcount": "New number: please enter all rooms again.",
        "kd_preview_btn": "Preview",
        "kd_preview_title": "Check the new rota",
        "kd_preview_from": "From {when}:",
        "kd_preview_first": "Has duty in the start week",
        "kd_preview_first_hint": "Filled in automatically: the room after whoever had the week before. Only change it if you want to restart elsewhere.",
        "kd_preview_update": "Update preview",
        "kd_keep_swaps": "{n} one-off swap(s) still fit and stay:",
        "kd_drop_swaps": "{n} one-off swap(s) no longer fit and will be removed (swap again if needed):",
        "kd_save_plan": "Save rota",
        "kd_back_edit": "Back",
        "kd_swap_title": "Swap once · Floor {floor}",
        "kd_swap_intro": "Tap the days to swap. For a swap, choose days of both rooms (e.g. your Monday and Ana's Monday). The colours change only for these days.",
        "kd_swap_btn": "Swap these days",
        "kd_cover_label": "Or: these days are taken over by",
        "kd_cover_btn": "Take over",
        "kd_more_weeks": "Show more weeks",
        "kd_offered": "Swap offered",
        "kd_offer_hint": "Can't do some of your days? Select them and offer them for a swap: they get a yellow dot, so others can ask you.",
        "kd_offer_btn": "Offer to swap",
        "kd_unoffer_btn": "Withdraw offer",
        "kd_swap_need_two": "For a swap, choose days of exactly two different rooms.",
        "kd_cover_same": "Choose days that do not already belong to that room.",
        "kd_log_plan": "New rota from {when}: {chain}",
        "kd_log_delete": "Rota deleted",
        "kd_log_swap": "Swap: {a} ↔ {b}",
        "kd_log_cover": "{room} takes over {days}",
        "kd_log_removed": "({n} swap(s) removed)",
    },
    "de": {
        "floors_nav": "Etagen",
        "floors_title": "Etagen",
        "floors_intro": "Küchendienst-Plan und Etagenkasse für jede Etage.",
        "floor_name": "Etage {floor}",
        "floor_card_desc": "Küchendienst & Etagenkasse",
        "kd_home_title": "Küchendienst · Etage {floor}",
        "kd_home_now": "Diese Woche: {room}",
        "kd_none_now": "Diese Woche kein Küchendienst geplant",
        "kd_you_now": "Du bist diese Woche dran!",
        "kd_you_soon": "Du bist dran ab {when}",
        "kd_heading": "Küchendienst",
        "kd_this_week": "Diese Woche",
        "kd_your_turn": "Du bist dran",
        "kd_no_plan": "Noch kein Plan. Lege ihn unter „Plan bearbeiten“ an: Zimmer in der richtigen Reihenfolge und die erste Woche eintragen.",
        "kd_edit_plan": "Plan bearbeiten",
        "kd_swap_once": "Einmal tauschen",
        "kd_changes": "Änderungen",
        "kd_no_changes": "Noch keine Änderungen.",
        "kd_undo": "Letzte Änderung rückgängig",
        "kd_undo_confirm": "Die letzte Änderung am Küchendienst-Plan rückgängig machen?",
        "kd_today": "Heute",
        "kd_prev": "Voriger Monat",
        "kd_next": "Nächster Monat",
        "kd_my_room": "Mein Zimmer",
        "kd_pick_room": "– Zimmer wählen –",
        "kd_my_room_hint": "Ist das deine Etage? Wähle einmal dein Zimmer: Deine Tage werden hervorgehoben und die Startseite zeigt deinen Küchendienst.",
        "kd_my_room_set": "Mein Zimmer: {room}",
        "kd_change": "ändern",
        "kd_forget": "Das ist nicht meine Etage",
        "kd_save": "Speichern",
        "kd_info_heading": "Was zum Küchendienst gehört",
        "kd_info_empty": "Noch keine Beschreibung.",
        "kd_info_edit": "Text bearbeiten",
        "kd_info_hint": "Tipp: Zeilen mit '- ' beginnen für Aufzählungspunkte.",
        "kd_budget": "Etagenkasse",
        "kd_settings": "Einstellungen der Etage",
        "kd_pin_label": "PIN für diese Etage (4 Ziffern, leer lassen für keinen PIN)",
        "kd_pin_save": "PIN speichern",
        "msg_nav": "Anonyme Nachricht",
        "su_create_label": "Eintragliste (optional): Was sollen die Leute eintragen?",
        "su_create_ph": "z. B. Allergie, Ich bringe mit, Zimmer + Uhrzeit",
        "su_create_hint": "Fügt unter dem Beitrag eine Liste Name | deine Spalte hinzu. Alle tragen ihre eigene Zeile ein.",
        "su_name": "Name",
        "su_add": "Eintragen",
        "su_print": "Liste drucken",
        "su_back": "← Zurück zum Beitrag",
        "su_not_yours": "Das ist nicht deine Zeile. Trotzdem ändern?",
        "slot_create": "Zeitslots hinzufügen (z. B. Zimmerkontrolle)",
        "slot_create_hint": "Bewohnerinnen wählen in einem kompakten Raster einen Termin pro Zimmer. Tage leer lassen für keine Zeitslots.",
        "slot_day_n": "Tag {n}",
        "slot_from": "Von",
        "slot_to": "Bis",
        "slot_len": "Länge pro Termin",
        "slot_yours": "Dein Termin",
        "slot_free_btn": "Freigeben",
        "slot_free_confirm": "Termin wirklich freigeben?",
        "slot_over": "Alle Termine sind vorbei.",
        "slot_oclock": "Uhr",
        "slot_free_word": "frei",
        "slot_forgot_label": "Ist das dein Termin? Zum Freigeben Zimmernummer eingeben",
        "slot_move_q": "Termin von {from} auf diese Zeit verschieben?",
        "slot_room_label": "Zimmer",
        "slot_take_btn": "Termin nehmen",
        "slot_move_btn": "Verschieben",
        "slot_ablauf": "Ablauf (vergebene Termine)",
        "slot_back": "← Zurück zur Ankündigung",
        "slot_count": "Termine vergeben",
        "slot_print": "Drucken",
        "slot_excel": "Als Excel herunterladen",
        "slot_done_hint": "Tippe eine Zeile an, um sie als erledigt zu markieren (nur für dich sichtbar).",
        "slot_none_taken": "Noch keine Termine vergeben.",
        "slot_col_time": "Uhrzeit",
        "slot_col_room": "Zimmer",
        "slot_col_notes": "Notizen",
        "slot_missing": "Zimmer ohne Termin:",
        "doc_heading": "Dokumente",
        "doc_manage": "Dokumente verwalten",
        "doc_title_label": "Titel",
        "doc_title_ph": "z. B. Brandschutzordnung",
        "doc_replace": "Datei ersetzen",
        "doc_delete_confirm": "Dieses Dokument löschen?",
        "doc_full": "10 Dokumente sind das Maximum. Lösche eines, um ein neues hinzuzufügen.",
        "ev_date_label": "Datum (optional)",
        "ev_time_label": "Uhrzeit (optional)",
        "ev_today": "heute",
        "ev_tomorrow": "morgen",
        "ev_past": "vorbei",
        "ev_next": "Nächste Aktivität",
        "ev_none": "Noch kein Datum",
        "ev_add": "Datum eintragen",
        "ev_change": "ändern",
        "ev_clear": "Datum entfernen",
        "ev_autodelete_hint": "3 Tage nach dem Datum wird diese Mini-Aktivität automatisch entfernt (Koordination kann sie 1 Tag lang wiederherstellen).",
        "view_by_cat": "Nach Aktivität",
        "view_soon": "Nächster Termin",
        "view_new": "Zuletzt hinzugefügt",
        "bin_title": "Papierkorb",
        "bin_hint": "Gelöschte Aktivitäten und Mini-Aktivitäten sowie Mini-Aktivitäten, die 3 Tage nach ihrem Datum automatisch entfernt wurden. Sie können 1 Tag lang wiederhergestellt werden, danach sind sie endgültig weg.",
        "bin_whole_activity": "ganze Aktivität",
        "bin_restore": "Wiederherstellen",
        "msg_tile": "Nachricht an die Verwaltung",
        "msg_title": "Anonyme Nachricht an die Verwaltung",
        "msg_intro": "Stört dich etwas, oder hast du eine Idee, die du lieber nicht persönlich sagen möchtest? Schreib der Verwaltung anonym.",
        "msg_p1": "Es werden weder Name noch Zimmernummer gesendet, und nichts über dein Handy wird mit der Nachricht gespeichert.",
        "msg_p2": "Fotos werden vor dem Senden auf deinem Handy bereinigt (versteckte Daten wie der Standort werden entfernt).",
        "msg_p3": "Es gibt keine Antwort, damit nichts zurückverfolgt werden kann. Änderungen passieren einfach.",
        "msg_text_label": "Deine Nachricht",
        "msg_text_ph": "Was möchtest du der Verwaltung mitteilen?",
        "msg_send": "Anonym senden",
        "msg_sent_title": "Danke!",
        "msg_sent_text": "Deine Nachricht ist anonym angekommen.",
        "msg_another": "Noch eine Nachricht schreiben",
        "msg_inbox": "Nachrichten",
        "msg_f_new": "Neu",
        "msg_f_todo": "To-do",
        "msg_f_read": "Gelesen",
        "msg_to_todo": "To-do",
        "msg_to_read": "Gelesen",
        "msg_done": "Erledigt",
        "msg_delete_confirm": "Diese Nachricht löschen?",
        "msg_todo_hint": "To-do-Einträge verschwinden automatisch nach 3 Monaten.",
        "msg_read_hint": "Gelesene Nachrichten bleiben nur 1 Tag hier (falls „Gelesen“ versehentlich getippt wurde), dann werden sie gelöscht.",
        "msg_empty": "Hier sind keine Nachrichten.",
        "msg_back_admin": "← Zurück zur Verwaltung",
        "msg_home_one": "1 neue Nachricht",
        "msg_home_many": "{n} neue Nachrichten",
        "m_your_laundry": "deine Wäsche",
        "m_your_reservation": "deine Reservierung",
        "m_not_yours_end": "Das ist nicht deine Buchung. Trotzdem beenden?",
        "m_not_yours_unreserve": "Das ist nicht deine Reservierung. Trotzdem stornieren?",
        "m_not_yours_start": "Bis {time} für jemand anderen reserviert. Trotzdem starten?",
        "sec_unlock": "Koordination freischalten",
        "sec_unlock_hint": "Die Koordinations-Werkzeuge dieses Bereichs (z. B. Texte und Einstellungen bearbeiten) brauchen den Bereichs-PIN. Dieses Handy merkt ihn sich.",
        "sec_unlocked": "Koordination freigeschaltet · PIN ändern",
        "sec_new_pin": "Neuer PIN (4 Ziffern)",
        "sec_lock_again": "Auf diesem Handy wieder sperren",
        "sec_admin_title": "Bereichs-PINs (Koordination)",
        "sec_admin_hint": "Die Koordinations-Werkzeuge jedes Bereichs brauchen dessen PIN (Start: 1111). Hier kannst du einen neuen PIN ohne den alten festlegen, z. B. für neue Koordinatorinnen oder einen vergessenen PIN.",
        "sec_names": {"laundry": "Waschmaschinen", "shelf": "Tauschschrank", "activities": "Aktivitäten", "duties": "Hausdienste"},
        "kd_pin_old": "Bisheriger PIN",
        "kd_pin_admin_hint": "Als Verwaltung kannst du einen neuen PIN ohne den bisherigen festlegen (z. B. wenn er vergessen wurde).",
        "kd_pin_on": "Diese Etage ist mit einem PIN geschützt.",
        "kd_pin_off": "Diese Etage hat keinen PIN.",
        "kd_pin_title": "Etage {floor} ist geschützt",
        "kd_pin_prompt": "Gib den PIN der Etage ein. Dieses Handy merkt ihn sich.",
        "kd_pin_open": "Öffnen",
        "kd_pin_wrong": "Falscher PIN. Bitte noch einmal versuchen.",
        "kd_locked": "PIN",
        "kd_delete_plan": "Ganzen Plan löschen",
        "kd_delete_confirm": "Den ganzen Küchendienst-Plan dieser Etage samt aller Tausche wirklich löschen? (Kann unter „Änderungen“ rückgängig gemacht werden.)",
        "kd_back_floor": "← Zurück zu Etage {floor}",
        "kd_back_floors": "← Alle Etagen",
        "kd_plan_title": "Plan bearbeiten · Etage {floor}",
        "kd_plan_intro": "Gib ein, wie viele Zimmer mitmachen, und dann die Zimmer in ihrer Reihenfolge (meist Zimmernummern, z. B. 503 oder 506a). Ab der Startwoche wiederholt sich der Plan in dieser Reihenfolge.",
        "kd_plan_count": "Anzahl der Zimmer",
        "kd_plan_names": "Zimmer in Reihenfolge",
        "kd_plan_room": "Zimmer {n}",
        "kd_plan_start": "Ab welcher Woche?",
        "kd_this_week_sfx": "diese Woche",
        "kd_next_week_sfx": "nächste Woche",
        "kd_plan_samecount": "Gleiche Anzahl wie bisher: Die aktuelle Reihenfolge ist eingetragen, ändere nur, was anders ist.",
        "kd_plan_newcount": "Neue Anzahl: Bitte alle Zimmer neu eintragen.",
        "kd_preview_btn": "Vorschau",
        "kd_preview_title": "Neuen Plan prüfen",
        "kd_preview_from": "Ab {when}:",
        "kd_preview_first": "In der Startwoche dran",
        "kd_preview_first_hint": "Automatisch ausgefüllt: das Zimmer nach dem, das in der Woche davor dran war. Nur ändern, wenn der Plan woanders neu beginnen soll.",
        "kd_preview_update": "Vorschau aktualisieren",
        "kd_keep_swaps": "{n} Einzeltausch(e) passen weiterhin und bleiben:",
        "kd_drop_swaps": "{n} Einzeltausch(e) passen nicht mehr und werden entfernt (bei Bedarf neu tauschen):",
        "kd_save_plan": "Plan speichern",
        "kd_back_edit": "Zurück",
        "kd_swap_title": "Einmal tauschen · Etage {floor}",
        "kd_swap_intro": "Tippe die Tage an, die getauscht werden. Für einen Tausch wähle Tage von beiden Zimmern (z. B. deinen Montag und Anas Montag). Die Farben ändern sich nur an diesen Tagen.",
        "kd_swap_btn": "Diese Tage tauschen",
        "kd_cover_label": "Oder: Diese Tage übernimmt",
        "kd_cover_btn": "Übernehmen",
        "kd_more_weeks": "Mehr Wochen anzeigen",
        "kd_offered": "Tausch angeboten",
        "kd_offer_hint": "Kannst du an deinen Tagen nicht? Wähle sie aus und biete sie zum Tausch an: Sie bekommen einen gelben Punkt, damit andere dich fragen können.",
        "kd_offer_btn": "Tausch anbieten",
        "kd_unoffer_btn": "Angebot zurücknehmen",
        "kd_swap_need_two": "Für einen Tausch wähle Tage von genau zwei verschiedenen Zimmern.",
        "kd_cover_same": "Wähle Tage, die nicht schon zu diesem Zimmer gehören.",
        "kd_log_plan": "Neuer Plan ab {when}: {chain}",
        "kd_log_delete": "Plan gelöscht",
        "kd_log_swap": "Tausch: {a} ↔ {b}",
        "kd_log_cover": "{room} übernimmt {days}",
        "kd_log_removed": "({n} Tausch(e) entfernt)",
    },
}
for _lang in ("en", "de"):
    TEXT[_lang].update(FLOOR_TEXT[_lang])

with db:
    ensure_floors()
    ensure_section_pins()
    # The single house rules PDF of earlier versions becomes the first of up to 10 documents.
    if not db.execute("SELECT 1 FROM docs").fetchone():
        old = db.execute("SELECT filename, data FROM documents WHERE key='house_rules'").fetchone()
        if old and old["data"]:
            db.execute("INSERT INTO docs(title, filename, data, position, updated_at) VALUES ('Hausordnung', ?, ?, 1, ?)",
                       (old["filename"] or "Hausordnung.pdf", old["data"], int(time.time())))
            db.execute("DELETE FROM documents WHERE key='house_rules'")


class Portal(BaseHTTPRequestHandler):
    timeout = 30  # drop connections that stall, so one slow phone cannot block the others

    def log_message(self, *args):
        pass

    def reply(self, body, status=200, mime="text/html; charset=utf-8", cache="no-store", etag=None):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        if etag and status == 200 and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return
        gz = False
        textual = mime.startswith("text/") or "javascript" in mime or "json" in mime or "svg" in mime
        if textual and len(data) > 800 and "gzip" in self.headers.get("Accept-Encoding", ""):
            data = gzip.compress(data, 6, mtime=0)
            gz = True
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        if textual:
            self.send_header("Vary", "Accept-Encoding")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        for c in getattr(self, "pending_cookies", ()):
            self.send_header("Set-Cookie", c + ("; Secure" if SECURE_COOKIES else ""))  # internal site: keep it out of search engines
        if mime.startswith("text/html"):
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def image(self, data):
        """Send a stored photo. Phones reuse it for 10 minutes without asking again (fast tab switching),
        then only re-check it (cheap 304). Short enough that a replaced photo shows up soon."""
        etag = '"%s"' % hashlib.blake2b(data, digest_size=10).hexdigest()
        return self.reply(data, mime="image/jpeg", cache="private, max-age=600", etag=etag)

    def client_ip(self):
        """Visitor address, used to pause logins after too many wrong passwords or PINs.
        Behind the web host's proxy, only trust what the proxy itself wrote: X-Real-IP, or else the LAST
        X-Forwarded-For entry. The first entries can be typed in by the visitor, which would let someone
        pretend to be a new phone on every guess."""
        if TRUST_PROXY:
            real = self.headers.get("X-Real-IP", "").strip()
            if real:
                return real
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[-1].strip()
        return self.client_address[0]

    def serve_static(self, parsed):
        name = STATIC_ALIASES.get(parsed.path) or parsed.path[len("/static/"):]
        base = STATIC.resolve()
        try:
            file = (STATIC / name).resolve()
        except (OSError, ValueError):
            return self.reply("", 404)
        if base not in file.parents or not file.is_file() or file.suffix.lower() not in STATIC_TYPES:
            return self.reply("", 404)
        st = file.stat()
        etag = 'W/"%x-%x"' % (st.st_mtime_ns, st.st_size)
        versioned = "v=" in (parsed.query or "")
        cache = "public, max-age=31536000, immutable" if versioned else ("public, max-age=604800" if file.suffix == ".woff2" else "no-cache")
        return self.reply(file.read_bytes(), mime=STATIC_TYPES[file.suffix.lower()], cache=cache, etag=etag)

    def fail_500(self):
        try:
            t = TEXT[self.lang()]
            self.reply(page(t["server_error"], f'<p>{t["server_error_body"]}</p><p><a href="/">{t["back_overview"]}</a></p>',
                            lang=self.lang()), 500)
        except Exception:
            pass

    def do_GET(self):
        try:
            if not host_allowed(self.headers.get("Host", "")):
                return self.reply("", 403)
            parsed = urlparse(self.path)
            if parsed.path.startswith("/static/") or parsed.path in STATIC_ALIASES:
                return self.serve_static(parsed)
            with DB_LOCK:
                self._get()
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception:
            traceback.print_exc()
            self.fail_500()

    def do_POST(self):
        try:
            host = self.headers.get("Host", "")
            if not host_allowed(host) or not origin_allowed(self.headers.get("Origin", ""), host):
                return self.reply("", 403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.reply("", 400)
            if size < 0 or size > 12000000:
                return self.reply(TEXT[self.lang()]["photo_too_large"], 413)
            self._raw_body = self.rfile.read(size)
            with DB_LOCK:
                self._post()
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception:
            traceback.print_exc()
            self.fail_500()

    def _cookies(self):
        jar = cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except cookies.CookieError:
            pass
        return jar

    def activity_view(self, default, board=False):
        """Chosen activities filter (?view=...); the phone remembers it in a cookie."""
        name = "actview_b" if board else "actview"
        allowed = ("soon", "new") if board else ("cat", "soon", "new")
        q = parse_qs(urlparse(self.path).query).get("view", [""])[0]
        if q in allowed:
            self.pending_cookies = getattr(self, "pending_cookies", []) + [
                f"{name}={q}; SameSite=Strict; Path=/; Max-Age=31536000"]
            return q
        jar = self._cookies()
        return jar[name].value if name in jar and jar[name].value in allowed else default

    def my_floor(self):
        """(floor, room) this phone chose under 'Mein Zimmer', or (None, '')."""
        jar = self._cookies()
        try:
            f_str, room = jar["myfloor"].value.split(":", 1)
            f = int(f_str)
            return (f, unquote(room)) if f in FLOORS and room else (None, "")
        except (KeyError, ValueError):
            return None, ""

    def section_ok(self, key, level):
        """Coordinator tools of a section: admins always; Coordinators after entering the section PIN on this phone."""
        if level == "admin":
            return True
        if level != "dienstleiter":
            return False
        jar = self._cookies()
        return ("sp_" + key) in jar and hmac.compare_digest(jar["sp_" + key].value, section_pass(key))

    def section_tools_html(self, key, t, level):
        """For Coordinators: unlock box (locked) or 'change PIN / lock again' (unlocked). Nothing for residents/admins."""
        if level != "dienstleiter":
            return ""
        hidden = f'<input type="hidden" name="key" value="{key}"><input type="hidden" name="next" value="{SECTION_PATHS[key]}">'
        pin_in = ('<input name="{n}" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" autocomplete="off" '
                  'class="kd-pin-input" required>')
        if not self.section_ok(key, level):
            return (f'<details class="drawer-box sec-lock"><summary>🔒 {esc(t["sec_unlock"])}</summary><div class="drawer-body">'
                    f'<p class="edit-hint">{esc(t["sec_unlock_hint"])}</p>'
                    + form("section-unlock", hidden + f'<label>PIN{pin_in.format(n="pin")}</label>' + button(t["kd_pin_open"]))
                    + "</div></details>")
        return (f'<details class="drawer-box sec-lock"><summary>🔓 {esc(t["sec_unlocked"])}</summary><div class="drawer-body">'
                + form("section-pin", hidden
                       + f'<label>{esc(t["kd_pin_old"])}{pin_in.format(n="old_pin")}</label>'
                       + f'<label>{esc(t["sec_new_pin"])}{pin_in.format(n="pin")}</label>' + button(t["kd_pin_save"], "btn-sm"))
                + form("section-lock", hidden + button(t["sec_lock_again"], "btn-secondary btn-sm"), extra='class="sec-relock"')
                + "</div></details>")

    def floor_allowed(self, floor, is_admin):
        """Admins always; everyone else (Coordinators too) only if the floor has no PIN or this phone entered it."""
        if is_admin or not floor["pin"]:
            return True
        jar = self._cookies()
        key = "fl%d" % floor["id"]
        return key in jar and hmac.compare_digest(jar[key].value, floor_pass(floor))

    def floor_preview_page(self, t, lang, f, plan, kept, removed, is_admin):
        names, first, start = plan["names"], plan["first"], plan["start"]
        hues = kd_hues(f)
        chain = " → ".join(f'<span class="kd-chip" style="--h:{kd_hue(hues, names[(first + i) % len(names)])}">'
                           f'{esc(names[(first + i) % len(names)])}</span>' for i in range(len(names)))
        hidden = f'<input type="hidden" name="floor" value="{f}"><input type="hidden" name="start" value="{start.isoformat()}">'
        hidden += "".join(f'<input type="hidden" name="names" value="{esc(n)}">' for n in names)
        opts = "".join(f'<option value="{i}"{" selected" if i == first else ""}>{esc(n)}</option>' for i, n in enumerate(names))
        swaps = ""
        if kept:
            swaps += f'<p class="kd-keep">{esc(t["kd_keep_swaps"].format(n=len(kept)))}</p><ul class="kd-swaplist">' + \
                "".join(f"<li>{esc(lbl)}</li>" for _, lbl in kept) + "</ul>"
        if removed:
            swaps += f'<p class="kd-drop">{esc(t["kd_drop_swaps"].format(n=len(removed)))}</p><ul class="kd-swaplist">' + \
                "".join(f"<li>{esc(lbl)}</li>" for _, lbl in removed) + "</ul>"
        body = (f'<section class="kd-section"><p class="kd-preview-from">{esc(t["kd_preview_from"].format(when=kd_short(start, lang) + str(start.year)))}</p>'
                f'<div class="kd-chain">{chain}</div>'
                + form("floor-plan", hidden
                       + f'<label>{esc(t["kd_preview_first"])}<select name="first" class="kd-first">{opts}</select>'
                       f'<small class="edit-hint">{esc(t["kd_preview_first_hint"])}</small></label>{swaps}'
                       f'<div class="kd-swap-actions"><button type="submit" name="action" value="save">{esc(t["kd_save_plan"])}</button>'
                       f'<button type="submit" name="action" value="preview" class="btn-secondary kd-refresh">{esc(t["kd_preview_update"])}</button>'
                       f'<button type="button" class="btn-secondary js-back">{esc(t["kd_back_edit"])}</button></div>')
                + "</section>" + asset_script("floors.js"))
        nav = form("logout", button(
            '<svg class="logout-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M9 4H5v16h4 M16 8l4 4-4 4 M20 12H9"/></svg>'
            f'<span class="logout-label">{t["logout"]}</span>'))
        return page(t["kd_preview_title"], body, nav, lang=lang, current_path=f"/etagen/{f}/plan", compact_title=True,
                    level=self.access_level(), topnav=site_nav(t, "floors", is_admin), tabbar=tab_bar(t, "floors", is_admin))

    def voter_id(self):
        """Anonymous id of this phone/browser for poll votes (a random cookie, no name)."""
        jar = self._cookies()
        value = jar["voter"].value if "voter" in jar else ""
        return value if re.fullmatch(r"[A-Za-z0-9_-]{16,64}", value or "") else ""

    def token(self):
        jar = self._cookies()
        return jar["session"].value if "session" in jar else ""

    def lang(self):
        jar = self._cookies()
        if "lang" in jar:
            return jar["lang"].value if jar["lang"].value in ("en", "de") else "en"
        for part in self.headers.get("Accept-Language", "").split(","):
            code = part.split(";")[0].strip().lower()[:2]
            if code in ("de", "en"):
                return code
        return "en"

    def role(self):
        name, until = sessions.get(self.token(), ("", 0))
        return name if until > time.time() else ""

    def access_level(self):
        r = self.role()
        if not r:
            return ""
        if r == "residents":
            return "residents"
        if r == "dienstleiter":
            return "dienstleiter"
        return "admin"

    def redirect(self, path="/", cookie=None, lang_cookie=None, max_age=None, voter_cookie=None, extra_cookies=()):
        self.send_response(303)
        secure = "; Secure" if SECURE_COOKIES else ""
        for c in extra_cookies or ():
            self.send_header("Set-Cookie", c + secure)
        if voter_cookie:
            self.send_header("Set-Cookie", "voter=" + voter_cookie + "; HttpOnly; SameSite=Strict; Path=/; Max-Age=34560000" + secure)
        if cookie is not None:
            life = "; Max-Age=%d" % max_age if (cookie and max_age) else ("; Max-Age=0" if not cookie else "")
            self.send_header("Set-Cookie", "session=" + cookie + "; HttpOnly; SameSite=Strict; Path=/" + life + secure)
        if lang_cookie is not None:
            self.send_header("Set-Cookie", "lang=" + lang_cookie + "; SameSite=Strict; Path=/; Max-Age=31536000" + secure)
        self.send_header("Location", path)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _get(self):
        parsed = urlparse(self.path)
        path = parsed.path
        lang = self.lang()
        t = TEXT[lang]

        if path == "/lang":
            qs = parse_qs(parsed.query)
            choice = qs.get("set", ["en"])[0]
            dest = qs.get("next", ["/"])[0]
            if choice not in ("en", "de"):
                choice = "en"
            dest = local_path(dest)
            return self.redirect(dest, lang_cookie=choice)

        role = self.role()
        level = self.access_level()
        is_admin = level == "admin"
        can_manage_general = level in ("admin", "dienstleiter")
        can_manage_guestroom = is_admin
        can_manage_rules_news = is_admin
        can_manage_passwords = is_admin
        can_shelf = self.section_ok("shelf", level)
        can_laundry = self.section_ok("laundry", level)
        can_act = self.section_ok("activities", level)
        can_duties = self.section_ok("duties", level)

        if path == "/app":
            return self.reply(page(t["install_title"], install_page_html(t), lang=lang, current_path=path,
                                   level=level, tabbar=tab_bar(t, "", can_manage_passwords) if role else ""))

        if not role:
            if path not in ("/", "/dienstleiter", "/admin"):
                return self.reply(t["please_login"], 403)
            if path == "/admin":
                login_fields = field(t["admin_account"], "account")
                panel_title = t["admin"]
                switch_links = (
                    f'<span class="role-switch-links">'
                    f'<a href="/">{t["residents"]}</a> · '
                    f'<a href="/dienstleiter">{t["dienstleiter"]}</a>'
                    f"</span>"
                )
            elif path == "/dienstleiter":
                login_fields = '<input type="hidden" name="account" value="dienstleiter">'
                panel_title = t["dienstleiter_access"]
                switch_links = (
                    f'<span class="role-switch-links">'
                    f'<a href="/">{t["residents"]}</a> · '
                    f'<a href="/admin">{t["admin"]}</a>'
                    f"</span>"
                )
            else:
                login_fields = '<input type="hidden" name="account" value="residents">'
                panel_title = t["resident_access"]
                switch_links = (
                    f'<span class="role-switch-links">'
                    f'<a href="/dienstleiter">{t["dienstleiter"]}</a> · '
                    f'<a href="/admin">{t["admin"]}</a>'
                    f"</span>"
                )
            body = panel(
                panel_title,
                form("login", login_fields + field(t["password"], "password", "password") + button(t["login"])),
            )
            return self.reply(page(t["welcome"], body, switch_links, lang=lang, current_path=path))

        if path.startswith("/foto/"):
            row = db.execute("SELECT image, thumb FROM items WHERE id=?", (path[6:],)).fetchone()
            if not row:
                return self.reply("", 404)
            small = "t=1" in (parsed.query or "").split("&") and row["thumb"]
            return self.image(row["thumb"] if small else row["image"])

        if path.startswith("/note-foto/") and path[11:].isdigit():
            row = db.execute("SELECT image, thumb, kind FROM note_photos WHERE id=?", (int(path[11:]),)).fetchone()
            if not row or (row["kind"] == "msg" and self.access_level() != "admin"):
                return self.reply("", 404)
            small = "t=1" in (parsed.query or "").split("&") and row["thumb"]
            return self.image(row["thumb"] if small else row["image"])

        if path.startswith("/room-foto/"):
            row = db.execute("SELECT image FROM rooms WHERE id=?", (path[11:],)).fetchone()
            if not row:
                return self.reply("", 404)
            if row["image"]:
                return self.image(row["image"])
            return self.reply(PLACEHOLDER_ROOM_SVG, mime="image/svg+xml")

        if path.startswith("/act-foto/"):
            row = db.execute("SELECT image FROM activities WHERE id=?", (path[10:],)).fetchone()
            return self.image(row[0]) if row else self.reply("", 404)

        if path.startswith("/act-gallery-foto/"):
            row = db.execute("SELECT image FROM activity_photos WHERE id=?", (path[18:],)).fetchone()
            return self.image(row[0]) if row else self.reply("", 404)

        if path.startswith("/mini-foto/"):
            row = db.execute("SELECT image FROM mini_activities WHERE id=?", (path[11:],)).fetchone()
            return self.image(row[0]) if row else self.reply("", 404)

        if path.startswith("/receipt-foto/"):
            row = db.execute("SELECT image FROM mini_log_photos WHERE id=?", (path[14:],)).fetchone()
            return self.image(row[0]) if row else self.reply("", 404)

        if path == "/hausordnung.pdf" or (path.startswith("/dokument/") and path[10:].isdigit()):
            if path == "/hausordnung.pdf":   # old link: the first document
                row = db.execute("SELECT filename, data FROM docs ORDER BY position, id LIMIT 1").fetchone()
            else:
                row = db.execute("SELECT filename, data FROM docs WHERE id=?", (int(path[10:]),)).fetchone()
            if not row or not row["data"]:
                return self.reply(t["page_unavailable"], 404)
            fname = "".join(c for c in (row["filename"] or "Hausordnung.pdf") if c >= " " and c not in '"\\')
            # Header lines only carry plain Latin-1 text: send a simple fallback name plus the exact name (RFC 6266),
            # so a file called e.g. "Mülltrennung – Plan.pdf" still opens instead of breaking the reply.
            plain = fname.encode("latin-1", "replace").decode("latin-1").replace("?", "_")
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'inline; filename="{plain}"; filename*=UTF-8\'\'{quote(fname)}')
            self.send_header("Content-Length", str(len(row["data"])))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(row["data"])
            return

        nav = form("logout", button(
            '<svg class="logout-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M9 4H5v16h4 M16 8l4 4-4 4 M20 12H9"/></svg>'
            f'<span class="logout-label">{t["logout"]}</span>'))
        section = nav_section(path)
        links = site_nav(t, section, can_manage_passwords)
        tabbar = tab_bar(t, section, can_manage_passwords)

        full_current_path = path + (f"?{parsed.query}" if parsed.query else "")

        if path == "/":
            cards = [
                (t["shelf"], t["card_shelf_desc"], "objekte", "shelf", 1),
                (t["guest_room"], t["card_guest_desc"], "gast", "guest", 2),
                (t["house_duties"], t["card_duties_desc"], "dienste", "duties", 3),
                (t["laundry"], t["card_laundry_desc"], "wasch", "laundry", 5),
                (t["rules_card_title"], t["card_rules_desc"], "regeln", "rules", 6),
                (t["activities_title"], t["card_activities_desc"], "aktivitaeten", "activities", 7),
                (t["floors_title"], "", "etagen", "floors", 3),
                (t["msg_tile"], "", "nachricht", "message", 4),
            ]
            if can_manage_passwords:
                cards.append((t["admin_settings"], t["card_admin_desc"], "admin", "admin", 4))
            with db:
                sync_machines()
            body = (
                f'<h2 class="home-heading">{esc(t["home_right_now"])}</h2>'
                + home_dashboard(t, lang, can_manage_guestroom,
                                 self._cookies()["myfloor"].value if "myfloor" in self._cookies() else "")
                + f'<h2 class="home-heading">{esc(t["home_all_sections"])}</h2>'
                + '<div class="grid">' + "".join(
                    f'<a class="card card-theme-{theme}" href="/{url}">'
                    f'<span class="card-icon"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="{TAB_ICONS[icon]}"/></svg></span>'
                    f'<span class="card-text"><h2>{title}</h2><p>{desc}</p></span>{CHEVRON}</a>'
                    for title, desc, url, icon, theme in cards
                ) + "</div>"
            )
            title = t["our_house"]

        elif path == "/objekte":
            title = t["shelf"]
            tags_map = get_tags_map()
            max_days = get_shelf_max_days()
            qs = parse_qs(parsed.query)
            selected_tags = [k for k in qs.get("tag", []) if k in tags_map]
            now = int(time.time())

            with db:
                purge_taken_items()
            intro_html = message_block("shelf_intro", lang, can_shelf, "/objekte")

            filter_checks = "".join(
                f'<label class="tag-check"><input type="checkbox" name="tag" value="{esc(k)}"'
                f'{" checked" if k in selected_tags else ""}><span>{esc(label_pair[1] if lang == "de" else label_pair[0])}</span></label>'
                for k, label_pair in tags_map.items()
            )
            filter_label = f"{t['filter_active']} ({len(selected_tags)})" if selected_tags else t["filter_btn"]
            filter_open = " open" if selected_tags else ""
            filter_ui = (
                f'<details class="filter-box"{filter_open}>'
                f"<summary>{esc(filter_label)}</summary>"
                f'<form method="get" action="/objekte" class="filter-form">'
                f'<div class="tag-grid">{filter_checks}</div>'
                f'<div class="filter-actions">'
                f'<button type="submit">{t["apply_filter"]}</button>'
                f'<a class="btn-secondary" href="/objekte">{t["show_all"]}</a>'
                f"</div></form></details>"
            )

            all_rows = list(db.execute("SELECT id, title, tags, created_at FROM items WHERE taken_at = 0 ORDER BY id DESC"))
            if selected_tags:
                rows = [r for r in all_rows if any(tg in selected_tags for tg in parse_tags(r["tags"], tags_map))]
            else:
                rows = all_rows

            cards_html = []
            for r in rows:
                age_days = max(0, (now - (r["created_at"] or now)) // 86400)
                is_overdue = can_shelf and age_days >= max_days
                overdue_cls = " overdue" if is_overdue else ""
                cards_html.append(
                    f'<a class="item-card{overdue_cls}" href="/objekte/{r["id"]}">'
                    f'<img src="/foto/{r["id"]}?t=1" alt="{esc(r["title"])}" loading="lazy" decoding="async">'
                    f'<div class="item-card-body">'
                    f'<h3>{esc(r["title"])}</h3>'
                    f"</div></a>"
                )

            gallery_html = '<div class="gallery-grid">' + "".join(cards_html) + "</div>" if cards_html else ""
            if not rows:
                empty_msg = t["no_filtered_items"] if selected_tags and all_rows else t["no_items"]
                gallery_html = f"<p>{empty_msg}</p>"

            upload_checks = "".join(
                f'<label class="tag-check"><input type="checkbox" name="tags" value="{esc(k)}">'
                f"<span>{esc(label_pair[1] if lang == 'de' else label_pair[0])}</span></label>"
                for k, label_pair in tags_map.items()
            )
            upload_hint_html = message_block("post_item_hint", lang, can_shelf, "/objekte")
            upload_drawer = (
                f'<details class="drawer-box">'
                f"<summary>{esc(t['post_item'])}</summary>"
                f'<div class="drawer-body">'
                f"{upload_hint_html}"
                + form(
                    "item",
                    f'<label>{t["photo_label"]}<input id="photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                    + field(t["item_title"], "title", extra='maxlength="120"')
                    + f'<label>{t["item_desc"]}<textarea name="description" rows="3" maxlength="900" placeholder="{esc(t["item_desc_ph"])}"></textarea></label>'
                    + f'<div class="tag-fieldset"><span class="field-title">{t["select_tags"]}</span>'
                    + f'<details class="tag-menu" id="tag-menu"><summary id="tag-menu-label" data-placeholder="{esc(t["choose_tags_menu"])}">{esc(t["choose_tags_menu"])}</summary>'
                    + f'<div class="tag-menu-panel"><div class="tag-grid">{upload_checks}</div></div></details></div>'
                    + '<input type="hidden" name="image" id="image"><input type="hidden" name="thumb" id="thumb">'
                    + f'<button type="submit" id="post-submit" disabled>{t["publish"]}</button>',
                    extra='id="shelf-upload-form"',
                )
                + "</div></details>"
            )

            admin_shelf_drawer = ""
            if can_shelf:
                confirm_rm_tag = esc(t["remove_tag_confirm"])
                tag_rows_html = "".join(
                    f'<div class="tag-admin-row">'
                    f"<span><strong>{esc(en_v)}</strong> / {esc(de_v)}</span>"
                    + form(
                        "remove-tag",
                        f'<input type="hidden" name="key" value="{esc(k)}">' + button(t["remove"], "btn-reject btn-sm"),
                        extra=f'onsubmit="return confirm(\'{confirm_rm_tag}\')"',
                    )
                    + "</div>"
                    for k, (en_v, de_v) in tags_map.items()
                )
                admin_shelf_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['manage_shelf_admin'])}</summary>"
                    f'<div class="drawer-body">'
                    + form(
                        "save-setting",
                        f'<input type="hidden" name="key" value="shelf_max_days">'
                        f'<input type="hidden" name="next" value="/objekte">'
                        f'<label>{esc(t["shelf_days_label"])}<input type="number" name="en" min="1" max="3650" value="{max_days}" required></label>'
                        + button(t["save"]),
                    )
                    + f'<hr class="drawer-sep"><h3>{esc(t["add_tag_title"])}</h3>'
                    + form(
                        "add-tag",
                        field(t["tag_en_label"], "en", extra='maxlength="50"')
                        + field(t["tag_de_label"], "de", extra='maxlength="50"')
                        + button(t["add_tag_btn"]),
                    )
                    + f'<hr class="drawer-sep"><h3>{esc(t["existing_tags_title"])}</h3>'
                    + f'<div class="tag-admin-list">{tag_rows_html}</div>'
                    + "</div></details>"
                )

            shelf_js = asset_script("photo.js")
            body = f'{intro_html}{filter_ui}{gallery_html}{upload_drawer}{taken_items_html(t)}{admin_shelf_drawer}{shelf_js}'

        elif path.startswith("/objekte/") and path[9:].isdigit():
            item_id = int(path[9:])
            purge_taken_items()
            row = db.execute("SELECT id, title, description, tags, created_at, taken_at FROM items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return self.reply(t["page_unavailable"], 404)
            tags_map = get_tags_map()
            max_days = get_shelf_max_days()
            title = row["title"]
            now = int(time.time())
            age_days = max(0, (now - (row["created_at"] or now)) // 86400)
            age_text = t["posted_today"] if age_days == 0 else t["posted_days"].format(days=age_days)
            is_overdue = age_days >= max_days
            overdue_cls = " overdue" if (can_shelf and is_overdue) else ""
            badge_lbl = t["overdue_badge"].format(days=max_days)
            overdue_tag = f'<span class="overdue-badge">{esc(badge_lbl)}</span>' if (can_shelf and is_overdue) else ""
            confirm_msg = esc(t["taken_confirm"])
            if row["taken_at"]:
                item_action = (
                    f'<p class="msg-banner">{esc(t["taken_notice"])}</p>'
                    + form("restore-item", f'<input type="hidden" name="id" value="{row["id"]}">' + button(esc(t["put_back_btn"])))
                )
            else:
                item_action = form(
                    "take-item",
                    f'<input type="hidden" name="id" value="{row["id"]}">' + button(t["taken_btn"], "btn-taken"),
                    extra=f'onsubmit="return confirm(\'{confirm_msg}\')"',
                )

            body = (
                f'<p><a href="/objekte">{t["back_shelf"]}</a></p>'
                f'<section class="detail-card{overdue_cls}">'
                f'<img class="detail-photo" src="/foto/{row["id"]}" alt="{esc(row["title"])}">'
                f"{overdue_tag}"
                f'<p class="item-meta">{esc(age_text)}</p>'
                f'{tag_pills_html(row["tags"], lang, tags_map)}'
                + (f'<p class="item-desc">{esc(row["description"])}</p>' if (row["description"] or "").strip() else "")
                + item_action
                + "</section>"
            )

        elif path == "/gast":
            cleanup_expired_bookings()
            title = t["guest_room"]
            rules_content = message_block("guest_rules", lang, can_manage_guestroom, "/gast")
            rules_box = (
                f'<div class="rules-banner">'
                f"<strong>{esc(t['guest_rules_title'])}</strong>"
                f"{rules_content}"
                f"</div>"
            )
            rooms = list(db.execute("SELECT id, floor, max_guests, price FROM rooms ORDER BY id"))
            confirm_rm_room = esc(t["remove_room_confirm"])
            if rooms:
                cards = []
                for r in rooms:
                    action_label = t["book_room_admin_btn"] if can_manage_guestroom else t["send_booking_btn"]
                    admin_card_tools = ""
                    if can_manage_guestroom:
                        admin_card_tools = (
                            f'<details class="card-edit-drawer room-edit">'
                            + icon_control("edit", t["edit_room_btn"], tag="summary")
                            + form(
                                "edit-room",
                                f'<input type="hidden" name="id" value="{r["id"]}">'
                                f'<label>{esc(t["room_floor_label"])}<input type="text" name="floor" maxlength="100" value="{esc(r["floor"])}" required></label>'
                                f'<label>{esc(t["room_max_label"])}<input type="number" name="max_guests" min="1" max="20" value="{r["max_guests"]}" required></label>'
                                f'<label>{esc(t["room_price_label"])}<input type="number" name="price" min="0" step="0.5" value="{r["price"]}" required></label>'
                                f'<label>{esc(t["replace_photo_label"])}<input type="file" class="edit-room-photo" accept="image/jpeg,image/png,image/webp"></label>'
                                '<input type="hidden" name="image" class="edit-room-image" value="">'
                                + button(t["save_changes"], "btn-sm"),
                                extra='class="edit-room-form"',
                            )
                            + "</details>"
                            + form(
                                "remove-room",
                                f'<input type="hidden" name="id" value="{r["id"]}">' + icon_control("trash", t["remove"]),
                                extra=f'onsubmit="return confirm(\'{confirm_rm_room}\')"',
                            )
                        )
                    cards.append(
                        f'<article class="room-card">'
                        f'<img src="/room-foto/{r["id"]}" alt="{esc(r["floor"])}">'
                        f'<div class="room-card-body">'
                        f'<h3>{esc(r["floor"])}</h3><p class="room-subtitle">{esc(room_subtitle(r, lang))}</p>'
                        f'<a class="btn-book-room" href="/gast/{r["id"]}">{esc(action_label)}</a>'
                        f'<div class="room-tools">{admin_card_tools}</div>'
                        f"</div></article>"
                    )
                rooms_html = f'<div class="gallery-grid">{"".join(cards)}</div>'
            else:
                rooms_html = f"<p>{t['no_rooms']}</p>"

            admin_guest_drawers = ""
            if can_manage_guestroom:
                pending_rows = list(
                    db.execute(
                        """SELECT b.*, r.floor FROM bookings b
                           LEFT JOIN rooms r ON b.room_id = r.id
                           WHERE b.status = 'pending'
                           ORDER BY b.arrival ASC"""
                    )
                )
                qs_gast = parse_qs(parsed.query)
                sort_by = qs_gast.get("sort", ["soonest"])[0]
                order_sql = "b.approved_at DESC, b.id DESC" if sort_by == "latest" else "b.arrival ASC, b.departure ASC"
                approved_rows = list(
                    db.execute(
                        f"""SELECT b.*, r.floor FROM bookings b
                            LEFT JOIN rooms r ON b.room_id = r.id
                            WHERE b.status = 'approved'
                            ORDER BY {order_sql}"""
                    )
                )

                pending_cards = []
                for b in pending_rows:
                    rm_label = b["floor"] if b["floor"] else f"Room #{b['room_id']}"
                    bed_txt = t["bedding_yes"] if b["bedding"] else t["bedding_no"]
                    note_html = f'<p class="booking-note">{esc(b["notes"])}</p>' if (b["notes"] or "").strip() else ""
                    pending_cards.append(
                        f'<article class="booking-admin-card pending">'
                        f'<div class="booking-admin-top"><b>{esc(b["name"])} · {esc(rm_label)}</b><span class="status-badge pending">{esc(t["status_pending"])}</span></div>'
                        f'<p>{esc(fmt_date(b["arrival"]))} {t["to"]} {esc(fmt_date(b["departure"]))} · {t["guests"]}: {b["guests"]} · {esc(bed_txt)} · <strong>{fmt_eur(b["total_price"])}</strong></p>'
                        f"{note_html}"
                        f'<div class="admin-btn-row">'
                        + form("approve-booking", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["approve_btn"], "btn-approve btn-sm"))
                        + form("reject-booking", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["reject_btn"], "btn-reject btn-sm"))
                        + "</div></article>"
                    )

                confirm_cancel_bk = esc(t["cancel_booking_confirm"])
                approved_cards = []
                for b in approved_rows:
                    rm_label = b["floor"] if b["floor"] else f"Room #{b['room_id']}"
                    bed_txt = t["bedding_yes"] if b["bedding"] else t["bedding_no"]
                    note_html = f'<p class="booking-note">{esc(b["notes"])}</p>' if (b["notes"] or "").strip() else ""
                    paid = bool(b["paid"])
                    payment_label = t["tracker_paid_badge"] if paid else t["booking_unpaid"]
                    payment_form = form(
                        "booking-payment",
                        f'<input type="hidden" name="id" value="{b["id"]}">'
                        f'<input type="hidden" name="paid" value="{int(not paid)}">'
                        f'<input type="hidden" name="sort" value="{esc(sort_by)}">'
                        f'<button class="btn-sm booking-payment" aria-pressed="{str(paid).lower()}">'
                        f'{esc(payment_label)}</button>',
                    )
                    approved_cards.append(
                        f'<article id="booking-{b["id"]}" class="booking-admin-card approved">'
                        f'<div class="booking-admin-top"><b>{esc(b["name"])} · {esc(rm_label)}</b><span class="status-badge approved">{esc(t["status_approved"])}</span></div>'
                        f'<p>{esc(fmt_date(b["arrival"]))} {t["to"]} {esc(fmt_date(b["departure"]))} · {t["guests"]}: {b["guests"]} · {esc(bed_txt)} · <strong>{fmt_eur(b["total_price"])}</strong></p>'
                        f"{note_html}"
                        f'<div class="admin-btn-row">'
                        + payment_form
                        + form(
                            "reject-booking",
                            f'<input type="hidden" name="id" value="{b["id"]}"><input type="hidden" name="sort" value="{esc(sort_by)}">'
                            + button(t["free_dates_btn"], "btn-reject btn-sm"),
                            extra=f'onsubmit="return confirm(\'{confirm_cancel_bk}\')"',
                        )
                        + "</div></article>"
                    )

                requests_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['admin_requests_drawer'])} ({len(pending_rows)})</summary>"
                    f'<div class="drawer-body">{"".join(pending_cards) or "<p>" + t["no_requests"] + "</p>"}</div>'
                    f"</details>"
                )

                soon_cls = "sort-pill active" if sort_by != "latest" else "sort-pill"
                late_cls = "sort-pill active" if sort_by == "latest" else "sort-pill"
                sort_bar = (
                    f'<div class="booking-sort-bar">'
                    f'<span>{esc(t["sort_label"])}</span>'
                    f'<a class="{soon_cls}" href="/gast?sort=soonest">{esc(t["sort_soonest"])}</a>'
                    f'<a class="{late_cls}" href="/gast?sort=latest">{esc(t["sort_latest_approved"])}</a>'
                    f"</div>"
                )
                approved_open = " open" if "sort" in qs_gast else ""
                approved_drawer = (
                    f'<details class="drawer-box"{approved_open}>'
                    f"<summary>{esc(t['admin_approved_drawer'])} ({len(approved_rows)})</summary>"
                    f'<div class="drawer-body">{sort_bar}{"".join(approved_cards) or "<p>" + t["no_approved"] + "</p>"}</div>'
                    f"</details>"
                )

                add_room_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['admin_add_room_drawer'])}</summary>"
                    f'<div class="drawer-body">'
                    f"<p>{esc(t['admin_rooms_hint'])}</p>"
                    + form(
                        "add-room",
                        f'<label>{t["room_photo_label"]}<input id="room-photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                        + f'<label>{t["room_floor_label"]}<input type="text" name="floor" id="room-floor" maxlength="100" placeholder="{esc(t["room_floor_ph"])}" required></label>'
                        + f'<label>{t["room_max_label"]}<input type="number" name="max_guests" id="room-max" min="1" max="20" required></label>'
                        + f'<label>{t["room_price_label"]}<input type="number" name="price" id="room-price" min="0" step="0.5" required></label>'
                        + f'<p class="room-format-preview">{esc(t["room_preview_label"])}: <strong id="room-preview-text">—</strong><span id="room-preview-sub" class="room-subtitle"></span></p>'
                        + '<input type="hidden" name="image" id="room-image">'
                        + f'<button type="submit" id="room-submit" disabled>{t["add_room_btn"]}</button>',
                        extra='id="add-room-form"',
                    )
                    + "</div></details>"
                )

                thanks_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['admin_thanks_msg_drawer'])}</summary>"
                    f'<div class="drawer-body">{message_block("booking_thanks", lang, can_manage_guestroom, "/gast")}</div>'
                    f"</details>"
                )

                admin_guest_drawers = f"{requests_drawer}{approved_drawer}{add_room_drawer}{thanks_drawer}"

            body = f'{rules_box}{rooms_html}{admin_guest_drawers}{asset_script("photo.js")}'

        elif path.startswith("/gast/") and path[6:].isdigit():
            cleanup_expired_bookings()
            room_id = int(path[6:])
            room = db.execute("SELECT id, floor, max_guests, price FROM rooms WHERE id=?", (room_id,)).fetchone()
            if not room:
                return self.reply(t["page_unavailable"], 404)
            title = room["floor"]

            day_status = {}
            for b in db.execute(
                "SELECT arrival, departure, status FROM bookings WHERE room_id=? AND status IN ('pending', 'approved')",
                (room_id,),
            ):
                try:
                    cur = date.fromisoformat(b["arrival"])
                    end = date.fromisoformat(b["departure"])
                    st = b["status"]
                    while cur < end:
                        iso = cur.isoformat()
                        if day_status.get(iso) != "approved":
                            day_status[iso] = st
                        cur += timedelta(days=1)
                except ValueError:
                    continue

            today_iso = date.today().isoformat()
            cal_json = esc(json.dumps(day_status))
            admin_note_html = (
                f'<p class="admin-mode-badge">{esc(t["admin_auto_approve_note"])}</p>' if can_manage_guestroom else ""
            )
            name_ph = t["admin_name_ph"] if can_manage_guestroom else t["resident_name_ph"]
            submit_lbl = t["book_directly_btn"] if can_manage_guestroom else t["send_request_submit"]

            body = (
                f'<p><a href="/gast">{t["back_guest_rooms"]}</a></p>'
                f'<section class="booking-panel">'
                f'<div class="booking-room-header">'
                f'<img src="/room-foto/{room["id"]}" alt="{esc(title)}">'
                f'<div><p class="room-subtitle">{esc(room_subtitle(room, lang))}</p>'
                f"{admin_note_html}{message_block('calendar_hint', lang, is_admin, path)}</div>"
                f"</div>"
                + form(
                    "book",
                    f'<input type="hidden" name="room_id" value="{room["id"]}">'
                    f'<div class="calendar-wrapper" id="room-calendar" '
                    f'data-status="{cal_json}" data-today="{today_iso}" data-lang="{lang}" '
                    f'data-price="{float(room["price"])}" data-bedding-fee="{BEDDING_FEE}">'
                    f'<div class="cal-header">'
                    f'<button type="button" class="cal-nav" id="cal-prev" aria-label="Previous month">‹</button>'
                    f'<strong id="cal-month-label"></strong>'
                    f'<button type="button" class="cal-nav" id="cal-next" aria-label="Next month">›</button>'
                    f"</div>"
                    f'<div class="cal-weekdays" id="cal-weekdays"></div>'
                    f'<div class="cal-days" id="cal-days"></div>'
                    f'<div class="cal-legend">'
                    f'<span><i class="dot free"></i>{esc(t["legend_free"])}</span>'
                    f'<span><i class="dot pending"></i>{esc(t["legend_pending"])}</span>'
                    f'<span><i class="dot occupied"></i>{esc(t["legend_occupied"])}</span>'
                    f"</div>"
                    f"</div>"
                    f'<div class="date-pair">'
                    f'<label>{esc(t["checkin_label"])}<input type="date" name="arrival" id="book-arrival" min="{today_iso}" required></label>'
                    f'<label>{esc(t["checkout_label"])}<input type="date" name="departure" id="book-departure" min="{today_iso}" required></label>'
                    f"</div>"
                    f'<p class="stay-summary" id="stay-summary" data-night="{esc(t["night_singular"])}" data-nights="{esc(t["night_plural"])}" data-prefix="{esc(t["nights_selected"])}"></p>'
                    f'<label>{esc(t["guests_count"])}<input type="number" name="guests" id="book-guests" min="1" max="{room["max_guests"]}" value="1" required></label>'
                    f'<label class="tag-check bedding-box"><input type="checkbox" name="bedding" value="1" id="book-bedding"><span>{esc(t["bedding_option"])}</span></label>'
                    f'<div class="price-box"><span>{esc(t["sum_to_pay"])}:</span> <strong id="total-price-display">0 €</strong></div>'
                    f'<label>{esc(t["resident_name_room"])}<input type="text" name="name" id="book-name" maxlength="80" placeholder="{esc(name_ph)}" required></label>'
                    f'<label>{esc(t["special_requests"])}<textarea name="notes" id="book-notes" rows="3" maxlength="900" placeholder="{esc(t["special_requests_ph"])}"></textarea></label>'
                    f'<button type="submit" id="booking-submit" disabled>{esc(submit_lbl)}</button>',
                    extra='id="guest-booking-form"',
                )
                + '</section>' + asset_script("photo.js")
            )

        elif path == "/danke":
            title = t["request_recorded"]
            thanks_msg = message_block("booking_thanks", lang, can_manage_guestroom, "/danke")
            body = (
                f"<section>{thanks_msg}"
                f'<p><a href="/gast">{t["back_guest_rooms"]}</a></p></section>'
            )

        elif path == "/wasch":
            me = self.voter_id()

            def ask(question):
                return f'onsubmit="return confirm({esc(json.dumps(question))})"'
            title = t["laundry"]
            with db:
                sync_machines()
            grace_mins = get_laundry_grace_mins()
            rules_content = message_block("laundry_rules", lang, can_laundry, "/wasch")
            rules_box = (
                f'<div class="rules-banner laundry-rules">'
                f"<strong>{esc(t['laundry_rules_title'])}</strong>"
                f"{rules_content}"
                f"</div>"
            )
            machines = list(db.execute("SELECT * FROM machines ORDER BY id ASC"))
            confirm_rm_m = esc(t["remove_machine_confirm"])
            m_cards = []
            for m in machines:
                st = m["status"]
                m_title = machine_title(m, lang)
                if st == "occupied":
                    status_badge = f'<span class="m-badge occupied">{esc(t["status_machine_occ"])}</span>'
                    time_info = (
                        f'<p class="m-time-main">{esc(t["free_at_time"].format(time=fmt_clock(m["end_ts"])))}</p>'
                        f'<p class="m-countdown" data-until="{m["end_ts"]}" data-prefix="{esc(t["time_left"])}"></p>'
                    )
                    if m["reserved"]:
                        not_mine_res = bool(m["res_owner"]) and m["res_owner"] != me
                        res_html = (
                            f'<div class="m-reserved-row">'
                            f'<span class="m-reserved-tag">{esc(t["reserved_badge"])}</span>'
                            + (f'<span class="m-mine">{esc(t["m_your_reservation"])}</span>' if (m["res_owner"] and not not_mine_res) else "")
                            + form("machine-unreserve", f'<input type="hidden" name="id" value="{m["id"]}">' + button(t["cancel_reserve_btn"], "btn-secondary btn-sm"),
                                   extra=ask(t["m_not_yours_unreserve"]) if not_mine_res else "")
                            + "</div>"
                        )
                    else:
                        res_html = form("machine-reserve", f'<input type="hidden" name="id" value="{m["id"]}">' + button(t["reserve_next_btn"], "btn-secondary"))
                    not_mine = bool(m["owner"]) and m["owner"] != me
                    if m["owner"] and not not_mine:
                        status_badge += f'<span class="m-mine">{esc(t["m_your_laundry"])}</span>'
                    action_html = (
                        f'<div class="m-actions">'
                        + form("machine-end", f'<input type="hidden" name="id" value="{m["id"]}">' + button(t["ended_early_btn"], "btn-approve"),
                               extra=ask(t["m_not_yours_end"]) if not_mine else "")
                        + res_html
                        + "</div>"
                    )
                else:
                    start_extra = 'class="machine-start-form"'
                    if st == "pending":
                        status_badge = f'<span class="m-badge pending">{esc(t["status_machine_pend"])}</span>'
                        if m["res_owner"] and m["res_owner"] == me:
                            status_badge += f'<span class="m-mine">{esc(t["m_your_reservation"])}</span>'
                        elif m["res_owner"]:
                            start_extra += " " + ask(t["m_not_yours_start"].format(time=fmt_clock(m["pending_until"])))
                        time_info = (
                            f'<p class="m-time-main">{esc(t["pending_until_time"].format(time=fmt_clock(m["pending_until"])))}</p>'
                            f'<p class="m-countdown" data-until="{m["pending_until"]}" data-prefix="{esc(t["time_left"])}"></p>'
                            f'<p class="m-pending-note">{esc(t["pending_hint"])}</p>'
                        )
                    else:
                        status_badge = f'<span class="m-badge free">{esc(t["status_free"])}</span>'
                        time_info = ""
                    quick_mins = (30, 60, 90, 120) if m["kind"] == "dryer" else (60, 90, 120, 150)
                    chips = "".join(
                        f'<button type="submit" name="dur" value="{q}" class="chip" formnovalidate>{esc(fmt_dur(q, t))}</button>'
                        for q in quick_mins
                    )
                    action_html = form(
                        "machine-start",
                        f'<input type="hidden" name="id" value="{m["id"]}">'
                        f'<p class="m-quick-label">{esc(t["quick_start"])}</p>'
                        f'<div class="m-quick">{chips}</div>'
                        f'<details class="m-custom"><summary>{esc(t["custom_start"])}</summary>'
                        f'<div class="m-form-row">'
                        f'<label>{esc(t["start_time_label"])}<input type="time" name="start_time" class="m-start-input" required></label>'
                        f'<div class="m-dur-group"><span class="field-title">{esc(t["duration_label"])}</span>'
                        f'<div class="m-dur-inputs">'
                        f'<input type="number" name="hours" class="m-hours-input" min="0" max="12" value="1" aria-label="Hours" required><span>{esc(t["hours_short"])}</span>'
                        f'<input type="number" name="minutes" class="m-mins-input" min="0" max="59" value="30" aria-label="Minutes" required><span>{esc(t["mins_short"])}</span>'
                        f"</div></div></div>"
                        f'<p class="m-end-preview" data-prefix="{esc(t["ends_at_preview"])}"></p>'
                        + button(t["start_machine_btn"], "m-start-submit")
                        + "</details>",
                        extra=start_extra,
                    )

                admin_m_tools = ""
                if can_laundry:
                    sel_w = " selected" if m["kind"] == "washer" else ""
                    sel_d = " selected" if m["kind"] == "dryer" else ""
                    admin_m_tools = (
                        f'<details class="card-edit-drawer laundry-edit">'
                        f"<summary>{esc(t['edit_machine_btn'])}</summary>"
                        + form(
                            "edit-machine",
                            f'<input type="hidden" name="id" value="{m["id"]}">'
                            f'<label>{esc(t["machine_name_label"])}<input type="text" name="name" maxlength="60" value="{esc(m["name"])}" required></label>'
                            f'<label>{esc(t["machine_kind_label"])}<select name="kind">'
                            f'<option value="washer"{sel_w}>{esc(t["machine_washer"])}</option>'
                            f'<option value="dryer"{sel_d}>{esc(t["machine_dryer"])}</option>'
                            f"</select></label>"
                            + button(t["save_changes"], "btn-sm"),
                            extra='class="edit-room-form"',
                        )
                        + "</details>"
                        + form(
                            "remove-machine",
                            f'<input type="hidden" name="id" value="{m["id"]}">' + button(t["remove"], "btn-reject btn-sm"),
                            extra=f'onsubmit="return confirm(\'{confirm_rm_m}\')"',
                        )
                    )

                m_cards.append(
                    f'<article class="machine-card {st}">'
                    f'<div class="machine-card-top">{machine_svg(m["kind"])}'
                    f'<div><h3>{esc(m_title)}</h3>{status_badge}</div></div>'
                    f'<div class="machine-card-body">{time_info}{action_html}{admin_m_tools}</div>'
                    f"</article>"
                )

            machines_html = f'<div class="gallery-grid">{"".join(m_cards)}</div>' if m_cards else f"<p>{t['no_machines']}</p>"
            admin_laundry_drawer = ""
            if can_laundry:
                admin_laundry_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['manage_laundry_admin'])}</summary>"
                    f'<div class="drawer-body">'
                    + form(
                        "save-setting",
                        f'<input type="hidden" name="key" value="laundry_grace_mins">'
                        f'<input type="hidden" name="next" value="/wasch">'
                        f'<label>{esc(t["grace_mins_label"])}<input type="number" name="en" min="1" max="120" value="{grace_mins}" required></label>'
                        + button(t["save"]),
                    )
                    + f'<hr class="drawer-sep"><h3>{esc(t["add_machine_title"])}</h3>'
                    + form(
                        "add-machine",
                        f'<label>{esc(t["machine_name_label"])}<input type="text" name="name" maxlength="60" placeholder="{esc(t["machine_name_ph"])}" required></label>'
                        f'<label>{esc(t["machine_kind_label"])}<select name="kind">'
                        f'<option value="washer">{esc(t["machine_washer"])}</option>'
                        f'<option value="dryer">{esc(t["machine_dryer"])}</option>'
                        f"</select></label>"
                        + button(t["add_machine_btn"]),
                    )
                    + "</div></details>"
                )
            laundry_js = asset_script("photo.js")
            body = f"{rules_box}{machines_html}{admin_laundry_drawer}{laundry_js}"

        elif path == "/regeln":
            title = t["rules_card_title"].replace("\u00ad", "")
            ann_rows = list(db.execute("SELECT * FROM announcements ORDER BY pinned DESC, id DESC"))
            votes = upvoted_ids("up-ann", self.voter_id())
            voter = self.voter_id()
            jar = self._cookies()
            room_hint = unquote(jar["slotroom"].value) if "slotroom" in jar else self.my_floor()[1]
            ann_cards = [note_card(a, t, a["id"] in votes, manage=can_manage_rules_news, voter=voter,
                                   extra=slots_html(a["id"], t, lang, voter, room_hint, is_admin))
                         for a in ann_rows]

            ann_list_html = (
                f'<div class="ann-list">{"".join(ann_cards)}</div>'
                if ann_cards
                else f"<p>{t['no_announcements']}</p>"
            )

            add_ann_drawer = ""
            if can_manage_rules_news:
                add_ann_drawer = (
                    f'<details class="drawer-box">'
                    f"<summary>{esc(t['add_announcement_title'])}</summary>"
                    f'<div class="drawer-body">'
                    + form(
                        "add-announcement",
                        f'<label>{esc(t["ann_title_label"])}<input type="text" name="title" maxlength="120" required></label>'
                        f'<label>{esc(t["ann_body_label"])}<textarea name="body" rows="4" maxlength="2000" required></textarea></label>'
                        f'<details class="slot-create"><summary>{esc(t["slot_create"])}</summary>'
                        f'<p class="edit-hint">{esc(t["slot_create_hint"])}</p>'
                        f'<div class="date-pair"><label>{esc(t["slot_day_n"].format(n=1))}<input type="date" name="slot_day"></label>'
                        f'<label>{esc(t["slot_day_n"].format(n=2))}<input type="date" name="slot_day"></label>'
                        f'<label>{esc(t["slot_day_n"].format(n=3))}<input type="date" name="slot_day"></label></div>'
                        f'<div class="date-pair"><label>{esc(t["slot_from"])}<input type="time" name="slot_from" value="09:00"></label>'
                        f'<label>{esc(t["slot_to"])}<input type="time" name="slot_to" value="19:00"></label>'
                        f'<label>{esc(t["slot_len"])}<select name="slot_len"><option value="5">5 min</option><option value="10">10 min</option>'
                        f'<option value="15">15 min</option></select></label></div></details>'
                        f'<label>{esc(t["note_photos_label"])}<input type="file" class="note-photo-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
                    f'<div class="note-photo-preview"></div>'
                        f'<label>{esc(t["poll_label"])}<textarea name="poll" rows="3" maxlength="800" placeholder="{esc(t["poll_ph"])}"></textarea>'
                    f'<small class="edit-hint">{esc(t["poll_hint"])}</small></label>'
                    f'<label>{esc(t["su_create_label"])}<input name="signup" maxlength="40" placeholder="{esc(t["su_create_ph"])}">'
                    f'<small class="edit-hint">{esc(t["su_create_hint"])}</small></label>'
                        f'<label class="tag-check"><input type="checkbox" name="pinned" value="1"><span>{esc(t["ann_pin_label"])}</span></label>'
                        + button(t["publish_ann_btn"]),
                    )
                    + "</div></details>"
                )

            rules_text_html = message_block("house_rules_text", lang, can_manage_rules_news, "/regeln")
            docs = list(db.execute("SELECT id, title, filename FROM docs ORDER BY position, id"))
            doc_links = "".join(
                f'<a class="btn-pdf doc-link" href="/dokument/{d["id"]}" target="_blank" rel="noopener">📄 {esc(d["title"])}</a>' for d in docs)
            manage = ""
            if can_manage_rules_news:
                pdf_fields = ('<input type="hidden" name="filename" class="pdf-name"><input type="hidden" name="pdf_b64" class="pdf-b64">')
                rows = ""
                for i, d in enumerate(docs):
                    hid = f'<input type="hidden" name="id" value="{d["id"]}">'
                    rows += (f'<li class="doc-admin-row"><div class="doc-admin-main">'
                             + form("doc-rename", hid + f'<input name="title" maxlength="80" value="{esc(d["title"])}" required '
                                    f'aria-label="{esc(t["doc_title_label"])}">' + button(t["save"], "btn-secondary btn-sm"), extra='class="doc-rename"')
                             + f'<small>{esc(d["filename"])}</small></div><div class="doc-admin-tools">'
                             + (form("doc-move", hid + '<input type="hidden" name="dir" value="up">' + button("↑", "btn-secondary btn-sm"))
                                if i else "")
                             + (form("doc-move", hid + '<input type="hidden" name="dir" value="down">' + button("↓", "btn-secondary btn-sm"))
                                if i < len(docs) - 1 else "")
                             + form("doc-replace", hid + pdf_fields
                                    + f'<label class="btn-secondary btn-sm doc-file-btn">{esc(t["doc_replace"])}'
                                    f'<input type="file" class="pdf-file" accept="application/pdf" hidden></label>', extra='class="pdf-upload-form auto"')
                             + form("doc-delete", hid + button(t["remove"], "btn-secondary btn-sm doc-del"),
                                    extra=f'onsubmit="return confirm({esc(json.dumps(t["doc_delete_confirm"]))})"')
                             + "</div></li>")
                add = (form("doc-add", f'<label>{esc(t["doc_title_label"])}<input name="title" maxlength="80" required '
                                        f'placeholder="{esc(t["doc_title_ph"])}"></label>'
                                        f'<label>{esc(t["pdf_upload_label"])}<input type="file" class="pdf-file" accept="application/pdf" required></label>'
                                        + pdf_fields + button(t["upload_pdf_btn"], "btn-sm pdf-submit"), extra='class="pdf-upload-form"')
                       if len(docs) < DOCS_MAX else f'<p class="edit-hint">{esc(t["doc_full"])}</p>')
                manage = (f'<hr class="drawer-sep"><h3>{esc(t["doc_manage"])} ({len(docs)}/{DOCS_MAX})</h3>'
                          f'<ul class="doc-admin-list">{rows}</ul>{add}')
            docs_open = " open" if parse_qs(parsed.query).get("docs") == ["1"] else ""
            docs_drawer = ((f'<details class="drawer-box" id="docs"{docs_open}><summary>{esc(t["doc_heading"])} ({len(docs)})</summary>'
                            f'<div class="drawer-body"><div class="doc-links">{doc_links}</div>{manage}</div></details>')
                           if (docs or can_manage_rules_news) else "")
            pdf_btn_html = admin_pdf_html = ""

            rules_drawer = (
                f'<details class="drawer-box rules-drawer">'
                f"<summary>{esc(t['house_rules_drawer'])}</summary>"
                f'<div class="drawer-body">{rules_text_html}{pdf_btn_html}{admin_pdf_html}</div>'
                f"</details>"
            ) + docs_drawer

            rules_js = asset_script("photo.js") if can_manage_rules_news else ""
            script_tag = f"{rules_js}" if rules_js else ""

            body = (
                f'<section><h2>{esc(t["announcements_heading"])}</h2>{ann_list_html}</section>'
                f"{add_ann_drawer}{rules_drawer}{script_tag}"
            )

        elif path == "/aktivitaeten":
            title = t["activities_title"]
            with db:
                mini_cleanup()
            today = date.today()
            view = self.activity_view("cat")
            intro_html = message_block("activities_intro", lang, can_act, "/aktivitaeten") + mini_view_bar(t, "/aktivitaeten", view, True)
            act_rows = list(db.execute("SELECT id, title FROM activities WHERE deleted_at = 0 ORDER BY id DESC"))
            confirm_rm_act = esc(t["remove_activity_confirm"])
            if act_rows:
                act_cards = []
                for a in act_rows:
                    mini_cnt = db.execute("SELECT COUNT(*) FROM mini_activities WHERE activity_id=? AND deleted_at=0", (a["id"],)).fetchone()[0]
                    act_cards.append(
                        f'<article class="room-card act-card">'
                        f'<img src="/act-foto/{a["id"]}" alt="{esc(a["title"])}">'
                        f'<div class="room-card-body">'
                        f'<div class="act-card-text"><h3><a class="card-link" href="/aktivitaeten/{a["id"]}">{esc(a["title"])}</a></h3>'
                        f'<p class="item-meta activity-count">{esc(t["mini_activities_heading"])}: {mini_cnt}</p></div>'
                        + (f'<div class="act-card-actions">'
                           + form(
                               "remove-activity",
                               f'<input type="hidden" name="id" value="{a["id"]}">' + icon_control("trash", t["remove"]),
                               extra=f'onsubmit="return confirm(\'{confirm_rm_act}\')"',
                           )
                           + "</div>" if can_act else "")
                        + "</div></article>"
                    )
                acts_html = f'<div class="gallery-grid">{"".join(act_cards)}</div>'
            else:
                acts_html = f"<p>{esc(t['no_activities'])}</p>"

            add_act_drawer = (
                f'<details class="drawer-box">'
                f"<summary>{esc(t['add_activity_drawer'])}</summary>"
                f'<div class="drawer-body">'
                + form(
                    "add-activity",
                    f'<label>{esc(t["act_photo_label"])}<input id="act-photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                    + f'<label>{esc(t["act_name_label"])}<input type="text" name="title" id="act-title" maxlength="100" placeholder="{esc(t["act_name_ph"])}" required></label>'
                    + '<input type="hidden" name="image" id="act-image">'
                    + f'<button type="submit" id="act-submit" disabled>{esc(t["add_activity_btn"])}</button>',
                    extra='id="add-activity-form"',
                )
                + "</div></details>"
            )

            if view != "cat":
                rows = list(db.execute("SELECT m.*, a.title AS act_title FROM mini_activities m JOIN activities a ON m.activity_id = a.id "
                                       "WHERE m.deleted_at = 0 AND a.deleted_at = 0"))
                cards = "".join(mini_card_html(m, t, lang, today, m["act_title"]) for m in mini_sorted(rows, view, today))
                acts_html = f'<div class="gallery-grid">{cards}</div>' if cards else f"<p>{esc(t['no_minis'])}</p>"
            bin_html = ""
            if can_act:
                binned_acts = list(db.execute("SELECT id, title FROM activities WHERE deleted_at > 0 ORDER BY deleted_at DESC"))
                binned = list(db.execute("SELECT m.id, m.title, m.event_date, a.title AS act_title FROM mini_activities m "
                                         "JOIN activities a ON m.activity_id = a.id WHERE m.deleted_at > 0 AND a.deleted_at = 0 "
                                         "ORDER BY m.deleted_at DESC"))
                if binned_acts or binned:
                    items = "".join(
                        f'<li><span><strong>{esc(b["title"])}</strong> · {esc(t["bin_whole_activity"])}</span>'
                        + form("activity-restore", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["bin_restore"], "btn-secondary btn-sm"))
                        + "</li>" for b in binned_acts) + "".join(
                        f'<li><span><strong>{esc(b["title"])}</strong> · {esc(b["act_title"])}</span>'
                        + form("mini-restore", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["bin_restore"], "btn-secondary btn-sm"))
                        + "</li>" for b in binned)
                    binned = binned_acts + binned
                    bin_html = (f'<details class="drawer-box"><summary>{esc(t["bin_title"])} ({len(binned)})</summary><div class="drawer-body">'
                                f'<p class="edit-hint">{esc(t["bin_hint"])}</p><ul class="bin-list">{items}</ul></div></details>')
            act_js = asset_script("photo.js")
            body = f"{intro_html}{acts_html}{add_act_drawer}{bin_html}{act_js}"

        elif path.startswith("/aktivitaeten/") and path[14:].isdigit():
            act_id = int(path[14:])
            act = db.execute("SELECT id, title FROM activities WHERE id=? AND deleted_at = 0", (act_id,)).fetchone()
            if not act:
                return self.reply(t["page_unavailable"], 404)
            title = act["title"]

            confirm_rm_act = esc(t["remove_activity_confirm"])
            top_bar = (
                f'<div class="act-top-bar">'
                f'<a href="/aktivitaeten">{esc(t["back_activities"])}</a>'
                + (form(
                    "remove-activity",
                    f'<input type="hidden" name="id" value="{act_id}">' + button(esc(t["delete_activity_btn"]), "btn-delete btn-sm"),
                    extra=f'onsubmit="return confirm(\'{confirm_rm_act}\')"',
                ) if can_act else "")
                + "</div>"
            )

            with db:
                mini_cleanup()
            today = date.today()
            view = self.activity_view("new", board=True)
            minis = mini_sorted(list(db.execute("SELECT * FROM mini_activities WHERE activity_id=? AND deleted_at=0", (act_id,))),
                                view, today)
            if minis:
                minis_html = (mini_view_bar(t, f"/aktivitaeten/{act_id}", view, False)
                              + f'<div class="gallery-grid">{"".join(mini_card_html(m, t, lang, today) for m in minis)}</div>')
            else:
                minis_html = f"<p>{esc(t['no_minis'])}</p>"

            create_mini_drawer = (
                f'<details class="drawer-box">'
                f"<summary>{esc(t['create_mini_drawer'])}</summary>"
                f'<div class="drawer-body">'
                + form(
                    "add-mini-activity",
                    f'<input type="hidden" name="activity_id" value="{act_id}">'
                    + f'<label>{esc(t["mini_photo_label"])}<input id="mini-photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                    + f'<label>{esc(t["mini_name_label"])}<input type="text" name="title" id="mini-title" maxlength="100" placeholder="{esc(t["mini_name_ph"])}" required></label>'
                    + f'<label>{esc(t["mini_max_label"])}<input type="number" name="max_participants" id="mini-max" min="1" max="200" value="10" required></label>'
                    + f'<div class="date-pair"><label>{esc(t["ev_date_label"])}<input type="date" name="event_date"></label>'
                    f'<label>{esc(t["ev_time_label"])}<input type="time" name="event_time"></label></div>'
                    + '<input type="hidden" name="image" id="mini-image">'
                    + f'<button type="submit" id="mini-submit" disabled>{esc(t["create_mini_btn"])}</button>',
                    extra='id="add-mini-form"',
                )
                + "</div></details>"
            )

            # Big-Activity Photo Gallery
            gal_hint_html = message_block("activity_gallery_hint", lang, can_act, f"/aktivitaeten/{act_id}")
            gal_rows = list(
                db.execute(
                    "SELECT id, caption FROM activity_photos WHERE activity_id=? ORDER BY id DESC",
                    (act_id,),
                )
            )
            if gal_rows:
                gal_cards = []
                for gp in gal_rows:
                    cap_txt = (gp["caption"] or "").strip()
                    cap_html = f'<p class="gal-caption">{esc(cap_txt)}</p>' if cap_txt else ""
                    gal_cards.append(
                        f'<article class="gal-photo-card">'
                        f'<button type="button" class="gal-photo-btn js-lightbox-trigger" '
                        f'data-photo-id="{gp["id"]}" data-src="/act-gallery-foto/{gp["id"]}" data-caption="{esc(cap_txt or act["title"])}">'
                        f'<img src="/act-gallery-foto/{gp["id"]}" alt="{esc(cap_txt or act["title"])}">'
                        f"</button>"
                        f'{cap_html}</article>'
                    )
                gal_grid_html = f'<div class="gallery-grid">{"".join(gal_cards)}</div>'
            else:
                gal_grid_html = f"<p>{esc(t['no_act_photos'])}</p>"

            gal_upload_drawer = (
                f'<details class="drawer-box">'
                f"<summary>{esc(t['add_gallery_photo_drawer'])}</summary>"
                f'<div class="drawer-body">'
                + form(
                    "add-activity-photo",
                    f'<input type="hidden" name="activity_id" value="{act_id}">'
                    + f'<label>{esc(t["gal_photo_label"])}<input id="gal-photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                    + f'<label>{esc(t["gal_caption_label"])}<input type="text" name="caption" maxlength="140" placeholder="{esc(t["gal_caption_ph"])}"></label>'
                    + '<input type="hidden" name="image" id="gal-image">'
                    + f'<button type="submit" id="gal-submit" disabled>{esc(t["upload_gal_btn"])}</button>',
                    extra='id="act-gallery-form"',
                )
                + "</div></details>"
            )

            photo_delete = form(
                "remove-activity-photo",
                '<input type="hidden" name="id" id="gallery-delete-id">'
                + f'<input type="hidden" name="activity_id" value="{act_id}">'
                + icon_control("trash", t["remove"]),
                extra=f'onsubmit="return confirm({esc(json.dumps(t["remove_photo_confirm"]))})"',
            ) if can_act else ""
            lightbox_modal = (
                f'<div id="receipt-modal" class="lightbox-backdrop hidden">'
                f'<div class="lightbox-box">'
                f'<div class="lightbox-top">'
                f'<span id="receipt-modal-caption"></span>'
                f'<button type="button" id="receipt-modal-close" class="btn-secondary btn-sm">{esc(t["close_modal"])}</button>'
                f"{photo_delete}</div>"
                f'<img id="receipt-modal-img" src="" alt="Preview">'
                f"</div></div>"
            )

            act_js = asset_script("photo.js")
            body = (
                f"{top_bar}"
                f"<h2>{esc(t['mini_activities_heading'])}</h2>"
                f"{minis_html}"
                f"{create_mini_drawer}"
                f'<hr class="drawer-sep">'
                f"<h2>{esc(t['act_gallery_heading'])}</h2>"
                f"{gal_hint_html}"
                f"{gal_grid_html}"
                f"{gal_upload_drawer}"
                f"{lightbox_modal}"
                f"{act_js}"
            )

        elif path.startswith("/mini/") and path[6:].isdigit():
            mini_id = int(path[6:])
            mini = db.execute(
                """SELECT m.*, a.title AS activity_title
                   FROM mini_activities m
                   JOIN activities a ON m.activity_id = a.id
                   WHERE m.id = ? AND m.deleted_at = 0 AND a.deleted_at = 0""",
                (mini_id,),
            ).fetchone()
            if not mini:
                return self.reply(t["page_unavailable"], 404)
            title = mini["title"]
            act_id = mini["activity_id"]
            back_lbl = t["back_activity"].format(name=mini["activity_title"])
            cap_lbl = t["max_participants_badge"].format(max=mini["max_participants"])
            confirm_rm_mini = esc(t["remove_mini_confirm"])

            top_bar = (
                f'<div class="act-top-bar">'
                f'<a href="/aktivitaeten/{act_id}">{esc(back_lbl)}</a>'
                + form(
                    "remove-mini-activity",
                    f'<input type="hidden" name="id" value="{mini_id}">'
                    f'<input type="hidden" name="activity_id" value="{act_id}">'
                    + button(esc(t["delete_mini_btn"]), "btn-delete btn-sm"),
                    extra=f'onsubmit="return confirm(\'{confirm_rm_mini}\')"',
                )
                + "</div>"
            )

            today = date.today()
            when = fmt_event(mini["event_date"], mini["event_time"], lang, today, t)
            date_form = form(
                "mini-date",
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                f'<div class="date-pair"><label>{esc(t["ev_date_label"])}<input type="date" name="event_date" value="{esc(mini["event_date"])}"></label>'
                f'<label>{esc(t["ev_time_label"])}<input type="time" name="event_time" value="{esc(mini["event_time"])}"></label></div>'
                f'<div class="admin-btn-row"><button type="submit" name="action" value="save" class="btn-sm">{esc(t["save"])}</button>'
                + (f'<button type="submit" name="action" value="clear" class="btn-secondary btn-sm">{esc(t["ev_clear"])}</button>' if when else "")
                + "</div>")
            date_html = (f'<details class="mini-date-box"><summary>📅 <strong>{esc(when) if when else esc(t["ev_none"])}</strong> · '
                         f'<span class="kd-me-change">{esc(t["ev_change"] if when else t["ev_add"])}</span></summary>{date_form}'
                         + (f'<p class="edit-hint">{esc(t["ev_autodelete_hint"])}</p>' if when else "") + "</details>")
            mini_header = (
                f'<div class="booking-room-header mini-hero">'
                f'<img src="/mini-foto/{mini_id}" alt="{esc(title)}">'
                f'<div><span class="mini-cap-badge">{esc(cap_lbl)}</span>{date_html}'
                f"{message_block('mini_notes_hint', lang, is_admin, path)}</div>"
                f"</div>"
            )

            # 1. Shared Notes Board
            notes_rows = list(
                db.execute(
                    "SELECT * FROM mini_notes WHERE mini_id=? ORDER BY pinned DESC, id DESC",
                    (mini_id,),
                )
            )
            voted_set = upvoted_ids("up-mini", self.voter_id())
            note_cards = [note_card(n, t, n["id"] in voted_set, mini_id=mini_id, voter=self.voter_id()) for n in notes_rows]

            notes_list_html = (
                f'<div class="ann-list">{"".join(note_cards)}</div>'
                if note_cards
                else f"<p>{esc(t['no_mini_notes'])}</p>"
            )

            add_note_drawer = (
                f'<details class="drawer-box">'
                f"<summary>{esc(t['add_note_drawer'])}</summary>"
                f'<div class="drawer-body">'
                + form(
                    "mini-note-add",
                    f'<input type="hidden" name="mini_id" value="{mini_id}">'
                    f'<label>{esc(t["note_title_label"])}<input type="text" name="title" maxlength="120" placeholder="{esc(t["note_title_ph"])}"></label>'
                    f'<label>{esc(t["note_body_label"])}<textarea name="body" rows="3" maxlength="2000" placeholder="{esc(t["note_body_ph"])}" required></textarea></label>'
                    f'<label>{esc(t["note_photos_label"])}<input type="file" class="note-photo-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
                    f'<div class="note-photo-preview"></div>'
                    f'<label>{esc(t["poll_label"])}<textarea name="poll" rows="3" maxlength="800" placeholder="{esc(t["poll_ph"])}"></textarea>'
                    f'<small class="edit-hint">{esc(t["poll_hint"])}</small></label>'
                    f'<label>{esc(t["su_create_label"])}<input name="signup" maxlength="40" placeholder="{esc(t["su_create_ph"])}">'
                    f'<small class="edit-hint">{esc(t["su_create_hint"])}</small></label>'
                    f'<label class="tag-check"><input type="checkbox" name="pinned" value="1"><span>{esc(t["note_pin_label"])}</span></label>'
                    + button(t["post_note_btn"]),
                )
                + "</div></details>"
            )

            notes_section = (
                f'<section class="mini-notes-panel">'
                f"<h2>{esc(t['mini_notes_heading'])}</h2>"
                f"{notes_list_html}"
                f"</section>"
                f"{add_note_drawer}"
            )

            tracker_section, lightbox_modal = tracker_html(mini, mini_id, t)

            mini_js = asset_script("photo.js")
            body = f"{top_bar}{mini_header}{notes_section}{tracker_section}{lightbox_modal}{mini_js}"

        elif path == "/nachricht":
            title = t["msg_title"]
            if parse_qs(parsed.query).get("gesendet") == ["1"]:
                body = (f'<section class="msg-sent"><h2>{esc(t["msg_sent_title"])}</h2><p>{esc(t["msg_sent_text"])}</p>'
                        f'<p><a href="/nachricht">{esc(t["msg_another"])}</a> · <a href="/">{esc(t["back_overview"])}</a></p></section>')
            else:
                body = (f'<p class="editable-msg">{esc(t["msg_intro"])}</p>'
                        f'<ul class="msg-promises"><li>{esc(t["msg_p1"])}</li><li>{esc(t["msg_p2"])}</li><li>{esc(t["msg_p3"])}</li></ul>'
                        + "<section>" + form(
                            "anon-send",
                            f'<label>{esc(t["msg_text_label"])}<textarea name="body" rows="6" maxlength="3000" required '
                            f'placeholder="{esc(t["msg_text_ph"])}"></textarea></label>'
                            f'<label>{esc(t["note_photos_label"])}<input type="file" class="note-photo-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
                            f'<div class="note-photo-preview"></div>' + button(t["msg_send"]))
                        + "</section>")

        elif path.startswith("/liste/") and len(path.split("/")) == 4 and path.split("/")[2] in ("mini", "ann") and path.split("/")[3].isdigit():
            kind, note_id = path.split("/")[2], int(path.split("/")[3])
            note = db.execute(f"SELECT * FROM {'mini_notes' if kind == 'mini' else 'announcements'} WHERE id=?", (note_id,)).fetchone()
            if not note or not note["signup"]:
                return self.reply(t["page_unavailable"], 404)
            title = note["title"] or (note["body"] or "")[:60]
            back = f"/mini/{note['mini_id']}#note-mini-{note_id}" if kind == "mini" else f"/regeln#note-ann-{note_id}"
            entries = list(db.execute("SELECT * FROM signup_entries WHERE kind=? AND note_id=? ORDER BY id", (kind, note_id)))
            trs = "".join(f'<tr><td>{esc(e["name"])}</td><td>{esc(e["answer"])}</td><td></td></tr>' for e in entries)
            body = (f'<p class="no-print"><a href="{back}">{esc(t["su_back"])}</a></p>'
                    f'<p class="no-print"><button type="button" class="btn-secondary btn-sm js-print">{esc(t["slot_print"])}</button></p>'
                    f'<div class="print-sheet"><h2 class="print-title">{esc(title)}</h2>'
                    f'<table class="print-table su-print-table"><thead><tr><th>{esc(t["su_name"])}</th><th>{esc(note["signup"])}</th>'
                    f'<th>{esc(t["slot_col_notes"])}</th></tr></thead><tbody>{trs}</tbody></table></div>')

        elif path.startswith("/ablauf/") and is_admin and path[8:].removesuffix(".csv").isdigit():
            sset = db.execute("SELECT ss.*, a.title AS ann_title FROM slot_sets ss JOIN announcements a ON a.id = ss.ann_id WHERE ss.id=?",
                              (int(path[8:].removesuffix(".csv")),)).fetchone()
            if not sset:
                return self.reply(t["page_unavailable"], 404)
            taken = list(db.execute("SELECT * FROM slots WHERE set_id=? AND room != '' ORDER BY day, start", (sset["id"],)))
            if path.endswith(".csv"):
                lines = ["Tag;Uhrzeit;Zimmer" if lang == "de" else "Day;Time;Room"]
                for r in taken:
                    d = date.fromisoformat(r["day"])
                    lines.append(f'{slot_day_full(d, lang)};{r["start"]}–{slot_end(r["start"], sset["minutes"])};{r["room"]}')
                data_out = ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="termine.csv"')
                self.send_header("Content-Length", str(len(data_out)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data_out)
                return
            title = t["slot_ablauf"]
            by_day = {}
            for r in taken:
                by_day.setdefault(r["day"], []).append(r)
            screen, printed = "", ""
            for day_iso, rows in by_day.items():
                d = date.fromisoformat(day_iso)
                items = "".join(
                    f'<li id="slot-{r["id"]}" class="{"done" if r["done"] else ""}">'
                    + form("slot-done", f'<input type="hidden" name="id" value="{r["id"]}">'
                           f'<button class="ablauf-line" aria-pressed="{str(bool(r["done"])).lower()}"><span class="ablauf-time">{r["start"]}</span>'
                           f'<span class="ablauf-room">{esc(r["room"])}</span><span class="ablauf-check">{"✓" if r["done"] else ""}</span></button>')
                    + form("slot-free", f'<input type="hidden" name="id" value="{r["id"]}"><input type="hidden" name="next" value="ablauf">'
                           + button(t["slot_free_btn"], "btn-secondary btn-sm"),
                           extra=f'onsubmit="return confirm({esc(json.dumps(t["slot_free_confirm"]))})"')
                    + "</li>" for r in rows)
                screen += f'<section class="ablauf-day"><h2>{esc(slot_day_full(d, lang))}</h2><ul class="ablauf-list">{items}</ul></section>'
                trs = "".join(f'<tr><td>{r["start"]}–{slot_end(r["start"], sset["minutes"])}</td><td>{esc(r["room"])}</td><td></td></tr>' for r in rows)
                printed += (f'<div class="print-page"><h2>{esc(sset["ann_title"])} · {esc(slot_day_full(d, lang))}</h2>'
                            f'<table class="print-table"><thead><tr><th>{esc(t["slot_col_time"])}</th><th>{esc(t["slot_col_room"])}</th>'
                            f'<th>{esc(t["slot_col_notes"])}</th></tr></thead><tbody>{trs}</tbody></table></div>')
            known = slot_rooms_known()
            booked = {kd_norm(r["room"]) for r in taken}
            missing = [n for k, n in sorted(known.items()) if k not in booked]
            missing_html = (f'<div class="msg-banner ablauf-missing"><strong>{esc(t["slot_missing"])}</strong> {esc(", ".join(missing))}</div>'
                            if 0 < len(missing) <= 5 else "")
            body = (f'<p class="no-print"><a href="/regeln#note-ann-{sset["ann_id"]}">{esc(t["slot_back"])}</a></p>'
                    f'<p class="no-print ablauf-sub">{esc(sset["ann_title"])} · {len(taken)} {esc(t["slot_count"])}</p>'
                    f'<div class="no-print admin-btn-row"><button type="button" class="btn-secondary btn-sm js-print">{esc(t["slot_print"])}</button>'
                    f'<a class="btn-secondary btn-sm" href="/ablauf/{sset["id"]}.csv">{esc(t["slot_excel"])}</a></div>'
                    f'<p class="no-print edit-hint">{esc(t["slot_done_hint"])}</p>{missing_html}'
                    f'<div class="no-print">{screen or "<p class=kd-empty>" + esc(t["slot_none_taken"]) + "</p>"}</div>'
                    f'<div class="print-only">{printed}</div>')

        elif path == "/admin/nachrichten" and is_admin:
            title = t["msg_inbox"]
            with db:
                anon_purge()
            folder = parse_qs(parsed.query).get("f", ["new"])[0]
            if folder not in ("new", "todo", "read"):
                folder = "new"
            counts = {k: db.execute("SELECT COUNT(*) FROM anon_msgs WHERE status=?", (k,)).fetchone()[0] for k in ("new", "todo", "read")}
            tabs = "".join(
                f'<a class="sort-pill{" active" if k == folder else ""}" href="/admin/nachrichten?f={k}">{esc(t["msg_f_" + k])} ({counts[k]})</a>'
                for k in ("new", "todo", "read"))
            order = "created_at DESC" if folder != "read" else "status_at DESC"
            cards = ""
            for m in db.execute(f"SELECT * FROM anon_msgs WHERE status=? ORDER BY {order}", (folder,)):
                hidden = f'<input type="hidden" name="id" value="{m["id"]}"><input type="hidden" name="f" value="{folder}">'
                act = lambda a, label, cls="btn-secondary btn-sm", extra="": form(
                    "anon-status", hidden + f'<input type="hidden" name="action" value="{a}">' + button(esc(label), cls), extra=extra)
                if folder == "new":
                    buttons = act("todo", t["msg_to_todo"], "btn-sm") + act("read", t["msg_to_read"])
                elif folder == "todo":
                    buttons = act("done", t["msg_done"], "btn-sm btn-approve")
                else:
                    buttons = act("todo", t["msg_to_todo"], "btn-sm")
                buttons += act("delete", t["remove"], "btn-secondary btn-sm msg-del",
                               f'onsubmit="return confirm({esc(json.dumps(t["msg_delete_confirm"]))})"')
                when = datetime.fromtimestamp(m["created_at"]).strftime("%d.%m.%Y")
                cards += (f'<article class="ann-card msg-card"><div class="ann-meta"><small>{when}</small></div>'
                          + (f'<p class="ann-body">{linkify(m["body"])}</p>' if m["body"] else "")
                          + note_photos_html("msg", m["id"]) + f'<div class="msg-actions">{buttons}</div></article>')
            hint = {"new": "", "todo": t["msg_todo_hint"], "read": t["msg_read_hint"]}[folder]
            body = (f'<p><a href="/admin">{esc(t["msg_back_admin"])}</a></p><div class="booking-sort-bar">{tabs}</div>'
                    + (f'<p class="edit-hint">{esc(hint)}</p>' if hint else "")
                    + (f'<div class="ann-list">{cards}</div>' if cards else f'<p class="kd-empty">{esc(t["msg_empty"])}</p>'))

        elif path == "/etagen" or (path.startswith("/etagen/") and path.split("/")[2].isdigit()):
            parts = path.split("/")
            today = date.today()
            my_f, my_room = self.my_floor()
            if path == "/etagen":
                title = t["floors_title"]
                tiles = ""
                for f in FLOORS:
                    fr = floor_row(f)
                    locked = bool(fr["pin"]) and not self.floor_allowed(fr, is_admin)
                    if locked:
                        status = f'<p class="kd-tile-status">🔒 {esc(t["kd_locked"])}</p>'
                    else:
                        plans, overrides, now_room, _ = kd_status(f, None, today)
                        status = (f'<p class="kd-tile-status">{esc(t["kd_home_now"].format(room=now_room))}</p>' if now_room
                                  else f'<p class="kd-tile-status muted">{esc(t["kd_none_now"])}</p>')
                    mine = f'<span class="kd-tile-mine">{esc(t["kd_my_room_set"].format(room=my_room))}</span>' if my_f == f else ""
                    tiles += (f'<a class="kd-tile{" is-mine" if my_f == f else ""}" href="/etagen/{f}">'
                              f'<span class="kd-tile-num">{f}</span><span class="kd-tile-text"><strong>{esc(t["floor_name"].format(floor=f))}</strong>'
                              f'{status}{mine}</span>{CHEVRON}</a>')
                body = f'<p class="editable-msg">{esc(t["floors_intro"])}</p><div class="kd-tiles">{tiles}</div>'
            else:
                f = int(parts[2])
                if f not in FLOORS or len(parts) > 4 or (len(parts) == 4 and parts[3] not in ("plan", "tausch")):
                    return self.reply(t["page_unavailable"], 404)
                fr = floor_row(f)
                title = t["floor_name"].format(floor=f)
                qs = parse_qs(parsed.query)
                if not self.floor_allowed(fr, is_admin):
                    wrong = f'<p class="msg-banner">{esc(t["kd_pin_wrong"])}</p>' if qs.get("pin") == ["wrong"] else ""
                    body = (f'<p><a href="/etagen">{esc(t["kd_back_floors"])}</a></p>' + panel(
                        esc(t["kd_pin_title"].format(floor=f)),
                        wrong + f'<p>{esc(t["kd_pin_prompt"])}</p>' + form(
                            "floor-unlock",
                            f'<input type="hidden" name="floor" value="{f}">'
                            f'<input name="pin" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" autocomplete="off" required '
                            f'aria-label="PIN" class="kd-pin-input">' + button(t["kd_pin_open"])), "kd-pin-panel"))
                elif len(parts) == 3:
                    plans, overrides, now_room, mine = kd_status(f, my_room if my_f == f else None, today)
                    # month shown
                    try:
                        y, m = (int(x) for x in qs.get("m", [""])[0].split("-"))
                        date(y, m, 1)
                    except ValueError:
                        y, m = today.year, today.month
                    lo = min([today.replace(day=1)] + [p["start"].replace(day=1) for p in plans])
                    hi_m = today.month - 1 + KD_AHEAD_MONTHS
                    hi = date(today.year + hi_m // 12, hi_m % 12 + 1, 1)
                    shown = min(max(date(y, m, 1), lo), hi)
                    prev_m = (shown - timedelta(days=1)).replace(day=1)
                    next_m = (shown + timedelta(days=32)).replace(day=1)
                    nav_prev = (f'<a class="kd-nav" href="/etagen/{f}?m={prev_m:%Y-%m}#kalender" aria-label="{esc(t["kd_prev"])}">‹</a>'
                                if prev_m >= lo else '<span class="kd-nav off">‹</span>')
                    nav_next = (f'<a class="kd-nav" href="/etagen/{f}?m={next_m:%Y-%m}#kalender" aria-label="{esc(t["kd_next"])}">›</a>'
                                if next_m <= hi else '<span class="kd-nav off">›</span>')
                    today_link = (f'<a class="kd-today-link" href="/etagen/{f}#kalender">{esc(t["kd_today"])}</a>'
                                  if (shown.year, shown.month) != (today.year, today.month) else "")
                    my_here = my_room if my_f == f else ""

                    # status
                    status = ""
                    if plans:
                        hues = kd_hues(f)
                        now_chip = (f'<span class="kd-chip" style="--h:{kd_hue(hues, now_room)}">{esc(now_room)}</span>' if now_room else "–")
                        status = f'<div class="kd-status"><div><span class="kd-status-lbl">{esc(t["kd_this_week"])}</span>{now_chip}</div>'
                        if mine:
                            when = (t["kd_you_now"] if mine[0] <= today else kd_range(mine[0], mine[1], lang))
                            status += (f'<div class="kd-status-mine"><span class="kd-status-lbl">{esc(t["kd_your_turn"])}</span>'
                                       f'<strong>{esc(when)}</strong></div>')
                        status += "</div>"

                    # my room
                    names_now = (kd_plan_at(plans, monday_of(today)) or (plans[-1] if plans else None) or {}).get("names", [])
                    if my_here:
                        me_html = (f'<details class="kd-me"><summary>{esc(t["kd_my_room_set"].format(room=my_here))} · '
                                   f'<span class="kd-me-change">{esc(t["kd_change"])}</span></summary>')
                    else:
                        me_html = f'<details class="kd-me"{" open" if names_now else ""}><summary>{esc(t["kd_my_room"])}</summary>'
                    if names_now:
                        opts = (f'<option value="" disabled{"" if my_here else " selected"}>{esc(t["kd_pick_room"])}</option>'
                                + "".join(f'<option value="{esc(n)}"{" selected" if kd_norm(n) == kd_norm(my_here) else ""}>{esc(n)}</option>'
                                          for n in names_now))
                        me_html += (f'<p class="kd-me-hint">{esc(t["kd_my_room_hint"])}</p>' + form(
                            "floor-me", f'<input type="hidden" name="floor" value="{f}">'
                            f'<div class="kd-me-row"><select name="room" required aria-label="{esc(t["kd_my_room"])}">{opts}</select>'
                            + button(t["kd_save"], "btn-sm") + "</div>")
                            + (form("floor-me", f'<input type="hidden" name="floor" value="{f}"><input type="hidden" name="room" value="">'
                                    + button(t["kd_forget"], "btn-secondary btn-sm"), extra='class="kd-forget"') if my_f == f else ""))
                    me_html += "</details>"

                    cal = kd_month_html(f, shown.year, shown.month, lang, my_here, today)
                    actions = (f'<div class="kd-actions"><a class="btn-secondary" href="/etagen/{f}/plan">{esc(t["kd_edit_plan"])}</a>'
                               + (f'<a class="btn-secondary" href="/etagen/{f}/tausch">{esc(t["kd_swap_once"])}</a>' if plans else "")
                               + "</div>")
                    calendar = (f'<section class="kd-section" id="kalender"><h2>{esc(t["kd_heading"])}</h2>{status}'
                                + ("" if plans else f'<p class="kd-empty">{esc(t["kd_no_plan"])}</p>')
                                + f'<div class="kd-monthbar">{nav_prev}<strong>{MONTHS[lang][shown.month - 1]} {shown.year}</strong>{nav_next}{today_link}</div>'
                                + cal + actions + "</section>")

                    # change history
                    logs = list(db.execute("SELECT * FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 5", (f,)))
                    if logs:
                        items = "".join(f'<li><small>{datetime.fromtimestamp(lg["created_at"]).strftime("%d.%m.%Y %H:%M")}</small>'
                                        f'<span>{esc(lg["summary"])}</span></li>' for lg in logs)
                        changes = (f'<ul class="kd-log">{items}</ul>' + form(
                            "floor-undo", f'<input type="hidden" name="floor" value="{f}">' + button(t["kd_undo"], "btn-secondary btn-sm"),
                            extra=f'onsubmit="return confirm({esc(json.dumps(t["kd_undo_confirm"]))})"'))
                    else:
                        changes = f'<p class="kd-empty">{esc(t["kd_no_changes"])}</p>'
                    changes_html = (f'<details class="drawer-box"><summary>{esc(t["kd_changes"])} ({len(logs)})</summary>'
                                    f'<div class="drawer-body">{changes}</div></details>')

                    # duty description
                    info = render_message_html(fr["info"]) or f'<p class="kd-empty">{esc(t["kd_info_empty"])}</p>'
                    if can_manage_general:
                        info += (f'<details class="inline-edit">{icon_control("edit", t["kd_info_edit"], tag="summary")}'
                                 + form("floor-info", f'<input type="hidden" name="floor" value="{f}">'
                                        f'<textarea name="info" rows="5" maxlength="2000">{esc(fr["info"])}</textarea>'
                                        f'<small class="edit-hint">{esc(t["kd_info_hint"])}</small>' + button(t["kd_save"]),
                                        extra='class="inline-edit-form"') + "</details>")
                    info_html = f'<section class="kd-section kd-info"><h2>{esc(t["kd_info_heading"])}</h2><div class="editable-msg">{info}</div></section>'

                    # floor budget (same tracker as in activities)
                    mini = db.execute("SELECT * FROM mini_activities WHERE id=?", (fr["mini_id"],)).fetchone()
                    tracker, lightbox = tracker_html(mini, fr["mini_id"], t, summary=t["kd_budget"])
                    tracker = f'<div id="kasse">{tracker}</div>'

                    settings = ""
                    if can_manage_general:
                        pin_input = ('<input name="{n}" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" '
                                     'autocomplete="off" class="kd-pin-input"{req}>')
                        need_old = bool(fr["pin"]) and not is_admin
                        old_field = (f'<label>{esc(t["kd_pin_old"])}{pin_input.format(n="old_pin", req=" required")}</label>'
                                     if need_old else "")
                        hint = f'<p class="edit-hint">{esc(t["kd_pin_admin_hint"])}</p>' if (is_admin and fr["pin"]) else ""
                        settings = (f'<details class="drawer-box"><summary>{esc(t["kd_settings"])}</summary><div class="drawer-body">'
                                    f'<p>{esc(t["kd_pin_on"] if fr["pin"] else t["kd_pin_off"])}</p>{hint}'
                                    + form("floor-pin", f'<input type="hidden" name="floor" value="{f}">' + old_field
                                           + f'<label>{esc(t["kd_pin_label"])}{pin_input.format(n="pin", req="")}</label>'
                                           + button(t["kd_pin_save"], "btn-sm"))
                                    + "</div></details>")

                    body = (f'<div class="act-top-bar"><a href="/etagen">{esc(t["kd_back_floors"])}</a></div>'
                            f'{me_html}{calendar}{changes_html}{info_html}{tracker}{settings}{lightbox}'
                            + asset_script("photo.js"))
                elif parts[3] == "plan":
                    title = t["kd_plan_title"].format(floor=f)
                    plans = kd_plans(f)
                    current = (kd_plan_at(plans, monday_of(today) + timedelta(days=7)) or (plans[-1] if plans else None))
                    cur_names = current["names"] if current else []
                    try:
                        count = max(1, min(40, int(qs.get("n", [""])[0])))
                    except ValueError:
                        count = len(cur_names) or 8
                    same = count == len(cur_names)
                    known = sorted({r["name"] for r in db.execute("SELECT name FROM kd_colors WHERE floor=?", (f,))})
                    lines = "".join(
                        f'<label class="kd-line"><span>{i + 1}.</span><input name="names" maxlength="30" required list="kd-known" '
                        f'value="{esc(cur_names[i]) if same else ""}" aria-label="{esc(t["kd_plan_room"].format(n=i + 1))}"></label>'
                        for i in range(count))
                    hint = (t["kd_plan_samecount"] if same else t["kd_plan_newcount"]) if cur_names else ""
                    next_mon = monday_of(today) + timedelta(days=7)
                    mondays = [monday_of(today) + timedelta(days=7 * w) for w in range(-12, 53)]
                    start_opts = ""
                    for mo in mondays:
                        sfx = (f' ({t["kd_this_week_sfx"]})' if mo == monday_of(today)
                               else f' ({t["kd_next_week_sfx"]})' if mo == next_mon else "")
                        day_txt = f"{mo.day}.{mo.month}.{mo.year}" if lang == "de" else f"{mo.day}/{mo.month}/{mo.year}"
                        label = f'{WEEKDAYS[lang][0]} {day_txt}{sfx}'
                        start_opts += f'<option value="{mo.isoformat()}"{" selected" if mo == next_mon else ""}>{esc(label)}</option>'
                    body = (f'<p><a href="/etagen/{f}">{esc(t["kd_back_floor"].format(floor=f))}</a></p>'
                            f'<p class="editable-msg">{esc(t["kd_plan_intro"])}</p>'
                            f'<section class="kd-section">'
                            f'<form method="get" action="/etagen/{f}/plan" class="kd-count-form" id="kd-count-form">'
                            f'<label>{esc(t["kd_plan_count"])}<input type="number" name="n" min="1" max="40" value="{count}" '
                            f'data-current="{len(cur_names)}" data-names="{esc(json.dumps(cur_names, ensure_ascii=False))}"></label>'
                            f'<button type="submit" class="btn-secondary btn-sm kd-count-btn">OK</button></form>'
                            + form("floor-plan",
                                   f'<input type="hidden" name="floor" value="{f}"><input type="hidden" name="action" value="preview">'
                                   f'<fieldset class="kd-lines-box"><legend class="field-title">{esc(t["kd_plan_names"])}</legend>'
                                   f'<p class="kd-line-hint" id="kd-line-hint" data-same="{esc(t["kd_plan_samecount"])}" '
                                   f'data-new="{esc(t["kd_plan_newcount"])}" data-room="{esc(t["kd_plan_room"])}">{esc(hint)}</p>'
                                   f'<div class="kd-lines" id="kd-lines">{lines}</div></fieldset>'
                                   f'<datalist id="kd-known">{"".join(f"<option value={chr(34)}{esc(k)}{chr(34)}></option>" for k in known)}</datalist>'
                                   f'<label>{esc(t["kd_plan_start"])}<select name="start">{start_opts}</select></label>'
                                   + button(t["kd_preview_btn"]))
                            + "</section>"
                            + (form("floor-plan-delete", f'<input type="hidden" name="floor" value="{f}">'
                                    + button(t["kd_delete_plan"], "btn-sm"),
                                    extra=f'class="kd-delete" onsubmit="return confirm({esc(json.dumps(t["kd_delete_confirm"]))})"')
                               if plans else "")
                            + asset_script("floors.js"))
                else:  # one-off swap
                    title = t["kd_swap_title"].format(floor=f)
                    plans = kd_plans(f)
                    if not plans:
                        return self.redirect(f"/etagen/{f}")
                    try:
                        weeks = max(4, min(52, int(qs.get("w", ["10"])[0])))
                    except ValueError:
                        weeks = 10
                    names_now = (kd_plan_at(plans, monday_of(today)) or plans[-1])["names"]
                    opts = "".join(f'<option value="{esc(n)}">{esc(n)}</option>' for n in names_now)
                    more = (f'<p><a href="/etagen/{f}/tausch?w={min(52, weeks + 10)}">{esc(t["kd_more_weeks"])}</a></p>'
                            if weeks < 52 else "")
                    body = (f'<p><a href="/etagen/{f}">{esc(t["kd_back_floor"].format(floor=f))}</a></p>'
                            f'<p class="editable-msg">{esc(t["kd_swap_intro"])}</p>'
                            + form("floor-swap",
                                   f'<input type="hidden" name="floor" value="{f}">'
                                   + kd_pick_html(f, lang, today, weeks)
                                   + f'<div class="kd-swap-actions"><button type="submit" name="action" value="swap">{esc(t["kd_swap_btn"])}</button>'
                                   f'<div class="kd-cover"><label>{esc(t["kd_cover_label"])}<select name="room">{opts}</select></label>'
                                   f'<button type="submit" name="action" value="cover" class="btn-secondary">{esc(t["kd_cover_btn"])}</button></div></div>'
                                   f'<div class="kd-offer-actions"><p class="edit-hint">{esc(t["kd_offer_hint"])}</p>'
                                   f'<button type="submit" name="action" value="offer" class="btn-secondary">{esc(t["kd_offer_btn"])}</button>'
                                   f'<button type="submit" name="action" value="unoffer" class="btn-secondary">{esc(t["kd_unoffer_btn"])}</button></div>',
                                   extra='class="kd-swap-form"')
                            + more + asset_script("floors.js"))

        elif path == "/dienste":
            title = t["house_duties"]
            body = message_block("duties_intro", lang, can_duties, "/dienste")
            duty_cards = ""
            for r in db.execute("SELECT * FROM duties ORDER BY duty"):
                controls = (
                    form("remove-duty", f'<input type="hidden" name="id" value="{r[0]}">' + button(t["remove_entry"]))
                    if can_duties
                    else ""
                )
                duty_cards += panel(esc(r[1]), f"<p>{esc(r[2])}</p>" + controls)
            body += duty_cards or f"<p>{t['no_duties']}</p>"
            if can_duties:
                body += panel(
                    t["add_duty"],
                    form("duty", field(t["duty_label"], "duty") + field(t["contact_label"], "contact") + button(t["save"])),
                )

        elif path == "/admin" and can_manage_passwords:
            title = t["admin_settings"]
            new_msgs = db.execute("SELECT COUNT(*) FROM anon_msgs WHERE status='new'").fetchone()[0]
            body = (f'<a class="kd-tile msg-admin-link" href="/admin/nachrichten"><span class="kd-tile-num">✉</span>'
                    f'<span class="kd-tile-text"><strong>{esc(t["msg_inbox"])}</strong><span class="kd-tile-status">'
                    f'{esc(t["msg_home_many"].format(n=new_msgs) if new_msgs != 1 else t["msg_home_one"])}</span></span>{CHEVRON}</a>')
            body += panel(
                t["change_resident_pw"],
                form("rotate", field(t["new_shared_pw"], "password", "password", 'minlength="10"') + button(t["change_logout_residents"])),
            )
            body += panel(
                t["change_dienstleiter_pw"],
                form("rotate-dienstleiter", field(t["new_shared_pw"], "password", "password", 'minlength="10"') + button(t["change_logout_dienstleiter"])),
            )
            body += panel(
                t["your_pw"],
                form(
                    "password",
                    field(t["current_pw"], "old", "password")
                    + field(t["new_pw"], "password", "password", 'minlength="10"')
                    + button(t["change_pw"]),
                ),
            )
            if role == "leitung":
                body += panel(
                    t["create_admin"],
                    form(
                        "add",
                        field(t["account_name"], "name")
                        + field(t["initial_pw"], "password", "password", 'minlength="10"')
                        + button(t["create_account"]),
                    ),
                )
                for r in db.execute("SELECT name FROM accounts WHERE name NOT IN ('leitung','residents','dienstleiter')"):
                    body += form(
                        "revoke",
                        f'<input type="hidden" name="name" value="{esc(r[0])}">'
                        + button(esc(r[0]) + f" · {t['revoke_access']}"),
                    )
            # Section PINs: admins set a new PIN without the old one (e.g. new coordinators, forgotten PIN).
            pin_rows = "".join(
                form("section-pin", f'<input type="hidden" name="key" value="{k}"><input type="hidden" name="next" value="/admin">'
                     f'<div class="sec-admin-row"><span>{esc(t["sec_names"][k])}</span>'
                     f'<input name="pin" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" autocomplete="off" required '
                     f'class="kd-pin-input" aria-label="{esc(t["sec_new_pin"])}">' + button(t["kd_pin_save"], "btn-sm") + "</div>")
                for k in SECTIONS)
            body += (f'<details class="drawer-box"><summary>{esc(t["sec_admin_title"])}</summary><div class="drawer-body">'
                     f'<p class="edit-hint">{esc(t["sec_admin_hint"])}</p>{pin_rows}</div></details>')
            # Usage numbers last and folded away: only the title shows until it is tapped.
            body += (f'<details class="drawer-box usage-drawer"><summary>{esc(t["usage_title"])}</summary>'
                     f'<div class="drawer-body">{usage_html(t)}</div></details>')
        else:
            return self.reply(t["page_unavailable"], 404)

        for key, base in SECTION_PATHS.items():
            if path == base:
                body += self.section_tools_html(key, t, level)
        is_detail = (
            (path.startswith("/objekte/") and path[9:].isdigit())
            or (path.startswith("/gast/") and path[6:].isdigit())
            or (path.startswith("/aktivitaeten/") and path[14:].isdigit())
            or (path.startswith("/mini/") and path[6:].isdigit())
            or path.startswith("/etagen/")
        )
        self.reply(page(title, body, nav, lang=lang, current_path=full_current_path, compact_title=is_detail,
                        level=level, topnav=links, tabbar=tabbar))

    def _post(self):
        lang = self.lang()
        t = TEXT[lang]
        data = parse_qs(self._raw_body.decode("utf-8", "replace"))

        def val(k, limit=200):
            s = data.get(k, [""])[0].strip()
            if not s or len(s) > limit:
                raise ValueError(k)
            return s

        path = self.path
        role = self.role()
        level = self.access_level()
        is_admin = level == "admin"
        if role and data.get("mini_id"):
            # Every budget/notes action names its tracker. If it is a floor's cash box, the floor PIN applies.
            try:
                tracker_floor = floor_of_mini(int(data["mini_id"][0]))
            except ValueError:
                tracker_floor = None
            if tracker_floor and not self.floor_allowed(floor_row(tracker_floor), is_admin):
                return self.reply("", 403)
        can_manage_general = level in ("admin", "dienstleiter")
        can_manage_guestroom = is_admin
        can_manage_rules_news = is_admin
        can_manage_passwords = is_admin
        path_section = {"/add-tag": "shelf", "/remove-tag": "shelf", "/add-machine": "laundry", "/edit-machine": "laundry",
                        "/remove-machine": "laundry", "/remove-duty": "duties", "/duty": "duties",
                        "/remove-activity-photo": "activities"}

        try:
            if path == "/login":
                ip = self.client_ip()
                wait = login_wait(ip)
                if wait:
                    return self.reply(
                        page(t["login_failed"], "<p>" + t["too_many_logins"].format(mins=(wait + 59) // 60) + "</p>",
                             lang=lang, current_path="/"),
                        429,
                    )
                name = val("account")
                if not valid(name, val("password")):
                    login_failed(ip)
                    return self.reply(
                        page(
                            t["login_failed"],
                            f'<a href="/">{t["back_residents"]}</a> · '
                            f'<a href="/dienstleiter">{t["back_dienstleiter"]}</a> · '
                            f'<a href="/admin">{t["go_admin"]}</a>',
                            lang=lang,
                            current_path="/",
                        ),
                        403,
                    )
                login_succeeded(ip)
                count_usage("login_residents" if name == "residents" else "login_staff")
                token = secrets.token_urlsafe(32)
                ttl = session_ttl(name)
                sessions[token] = (name, time.time() + ttl)
                return self.redirect("/", token, max_age=ttl)
            if not role:
                return self.reply("", 403)
            if path == "/logout":
                tok = self.token()
                sessions.pop(tok, None)
                return self.redirect("/", "")
            new_voter = None
            extra_cookies = []
            with db:
                if path == "/book":
                    room_id = int(val("room_id"))
                    room = db.execute("SELECT id, max_guests, price FROM rooms WHERE id=?", (room_id,)).fetchone()
                    if not room:
                        raise ValueError()
                    arrival = date.fromisoformat(val("arrival"))
                    departure = date.fromisoformat(val("departure"))
                    guests = int(val("guests"))
                    if arrival < date.today() or departure <= arrival or not 1 <= guests <= room["max_guests"]:
                        raise ValueError()
                    if room_has_conflict(room_id, arrival, departure):
                        raise ValueError("conflict")
                    notes = data.get("notes", [""])[0].strip()
                    if len(notes) > 1000 or len(notes.split()) > 100:
                        raise ValueError()
                    bedding = 1 if data.get("bedding", [""])[0] == "1" else 0
                    nights = (departure - arrival).days
                    total_price = nights * float(room["price"]) + (BEDDING_FEE if bedding else 0)
                    booking_status = "approved" if can_manage_guestroom else "pending"
                    approved_ts = int(time.time()) if can_manage_guestroom else 0
                    db.execute(
                        """INSERT INTO bookings(room_id, name, arrival, departure, guests, bedding, total_price, notes, status, approved_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (room_id, val("name", 80), arrival.isoformat(), departure.isoformat(), guests, bedding, total_price, notes, booking_status, approved_ts),
                    )
                    dest = "/gast" if can_manage_guestroom else "/danke"
                elif path == "/item":
                    tags_map = get_tags_map()
                    item_title = val("title", 120)
                    desc = data.get("description", [""])[0].strip()
                    if len(desc) > 1000 or len(desc.split()) > 100:
                        raise ValueError()
                    chosen_tags = [k for k in data.get("tags", []) if k in tags_map]
                    if not chosen_tags:
                        raise ValueError()
                    photo = base64.b64decode(val("image", 2000000), validate=True)
                    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                        raise ValueError()
                    thumb = None
                    thumb_raw = data.get("thumb", [""])[0].strip()
                    if thumb_raw and len(thumb_raw) <= 400000:
                        thumb = base64.b64decode(thumb_raw, validate=True)
                        if not (thumb.startswith(b"\xff\xd8\xff") and thumb.endswith(b"\xff\xd9")):
                            thumb = None
                    db.execute(
                        "INSERT INTO items(title,image,thumb,description,tags,created_at) VALUES (?,?,?,?,?,?)",
                        (item_title, photo, thumb, desc, ",".join(dict.fromkeys(chosen_tags)), int(time.time())),
                    )
                    dest = "/objekte"
                elif path == "/take-item":
                    db.execute("UPDATE items SET taken_at=? WHERE id=? AND taken_at=0", (int(time.time()), val("id")))
                    dest = "/objekte"
                elif path == "/restore-item":
                    db.execute("UPDATE items SET taken_at=0 WHERE id=? AND taken_at > ?",
                               (val("id"), int(time.time()) - TAKEN_GRACE_SECS))
                    dest = "/objekte"
                elif path == "/machine-start":
                    sync_machines()
                    m_id = int(val("id"))
                    m = db.execute("SELECT status FROM machines WHERE id=?", (m_id,)).fetchone()
                    if not m or m["status"] not in ("free", "pending"):
                        raise ValueError()
                    quick = data.get("dur", [""])[0].strip()
                    if quick:
                        # one-tap start: begins now (the server's clock) and runs for the chosen minutes
                        clock = datetime.now()
                        hh, mm = clock.hour, clock.minute
                        dur_h, dur_m = divmod(int(quick), 60)
                    else:
                        hh_str, mm_str = val("start_time", 10).split(":")
                        hh, mm = int(hh_str), int(mm_str)
                        if not (0 <= hh <= 23 and 0 <= mm <= 59):
                            raise ValueError("start_time")
                        dur_h = int(val("hours", 5))
                        dur_m = int(val("minutes", 5))
                    dur_secs = dur_h * 3600 + dur_m * 60
                    if not (0 <= dur_h <= 12 and 0 <= dur_m <= 59 and 60 <= dur_secs <= 12 * 3600):
                        raise ValueError()
                    now_dt = datetime.now().astimezone()
                    start_dt = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
                    start_ts = int(start_dt.timestamp())
                    now_ts = int(now_dt.timestamp())
                    if start_ts - now_ts > 12 * 3600:
                        start_ts -= 86400
                    elif now_ts - start_ts > 12 * 3600:
                        start_ts += 86400
                    end_ts = start_ts + dur_secs
                    if end_ts <= now_ts:
                        raise ValueError()
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    db.execute(
                        "UPDATE machines SET status='occupied', start_ts=?, end_ts=?, reserved=0, pending_until=0, owner=?, res_owner='' WHERE id=?",
                        (start_ts, end_ts, voter, m_id),
                    )
                    dest = "/wasch"
                elif path == "/machine-end":
                    sync_machines()
                    m_id = int(val("id"))
                    m = db.execute("SELECT status, reserved FROM machines WHERE id=?", (m_id,)).fetchone()
                    if not m or m["status"] != "occupied":
                        raise ValueError()
                    now_ts = int(time.time())
                    if m["reserved"]:
                        pend_end = now_ts + get_laundry_grace_mins() * 60
                        db.execute(
                            "UPDATE machines SET status='pending', start_ts=0, end_ts=0, reserved=0, pending_until=? WHERE id=?",
                            (pend_end, m_id),
                        )
                    else:
                        db.execute(
                            "UPDATE machines SET status='free', start_ts=0, end_ts=0, reserved=0, pending_until=0 WHERE id=?",
                            (m_id,),
                        )
                    dest = "/wasch"
                elif path == "/machine-reserve":
                    sync_machines()
                    m_id = int(val("id"))
                    m = db.execute("SELECT status, reserved FROM machines WHERE id=?", (m_id,)).fetchone()
                    if not m or m["status"] != "occupied" or m["reserved"]:
                        raise ValueError()
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    db.execute("UPDATE machines SET reserved=1, res_owner=? WHERE id=?", (voter, m_id))
                    dest = "/wasch"
                elif path == "/machine-unreserve":
                    sync_machines()
                    m_id = int(val("id"))
                    db.execute("UPDATE machines SET reserved=0, res_owner='' WHERE id=? AND status='occupied'", (m_id,))
                    dest = "/wasch"
                # --- Activities, Mini-Activities, Gallery, Notes & Tracker ---
                elif path == "/add-activity":
                    act_title = val("title", 100)
                    photo = base64.b64decode(val("image", 2000000), validate=True)
                    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                        raise ValueError()
                    db.execute(
                        "INSERT INTO activities(title, image, created_at) VALUES (?,?,?)",
                        (act_title, photo, int(time.time())),
                    )
                    dest = "/aktivitaeten"
                elif path == "/remove-activity":
                    if not self.section_ok("activities", level):
                        return self.reply("", 403)
                    db.execute("UPDATE activities SET deleted_at=? WHERE id=? AND deleted_at = 0", (int(time.time()), int(val("id"))))
                    dest = "/aktivitaeten"
                elif path == "/activity-restore":
                    if not self.section_ok("activities", level):
                        return self.reply("", 403)
                    act_id = int(val("id"))
                    db.execute("UPDATE activities SET deleted_at=0 WHERE id=?", (act_id,))
                    dest = f"/aktivitaeten/{act_id}"
                elif path == "/add-activity-photo":
                    act_id = int(val("activity_id"))
                    if not db.execute("SELECT 1 FROM activities WHERE id=? AND deleted_at = 0", (act_id,)).fetchone():
                        raise ValueError()
                    caption = data.get("caption", [""])[0].strip()
                    if len(caption) > 140:
                        raise ValueError()
                    photo = base64.b64decode(val("image", 2000000), validate=True)
                    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                        raise ValueError()
                    db.execute(
                        "INSERT INTO activity_photos(activity_id, image, caption, created_at) VALUES (?,?,?,?)",
                        (act_id, photo, caption, int(time.time())),
                    )
                    dest = f"/aktivitaeten/{act_id}"
                elif path == "/remove-activity-photo":
                    if not self.section_ok("activities", level):
                        return self.reply("", 403)
                    photo_id = int(val("id"))
                    act_id = int(val("activity_id"))
                    db.execute("DELETE FROM activity_photos WHERE id=? AND activity_id=?", (photo_id, act_id))
                    dest = f"/aktivitaeten/{act_id}"
                elif path == "/add-mini-activity":
                    act_id = int(val("activity_id"))
                    if not db.execute("SELECT 1 FROM activities WHERE id=? AND deleted_at = 0", (act_id,)).fetchone():
                        raise ValueError()
                    m_title = val("title", 100)
                    max_p = int(val("max_participants", 10))
                    if not 1 <= max_p <= 200:
                        raise ValueError()
                    photo = base64.b64decode(val("image", 2000000), validate=True)
                    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                        raise ValueError()
                    now_ts = int(time.time())
                    ev_date, ev_time = parse_event(data)
                    cur = db.execute(
                        """INSERT INTO mini_activities(activity_id, title, max_participants, image, created_at, event_date, event_time)
                           VALUES (?,?,?,?,?,?,?)""",
                        (act_id, m_title, max_p, photo, now_ts, ev_date, ev_time),
                    )
                    new_mini_id = cur.lastrowid
                    db.execute(
                        "INSERT INTO mini_notes(mini_id, title, body, pinned, votes, created_at) VALUES (?,?,?,1,0,?)",
                        (new_mini_id, t["starter_note_title"], t["starter_note_body"], now_ts),
                    )
                    dest = f"/mini/{new_mini_id}"
                elif path == "/remove-mini-activity":
                    m_id = int(val("id"))
                    act_id = int(val("activity_id"))
                    db.execute("UPDATE mini_activities SET deleted_at=? WHERE id=? AND activity_id > 0 AND deleted_at = 0",
                               (int(time.time()), m_id))
                    dest = f"/aktivitaeten/{act_id}"
                elif path == "/mini-note-add":
                    m_id = int(val("mini_id"))
                    if not db.execute("SELECT 1 FROM mini_activities WHERE id=?", (m_id,)).fetchone():
                        raise ValueError()
                    n_title = data.get("title", [""])[0].strip()
                    if len(n_title) > 120:
                        raise ValueError()
                    n_photos = parse_note_photos(data)
                    n_body = data.get("body", [""])[0].strip()
                    if len(n_body) > 2000 or not (n_body or n_photos):
                        raise ValueError("body")
                    n_pin = 1 if data.get("pinned", ["0"])[0] == "1" else 0
                    cur = db.execute(
                        "INSERT INTO mini_notes(mini_id, title, body, pinned, votes, created_at, poll, signup) VALUES (?,?,?,?,0,?,?,?)",
                        (m_id, n_title, n_body, n_pin, int(time.time()), parse_poll(data.get("poll", [""])[0]),
                         data.get("signup", [""])[0].strip()[:40]),
                    )
                    save_note_photos("mini", cur.lastrowid, n_photos)
                    dest = f"/mini/{m_id}"
                elif path == "/mini-note-edit":
                    n_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    n_title = data.get("title", [""])[0].strip()
                    if len(n_title) > 120:
                        raise ValueError()
                    n_body = val("body", 2000)
                    db.execute(
                        "UPDATE mini_notes SET title=?, body=? WHERE id=? AND mini_id=?",
                        (n_title, n_body, n_id, m_id),
                    )
                    dest = f"/mini/{m_id}"
                elif path == "/mini-note-pin":
                    n_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    db.execute(
                        "UPDATE mini_notes SET pinned = CASE WHEN pinned=1 THEN 0 ELSE 1 END WHERE id=? AND mini_id=?",
                        (n_id, m_id),
                    )
                    dest = f"/mini/{m_id}"
                elif path == "/mini-note-vote":
                    n_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    if not db.execute("SELECT 1 FROM mini_notes WHERE id=? AND mini_id=?", (n_id, m_id)).fetchone():
                        raise ValueError()
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    delta = toggle_upvote("up-mini", n_id, voter)
                    db.execute("UPDATE mini_notes SET votes = MAX(0, votes + ?) WHERE id=? AND mini_id=?", (delta, n_id, m_id))
                    dest = f"/mini/{m_id}#note-mini-{n_id}"
                elif path == "/poll-vote":
                    kind = val("kind", 4)
                    n_id = int(val("id"))
                    opt = int(data.get("opt", [""])[0])
                    if kind == "mini":
                        row = db.execute("SELECT poll, mini_id FROM mini_notes WHERE id=?", (n_id,)).fetchone()
                        dest = f"/mini/{row['mini_id']}#note-mini-{n_id}" if row else "/aktivitaeten"
                    elif kind == "ann":
                        row = db.execute("SELECT poll FROM announcements WHERE id=?", (n_id,)).fetchone()
                        dest = f"/regeln#note-ann-{n_id}"
                    else:
                        raise ValueError()
                    if not row or not (0 <= opt < len(json.loads(row["poll"] or "[]"))):
                        raise ValueError()
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    key = (kind, n_id, opt, voter)
                    if db.execute("SELECT 1 FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key).fetchone():
                        db.execute("DELETE FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key)
                    else:
                        db.execute("INSERT INTO poll_votes(kind, note_id, opt, voter) VALUES (?,?,?,?)", key)
                elif path == "/mini-note-delete":
                    n_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    db.execute("DELETE FROM mini_notes WHERE id=? AND mini_id=?", (n_id, m_id))
                    db.execute("DELETE FROM poll_votes WHERE kind IN ('mini','up-mini') AND note_id=?", (n_id,))
                    db.execute("DELETE FROM note_photos WHERE kind='mini' AND note_id=?", (n_id,))
                    db.execute("DELETE FROM signup_entries WHERE kind='mini' AND note_id=?", (n_id,))
                    dest = f"/mini/{m_id}"
                elif path == "/mini-budget-settings":
                    m_id = int(val("mini_id"))
                    contrib = parse_eur(data.get("contribution", ["0"])[0])
                    start_bal = parse_eur(data.get("starting_balance", ["0"])[0])
                    db.execute(
                        "UPDATE mini_activities SET contribution=?, starting_balance=? WHERE id=?",
                        (contrib, start_bal, m_id),
                    )
                    dest = tracker_dest(m_id)
                elif path == "/mini-member-add":
                    m_id = int(val("mini_id"))
                    if not db.execute("SELECT 1 FROM mini_activities WHERE id=?", (m_id,)).fetchone():
                        raise ValueError()
                    mem_name = val("name", 60)
                    db.execute(
                        "INSERT INTO mini_members(mini_id, name, paid, paid_date) VALUES (?,?,0,'')",
                        (m_id, mem_name),
                    )
                    dest = tracker_dest(m_id)
                elif path == "/mini-member-toggle":
                    mem_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    row = db.execute("SELECT paid FROM mini_members WHERE id=? AND mini_id=?", (mem_id, m_id)).fetchone()
                    if not row:
                        raise ValueError()
                    next_paid = 0 if row["paid"] else 1
                    paid_dt = date.today().strftime("%d/%m/%Y") if next_paid else ""
                    db.execute(
                        "UPDATE mini_members SET paid=?, paid_date=? WHERE id=? AND mini_id=?",
                        (next_paid, paid_dt, mem_id, m_id),
                    )
                    dest = tracker_dest(m_id)
                elif path == "/mini-member-remove":
                    mem_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    db.execute("DELETE FROM mini_members WHERE id=? AND mini_id=?", (mem_id, m_id))
                    dest = tracker_dest(m_id)
                elif path == "/mini-log-add":
                    m_id = int(val("mini_id"))
                    if not db.execute("SELECT 1 FROM mini_activities WHERE id=?", (m_id,)).fetchone():
                        raise ValueError()
                    log_date = val("log_date", 20)
                    person = val("person", 80)
                    took_out = parse_eur(data.get("took_out", ["0"])[0])
                    put_back = parse_eur(data.get("put_back", ["0"])[0])
                    if took_out == 0 and put_back == 0:
                        raise ValueError()
                    raw_items = data.get("items_json", ["[]"])[0]
                    if len(raw_items) > 10000:
                        raise ValueError()
                    parsed_items = json.loads(raw_items)
                    clean_items = []
                    for it in parsed_items[:40]:
                        nm = str(it.get("name", "")).strip()[:80]
                        amt = parse_eur(it.get("amount", 0))
                        if nm or amt > 0:
                            clean_items.append({"name": nm, "amount": amt})

                    raw_receipts = data.get("receipts_json", ["[]"])[0]
                    if len(raw_receipts) > 8500000:
                        raise ValueError()
                    receipts_b64 = json.loads(raw_receipts)
                    decoded_receipts = []
                    for b64_str in receipts_b64[:4]:
                        img_bytes = base64.b64decode(str(b64_str), validate=True)
                        if not img_bytes.startswith(b"\xff\xd8\xff") or not img_bytes.endswith(b"\xff\xd9"):
                            raise ValueError()
                        decoded_receipts.append(img_bytes)

                    cur = db.execute(
                        """INSERT INTO mini_logs(mini_id, log_date, person, took_out, put_back, items_json, created_at)
                           VALUES (?,?,?,?,?,?,?)""",
                        (m_id, log_date, person, took_out, put_back, json.dumps(clean_items), int(time.time())),
                    )
                    new_log_id = cur.lastrowid
                    for img_bytes in decoded_receipts:
                        db.execute("INSERT INTO mini_log_photos(log_id, image) VALUES (?,?)", (new_log_id, img_bytes))
                    dest = tracker_dest(m_id)
                elif path == "/mini-log-delete":
                    lg_id = int(val("id"))
                    m_id = int(val("mini_id"))
                    db.execute("DELETE FROM mini_log_photos WHERE log_id=?", (lg_id,))
                    db.execute("DELETE FROM mini_logs WHERE id=? AND mini_id=?", (lg_id, m_id))
                    dest = tracker_dest(m_id)

                # --- Editable Settings (Scoped by Sector) ---
                elif path in ("/floor-unlock", "/floor-me", "/floor-plan", "/floor-plan-delete", "/floor-swap",
                              "/floor-undo", "/floor-info", "/floor-pin"):
                    f = int(val("floor", 2))
                    if f not in FLOORS:
                        raise ValueError()
                    fr = floor_row(f)
                    dest = f"/etagen/{f}"
                    if path == "/floor-unlock":
                        ip = self.client_ip()
                        if login_wait(ip):
                            return self.redirect(dest + "?pin=wrong")
                        pin = data.get("pin", [""])[0].strip()
                        salt, _, digest_v = (fr["pin"] or "").partition(".")
                        if fr["pin"] and hmac.compare_digest(pin_digest(pin, salt), digest_v):
                            login_succeeded(ip)
                            extra_cookies.append(f"fl{f}={floor_pass(fr)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
                        else:
                            login_failed(ip)
                            dest += "?pin=wrong"
                    elif not self.floor_allowed(fr, is_admin):
                        raise ValueError()
                    elif path == "/floor-me":
                        room = data.get("room", [""])[0].strip()
                        if len(room) > 30:
                            raise ValueError()
                        if room:
                            extra_cookies.append(f"myfloor={f}:{quote(room, safe='')}; HttpOnly; SameSite=Strict; Path=/; Max-Age=34560000")
                        elif self.my_floor()[0] == f:
                            extra_cookies.append("myfloor=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                    elif path == "/floor-plan":
                        names = [" ".join(n.split()) for n in data.get("names", [])]
                        if not names or len(names) > 40 or any(not n or len(n) > 30 for n in names) \
                                or len({kd_norm(n) for n in names}) != len(names):
                            raise ValueError("names")
                        try:
                            start = date.fromisoformat(val("start", 10))
                        except ValueError:
                            raise ValueError("start")
                        if start.weekday() != 0 or abs((start - date.today()).days) > 400:
                            raise ValueError("start")
                        plans = kd_plans(f)
                        first_raw = data.get("first", [""])[0]
                        first = int(first_raw) if first_raw.isdigit() and int(first_raw) < len(names) else kd_default_first(plans, names, start)
                        new_plan = {"start": start, "names": names, "first": first}
                        kept, removed = kd_check_swaps(f, plans, new_plan)
                        if data.get("action", [""])[0] != "save":
                            return self.reply(self.floor_preview_page(t, lang, f, new_plan, kept, removed, is_admin))
                        chain = " → ".join(names[(first + i) % len(names)] for i in range(min(len(names), 6)))
                        chain += " → …" if len(names) > 6 else ""
                        summary = t["kd_log_plan"].format(when=kd_short(start, lang), chain=chain)
                        if removed:
                            summary += " " + t["kd_log_removed"].format(n=len(removed))
                        db.execute("DELETE FROM kd_log WHERE floor=?", (f,))   # a new plan starts a fresh change list
                        kd_log(f, summary)
                        db.execute("DELETE FROM kd_plans WHERE floor=? AND start >= ?", (f, start.isoformat()))
                        db.execute("DELETE FROM kd_offers WHERE floor=? AND day >= ?", (f, start.isoformat()))
                        db.execute("INSERT INTO kd_plans(floor, start, names, first, created_at) VALUES (?,?,?,?,?)",
                                   (f, start.isoformat(), json.dumps(names, ensure_ascii=False), first, int(time.time())))
                        for grp, _label in removed:
                            db.execute("DELETE FROM kd_swaps WHERE floor=? AND grp=?", (f, grp))
                        kd_assign_colors(f, names)
                        dest = f"/etagen/{f}?m={start:%Y-%m}#kalender"
                    elif path == "/floor-plan-delete":
                        db.execute("DELETE FROM kd_log WHERE floor=?", (f,))   # deleting the plan starts a fresh change list
                        kd_log(f, t["kd_log_delete"])
                        db.execute("DELETE FROM kd_plans WHERE floor=?", (f,))
                        db.execute("DELETE FROM kd_swaps WHERE floor=?", (f,))
                        db.execute("DELETE FROM kd_offers WHERE floor=?", (f,))
                    elif path == "/floor-undo":
                        kd_undo(f)
                        dest += "#kalender"
                    elif path == "/floor-swap":
                        today = date.today()
                        try:
                            days = sorted({date.fromisoformat(d) for d in data.get("days", [])})
                        except ValueError:
                            raise ValueError("days")
                        if not days or len(days) > 60 or days[0] < today or days[-1] > today + timedelta(days=400):
                            raise ValueError("days")
                        plans = kd_plans(f)
                        overrides = kd_overrides(f, days[0], days[-1])
                        owner = {d: kd_room_on(plans, overrides, d) for d in days}
                        if any(r is None for r in owner.values()):
                            raise ValueError("days")
                        action = data.get("action", [""])[0]
                        db.execute("DELETE FROM kd_offers WHERE floor=? AND day < ?", (f, today.isoformat()))
                        if action in ("offer", "unoffer"):
                            for d in days:
                                db.execute("DELETE FROM kd_offers WHERE floor=? AND day=?", (f, d.isoformat()))
                                if action == "offer":
                                    db.execute("INSERT INTO kd_offers(floor, day, room) VALUES (?,?,?)", (f, d.isoformat(), owner[d]))
                            return self.redirect(f"/etagen/{f}?m={days[0]:%Y-%m}#kalender")
                        groups = {}
                        for d in days:
                            groups.setdefault(kd_norm(owner[d]), []).append(d)
                        if action == "swap":
                            if len(groups) != 2:
                                raise ValueError("swap_two")
                            (ka, da), (kb, db_days) = groups.items()
                            name_a, name_b = owner[da[0]], owner[db_days[0]]
                            target = {d: name_b for d in da}
                            target.update({d: name_a for d in db_days})
                            summary = t["kd_log_swap"].format(
                                a=f"{name_a} ({', '.join(kd_short(d, lang) for d in da[:6])})",
                                b=f"{name_b} ({', '.join(kd_short(d, lang) for d in db_days[:6])})")
                        elif action == "cover":
                            room = data.get("room", [""])[0].strip()
                            valid_names = {kd_norm(n): n for p in plans for n in p["names"]}
                            if kd_norm(room) not in valid_names:
                                raise ValueError("days")
                            if kd_norm(room) in groups:
                                raise ValueError("cover_same")
                            room = valid_names[kd_norm(room)]
                            target = {d: room for d in days}
                            summary = t["kd_log_cover"].format(room=room, days=", ".join(kd_short(d, lang) for d in days[:8]))
                        else:
                            raise ValueError()
                        kd_log(f, summary)
                        for d in target:   # swapped / taken-over days are no longer on offer
                            db.execute("DELETE FROM kd_offers WHERE floor=? AND day=?", (f, d.isoformat()))
                        grp = (db.execute("SELECT COALESCE(MAX(grp), 0) FROM kd_swaps WHERE floor=?", (f,)).fetchone()[0] or 0) + 1
                        for d, new_room in target.items():
                            old = overrides.get(d.isoformat())
                            orig = old["orig"] if old else kd_week_room(plans, monday_of(d))
                            db.execute("DELETE FROM kd_swaps WHERE floor=? AND day=?", (f, d.isoformat()))
                            if kd_norm(new_room) != kd_norm(orig):
                                db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (?,?,?,?,?,?)",
                                           (f, grp, d.isoformat(), new_room, orig, summary[:200]))
                        dest = f"/etagen/{f}?m={days[0]:%Y-%m}#kalender"
                    elif path == "/floor-info":
                        if not can_manage_general:
                            raise ValueError()
                        info = data.get("info", [""])[0].strip()
                        if len(info) > 2000:
                            raise ValueError()
                        db.execute("UPDATE floors SET info=?, info_at=? WHERE id=?", (info, int(time.time()), f))
                    elif path == "/floor-pin":
                        if not can_manage_general:
                            raise ValueError()
                        pin = data.get("pin", [""])[0].strip()
                        if pin and not re.fullmatch(r"[0-9]{4}", pin):
                            raise ValueError("pin")
                        if fr["pin"] and not is_admin:
                            # Coordinators change an existing PIN only with the old one (admins can always reset it).
                            ip = self.client_ip()
                            old = data.get("old_pin", [""])[0].strip()
                            salt_o, _, digest_o = fr["pin"].partition(".")
                            if login_wait(ip) or not hmac.compare_digest(pin_digest(old, salt_o), digest_o):
                                login_failed(ip)
                                raise ValueError("pin_old")
                            login_succeeded(ip)
                        salt = secrets.token_hex(8)
                        db.execute("UPDATE floors SET pin=? WHERE id=?", (f"{salt}.{pin_digest(pin, salt)}" if pin else "", f))
                elif path in ("/doc-add", "/doc-replace", "/doc-rename", "/doc-move", "/doc-delete"):
                    if not is_admin:
                        return self.reply("", 403)
                    now = int(time.time())
                    if path == "/doc-add":
                        if db.execute("SELECT COUNT(*) FROM docs").fetchone()[0] >= DOCS_MAX:
                            raise ValueError("filename")
                        title_v = val("title", 80)
                        fname, pdf = pdf_from_form(data)
                        pos = (db.execute("SELECT COALESCE(MAX(position), 0) FROM docs").fetchone()[0] or 0) + 1
                        db.execute("INSERT INTO docs(title, filename, data, position, updated_at) VALUES (?,?,?,?,?)",
                                   (title_v, fname, pdf, pos, now))
                    else:
                        doc_id = int(val("id"))
                        if path == "/doc-replace":
                            fname, pdf = pdf_from_form(data)
                            db.execute("UPDATE docs SET filename=?, data=?, updated_at=? WHERE id=?", (fname, pdf, now, doc_id))
                        elif path == "/doc-rename":
                            db.execute("UPDATE docs SET title=? WHERE id=?", (val("title", 80), doc_id))
                        elif path == "/doc-delete":
                            db.execute("DELETE FROM docs WHERE id=?", (doc_id,))
                        else:
                            order = [r[0] for r in db.execute("SELECT id FROM docs ORDER BY position, id")]
                            if doc_id in order:
                                i = order.index(doc_id)
                                j = i - 1 if data.get("dir", [""])[0] == "up" else i + 1
                                if 0 <= j < len(order):
                                    order[i], order[j] = order[j], order[i]
                                for pos, d_id in enumerate(order, 1):
                                    db.execute("UPDATE docs SET position=? WHERE id=?", (pos, d_id))
                    dest = "/regeln?docs=1#docs"
                elif path in ("/signup-save", "/signup-delete"):
                    kind = val("kind", 4)
                    note_id = int(val("note_id"))
                    if kind == "mini":
                        note = db.execute("SELECT mini_id, signup FROM mini_notes WHERE id=?", (note_id,)).fetchone()
                        dest = f"/mini/{note['mini_id']}#note-mini-{note_id}" if note else "/"
                    elif kind == "ann":
                        note = db.execute("SELECT signup FROM announcements WHERE id=?", (note_id,)).fetchone()
                        dest = f"/regeln#note-ann-{note_id}"
                    else:
                        raise ValueError()
                    if not note or not note["signup"]:
                        raise ValueError()
                    entry_id = data.get("id", [""])[0]
                    if path == "/signup-delete":
                        db.execute("DELETE FROM signup_entries WHERE id=? AND kind=? AND note_id=?", (int(entry_id), kind, note_id))
                    else:
                        name = val("name", 40)
                        answer = data.get("answer", [""])[0].strip()[:120]
                        if entry_id:
                            db.execute("UPDATE signup_entries SET name=?, answer=? WHERE id=? AND kind=? AND note_id=?",
                                       (name, answer, int(entry_id), kind, note_id))
                        else:
                            if db.execute("SELECT COUNT(*) FROM signup_entries WHERE kind=? AND note_id=?", (kind, note_id)).fetchone()[0] >= 200:
                                raise ValueError()
                            voter = self.voter_id()
                            if not voter:
                                voter = new_voter = secrets.token_urlsafe(18)
                            db.execute("INSERT INTO signup_entries(kind, note_id, name, answer, owner, created_at) VALUES (?,?,?,?,?,?)",
                                       (kind, note_id, name, answer, voter, int(time.time())))
                elif path in ("/slot-take", "/slot-free", "/slot-done"):
                    slot_id = int(val("id"))
                    row = db.execute("SELECT s.*, ss.ann_id, ss.minutes FROM slots s JOIN slot_sets ss ON s.set_id = ss.id WHERE s.id=?",
                                     (slot_id,)).fetchone()
                    if not row:
                        raise ValueError()
                    dest = f"/regeln#note-ann-{row['ann_id']}"
                    voter = self.voter_id()
                    if path == "/slot-take":
                        room = " ".join(data.get("room", [""])[0].split())
                        if not room or len(room) > 12:
                            raise ValueError("slot_room_missing")
                        if slot_is_past(row["day"], row["start"], row["minutes"], datetime.now()):
                            raise ValueError("slot_taken")
                        if not voter:
                            voter = new_voter = secrets.token_urlsafe(18)
                        if row["room"] and row["owner"] != voter:
                            raise ValueError("slot_taken")
                        for other in db.execute("SELECT * FROM slots WHERE set_id=? AND room != '' AND id != ?", (row["set_id"], slot_id)):
                            if kd_norm(other["room"]) == kd_norm(room) and other["owner"] != voter:
                                raise ValueError("slot_room")
                        # one slot per phone and room: taking another one moves it
                        db.execute("UPDATE slots SET room='', owner='', done=0 WHERE set_id=? AND owner=? AND id != ?", (row["set_id"], voter, slot_id))
                        db.execute("UPDATE slots SET room=?, owner=?, done=0 WHERE id=?", (room, voter, slot_id))
                        extra_cookies.append(f"slotroom={quote(room, safe='')}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
                    elif path == "/slot-free":
                        if not (is_admin or (voter and row["owner"] == voter)
                                or kd_norm(data.get("room", [""])[0]) == kd_norm(row["room"])):
                            raise ValueError("slot_room_wrong")
                        db.execute("UPDATE slots SET room='', owner='', done=0 WHERE id=?", (slot_id,))
                        if is_admin and data.get("next", [""])[0] == "ablauf":
                            dest = f"/ablauf/{row['set_id']}"
                    else:
                        if not is_admin:
                            return self.reply("", 403)
                        db.execute("UPDATE slots SET done = 1 - done WHERE id=?", (slot_id,))
                        dest = f"/ablauf/{row['set_id']}#slot-{slot_id}"
                elif path == "/mini-date":
                    m_id = int(val("mini_id"))
                    if not db.execute("SELECT 1 FROM mini_activities WHERE id=? AND activity_id > 0 AND deleted_at = 0", (m_id,)).fetchone():
                        raise ValueError()
                    ev_date, ev_time = ("", "") if data.get("action", [""])[0] == "clear" else parse_event(data)
                    db.execute("UPDATE mini_activities SET event_date=?, event_time=?, keep=0 WHERE id=?", (ev_date, ev_time, m_id))
                    dest = f"/mini/{m_id}"
                elif path == "/mini-restore":
                    if not self.section_ok("activities", level):
                        return self.reply("", 403)
                    m_id = int(val("id"))
                    db.execute("UPDATE mini_activities SET deleted_at=0, keep=1 WHERE id=? AND activity_id > 0", (m_id,))
                    dest = f"/mini/{m_id}"
                elif path == "/anon-send":
                    photos = parse_note_photos(data)
                    text = data.get("body", [""])[0].strip()
                    if len(text) > 3000 or not (text or photos):
                        raise ValueError("body")
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    if not anon_rate_ok([voter, self.client_ip()]):
                        raise ValueError("msg_limit")
                    now = int(time.time())
                    cur = db.execute("INSERT INTO anon_msgs(body, status, created_at, status_at) VALUES (?, 'new', ?, ?)", (text, now, now))
                    save_note_photos("msg", cur.lastrowid, photos)
                    dest = "/nachricht?gesendet=1"
                elif path == "/anon-status":
                    if not is_admin:
                        return self.reply("", 403)
                    msg_id = int(val("id"))
                    action = val("action", 10)
                    if action in ("done", "delete"):
                        anon_delete(msg_id)
                    elif action in ("todo", "read"):
                        db.execute("UPDATE anon_msgs SET status=?, status_at=? WHERE id=?", (action, int(time.time()), msg_id))
                    else:
                        raise ValueError()
                    folder = data.get("f", ["new"])[0]
                    dest = f"/admin/nachrichten?f={folder if folder in ('new', 'todo', 'read') else 'new'}"
                elif path in ("/section-unlock", "/section-pin", "/section-lock"):
                    key = val("key", 20)
                    if key not in SECTIONS or not can_manage_general:
                        raise ValueError()
                    nxt = data.get("next", [""])[0]
                    dest = local_path(nxt, SECTION_PATHS[key])
                    pin = data.get("pin", [""])[0].strip()
                    if path == "/section-lock":
                        extra_cookies.append(f"sp_{key}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                    elif path == "/section-unlock":
                        ip = self.client_ip()
                        if not login_wait(ip) and pin_matches(section_pin(key), pin):
                            login_succeeded(ip)
                            extra_cookies.append(f"sp_{key}={section_pass(key)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
                        else:
                            login_failed(ip)
                            raise ValueError("pin_wrong")
                    else:  # change the section PIN: Coordinators need the old PIN, admins do not
                        if not re.fullmatch(r"[0-9]{4}", pin):
                            raise ValueError("pin")
                        if not is_admin:
                            ip = self.client_ip()
                            if login_wait(ip) or not pin_matches(section_pin(key), data.get("old_pin", [""])[0].strip()):
                                login_failed(ip)
                                raise ValueError("pin_old")
                            login_succeeded(ip)
                        salt = secrets.token_hex(8)
                        db.execute("UPDATE section_pins SET pin=? WHERE key=?", (f"{salt}.{pin_digest(pin, salt)}", key))
                        if not is_admin:   # the coordinator who changed it stays unlocked on this phone
                            extra_cookies.append(f"sp_{key}={section_pass(key)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
                elif path == "/save-setting":
                    key = val("key", 60)
                    if key not in DEFAULT_SETTINGS:
                        raise ValueError()
                    if key in ADMIN_ONLY_SETTINGS and not is_admin:
                        return self.reply("", 403)
                    if key in GENERAL_SETTINGS and not can_manage_general:
                        return self.reply("", 403)
                    if key in SECTION_SETTINGS and not self.section_ok(SECTION_SETTINGS[key], level):
                        return self.reply("", 403)
                    if key == "shelf_max_days":
                        days_val = int(val("en", 10))
                        if not 1 <= days_val <= 3650:
                            raise ValueError()
                        en_text = de_text = str(days_val)
                    elif key == "laundry_grace_mins":
                        mins_val = int(val("en", 10))
                        if not 1 <= mins_val <= 120:
                            raise ValueError()
                        en_text = de_text = str(mins_val)
                    else:
                        en_text = data.get("en", [""])[0].strip()
                        de_text = data.get("de", [""])[0].strip()
                        if len(en_text) > 2000 or len(de_text) > 2000:
                            raise ValueError()
                    db.execute("INSERT OR REPLACE INTO settings(key, en, de) VALUES (?,?,?)", (key, en_text, de_text))
                    next_dest = data.get("next", ["/"])[0]
                    dest = local_path(next_dest)

                # --- General Management Sectors (Admin + Dienstleiter) ---
                elif path in ("/add-tag", "/remove-tag", "/add-machine", "/edit-machine", "/remove-machine", "/remove-duty", "/duty"):
                    if not self.section_ok(path_section[path], level):
                        return self.reply("", 403)
                    if path == "/add-tag":
                        en_label = val("en", 50)
                        de_label = val("de", 50)
                        base_slug = re.sub(r"[^a-z0-9]+", "-", en_label.lower()).strip("-") or "tag"
                        slug = base_slug
                        idx = 2
                        while db.execute("SELECT 1 FROM tags WHERE key=?", (slug,)).fetchone():
                            slug = f"{base_slug}-{idx}"
                            idx += 1
                        db.execute("INSERT INTO tags(key, en, de) VALUES (?,?,?)", (slug, en_label, de_label))
                        dest = "/objekte"
                    elif path == "/remove-tag":
                        db.execute("DELETE FROM tags WHERE key=?", (val("key", 60),))
                        dest = "/objekte"
                    elif path == "/add-machine":
                        m_name = val("name", 60)
                        m_kind = val("kind", 20)
                        if m_kind not in ("washer", "dryer"):
                            raise ValueError()
                        db.execute("INSERT INTO machines(name, kind) VALUES (?,?)", (m_name, m_kind))
                        dest = "/wasch"
                    elif path == "/edit-machine":
                        m_id = int(val("id"))
                        m_name = val("name", 60)
                        m_kind = val("kind", 20)
                        if m_kind not in ("washer", "dryer"):
                            raise ValueError()
                        db.execute("UPDATE machines SET name=?, kind=? WHERE id=?", (m_name, m_kind, m_id))
                        dest = "/wasch"
                    elif path == "/remove-machine":
                        db.execute("DELETE FROM machines WHERE id=?", (int(val("id")),))
                        dest = "/wasch"
                    elif path == "/remove-duty":
                        db.execute("DELETE FROM duties WHERE id=?", (val("id"),))
                        dest = "/dienste"
                    elif path == "/duty":
                        db.execute("INSERT INTO duties(duty,contact) VALUES (?,?)", (val("duty"), val("contact")))
                        dest = "/dienste"

                # --- Guest Room Administration (Full Admin Only) ---
                elif path in ("/booking-payment", "/approve-booking", "/reject-booking", "/add-room", "/edit-room", "/remove-room"):
                    if not can_manage_guestroom:
                        return self.reply("", 403)
                    if path == "/booking-payment":
                        booking_id = int(val("id"))
                        payment = val("paid")
                        if payment not in ("0", "1"):
                            raise ValueError()
                        updated = db.execute(
                            "UPDATE bookings SET paid=? WHERE id=? AND status='approved'",
                            (int(payment), booking_id),
                        )
                        if not updated.rowcount:
                            return self.reply(t["no_approved"], 404)
                        sort = "latest" if data.get("sort") == ["latest"] else "soonest"
                        dest = f"/gast?sort={sort}#booking-{booking_id}"
                    elif path == "/approve-booking":
                        db.execute("UPDATE bookings SET status='approved', approved_at=? WHERE id=?", (int(time.time()), val("id")))
                        dest = "/gast"
                    elif path == "/reject-booking":
                        db.execute("DELETE FROM bookings WHERE id=?", (val("id"),))
                        sort_param = data.get("sort", [""])[0]
                        dest = f"/gast?sort={sort_param}" if sort_param in ("soonest", "latest") else "/gast"
                    elif path == "/add-room":
                        floor = val("floor", 100)
                        max_guests = int(val("max_guests"))
                        price = float(val("price"))
                        if not 1 <= max_guests <= 20 or price < 0:
                            raise ValueError()
                        photo = base64.b64decode(val("image", 2000000), validate=True)
                        if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                            raise ValueError()
                        db.execute(
                            "INSERT INTO rooms(floor, max_guests, price, image) VALUES (?,?,?,?)",
                            (floor, max_guests, price, photo),
                        )
                        dest = "/gast"
                    elif path == "/edit-room":
                        room_id = int(val("id"))
                        floor = val("floor", 100)
                        max_guests = int(val("max_guests"))
                        price = float(val("price"))
                        if not 1 <= max_guests <= 20 or price < 0:
                            raise ValueError()
                        raw_img = data.get("image", [""])[0].strip()
                        if raw_img:
                            photo = base64.b64decode(raw_img, validate=True)
                            if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                                raise ValueError()
                            db.execute(
                                "UPDATE rooms SET floor=?, max_guests=?, price=?, image=? WHERE id=?",
                                (floor, max_guests, price, photo, room_id),
                            )
                        else:
                            db.execute(
                                "UPDATE rooms SET floor=?, max_guests=?, price=? WHERE id=?",
                                (floor, max_guests, price, room_id),
                            )
                        dest = "/gast"
                    elif path == "/remove-room":
                        room_id = int(val("id"))
                        db.execute("DELETE FROM bookings WHERE room_id=?", (room_id,))
                        db.execute("DELETE FROM rooms WHERE id=?", (room_id,))
                        dest = "/gast"

                # --- Rules & News Administration (Full Admin Only) ---
                elif path == "/announcement-vote":
                    key = int(val("id"))
                    if not db.execute("SELECT 1 FROM announcements WHERE id=?", (key,)).fetchone():
                        raise ValueError()
                    voter = self.voter_id()
                    if not voter:
                        voter = new_voter = secrets.token_urlsafe(18)
                    delta = toggle_upvote("up-ann", key, voter)
                    db.execute("UPDATE announcements SET votes=MAX(0,votes+?) WHERE id=?", (delta, key))
                    dest = f"/regeln#note-ann-{key}"
                elif path in ("/announcement-edit", "/add-announcement", "/toggle-pin-announcement", "/remove-announcement", "/upload-rules-pdf", "/remove-rules-pdf"):
                    if not can_manage_rules_news:
                        return self.reply("", 403)
                    if path == "/announcement-edit":
                        db.execute("UPDATE announcements SET title=?,body=? WHERE id=?",
                                   (val("title", 120), val("body", 2000), int(val("id"))))
                        dest = "/regeln"
                    elif path == "/add-announcement":
                        a_title = val("title", 120)
                        a_photos = parse_note_photos(data)
                        a_body = data.get("body", [""])[0].strip()
                        if len(a_body) > 2000 or not (a_body or a_photos):
                            raise ValueError("body")
                        a_pin = 1 if data.get("pinned", ["0"])[0] == "1" else 0
                        cur = db.execute(
                            "INSERT INTO announcements(title, body, pinned, created_at, poll, signup) VALUES (?,?,?,?,?,?)",
                            (a_title, a_body, a_pin, int(time.time()), parse_poll(data.get("poll", [""])[0]),
                             data.get("signup", [""])[0].strip()[:40]),
                        )
                        save_note_photos("ann", cur.lastrowid, a_photos)
                        slots_create(cur.lastrowid, data)
                        dest = "/regeln"
                    elif path == "/toggle-pin-announcement":
                        a_id = int(val("id"))
                        db.execute("UPDATE announcements SET pinned = CASE WHEN pinned=1 THEN 0 ELSE 1 END WHERE id=?", (a_id,))
                        dest = "/regeln"
                    elif path == "/remove-announcement":
                        db.execute("DELETE FROM announcements WHERE id=?", (int(val("id")),))
                        db.execute("DELETE FROM poll_votes WHERE kind IN ('ann','up-ann') AND note_id=?", (int(val("id")),))
                        db.execute("DELETE FROM note_photos WHERE kind='ann' AND note_id=?", (int(val("id")),))
                        slots_delete_for(int(val("id")))
                        db.execute("DELETE FROM signup_entries WHERE kind='ann' AND note_id=?", (int(val("id")),))
                        dest = "/regeln"
                    elif path == "/upload-rules-pdf":
                        fname = val("filename", 140)
                        pdf_bytes = base64.b64decode(val("pdf_b64", 11500000), validate=True)
                        if not pdf_bytes.startswith(b"%PDF-"):
                            raise ValueError()
                        db.execute(
                            "INSERT OR REPLACE INTO documents(key, filename, data, updated_at) VALUES ('house_rules', ?, ?, ?)",
                            (fname, pdf_bytes, int(time.time())),
                        )
                        dest = "/regeln"
                    elif path == "/remove-rules-pdf":
                        db.execute("DELETE FROM documents WHERE key='house_rules'")
                        dest = "/regeln"

                # --- Passwords & Access Administration (Full Admin Only) ---
                elif path in ("/rotate", "/rotate-dienstleiter", "/password", "/add", "/revoke"):
                    if not can_manage_passwords:
                        return self.reply("", 403)
                    if path == "/rotate":
                        target = "residents"
                    elif path == "/rotate-dienstleiter":
                        target = "dienstleiter"
                    else:
                        target = role
                    if path in ("/add", "/revoke"):
                        if role != "leitung":
                            return self.reply("", 403)
                        target = val("name", 50)
                        if target in ("residents", "dienstleiter", "leitung"):
                            raise ValueError()
                    if path == "/revoke":
                        db.execute("DELETE FROM accounts WHERE name=?", (target,))
                    else:
                        if path == "/password" and not valid(role, val("old")):
                            raise ValueError()
                        if path == "/add" and db.execute("SELECT 1 FROM accounts WHERE name=?", (target,)).fetchone():
                            raise ValueError()
                        password = val("password")
                        if len(password) < 10:
                            raise ValueError()
                        setpass(target, password)
                    sessions.revoke_account(target)
                    dest = "/admin"
                else:
                    return self.reply("", 404)
            if path in USAGE_ACTIONS:
                count_usage(USAGE_ACTIONS[path])
            self.redirect(dest, voter_cookie=new_voter, extra_cookies=extra_cookies)
        except (ValueError, OverflowError) as err:
            reason = str(err.args[0]) if err.args else ""
            if reason == "conflict":
                message = t["check_input_conflict"]
            elif reason in FIELD_LABELS:
                message = t["check_input_field"].format(fields=FIELD_LABELS[reason][1 if lang == "de" else 0]) + " " + t["check_input_body"]
            else:
                message = t["check_input_body"]
            self.reply(
                page(
                    t["check_input"],
                    f'<p>{esc(message)}</p><p class="error-actions">'
                    f'<button type="button" class="js-back">{t["back_to_form"]}</button> '
                    f'<a href="/">{t["back_overview"]}</a></p>',
                    lang=lang,
                    current_path=path,
                ),
                400,
            )


def lan_address():
    """The address of this PC on the local network (what a phone on the same Wi-Fi has to type)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # no packet is sent
        return probe.getsockname()[0]
    except OSError:
        pass
    finally:
        probe.close()
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return ""


def make_backup(keep=10, min_age_hours=6):
    """Copy the database into backups/ at start-up (at most every few hours, newest 10 kept)."""
    BACKUPS.mkdir(exist_ok=True)
    existing = sorted(BACKUPS.glob("demo-*.sqlite3"))
    if existing and time.time() - existing[-1].stat().st_mtime < min_age_hours * 3600:
        return
    target = BACKUPS / datetime.now().strftime("demo-%Y%m%d-%H%M%S.sqlite3")
    copy = sqlite3.connect(target)
    try:
        db.backup(copy)
    finally:
        copy.close()
    for old in sorted(BACKUPS.glob("demo-*.sqlite3"))[:-keep]:
        old.unlink()


def main():
    global PORT, BIND, LAN_MODE, ORIGIN, SECURE_COOKIES, TRUST_PROXY
    parser = argparse.ArgumentParser(description="Dormitory portal (local server)")
    parser.add_argument("--lan", action="store_true",
                        help="also accept visitors from your local network (e.g. your phone on the same Wi-Fi)")
    parser.add_argument("--port", type=int, default=PORT, help="port to listen on (default %(default)s)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                        help="extra host name the site is reached under, e.g. portal.example.org (repeatable)")
    parser.add_argument("--secure-cookies", action="store_true", help="mark cookies Secure (when served over https)")
    parser.add_argument("--trust-proxy", action="store_true", help="read visitor addresses from X-Forwarded-For")
    args = parser.parse_args()
    PORT = args.port
    LAN_MODE = args.lan
    BIND = "0.0.0.0" if args.lan else "127.0.0.1"
    SECURE_COOKIES = SECURE_COOKIES or args.secure_cookies
    TRUST_PROXY = TRUST_PROXY or args.trust_proxy
    EXTRA_HOSTS.update(h.lower() for h in args.allow_host)
    ORIGIN = "http://127.0.0.1:%d" % PORT
    try:
        make_backup()
    except Exception as exc:  # a failed backup must never stop the portal from starting
        print("Backup skipped:", exc, flush=True)
    server = ThreadingHTTPServer((BIND, PORT), Portal)
    server.daemon_threads = True
    print("Portal running:  ", ORIGIN, flush=True)
    if args.lan:
        ip = lan_address()
        if ip:
            print("On your phone:   http://%s:%d   (same Wi-Fi as this PC)" % (ip, PORT), flush=True)
        print("Allow Python through the firewall if Windows asks. Stop with Ctrl+C.", flush=True)
    if not args.no_browser:
        webbrowser.open(ORIGIN)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)


if __name__ == "__main__":
    main()

