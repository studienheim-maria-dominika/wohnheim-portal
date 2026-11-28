"""Guest room (Gästezimmer): rooms, booking requests, approval and payment."""
import base64
import json
import time
from datetime import date, timedelta
from urllib.parse import parse_qs

from ..config import BEDDING_FEE
from ..database import db
from ..layout import asset_script, button, esc, fmt_date, fmt_eur, form, icon_control, message_block


def room_subtitle(room, lang):
    guests_word = "guests" if lang == "en" else "Gäste"
    night_word = "/night" if lang == "en" else "/Nacht"
    return f"Max. {room['max_guests']} {guests_word} · {fmt_eur(room['price'])}{night_word}"


def cleanup_expired_bookings():
    today_iso = date.today().isoformat()
    if db.in_transaction:
        db.execute("DELETE FROM bookings WHERE departure IS NOT NULL AND departure != '' AND departure < ?", (today_iso,))
    else:
        with db:
            db.execute("DELETE FROM bookings WHERE departure IS NOT NULL AND departure != '' AND departure < ?", (today_iso,))


def room_has_conflict(room_id, arrival, departure):
    cleanup_expired_bookings()
    rows = db.execute(
        "SELECT arrival, departure FROM bookings WHERE room_id=? AND status IN ('pending', 'approved')",
        (room_id,),
    ).fetchall()
    for r in rows:
        try:
            a = date.fromisoformat(r["arrival"])
            d = date.fromisoformat(r["departure"])
            if a < departure and d > arrival:
                return True
        except ValueError:
            continue
    return False


def guestroom_page(req, c):
    """Page: path == '/gast'"""
    parsed, lang, t, can_manage_guestroom = c.parsed, c.lang, c.t, c.can_manage_guestroom
    cleanup_expired_bookings()
    title = t["guest_room"]
    rules_content = message_block("guest_rules", lang, can_manage_guestroom, "/gast")
    rules_box = (
        f'<div class="rules-banner">'
        f"<strong>{esc(t['guest_rules_title'])}</strong>"
        f"{rules_content}"
        f"</div>"
    )
    rooms = list(db.execute("SELECT id, floor, max_guests, price FROM rooms ORDER BY id"))
    confirm_rm_room = esc(t["remove_room_confirm"])
    if rooms:
        cards = []
        for r in rooms:
            action_label = t["book_room_admin_btn"] if can_manage_guestroom else t["send_booking_btn"]
            admin_card_tools = ""
            if can_manage_guestroom:
                admin_card_tools = (
                    f'<details class="card-edit-drawer room-edit">'
                    + icon_control("edit", t["edit_room_btn"], tag="summary")
                    + form(
                        "edit-room",
                        f'<input type="hidden" name="id" value="{r["id"]}">'
                        f'<label>{esc(t["room_floor_label"])}<input type="text" name="floor" maxlength="100" value="{esc(r["floor"])}" required></label>'
                        f'<label>{esc(t["room_max_label"])}<input type="number" name="max_guests" min="1" max="20" value="{r["max_guests"]}" required></label>'
                        f'<label>{esc(t["room_price_label"])}<input type="number" name="price" min="0" step="0.5" value="{r["price"]}" required></label>'
                        f'<label>{esc(t["replace_photo_label"])}<input type="file" class="edit-room-photo" accept="image/jpeg,image/png,image/webp"></label>'
                        '<input type="hidden" name="image" class="edit-room-image" value="">'
                        + button(t["save_changes"], "btn-sm"),
                        extra='class="edit-room-form"',
                    )
                    + "</details>"
                    + form(
                        "remove-room",
                        f'<input type="hidden" name="id" value="{r["id"]}">' + icon_control("trash", t["remove"]),
                        extra=f'onsubmit="return confirm(\'{confirm_rm_room}\')"',
                    )
                )
            cards.append(
                f'<article class="room-card">'
                f'<img src="/room-foto/{r["id"]}" alt="{esc(r["floor"])}">'
                f'<div class="room-card-body">'
                f'<h3>{esc(r["floor"])}</h3><p class="room-subtitle">{esc(room_subtitle(r, lang))}</p>'
                f'<a class="btn-book-room" href="/gast/{r["id"]}">{esc(action_label)}</a>'
                f'<div class="room-tools">{admin_card_tools}</div>'
                f"</div></article>"
            )
        rooms_html = f'<div class="gallery-grid">{"".join(cards)}</div>'
    else:
        rooms_html = f"<p>{t['no_rooms']}</p>"

    admin_guest_drawers = ""
    if can_manage_guestroom:
        pending_rows = list(
            db.execute(
                """SELECT b.*, r.floor FROM bookings b
                           LEFT JOIN rooms r ON b.room_id = r.id
                           WHERE b.status = 'pending'
                           ORDER BY b.arrival ASC"""
            )
        )
        qs_gast = parse_qs(parsed.query)
        sort_by = qs_gast.get("sort", ["soonest"])[0]
        order_sql = "b.approved_at DESC, b.id DESC" if sort_by == "latest" else "b.arrival ASC, b.departure ASC"
        approved_rows = list(
            db.execute(
                f"""SELECT b.*, r.floor FROM bookings b
                            LEFT JOIN rooms r ON b.room_id = r.id
                            WHERE b.status = 'approved'
                            ORDER BY {order_sql}"""
            )
        )

        pending_cards = []
        for b in pending_rows:
            rm_label = b["floor"] if b["floor"] else f"Room #{b['room_id']}"
            bed_txt = t["bedding_yes"] if b["bedding"] else t["bedding_no"]
            note_html = f'<p class="booking-note">{esc(b["notes"])}</p>' if (b["notes"] or "").strip() else ""
            pending_cards.append(
                f'<article class="booking-admin-card pending">'
                f'<div class="booking-admin-top"><b>{esc(b["name"])} · {esc(rm_label)}</b><span class="status-badge pending">{esc(t["status_pending"])}</span></div>'
                f'<p>{esc(fmt_date(b["arrival"]))} {t["to"]} {esc(fmt_date(b["departure"]))} · {t["guests"]}: {b["guests"]} · {esc(bed_txt)} · <strong>{fmt_eur(b["total_price"])}</strong></p>'
                f"{note_html}"
                f'<div class="admin-btn-row">'
                + form("approve-booking", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["approve_btn"], "btn-approve btn-sm"))
                + form("reject-booking", f'<input type="hidden" name="id" value="{b["id"]}">' + button(t["reject_btn"], "btn-reject btn-sm"))
                + "</div></article>"
            )

        confirm_cancel_bk = esc(t["cancel_booking_confirm"])
        approved_cards = []
        for b in approved_rows:
            rm_label = b["floor"] if b["floor"] else f"Room #{b['room_id']}"
            bed_txt = t["bedding_yes"] if b["bedding"] else t["bedding_no"]
            note_html = f'<p class="booking-note">{esc(b["notes"])}</p>' if (b["notes"] or "").strip() else ""
            paid = bool(b["paid"])
            payment_label = t["tracker_paid_badge"] if paid else t["booking_unpaid"]
            payment_form = form(
                "booking-payment",
                f'<input type="hidden" name="id" value="{b["id"]}">'
                f'<input type="hidden" name="paid" value="{int(not paid)}">'
                f'<input type="hidden" name="sort" value="{esc(sort_by)}">'
                f'<button class="btn-sm booking-payment" aria-pressed="{str(paid).lower()}">'
                f'{esc(payment_label)}</button>',
            )
            approved_cards.append(
                f'<article id="booking-{b["id"]}" class="booking-admin-card approved">'
                f'<div class="booking-admin-top"><b>{esc(b["name"])} · {esc(rm_label)}</b><span class="status-badge approved">{esc(t["status_approved"])}</span></div>'
                f'<p>{esc(fmt_date(b["arrival"]))} {t["to"]} {esc(fmt_date(b["departure"]))} · {t["guests"]}: {b["guests"]} · {esc(bed_txt)} · <strong>{fmt_eur(b["total_price"])}</strong></p>'
                f"{note_html}"
                f'<div class="admin-btn-row">'
                + payment_form
                + form(
                    "reject-booking",
                    f'<input type="hidden" name="id" value="{b["id"]}"><input type="hidden" name="sort" value="{esc(sort_by)}">'
                    + button(t["free_dates_btn"], "btn-reject btn-sm"),
                    extra=f'onsubmit="return confirm(\'{confirm_cancel_bk}\')"',
                )
                + "</div></article>"
            )

        requests_drawer = (
            f'<details class="drawer-box">'
            f"<summary>{esc(t['admin_requests_drawer'])} ({len(pending_rows)})</summary>"
            f'<div class="drawer-body">{"".join(pending_cards) or "<p>" + t["no_requests"] + "</p>"}</div>'
            f"</details>"
        )

        soon_cls = "sort-pill active" if sort_by != "latest" else "sort-pill"
        late_cls = "sort-pill active" if sort_by == "latest" else "sort-pill"
        sort_bar = (
            f'<div class="booking-sort-bar">'
            f'<span>{esc(t["sort_label"])}</span>'
            f'<a class="{soon_cls}" href="/gast?sort=soonest">{esc(t["sort_soonest"])}</a>'
            f'<a class="{late_cls}" href="/gast?sort=latest">{esc(t["sort_latest_approved"])}</a>'
            f"</div>"
        )
        approved_open = " open" if "sort" in qs_gast else ""
        approved_drawer = (
            f'<details class="drawer-box"{approved_open}>'
            f"<summary>{esc(t['admin_approved_drawer'])} ({len(approved_rows)})</summary>"
            f'<div class="drawer-body">{sort_bar}{"".join(approved_cards) or "<p>" + t["no_approved"] + "</p>"}</div>'
            f"</details>"
        )

        add_room_drawer = (
            f'<details class="drawer-box">'
            f"<summary>{esc(t['admin_add_room_drawer'])}</summary>"
            f'<div class="drawer-body">'
            f"<p>{esc(t['admin_rooms_hint'])}</p>"
            + form(
                "add-room",
                f'<label>{t["room_photo_label"]}<input id="room-photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
                + f'<label>{t["room_floor_label"]}<input type="text" name="floor" id="room-floor" maxlength="100" placeholder="{esc(t["room_floor_ph"])}" required></label>'
                + f'<label>{t["room_max_label"]}<input type="number" name="max_guests" id="room-max" min="1" max="20" required></label>'
                + f'<label>{t["room_price_label"]}<input type="number" name="price" id="room-price" min="0" step="0.5" required></label>'
                + f'<p class="room-format-preview">{esc(t["room_preview_label"])}: <strong id="room-preview-text">—</strong><span id="room-preview-sub" class="room-subtitle"></span></p>'
                + '<input type="hidden" name="image" id="room-image">'
                + f'<button type="submit" id="room-submit" disabled>{t["add_room_btn"]}</button>',
                extra='id="add-room-form"',
            )
            + "</div></details>"
        )

        thanks_drawer = (
            f'<details class="drawer-box">'
            f"<summary>{esc(t['admin_thanks_msg_drawer'])}</summary>"
            f'<div class="drawer-body">{message_block("booking_thanks", lang, can_manage_guestroom, "/gast")}</div>'
            f"</details>"
        )

        admin_guest_drawers = f"{requests_drawer}{approved_drawer}{add_room_drawer}{thanks_drawer}"

    body = f'{rules_box}{rooms_html}{admin_guest_drawers}{asset_script("photo.js")}'
    c.body = body
    c.title = title
    return True


def room_page(req, c):
    """Page: path.startswith('/gast/') and path[6:].isdigit()"""
    path, lang, t, is_admin, can_manage_guestroom = c.path, c.lang, c.t, c.is_admin, c.can_manage_guestroom
    cleanup_expired_bookings()
    room_id = int(path[6:])
    room = db.execute("SELECT id, floor, max_guests, price FROM rooms WHERE id=?", (room_id,)).fetchone()
    if not room:
        return req.reply(t["page_unavailable"], 404)
    title = room["floor"]

    day_status = {}
    for b in db.execute(
        "SELECT arrival, departure, status FROM bookings WHERE room_id=? AND status IN ('pending', 'approved')",
        (room_id,),
    ):
        try:
            cur = date.fromisoformat(b["arrival"])
            end = date.fromisoformat(b["departure"])
            st = b["status"]
            while cur < end:
                iso = cur.isoformat()
                if day_status.get(iso) != "approved":
                    day_status[iso] = st
                cur += timedelta(days=1)
        except ValueError:
            continue

    today_iso = date.today().isoformat()
    cal_json = esc(json.dumps(day_status))
    admin_note_html = (
        f'<p class="admin-mode-badge">{esc(t["admin_auto_approve_note"])}</p>' if can_manage_guestroom else ""
    )
    name_ph = t["admin_name_ph"] if can_manage_guestroom else t["resident_name_ph"]
    submit_lbl = t["book_directly_btn"] if can_manage_guestroom else t["send_request_submit"]

    body = (
        f'<p><a href="/gast">{t["back_guest_rooms"]}</a></p>'
        f'<section class="booking-panel">'
        f'<div class="booking-room-header">'
        f'<img src="/room-foto/{room["id"]}" alt="{esc(title)}">'
        f'<div><p class="room-subtitle">{esc(room_subtitle(room, lang))}</p>'
        f"{admin_note_html}{message_block('calendar_hint', lang, is_admin, path)}</div>"
        f"</div>"
        + form(
            "book",
            f'<input type="hidden" name="room_id" value="{room["id"]}">'
            f'<div class="calendar-wrapper" id="room-calendar" '
            f'data-status="{cal_json}" data-today="{today_iso}" data-lang="{lang}" '
            f'data-price="{float(room["price"])}" data-bedding-fee="{BEDDING_FEE}">'
            f'<div class="cal-header">'
            f'<button type="button" class="cal-nav" id="cal-prev" aria-label="Previous month">‹</button>'
            f'<strong id="cal-month-label"></strong>'
            f'<button type="button" class="cal-nav" id="cal-next" aria-label="Next month">›</button>'
            f"</div>"
            f'<div class="cal-weekdays" id="cal-weekdays"></div>'
            f'<div class="cal-days" id="cal-days"></div>'
            f'<div class="cal-legend">'
            f'<span><i class="dot free"></i>{esc(t["legend_free"])}</span>'
            f'<span><i class="dot pending"></i>{esc(t["legend_pending"])}</span>'
            f'<span><i class="dot occupied"></i>{esc(t["legend_occupied"])}</span>'
            f"</div>"
            f"</div>"
            f'<div class="date-pair">'
            f'<label>{esc(t["checkin_label"])}<input type="date" name="arrival" id="book-arrival" min="{today_iso}" required></label>'
            f'<label>{esc(t["checkout_label"])}<input type="date" name="departure" id="book-departure" min="{today_iso}" required></label>'
            f"</div>"
            f'<p class="stay-summary" id="stay-summary" data-night="{esc(t["night_singular"])}" data-nights="{esc(t["night_plural"])}" data-prefix="{esc(t["nights_selected"])}"></p>'
            f'<label>{esc(t["guests_count"])}<input type="number" name="guests" id="book-guests" min="1" max="{room["max_guests"]}" value="1" required></label>'
            f'<label class="tag-check bedding-box"><input type="checkbox" name="bedding" value="1" id="book-bedding"><span>{esc(t["bedding_option"])}</span></label>'
            f'<div class="price-box"><span>{esc(t["sum_to_pay"])}:</span> <strong id="total-price-display">0 €</strong></div>'
            f'<label>{esc(t["resident_name_room"])}<input type="text" name="name" id="book-name" maxlength="80" placeholder="{esc(name_ph)}" required></label>'
            f'<label>{esc(t["special_requests"])}<textarea name="notes" id="book-notes" rows="3" maxlength="900" placeholder="{esc(t["special_requests_ph"])}"></textarea></label>'
            f'<button type="submit" id="booking-submit" disabled>{esc(submit_lbl)}</button>',
            extra='id="guest-booking-form"',
        )
        + '</section>' + asset_script("photo.js")
    )
    c.body = body
    c.title = title
    return True


def thanks_page(req, c):
    """Page: path == '/danke'"""
    lang, t, can_manage_guestroom = c.lang, c.t, c.can_manage_guestroom
    title = t["request_recorded"]
    thanks_msg = message_block("booking_thanks", lang, can_manage_guestroom, "/danke")
    body = (
        f"<section>{thanks_msg}"
        f'<p><a href="/gast">{t["back_guest_rooms"]}</a></p></section>'
    )
    c.body = body
    c.title = title
    return True


def book(req, c):
    """Form: /book"""
    data, val, can_manage_guestroom = c.data, c.val, c.can_manage_guestroom
    room_id = int(val("room_id"))
    room = db.execute("SELECT id, max_guests, price FROM rooms WHERE id=?", (room_id,)).fetchone()
    if not room:
        raise ValueError()
    arrival = date.fromisoformat(val("arrival"))
    departure = date.fromisoformat(val("departure"))
    guests = int(val("guests"))
    if arrival < date.today() or departure <= arrival or not 1 <= guests <= room["max_guests"]:
        raise ValueError()
    if room_has_conflict(room_id, arrival, departure):
        raise ValueError("conflict")
    notes = data.get("notes", [""])[0].strip()
    if len(notes) > 1000 or len(notes.split()) > 100:
        raise ValueError()
    bedding = 1 if data.get("bedding", [""])[0] == "1" else 0
    nights = (departure - arrival).days
    total_price = nights * float(room["price"]) + (BEDDING_FEE if bedding else 0)
    booking_status = "approved" if can_manage_guestroom else "pending"
    approved_ts = int(time.time()) if can_manage_guestroom else 0
    db.execute(
        """INSERT INTO bookings(room_id, name, arrival, departure, guests, bedding, total_price, notes, status, approved_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (room_id, val("name", 80), arrival.isoformat(), departure.isoformat(), guests, bedding, total_price, notes, booking_status, approved_ts),
    )
    dest = "/gast" if can_manage_guestroom else "/danke"
    c.dest = dest
    return True


# --- Guest Room Administration (Full Admin Only) ---
def guestroom_admin_action(req, c):
    """Form: /booking-payment"""
    t, data, val, path, can_manage_guestroom = c.t, c.data, c.val, c.path, c.can_manage_guestroom
    if not can_manage_guestroom:
        return req.reply("", 403)
    if path == "/booking-payment":
        booking_id = int(val("id"))
        payment = val("paid")
        if payment not in ("0", "1"):
            raise ValueError()
        updated = db.execute(
            "UPDATE bookings SET paid=? WHERE id=? AND status='approved'",
            (int(payment), booking_id),
        )
        if not updated.rowcount:
            return req.reply(t["no_approved"], 404)
        sort = "latest" if data.get("sort") == ["latest"] else "soonest"
        dest = f"/gast?sort={sort}#booking-{booking_id}"
    elif path == "/approve-booking":
        db.execute("UPDATE bookings SET status='approved', approved_at=? WHERE id=?", (int(time.time()), val("id")))
        dest = "/gast"
    elif path == "/reject-booking":
        db.execute("DELETE FROM bookings WHERE id=?", (val("id"),))
        sort_param = data.get("sort", [""])[0]
        dest = f"/gast?sort={sort_param}" if sort_param in ("soonest", "latest") else "/gast"
    elif path == "/add-room":
        floor = val("floor", 100)
        max_guests = int(val("max_guests"))
        price = float(val("price"))
        if not 1 <= max_guests <= 20 or price < 0:
            raise ValueError()
        photo = base64.b64decode(val("image", 2000000), validate=True)
        if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
            raise ValueError()
        db.execute(
            "INSERT INTO rooms(floor, max_guests, price, image) VALUES (?,?,?,?)",
            (floor, max_guests, price, photo),
        )
        dest = "/gast"
    elif path == "/edit-room":
        room_id = int(val("id"))
        floor = val("floor", 100)
        max_guests = int(val("max_guests"))
        price = float(val("price"))
        if not 1 <= max_guests <= 20 or price < 0:
            raise ValueError()
        raw_img = data.get("image", [""])[0].strip()
        if raw_img:
            photo = base64.b64decode(raw_img, validate=True)
            if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
                raise ValueError()
            db.execute(
                "UPDATE rooms SET floor=?, max_guests=?, price=?, image=? WHERE id=?",
                (floor, max_guests, price, photo, room_id),
            )
        else:
            db.execute(
                "UPDATE rooms SET floor=?, max_guests=?, price=? WHERE id=?",
                (floor, max_guests, price, room_id),
            )
        dest = "/gast"
    elif path == "/remove-room":
        room_id = int(val("id"))
        db.execute("DELETE FROM bookings WHERE room_id=?", (room_id,))
        db.execute("DELETE FROM rooms WHERE id=?", (room_id,))
        dest = "/gast"
    c.dest = dest
    return True
