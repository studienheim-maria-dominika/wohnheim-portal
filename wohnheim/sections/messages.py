"""Anonymous messages to the administration (Nachricht an die Verwaltung)."""
import hashlib
import json
import secrets
import time
from datetime import date, datetime
from urllib.parse import parse_qs

from ..database import db
from ..layout import button, esc, form, linkify, message_block
from ..posts import note_photos_html, parse_note_photos, save_note_photos


ANON_PER_DAY = 5          # messages one phone (and one internet address) may send per day


ANON_READ_KEEP = 86400   # "Gelesen" is only a safety net: 1 day


ANON_TODO_KEEP = 90 * 86400


def anon_purge():
    """Read messages disappear after 1 day, to-do items after 3 months (with their photos)."""
    now = int(time.time())
    old = [r[0] for r in db.execute(
        "SELECT id FROM anon_msgs WHERE (status='read' AND status_at < ?) OR (status='todo' AND status_at < ?)",
        (now - ANON_READ_KEEP, now - ANON_TODO_KEEP))]
    for i in old:
        anon_delete(i)


def anon_delete(msg_id):
    db.execute("DELETE FROM note_photos WHERE kind='msg' AND note_id=?", (msg_id,))
    db.execute("DELETE FROM anon_msgs WHERE id=?", (msg_id,))


def anon_rate_ok(keys):
    """Daily limit per phone / internet address. Stored as one-way hashes, never linked to a message."""
    day = date.today().isoformat()
    db.execute("DELETE FROM anon_rate WHERE day < ?", (day,))
    hashed = [hashlib.sha256((day + ":" + k).encode()).hexdigest() for k in keys if k]
    for h in hashed:
        row = db.execute("SELECT n FROM anon_rate WHERE day=? AND key=?", (day, h)).fetchone()
        if row and row["n"] >= ANON_PER_DAY:
            return False
    for h in hashed:
        db.execute("INSERT INTO anon_rate(day, key, n) VALUES (?,?,1) ON CONFLICT(day, key) DO UPDATE SET n = n + 1", (day, h))
    return True


def message_page(req, c):
    """Page: path == '/nachricht'"""
    parsed, t, lang = c.parsed, c.t, c.lang
    title = t["msg_title"]
    if parse_qs(parsed.query).get("gesendet") == ["1"]:
        body = (f'<section class="msg-sent"><h2>{esc(t["msg_sent_title"])}</h2>{message_block("msg_sent_text", lang, False, "/nachricht")}'
                f'<p><a href="/nachricht">{esc(t["msg_another"])}</a> · <a href="/">{esc(t["back_overview"])}</a></p></section>')
    else:
        body = (message_block("msg_intro", lang, False, "/nachricht", "editable-msg msg-intro")
                + "<section>" + form(
                    "anon-send",
                    f'<label>{esc(t["msg_text_label"])}<textarea name="body" rows="6" maxlength="3000" required '
                    f'placeholder="{esc(t["msg_text_ph"])}"></textarea></label>'
                    f'<label>{esc(t["note_photos_label"])}<input type="file" class="note-photo-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
                    f'<div class="note-photo-preview"></div>' + button(t["msg_send"]))
                + "</section>")
    c.body = body
    c.title = title
    return True


def inbox_page(req, c):
    """Page: /nachricht for admins: the inbox (Neu / To-do / Gelesen)."""
    parsed, t, lang = c.parsed, c.t, c.lang
    title = t["msg_inbox"]
    with db:
        anon_purge()
    folder = parse_qs(parsed.query).get("f", ["new"])[0]
    if folder not in ("new", "todo", "read"):
        folder = "new"
    counts = {k: db.execute("SELECT COUNT(*) FROM anon_msgs WHERE status=?", (k,)).fetchone()[0] for k in ("new", "todo", "read")}
    tabs = "".join(
        f'<a class="sort-pill{" active" if k == folder else ""}" href="/nachricht?f={k}">{esc(t["msg_f_" + k])} ({counts[k]})</a>'
        for k in ("new", "todo", "read"))
    order = "created_at DESC" if folder != "read" else "status_at DESC"
    cards = ""
    for m in db.execute(f"SELECT * FROM anon_msgs WHERE status=? ORDER BY {order}", (folder,)):
        hidden = f'<input type="hidden" name="id" value="{m["id"]}"><input type="hidden" name="f" value="{folder}">'
        act = lambda a, label, cls="btn-secondary btn-sm", extra="": form(
            "anon-status", hidden + f'<input type="hidden" name="action" value="{a}">' + button(esc(label), cls), extra=extra)
        if folder == "new":
            buttons = act("todo", t["msg_to_todo"], "btn-sm") + act("read", t["msg_to_read"])
        elif folder == "todo":
            buttons = act("done", t["msg_done"], "btn-sm btn-approve")
        else:
            buttons = act("todo", t["msg_to_todo"], "btn-sm")
        buttons += act("delete", t["remove"], "btn-secondary btn-sm msg-del",
                       f'onsubmit="return confirm({esc(json.dumps(t["msg_delete_confirm"]))})"')
        when = datetime.fromtimestamp(m["created_at"]).strftime("%d.%m.%Y")
        cards += (f'<article class="ann-card msg-card"><div class="ann-meta"><small>{when}</small></div>'
                  + (f'<p class="ann-body">{linkify(m["body"])}</p>' if m["body"] else "")
                  + note_photos_html("msg", m["id"]) + f'<div class="msg-actions">{buttons}</div></article>')
    hint = {"new": "", "todo": t["msg_todo_hint"], "read": t["msg_read_hint"]}[folder]
    body = (f'<div class="booking-sort-bar">{tabs}</div>'
            + (f'<p class="edit-hint">{esc(hint)}</p>' if hint else "")
            + (f'<div class="ann-list">{cards}</div>' if cards else f'<p class="kd-empty">{esc(t["msg_empty"])}</p>')
            # Admins see the inbox instead of the send page, so the texts residents see there are edited here.
            + f'<details class="drawer-box msg-texts"><summary>{esc(t["msg_texts_title"])}</summary><div class="drawer-body">'
            f'<h3>{esc(t["msg_texts_before"])}</h3>'
            + message_block("msg_intro", lang, True, "/nachricht", "editable-msg msg-intro")
            + f'<h3>{esc(t["msg_texts_after"])}</h3>'
            + message_block("msg_sent_text", lang, True, "/nachricht") + "</div></details>")
    c.body = body
    c.title = title
    return True


def anon_send(req, c):
    """Form: /anon-send"""
    data, new_voter = c.data, c.new_voter
    photos = parse_note_photos(data)
    text = data.get("body", [""])[0].strip()
    if len(text) > 3000 or not (text or photos):
        raise ValueError("body")
    voter = req.voter_id()
    if not voter:
        voter = new_voter = secrets.token_urlsafe(18)
    if not anon_rate_ok([voter, req.client_ip()]):
        raise ValueError("msg_limit")
    now = int(time.time())
    cur = db.execute("INSERT INTO anon_msgs(body, status, created_at, status_at) VALUES (?, 'new', ?, ?)", (text, now, now))
    save_note_photos("msg", cur.lastrowid, photos)
    dest = "/nachricht?gesendet=1"
    c.new_voter = new_voter
    c.dest = dest
    return True


def anon_status(req, c):
    """Form: /anon-status"""
    data, val, is_admin = c.data, c.val, c.is_admin
    if not is_admin:
        return req.reply("", 403)
    msg_id = int(val("id"))
    action = val("action", 10)
    if action in ("done", "delete"):
        anon_delete(msg_id)
    elif action in ("todo", "read"):
        db.execute("UPDATE anon_msgs SET status=?, status_at=? WHERE id=?", (action, int(time.time()), msg_id))
    else:
        raise ValueError()
    folder = data.get("f", ["new"])[0]
    dest = f"/nachricht?f={folder if folder in ('new', 'todo', 'read') else 'new'}"
    c.dest = dest
    return True
