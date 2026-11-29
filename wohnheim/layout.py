"""Building blocks for pages: escaping, forms, buttons, navigation, the page frame, and text/number formatting."""
import re
from datetime import datetime
from html import escape
from urllib.parse import quote, urlparse

from .config import DEMO_MODE, STATIC
from .database import get_setting_pair
from .texts import TEXT


def fmt_clock(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M")


URL_RE = re.compile(r"(https?://[^\s<>\"']+|www\.[^\s<>\"']+\.[^\s<>\"']+)", re.I)


def linkify(raw):
    """Escape text and turn web addresses into links (new tab). Long addresses are shortened on screen."""
    out, last = [], 0
    for m in URL_RE.finditer(raw or ""):
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:!?)]}\u201c\u201d\u2019":
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break
            trail = url[-1] + trail
            url = url[:-1]
        if len(url) < 5:
            continue
        href = url if url.lower().startswith("http") else "https://" + url
        shown = re.sub(r"^https?://(www\.)?", "", url, flags=re.I)
        if len(shown) > 42:
            shown = shown[:40] + "\u2026"
        out.append(esc(raw[last:m.start()]))
        out.append(f'<a class="text-link" href="{esc(href)}" target="_blank" rel="noopener noreferrer nofollow">{esc(shown)}</a>{esc(trail)}')
        last = m.start() + len(m.group(0))
    out.append(esc((raw or "")[last:]))
    return "".join(out)


def render_message_html(raw):
    lines = [ln.rstrip() for ln in (raw or "").splitlines()]
    out = []
    in_list = False
    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        if stripped.startswith(("- ", "* ", "• ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{linkify(stripped[2:].strip())}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<p>{linkify(stripped)}</p>")
    if in_list:
        out.append("</ul>")
    return "".join(out)


def message_block(key, lang, can_edit, next_path, wrapper_cls=""):
    t = TEXT[lang]
    en_v, de_v = get_setting_pair(key)
    active_txt = de_v if lang == "de" else en_v
    rendered = render_message_html(active_txt)
    if not rendered and not can_edit:
        return ""
    editor = ""
    if can_edit:
        editor = (
            f'<details class="inline-edit">'
            + icon_control("edit", t["edit_msg_btn"], tag="summary")
            + form(
                "save-setting",
                f'<input type="hidden" name="key" value="{esc(key)}">'
                f'<input type="hidden" name="next" value="{esc(next_path)}">'
                f'<label>{esc(t["msg_en_label"])}<textarea name="en" rows="3" maxlength="2000">{esc(en_v)}</textarea></label>'
                f'<label>{esc(t["msg_de_label"])}<textarea name="de" rows="3" maxlength="2000">{esc(de_v)}</textarea></label>'
                f'<small class="edit-hint">{esc(t["msg_bullet_hint"])}</small>'
                + button(t["save"]),
                extra='class="inline-edit-form"',
            )
            + "</details>"
        )
    if wrapper_cls:
        return f'<div class="{wrapper_cls}">{rendered}{editor}</div>'
    return f'<div class="editable-msg">{rendered}{editor}</div>'


def fmt_eur(amount):
    val = float(amount)
    return f"{int(val)} €" if val.is_integer() else f"{val:.2f} €"


def fmt_date(val):
    if not val:
        return ""
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val).strftime("%d.%m.%Y")
    s = str(val).strip()[:10]
    parts = s.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return f"{parts[2]}.{parts[1]}.{parts[0]}"
    return s


def parse_eur(raw):
    cleaned = str(raw or "").replace("€", "").strip().replace(",", ".")
    if not cleaned:
        return 0.0
    val = float(cleaned)
    if val < 0 or val > 100000:
        raise ValueError()
    return round(val, 2)


def fmt_money(amount, signed=False):
    val = round(float(amount or 0), 2)
    prefix = "+" if signed and val > 0 else ("-" if val < 0 else "")
    return f"{prefix}{abs(val):.2f} €".replace(".", ",")


def esc(s):
    return escape(str(s), quote=True)


def field(label, key, kind="text", extra=""):
    return f'<label>{label}<input type="{kind}" name="{key}" required {extra}></label>'


def button(label, cls=""):
    c = f' class="{cls}"' if cls else ""
    return f"<button{c}>{label}</button>"


def form(action, body, extra=""):
    return f'<form method="post" action="/{action}" {extra}>{body}</form>'


ICON_PATHS = {
    "edit": "M4 16 16 4l4 4L8 20l-5 1z M13 7l4 4",
    "trash": "M3 6h18 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7",
    "pin": "M9 3h9l-2 6 3 4-6 1-6 7 3-9-4-3 4-1z",
    "vote": "M4 18 12 5l8 13z",
}


def icon_control(kind, label, *, tag="button", attrs="", count=None, pressed=None):
    label = esc(label)
    state = "" if pressed is None else f' aria-pressed="{str(bool(pressed)).lower()}"'
    number = "" if count is None else f'<span>{int(count)}</span>'
    return (f'<{tag} class="micro-action {kind}" aria-label="{label}" title="{label}" {attrs}{state}>'
            f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICON_PATHS[kind]}"/></svg>'
            f'{number}</{tag}>')


def panel(title, body, cls=""):
    c = f' class="{cls}"' if cls else ""
    return f"<section{c}><h2>{title}</h2>{body}</section>"


NAV_ITEMS = [
    ("home", "/", "overview"),
    ("rules", "/regeln", "rules_nav"),
    ("guest", "/gast", "guest_room"),
    ("duties", "/dienste", "house_duties"),
    ("activities", "/aktivitaeten", "activities_nav"),
    ("laundry", "/wasch", "laundry"),
    ("shelf", "/objekte", "shelf"),
    ("floors", "/etagen", "floors_nav"),
    ("message", "/nachricht", "msg_nav"),
]


SECTION_PREFIXES = (
    ("/regeln", "rules"), ("/gast", "guest"), ("/danke", "guest"), ("/dienste", "duties"),
    ("/aktivitaeten", "activities"), ("/mini", "activities"), ("/wasch", "laundry"),
    ("/objekte", "shelf"), ("/admin", "admin"), ("/etagen", "floors"), ("/nachricht", "message"),
)


TAB_ICONS = {
    "home": "M3 11.5 12 4l9 7.5 M5.5 10v10h13V10 M10 20v-5.5h4V20",
    "laundry": "M6 3h12a1.5 1.5 0 0 1 1.5 1.5v15A1.5 1.5 0 0 1 18 21H6a1.5 1.5 0 0 1-1.5-1.5v-15A1.5 1.5 0 0 1 6 3z M4.5 8h15 M12 18a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M8 5.5h.01 M11 5.5h.01",
    "shelf": "M4 4.5h16v15H4z M4 12h16 M9 8.2h6 M9 15.8h6",
    "activities": "M4.5 5.5h15v14h-15z M4.5 10h15 M8.5 3.5v4 M15.5 3.5v4 M9 14h.01 M12 14h.01 M15 14h.01",
    "more": "M5.5 12h.01 M12 12h.01 M18.5 12h.01",
    "guest": "M3 19V6 M3 15h18v4 M21 15v-3.5a2.5 2.5 0 0 0-2.5-2.5H11v6 M6.5 12.5a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6z",
    "duties": "M9 5h11 M9 12h11 M9 19h11 M3.5 5l1.2 1.2L7 4 M3.5 12l1.2 1.2L7 11 M3.5 19l1.2 1.2L7 18",
    "rules": "M4 10v4 M4 10l12-5v14L4 14 M16 9.5a3 3 0 0 1 0 5 M7 14.5l1.2 5h3l-1-4.2",
    "message": "M4 5h16v11H9l-5 4z M8 9.5h8 M8 12.5h5",
    "floors": "M4 21V4.5h10V21 M14 9h6v12 M2.5 21h19 M7 8h.01 M10.5 8h.01 M7 11.5h.01 M10.5 11.5h.01 M7 15h.01 M10.5 15h.01 M17 13h.01 M17 16.5h.01",
    "admin": "M12 3l7.5 3v5.5c0 4.6-3.2 8.3-7.5 9.5-4.3-1.2-7.5-4.9-7.5-9.5V6z M9.5 12l1.8 1.8 3.4-3.6",
}


CHEVRON = '<svg class="chev" aria-hidden="true" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>'


def nav_section(path):
    if path == "/":
        return "home"
    for prefix, key in SECTION_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return key
    return ""


def _link(url, label, active, cls=""):
    cur = ' aria-current="page"' if active else ""
    klass = (cls + (" active" if active else "")).strip()
    attr = ' class="%s"' % klass if klass else ""
    return '<a href="%s"%s%s>%s</a>' % (url, attr, cur, esc(label))


def site_nav(t, section, show_admin):
    items = list(NAV_ITEMS) + ([("admin", "/admin", "admin_settings")] if show_admin else [])
    links = "".join(_link(url, t["msg_inbox" if (key == "message" and show_admin) else label], key == section)
                    for key, url, label in items)
    return '<nav class="site-nav" aria-label="%s">%s</nav>' % (esc(t["nav_main"]), links)


def tab_bar(t, section, show_admin):
    cells = ""
    for key, url, label in (("home", "/", "tab_home"), ("laundry", "/wasch", "tab_laundry"),
                            ("shelf", "/objekte", "tab_shelf"), ("activities", "/aktivitaeten", "tab_activities")):
        cur = ' aria-current="page"' if key == section else ""
        cells += ('<a class="tab tab-%s" href="%s"%s><svg aria-hidden="true" viewBox="0 0 24 24"><path d="%s"/></svg>'
                  '<span>%s</span></a>' % (key, url, cur, TAB_ICONS[key], esc(t[label])))
    more = [("floors", "/etagen", "floors_nav"), ("rules", "/regeln", "rules_nav"), ("guest", "/gast", "guest_room"),
            ("duties", "/dienste", "house_duties")]
    if show_admin:
        more.append(("admin", "/admin", "admin_settings"))
    more.append(("message", "/nachricht", "msg_inbox" if show_admin else "msg_nav"))
    more.append(("install", "/app", "install_nav"))
    sheet = "".join(_link(url, t[label], key == section) for key, url, label in more)
    active = " active" if section in ("floors", "rules", "guest", "duties", "admin", "message") else ""
    cells += ('<details class="more-menu%s"><summary class="tab tab-more"><svg aria-hidden="true" viewBox="0 0 24 24">'
              '<path d="%s"/></svg><span>%s</span></summary><div class="more-sheet">%s</div></details>'
              % (active, TAB_ICONS["more"], esc(t["tab_more"]), sheet))
    return '<div class="tabbar" role="navigation" aria-label="%s">%s</div>' % (esc(t["nav_main"]), cells)


def asset_url(name):
    try:
        version = "%x" % (STATIC / name).stat().st_mtime_ns
    except OSError:
        version = "0"
    return "/static/%s?v=%s" % (name, version)


def asset_script(name):
    return '<script src="%s"></script>' % asset_url(name)


def fmt_dur(minutes, t):
    h, m = divmod(int(minutes), 60)
    if h and m:
        return "%d %s %d" % (h, t["hours_short"], m)
    if h:
        return "%d %s" % (h, t["hours_short"])
    return "%d %s" % (m, t["mins_short"])


def install_page_html(t, lang="de", can_edit=False):
    """'Install the app' page: QR code to print or show, and short instructions for iPhone and Android."""
    steps_ios = "".join(f"<li>{esc(x)}</li>" for x in t["install_ios_steps"])
    steps_android = "".join(f"<li>{esc(x)}</li>" for x in t["install_android_steps"])
    return (
        message_block("install_lead", lang, can_edit, "/app", "editable-msg install-lead") +
        f'<div class="install-grid">'
        f'<section class="install-qr-card"><h2>{esc(t["install_qr_title"])}</h2>'
        f'<div id="install-qr" class="install-qr" aria-label="{esc(t["install_qr_title"])}"></div>'
        f'<p class="install-url" id="install-url"></p>'
        f'<div class="install-actions"><button type="button" id="install-btn" hidden>{esc(t["install_btn"])}</button>'
        f'<button type="button" id="install-print" class="btn-secondary">{esc(t["install_print"])}</button></div>'
        f'<p class="install-done" id="install-done" hidden>{esc(t["install_done"])}</p></section>'
        f'<section><h2>iPhone (Safari)</h2><ol class="install-steps">{steps_ios}</ol></section>'
        f'<section><h2>Android (Chrome)</h2><ol class="install-steps">{steps_android}</ol></section>'
        f'</div>'
        f'<div class="install-poster" aria-hidden="true"><p class="poster-kicker">{esc(t["brand"])}</p>'
        f'<h2>{esc(t["poster_title"])}</h2><div id="poster-qr" class="poster-qr"></div>'
        f'<p class="poster-url" id="poster-url"></p><p class="poster-text">{esc(t["poster_text"])}</p></div>'
        + asset_script("qrcode.js") + asset_script("install.js")
    )


def page(title, body, nav="", lang="en", current_path="/", compact_title=False, level="", topnav="", tabbar=""):
    t = TEXT[lang]
    path_only = urlparse(current_path or "/").path
    next_q = quote(current_path or "/", safe="/?=&")
    en_cls = ' class="active" aria-current="true"' if lang == "en" else ""
    de_cls = ' class="active" aria-current="true"' if lang == "de" else ""
    switcher = (
        f'<span class="lang-switch" role="group" aria-label="Language">'
        f'<a href="/lang?set=de&next={next_q}" lang="de" hreflang="de"{de_cls}>DE</a>'
        f'<a href="/lang?set=en&next={next_q}" lang="en" hreflang="en"{en_cls}>EN</a>'
        f"</span>"
    )
    role_badge = ""
    if level == "dienstleiter":
        role_badge = f'<span class="role-badge dienstleiter">{esc(t["dienstleiter"])}</span>'
    elif level == "admin":
        role_badge = f'<span class="role-badge admin">{esc(t["admin"])}</span>'

    demo_badge = '<span class="demo-badge" title="Demo / Testdaten">DEMO</span>' if DEMO_MODE else ""
    header_right = f'<div class="header-actions">{demo_badge}{role_badge}{switcher}{nav}</div>'
    if path_only.startswith("/objekte"):
        theme_cls = "theme-1"
    elif path_only.startswith("/gast") or path_only.startswith("/danke"):
        theme_cls = "theme-2"
    elif path_only.startswith("/dienste"):
        theme_cls = "theme-3"
    elif path_only.startswith("/wasch"):
        theme_cls = "theme-5"
    elif path_only.startswith("/regeln"):
        theme_cls = "theme-6"
    elif path_only.startswith("/aktivitaeten") or path_only.startswith("/mini"):
        theme_cls = "theme-7"
    elif path_only.startswith("/etagen"):
        theme_cls = "theme-3"
    elif path_only.startswith("/dienstleiter"):
        theme_cls = "theme-dienstleiter"
    elif path_only.startswith("/admin"):
        theme_cls = "theme-4"
    else:
        theme_cls = ""
    classes = [theme_cls] if theme_cls else []
    if tabbar:
        classes.append("has-tabbar")
    body_attrs = []
    if classes:
        body_attrs.append(f'class="{" ".join(classes)}"')
    if level:
        body_attrs.append(f'data-role="{esc(level)}"')
    body_tag = f"<body {' '.join(body_attrs)}>" if body_attrs else "<body>"
    h1_cls = ' class="compact-title"' if compact_title else ""
    brand_icon = ('<span class="brand-mark"><svg class="brand-icon" aria-hidden="true" viewBox="0 0 24 24">'
                  '<path d="M3 11.5 12 4l9 7.5 M5.5 10v10h13V10 M10 20v-5.5h4V20"/></svg></span>')
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        f'<meta name="color-scheme" content="light dark"><meta name="robots" content="noindex, nofollow">'
        f'<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">'
        f'<meta name="theme-color" content="#111318" media="(prefers-color-scheme: dark)">'
        f'<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes">'
        f'<meta name="apple-mobile-web-app-title" content="{esc(t["brand"])}">'
        f'<link rel="manifest" href="/manifest.webmanifest">'
        f'<link rel="icon" type="image/png" href="/static/icons/icon-192.png">'
        f'<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        f'<link rel="preload" href="/static/fonts/outfit-latin-wght-normal.woff2" as="font" type="font/woff2" crossorigin>'
        f'<link rel="stylesheet" href="{asset_url("style.css")}">'
        f"<title>{esc(title)} · {t['brand']}</title></head>"
        f"{body_tag}<a class=\"skip-link\" href=\"#main\">{esc(t['skip_to_content'])}</a>"
        f'<header class="site-header"><a class="brand" href="/">{brand_icon}<span>{t["brand"]}</span></a>{header_right}</header>'
        f"{topnav}"
        f'<main id="main"><h1{h1_cls}>{esc(title)}</h1>{body}</main>'
        f"<footer>{t['footer']} · <a href=\"/app\">{esc(t['install_nav'])}</a></footer>{tabbar}{asset_script('app.js')}</body></html>"
    )
