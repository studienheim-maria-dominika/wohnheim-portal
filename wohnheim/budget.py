"""The cash book (budget tracker) used by mini-activities and by each floor's cash box."""
import json
import re
import time
from datetime import date

from .database import db
from .layout import button, esc, fmt_date, fmt_money, form, message_block


LOG_UNDO_SECS = 30 * 60          # an expense entry can be deleted for 30 minutes after saving it
LOG_KEEP_SECS = 365 * 86400      # after 1 year it is removed automatically (the balance stays the same)


def log_day(raw):
    """The date typed into an entry as (year, month, day) for sorting; accepts 29/11/2026, 29.11.2026 and 2026-11-29."""
    nums = [int(x) for x in re.findall(r"\d+", raw or "")]
    if len(nums) >= 3:
        if nums[0] > 31:
            return (nums[0], nums[1], nums[2])
        year = nums[2] + 2000 if nums[2] < 100 else nums[2]
        return (year, nums[1], nums[0])
    return (0, 0, 0)


def purge_old_logs(mini_id):
    """Remove entries older than 1 year. Their amounts move into the carry-over, so the balance does not change."""
    cutoff = int(time.time()) - LOG_KEEP_SECS
    old = list(db.execute("SELECT id, took_out, put_back FROM mini_logs WHERE mini_id=? AND created_at > 0 AND created_at < ?",
                          (mini_id, cutoff)))
    if not old:
        return
    change = round(sum(float(r["put_back"] or 0) - float(r["took_out"] or 0) for r in old), 2)
    with db:
        db.execute("UPDATE mini_activities SET starting_balance = ROUND(COALESCE(starting_balance, 0) + ?, 2) WHERE id=?",
                   (change, mini_id))
        for r in old:
            db.execute("DELETE FROM mini_log_photos WHERE log_id=?", (r["id"],))
            db.execute("DELETE FROM mini_logs WHERE id=?", (r["id"],))


def tracker_html(mini, mini_id, t, summary=None, lang="de", can_edit=False, next_path="/"):
    """Shared budget & expense tracker (mini-activities and floors). Returns (tracker drawer, receipt lightbox)."""
    purge_old_logs(mini_id)
    mini = db.execute("SELECT * FROM mini_activities WHERE id=?", (mini_id,)).fetchone() or mini
    # 2. Integrated Budget & Expense Tracker
    rate = float(mini["contribution"] or 0)
    carry_over = float(mini["starting_balance"] or 0)
    members = list(db.execute("SELECT * FROM mini_members WHERE mini_id=? ORDER BY id ASC", (mini_id,)))
    # Newest first: by the date typed into the entry, then by when it was saved.
    logs = sorted(db.execute("SELECT * FROM mini_logs WHERE mini_id=?", (mini_id,)),
                  key=lambda lg: (log_day(lg["log_date"]), lg["created_at"] or 0, lg["id"]), reverse=True)
    now = int(time.time())

    paid_members = [m for m in members if m["paid"]]
    contributions_total = round(len(paid_members) * rate, 2)
    total_took_out = round(sum(float(l["took_out"] or 0) for l in logs), 2)
    total_put_back = round(sum(float(l["put_back"] or 0) for l in logs), 2)
    net_spent = round(total_took_out - total_put_back, 2)
    current_balance = round(carry_over + contributions_total - net_spent, 2)

    rate_str = fmt_money(rate)
    paid_sub = t["tracker_paid_count"].format(paid=len(paid_members), total=len(members), rate=rate_str)

    balance_card = (
        f'<div class="tracker-balance-card">'
        f'<div class="tracker-bal-hero">'
        f'<div class="tracker-bal-kicker">{esc(t["tracker_balance_title"])}</div>'
        f'<div class="tracker-bal-amount">{esc(fmt_money(current_balance))}</div>'
        f'</div>'
        f'<div class="tracker-bal-grid">'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_contrib_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(contributions_total))}</div>'
        f'<div class="tracker-stat-sub">{esc(paid_sub)}</div></div>'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_net_spent_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(net_spent))}</div></div>'
        f'<div><div class="tracker-stat-lbl">{esc(t["tracker_carry_lbl"])}</div>'
        f'<div class="tracker-stat-val">{esc(fmt_money(carry_over))}</div>'
        f'<div class="tracker-stat-sub">{esc(t["tracker_carry_sub"])}</div></div>'
        f"</div></div>"
    )

    rate_input_val = f"{rate:.2f}".replace(".", ",")
    carry_input_val = f"{carry_over:.2f}".replace(".", ",")
    settings_drawer = (
        f'<details class="drawer-box" id="tracker-settings">'
        f"<summary>{esc(t['tracker_settings_drawer'])}</summary>"
        f'<div class="drawer-body">'
        + form(
            "mini-budget-settings",
            f'<input type="hidden" name="mini_id" value="{mini_id}">'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_rate_label"])}<input type="text" inputmode="decimal" name="contribution" value="{esc(rate_input_val)}" required></label>'
            f'<label>{esc(t["tracker_start_label"])}<input type="text" inputmode="decimal" name="starting_balance" value="{esc(carry_input_val)}" required></label>'
            f"</div>"
            + button(t["tracker_save_settings"], "btn-sm"),
        )
        + "</div></details>"
    )

    member_cards = []
    for mem in members:
        is_paid = bool(mem["paid"])
        m_cls = "tracker-member-btn paid" if is_paid else "tracker-member-btn"
        date_txt = (
            f"✓ {fmt_date(mem['paid_date'])}" if (is_paid and mem["paid_date"])
            else (t["tracker_paid_badge"] if is_paid else t["tracker_unpaid_badge"].format(rate=rate_str))
        )
        member_cards.append(
            f'<div class="tracker-member-item">'
            + form(
                "mini-member-toggle",
                f'<input type="hidden" name="id" value="{mem["id"]}">'
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                f'<button type="submit" class="{m_cls}">'
                f'<div class="tracker-mem-name">{esc(mem["name"])}</div>'
                f'<div class="tracker-mem-date">{esc(date_txt)}</div>'
                f"</button>",
                extra='class="tracker-toggle-form"',
            )
            + form(
                "mini-member-remove",
                f'<input type="hidden" name="id" value="{mem["id"]}">'
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                f'<button type="submit" class="tracker-mem-del" title="{esc(t["remove"])}">✕</button>',
                extra='class="tracker-del-form"',
            )
            + "</div>"
        )

    members_grid_html = (
        f'<div class="tracker-members-grid">{"".join(member_cards)}</div>'
        if member_cards
        else ""
    )

    add_member_form = form(
        "mini-member-add",
        f'<input type="hidden" name="mini_id" value="{mini_id}">'
        f'<div class="tracker-add-row">'
        f'<input type="text" name="name" maxlength="60" placeholder="{esc(t["tracker_add_member_ph"])}" required>'
        f'<button type="submit">{esc(t["tracker_add_member_btn"])}</button>'
        f"</div>",
    )

    today_ddmmyyyy = date.today().strftime("%d/%m/%Y")
    datalist_opts = "".join(f'<option value="{esc(mem["name"])}"></option>' for mem in members)

    log_expense_drawer = (
        f'<details class="drawer-box" id="tracker-log">'
        f"<summary>{esc(t['tracker_log_drawer'])}</summary>"
        f'<div class="drawer-body">'
        + form(
            "mini-log-add",
            f'<input type="hidden" name="mini_id" value="{mini_id}">'
            f'<input type="hidden" name="items_json" id="tracker-items-json" value="[]">'
            f'<input type="hidden" name="receipts_json" id="tracker-receipts-json" value="[]">'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_log_date"])}<input type="text" name="log_date" value="{today_ddmmyyyy}" maxlength="20" required></label>'
            f'<label>{esc(t["tracker_log_person"])}<input type="text" name="person" list="mini-member-list" maxlength="80" placeholder="{esc(t["tracker_log_person_ph"])}" required></label>'
            f"</div>"
            f'<datalist id="mini-member-list">{datalist_opts}</datalist>'
            f'<div class="date-pair">'
            f'<label>{esc(t["tracker_took_out"])}<input type="text" inputmode="decimal" name="took_out" id="tracker-took-out" placeholder="10,00"></label>'
            f'<label>{esc(t["tracker_put_back"])}<input type="text" inputmode="decimal" name="put_back" id="tracker-put-back" placeholder="2,50"></label>'
            f"</div>"
            f'<div id="tracker-formula-preview" class="tracker-formula-bar" '
            f'data-change-lbl="{esc(t["tracker_fund_change"])}" data-items-lbl="{esc(t["tracker_items_total"])}">'
            f'<span>{esc(t["tracker_fund_change"])}: <strong>0,00 €</strong></span>'
            f'<span> | </span>'
            f'<span>{esc(t["tracker_items_total"])}: <strong>0,00 €</strong></span>'
            f"</div>"
            f'<div class="tracker-items-block">'
            f'<div class="tracker-items-head">'
            f'<span class="field-title">{esc(t["tracker_items_heading"])}</span>'
            f'<button type="button" id="tracker-add-item-btn" class="btn-secondary btn-sm">{esc(t["tracker_add_item_btn"])}</button>'
            f"</div>"
            f'<div id="tracker-item-rows" data-placeholder="{esc(t["tracker_item_ph"])}"></div>'
            f"</div>"
            f'<label>{esc(t["tracker_receipts_label"])}'
            f'<input type="file" id="tracker-receipt-input" accept="image/jpeg,image/png,image/webp" multiple></label>'
            f'<div id="tracker-receipt-previews" class="tracker-thumb-row"></div>'
            + f'<button type="submit" id="tracker-log-submit">{esc(t["tracker_save_log_btn"])}</button>',
            extra='id="tracker-log-form" autocomplete="off"',
        )
        + "</div></details>"
    )

    log_cards = []
    for lg in logs:
        net_val = round(float(lg["put_back"] or 0) - float(lg["took_out"] or 0), 2)
        net_cls = "tracker-net-badge neg" if net_val < 0 else "tracker-net-badge pos"
        try:
            parsed_items = json.loads(lg["items_json"] or "[]")
        except ValueError:
            parsed_items = []
        if parsed_items:
            items_txt = ", ".join(
                f"{esc(it.get('name') or 'Item')} ({esc(fmt_money(it.get('amount', 0)))})"
                for it in parsed_items
            )
        else:
            items_txt = esc(t["tracker_no_items_listed"])

        photos = list(db.execute("SELECT id FROM mini_log_photos WHERE log_id=? ORDER BY id ASC", (lg["id"],)))
        thumbs_html = ""
        if photos:
            cap_prefix = f"{lg['log_date']} · {lg['person']}"
            thumbs_html = '<div class="tracker-thumb-row">' + "".join(
                f'<button type="button" class="tracker-thumb-btn js-lightbox-trigger" '
                f'data-src="/receipt-foto/{p["id"]}" data-caption="{esc(cap_prefix)}">'
                f'<img src="/receipt-foto/{p["id"]}" alt="Receipt">'
                f'<span>{esc(t["tracker_view_receipt"])}</span></button>'
                for p in photos
            ) + "</div>"

        undo_left = (lg["created_at"] or 0) + LOG_UNDO_SECS - now
        delete_html = ""
        if undo_left > 0:
            delete_html = form(
                "mini-log-delete",
                f'<input type="hidden" name="id" value="{lg["id"]}">'
                f'<input type="hidden" name="mini_id" value="{mini_id}">'
                + button(esc(t["tracker_log_delete"].format(mins=(undo_left + 59) // 60)), "btn-reject btn-sm"),
                extra=f'class="tracker-log-delete" onsubmit="return confirm(\'{esc(t["tracker_log_delete_confirm"])}\')"',
            )

        summary_line = t["tracker_log_summary"].format(
            out=fmt_money(lg["took_out"]),
            back=fmt_money(lg["put_back"]),
        )
        log_cards.append(
            f'<article class="tracker-log-card">'
            f'<div class="tracker-log-top">'
            f'<div><div class="tracker-log-date">{esc(fmt_date(lg["log_date"]))}</div>'
            f'<div class="tracker-log-person"><strong>{esc(lg["person"])}</strong> — {esc(summary_line)}</div></div>'
            f'<div class="tracker-log-right">'
            f'<span class="{net_cls}">{esc(fmt_money(net_val, signed=True))}</span>'
            f"</div></div>"
            f'<div class="tracker-log-items"><strong>{esc(t["tracker_expenses_prefix"])}:</strong> {items_txt}</div>'
            f"{thumbs_html}"
            f"{delete_html}"
            f"</article>"
        )

    logs_feed_html = (
        f'<div class="ann-list">{"".join(log_cards)}</div>'
        if log_cards
        else f"<p>{esc(t['tracker_no_logs'])}</p>"
    )

    tracker_section = (
        f'<details class="drawer-box tracker-collapse" id="tracker">'
        f"<summary>{esc(t['tracker_heading'])}</summary>"
        f'<div class="tracker-panel">'
        f"{balance_card}"
        f"{settings_drawer}"
        f'<details class="drawer-box" id="tracker-members">'
        f"<summary>{esc(t['tracker_members_heading'])}</summary>"
        f'<div class="drawer-body">'
        f"<p>{esc(t['tracker_members_hint'])}</p>"
        f"{members_grid_html}"
        f"{add_member_form}"
        f"</div></details>"
        f"{log_expense_drawer}"
        f'<div class="tracker-box">'
        f"<h3>{esc(t['tracker_logs_heading'])}</h3>"
        + message_block("tracker_logs_hint", lang, can_edit, next_path, "editable-msg edit-hint") +
        f"{logs_feed_html}"
        f"</div>"
        f"</div>"
        f"</details>"
    )

    lightbox_modal = (
        f'<div id="receipt-modal" class="lightbox-backdrop hidden">'
        f'<div class="lightbox-box">'
        f'<div class="lightbox-top">'
        f'<span id="receipt-modal-caption"></span>'
        f'<button type="button" id="receipt-modal-close" class="btn-secondary btn-sm">{esc(t["close_modal"])}</button>'
        f"</div>"
        f'<img id="receipt-modal-img" src="" alt="Receipt">'
        f"</div></div>"
    )

    if summary is not None:
        tracker_section = tracker_section.replace(f"<summary>{esc(t['tracker_heading'])}</summary>", f"<summary>{esc(summary)}</summary>", 1)
    return tracker_section, lightbox_modal


def floor_of_mini(mini_id):
    row = db.execute("SELECT id FROM floors WHERE mini_id=?", (mini_id,)).fetchone()
    return row["id"] if row else None


def tracker_dest(mini_id):
    """After a budget action, go back to where the tracker is shown (mini-activity or floor page)."""
    f = floor_of_mini(mini_id)
    return f"/etagen/{f}#kasse" if f else f"/mini/{mini_id}#tracker"
