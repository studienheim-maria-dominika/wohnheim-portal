"""The web server: receives each request, checks login and access, and passes it to the right section."""
import argparse
import gzip
import hashlib
import hmac
import re
import secrets
import socket
import time
import traceback
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import config, startup
from .budget import floor_of_mini
from .config import CSP, DB_LOCK, STATIC, STATIC_ALIASES, STATIC_TYPES
from .database import count_usage, db, PLACEHOLDER_ROOM_SVG, upkeep, USAGE_ACTIONS
from .layout import (
    asset_script,
    button,
    esc,
    field,
    form,
    install_page_html,
    nav_section,
    page,
    panel,
    site_nav,
    tab_bar,
)
from .sections import activities, admin, duties, floors, guestroom, home, laundry, messages, news, shelf
from .sections.floors import floor_row, FLOORS, kd_hue, kd_hues, kd_short
from .security import (
    floor_pass,
    host_allowed,
    local_path,
    login_failed,
    login_succeeded,
    login_wait,
    origin_allowed,
    section_pass,
    SECTION_PATHS,
    session_ttl,
    sessions,
    valid,
)
from .texts import FIELD_LABELS, TEXT


# Create missing accounts/floors and tidy old data once, when the portal is loaded.
startup.prepare()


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
            self.send_header("Set-Cookie", c + ("; Secure" if config.SECURE_COOKIES else ""))  # internal site: keep it out of search engines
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
        if config.TRUST_PROXY:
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
                upkeep()   # at most once an hour: daily shrink of the database file and daily backup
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
                upkeep()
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
        secure = "; Secure" if config.SECURE_COOKIES else ""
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

        if path == "/app":
            return self.reply(page(t["install_title"], install_page_html(t, lang, is_admin), lang=lang, current_path=path,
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

        # Everything the section functions need about this request (language, texts, who is logged in, ...).
        c = SimpleNamespace(
            parsed=parsed, path=path, lang=lang, t=t, role=role, level=level, is_admin=is_admin,
            can_manage_general=can_manage_general, can_manage_guestroom=can_manage_guestroom,
            can_manage_rules_news=can_manage_rules_news, can_manage_passwords=can_manage_passwords,
            can_shelf=can_shelf, can_laundry=can_laundry, can_act=can_act, nav=nav,
            section=section, links=links, tabbar=tabbar, full_current_path=full_current_path
        )
        # Which section answers: each address belongs to one function in wohnheim/sections/.
        # It returns True after building the page or saving the form, or nothing if it already answered
        # (for example 'not allowed' or a redirect).
        if path == "/":
            handler = home.home_page
        elif path == "/objekte":
            handler = shelf.shelf_page
        elif path.startswith("/objekte/") and path[9:].isdigit():
            handler = shelf.item_page
        elif path == "/gast":
            handler = guestroom.guestroom_page
        elif path.startswith("/gast/") and path[6:].isdigit():
            handler = guestroom.room_page
        elif path == "/danke":
            handler = guestroom.thanks_page
        elif path == "/wasch":
            handler = laundry.laundry_page
        elif path == "/regeln":
            handler = news.news_page
        elif path == "/aktivitaeten":
            handler = activities.activities_page
        elif path.startswith("/aktivitaeten/") and path[14:].isdigit():
            handler = activities.activity_page
        elif path.startswith("/mini/") and path[6:].isdigit():
            handler = activities.mini_page
        elif path == "/nachricht":
            # Admins read the messages here (inbox); everyone else writes one.
            handler = messages.inbox_page if is_admin else messages.message_page
        elif path.startswith("/liste/") and len(path.split("/")) == 4 and path.split("/")[2] in ("mini", "ann") and path.split("/")[3].isdigit():
            handler = news.signup_list_page
        elif path.startswith("/ablauf/") and is_admin and path[8:].removesuffix(".csv").isdigit():
            handler = news.slot_schedule_page
        elif path == "/admin/nachrichten" and is_admin:   # old address (bookmarks)
            return self.redirect("/nachricht" + (f"?{parsed.query}" if parsed.query else ""))
        elif path == "/etagen" or (path.startswith("/etagen/") and path.split("/")[2].isdigit()):
            handler = floors.floors_page
        elif path == "/dienste":
            handler = duties.duties_page
        elif path == "/admin" and can_manage_passwords:
            handler = admin.admin_page
        else:
            return self.reply(t["page_unavailable"], 404)
        if not handler(self, c):
            return
        body, title = c.body, c.title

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
                        "/remove-machine": "laundry",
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
                # Everything the section functions need about this request (language, texts, who is logged in, ...).
                c = SimpleNamespace(
                    lang=lang, t=t, data=data, val=val, path=path, role=role, level=level, is_admin=is_admin,
                    can_manage_general=can_manage_general, can_manage_guestroom=can_manage_guestroom,
                    can_manage_rules_news=can_manage_rules_news, can_manage_passwords=can_manage_passwords,
                    path_section=path_section, new_voter=new_voter, extra_cookies=extra_cookies
                )
                # Which section answers: each address belongs to one function in wohnheim/sections/.
                # It returns True after building the page or saving the form, or nothing if it already answered
                # (for example 'not allowed' or a redirect).
                if path == "/book":
                    handler = guestroom.book
                elif path == "/item":
                    handler = shelf.item
                elif path == "/take-item":
                    handler = shelf.take_item
                elif path == "/restore-item":
                    handler = shelf.restore_item
                elif path == "/machine-start":
                    handler = laundry.machine_start
                elif path == "/machine-end":
                    handler = laundry.machine_end
                elif path == "/machine-reserve":
                    handler = laundry.machine_reserve
                elif path == "/machine-unreserve":
                    handler = laundry.machine_unreserve
                elif path == "/add-activity":
                    handler = activities.add_activity
                elif path == "/remove-activity":
                    handler = activities.remove_activity
                elif path == "/activity-restore":
                    handler = activities.activity_restore
                elif path == "/add-activity-photo":
                    handler = activities.add_activity_photo
                elif path == "/remove-activity-photo":
                    handler = activities.remove_activity_photo
                elif path == "/add-mini-activity":
                    handler = activities.add_mini_activity
                elif path == "/remove-mini-activity":
                    handler = activities.remove_mini_activity
                elif path == "/mini-note-add":
                    handler = activities.mini_note_add
                elif path == "/mini-note-edit":
                    handler = activities.mini_note_edit
                elif path == "/mini-note-pin":
                    handler = activities.mini_note_pin
                elif path == "/mini-note-vote":
                    handler = activities.mini_note_vote
                elif path == "/poll-vote":
                    handler = news.poll_vote
                elif path == "/mini-note-delete":
                    handler = activities.mini_note_delete
                elif path == "/mini-budget-settings":
                    handler = activities.mini_budget_settings
                elif path == "/mini-member-add":
                    handler = activities.mini_member_add
                elif path == "/mini-member-toggle":
                    handler = activities.mini_member_toggle
                elif path == "/mini-member-remove":
                    handler = activities.mini_member_remove
                elif path == "/mini-log-add":
                    handler = activities.mini_log_add
                elif path == "/mini-log-delete":
                    handler = activities.mini_log_delete
                elif path in ("/floor-unlock", "/floor-me", "/floor-plan", "/floor-plan-delete", "/floor-swap",
                              "/floor-undo", "/floor-info", "/floor-pin"):
                    handler = floors.floor_action
                elif path in ("/doc-add", "/doc-replace", "/doc-rename", "/doc-move", "/doc-delete"):
                    handler = news.document_action
                elif path in ("/signup-save", "/signup-delete"):
                    handler = news.signup_action
                elif path in ("/slot-take", "/slot-free", "/slot-done"):
                    handler = news.slot_action
                elif path == "/mini-date":
                    handler = activities.mini_date
                elif path == "/mini-edit":
                    handler = activities.mini_edit
                elif path == "/mini-restore":
                    handler = activities.mini_restore
                elif path == "/anon-send":
                    handler = messages.anon_send
                elif path == "/anon-status":
                    handler = messages.anon_status
                elif path in ("/section-unlock", "/section-pin", "/section-lock"):
                    handler = admin.section_pin_action
                elif path == "/save-setting":
                    handler = admin.save_setting
                elif path == "/add-tag":
                    handler = shelf.add_tag
                elif path == "/remove-tag":
                    handler = shelf.remove_tag
                elif path == "/add-machine":
                    handler = laundry.add_machine
                elif path == "/edit-machine":
                    handler = laundry.edit_machine
                elif path == "/remove-machine":
                    handler = laundry.remove_machine
                elif path == "/remove-duty":
                    handler = duties.remove_duty
                elif path == "/duty":
                    handler = duties.duty
                elif path == "/duty-edit":
                    handler = duties.duty_edit
                elif path in ("/booking-payment", "/approve-booking", "/reject-booking", "/add-room", "/edit-room", "/remove-room"):
                    handler = guestroom.guestroom_admin_action
                elif path == "/announcement-vote":
                    handler = news.announcement_vote
                elif path in ("/announcement-edit", "/add-announcement", "/toggle-pin-announcement", "/remove-announcement", "/upload-rules-pdf", "/remove-rules-pdf"):
                    handler = news.announcement_admin_action
                elif path in ("/rotate", "/rotate-dienstleiter", "/password", "/add", "/revoke"):
                    handler = admin.password_action
                else:
                    return self.reply("", 404)
                if not handler(self, c):
                    return
                dest, new_voter = c.dest, c.new_voter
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


def main():
    parser = argparse.ArgumentParser(description="Dormitory portal (local server)")
    parser.add_argument("--lan", action="store_true",
                        help="also accept visitors from your local network (e.g. your phone on the same Wi-Fi)")
    parser.add_argument("--port", type=int, default=config.PORT, help="port to listen on (default %(default)s)")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                        help="extra host name the site is reached under, e.g. portal.example.org (repeatable)")
    parser.add_argument("--secure-cookies", action="store_true", help="mark cookies Secure (when served over https)")
    parser.add_argument("--trust-proxy", action="store_true", help="read visitor addresses from X-Forwarded-For")
    args = parser.parse_args()
    config.PORT = args.port
    config.LAN_MODE = args.lan
    config.BIND = "0.0.0.0" if args.lan else "127.0.0.1"
    config.SECURE_COOKIES = config.SECURE_COOKIES or args.secure_cookies
    config.TRUST_PROXY = config.TRUST_PROXY or args.trust_proxy
    config.EXTRA_HOSTS.update(h.lower() for h in args.allow_host)
    config.ORIGIN = "http://127.0.0.1:%d" % config.PORT
    with DB_LOCK:
        upkeep()   # shrink + backup at start (a failure is only printed, the portal still starts)
    server = ThreadingHTTPServer((config.BIND, config.PORT), Portal)
    server.daemon_threads = True
    print("Portal running:  ", config.ORIGIN, flush=True)
    if args.lan:
        ip = lan_address()
        if ip:
            print("On your phone:   http://%s:%d   (same Wi-Fi as this PC)" % (ip, config.PORT), flush=True)
        print("Allow Python through the firewall if Windows asks. Stop with Ctrl+C.", flush=True)
    if not args.no_browser:
        webbrowser.open(config.ORIGIN)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.", flush=True)


if __name__ == "__main__":
    main()
