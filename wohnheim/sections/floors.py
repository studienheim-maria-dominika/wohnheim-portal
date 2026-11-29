"""Floors (Etagen): kitchen duty rota and swaps, 'Mein Zimmer', floor info, floor PIN."""
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, quote, unquote

from ..budget import tracker_html
from ..database import db
from ..layout import asset_script, button, CHEVRON, esc, form, icon_control, message_block, panel, render_message_html
from ..security import floor_pass, login_failed, login_succeeded, login_wait, pin_digest
from ..texts import TEXT


# =========================================================
# FLOORS (Etagen): Küchendienst calendar, floor budget, PIN
# =========================================================
FLOORS = (2, 3, 4, 5)


KD_HUES = (210, 28, 150, 330, 265, 48, 188, 0, 100, 295, 232, 15, 170, 310, 75, 250)


KD_AHEAD_MONTHS = 12


WEEKDAYS = {"de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"), "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")}


MONTHS = {
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}


def kd_norm(name):
    """Room names are compared as text, ignoring upper/lower case and extra spaces ('503A ' == '503a')."""
    return " ".join((name or "").split()).lower()


def monday_of(d):
    return d - timedelta(days=d.weekday())


def kd_short(d, lang):
    wd = WEEKDAYS[lang][d.weekday()]
    return f"{wd} {d.day}.{d.month}." if lang == "de" else f"{wd} {d.day}/{d.month}"


def kd_range(a, b, lang):
    if lang == "de":
        return f"{a.day}.{a.month}.–{b.day}.{b.month}."
    return f"{a.day}/{a.month}–{b.day}/{b.month}"


def ensure_floors():
    """Create the four floors (and a hidden budget tracker for each) the first time."""
    for f in FLOORS:
        if not db.execute("SELECT 1 FROM floors WHERE id=?", (f,)).fetchone():
            cur = db.execute(
                "INSERT INTO mini_activities(activity_id, title, max_participants, image, contribution, starting_balance, created_at) "
                "VALUES (0, ?, 0, ?, 0, 0, ?)", (f"Etage {f}", b"", int(time.time())))
            db.execute("INSERT INTO floors(id, mini_id) VALUES (?,?)", (f, cur.lastrowid))


def floor_row(f):
    return db.execute("SELECT * FROM floors WHERE id=?", (f,)).fetchone()


# ---- plans ----
def kd_plans(f):
    out = []
    for r in db.execute("SELECT * FROM kd_plans WHERE floor=? ORDER BY start", (f,)):
        names = json.loads(r["names"])
        if names:
            out.append({"start": date.fromisoformat(r["start"]), "names": names, "first": r["first"]})
    return out


def kd_plan_at(plans, monday):
    current = None
    for p in plans:
        if p["start"] <= monday:
            current = p
    return current


def kd_week_room(plans, monday):
    p = kd_plan_at(plans, monday)
    if not p:
        return None
    weeks = (monday - p["start"]).days // 7
    return p["names"][(p["first"] + weeks) % len(p["names"])]


def kd_overrides(f, first_day=None, last_day=None):
    sql, args = "SELECT * FROM kd_swaps WHERE floor=?", [f]
    if first_day:
        sql += " AND day >= ?"
        args.append(first_day.isoformat())
    if last_day:
        sql += " AND day <= ?"
        args.append(last_day.isoformat())
    return {r["day"]: r for r in db.execute(sql, args)}


def kd_offers(f, plans, overrides, first_day, last_day, today):
    """Days on which the room on duty offers to swap ("Tausch angeboten"). An offer only counts while the day is
    not past and still belongs to the room that offered it."""
    out = set()
    for r in db.execute("SELECT day, room FROM kd_offers WHERE floor=? AND day >= ? AND day <= ?",
                        (f, max(first_day, today).isoformat(), last_day.isoformat())):
        d = date.fromisoformat(r["day"])
        if kd_norm(kd_room_on(plans, overrides, d) or "") == kd_norm(r["room"]):
            out.add(r["day"])
    return out


def kd_room_on(plans, overrides, d):
    o = overrides.get(d.isoformat())
    return o["room"] if o else kd_week_room(plans, monday_of(d))


def kd_default_first(plans, names, start):
    """Who starts the new plan: the room after whoever had the week before (so the rotation just continues)."""
    prev = kd_week_room(plans, start - timedelta(days=7))
    if prev is None:
        return 0
    keys = [kd_norm(n) for n in names]
    if kd_norm(prev) in keys:
        return (keys.index(kd_norm(prev)) + 1) % len(names)
    old = kd_plan_at(plans, start - timedelta(days=7))
    if old:  # last week's room is no longer in the list: take the next one from the old order that still is
        old_keys = [kd_norm(n) for n in old["names"]]
        i = old_keys.index(kd_norm(prev))
        for step in range(1, len(old_keys) + 1):
            k = old_keys[(i + step) % len(old_keys)]
            if k in keys:
                return keys.index(k)
    return 0


def kd_check_swaps(f, plans, new_plan):
    """Which one-off swaps on/after the new start date still fit the new plan (kept) and which do not (removed)."""
    later = [p for p in plans if p["start"] < new_plan["start"]] + [new_plan]
    keys = {kd_norm(n) for n in new_plan["names"]}
    groups = {}
    for r in db.execute("SELECT * FROM kd_swaps WHERE floor=? AND day >= ?", (f, new_plan["start"].isoformat())):
        groups.setdefault(r["grp"], []).append(r)
    kept, removed = [], []
    for grp, rows in sorted(groups.items()):
        fits = all(kd_norm(kd_week_room(later, monday_of(date.fromisoformat(r["day"])))) == kd_norm(r["orig"])
                   and kd_norm(r["room"]) in keys for r in rows)
        (kept if fits else removed).append((grp, rows[0]["label"]))
    return kept, removed


# ---- colours ----
def kd_hues(f):
    return {r["name"]: KD_HUES[r["color"] % len(KD_HUES)] for r in db.execute("SELECT name, color FROM kd_colors WHERE floor=?", (f,))}


def kd_assign_colors(f, names):
    """Give each room a colour the first time it appears; a room keeps its colour in every later plan."""
    have = {r["name"]: r["color"] for r in db.execute("SELECT name, color FROM kd_colors WHERE floor=?", (f,))}
    in_use = {have[kd_norm(n)] for n in names if kd_norm(n) in have}
    for n in names:
        k = kd_norm(n)
        if k in have:
            continue
        free = [i for i in range(len(KD_HUES)) if i not in in_use]
        c = free[0] if free else len(have) % len(KD_HUES)
        db.execute("INSERT INTO kd_colors(floor, name, color) VALUES (?,?,?)", (f, k, c))
        have[k] = c
        in_use.add(c)


def kd_hue(hues, name):
    k = kd_norm(name)
    if k in hues:
        return hues[k]
    return KD_HUES[int(hashlib.md5(k.encode()).hexdigest(), 16) % len(KD_HUES)]


# ---- change history (undo) ----
def kd_snapshot(f):
    return json.dumps({
        "plans": [dict(r) for r in db.execute("SELECT start, names, first, created_at FROM kd_plans WHERE floor=?", (f,))],
        "swaps": [dict(r) for r in db.execute("SELECT grp, day, room, orig, label FROM kd_swaps WHERE floor=?", (f,))],
    })


def kd_log(f, summary):
    """Remember how the floor's calendar looked before this change, so it can be undone."""
    db.execute("INSERT INTO kd_log(floor, created_at, summary, snapshot) VALUES (?,?,?,?)",
               (f, int(time.time()), summary[:300], kd_snapshot(f)))
    db.execute("DELETE FROM kd_log WHERE floor=? AND id NOT IN (SELECT id FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 5)", (f, f))


def kd_undo(f):
    row = db.execute("SELECT * FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 1", (f,)).fetchone()
    if not row:
        return False
    snap = json.loads(row["snapshot"])
    db.execute("DELETE FROM kd_plans WHERE floor=?", (f,))
    db.execute("DELETE FROM kd_swaps WHERE floor=?", (f,))
    for p in snap["plans"]:
        db.execute("INSERT INTO kd_plans(floor, start, names, first, created_at) VALUES (?,?,?,?,?)",
                   (f, p["start"], p["names"], p["first"], p["created_at"]))
    for s in snap["swaps"]:
        db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (?,?,?,?,?,?)",
                   (f, s["grp"], s["day"], s["room"], s["orig"], s["label"]))
    db.execute("DELETE FROM kd_log WHERE id=?", (row["id"],))
    return True


# ---- what the pages show ----
def kd_my_duty(plans, overrides, room, today):
    """(first day, last day) of the next run of days for this room, starting today; within 12 months."""
    if not room:
        return None
    key = kd_norm(room)
    d, end = today, today + timedelta(days=370)
    while d <= end:
        if kd_norm(kd_room_on(plans, overrides, d) or "") == key:
            start = d
            while kd_norm(kd_room_on(plans, overrides, d + timedelta(days=1)) or "") == key and d < end:
                d += timedelta(days=1)
            return start, d
        d += timedelta(days=1)
    return None


def kd_status(f, room, today):
    """Short status for the floor page and the home card."""
    plans = kd_plans(f)
    overrides = kd_overrides(f, today - timedelta(days=7), today + timedelta(days=380))
    now_room = kd_room_on(plans, overrides, today)
    mine = kd_my_duty(plans, overrides, room, today) if room else None
    return plans, overrides, now_room, mine


def kd_cell(d, room, prev_room, hues, *, outside=False, today=None, mine_key="", first_visible=False, pick=False, lang="de",
            offered=False, plain_num=False):
    cls = ["kd-day"]
    style = ""
    tag = ""
    if outside:
        cls.append("out")
    if room:
        style = f' style="--h:{kd_hue(hues, room)}"'
        if kd_norm(room) != kd_norm(prev_room or "") or first_visible:
            tag = f'<span class="kd-tag">{esc(room)}</span>'
        if mine_key and kd_norm(room) == mine_key:
            cls.append("mine")
    else:
        cls.append("none")
    if today and d == today:
        cls.append("today")
    num_txt = (f"{d.day}.{d.month}." if lang == "de" else f"{d.day}/{d.month}") if (pick and not plain_num and (d.day == 1 or first_visible)) else str(d.day)
    num = f'<span class="kd-num">{num_txt}</span>'
    if offered:
        num += '<span class="kd-offer" aria-hidden="true"></span>'
        cls.append("offered")
    if pick:
        past = today and d < today
        label_txt = f"{kd_short(d, lang)} {room or ''}".strip()
        return (f'<label class="{" ".join(cls)}{" past" if past else ""}"{style}>'
                f'<input type="checkbox" name="days" value="{d.isoformat()}"{" disabled" if (past or not room) else ""} '
                f'aria-label="{esc(label_txt)}">{num}{tag}</label>')
    return f'<div class="{" ".join(cls)}"{style}>{num}{tag}</div>'


def kd_month_html(f, year, month, lang, my_room, today):
    plans = kd_plans(f)
    hues = kd_hues(f)
    first = date(year, month, 1)
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1))
    grid_start, grid_end = monday_of(first), monday_of(last) + timedelta(days=6)
    overrides = kd_overrides(f, grid_start - timedelta(days=1), grid_end)
    offered = kd_offers(f, plans, overrides, grid_start, grid_end, today)
    head = "".join(f"<span>{w}</span>" for w in WEEKDAYS[lang])
    cells, prev = "", kd_room_on(plans, overrides, grid_start - timedelta(days=1))
    d = grid_start
    mine_key = kd_norm(my_room) if my_room else ""
    seen = []
    while d <= grid_end:
        room = kd_room_on(plans, overrides, d)
        if d.month == month:
            kd_seen(seen, room)
        cells += kd_cell(d, room, prev, hues, outside=d.month != month, today=today, mine_key=mine_key,
                         first_visible=(d == first), lang=lang, offered=d.isoformat() in offered)
        prev = room
        d += timedelta(days=1)
    return (f'<div class="kd-cal"><div class="kd-head">{head}</div><div class="kd-grid">{cells}</div></div>'
            + kd_legend_html(f, seen, lang if offered else None))


def kd_pick_html(f, lang, t, today, start_month):
    """Calendar for picking days (swap / offer): the same month view as the floor page, one month at a time.
    All months (this one + the next 12) are in the same form, so days picked in different months stay picked;
    floors.js shows one month and the arrows switch between them (without JavaScript they are listed one below the other)."""
    plans = kd_plans(f)
    hues = kd_hues(f)
    head = "".join(f"<span>{w}</span>" for w in WEEKDAYS[lang])
    first_month = today.replace(day=1)
    months = []
    for i in range(KD_AHEAD_MONTHS + 1):
        m0 = first_month.month - 1 + i
        months.append(date(first_month.year + m0 // 12, m0 % 12 + 1, 1))
    show = start_month if start_month in months else first_month
    blocks = ""
    for i, first in enumerate(months):
        last = (date(first.year + (first.month == 12), first.month % 12 + 1, 1) - timedelta(days=1))
        grid_start, grid_end = monday_of(first), monday_of(last) + timedelta(days=6)
        overrides = kd_overrides(f, grid_start - timedelta(days=1), grid_end)
        offered = kd_offers(f, plans, overrides, grid_start, grid_end, today)
        cells, prev, seen = "", kd_room_on(plans, overrides, grid_start - timedelta(days=1)), []
        d = grid_start
        while d <= grid_end:
            room = kd_room_on(plans, overrides, d)
            if d.month == first.month:
                if d >= today:
                    kd_seen(seen, room)
                # days of the neighbouring months are only shown faintly: they are picked in their own month
                cells += kd_cell(d, room, prev, hues, today=today, first_visible=(d == first), pick=True, lang=lang,
                                 offered=d.isoformat() in offered, plain_num=True)
            else:
                cells += kd_cell(d, room, prev, hues, outside=True, today=today, lang=lang)
            prev = room
            d += timedelta(days=1)
        prev_btn = (f'<button type="button" class="kd-nav" data-go="{i - 1}" aria-label="{esc(t["kd_prev"])}">‹</button>'
                    if i > 0 else '<span class="kd-nav off">‹</span>')
        next_btn = (f'<button type="button" class="kd-nav" data-go="{i + 1}" aria-label="{esc(t["kd_next"])}">›</button>'
                    if i < len(months) - 1 else '<span class="kd-nav off">›</span>')
        blocks += (f'<div class="kd-pick-month" data-i="{i}"{" data-show" if first == show else ""}>'
                   f'<div class="kd-monthbar">{prev_btn}<strong>{MONTHS[lang][first.month - 1]} {first.year}</strong>{next_btn}</div>'
                   f'<div class="kd-cal kd-pick"><div class="kd-head">{head}</div><div class="kd-grid">{cells}</div></div>'
                   + kd_legend_html(f, seen, lang if offered else None) + "</div>")
    count = (f'<p class="kd-picked" data-one="{esc(t["kd_picked_one"])}" data-many="{esc(t["kd_picked_many"])}" '
             f'aria-live="polite"></p>')
    return f'<div class="kd-picker">{blocks}</div>{count}'


def kd_legend_html(f, rooms, offer_lang=None):
    """Colour key for the rooms that appear in the days shown (in their order of appearance)."""
    if not rooms:
        return ""
    hues = kd_hues(f)
    offer = (f'<span class="kd-legend-offer"><b></b>{esc(TEXT[offer_lang]["kd_offered"])}</span>' if offer_lang else "")
    return '<div class="kd-legend">' + "".join(
        f'<span style="--h:{kd_hue(hues, n)}"><i></i>{esc(n)}</span>' for n in rooms) + offer + "</div>"


def kd_seen(seen, room):
    if room and all(kd_norm(room) != kd_norm(x) for x in seen):
        seen.append(room)


def kd_home_card(t, lang, cookie_value, today):
    """Home page card for phones that chose 'my floor': who has kitchen duty this week."""
    try:
        f_str, room = cookie_value.split(":", 1)
        f = int(f_str)
    except (ValueError, AttributeError):
        return ""
    if f not in FLOORS:
        return ""
    room = unquote(room)
    plans, overrides, now_room, mine = kd_status(f, room, today)
    if not plans:
        return ""
    big = t["kd_home_now"].format(room=now_room) if now_room else t["kd_none_now"]
    extra = ""
    attention = ""
    if mine and mine[0] <= today:
        extra = f'<p class="live-big">{esc(t["kd_you_now"])}</p>'
        attention = " attention"
    elif mine and mine[0] <= today + timedelta(days=7):
        extra = f'<p class="live-text">{esc(t["kd_you_soon"].format(when=kd_short(mine[0], lang)))}</p>'
    return (f'<a class="live-card live-kd{attention}" href="/etagen/{f}"><h3>{esc(t["kd_home_title"].format(floor=f))}</h3>'
            f'<p class="live-big">{esc(big)}</p>{extra}</a>')


def floors_page(req, c):
    """Page: path == '/etagen' or (path.startswith('/etagen/') and path.split('/')[2].isdigit())"""
    parsed, path, lang, t, is_admin, can_manage_general = c.parsed, c.path, c.lang, c.t, c.is_admin, c.can_manage_general
    parts = path.split("/")
    today = date.today()
    my_f, my_room = req.my_floor()
    if path == "/etagen":
        title = t["floors_title"]
        tiles = ""
        for f in FLOORS:
            fr = floor_row(f)
            locked = bool(fr["pin"]) and not req.floor_allowed(fr, is_admin)
            if locked:
                status = f'<p class="kd-tile-status">🔒 {esc(t["kd_locked"])}</p>'
            else:
                plans, overrides, now_room, _ = kd_status(f, None, today)
                status = (f'<p class="kd-tile-status">{esc(t["kd_home_now"].format(room=now_room))}</p>' if now_room
                          else f'<p class="kd-tile-status muted">{esc(t["kd_none_now"])}</p>')
            mine = f'<span class="kd-tile-mine">{esc(t["kd_my_room_set"].format(room=my_room))}</span>' if my_f == f else ""
            tiles += (f'<a class="kd-tile{" is-mine" if my_f == f else ""}" href="/etagen/{f}">'
                      f'<span class="kd-tile-num">{f}</span><span class="kd-tile-text"><strong>{esc(t["floor_name"].format(floor=f))}</strong>'
                      f'{status}{mine}</span>{CHEVRON}</a>')
        body = message_block("floors_intro", lang, is_admin, "/etagen") + f'<div class="kd-tiles">{tiles}</div>'
    else:
        f = int(parts[2])
        if f not in FLOORS or len(parts) > 4 or (len(parts) == 4 and parts[3] not in ("plan", "tausch")):
            return req.reply(t["page_unavailable"], 404)
        fr = floor_row(f)
        title = t["floor_name"].format(floor=f)
        qs = parse_qs(parsed.query)
        if not req.floor_allowed(fr, is_admin):
            wrong = f'<p class="msg-banner">{esc(t["kd_pin_wrong"])}</p>' if qs.get("pin") == ["wrong"] else ""
            body = (f'<p><a href="/etagen">{esc(t["kd_back_floors"])}</a></p>' + panel(
                esc(t["kd_pin_title"].format(floor=f)),
                wrong + f'<p>{esc(t["kd_pin_prompt"])}</p>' + form(
                    "floor-unlock",
                    f'<input type="hidden" name="floor" value="{f}">'
                    f'<input name="pin" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" autocomplete="off" required '
                    f'aria-label="PIN" class="kd-pin-input">' + button(t["kd_pin_open"])), "kd-pin-panel"))
        elif len(parts) == 3:
            plans, overrides, now_room, mine = kd_status(f, my_room if my_f == f else None, today)
            # month shown
            try:
                y, m = (int(x) for x in qs.get("m", [""])[0].split("-"))
                date(y, m, 1)
            except ValueError:
                y, m = today.year, today.month
            lo = min([today.replace(day=1)] + [p["start"].replace(day=1) for p in plans])
            hi_m = today.month - 1 + KD_AHEAD_MONTHS
            hi = date(today.year + hi_m // 12, hi_m % 12 + 1, 1)
            shown = min(max(date(y, m, 1), lo), hi)
            prev_m = (shown - timedelta(days=1)).replace(day=1)
            next_m = (shown + timedelta(days=32)).replace(day=1)
            nav_prev = (f'<a class="kd-nav" href="/etagen/{f}?m={prev_m:%Y-%m}#kalender" aria-label="{esc(t["kd_prev"])}">‹</a>'
                        if prev_m >= lo else '<span class="kd-nav off">‹</span>')
            nav_next = (f'<a class="kd-nav" href="/etagen/{f}?m={next_m:%Y-%m}#kalender" aria-label="{esc(t["kd_next"])}">›</a>'
                        if next_m <= hi else '<span class="kd-nav off">›</span>')
            today_link = (f'<a class="kd-today-link" href="/etagen/{f}#kalender">{esc(t["kd_today"])}</a>'
                          if (shown.year, shown.month) != (today.year, today.month) else "")
            my_here = my_room if my_f == f else ""

            # status
            status = ""
            if plans:
                hues = kd_hues(f)
                now_chip = (f'<span class="kd-chip" style="--h:{kd_hue(hues, now_room)}">{esc(now_room)}</span>' if now_room else "–")
                status = f'<div class="kd-status"><div><span class="kd-status-lbl">{esc(t["kd_this_week"])}</span>{now_chip}</div>'
                if mine:
                    when = (t["kd_you_now"] if mine[0] <= today else kd_range(mine[0], mine[1], lang))
                    status += (f'<div class="kd-status-mine"><span class="kd-status-lbl">{esc(t["kd_your_turn"])}</span>'
                               f'<strong>{esc(when)}</strong></div>')
                status += "</div>"

            # my room
            names_now = (kd_plan_at(plans, monday_of(today)) or (plans[-1] if plans else None) or {}).get("names", [])
            if my_here:
                me_html = (f'<details class="kd-me"><summary>{esc(t["kd_my_room_set"].format(room=my_here))} · '
                           f'<span class="kd-me-change">{esc(t["kd_change"])}</span></summary>')
            else:
                me_html = f'<details class="kd-me"{" open" if names_now else ""}><summary>{esc(t["kd_my_room"])}</summary>'
            if names_now:
                opts = (f'<option value="" disabled{"" if my_here else " selected"}>{esc(t["kd_pick_room"])}</option>'
                        + "".join(f'<option value="{esc(n)}"{" selected" if kd_norm(n) == kd_norm(my_here) else ""}>{esc(n)}</option>'
                                  for n in names_now))
                me_html += (message_block("kd_my_room_hint", lang, is_admin, f"/etagen/{f}", "editable-msg kd-me-hint") + form(
                    "floor-me", f'<input type="hidden" name="floor" value="{f}">'
                    f'<div class="kd-me-row"><select name="room" required aria-label="{esc(t["kd_my_room"])}">{opts}</select>'
                    + button(t["kd_save"], "btn-sm") + "</div>")
                    + (form("floor-me", f'<input type="hidden" name="floor" value="{f}"><input type="hidden" name="room" value="">'
                            + button(t["kd_forget"], "btn-secondary btn-sm"), extra='class="kd-forget"') if my_f == f else ""))
            me_html += "</details>"

            cal = kd_month_html(f, shown.year, shown.month, lang, my_here, today)
            actions = (f'<div class="kd-actions"><a class="btn-secondary" href="/etagen/{f}/plan">{esc(t["kd_edit_plan"])}</a>'
                       + (f'<a class="btn-secondary" href="/etagen/{f}/tausch?m={shown:%Y-%m}">{esc(t["kd_swap_once"])}</a>' if plans else "")
                       + "</div>")
            calendar = (f'<section class="kd-section" id="kalender"><h2>{esc(t["kd_heading"])}</h2>{status}'
                        + ("" if plans else f'<p class="kd-empty">{esc(t["kd_no_plan"])}</p>')
                        + f'<div class="kd-monthbar">{nav_prev}<strong>{MONTHS[lang][shown.month - 1]} {shown.year}</strong>{nav_next}{today_link}</div>'
                        + cal + actions + "</section>")

            # change history
            logs = list(db.execute("SELECT * FROM kd_log WHERE floor=? ORDER BY id DESC LIMIT 5", (f,)))
            if logs:
                items = "".join(f'<li><small>{datetime.fromtimestamp(lg["created_at"]).strftime("%d.%m.%Y %H:%M")}</small>'
                                f'<span>{esc(lg["summary"])}</span></li>' for lg in logs)
                changes = (f'<ul class="kd-log">{items}</ul>' + form(
                    "floor-undo", f'<input type="hidden" name="floor" value="{f}">' + button(t["kd_undo"], "btn-secondary btn-sm"),
                    extra=f'onsubmit="return confirm({esc(json.dumps(t["kd_undo_confirm"]))})"'))
            else:
                changes = f'<p class="kd-empty">{esc(t["kd_no_changes"])}</p>'
            changes_html = (f'<details class="drawer-box"><summary>{esc(t["kd_changes"])} ({len(logs)})</summary>'
                            f'<div class="drawer-body">{changes}</div></details>')

            # duty description
            info = render_message_html(fr["info"]) or f'<p class="kd-empty">{esc(t["kd_info_empty"])}</p>'
            if can_manage_general:
                info += (f'<details class="inline-edit">{icon_control("edit", t["kd_info_edit"], tag="summary")}'
                         + form("floor-info", f'<input type="hidden" name="floor" value="{f}">'
                                f'<textarea name="info" rows="5" maxlength="2000">{esc(fr["info"])}</textarea>'
                                f'<small class="edit-hint">{esc(t["kd_info_hint"])}</small>' + button(t["kd_save"]),
                                extra='class="inline-edit-form"') + "</details>")
            info_html = f'<section class="kd-section kd-info"><h2>{esc(t["kd_info_heading"])}</h2><div class="editable-msg">{info}</div></section>'

            # floor budget (same tracker as in activities)
            mini = db.execute("SELECT * FROM mini_activities WHERE id=?", (fr["mini_id"],)).fetchone()
            tracker, lightbox = tracker_html(mini, fr["mini_id"], t, summary=t["kd_budget"], lang=lang, can_edit=is_admin,
                                             next_path=f"/etagen/{f}#kasse")
            tracker = f'<div id="kasse">{tracker}</div>'

            settings = ""
            if can_manage_general:
                pin_input = ('<input name="{n}" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" '
                             'autocomplete="off" class="kd-pin-input"{req}>')
                need_old = bool(fr["pin"]) and not is_admin
                old_field = (f'<label>{esc(t["kd_pin_old"])}{pin_input.format(n="old_pin", req=" required")}</label>'
                             if need_old else "")
                hint = f'<p class="edit-hint">{esc(t["kd_pin_admin_hint"])}</p>' if (is_admin and fr["pin"]) else ""
                settings = (f'<details class="drawer-box"><summary>{esc(t["kd_settings"])}</summary><div class="drawer-body">'
                            f'<p>{esc(t["kd_pin_on"] if fr["pin"] else t["kd_pin_off"])}</p>{hint}'
                            + form("floor-pin", f'<input type="hidden" name="floor" value="{f}">' + old_field
                                   + f'<label>{esc(t["kd_pin_label"])}{pin_input.format(n="pin", req="")}</label>'
                                   + button(t["kd_pin_save"], "btn-sm"))
                            + "</div></details>")

            body = (f'<div class="act-top-bar"><a href="/etagen">{esc(t["kd_back_floors"])}</a></div>'
                    f'{me_html}{calendar}{changes_html}{info_html}{tracker}{settings}{lightbox}'
                    + asset_script("photo.js"))
        elif parts[3] == "plan":
            title = t["kd_plan_title"].format(floor=f)
            plans = kd_plans(f)
            current = (kd_plan_at(plans, monday_of(today) + timedelta(days=7)) or (plans[-1] if plans else None))
            cur_names = current["names"] if current else []
            try:
                count = max(1, min(40, int(qs.get("n", [""])[0])))
            except ValueError:
                count = len(cur_names) or 8
            same = count == len(cur_names)
            known = sorted({r["name"] for r in db.execute("SELECT name FROM kd_colors WHERE floor=?", (f,))})
            lines = "".join(
                f'<label class="kd-line"><span>{i + 1}.</span><input name="names" maxlength="30" required list="kd-known" '
                f'value="{esc(cur_names[i]) if same else ""}" aria-label="{esc(t["kd_plan_room"].format(n=i + 1))}"></label>'
                for i in range(count))
            hint = (t["kd_plan_samecount"] if same else t["kd_plan_newcount"]) if cur_names else ""
            next_mon = monday_of(today) + timedelta(days=7)
            mondays = [monday_of(today) + timedelta(days=7 * w) for w in range(-12, 53)]
            start_opts = ""
            for mo in mondays:
                sfx = (f' ({t["kd_this_week_sfx"]})' if mo == monday_of(today)
                       else f' ({t["kd_next_week_sfx"]})' if mo == next_mon else "")
                day_txt = f"{mo.day}.{mo.month}.{mo.year}" if lang == "de" else f"{mo.day}/{mo.month}/{mo.year}"
                label = f'{WEEKDAYS[lang][0]} {day_txt}{sfx}'
                start_opts += f'<option value="{mo.isoformat()}"{" selected" if mo == next_mon else ""}>{esc(label)}</option>'
            body = (f'<p><a href="/etagen/{f}">{esc(t["kd_back_floor"].format(floor=f))}</a></p>'
                    + message_block("kd_plan_intro", lang, is_admin, f"/etagen/{f}/plan") +
                    f'<section class="kd-section">'
                    f'<form method="get" action="/etagen/{f}/plan" class="kd-count-form" id="kd-count-form">'
                    f'<label>{esc(t["kd_plan_count"])}<input type="number" name="n" min="1" max="40" value="{count}" '
                    f'data-current="{len(cur_names)}" data-names="{esc(json.dumps(cur_names, ensure_ascii=False))}"></label>'
                    f'<button type="submit" class="btn-secondary btn-sm kd-count-btn">OK</button></form>'
                    + form("floor-plan",
                           f'<input type="hidden" name="floor" value="{f}"><input type="hidden" name="action" value="preview">'
                           f'<fieldset class="kd-lines-box"><legend class="field-title">{esc(t["kd_plan_names"])}</legend>'
                           f'<p class="kd-line-hint" id="kd-line-hint" data-same="{esc(t["kd_plan_samecount"])}" '
                           f'data-new="{esc(t["kd_plan_newcount"])}" data-room="{esc(t["kd_plan_room"])}">{esc(hint)}</p>'
                           f'<div class="kd-lines" id="kd-lines">{lines}</div></fieldset>'
                           f'<datalist id="kd-known">{"".join(f"<option value={chr(34)}{esc(k)}{chr(34)}></option>" for k in known)}</datalist>'
                           f'<label>{esc(t["kd_plan_start"])}<select name="start">{start_opts}</select></label>'
                           + button(t["kd_preview_btn"]))
                    + "</section>"
                    + (form("floor-plan-delete", f'<input type="hidden" name="floor" value="{f}">'
                            + button(t["kd_delete_plan"], "btn-sm"),
                            extra=f'class="kd-delete" onsubmit="return confirm({esc(json.dumps(t["kd_delete_confirm"]))})"')
                       if plans else "")
                    + asset_script("floors.js"))
        else:  # one-off swap
            title = t["kd_swap_title"].format(floor=f)
            plans = kd_plans(f)
            if not plans:
                return req.redirect(f"/etagen/{f}")
            try:   # open at the month that was shown on the floor page (?m=2027-05)
                y, m = (int(x) for x in qs.get("m", [""])[0].split("-"))
                start_month = date(y, m, 1)
            except ValueError:
                start_month = today.replace(day=1)
            names_now = (kd_plan_at(plans, monday_of(today)) or plans[-1])["names"]
            opts = "".join(f'<option value="{esc(n)}">{esc(n)}</option>' for n in names_now)
            body = (f'<p><a href="/etagen/{f}">{esc(t["kd_back_floor"].format(floor=f))}</a></p>'
                    + message_block("kd_swap_intro", lang, is_admin, f"/etagen/{f}/tausch")
                    + form("floor-swap",
                           f'<input type="hidden" name="floor" value="{f}">'
                           + kd_pick_html(f, lang, t, today, start_month)
                           + f'<div class="kd-swap-actions"><div class="kd-swap-main">'
                           f'<button type="submit" name="action" value="swap">{esc(t["kd_swap_btn"])}</button>'
                           f'<button type="submit" name="action" value="offer" class="btn-secondary">{esc(t["kd_offer_btn"])}</button></div>'
                           f'<div class="kd-cover"><label>{esc(t["kd_cover_label"])}<select name="room">{opts}</select></label>'
                           f'<button type="submit" name="action" value="cover" class="btn-secondary">{esc(t["kd_cover_btn"])}</button></div></div>'
                           f'<div class="kd-offer-actions"><p class="edit-hint">{esc(t["kd_offer_hint"])}</p>'
                           f'<button type="submit" name="action" value="unoffer" class="btn-secondary">{esc(t["kd_unoffer_btn"])}</button></div>',
                           extra='class="kd-swap-form"')
                    + asset_script("floors.js"))
    c.body = body
    c.title = title
    return True


# --- Editable Settings (Scoped by Sector) ---
def floor_action(req, c):
    """Form: /floor-unlock"""
    lang, t, data, val, path, is_admin, can_manage_general, extra_cookies = c.lang, c.t, c.data, c.val, c.path, c.is_admin, c.can_manage_general, c.extra_cookies
    f = int(val("floor", 2))
    if f not in FLOORS:
        raise ValueError()
    fr = floor_row(f)
    dest = f"/etagen/{f}"
    if path == "/floor-unlock":
        ip = req.client_ip()
        if login_wait(ip):
            return req.redirect(dest + "?pin=wrong")
        pin = data.get("pin", [""])[0].strip()
        salt, _, digest_v = (fr["pin"] or "").partition(".")
        if fr["pin"] and hmac.compare_digest(pin_digest(pin, salt), digest_v):
            login_succeeded(ip)
            extra_cookies.append(f"fl{f}={floor_pass(fr)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
        else:
            login_failed(ip)
            dest += "?pin=wrong"
    elif not req.floor_allowed(fr, is_admin):
        raise ValueError()
    elif path == "/floor-me":
        room = data.get("room", [""])[0].strip()
        if len(room) > 30:
            raise ValueError()
        if room:
            extra_cookies.append(f"myfloor={f}:{quote(room, safe='')}; HttpOnly; SameSite=Strict; Path=/; Max-Age=34560000")
        elif req.my_floor()[0] == f:
            extra_cookies.append("myfloor=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
    elif path == "/floor-plan":
        names = [" ".join(n.split()) for n in data.get("names", [])]
        if not names or len(names) > 40 or any(not n or len(n) > 30 for n in names) \
                or len({kd_norm(n) for n in names}) != len(names):
            raise ValueError("names")
        try:
            start = date.fromisoformat(val("start", 10))
        except ValueError:
            raise ValueError("start")
        if start.weekday() != 0 or abs((start - date.today()).days) > 400:
            raise ValueError("start")
        plans = kd_plans(f)
        first_raw = data.get("first", [""])[0]
        first = int(first_raw) if first_raw.isdigit() and int(first_raw) < len(names) else kd_default_first(plans, names, start)
        new_plan = {"start": start, "names": names, "first": first}
        kept, removed = kd_check_swaps(f, plans, new_plan)
        if data.get("action", [""])[0] != "save":
            return req.reply(req.floor_preview_page(t, lang, f, new_plan, kept, removed, is_admin))
        chain = " → ".join(names[(first + i) % len(names)] for i in range(min(len(names), 6)))
        chain += " → …" if len(names) > 6 else ""
        summary = t["kd_log_plan"].format(when=kd_short(start, lang), chain=chain)
        if removed:
            summary += " " + t["kd_log_removed"].format(n=len(removed))
        db.execute("DELETE FROM kd_log WHERE floor=?", (f,))   # a new plan starts a fresh change list
        kd_log(f, summary)
        db.execute("DELETE FROM kd_plans WHERE floor=? AND start >= ?", (f, start.isoformat()))
        db.execute("DELETE FROM kd_offers WHERE floor=? AND day >= ?", (f, start.isoformat()))
        db.execute("INSERT INTO kd_plans(floor, start, names, first, created_at) VALUES (?,?,?,?,?)",
                   (f, start.isoformat(), json.dumps(names, ensure_ascii=False), first, int(time.time())))
        for grp, _label in removed:
            db.execute("DELETE FROM kd_swaps WHERE floor=? AND grp=?", (f, grp))
        kd_assign_colors(f, names)
        dest = f"/etagen/{f}?m={start:%Y-%m}#kalender"
    elif path == "/floor-plan-delete":
        db.execute("DELETE FROM kd_log WHERE floor=?", (f,))   # deleting the plan starts a fresh change list
        kd_log(f, t["kd_log_delete"])
        db.execute("DELETE FROM kd_plans WHERE floor=?", (f,))
        db.execute("DELETE FROM kd_swaps WHERE floor=?", (f,))
        db.execute("DELETE FROM kd_offers WHERE floor=?", (f,))
    elif path == "/floor-undo":
        kd_undo(f)
        dest += "#kalender"
    elif path == "/floor-swap":
        today = date.today()
        try:
            days = sorted({date.fromisoformat(d) for d in data.get("days", [])})
        except ValueError:
            raise ValueError("days")
        if not days or len(days) > 60 or days[0] < today or days[-1] > today + timedelta(days=400):
            raise ValueError("days")
        plans = kd_plans(f)
        overrides = kd_overrides(f, days[0], days[-1])
        owner = {d: kd_room_on(plans, overrides, d) for d in days}
        if any(r is None for r in owner.values()):
            raise ValueError("days")
        action = data.get("action", [""])[0]
        db.execute("DELETE FROM kd_offers WHERE floor=? AND day < ?", (f, today.isoformat()))
        if action in ("offer", "unoffer"):
            for d in days:
                db.execute("DELETE FROM kd_offers WHERE floor=? AND day=?", (f, d.isoformat()))
                if action == "offer":
                    db.execute("INSERT INTO kd_offers(floor, day, room) VALUES (?,?,?)", (f, d.isoformat(), owner[d]))
            return req.redirect(f"/etagen/{f}?m={days[0]:%Y-%m}#kalender")
        groups = {}
        for d in days:
            groups.setdefault(kd_norm(owner[d]), []).append(d)
        if action == "swap":
            if len(groups) != 2:
                raise ValueError("swap_two")
            (ka, da), (kb, db_days) = groups.items()
            name_a, name_b = owner[da[0]], owner[db_days[0]]
            target = {d: name_b for d in da}
            target.update({d: name_a for d in db_days})
            summary = t["kd_log_swap"].format(
                a=f"{name_a} ({', '.join(kd_short(d, lang) for d in da[:6])})",
                b=f"{name_b} ({', '.join(kd_short(d, lang) for d in db_days[:6])})")
        elif action == "cover":
            room = data.get("room", [""])[0].strip()
            valid_names = {kd_norm(n): n for p in plans for n in p["names"]}
            if kd_norm(room) not in valid_names:
                raise ValueError("days")
            if kd_norm(room) in groups:
                raise ValueError("cover_same")
            room = valid_names[kd_norm(room)]
            target = {d: room for d in days}
            summary = t["kd_log_cover"].format(room=room, days=", ".join(kd_short(d, lang) for d in days[:8]))
        else:
            raise ValueError()
        kd_log(f, summary)
        for d in target:   # swapped / taken-over days are no longer on offer
            db.execute("DELETE FROM kd_offers WHERE floor=? AND day=?", (f, d.isoformat()))
        grp = (db.execute("SELECT COALESCE(MAX(grp), 0) FROM kd_swaps WHERE floor=?", (f,)).fetchone()[0] or 0) + 1
        for d, new_room in target.items():
            old = overrides.get(d.isoformat())
            orig = old["orig"] if old else kd_week_room(plans, monday_of(d))
            db.execute("DELETE FROM kd_swaps WHERE floor=? AND day=?", (f, d.isoformat()))
            if kd_norm(new_room) != kd_norm(orig):
                db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (?,?,?,?,?,?)",
                           (f, grp, d.isoformat(), new_room, orig, summary[:200]))
        dest = f"/etagen/{f}?m={days[0]:%Y-%m}#kalender"
    elif path == "/floor-info":
        if not can_manage_general:
            raise ValueError()
        info = data.get("info", [""])[0].strip()
        if len(info) > 2000:
            raise ValueError()
        db.execute("UPDATE floors SET info=?, info_at=? WHERE id=?", (info, int(time.time()), f))
    elif path == "/floor-pin":
        if not can_manage_general:
            raise ValueError()
        pin = data.get("pin", [""])[0].strip()
        if pin and not re.fullmatch(r"[0-9]{4}", pin):
            raise ValueError("pin")
        if fr["pin"] and not is_admin:
            # Coordinators change an existing PIN only with the old one (admins can always reset it).
            ip = req.client_ip()
            old = data.get("old_pin", [""])[0].strip()
            salt_o, _, digest_o = fr["pin"].partition(".")
            if login_wait(ip) or not hmac.compare_digest(pin_digest(old, salt_o), digest_o):
                login_failed(ip)
                raise ValueError("pin_old")
            login_succeeded(ip)
        salt = secrets.token_hex(8)
        db.execute("UPDATE floors SET pin=? WHERE id=?", (f"{salt}.{pin_digest(pin, salt)}" if pin else "", f))
    c.dest = dest
    return True
