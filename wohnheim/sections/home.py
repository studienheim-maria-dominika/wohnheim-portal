"""Home page (Übersicht) with the live 'Right now' cards."""
from datetime import date

from ..database import db
from ..layout import CHEVRON, esc, fmt_clock, TAB_ICONS
from ..sections.activities import fmt_event
from ..sections.floors import kd_home_card
from ..sections.guestroom import cleanup_expired_bookings
from ..sections.laundry import machine_title, sync_machines


def home_dashboard(t, lang, is_admin, myfloor=""):
    """The 'Right now' cards on the home page: laundry, news, shelf and guest room at a glance."""
    machines = list(db.execute("SELECT * FROM machines ORDER BY id ASC"))
    free = sum(1 for m in machines if m["status"] == "free")
    rows = ""
    for m in machines:
        st = m["status"]
        reserved = st == "occupied" and m["reserved"]
        if reserved:
            state = t["ends_at_time"].format(time=fmt_clock(m["end_ts"]))
        elif st == "occupied":
            state = t["free_at_time"].format(time=fmt_clock(m["end_ts"]))
        elif st == "pending":
            state = t["pending_until_time"].format(time=fmt_clock(m["pending_until"]))
        else:
            state = t["status_free"]
        dots = '<span class="dot" aria-hidden="true"></span>'
        tag = ""
        if reserved:
            dots = '<span class="dots" aria-hidden="true"><span class="dot"></span><span class="dot next"></span></span>'
            tag = f'<span class="m-next">{esc(t["reserved_next_short"])}</span>'
        rows += (f'<li class="{st}{" reserved" if reserved else ""}">{dots}'
                 f'<span class="m-name">{esc(machine_title(m, lang))}</span><span class="m-state">{tag}{esc(state)}</span></li>')
    if machines:
        laundry_body = (f'<p class="live-big">{esc(t["home_laundry_free"].format(free=free, total=len(machines)))}</p>'
                        f'<ul class="machine-dots">{rows}</ul>')
    else:
        laundry_body = f'<p>{esc(t["no_machines"])}</p>'
    laundry = f'<a class="live-card live-laundry" href="/wasch"><h3>{esc(t["laundry"])}</h3>{laundry_body}</a>'

    ann = db.execute("SELECT title, body, pinned FROM announcements ORDER BY pinned DESC, id DESC LIMIT 1").fetchone()
    if ann:
        excerpt = " ".join((ann["body"] or "").split())
        if len(excerpt) > 120:
            excerpt = excerpt[:117].rstrip() + "…"
        pin = f'<span class="live-pin">{esc(t["pinned_badge"])}</span>' if ann["pinned"] else ""
        news_body = f'<p class="live-big">{pin}{esc(ann["title"])}</p><p class="live-text">{esc(excerpt)}</p>'
    else:
        news_body = f'<p class="live-text">{esc(t["home_news_none"])}</p>'
    news = f'<a class="live-card live-news" href="/regeln"><h3>{esc(t["rules_nav"])}</h3>{news_body}</a>'

    recent = list(db.execute("SELECT id, title FROM items WHERE taken_at = 0 ORDER BY id DESC LIMIT 2"))
    if recent:
        thumbs = "".join(
            f'<li><img src="/foto/{r["id"]}?t=1" alt="" loading="lazy" decoding="async"><span>{esc(r["title"])}</span></li>'
            for r in recent)
        shelf_body = f'<p class="live-big">{esc(t["home_shelf_latest"])}</p><ul class="live-thumbs">{thumbs}</ul>'
    else:
        shelf_body = f'<p class="live-text">{esc(t["home_shelf_empty"])}</p>'
    shelf = f'<a class="live-card live-shelf" href="/objekte"><h3>{esc(t["shelf"])}</h3>{shelf_body}</a>'

    # Guest room: residents book from the Guest Room page; only administrators get a card (open requests).
    guest = ""
    if is_admin:
        cleanup_expired_bookings()
        pending = db.execute("SELECT COUNT(*) FROM bookings WHERE status = 'pending'").fetchone()[0]
        label = t["home_guest_requests_one"] if pending == 1 else t["home_guest_requests_many"].format(n=pending)
        extra = " attention" if pending else ""
        guest = (f'<a class="live-card live-guest{extra}" href="/gast"><h3>{esc(t["guest_room"])}</h3>'
                 f'<p class="live-big">{esc(label)}</p></a>')
    else:
        shelf = shelf.replace('class="live-card live-shelf"', 'class="live-card live-shelf wide"', 1)
    kd = kd_home_card(t, lang, myfloor, date.today()) if myfloor else ""
    today = date.today()
    nxt = db.execute("SELECT m.id, m.title, m.event_date, m.event_time FROM mini_activities m JOIN activities a ON m.activity_id = a.id "
                     "WHERE m.deleted_at = 0 AND a.deleted_at = 0 AND m.event_date >= ? ORDER BY m.event_date, CASE WHEN m.event_time = '' THEN '99:99' "
                     "ELSE m.event_time END LIMIT 1", (today.isoformat(),)).fetchone()
    next_act = ""
    if nxt:
        when = fmt_event(nxt["event_date"], nxt["event_time"], lang, today, t)
        soon = " attention" if nxt["event_date"] == today.isoformat() else ""
        next_act = (f'<a class="live-card live-act{soon}" href="/mini/{nxt["id"]}"><h3>{esc(t["ev_next"])}</h3>'
                    f'<p class="live-big">{esc(nxt["title"])}</p><p class="live-text">📅 {esc(when)}</p></a>')
    msgs = ""
    if is_admin:
        new = db.execute("SELECT COUNT(*) FROM anon_msgs WHERE status='new'").fetchone()[0]
        if new:
            label = t["msg_home_one"] if new == 1 else t["msg_home_many"].format(n=new)
            msgs = (f'<a class="live-card live-msg attention" href="/nachricht"><h3>{esc(t["msg_inbox"])}</h3>'
                    f'<p class="live-big">{esc(label)}</p></a>')
    return f'<div class="live-grid">{msgs}{kd}{next_act}{laundry}{news}{shelf}{guest}</div>'


def home_page(req, c):
    """Page: path == '/'"""
    lang, t, can_manage_guestroom, can_manage_passwords = c.lang, c.t, c.can_manage_guestroom, c.can_manage_passwords
    cards = [
        (t["shelf"], t["card_shelf_desc"], "objekte", "shelf", 1),
        (t["guest_room"], t["card_guest_desc"], "gast", "guest", 2),
        (t["house_duties"], t["card_duties_desc"], "dienste", "duties", 3),
        (t["laundry"], t["card_laundry_desc"], "wasch", "laundry", 5),
        (t["rules_card_title"], t["card_rules_desc"], "regeln", "rules", 6),
        (t["activities_title"], t["card_activities_desc"], "aktivitaeten", "activities", 7),
        (t["floors_title"], "", "etagen", "floors", 3),
        (t["msg_inbox"] if can_manage_passwords else t["msg_tile"], "", "nachricht", "message", 4),
    ]
    if can_manage_passwords:
        cards.append((t["admin_settings"], t["card_admin_desc"], "admin", "admin", 4))
    with db:
        sync_machines()
    body = (
        f'<h2 class="home-heading">{esc(t["home_right_now"])}</h2>'
        + home_dashboard(t, lang, can_manage_guestroom,
                         req._cookies()["myfloor"].value if "myfloor" in req._cookies() else "")
        + f'<h2 class="home-heading">{esc(t["home_all_sections"])}</h2>'
        + '<div class="grid">' + "".join(
            f'<a class="card card-theme-{theme}" href="/{url}">'
            f'<span class="card-icon"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="{TAB_ICONS[icon]}"/></svg></span>'
            f'<span class="card-text"><h2>{title}</h2><p>{desc}</p></span>{CHEVRON}</a>'
            for title, desc, url, icon, theme in cards
        ) + "</div>"
    )
    title = t["our_house"]
    c.body = body
    c.title = title
    return True
