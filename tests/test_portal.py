"""Automatic checks for the portal. Run from the project folder:

    py -m unittest            (Windows)
    python3 -m unittest       (macOS / Linux)

Each run starts a fresh copy of the portal in a temporary folder (its own empty database and new passwords),
uses it the way a phone would (log in, open pages, send forms), and deletes the copy afterwards.
Your demo.sqlite3 is never touched. "OK" at the end means everything checked still works.
Only Python is needed, no extra packages.
"""
import base64
import http.cookiejar
import itertools
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
# A tiny valid JPEG (1x1 pixel), used wherever a form needs a photo.
JPEG = base64.b64encode(bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c"
    "20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f00000105010101010101000000"
    "00000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1"
    "082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a7374"
    "75767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1"
    "e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9")).decode()
PDF = base64.b64encode(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n").decode()

_server = None
_tmp = None
BASE = ""
PASSWORDS = {}
_ip_counter = itertools.count(1)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def setUpModule():
    global _server, _tmp, BASE
    _tmp = tempfile.mkdtemp(prefix="portal-test-")
    app = Path(_tmp) / "app"
    shutil.copytree(PROJECT, app, ignore=shutil.ignore_patterns(
        ".git", "*.sqlite3", "*.sqlite3-journal", "backups", "tests", "__pycache__", ".venv", "DEMO.md"))
    port = _free_port()
    env = dict(os.environ, PORTAL_TRUST_PROXY="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    _server = subprocess.Popen([sys.executable, "portal.py", "--no-browser", "--port", str(port)], cwd=app, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    deadline = time.time() + 30
    while time.time() < deadline:
        line = _server.stdout.readline()
        if not line:
            break
        m = re.match(r"(residents|dienstleiter|leitung) password: (\S+)", line)
        if m:
            PASSWORDS[m.group(1)] = m.group(2)
        if line.startswith("Portal running"):
            break
    if len(PASSWORDS) != 3:
        tearDownModule()
        raise RuntimeError("The portal did not start. Try `py portal.py` to see the error.")
    BASE = "http://127.0.0.1:%d" % port


def tearDownModule():
    if _server:
        _server.terminate()
        try:
            _server.wait(10)
        except subprocess.TimeoutExpired:
            _server.kill()
        if _server.stdout:
            _server.stdout.close()
    if _tmp:
        shutil.rmtree(_tmp, ignore_errors=True)


def db():
    con = sqlite3.connect(Path(_tmp) / "app" / "demo.sqlite3", timeout=15)
    con.row_factory = sqlite3.Row
    return con


def q(sql, *args):
    con = db()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def q1(sql, *args):
    rows = q(sql, *args)
    return rows[0][0] if rows else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Phone:
    """One browser/phone: keeps its own cookies and pretends to have its own internet address."""

    def __init__(self, role=None, lang="de"):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), _NoRedirect)
        self.ip = "10.0.%d.%d" % divmod(next(_ip_counter), 250)
        self.lang = lang
        if role:
            self.login(role)

    def _open(self, req):
        req.add_header("X-Forwarded-For", self.ip)
        req.add_header("Accept-Language", self.lang)
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def get(self, path):
        status, headers, body = self._open(urllib.request.Request(BASE + path))
        return status, headers, body.decode("utf-8", "replace") if "text" in headers.get("Content-Type", "") else body

    def post(self, path, origin=True, **fields):
        data = urllib.parse.urlencode([(k, v) for k, vs in fields.items()
                                       for v in (vs if isinstance(vs, (list, tuple)) else [vs])]).encode()
        req = urllib.request.Request(BASE + path, data=data, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        if origin:
            req.add_header("Origin", BASE)
        status, headers, _ = self._open(req)
        return status, headers.get("Location", "")

    def login(self, role, password=None):
        status, _ = self.post("/login", account=role, password=password or PASSWORDS[role])
        assert status == 303, f"login as {role} failed ({status})"

    def unlock(self, section, pin="1111"):
        return self.post("/section-unlock", key=section, pin=pin, next="/")[0]


# --------------------------------------------------------------------------------------------------
class T01_LoginAndAccess(unittest.TestCase):
    def test_login_pages_open_without_account(self):
        for path in ("/", "/dienstleiter", "/admin", "/app"):
            self.assertEqual(Phone().get(path)[0], 200, path)

    def test_everything_else_needs_login(self):
        for path in ("/wasch", "/objekte", "/gast", "/dienste", "/regeln", "/aktivitaeten", "/etagen", "/etagen/2",
                     "/nachricht", "/admin/nachrichten", "/dokument/1", "/note-foto/1", "/act-foto/1"):
            self.assertEqual(Phone().get(path)[0], 403, path)

    def test_static_files(self):
        p = Phone()
        for path in ("/static/style.css", "/static/app.js", "/static/photo.js", "/manifest.webmanifest", "/sw.js",
                     "/robots.txt", "/favicon.ico", "/apple-touch-icon.png"):
            self.assertEqual(p.get(path)[0], 200, path)
        self.assertEqual(p.get("/static/../portal.py")[0], 404)

    def test_each_role_can_log_in_and_out(self):
        for role in PASSWORDS:
            p = Phone(role)
            self.assertEqual(p.get("/wasch")[0], 200, role)
            self.assertEqual(p.post("/logout")[0], 303)
            self.assertEqual(p.get("/wasch")[0], 403, role)

    def test_wrong_password_is_refused(self):
        self.assertEqual(Phone().post("/login", account="leitung", password="wrong")[0], 403)

    def test_too_many_wrong_passwords_pause_logins(self):
        p = Phone()
        codes = [p.post("/login", account="leitung", password="wrong%d" % i)[0] for i in range(8)]
        self.assertEqual(codes[:6], [403] * 6)
        self.assertEqual(codes[6:], [429, 429])
        # Pretending to be someone else in the first address entry does not help (the proxy's own entry counts).
        p2 = Phone()
        p2.ip = "1.2.3.4, " + p.ip
        self.assertEqual(p2.post("/login", account="leitung", password="wrong")[0], 429)

    def test_forms_from_other_websites_are_refused(self):
        p = Phone("residents")
        self.assertEqual(p.post("/logout", origin=False)[0], 403)
        req = urllib.request.Request(BASE + "/logout", data=b"", method="POST")
        req.add_header("Origin", "https://evil.example")
        self.assertEqual(p._open(req)[0], 403)

    def test_unknown_host_names_are_refused(self):
        req = urllib.request.Request(BASE + "/")
        req.add_header("Host", "evil.example")
        self.assertEqual(Phone()._open(req)[0], 403)

    def test_language_switch_stays_on_this_site(self):
        p = Phone()
        self.assertTrue(p.get("/lang?set=en&next=/wasch")[1]["Location"].endswith("/wasch"))
        for bad in ("//evil.example", "/%5Cevil.example", "https://evil.example"):
            self.assertEqual(p.get("/lang?set=en&next=" + bad)[1]["Location"], "/", bad)

    def test_security_headers(self):
        _, headers, _ = Phone().get("/")
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")


# --------------------------------------------------------------------------------------------------
class T02_AllPagesOpen(unittest.TestCase):
    """Every page each role can reach opens without an error, in German and English."""

    PAGES = ["/", "/regeln", "/gast", "/dienste", "/aktivitaeten", "/aktivitaeten?view=soon", "/aktivitaeten?view=new",
             "/wasch", "/objekte", "/etagen", "/etagen/2", "/etagen/3/plan", "/etagen/4?m=2027-01", "/nachricht", "/app"]

    def check(self, role, extra=()):
        for lang in ("de", "en"):
            p = Phone(role, lang=lang)
            for path in self.PAGES + list(extra):
                status, headers, body = p.get(path)
                self.assertEqual(status, 200, f"{role} {lang} {path}")
                self.assertIn("text/html", headers["Content-Type"])
                self.assertIn("</html>", body, f"{role} {lang} {path}")

    def test_residents(self):
        self.check("residents")
        self.assertIn(Phone("residents").get("/admin/nachrichten")[0], (403, 404))

    def test_dienstleiter(self):
        self.check("dienstleiter")

    def test_leitung(self):
        self.check("leitung", ["/admin", "/nachricht?f=todo", "/nachricht?f=read", "/gast?sort=latest"])

    def test_links_on_pages_work(self):
        """Follow every link on the main pages (as admin, who sees the most) and expect no broken ones."""
        p = Phone("leitung")
        seen, todo = set(), ["/"]
        while todo and len(seen) < 80:
            path = todo.pop(0)
            if path in seen:
                continue
            seen.add(path)
            status, headers, body = p.get(path)
            self.assertIn(status, (200, 304), path)
            if "text/html" in headers.get("Content-Type", ""):
                for link in re.findall(r'href="(/[^"#]*)', body):
                    link = link.replace("&amp;", "&")
                    if not re.search(r"logout|/lang\?|\.pdf|/dokument/|xlsx|/static/", link):
                        todo.append(link)
        self.assertGreater(len(seen), 15)


# --------------------------------------------------------------------------------------------------
class T03_Permissions(unittest.TestCase):
    """Residents cannot use coordinator or admin tools, coordinators cannot use admin tools."""

    ADMIN_ONLY = ["/add-announcement", "/remove-announcement", "/add-room", "/edit-room", "/remove-room",
                  "/approve-booking", "/reject-booking", "/booking-payment", "/doc-add", "/doc-delete", "/doc-rename",
                  "/upload-rules-pdf", "/remove-rules-pdf", "/toggle-pin-announcement", "/announcement-edit",
                  "/anon-status", "/rotate", "/rotate-dienstleiter", "/password", "/add", "/revoke"]
    SECTION_TOOLS = ["/add-machine", "/edit-machine", "/remove-machine", "/add-tag", "/remove-tag",
                     "/remove-activity", "/activity-restore", "/mini-restore", "/remove-activity-photo"]

    FIELDS = dict(id="1", key="house_rules_text", en="x", de="x", name="tester", password="x" * 12, old="x",
                  title="x", body="x", floor="2", max_guests="2", price="10", image=JPEG, kind="washer", paid="1",
                  en_label="x", de_label="x")

    def test_residents_blocked_from_admin_and_section_tools(self):
        p = Phone("residents")
        for path in self.ADMIN_ONLY + self.SECTION_TOOLS:
            self.assertEqual(p.post(path, **self.FIELDS)[0], 403, path)

    def test_dienstleiter_blocked_from_admin_tools(self):
        p = Phone("dienstleiter")
        p.unlock("laundry")
        p.unlock("shelf")
        p.unlock("activities")
        for path in self.ADMIN_ONLY:
            self.assertEqual(p.post(path, **self.FIELDS)[0], 403, path)

    def test_section_tools_need_the_section_pin(self):
        p = Phone("dienstleiter")
        self.assertEqual(p.post("/add-machine", name="Test", kind="washer")[0], 403)
        self.assertEqual(p.unlock("laundry", "0000"), 400)
        self.assertEqual(p.unlock("laundry"), 303)
        self.assertEqual(p.post("/add-machine", name="PinTest", kind="washer")[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM machines WHERE name='PinTest'"), 1)
        # Locking again removes access on this phone.
        p.post("/section-lock", key="laundry", next="/wasch")
        self.assertEqual(p.post("/add-machine", name="PinTest2", kind="washer")[0], 403)

    def test_admin_settings_only_for_admin(self):
        self.assertEqual(Phone("residents").post("/save-setting", key="guest_rules", en="x", de="x")[0], 403)
        self.assertEqual(Phone("dienstleiter").post("/save-setting", key="guest_rules", en="x", de="x")[0], 403)
        self.assertEqual(Phone("leitung").post("/save-setting", key="guest_rules", en="Rules EN", de="Regeln DE",
                                               next="/gast")[0], 303)
        self.assertIn("Regeln DE", Phone("residents").get("/gast")[2])


# --------------------------------------------------------------------------------------------------
class T04_Laundry(unittest.TestCase):
    def test_start_and_end_a_machine(self):
        m_id = q1("SELECT id FROM machines WHERE kind='washer' AND status='free' ORDER BY id")
        p = Phone("residents")
        self.assertEqual(p.post("/machine-start", id=m_id, dur="90")[0], 303)
        self.assertEqual(q1("SELECT status FROM machines WHERE id=?", m_id), "occupied")
        self.assertEqual(p.post("/machine-start", id=m_id, dur="60")[0], 400)   # already running
        self.assertEqual(Phone("residents").post("/machine-reserve", id=m_id)[0], 303)
        self.assertEqual(p.post("/machine-end", id=m_id)[0], 303)
        self.assertNotEqual(q1("SELECT status FROM machines WHERE id=?", m_id), "occupied")

    def test_custom_start_time(self):
        m_id = q1("SELECT id FROM machines WHERE status='free' ORDER BY id DESC")
        p = Phone("residents")
        self.assertEqual(p.post("/machine-start", id=m_id, start_time="25:00", hours="1", minutes="0")[0], 400)
        now = time.localtime()
        self.assertEqual(p.post("/machine-start", id=m_id, start_time="%02d:%02d" % (now.tm_hour, now.tm_min),
                                hours="1", minutes="15")[0], 303)
        p.post("/machine-end", id=m_id)


# --------------------------------------------------------------------------------------------------
class T05_Shelf(unittest.TestCase):
    def test_add_take_put_back(self):
        tag = q1("SELECT key FROM tags ORDER BY key")
        p = Phone("residents")
        self.assertEqual(p.post("/item", title="Lampe", description="funktioniert", tags=tag, image=JPEG)[0], 303)
        item = q1("SELECT id FROM items WHERE title='Lampe'")
        self.assertIn("Lampe", p.get("/objekte")[2])
        self.assertEqual(p.get(f"/objekte/{item}")[0], 200)
        self.assertEqual(p.post("/take-item", id=item)[0], 303)
        self.assertGreater(q1("SELECT taken_at FROM items WHERE id=?", item), 0)
        self.assertEqual(p.post("/restore-item", id=item)[0], 303)
        self.assertEqual(q1("SELECT taken_at FROM items WHERE id=?", item), 0)

    def test_item_needs_a_real_photo(self):
        tag = q1("SELECT key FROM tags ORDER BY key")
        bad = base64.b64encode(b"<script>").decode()
        self.assertEqual(Phone("residents").post("/item", title="X", tags=tag, image=bad)[0], 400)


# --------------------------------------------------------------------------------------------------
class T06_GuestRoom(unittest.TestCase):
    def test_book_approve_pay(self):
        room = q1("SELECT id FROM rooms ORDER BY id")
        arrival = date.today() + timedelta(days=30)
        p = Phone("residents")
        ok = dict(room_id=room, name="Oma Test", arrival=arrival.isoformat(),
                  departure=(arrival + timedelta(days=2)).isoformat(), guests="1", bedding="1")
        self.assertEqual(p.post("/book", **ok)[0], 303)
        b = q("SELECT id, status, total_price FROM bookings WHERE name='Oma Test'")[0]
        self.assertEqual(b["status"], "pending")
        self.assertEqual(p.post("/book", **ok)[0], 400)   # same room, same nights: conflict
        admin = Phone("leitung")
        self.assertIn("Oma Test", admin.get("/gast")[2])
        self.assertEqual(admin.post("/approve-booking", id=b["id"])[0], 303)
        self.assertEqual(admin.post("/booking-payment", id=b["id"], paid="1")[0], 303)
        self.assertEqual(q1("SELECT paid FROM bookings WHERE id=?", b["id"]), 1)

    def test_booking_in_the_past_is_refused(self):
        room = q1("SELECT id FROM rooms ORDER BY id")
        past = date.today() - timedelta(days=3)
        self.assertEqual(Phone("residents").post("/book", room_id=room, name="X", arrival=past.isoformat(),
                                                 departure=date.today().isoformat(), guests="1")[0], 400)


# --------------------------------------------------------------------------------------------------
class T07_Announcements(unittest.TestCase):
    def test_announcement_with_poll_and_upvote(self):
        admin = Phone("leitung")
        self.assertEqual(admin.post("/add-announcement", title="Hausversammlung", body="Mo 19 Uhr www.example.org",
                                    poll="Ja\nNein", pinned="1")[0], 303)
        a_id = q1("SELECT id FROM announcements WHERE title='Hausversammlung'")
        r = Phone("residents")
        page = r.get("/regeln")[2]
        self.assertIn("Hausversammlung", page)
        self.assertIn('href="https://www.example.org"', page)
        self.assertEqual(r.post("/poll-vote", kind="ann", id=a_id, opt="1")[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM poll_votes WHERE kind='ann' AND note_id=?", a_id), 1)
        self.assertEqual(r.post("/announcement-vote", id=a_id)[0], 303)

    def test_text_is_shown_as_text_not_code(self):
        admin = Phone("leitung")
        admin.post("/add-announcement", title="<b>XSS</b>", body='<script>alert(1)</script> "quoted"')
        page = Phone("residents").get("/regeln")[2]
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<b>XSS</b>", page)

    def test_documents(self):
        admin = Phone("leitung")
        self.assertEqual(admin.post("/doc-add", title="Hausordnung", pdf_b64=PDF, filename="Mülltrennung – Plan.pdf")[0], 303)
        doc = q1("SELECT id FROM docs ORDER BY id DESC")
        status, headers, body = Phone("residents").get(f"/dokument/{doc}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/pdf")
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertEqual(admin.post("/doc-add", title="X", pdf_b64=JPEG, filename="x.pdf")[0], 400)   # not a PDF


# --------------------------------------------------------------------------------------------------
class T08_ActivitiesAndBin(unittest.TestCase):
    def make_activity(self, title):
        r = Phone("residents")
        self.assertEqual(r.post("/add-activity", title=title, image=JPEG)[0], 303)
        act = q1("SELECT id FROM activities WHERE title=? ORDER BY id DESC", title)
        self.assertEqual(r.post("/add-mini-activity", activity_id=act, title=title + " Freitag", image=JPEG,
                                max_participants="5")[0], 303)
        mini = q1("SELECT id FROM mini_activities WHERE activity_id=? ORDER BY id DESC", act)
        return r, act, mini

    def test_residents_plan_and_tidy_up_mini_activities(self):
        r, act, mini = self.make_activity("Filmabend")
        self.assertEqual(r.get(f"/aktivitaeten/{act}")[0], 200)
        self.assertEqual(r.get(f"/mini/{mini}")[0], 200)
        self.assertEqual(r.post("/mini-note-add", mini_id=mini, body="Wer bringt Chips?", poll="Ich\nDu")[0], 303)
        self.assertEqual(r.post("/mini-member-add", mini_id=mini, name="Anna")[0], 303)
        self.assertEqual(r.post("/mini-log-add", mini_id=mini, log_date=date.today().isoformat(), person="Anna",
                                took_out="12,50")[0], 303)
        self.assertEqual(q1("SELECT took_out FROM mini_logs WHERE mini_id=?", mini), 12.5)
        # Deleting a mini-activity puts it in the bin (residents may do this).
        self.assertEqual(r.post("/remove-mini-activity", id=mini, activity_id=act)[0], 303)
        self.assertGreater(q1("SELECT deleted_at FROM mini_activities WHERE id=?", mini), 0)
        self.assertEqual(r.get(f"/mini/{mini}")[0], 404)
        self.assertEqual(q1("SELECT COUNT(*) FROM mini_logs WHERE mini_id=?", mini), 1)   # nothing lost yet
        # Residents cannot restore, coordinators can.
        self.assertEqual(r.post("/mini-restore", id=mini)[0], 403)
        c = Phone("dienstleiter")
        c.unlock("activities")
        self.assertIn("Filmabend Freitag", c.get("/aktivitaeten")[2])
        self.assertEqual(c.post("/mini-restore", id=mini)[0], 303)
        self.assertEqual(r.get(f"/mini/{mini}")[0], 200)

    def test_only_coordinators_delete_whole_activities(self):
        r, act, mini = self.make_activity("Kochabend")
        self.assertNotIn('action="/remove-activity"', r.get(f"/aktivitaeten/{act}")[2])
        self.assertEqual(r.post("/remove-activity", id=act)[0], 403)
        c = Phone("dienstleiter")
        self.assertEqual(c.post("/remove-activity", id=act)[0], 403)   # PIN not entered yet
        c.unlock("activities")
        self.assertIn('action="/remove-activity"', c.get(f"/aktivitaeten/{act}")[2])
        self.assertEqual(c.post("/remove-activity", id=act)[0], 303)
        self.assertEqual(r.get(f"/aktivitaeten/{act}")[0], 404)
        self.assertEqual(r.get(f"/mini/{mini}")[0], 404)
        self.assertNotIn("Kochabend", r.get("/aktivitaeten")[2])
        self.assertEqual(Phone("leitung").post("/activity-restore", id=act)[0], 303)
        self.assertEqual(r.get(f"/mini/{mini}")[0], 200)

    def test_everyone_edits_name_participants_and_photo(self):
        r, act, mini = self.make_activity("Spieleabend")
        page = r.get(f"/mini/{mini}")[2]
        self.assertIn('action="/mini-edit"', page)
        self.assertNotIn('action="/mini-edit"', r.get(f"/aktivitaeten/{act}")[2])   # not on the cards
        self.assertEqual(r.post("/mini-edit", mini_id=mini, title="Spieleabend Neu", max_participants="8")[0], 303)
        row = q("SELECT title, max_participants, image_v FROM mini_activities WHERE id=?", mini)[0]
        self.assertEqual((row["title"], row["max_participants"], row["image_v"]), ("Spieleabend Neu", 8, 0))
        self.assertEqual(r.post("/mini-edit", mini_id=mini, title="Spieleabend Neu", max_participants="8", image=JPEG)[0], 303)
        self.assertEqual(q1("SELECT image_v FROM mini_activities WHERE id=?", mini), 1)
        self.assertIn(f"/mini-foto/{mini}?v=1", r.get(f"/aktivitaeten/{act}")[2])
        self.assertEqual(r.get(f"/mini-foto/{mini}?v=1")[0], 200)
        bad = base64.b64encode(b"not a photo").decode()
        self.assertEqual(r.post("/mini-edit", mini_id=mini, title="X", max_participants="8", image=bad)[0], 400)
        self.assertEqual(r.post("/mini-edit", mini_id=mini, title="X", max_participants="0")[0], 400)
        cash = q1("SELECT mini_id FROM floors WHERE id=5")   # a floor's cash box is not a mini-activity
        self.assertEqual(r.post("/mini-edit", mini_id=cash, title="X", max_participants="5")[0], 400)

    def test_bin_is_emptied_after_one_day(self):
        r, act, mini = self.make_activity("Alt")
        c = Phone("leitung")
        c.post("/remove-activity", id=act)
        con = db()
        with con:
            con.execute("UPDATE activities SET deleted_at = deleted_at - 90000 WHERE id=?", (act,))
        con.close()
        r.get("/aktivitaeten")   # the cleanup runs when the page is opened
        self.assertEqual(q1("SELECT COUNT(*) FROM activities WHERE id=?", act), 0)
        self.assertEqual(q1("SELECT COUNT(*) FROM mini_activities WHERE id=?", mini), 0)


# --------------------------------------------------------------------------------------------------
class T09_Floors(unittest.TestCase):
    def test_kitchen_duty_plan_and_swap(self):
        p = Phone("residents")
        monday = date.today() - timedelta(days=date.today().weekday())
        self.assertEqual(p.post("/floor-plan", floor="3", names=["301", "302", "303"], start=monday.isoformat(),
                                first="0", action="save")[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM kd_plans WHERE floor=3"), 1)
        self.assertEqual(p.post("/floor-me", floor="3", room="302")[0], 303)
        self.assertIn("302", p.get("/etagen/3")[2])
        day = (monday + timedelta(days=14)).isoformat()
        self.assertEqual(p.post("/floor-swap", floor="3", days=day, room="303", action="offer")[0], 303)
        self.assertEqual(p.post("/floor-undo", floor="3")[0], 303)

    def test_swap_page_is_a_month_calendar(self):
        p = Phone("residents")
        monday = date.today() - timedelta(days=date.today().weekday())
        p.post("/floor-plan", floor="2", names=["201", "202"], start=monday.isoformat(), first="0", action="save")
        page = p.get("/etagen/2")[2]
        self.assertIn(f'/etagen/2/tausch?m={date.today():%Y-%m}', page)
        later = (date.today().replace(day=1) + timedelta(days=160)).replace(day=10)
        swap = p.get(f"/etagen/2/tausch?m={later:%Y-%m}")[2]
        self.assertEqual(swap.count('class="kd-pick-month"'), 13)               # this month + the next 12
        self.assertNotIn("tausch?w=", swap)                                        # no "show more weeks" anymore
        self.assertIn(f'value="{later.isoformat()}"', swap)
        self.assertEqual(swap.count(f'value="{later.isoformat()}"'), 1)            # each day only once
        self.assertRegex(swap, r'data-i="\d+" data-show>.{0,400}' + str(later.year))
        # offering a day five months ahead works
        self.assertEqual(p.post("/floor-swap", floor="2", days=later.isoformat(), action="offer")[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM kd_offers WHERE floor=2 AND day=?", later.isoformat()), 1)

    def test_floor_pin_protects_floor_and_cash_box(self):
        admin = Phone("leitung")
        self.assertEqual(admin.post("/floor-pin", floor="4", pin="4711")[0], 303)
        cash = q1("SELECT mini_id FROM floors WHERE id=4")
        r = Phone("residents")
        self.assertIn('name="pin"', r.get("/etagen/4")[2])
        log = dict(mini_id=cash, log_date=date.today().isoformat(), person="X", took_out="50")
        self.assertEqual(r.post("/mini-log-add", **log)[0], 403)
        self.assertEqual(r.post("/floor-info", floor="4", info="hack")[0], 400)
        self.assertEqual(r.post("/floor-unlock", floor="4", pin="0000")[1].endswith("pin=wrong"), True)
        self.assertEqual(r.post("/floor-unlock", floor="4", pin="4711")[0], 303)
        self.assertEqual(r.post("/mini-log-add", **log)[0], 303)
        # A floor's cash box can never be thrown away through the mini-activity delete.
        r.post("/remove-mini-activity", id=cash, activity_id="0")
        self.assertEqual(q1("SELECT deleted_at FROM mini_activities WHERE id=?", cash), 0)
        admin.post("/floor-pin", floor="4", pin="")


# --------------------------------------------------------------------------------------------------
class T10_AnonymousMessages(unittest.TestCase):
    def test_send_and_handle(self):
        r = Phone("residents")
        self.assertEqual(r.post("/anon-send", body="Die Heizung im 3. Stock ist kalt")[0], 303)
        msg = q1("SELECT id FROM anon_msgs ORDER BY id DESC")
        admin = Phone("leitung")
        inbox = admin.get("/nachricht")[2]               # admins read the messages where others write them
        self.assertIn("Heizung", inbox)
        self.assertNotIn('action="/anon-send"', inbox)
        self.assertIn('action="/anon-send"', r.get("/nachricht")[2])
        self.assertIn('action="/anon-send"', Phone("dienstleiter").get("/nachricht")[2])
        self.assertNotIn("/admin/nachrichten", admin.get("/admin")[2])   # no longer under Passwörter & Zugang
        self.assertEqual(admin.get("/admin/nachrichten?f=todo")[1]["Location"], "/nachricht?f=todo")
        self.assertEqual(admin.post("/anon-status", id=msg, action="todo", f="new"), (303, "/nachricht?f=new"))
        self.assertEqual(q1("SELECT status FROM anon_msgs WHERE id=?", msg), "todo")

    def test_daily_limit(self):
        r = Phone("residents")
        codes = [r.post("/anon-send", body="Nachricht %d" % i)[0] for i in range(6)]
        self.assertEqual(codes, [303] * 5 + [400])


# --------------------------------------------------------------------------------------------------
class T11_HouseDuties(unittest.TestCase):
    """A contact list: everyone reads, coordinators add and edit (no PIN), only admins remove."""

    def test_list_shows_duties(self):
        self.assertIn("Pflanzendienst", Phone("residents").get("/dienste")[2])

    def test_residents_only_read(self):
        r = Phone("residents")
        page = r.get("/dienste")[2]
        for action in ("/duty", "/duty-edit", "/remove-duty"):
            self.assertNotIn(f'action="{action}"', page)
        d_id = q1("SELECT id FROM duties ORDER BY id")
        self.assertEqual(r.post("/duty", duty="X", contact="Y")[0], 403)
        self.assertEqual(r.post("/duty-edit", id=d_id, duty="X", contact="Y")[0], 403)
        self.assertEqual(r.post("/remove-duty", id=d_id)[0], 403)

    def test_coordinator_adds_and_edits_without_pin_admin_removes(self):
        c = Phone("dienstleiter")   # no section PIN entered
        page = c.get("/dienste")[2]
        self.assertIn('action="/duty"', page)
        self.assertNotIn('action="/remove-duty"', page)
        self.assertNotIn("sec-lock", page)   # no "unlock coordination" box on this page
        self.assertEqual(c.post("/duty", duty="Mülldienst", contact="Lea, Zimmer 204")[0], 303)
        d_id = q1("SELECT id FROM duties WHERE duty='Mülldienst'")
        self.assertEqual(c.post("/duty-edit", id=d_id, duty="Mülldienst", contact="Lea, Zimmer 210")[0], 303)
        self.assertIn("Lea, Zimmer 210", Phone("residents").get("/dienste")[2])
        self.assertEqual(c.post("/remove-duty", id=d_id)[0], 403)
        admin = Phone("leitung")
        self.assertIn('action="/remove-duty"', admin.get("/dienste")[2])
        self.assertEqual(admin.post("/remove-duty", id=d_id)[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM duties WHERE id=?", d_id), 0)

    def test_intro_text_only_for_admin(self):
        self.assertEqual(Phone("dienstleiter").post("/save-setting", key="duties_intro", en="x", de="x")[0], 403)
        self.assertEqual(Phone("leitung").post("/save-setting", key="duties_intro", en="Who to ask", de="Wen fragen",
                                               next="/dienste")[0], 303)
        self.assertIn("Wen fragen", Phone("residents").get("/dienste")[2])

    def test_no_house_duties_pin_on_admin_page(self):
        page = Phone("leitung").get("/admin")[2]
        self.assertNotIn('name="key" value="duties"', page)


# --------------------------------------------------------------------------------------------------
class T12_Passwords(unittest.TestCase):
    def test_rotating_residents_password_signs_everyone_out(self):
        r = Phone("residents")
        admin = Phone("leitung")
        self.assertEqual(admin.post("/rotate", password="neues-passwort-123")[0], 303)
        self.assertEqual(r.get("/wasch")[0], 403)
        Phone().login("residents", "neues-passwort-123")
        self.assertEqual(admin.post("/rotate", password=PASSWORDS["residents"])[0], 303)

    def test_short_passwords_are_refused(self):
        self.assertEqual(Phone("leitung").post("/rotate", password="kurz")[0], 400)

    def test_usage_numbers(self):
        self.assertGreater(q1("SELECT SUM(n) FROM usage"), 0)


# --------------------------------------------------------------------------------------------------
class T14_CashBook(unittest.TestCase):
    """Budget tracker: newest first, delete only within 30 minutes, removed after 1 year with the same balance."""

    def setUp(self):
        self.r = Phone("residents")
        self.r.post("/add-activity", title="Kasse-Test", image=JPEG)
        act = q1("SELECT id FROM activities WHERE title='Kasse-Test' ORDER BY id DESC")
        self.r.post("/add-mini-activity", activity_id=act, title="Kasse-Test Mini", image=JPEG, max_participants="5")
        self.mini = q1("SELECT id FROM mini_activities WHERE activity_id=? ORDER BY id DESC", act)

    def add(self, day, person, took_out="0", put_back="0"):
        status, location = self.r.post("/mini-log-add", mini_id=self.mini, log_date=day, person=person,
                                       took_out=took_out, put_back=put_back)
        self.assertEqual(status, 303)
        return q1("SELECT id FROM mini_logs WHERE mini_id=? ORDER BY id DESC", self.mini), location

    def page(self):
        return self.r.get(f"/mini/{self.mini}")[2]

    def balance(self):
        return re.search(r'tracker-bal-amount">([^<]+)<', self.page()).group(1)

    def test_newest_date_first_and_back_to_the_tracker(self):
        _, location = self.add("01/01/2026", "Erste", took_out="1")
        self.assertTrue(location.endswith(f"/mini/{self.mini}#tracker"))
        self.add("15.11.2026", "Neueste", took_out="5")
        self.add("2026-03-10", "Mitte", took_out="5")
        page = self.page()
        self.assertIn('id="tracker"', page)
        self.assertLess(page.index("Neueste"), page.index("Mitte"))
        self.assertLess(page.index("Mitte"), page.index("Erste</strong>"))

    def test_delete_only_within_30_minutes(self):
        fresh, _ = self.add("29/11/2026", "Frisch", took_out="3")
        old, _ = self.add("29/11/2026", "Alt", took_out="4")
        con = db()
        with con:
            con.execute("UPDATE mini_logs SET created_at = created_at - 31 * 60 WHERE id=?", (old,))
        con.close()
        page = self.page()
        self.assertEqual(page.count('action="/mini-log-delete"'), 1)
        self.assertEqual(self.r.post("/mini-log-delete", id=old, mini_id=self.mini)[0], 403)
        self.assertEqual(q1("SELECT COUNT(*) FROM mini_logs WHERE id=?", old), 1)
        self.assertEqual(self.r.post("/mini-log-delete", id=fresh, mini_id=self.mini)[0], 303)
        self.assertEqual(q1("SELECT COUNT(*) FROM mini_logs WHERE id=?", fresh), 0)

    def test_entries_older_than_a_year_go_but_the_balance_stays(self):
        self.r.post("/mini-budget-settings", mini_id=self.mini, contribution="0", starting_balance="100")
        old, _ = self.add("01/11/2025", "Uralt", took_out="30", put_back="5")
        self.add("29/11/2026", "Jetzt", took_out="10")
        before = self.balance()
        con = db()
        with con:
            con.execute("UPDATE mini_logs SET created_at = created_at - 366 * 86400 WHERE id=?", (old,))
        con.close()
        page = self.page()
        self.assertNotIn("Uralt", page)
        self.assertIn("Jetzt", page)
        self.assertEqual(q1("SELECT COUNT(*) FROM mini_logs WHERE id=?", old), 0)
        self.assertEqual(self.balance(), before)
        self.assertEqual(q1("SELECT starting_balance FROM mini_activities WHERE id=?", self.mini), 75)

    def test_example_name_is_generic(self):
        page = self.page()
        self.assertIn("Alex", page)
        self.assertNotIn("Nesila", page)


# --------------------------------------------------------------------------------------------------
class T15_EditableTexts(unittest.TestCase):
    """Explanation texts residents read can be changed by the admin (pencil), not by others."""

    KEYS = {"msg_intro": "/nachricht", "msg_sent_text": "/nachricht?gesendet=1", "floors_intro": "/etagen",
            "kd_my_room_hint": "/etagen/5", "install_lead": "/app"}

    def test_admin_changes_texts_residents_see(self):
        admin = Phone("leitung")
        monday = date.today() - timedelta(days=date.today().weekday())   # "Mein Zimmer" shows once a floor has a plan
        admin.post("/floor-plan", floor="5", names=["501", "502"], start=monday.isoformat(), first="0", action="save")
        for key, path in self.KEYS.items():
            word = "Geaendert-" + key
            self.assertEqual(admin.post("/save-setting", key=key, en=word, de=word, next=path)[0], 303, key)
            self.assertIn(word, Phone("residents").get(path)[2], key)

    def test_others_cannot_change_them(self):
        for role in ("residents", "dienstleiter"):
            p = Phone(role)
            if role == "dienstleiter":
                p.unlock("activities")
            for key in ("msg_intro", "kd_swap_intro", "tracker_logs_hint", "ev_autodelete_hint"):
                self.assertEqual(p.post("/save-setting", key=key, en="x", de="x")[0], 403, (role, key))

    def test_message_texts_are_edited_from_the_inbox(self):
        page = Phone("leitung").get("/nachricht")[2]
        self.assertIn('name="key" value="msg_intro"', page)
        self.assertIn('name="key" value="msg_sent_text"', page)
        self.assertNotIn('name="key" value="msg_intro"', Phone("residents").get("/nachricht")[2])

    def test_bullets_stay_bullets(self):
        Phone("leitung").post("/save-setting", key="msg_intro", en="Intro\n- one\n- two", de="Intro\n- eins\n- zwei")
        page = Phone("residents").get("/nachricht")[2]
        self.assertRegex(page, r'class="editable-msg msg-intro">.*?<ul><li>')


# --------------------------------------------------------------------------------------------------
def run_in_app(code, **env):
    """Run a few lines of Python inside the test copy of the portal (same folder, same database)."""
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(_tmp) / "app", env=dict(os.environ, **env),
                         capture_output=True, text=True, encoding="utf-8", timeout=60)
    if out.returncode:
        raise AssertionError(out.stdout + out.stderr)
    return out.stdout


class T16_Storage(unittest.TestCase):
    """Fewer backups, the database file shrinks after deletions, and the admin page shows the disk use."""

    def test_admin_sees_storage_box(self):
        status, _, page_html = Phone("leitung").get("/admin")
        self.assertEqual(status, 200)
        self.assertIn("Speicherplatz", page_html)
        self.assertIn("von 512 MB belegt", page_html)
        self.assertIn("Sicherungen (", page_html)

    def test_others_do_not_see_it(self):
        self.assertNotIn("Speicherplatz", Phone("dienstleiter").get("/")[2])
        self.assertNotIn("Speicherplatz", Phone("residents").get("/admin")[2] or "")

    def test_warning_when_almost_full(self):
        out = run_in_app(
            "from wohnheim.sections.admin import storage_html\n"
            "from wohnheim.texts import TEXT\n"
            "print(storage_html(TEXT['de'], 'de'))", PORTAL_DISK_LIMIT_MB="1")
        self.assertIn("storage-warn", out)
        self.assertIn("<details class=\"drawer-box storage-drawer\" open>", out)
        out = run_in_app(
            "from wohnheim.sections.admin import storage_html\n"
            "from wohnheim.texts import TEXT\n"
            "print(storage_html(TEXT['de'], 'de'))", PORTAL_DISK_LIMIT_MB="100000")
        self.assertNotIn("storage-warn", out)

    def test_only_three_backups_are_kept(self):
        backups = Path(_tmp) / "app" / "backups"
        self.assertGreaterEqual(len(list(backups.glob("demo-*.sqlite3"))), 1)   # made at start
        for i in range(6):   # copies left over from older versions, which kept 10
            (backups / f"demo-2020010{i}-000000.sqlite3").write_bytes(b"old")
        run_in_app("from wohnheim.database import make_backup\nmake_backup()")
        left = sorted(p.name for p in backups.glob("demo-*.sqlite3"))
        self.assertEqual(len(left), 3)
        self.assertFalse(any(name.startswith("demo-2020") for name in left[-1:]))   # the newest real one stays

    def test_deleted_photos_give_their_space_back(self):
        size = run_in_app(
            "import os\n"
            "from wohnheim.database import db, compact\n"
            "f = 'demo.sqlite3'\n"
            "with db:\n"
            "    db.execute('CREATE TABLE IF NOT EXISTS test_space (b BLOB)')\n"
            "    db.execute('INSERT INTO test_space VALUES (?)', (os.urandom(3_000_000),))\n"
            "full = os.path.getsize(f)\n"
            "with db:\n"
            "    db.execute('DROP TABLE test_space')\n"
            "print(os.path.getsize(f) >= full, compact(), compact(), full - os.path.getsize(f))")
        same_after_delete, shrunk, again, freed = size.split()
        self.assertEqual((same_after_delete, shrunk, again), ("True", "True", "False"))
        self.assertGreater(int(freed), 2_500_000)


# --------------------------------------------------------------------------------------------------
class T13_WebHost(unittest.TestCase):
    """wsgi.py (used on PythonAnywhere) answers like the stand-alone server."""

    def test_wsgi_entry_point(self):
        script = r"""
import io, json, sys
sys.path.insert(0, ".")
import wsgi
out = {}
def call(method, path, body=b"", headers=None):
    env = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": "", "REMOTE_ADDR": "127.0.0.1",
           "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)), "HTTP_HOST": "example.eu.pythonanywhere.com",
           "CONTENT_TYPE": "application/x-www-form-urlencoded"}
    env.update(headers or {})
    status = {}
    def start(s, h):
        status["s"], status["h"] = s, dict(h)
    data = b"".join(wsgi.application(env, start))
    return status["s"], status["h"], data
s, h, d = call("GET", "/")
out["login_page"] = s
s, h, d = call("POST", "/login", b"account=leitung&password=" + sys.argv[1].encode(),
               {"HTTP_ORIGIN": "https://example.eu.pythonanywhere.com"})
out["login"] = s
out["secure_cookie"] = "Secure" in h.get("Set-Cookie", "")
print(json.dumps(out))
"""
        app = Path(_tmp) / "app"
        res = subprocess.run([sys.executable, "-c", script, PASSWORDS["leitung"]], cwd=app, capture_output=True,
                             text=True, encoding="utf-8", timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertTrue(out["login_page"].startswith("200"))
        self.assertTrue(out["login"].startswith("303"))
        self.assertTrue(out["secure_cookie"])


if __name__ == "__main__":
    unittest.main()
