"""Exchange shelf (Tauschschrank): items, tags, taken / put back."""
import base64
import re
import time
from urllib.parse import parse_qs

from ..config import TAKEN_GRACE_SECS
from ..database import db, get_shelf_max_days, get_tags_map
from ..layout import asset_script, button, esc, field, form, message_block


def tag_label(key, lang, tags_map):
    pair = tags_map.get(key)
    if not pair:
        return key
    return pair[1] if lang == "de" else pair[0]


def parse_tags(raw, tags_map):
    return [k for k in (raw or "").split(",") if k in tags_map]


def tag_pills_html(raw, lang, tags_map):
    keys = parse_tags(raw, tags_map)
    if not keys:
        return ""
    return '<div class="tag-list">' + "".join(
        f'<span class="tag-pill">{esc(tag_label(k, lang, tags_map))}</span>' for k in keys
    ) + "</div>"


def purge_taken_items():
    """Items marked as taken stay recoverable for 15 minutes, then they are removed for good."""
    db.execute("DELETE FROM items WHERE taken_at > 0 AND taken_at < ?", (int(time.time()) - TAKEN_GRACE_SECS,))


def taken_items_html(t):
    now = int(time.time())
    rows = list(db.execute("SELECT id, title, taken_at FROM items WHERE taken_at > ? ORDER BY taken_at DESC",
                           (now - TAKEN_GRACE_SECS,)))
    if not rows:
        return ""
    out = ""
    for r in rows:
        left = max(1, -(-(r["taken_at"] + TAKEN_GRACE_SECS - now) // 60))
        when = t["taken_left"].format(mins=left)
        out += (
            f'<li><img src="/foto/{r["id"]}?t=1" alt="" loading="lazy" decoding="async">'
            f'<span class="taken-title"><strong>{esc(r["title"])}</strong><span class="taken-when">{esc(when)}</span></span>'
            + form("restore-item", f'<input type="hidden" name="id" value="{r["id"]}">' + button(esc(t["put_back_btn"]), "btn-secondary btn-sm"))
            + "</li>"
        )
    return (
        f'<details class="drawer-box taken-box"><summary>{esc(t["recent_taken_title"].format(n=len(rows)))}</summary>'
        f'<div class="drawer-body"><p>{esc(t["recent_taken_hint"])}</p><ul class="taken-list">{out}</ul></div></details>'
    )


def shelf_page(req, c):
    """Page: path == '/objekte'"""
    parsed, lang, t, can_shelf = c.parsed, c.lang, c.t, c.can_shelf
    title = t["shelf"]
    tags_map = get_tags_map()
    max_days = get_shelf_max_days()
    qs = parse_qs(parsed.query)
    selected_tags = [k for k in qs.get("tag", []) if k in tags_map]
    now = int(time.time())

    with db:
        purge_taken_items()
    intro_html = message_block("shelf_intro", lang, can_shelf, "/objekte")

    filter_checks = "".join(
        f'<label class="tag-check"><input type="checkbox" name="tag" value="{esc(k)}"'
        f'{" checked" if k in selected_tags else ""}><span>{esc(label_pair[1] if lang == "de" else label_pair[0])}</span></label>'
        for k, label_pair in tags_map.items()
    )
    filter_label = f"{t['filter_active']} ({len(selected_tags)})" if selected_tags else t["filter_btn"]
    filter_open = " open" if selected_tags else ""
    filter_ui = (
        f'<details class="filter-box"{filter_open}>'
        f"<summary>{esc(filter_label)}</summary>"
        f'<form method="get" action="/objekte" class="filter-form">'
        f'<div class="tag-grid">{filter_checks}</div>'
        f'<div class="filter-actions">'
        f'<button type="submit">{t["apply_filter"]}</button>'
        f'<a class="btn-secondary" href="/objekte">{t["show_all"]}</a>'
        f"</div></form></details>"
    )

    all_rows = list(db.execute("SELECT id, title, tags, created_at FROM items WHERE taken_at = 0 ORDER BY id DESC"))
    if selected_tags:
        rows = [r for r in all_rows if any(tg in selected_tags for tg in parse_tags(r["tags"], tags_map))]
    else:
        rows = all_rows

    cards_html = []
    for r in rows:
        age_days = max(0, (now - (r["created_at"] or now)) // 86400)
        is_overdue = can_shelf and age_days >= max_days
        overdue_cls = " overdue" if is_overdue else ""
        cards_html.append(
            f'<a class="item-card{overdue_cls}" href="/objekte/{r["id"]}">'
            f'<img src="/foto/{r["id"]}?t=1" alt="{esc(r["title"])}" loading="lazy" decoding="async">'
            f'<div class="item-card-body">'
            f'<h3>{esc(r["title"])}</h3>'
            f"</div></a>"
        )

    gallery_html = '<div class="gallery-grid">' + "".join(cards_html) + "</div>" if cards_html else ""
    if not rows:
        empty_msg = t["no_filtered_items"] if selected_tags and all_rows else t["no_items"]
        gallery_html = f"<p>{empty_msg}</p>"

    upload_checks = "".join(
        f'<label class="tag-check"><input type="checkbox" name="tags" value="{esc(k)}">'
        f"<span>{esc(label_pair[1] if lang == 'de' else label_pair[0])}</span></label>"
        for k, label_pair in tags_map.items()
    )
    upload_hint_html = message_block("post_item_hint", lang, can_shelf, "/objekte")
    upload_drawer = (
        f'<details class="drawer-box">'
        f"<summary>{esc(t['post_item'])}</summary>"
        f'<div class="drawer-body">'
        f"{upload_hint_html}"
        + form(
            "item",
            f'<label>{t["photo_label"]}<input id="photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>'
            + field(t["item_title"], "title", extra='maxlength="120"')
            + f'<label>{t["item_desc"]}<textarea name="description" rows="3" maxlength="900" placeholder="{esc(t["item_desc_ph"])}"></textarea></label>'
            + f'<div class="tag-fieldset"><span class="field-title">{t["select_tags"]}</span>'
            + f'<details class="tag-menu" id="tag-menu"><summary id="tag-menu-label" data-placeholder="{esc(t["choose_tags_menu"])}">{esc(t["choose_tags_menu"])}</summary>'
            + f'<div class="tag-menu-panel"><div class="tag-grid">{upload_checks}</div></div></details></div>'
            + '<input type="hidden" name="image" id="image"><input type="hidden" name="thumb" id="thumb">'
            + f'<button type="submit" id="post-submit" disabled>{t["publish"]}</button>',
            extra='id="shelf-upload-form"',
        )
        + "</div></details>"
    )

    admin_shelf_drawer = ""
    if can_shelf:
        confirm_rm_tag = esc(t["remove_tag_confirm"])
        tag_rows_html = "".join(
            f'<div class="tag-admin-row">'
            f"<span><strong>{esc(en_v)}</strong> / {esc(de_v)}</span>"
            + form(
                "remove-tag",
                f'<input type="hidden" name="key" value="{esc(k)}">' + button(t["remove"], "btn-reject btn-sm"),
                extra=f'onsubmit="return confirm(\'{confirm_rm_tag}\')"',
            )
            + "</div>"
            for k, (en_v, de_v) in tags_map.items()
        )
        admin_shelf_drawer = (
            f'<details class="drawer-box">'
            f"<summary>{esc(t['manage_shelf_admin'])}</summary>"
            f'<div class="drawer-body">'
            + form(
                "save-setting",
                f'<input type="hidden" name="key" value="shelf_max_days">'
                f'<input type="hidden" name="next" value="/objekte">'
                f'<label>{esc(t["shelf_days_label"])}<input type="number" name="en" min="1" max="3650" value="{max_days}" required></label>'
                + button(t["save"]),
            )
            + f'<hr class="drawer-sep"><h3>{esc(t["add_tag_title"])}</h3>'
            + form(
                "add-tag",
                field(t["tag_en_label"], "en", extra='maxlength="50"')
                + field(t["tag_de_label"], "de", extra='maxlength="50"')
                + button(t["add_tag_btn"]),
            )
            + f'<hr class="drawer-sep"><h3>{esc(t["existing_tags_title"])}</h3>'
            + f'<div class="tag-admin-list">{tag_rows_html}</div>'
            + "</div></details>"
        )

    shelf_js = asset_script("photo.js")
    body = f'{intro_html}{filter_ui}{gallery_html}{upload_drawer}{taken_items_html(t)}{admin_shelf_drawer}{shelf_js}'
    c.body = body
    c.title = title
    return True


def item_page(req, c):
    """Page: path.startswith('/objekte/') and path[9:].isdigit()"""
    path, lang, t, can_shelf = c.path, c.lang, c.t, c.can_shelf
    item_id = int(path[9:])
    purge_taken_items()
    row = db.execute("SELECT id, title, description, tags, created_at, taken_at FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        return req.reply(t["page_unavailable"], 404)
    tags_map = get_tags_map()
    max_days = get_shelf_max_days()
    title = row["title"]
    now = int(time.time())
    age_days = max(0, (now - (row["created_at"] or now)) // 86400)
    age_text = t["posted_today"] if age_days == 0 else t["posted_days"].format(days=age_days)
    is_overdue = age_days >= max_days
    overdue_cls = " overdue" if (can_shelf and is_overdue) else ""
    badge_lbl = t["overdue_badge"].format(days=max_days)
    overdue_tag = f'<span class="overdue-badge">{esc(badge_lbl)}</span>' if (can_shelf and is_overdue) else ""
    confirm_msg = esc(t["taken_confirm"])
    if row["taken_at"]:
        item_action = (
            f'<p class="msg-banner">{esc(t["taken_notice"])}</p>'
            + form("restore-item", f'<input type="hidden" name="id" value="{row["id"]}">' + button(esc(t["put_back_btn"])))
        )
    else:
        item_action = form(
            "take-item",
            f'<input type="hidden" name="id" value="{row["id"]}">' + button(t["taken_btn"], "btn-taken"),
            extra=f'onsubmit="return confirm(\'{confirm_msg}\')"',
        )

    body = (
        f'<p><a href="/objekte">{t["back_shelf"]}</a></p>'
        f'<section class="detail-card{overdue_cls}">'
        f'<img class="detail-photo" src="/foto/{row["id"]}" alt="{esc(row["title"])}">'
        f"{overdue_tag}"
        f'<p class="item-meta">{esc(age_text)}</p>'
        f'{tag_pills_html(row["tags"], lang, tags_map)}'
        + (f'<p class="item-desc">{esc(row["description"])}</p>' if (row["description"] or "").strip() else "")
        + item_action
        + "</section>"
    )
    c.body = body
    c.title = title
    return True


def item(req, c):
    """Form: /item"""
    data, val = c.data, c.val
    tags_map = get_tags_map()
    item_title = val("title", 120)
    desc = data.get("description", [""])[0].strip()
    if len(desc) > 1000 or len(desc.split()) > 100:
        raise ValueError()
    chosen_tags = [k for k in data.get("tags", []) if k in tags_map]
    if not chosen_tags:
        raise ValueError()
    photo = base64.b64decode(val("image", 2000000), validate=True)
    if not photo.startswith(b"\xff\xd8\xff") or not photo.endswith(b"\xff\xd9"):
        raise ValueError()
    thumb = None
    thumb_raw = data.get("thumb", [""])[0].strip()
    if thumb_raw and len(thumb_raw) <= 400000:
        thumb = base64.b64decode(thumb_raw, validate=True)
        if not (thumb.startswith(b"\xff\xd8\xff") and thumb.endswith(b"\xff\xd9")):
            thumb = None
    db.execute(
        "INSERT INTO items(title,image,thumb,description,tags,created_at) VALUES (?,?,?,?,?,?)",
        (item_title, photo, thumb, desc, ",".join(dict.fromkeys(chosen_tags)), int(time.time())),
    )
    dest = "/objekte"
    c.dest = dest
    return True


def take_item(req, c):
    """Form: /take-item"""
    val = c.val
    db.execute("UPDATE items SET taken_at=? WHERE id=? AND taken_at=0", (int(time.time()), val("id")))
    dest = "/objekte"
    c.dest = dest
    return True


def restore_item(req, c):
    """Form: /restore-item"""
    val = c.val
    db.execute("UPDATE items SET taken_at=0 WHERE id=? AND taken_at > ?",
               (val("id"), int(time.time()) - TAKEN_GRACE_SECS))
    dest = "/objekte"
    c.dest = dest
    return True


# --- General Management Sectors (Admin + Dienstleiter) ---
def add_tag(req, c):
    """Form: /add-tag. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    en_label = val("en", 50)
    de_label = val("de", 50)
    base_slug = re.sub(r"[^a-z0-9]+", "-", en_label.lower()).strip("-") or "tag"
    slug = base_slug
    idx = 2
    while db.execute("SELECT 1 FROM tags WHERE key=?", (slug,)).fetchone():
        slug = f"{base_slug}-{idx}"
        idx += 1
    db.execute("INSERT INTO tags(key, en, de) VALUES (?,?,?)", (slug, en_label, de_label))
    dest = "/objekte"
    c.dest = dest
    return True


def remove_tag(req, c):
    """Form: /remove-tag. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    db.execute("DELETE FROM tags WHERE key=?", (val("key", 60),))
    dest = "/objekte"
    c.dest = dest
    return True
