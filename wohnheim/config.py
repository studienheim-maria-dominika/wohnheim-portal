"""Settings: folders, server options and fixed values. Change server options with command-line options
(python3 portal.py --help) or PORTAL_* environment variables, not by editing this file."""
import os
import threading
import time
from pathlib import Path


# The house is in Germany: show and read clock times in German time (summer/winter time included),
# even when the web host's computer runs on UTC. Change with the PORTAL_TZ environment variable.
os.environ["TZ"] = os.environ.get("PORTAL_TZ", "Europe/Berlin")


if hasattr(time, "tzset"):   # Linux/macOS (the web host). On Windows the PC's own clock setting is used.
    time.tzset()


ROOT = Path(__file__).resolve().parent.parent   # the project folder (where portal.py and demo.sqlite3 are)


DEMO_MODE = (ROOT / "DEMO.md").exists()   # demo copies carry DEMO.md: they show a yellow DEMO label


STATIC = ROOT / "static"


BACKUPS = ROOT / "backups"


# Disk space of the web host (PythonAnywhere free plan: 512 MB), shown on the admin page.
# Change with the PORTAL_DISK_LIMIT_MB environment variable after moving to a bigger plan.
DISK_LIMIT_MB = int(os.environ.get("PORTAL_DISK_LIMIT_MB", "512"))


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


# wsgi.py switches this off: on the web host only requests for this site's own address arrive,
# so the host-name check of the stand-alone server is not needed there. The Origin check that protects forms stays.
CHECK_HOST_NAMES = True
