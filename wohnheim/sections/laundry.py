"""Washing machines (Waschmaschinen): start, end, reserve, manage machines."""
import json
import secrets
import time
from datetime import datetime

from ..database import db, get_laundry_grace_mins
from ..layout import asset_script, button, esc, fmt_clock, fmt_dur, form, message_block
from ..texts import TEXT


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


def laundry_page(req, c):
    """Page: path == '/wasch'"""
    lang, t, can_laundry = c.lang, c.t, c.can_laundry
    me = req.voter_id()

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
    c.body = body
    c.title = title
    return True


def machine_start(req, c):
    """Form: /machine-start"""
    data, val, new_voter = c.data, c.val, c.new_voter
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
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    db.execute(
        "UPDATE machines SET status='occupied', start_ts=?, end_ts=?, reserved=0, pending_until=0, owner=?, res_owner='' WHERE id=?",
        (start_ts, end_ts, voter, m_id),
    )
    dest = "/wasch"
    c.new_voter = new_voter
    c.dest = dest
    return True


def machine_end(req, c):
    """Form: /machine-end"""
    val = c.val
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
    c.dest = dest
    return True


def machine_reserve(req, c):
    """Form: /machine-reserve"""
    val, new_voter = c.val, c.new_voter
    sync_machines()
    m_id = int(val("id"))
    m = db.execute("SELECT status, reserved FROM machines WHERE id=?", (m_id,)).fetchone()
    if not m or m["status"] != "occupied" or m["reserved"]:
        raise ValueError()
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    db.execute("UPDATE machines SET reserved=1, res_owner=? WHERE id=?", (voter, m_id))
    dest = "/wasch"
    c.new_voter = new_voter
    c.dest = dest
    return True


def machine_unreserve(req, c):
    """Form: /machine-unreserve"""
    val = c.val
    sync_machines()
    m_id = int(val("id"))
    db.execute("UPDATE machines SET reserved=0, res_owner='' WHERE id=? AND status='occupied'", (m_id,))
    dest = "/wasch"
    c.dest = dest
    return True


def add_machine(req, c):
    """Form: /add-machine. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    m_name = val("name", 60)
    m_kind = val("kind", 20)
    if m_kind not in ("washer", "dryer"):
        raise ValueError()
    db.execute("INSERT INTO machines(name, kind) VALUES (?,?)", (m_name, m_kind))
    dest = "/wasch"
    c.dest = dest
    return True


def edit_machine(req, c):
    """Form: /edit-machine. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    m_id = int(val("id"))
    m_name = val("name", 60)
    m_kind = val("kind", 20)
    if m_kind not in ("washer", "dryer"):
        raise ValueError()
    db.execute("UPDATE machines SET name=?, kind=? WHERE id=?", (m_name, m_kind, m_id))
    dest = "/wasch"
    c.dest = dest
    return True


def remove_machine(req, c):
    """Form: /remove-machine. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    db.execute("DELETE FROM machines WHERE id=?", (int(val("id")),))
    dest = "/wasch"
    c.dest = dest
    return True
