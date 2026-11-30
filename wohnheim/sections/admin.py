"""Admin page (Passwörter & Zugang): passwords, section PINs, usage numbers, settings texts."""
import re
import secrets

from ..database import db, storage_numbers, USAGE_KINDS
from ..layout import button, esc, field, form, panel
from ..security import (
    local_path,
    login_failed,
    login_succeeded,
    login_wait,
    pin_digest,
    pin_matches,
    section_pass,
    SECTION_PATHS,
    section_pin,
    SECTION_SETTINGS,
    SECTIONS,
    sessions,
    setpass,
    valid,
)
from ..texts import ADMIN_ONLY_SETTINGS, DEFAULT_SETTINGS, GENERAL_SETTINGS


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


STORAGE_WARN_PCT = 70


def _mb(n, lang):
    text = f"{n / 1048576:.1f} MB" if n < 100 * 1048576 else f"{n / 1048576:.0f} MB"
    return text.replace(".", ",") if lang == "de" else text


def storage_html(t, lang):
    """Admin box: how much of the web host's disk the portal uses, with a warning from 70 %."""
    s = storage_numbers()
    pct = min(100, round(100 * s["total"] / s["limit"])) if s["limit"] else 0
    warn = pct >= STORAGE_WARN_PCT
    rows = [(t["storage_database"], s["database"], ""), (t["storage_photos"], s["photos"], " storage-sub"),
            (t["storage_backups"], s["backups"], ""), (t["storage_other"], s["other"], "")]
    lines = "".join(f'<tr class="{cls.strip()}"><th scope="row">{esc(label)}</th><td>{_mb(n, lang)}</td></tr>'
                    for label, n, cls in rows)
    banner = f'<p class="msg-banner storage-warn">{esc(t["storage_warn"])}</p>' if warn else ""
    body = (f'{banner}<p class="storage-used">{esc(t["storage_used"].format(used=_mb(s["total"], lang), limit=_mb(s["limit"], lang), pct=pct))}</p>'
            f'<div class="storage-bar{" warn" if warn else ""}" role="img" aria-label="{pct} %"><span style="width:{pct}%"></span></div>'
            f'<table class="usage-table storage-table"><tbody>{lines}</tbody></table>'
            f'<p class="usage-hint">{esc(t["storage_hint"])}</p>')
    # Folded away like "Nutzung", but opens by itself when the storage is getting full.
    return (f'<details class="drawer-box storage-drawer"{" open" if warn else ""}><summary>{esc(t["storage_title"])} · {pct} %</summary>'
            f'<div class="drawer-body">{body}</div></details>')


def admin_page(req, c):
    """Page: path == '/admin' and can_manage_passwords"""
    t, role = c.t, c.role
    title = t["admin_settings"]
    body = panel(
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
    body += storage_html(t, c.lang)
    # Usage numbers last and folded away: only the title shows until it is tapped.
    body += (f'<details class="drawer-box usage-drawer"><summary>{esc(t["usage_title"])}</summary>'
             f'<div class="drawer-body">{usage_html(t)}</div></details>')
    c.body = body
    c.title = title
    return True


def section_pin_action(req, c):
    """Form: /section-unlock"""
    data, val, path, is_admin, can_manage_general, extra_cookies = c.data, c.val, c.path, c.is_admin, c.can_manage_general, c.extra_cookies
    key = val("key", 20)
    if key not in SECTIONS or not can_manage_general:
        raise ValueError()
    nxt = data.get("next", [""])[0]
    dest = local_path(nxt, SECTION_PATHS[key])
    pin = data.get("pin", [""])[0].strip()
    if path == "/section-lock":
        extra_cookies.append(f"sp_{key}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
    elif path == "/section-unlock":
        ip = req.client_ip()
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
            ip = req.client_ip()
            if login_wait(ip) or not pin_matches(section_pin(key), data.get("old_pin", [""])[0].strip()):
                login_failed(ip)
                raise ValueError("pin_old")
            login_succeeded(ip)
        salt = secrets.token_hex(8)
        db.execute("UPDATE section_pins SET pin=? WHERE key=?", (f"{salt}.{pin_digest(pin, salt)}", key))
        if not is_admin:   # the coordinator who changed it stays unlocked on this phone
            extra_cookies.append(f"sp_{key}={section_pass(key)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
    c.dest = dest
    return True


def save_setting(req, c):
    """Form: /save-setting"""
    data, val, level, is_admin, can_manage_general = c.data, c.val, c.level, c.is_admin, c.can_manage_general
    key = val("key", 60)
    if key not in DEFAULT_SETTINGS:
        raise ValueError()
    if key in ADMIN_ONLY_SETTINGS and not is_admin:
        return req.reply("", 403)
    if key in GENERAL_SETTINGS and not can_manage_general:
        return req.reply("", 403)
    if key in SECTION_SETTINGS and not req.section_ok(SECTION_SETTINGS[key], level):
        return req.reply("", 403)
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
    c.dest = dest
    return True


# --- Passwords & Access Administration (Full Admin Only) ---
def password_action(req, c):
    """Form: /rotate"""
    val, path, role, can_manage_passwords = c.val, c.path, c.role, c.can_manage_passwords
    if not can_manage_passwords:
        return req.reply("", 403)
    if path == "/rotate":
        target = "residents"
    elif path == "/rotate-dienstleiter":
        target = "dienstleiter"
    else:
        target = role
    if path in ("/add", "/revoke"):
        if role != "leitung":
            return req.reply("", 403)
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
    c.dest = dest
    return True
