"""Things done once when the portal starts: create missing accounts and floors, tidy old data."""
import secrets
import time

from .config import TAKEN_GRACE_SECS
from .database import db
from .sections.floors import ensure_floors
from .security import ensure_section_pins, sessions, setpass


def prepare():
    """Run once at start: missing accounts (new passwords are printed), floors, PINs, tidy old data."""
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
    sessions.purge()
    with db:
        db.execute("DELETE FROM items WHERE taken_at > 0 AND taken_at < ?", (int(time.time()) - TAKEN_GRACE_SECS,))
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
