"""House duties (Hausdienste): who to contact for what.

A contact list where the coordinators of all areas (and other contact people) list themselves.
- Everyone logged in can read it.
- Coordinators (account `dienstleiter`) and admins can add and edit entries. No section PIN is needed.
- Only admins can remove entries and change the intro text at the top.
"""
from ..database import db
from ..layout import button, esc, field, form, message_block, panel


def can_edit(c):
    return c.level in ("admin", "dienstleiter")


def duties_page(req, c):
    """Page: /dienste"""
    t, lang = c.t, c.lang
    title = t["house_duties"]
    body = message_block("duties_intro", lang, c.is_admin, "/dienste")
    confirm_rm = esc(t["remove_duty_confirm"])
    duty_cards = ""
    for r in db.execute("SELECT id, duty, contact FROM duties ORDER BY duty"):
        controls = ""
        if can_edit(c):
            controls += (
                f'<details class="card-edit-drawer"><summary>{esc(t["edit_duty_btn"])}</summary>'
                + form(
                    "duty-edit",
                    f'<input type="hidden" name="id" value="{r["id"]}">'
                    f'<label>{esc(t["duty_label"])}<input type="text" name="duty" maxlength="200" value="{esc(r["duty"])}" required></label>'
                    f'<label>{esc(t["contact_label"])}<input type="text" name="contact" maxlength="200" value="{esc(r["contact"])}" required></label>'
                    + button(t["save_changes"], "btn-sm"),
                    extra='class="edit-room-form"',
                )
                + "</details>"
            )
        if c.is_admin:
            controls += form(
                "remove-duty",
                f'<input type="hidden" name="id" value="{r["id"]}">' + button(t["remove_entry"]),
                extra=f'onsubmit="return confirm(\'{confirm_rm}\')"',
            )
        duty_cards += panel(esc(r["duty"]), f"<p>{esc(r['contact'])}</p>" + controls)
    body += duty_cards or f"<p>{t['no_duties']}</p>"
    if can_edit(c):
        body += panel(
            t["add_duty"],
            form("duty", field(t["duty_label"], "duty") + field(t["contact_label"], "contact") + button(t["save"])),
        )
    c.title, c.body = title, body
    return True


def duty(req, c):
    """Form: /duty (add an entry). Coordinators and admins."""
    if not can_edit(c):
        return req.reply("", 403)
    db.execute("INSERT INTO duties(duty, contact) VALUES (?,?)", (c.val("duty"), c.val("contact")))
    c.dest = "/dienste"
    return True


def duty_edit(req, c):
    """Form: /duty-edit (change an entry). Coordinators and admins."""
    if not can_edit(c):
        return req.reply("", 403)
    db.execute("UPDATE duties SET duty=?, contact=? WHERE id=?", (c.val("duty"), c.val("contact"), int(c.val("id"))))
    c.dest = "/dienste"
    return True


def remove_duty(req, c):
    """Form: /remove-duty. Admins only."""
    if not c.is_admin:
        return req.reply("", 403)
    db.execute("DELETE FROM duties WHERE id=?", (c.val("id"),))
    c.dest = "/dienste"
    return True
