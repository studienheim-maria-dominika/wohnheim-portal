"""House duties (Hausdienste): who to contact for what."""
from ..database import db
from ..layout import button, esc, field, form, message_block, panel


def duties_page(req, c):
    """Page: path == '/dienste'"""
    lang, t, can_duties = c.lang, c.t, c.can_duties
    title = t["house_duties"]
    body = message_block("duties_intro", lang, can_duties, "/dienste")
    duty_cards = ""
    for r in db.execute("SELECT * FROM duties ORDER BY duty"):
        controls = (
            form("remove-duty", f'<input type="hidden" name="id" value="{r[0]}">' + button(t["remove_entry"]))
            if can_duties
            else ""
        )
        duty_cards += panel(esc(r[1]), f"<p>{esc(r[2])}</p>" + controls)
    body += duty_cards or f"<p>{t['no_duties']}</p>"
    if can_duties:
        body += panel(
            t["add_duty"],
            form("duty", field(t["duty_label"], "duty") + field(t["contact_label"], "contact") + button(t["save"])),
        )
    c.body = body
    c.title = title
    return True


def remove_duty(req, c):
    """Form: /remove-duty. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    db.execute("DELETE FROM duties WHERE id=?", (val("id"),))
    dest = "/dienste"
    c.dest = dest
    return True


def duty(req, c):
    """Form: /duty. Needs the section PIN (or admin), like all coordinator tools."""
    val, path, level, path_section = c.val, c.path, c.level, c.path_section
    if not req.section_ok(path_section[path], level):
        return req.reply("", 403)
    db.execute("INSERT INTO duties(duty,contact) VALUES (?,?)", (val("duty"), val("contact")))
    dest = "/dienste"
    c.dest = dest
    return True
