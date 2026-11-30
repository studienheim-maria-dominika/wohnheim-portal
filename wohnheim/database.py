"""The database (demo.sqlite3): tables, automatic upgrades, settings, usage numbers and backups."""
import sqlite3
import time
import traceback
from datetime import date, datetime

from .config import BACKUPS, DISK_LIMIT_MB, ROOT
from .texts import DEFAULT_SETTINGS, DEFAULT_TAGS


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
                      ("deleted_at", "INTEGER NOT NULL DEFAULT 0"), ("keep", "INTEGER NOT NULL DEFAULT 0"),
                      ("image_v", "INTEGER NOT NULL DEFAULT 0")):   # image_v: changes with each new photo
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


def get_tags_map():
    rows = db.execute("SELECT key, en, de FROM tags ORDER BY rowid ASC").fetchall()
    return {r["key"]: (r["en"], r["de"]) for r in rows}


BACKUP_KEEP = 3          # each backup is a full copy (photos included): few copies keep the disk free
BACKUP_EVERY_HOURS = 24  # one copy a day, so the 3 copies still reach about 3 days back


def make_backup(keep=BACKUP_KEEP, min_age_hours=BACKUP_EVERY_HOURS):
    """Copy the database into backups/ (at most once a day, newest 3 kept)."""
    BACKUPS.mkdir(exist_ok=True)
    existing = sorted(BACKUPS.glob("demo-*.sqlite3"))
    if not existing or time.time() - existing[-1].stat().st_mtime >= min_age_hours * 3600:
        target = BACKUPS / datetime.now().strftime("demo-%Y%m%d-%H%M%S.sqlite3")
        copy = sqlite3.connect(target)
        try:
            db.backup(copy)
        finally:
            copy.close()
    # Also removes the extra copies older versions kept (they kept 10), without waiting for the next backup.
    for old in sorted(BACKUPS.glob("demo-*.sqlite3"))[:-keep]:
        old.unlink()


def compact(min_free_bytes=1_000_000):
    """Give the space of deleted photos and entries back to the disk.
    SQLite never makes its file smaller by itself: deleted data leaves empty space inside the file.
    VACUUM rewrites the file without it. Only done when at least about 1 MB is free, so it is not repeated for nothing."""
    if db.in_transaction:
        return False
    free = db.execute("PRAGMA freelist_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    if free < min_free_bytes:
        return False
    db.execute("VACUUM")
    return True


_last_upkeep = 0.0
_last_compact = 0.0


def upkeep():
    """Housekeeping, at most once an hour (call it with DB_LOCK held): once a day shrink the file,
    then make the daily backup if it is due. Shrinking first keeps the backups small too.
    A failure here (e.g. a full disk) is only printed: it must never stop the portal from answering."""
    global _last_upkeep, _last_compact
    now = time.time()
    if now - _last_upkeep < 3600:
        return
    _last_upkeep = now
    try:
        if now - _last_compact >= 86400:
            _last_compact = now
            compact()
        make_backup()
    except Exception:
        traceback.print_exc()


def _file_size(path):
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _folder_size(folder, skip=()):
    total = 0
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink() and not any(path == s or s in path.parents for s in skip):
            total += _file_size(path)
    return total


# Tables and columns that hold photos and PDFs (for the "of which photos" line on the admin page).
_BLOB_COLUMNS = (
    ("items", "image"), ("items", "thumb"), ("rooms", "image"), ("activities", "image"),
    ("activity_photos", "image"), ("mini_activities", "image"), ("mini_log_photos", "image"),
    ("note_photos", "image"), ("note_photos", "thumb"), ("docs", "data"), ("documents", "data"),
)


def storage_numbers():
    """Disk use in bytes: the database (and how much of it is photos/PDFs), the backups, everything else
    in the portal folder (program files, .git), and the total compared with the web host's limit."""
    db_file = ROOT / "demo.sqlite3"
    database = sum(_file_size(ROOT / (db_file.name + extra)) for extra in ("", "-journal", "-wal"))
    photos = 0
    for table, column in _BLOB_COLUMNS:
        try:
            photos += db.execute(f"SELECT COALESCE(SUM(LENGTH({column})), 0) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            pass
    backup_files = sorted(BACKUPS.glob("demo-*.sqlite3")) if BACKUPS.exists() else []
    backups = sum(_file_size(p) for p in backup_files)
    other = _folder_size(ROOT, skip=(BACKUPS,) + tuple(ROOT / (db_file.name + e) for e in ("", "-journal", "-wal")))
    total = database + backups + other
    return {"database": database, "photos": min(photos, database), "backups": backups, "backup_count": len(backup_files),
            "other": other, "total": total, "limit": DISK_LIMIT_MB * 1024 * 1024}
