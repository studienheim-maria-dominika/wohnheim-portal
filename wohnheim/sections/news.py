"""Infos & Regeln: announcements, house rules PDFs, polls, sign-up lists and time slots."""
import base64
import json
import secrets
import time
from datetime import date, datetime
from urllib.parse import parse_qs, quote, unquote

from ..database import db
from ..layout import asset_script, button, esc, form, message_block
from ..posts import (
    note_card,
    parse_note_photos,
    parse_poll,
    save_note_photos,
    slot_day_full,
    slot_end,
    slot_is_past,
    slot_rooms_known,
    slots_create,
    slots_delete_for,
    slots_html,
    toggle_upvote,
    upvoted_ids,
)
from ..sections.floors import kd_norm


DOCS_MAX = 10


def pdf_from_form(data):
    raw = data.get("pdf_b64", [""])[0]
    if not raw or len(raw) > 11500000:
        raise ValueError("filename")
    try:
        pdf = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ValueError("filename")
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("filename")
    name = (data.get("filename", [""])[0].strip() or "Dokument.pdf")[:140]
    return name, pdf


def news_page(req, c):
    """Page: path == '/regeln'"""
    parsed, lang, t, is_admin, can_manage_rules_news = c.parsed, c.lang, c.t, c.is_admin, c.can_manage_rules_news
    title = t["rules_card_title"].replace("\u00ad", "")
    ann_rows = list(db.execute("SELECT * FROM announcements ORDER BY pinned DESC, id DESC"))
    votes = upvoted_ids("up-ann", req.voter_id())
    voter = req.voter_id()
    jar = req._cookies()
    room_hint = unquote(jar["slotroom"].value) if "slotroom" in jar else req.my_floor()[1]
    ann_cards = [note_card(a, t, a["id"] in votes, manage=can_manage_rules_news, voter=voter,
                           extra=slots_html(a["id"], t, lang, voter, room_hint, is_admin))
                 for a in ann_rows]

    ann_list_html = (
        f'<div class="ann-list">{"".join(ann_cards)}</div>'
        if ann_cards
        else f"<p>{t['no_announcements']}</p>"
    )

    add_ann_drawer = ""
    if can_manage_rules_news:
        add_ann_drawer = (
            f'<details class="drawer-box">'
            f"<summary>{esc(t['add_announcement_title'])}</summary>"
            f'<div class="drawer-body">'
            + form(
                "add-announcement",
                f'<label>{esc(t["ann_title_label"])}<input type="text" name="title" maxlength="120" required></label>'
                f'<label>{esc(t["ann_body_label"])}<textarea name="body" rows="4" maxlength="2000" required></textarea></label>'
                f'<details class="slot-create"><summary>{esc(t["slot_create"])}</summary>'
                f'<p class="edit-hint">{esc(t["slot_create_hint"])}</p>'
                f'<div class="date-pair"><label>{esc(t["slot_day_n"].format(n=1))}<input type="date" name="slot_day"></label>'
                f'<label>{esc(t["slot_day_n"].format(n=2))}<input type="date" name="slot_day"></label>'
                f'<label>{esc(t["slot_day_n"].format(n=3))}<input type="date" name="slot_day"></label></div>'
                f'<div class="date-pair"><label>{esc(t["slot_from"])}<input type="time" name="slot_from" value="09:00"></label>'
                f'<label>{esc(t["slot_to"])}<input type="time" name="slot_to" value="19:00"></label>'
                f'<label>{esc(t["slot_len"])}<select name="slot_len"><option value="5">5 min</option><option value="10">10 min</option>'
                f'<option value="15">15 min</option></select></label></div></details>'
                f'<label>{esc(t["note_photos_label"])}<input type="file" class="note-photo-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
            f'<div class="note-photo-preview"></div>'
                f'<label>{esc(t["poll_label"])}<textarea name="poll" rows="3" maxlength="800" placeholder="{esc(t["poll_ph"])}"></textarea>'
            f'<small class="edit-hint">{esc(t["poll_hint"])}</small></label>'
            f'<label>{esc(t["su_create_label"])}<input name="signup" maxlength="40" placeholder="{esc(t["su_create_ph"])}">'
            f'<small class="edit-hint">{esc(t["su_create_hint"])}</small></label>'
                f'<label class="tag-check"><input type="checkbox" name="pinned" value="1"><span>{esc(t["ann_pin_label"])}</span></label>'
                + button(t["publish_ann_btn"]),
            )
            + "</div></details>"
        )

    rules_text_html = message_block("house_rules_text", lang, can_manage_rules_news, "/regeln")
    docs = list(db.execute("SELECT id, title, filename FROM docs ORDER BY position, id"))
    doc_links = "".join(
        f'<a class="btn-pdf doc-link" href="/dokument/{d["id"]}" target="_blank" rel="noopener">📄 {esc(d["title"])}</a>' for d in docs)
    manage = ""
    if can_manage_rules_news:
        pdf_fields = ('<input type="hidden" name="filename" class="pdf-name"><input type="hidden" name="pdf_b64" class="pdf-b64">')
        rows = ""
        for i, d in enumerate(docs):
            hid = f'<input type="hidden" name="id" value="{d["id"]}">'
            rows += (f'<li class="doc-admin-row"><div class="doc-admin-main">'
                     + form("doc-rename", hid + f'<input name="title" maxlength="80" value="{esc(d["title"])}" required '
                            f'aria-label="{esc(t["doc_title_label"])}">' + button(t["save"], "btn-secondary btn-sm"), extra='class="doc-rename"')
                     + f'<small>{esc(d["filename"])}</small></div><div class="doc-admin-tools">'
                     + (form("doc-move", hid + '<input type="hidden" name="dir" value="up">' + button("↑", "btn-secondary btn-sm"))
                        if i else "")
                     + (form("doc-move", hid + '<input type="hidden" name="dir" value="down">' + button("↓", "btn-secondary btn-sm"))
                        if i < len(docs) - 1 else "")
                     + form("doc-replace", hid + pdf_fields
                            + f'<label class="btn-secondary btn-sm doc-file-btn">{esc(t["doc_replace"])}'
                            f'<input type="file" class="pdf-file" accept="application/pdf" hidden></label>', extra='class="pdf-upload-form auto"')
                     + form("doc-delete", hid + button(t["remove"], "btn-secondary btn-sm doc-del"),
                            extra=f'onsubmit="return confirm({esc(json.dumps(t["doc_delete_confirm"]))})"')
                     + "</div></li>")
        add = (form("doc-add", f'<label>{esc(t["doc_title_label"])}<input name="title" maxlength="80" required '
                                f'placeholder="{esc(t["doc_title_ph"])}"></label>'
                                f'<label>{esc(t["pdf_upload_label"])}<input type="file" class="pdf-file" accept="application/pdf" required></label>'
                                + pdf_fields + button(t["upload_pdf_btn"], "btn-sm pdf-submit"), extra='class="pdf-upload-form"')
               if len(docs) < DOCS_MAX else f'<p class="edit-hint">{esc(t["doc_full"])}</p>')
        manage = (f'<hr class="drawer-sep"><h3>{esc(t["doc_manage"])} ({len(docs)}/{DOCS_MAX})</h3>'
                  f'<ul class="doc-admin-list">{rows}</ul>{add}')
    docs_open = " open" if parse_qs(parsed.query).get("docs") == ["1"] else ""
    docs_drawer = ((f'<details class="drawer-box" id="docs"{docs_open}><summary>{esc(t["doc_heading"])} ({len(docs)})</summary>'
                    f'<div class="drawer-body"><div class="doc-links">{doc_links}</div>{manage}</div></details>')
                   if (docs or can_manage_rules_news) else "")
    pdf_btn_html = admin_pdf_html = ""

    rules_drawer = (
        f'<details class="drawer-box rules-drawer">'
        f"<summary>{esc(t['house_rules_drawer'])}</summary>"
        f'<div class="drawer-body">{rules_text_html}{pdf_btn_html}{admin_pdf_html}</div>'
        f"</details>"
    ) + docs_drawer

    rules_js = asset_script("photo.js") if can_manage_rules_news else ""
    script_tag = f"{rules_js}" if rules_js else ""

    body = (
        f'<section><h2>{esc(t["announcements_heading"])}</h2>{ann_list_html}</section>'
        f"{add_ann_drawer}{rules_drawer}{script_tag}"
    )
    c.body = body
    c.title = title
    return True


def signup_list_page(req, c):
    """Page: path.startswith('/liste/') and len(path.split('/')) == 4 and path.split('/')[2] in ('mini', 'ann') and path.split('/')[3].isdigit()"""
    path, t = c.path, c.t
    kind, note_id = path.split("/")[2], int(path.split("/")[3])
    note = db.execute(f"SELECT * FROM {'mini_notes' if kind == 'mini' else 'announcements'} WHERE id=?", (note_id,)).fetchone()
    if not note or not note["signup"]:
        return req.reply(t["page_unavailable"], 404)
    title = note["title"] or (note["body"] or "")[:60]
    back = f"/mini/{note['mini_id']}#note-mini-{note_id}" if kind == "mini" else f"/regeln#note-ann-{note_id}"
    entries = list(db.execute("SELECT * FROM signup_entries WHERE kind=? AND note_id=? ORDER BY id", (kind, note_id)))
    trs = "".join(f'<tr><td>{esc(e["name"])}</td><td>{esc(e["answer"])}</td><td></td></tr>' for e in entries)
    body = (f'<p class="no-print"><a href="{back}">{esc(t["su_back"])}</a></p>'
            f'<p class="no-print"><button type="button" class="btn-secondary btn-sm js-print">{esc(t["slot_print"])}</button></p>'
            f'<div class="print-sheet"><h2 class="print-title">{esc(title)}</h2>'
            f'<table class="print-table su-print-table"><thead><tr><th>{esc(t["su_name"])}</th><th>{esc(note["signup"])}</th>'
            f'<th>{esc(t["slot_col_notes"])}</th></tr></thead><tbody>{trs}</tbody></table></div>')
    c.body = body
    c.title = title
    return True


def slot_schedule_page(req, c):
    """Page: path.startswith('/ablauf/') and is_admin and path[8:].removesuffix('.csv').isdigit()"""
    path, lang, t = c.path, c.lang, c.t
    sset = db.execute("SELECT ss.*, a.title AS ann_title FROM slot_sets ss JOIN announcements a ON a.id = ss.ann_id WHERE ss.id=?",
                      (int(path[8:].removesuffix(".csv")),)).fetchone()
    if not sset:
        return req.reply(t["page_unavailable"], 404)
    taken = list(db.execute("SELECT * FROM slots WHERE set_id=? AND room != '' ORDER BY day, start", (sset["id"],)))
    if path.endswith(".csv"):
        lines = ["Tag;Uhrzeit;Zimmer" if lang == "de" else "Day;Time;Room"]
        for r in taken:
            d = date.fromisoformat(r["day"])
            lines.append(f'{slot_day_full(d, lang)};{r["start"]}–{slot_end(r["start"], sset["minutes"])};{r["room"]}')
        data_out = ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")
        req.send_response(200)
        req.send_header("Content-Type", "text/csv; charset=utf-8")
        req.send_header("Content-Disposition", 'attachment; filename="termine.csv"')
        req.send_header("Content-Length", str(len(data_out)))
        req.send_header("Cache-Control", "no-store")
        req.end_headers()
        req.wfile.write(data_out)
        return
    title = t["slot_ablauf"]
    by_day = {}
    for r in taken:
        by_day.setdefault(r["day"], []).append(r)
    screen, printed = "", ""
    for day_iso, rows in by_day.items():
        d = date.fromisoformat(day_iso)
        items = "".join(
            f'<li id="slot-{r["id"]}" class="{"done" if r["done"] else ""}">'
            + form("slot-done", f'<input type="hidden" name="id" value="{r["id"]}">'
                   f'<button class="ablauf-line" aria-pressed="{str(bool(r["done"])).lower()}"><span class="ablauf-time">{r["start"]}</span>'
                   f'<span class="ablauf-room">{esc(r["room"])}</span><span class="ablauf-check">{"✓" if r["done"] else ""}</span></button>')
            + form("slot-free", f'<input type="hidden" name="id" value="{r["id"]}"><input type="hidden" name="next" value="ablauf">'
                   + button(t["slot_free_btn"], "btn-secondary btn-sm"),
                   extra=f'onsubmit="return confirm({esc(json.dumps(t["slot_free_confirm"]))})"')
            + "</li>" for r in rows)
        screen += f'<section class="ablauf-day"><h2>{esc(slot_day_full(d, lang))}</h2><ul class="ablauf-list">{items}</ul></section>'
        trs = "".join(f'<tr><td>{r["start"]}–{slot_end(r["start"], sset["minutes"])}</td><td>{esc(r["room"])}</td><td></td></tr>' for r in rows)
        printed += (f'<div class="print-page"><h2>{esc(sset["ann_title"])} · {esc(slot_day_full(d, lang))}</h2>'
                    f'<table class="print-table"><thead><tr><th>{esc(t["slot_col_time"])}</th><th>{esc(t["slot_col_room"])}</th>'
                    f'<th>{esc(t["slot_col_notes"])}</th></tr></thead><tbody>{trs}</tbody></table></div>')
    known = slot_rooms_known()
    booked = {kd_norm(r["room"]) for r in taken}
    missing = [n for k, n in sorted(known.items()) if k not in booked]
    missing_html = (f'<div class="msg-banner ablauf-missing"><strong>{esc(t["slot_missing"])}</strong> {esc(", ".join(missing))}</div>'
                    if 0 < len(missing) <= 5 else "")
    body = (f'<p class="no-print"><a href="/regeln#note-ann-{sset["ann_id"]}">{esc(t["slot_back"])}</a></p>'
            f'<p class="no-print ablauf-sub">{esc(sset["ann_title"])} · {len(taken)} {esc(t["slot_count"])}</p>'
            f'<div class="no-print admin-btn-row"><button type="button" class="btn-secondary btn-sm js-print">{esc(t["slot_print"])}</button>'
            f'<a class="btn-secondary btn-sm" href="/ablauf/{sset["id"]}.csv">{esc(t["slot_excel"])}</a></div>'
            f'<p class="no-print edit-hint">{esc(t["slot_done_hint"])}</p>{missing_html}'
            f'<div class="no-print">{screen or "<p class=kd-empty>" + esc(t["slot_none_taken"]) + "</p>"}</div>'
            f'<div class="print-only">{printed}</div>')
    c.body = body
    c.title = title
    return True


def poll_vote(req, c):
    """Form: /poll-vote"""
    data, val, new_voter = c.data, c.val, c.new_voter
    kind = val("kind", 4)
    n_id = int(val("id"))
    opt = int(data.get("opt", [""])[0])
    if kind == "mini":
        row = db.execute("SELECT poll, mini_id FROM mini_notes WHERE id=?", (n_id,)).fetchone()
        dest = f"/mini/{row['mini_id']}#note-mini-{n_id}" if row else "/aktivitaeten"
    elif kind == "ann":
        row = db.execute("SELECT poll FROM announcements WHERE id=?", (n_id,)).fetchone()
        dest = f"/regeln#note-ann-{n_id}"
    else:
        raise ValueError()
    if not row or not (0 <= opt < len(json.loads(row["poll"] or "[]"))):
        raise ValueError()
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    key = (kind, n_id, opt, voter)
    if db.execute("SELECT 1 FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key).fetchone():
        db.execute("DELETE FROM poll_votes WHERE kind=? AND note_id=? AND opt=? AND voter=?", key)
    else:
        db.execute("INSERT INTO poll_votes(kind, note_id, opt, voter) VALUES (?,?,?,?)", key)
    c.new_voter = new_voter
    c.dest = dest
    return True


def document_action(req, c):
    """Form: /doc-add"""
    data, val, path, is_admin = c.data, c.val, c.path, c.is_admin
    if not is_admin:
        return req.reply("", 403)
    now = int(time.time())
    if path == "/doc-add":
        if db.execute("SELECT COUNT(*) FROM docs").fetchone()[0] >= DOCS_MAX:
            raise ValueError("filename")
        title_v = val("title", 80)
        fname, pdf = pdf_from_form(data)
        pos = (db.execute("SELECT COALESCE(MAX(position), 0) FROM docs").fetchone()[0] or 0) + 1
        db.execute("INSERT INTO docs(title, filename, data, position, updated_at) VALUES (?,?,?,?,?)",
                   (title_v, fname, pdf, pos, now))
    else:
        doc_id = int(val("id"))
        if path == "/doc-replace":
            fname, pdf = pdf_from_form(data)
            db.execute("UPDATE docs SET filename=?, data=?, updated_at=? WHERE id=?", (fname, pdf, now, doc_id))
        elif path == "/doc-rename":
            db.execute("UPDATE docs SET title=? WHERE id=?", (val("title", 80), doc_id))
        elif path == "/doc-delete":
            db.execute("DELETE FROM docs WHERE id=?", (doc_id,))
        else:
            order = [r[0] for r in db.execute("SELECT id FROM docs ORDER BY position, id")]
            if doc_id in order:
                i = order.index(doc_id)
                j = i - 1 if data.get("dir", [""])[0] == "up" else i + 1
                if 0 <= j < len(order):
                    order[i], order[j] = order[j], order[i]
                for pos, d_id in enumerate(order, 1):
                    db.execute("UPDATE docs SET position=? WHERE id=?", (pos, d_id))
    dest = "/regeln?docs=1#docs"
    c.dest = dest
    return True


def signup_action(req, c):
    """Form: /signup-save"""
    data, val, path, new_voter = c.data, c.val, c.path, c.new_voter
    kind = val("kind", 4)
    note_id = int(val("note_id"))
    if kind == "mini":
        note = db.execute("SELECT mini_id, signup FROM mini_notes WHERE id=?", (note_id,)).fetchone()
        dest = f"/mini/{note['mini_id']}#note-mini-{note_id}" if note else "/"
    elif kind == "ann":
        note = db.execute("SELECT signup FROM announcements WHERE id=?", (note_id,)).fetchone()
        dest = f"/regeln#note-ann-{note_id}"
    else:
        raise ValueError()
    if not note or not note["signup"]:
        raise ValueError()
    entry_id = data.get("id", [""])[0]
    if path == "/signup-delete":
        db.execute("DELETE FROM signup_entries WHERE id=? AND kind=? AND note_id=?", (int(entry_id), kind, note_id))
    else:
        name = val("name", 40)
        answer = data.get("answer", [""])[0].strip()[:120]
        if entry_id:
            db.execute("UPDATE signup_entries SET name=?, answer=? WHERE id=? AND kind=? AND note_id=?",
                       (name, answer, int(entry_id), kind, note_id))
        else:
            if db.execute("SELECT COUNT(*) FROM signup_entries WHERE kind=? AND note_id=?", (kind, note_id)).fetchone()[0] >= 200:
                raise ValueError()
            voter = req.voter_id()
            if not voter:
                voter = new_voter = secrets.token_urlsafe(18)
            db.execute("INSERT INTO signup_entries(kind, note_id, name, answer, owner, created_at) VALUES (?,?,?,?,?,?)",
                       (kind, note_id, name, answer, voter, int(time.time())))
    c.new_voter = new_voter
    c.dest = dest
    return True


def slot_action(req, c):
    """Form: /slot-take"""
    data, val, path, is_admin, new_voter, extra_cookies = c.data, c.val, c.path, c.is_admin, c.new_voter, c.extra_cookies
    slot_id = int(val("id"))
    row = db.execute("SELECT s.*, ss.ann_id, ss.minutes FROM slots s JOIN slot_sets ss ON s.set_id = ss.id WHERE s.id=?",
                     (slot_id,)).fetchone()
    if not row:
        raise ValueError()
    dest = f"/regeln#note-ann-{row['ann_id']}"
    voter = req.voter_id()
    if path == "/slot-take":
        room = " ".join(data.get("room", [""])[0].split())
        if not room or len(room) > 12:
            raise ValueError("slot_room_missing")
        if slot_is_past(row["day"], row["start"], row["minutes"], datetime.now()):
            raise ValueError("slot_taken")
        if not voter:
            voter = new_voter = secrets.token_urlsafe(18)
        if row["room"] and row["owner"] != voter:
            raise ValueError("slot_taken")
        for other in db.execute("SELECT * FROM slots WHERE set_id=? AND room != '' AND id != ?", (row["set_id"], slot_id)):
            if kd_norm(other["room"]) == kd_norm(room) and other["owner"] != voter:
                raise ValueError("slot_room")
        # one slot per phone and room: taking another one moves it
        db.execute("UPDATE slots SET room='', owner='', done=0 WHERE set_id=? AND owner=? AND id != ?", (row["set_id"], voter, slot_id))
        db.execute("UPDATE slots SET room=?, owner=?, done=0 WHERE id=?", (room, voter, slot_id))
        extra_cookies.append(f"slotroom={quote(room, safe='')}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
    elif path == "/slot-free":
        if not (is_admin or (voter and row["owner"] == voter)
                or kd_norm(data.get("room", [""])[0]) == kd_norm(row["room"])):
            raise ValueError("slot_room_wrong")
        db.execute("UPDATE slots SET room='', owner='', done=0 WHERE id=?", (slot_id,))
        if is_admin and data.get("next", [""])[0] == "ablauf":
            dest = f"/ablauf/{row['set_id']}"
    else:
        if not is_admin:
            return req.reply("", 403)
        db.execute("UPDATE slots SET done = 1 - done WHERE id=?", (slot_id,))
        dest = f"/ablauf/{row['set_id']}#slot-{slot_id}"
    c.new_voter = new_voter
    c.dest = dest
    return True


# --- Rules & News Administration (Full Admin Only) ---
def announcement_vote(req, c):
    """Form: /announcement-vote"""
    val, new_voter = c.val, c.new_voter
    key = int(val("id"))
    if not db.execute("SELECT 1 FROM announcements WHERE id=?", (key,)).fetchone():
        raise ValueError()
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    delta = toggle_upvote("up-ann", key, voter)
    db.execute("UPDATE announcements SET votes=MAX(0,votes+?) WHERE id=?", (delta, key))
    dest = f"/regeln#note-ann-{key}"
    c.new_voter = new_voter
    c.dest = dest
    return True


def announcement_admin_action(req, c):
    """Form: /announcement-edit"""
    data, val, path, can_manage_rules_news = c.data, c.val, c.path, c.can_manage_rules_news
    if not can_manage_rules_news:
        return req.reply("", 403)
    if path == "/announcement-edit":
        db.execute("UPDATE announcements SET title=?,body=? WHERE id=?",
                   (val("title", 120), val("body", 2000), int(val("id"))))
        dest = "/regeln"
    elif path == "/add-announcement":
        a_title = val("title", 120)
        a_photos = parse_note_photos(data)
        a_body = data.get("body", [""])[0].strip()
        if len(a_body) > 2000 or not (a_body or a_photos):
            raise ValueError("body")
        a_pin = 1 if data.get("pinned", ["0"])[0] == "1" else 0
        cur = db.execute(
            "INSERT INTO announcements(title, body, pinned, created_at, poll, signup) VALUES (?,?,?,?,?,?)",
            (a_title, a_body, a_pin, int(time.time()), parse_poll(data.get("poll", [""])[0]),
             data.get("signup", [""])[0].strip()[:40]),
        )
        save_note_photos("ann", cur.lastrowid, a_photos)
        slots_create(cur.lastrowid, data)
        dest = "/regeln"
    elif path == "/toggle-pin-announcement":
        a_id = int(val("id"))
        db.execute("UPDATE announcements SET pinned = CASE WHEN pinned=1 THEN 0 ELSE 1 END WHERE id=?", (a_id,))
        dest = "/regeln"
    elif path == "/remove-announcement":
        db.execute("DELETE FROM announcements WHERE id=?", (int(val("id")),))
        db.execute("DELETE FROM poll_votes WHERE kind IN ('ann','up-ann') AND note_id=?", (int(val("id")),))
        db.execute("DELETE FROM note_photos WHERE kind='ann' AND note_id=?", (int(val("id")),))
        slots_delete_for(int(val("id")))
        db.execute("DELETE FROM signup_entries WHERE kind='ann' AND note_id=?", (int(val("id")),))
        dest = "/regeln"
    elif path == "/upload-rules-pdf":
        fname = val("filename", 140)
        pdf_bytes = base64.b64decode(val("pdf_b64", 11500000), validate=True)
        if not pdf_bytes.startswith(b"%PDF-"):
            raise ValueError()
        db.execute(
            "INSERT OR REPLACE INTO documents(key, filename, data, updated_at) VALUES ('house_rules', ?, ?, ?)",
            (fname, pdf_bytes, int(time.time())),
        )
        dest = "/regeln"
    elif path == "/remove-rules-pdf":
        db.execute("DELETE FROM documents WHERE key='house_rules'")
        dest = "/regeln"
    c.dest = dest
    return True
