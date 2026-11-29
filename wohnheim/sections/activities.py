"""Activities (Aktivitäten), mini-activities, their notes, members and cash book, and the bin."""
import base64
import json
import re
import secrets
import time
from datetime import date, timedelta

from ..budget import LOG_UNDO_SECS, tracker_dest, tracker_html
from ..database import db
from ..layout import asset_script, button, esc, form, icon_control, message_block, parse_eur
from ..posts import note_card, parse_note_photos, parse_poll, save_note_photos, toggle_upvote, upvoted_ids
from ..sections.floors import WEEKDAYS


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


def mini_photo_url(m):
    """Photo address with a version number: after a new photo, phones load it at once instead of a kept copy."""
    v = m["image_v"] if "image_v" in m.keys() else 0
    return f"/mini-foto/{m['id']}" + (f"?v={v}" if v else "")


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
            f'<img src="{mini_photo_url(m)}" alt="{esc(m["title"])}" loading="lazy">'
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


def activities_page(req, c):
    """Page: path == '/aktivitaeten'"""
    lang, t, can_act = c.lang, c.t, c.can_act
    title = t["activities_title"]
    with db:
        mini_cleanup()
    today = date.today()
    view = req.activity_view("cat")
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
    c.body = body
    c.title = title
    return True


def activity_page(req, c):
    """Page: path.startswith('/aktivitaeten/') and path[14:].isdigit()"""
    path, lang, t, can_act = c.path, c.lang, c.t, c.can_act
    act_id = int(path[14:])
    act = db.execute("SELECT id, title FROM activities WHERE id=? AND deleted_at = 0", (act_id,)).fetchone()
    if not act:
        return req.reply(t["page_unavailable"], 404)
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
    view = req.activity_view("new", board=True)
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
    c.body = body
    c.title = title
    return True


def mini_page(req, c):
    """Page: path.startswith('/mini/') and path[6:].isdigit()"""
    path, lang, t, is_admin = c.path, c.lang, c.t, c.is_admin
    mini_id = int(path[6:])
    mini = db.execute(
        """SELECT m.*, a.title AS activity_title
                   FROM mini_activities m
                   JOIN activities a ON m.activity_id = a.id
                   WHERE m.id = ? AND m.deleted_at = 0 AND a.deleted_at = 0""",
        (mini_id,),
    ).fetchone()
    if not mini:
        return req.reply(t["page_unavailable"], 404)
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
                 + (message_block("ev_autodelete_hint", lang, is_admin, path, "editable-msg edit-hint") if when else "")
                 + "</details>")
    edit_html = (
        f'<details class="card-edit-drawer mini-edit"><summary>✏️ {esc(t["mini_edit_btn"])}</summary>'
        + form(
            "mini-edit",
            f'<input type="hidden" name="mini_id" value="{mini_id}">'
            f'<label>{esc(t["mini_name_label"])}<input type="text" name="title" maxlength="100" value="{esc(title)}" required></label>'
            f'<label>{esc(t["mini_max_label"])}<input type="number" name="max_participants" min="1" max="200" '
            f'value="{mini["max_participants"]}" required></label>'
            f'<label>{esc(t["mini_new_photo_label"])}<input type="file" accept="image/jpeg,image/png,image/webp"></label>'
            '<input type="hidden" name="image">'
            + button(t["save_changes"], "btn-sm"),
            extra='id="edit-mini-form" class="edit-room-form"',
        )
        + "</details>"
    )
    mini_header = (
        f'<div class="booking-room-header mini-hero">'
        f'<img src="{mini_photo_url(mini)}" alt="{esc(title)}">'
        f'<div><span class="mini-cap-badge">{esc(cap_lbl)}</span>{date_html}{edit_html}'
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
    voted_set = upvoted_ids("up-mini", req.voter_id())
    note_cards = [note_card(n, t, n["id"] in voted_set, mini_id=mini_id, voter=req.voter_id()) for n in notes_rows]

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

    tracker_section, lightbox_modal = tracker_html(mini, mini_id, t, lang=lang, can_edit=is_admin, next_path=f"{path}#tracker")

    mini_js = asset_script("photo.js")
    body = f"{top_bar}{mini_header}{notes_section}{tracker_section}{lightbox_modal}{mini_js}"
    c.body = body
    c.title = title
    return True


# --- Activities, Mini-Activities, Gallery, Notes & Tracker ---
def add_activity(req, c):
    """Form: /add-activity"""
    val = c.val
    act_title = val("title", 100)
    photo = base64.b64decode(val("image", 2000000), validate=True)
    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
        raise ValueError()
    db.execute(
        "INSERT INTO activities(title, image, created_at) VALUES (?,?,?)",
        (act_title, photo, int(time.time())),
    )
    dest = "/aktivitaeten"
    c.dest = dest
    return True


def remove_activity(req, c):
    """Form: /remove-activity"""
    val, level = c.val, c.level
    if not req.section_ok("activities", level):
        return req.reply("", 403)
    db.execute("UPDATE activities SET deleted_at=? WHERE id=? AND deleted_at = 0", (int(time.time()), int(val("id"))))
    dest = "/aktivitaeten"
    c.dest = dest
    return True


def activity_restore(req, c):
    """Form: /activity-restore"""
    val, level = c.val, c.level
    if not req.section_ok("activities", level):
        return req.reply("", 403)
    act_id = int(val("id"))
    db.execute("UPDATE activities SET deleted_at=0 WHERE id=?", (act_id,))
    dest = f"/aktivitaeten/{act_id}"
    c.dest = dest
    return True


def add_activity_photo(req, c):
    """Form: /add-activity-photo"""
    data, val = c.data, c.val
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
    c.dest = dest
    return True


def remove_activity_photo(req, c):
    """Form: /remove-activity-photo"""
    val, level = c.val, c.level
    if not req.section_ok("activities", level):
        return req.reply("", 403)
    photo_id = int(val("id"))
    act_id = int(val("activity_id"))
    db.execute("DELETE FROM activity_photos WHERE id=? AND activity_id=?", (photo_id, act_id))
    dest = f"/aktivitaeten/{act_id}"
    c.dest = dest
    return True


def add_mini_activity(req, c):
    """Form: /add-mini-activity"""
    t, data, val = c.t, c.data, c.val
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
    c.dest = dest
    return True


def remove_mini_activity(req, c):
    """Form: /remove-mini-activity"""
    val = c.val
    m_id = int(val("id"))
    act_id = int(val("activity_id"))
    db.execute("UPDATE mini_activities SET deleted_at=? WHERE id=? AND activity_id > 0 AND deleted_at = 0",
               (int(time.time()), m_id))
    dest = f"/aktivitaeten/{act_id}"
    c.dest = dest
    return True


def mini_note_add(req, c):
    """Form: /mini-note-add"""
    data, val = c.data, c.val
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
    c.dest = dest
    return True


def mini_note_edit(req, c):
    """Form: /mini-note-edit"""
    data, val = c.data, c.val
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
    c.dest = dest
    return True


def mini_note_pin(req, c):
    """Form: /mini-note-pin"""
    val = c.val
    n_id = int(val("id"))
    m_id = int(val("mini_id"))
    db.execute(
        "UPDATE mini_notes SET pinned = CASE WHEN pinned=1 THEN 0 ELSE 1 END WHERE id=? AND mini_id=?",
        (n_id, m_id),
    )
    dest = f"/mini/{m_id}"
    c.dest = dest
    return True


def mini_note_vote(req, c):
    """Form: /mini-note-vote"""
    val, new_voter = c.val, c.new_voter
    n_id = int(val("id"))
    m_id = int(val("mini_id"))
    if not db.execute("SELECT 1 FROM mini_notes WHERE id=? AND mini_id=?", (n_id, m_id)).fetchone():
        raise ValueError()
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    delta = toggle_upvote("up-mini", n_id, voter)
    db.execute("UPDATE mini_notes SET votes = MAX(0, votes + ?) WHERE id=? AND mini_id=?", (delta, n_id, m_id))
    dest = f"/mini/{m_id}#note-mini-{n_id}"
    c.new_voter = new_voter
    c.dest = dest
    return True


def mini_note_delete(req, c):
    """Form: /mini-note-delete"""
    val = c.val
    n_id = int(val("id"))
    m_id = int(val("mini_id"))
    db.execute("DELETE FROM mini_notes WHERE id=? AND mini_id=?", (n_id, m_id))
    db.execute("DELETE FROM poll_votes WHERE kind IN ('mini','up-mini') AND note_id=?", (n_id,))
    db.execute("DELETE FROM note_photos WHERE kind='mini' AND note_id=?", (n_id,))
    db.execute("DELETE FROM signup_entries WHERE kind='mini' AND note_id=?", (n_id,))
    dest = f"/mini/{m_id}"
    c.dest = dest
    return True


def mini_budget_settings(req, c):
    """Form: /mini-budget-settings"""
    data, val = c.data, c.val
    m_id = int(val("mini_id"))
    contrib = parse_eur(data.get("contribution", ["0"])[0])
    start_bal = parse_eur(data.get("starting_balance", ["0"])[0])
    db.execute(
        "UPDATE mini_activities SET contribution=?, starting_balance=? WHERE id=?",
        (contrib, start_bal, m_id),
    )
    dest = tracker_dest(m_id)
    c.dest = dest
    return True


def mini_member_add(req, c):
    """Form: /mini-member-add"""
    val = c.val
    m_id = int(val("mini_id"))
    if not db.execute("SELECT 1 FROM mini_activities WHERE id=?", (m_id,)).fetchone():
        raise ValueError()
    mem_name = val("name", 60)
    db.execute(
        "INSERT INTO mini_members(mini_id, name, paid, paid_date) VALUES (?,?,0,'')",
        (m_id, mem_name),
    )
    dest = tracker_dest(m_id)
    c.dest = dest
    return True


def mini_member_toggle(req, c):
    """Form: /mini-member-toggle"""
    val = c.val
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
    c.dest = dest
    return True


def mini_member_remove(req, c):
    """Form: /mini-member-remove"""
    val = c.val
    mem_id = int(val("id"))
    m_id = int(val("mini_id"))
    db.execute("DELETE FROM mini_members WHERE id=? AND mini_id=?", (mem_id, m_id))
    dest = tracker_dest(m_id)
    c.dest = dest
    return True


def mini_log_add(req, c):
    """Form: /mini-log-add"""
    data, val = c.data, c.val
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
    c.dest = dest
    return True


def mini_log_delete(req, c):
    """Form: /mini-log-delete"""
    val = c.val
    lg_id = int(val("id"))
    m_id = int(val("mini_id"))
    # Only during the first 30 minutes after saving (a mistake can be fixed); after that the entry stays.
    row = db.execute("SELECT created_at FROM mini_logs WHERE id=? AND mini_id=?", (lg_id, m_id)).fetchone()
    if not row or (row["created_at"] or 0) + LOG_UNDO_SECS < time.time():
        return req.reply("", 403)
    db.execute("DELETE FROM mini_log_photos WHERE log_id=?", (lg_id,))
    db.execute("DELETE FROM mini_logs WHERE id=? AND mini_id=?", (lg_id, m_id))
    dest = tracker_dest(m_id)
    c.dest = dest
    return True


def mini_date(req, c):
    """Form: /mini-date"""
    data, val = c.data, c.val
    m_id = int(val("mini_id"))
    if not db.execute("SELECT 1 FROM mini_activities WHERE id=? AND activity_id > 0 AND deleted_at = 0", (m_id,)).fetchone():
        raise ValueError()
    ev_date, ev_time = ("", "") if data.get("action", [""])[0] == "clear" else parse_event(data)
    db.execute("UPDATE mini_activities SET event_date=?, event_time=?, keep=0 WHERE id=?", (ev_date, ev_time, m_id))
    dest = f"/mini/{m_id}"
    c.dest = dest
    return True


def mini_edit(req, c):
    """Form: /mini-edit. Everyone can change the title, the number of participants and (optionally) the photo."""
    data, val = c.data, c.val
    m_id = int(val("mini_id"))
    if not db.execute("SELECT 1 FROM mini_activities m JOIN activities a ON m.activity_id = a.id "
                      "WHERE m.id=? AND m.deleted_at = 0 AND a.deleted_at = 0", (m_id,)).fetchone():
        raise ValueError()
    m_title = val("title", 100)
    max_p = int(val("max_participants", 10))
    if not 1 <= max_p <= 200:
        raise ValueError("max_participants")
    db.execute("UPDATE mini_activities SET title=?, max_participants=? WHERE id=?", (m_title, max_p, m_id))
    raw = data.get("image", [""])[0].strip()
    if raw:   # a new photo was chosen (shrunk on the phone)
        if len(raw) > 2000000:
            raise ValueError("photo_too_large")
        photo = base64.b64decode(raw, validate=True)
        if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
            raise ValueError()
        db.execute("UPDATE mini_activities SET image=?, image_v = image_v + 1 WHERE id=?", (photo, m_id))
    c.dest = f"/mini/{m_id}"
    return True


def mini_restore(req, c):
    """Form: /mini-restore"""
    val, level = c.val, c.level
    if not req.section_ok("activities", level):
        return req.reply("", 403)
    m_id = int(val("id"))
    db.execute("UPDATE mini_activities SET deleted_at=0, keep=1 WHERE id=? AND activity_id > 0", (m_id,))
    dest = f"/mini/{m_id}"
    c.dest = dest
    return True
