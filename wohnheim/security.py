"""Logins, sessions, password hashing, the login limit, host/origin checks and section/floor PINs."""
import hashlib
import hmac
import ipaddress
import secrets
import time
from urllib.parse import urlparse

from . import config
from .database import db


def _split_host(value):
    value = (value or "").strip().lower()
    if value.startswith("["):
        name, _, rest = value[1:].partition("]")
        return name, rest[1:] if rest.startswith(":") else ""
    name, _, port = value.partition(":")
    return name, port


def host_allowed(value):
    """Accept only host names we expect. This blocks DNS-rebinding style attacks on the local server."""
    if not config.CHECK_HOST_NAMES:
        return bool(value)
    name, port = _split_host(value)
    if not name or port not in ("", str(config.PORT)):
        return False
    if name in ("localhost", "127.0.0.1", "::1") or name in config.EXTRA_HOSTS or value.strip().lower() in config.EXTRA_HOSTS:
        return True
    if not config.LAN_MODE:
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


# House duties have no PIN: it is a contact list that coordinators keep up to date themselves.
SECTIONS = ("laundry", "shelf", "activities")


SECTION_PATHS = {"laundry": "/wasch", "shelf": "/objekte", "activities": "/aktivitaeten"}


SECTION_SETTINGS = {
    "shelf_intro": "shelf", "post_item_hint": "shelf", "shelf_max_days": "shelf",
    "laundry_rules": "laundry", "laundry_grace_mins": "laundry",
    "activities_intro": "activities", "activity_gallery_hint": "activities",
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


def pin_digest(pin, salt):
    return hashlib.sha256((salt + ":" + pin).encode()).hexdigest()


def floor_pass(floor):
    """Value of the 'this phone may open the floor' cookie; changes whenever the PIN changes."""
    return hashlib.sha256(("floor-ok:" + (floor["pin"] or "")).encode()).hexdigest()[:24]
