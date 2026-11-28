"""Shared parts of announcements and mini-activity notes: photos, polls, upvotes, sign-up lists, time slots."""
import base64
import json
import time
from datetime import date, datetime

from .database import db
from .layout import button, esc, form, icon_control, ICON_PATHS, linkify
from .sections.floors import FLOORS, kd_norm, kd_plan_at, kd_plans, monday_of, WEEKDAYS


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
