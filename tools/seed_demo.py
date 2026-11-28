# Fills a copy of the database with demo data for the floors (Etagen) demo.
# Usage: copy the portal and a demo.sqlite3 into a folder, then: python3 tools/seed_demo.py <that folder>
import sys, os, json, time
from datetime import date, timedelta
D = sys.argv[1]
sys.path.insert(0, D); os.chdir(D)
import portal as P
db = P.db
today = date.today(); mon = P.monday_of(today)
with db:
    for name, pw in (("residents", "demo-bewohner"), ("dienstleiter", "demo-coordinator"), ("leitung", "demo-leitung")):
        P.setpass(name, pw)
    db.execute("DELETE FROM sessions")
    # floor texts
    info = "- Müll, Papier und Glas rausbringen\n- Spülmaschine ausräumen\n- Herd und Arbeitsflächen abwischen\n- Am Sonntag: Kühlschrank kurz durchsehen"
    for f in P.FLOORS:
        db.execute("UPDATE floors SET info=?, info_at=? WHERE id=?", (info if f != 2 else "", int(time.time()), f))
    def plan(f, names, start, first=0, log=True):
        if log:
            P.kd_log(f, f"Neuer Plan ab {P.kd_short(start, 'de')}: " + " → ".join(names[:6]) + (" → …" if len(names) > 6 else ""))
        db.execute("INSERT INTO kd_plans(floor, start, names, first, created_at) VALUES (?,?,?,?,?)",
                   (f, start.isoformat(), json.dumps(names), first, int(time.time())))
        P.kd_assign_colors(f, names)
    # floor 5: running since 6 weeks; swap + cover in the coming weeks
    plan(5, [str(501 + i) for i in range(10)], mon - timedelta(weeks=6))
    plans = P.kd_plans(5)
    w1, w3 = mon + timedelta(weeks=1), mon + timedelta(weeks=3)
    a, b = P.kd_week_room(plans, w1), P.kd_week_room(plans, w3)
    label = f"Tausch: {a} ({P.kd_short(w1, 'de')}) ↔ {b} ({P.kd_short(w3, 'de')})"
    P.kd_log(5, label)
    db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (5,1,?,?,?,?)", (w1.isoformat(), b, a, label))
    db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (5,1,?,?,?,?)", (w3.isoformat(), a, b, label))
    w2 = mon + timedelta(weeks=2); c = P.kd_week_room(plans, w2); helper = P.kd_week_room(plans, w2 + timedelta(weeks=1))
    days = [w2 + timedelta(days=1), w2 + timedelta(days=2)]
    label2 = f"{helper} übernimmt " + ", ".join(P.kd_short(d, 'de') for d in days)
    P.kd_log(5, label2)
    for d in days:
        db.execute("INSERT INTO kd_swaps(floor, grp, day, room, orig, label) VALUES (5,2,?,?,?,?)", (d.isoformat(), helper, c, label2))
    # floor 4: running; floor 3: running + PIN 1234; floor 2: empty
    plan(4, ["401", "402", "403", "404a", "404b", "405", "406", "407"], mon - timedelta(weeks=3))
    plan(3, [str(301 + i) for i in range(9)], mon - timedelta(weeks=1))
    salt = "demo"
    db.execute("UPDATE floors SET pin=? WHERE id=3", (f"{salt}.{P.pin_digest('1234', salt)}",))
    # floor 5 budget
    m5 = P.floor_row(5)["mini_id"]
    db.execute("UPDATE mini_activities SET contribution=5, starting_balance=12.40 WHERE id=?", (m5,))
    for i, (n, paid) in enumerate([("Ana (503)", 1), ("Lea (505)", 1), ("Mira (507)", 0), ("Sofia (501)", 1), ("Nina (509)", 0)]):
        db.execute("INSERT INTO mini_members(mini_id, name, paid, paid_date) VALUES (?,?,?,?)",
                   (m5, n, paid, (today - timedelta(days=10 - i)).isoformat() if paid else ""))
    db.execute("INSERT INTO mini_logs(mini_id, log_date, person, took_out, put_back, items_json, created_at) VALUES (?,?,?,?,?,?,?)",
               (m5, (today - timedelta(days=4)).isoformat(), "Ana (503)", 20.0, 3.15,
                json.dumps([{"name": "Spülmittel", "amount": 2.95}, {"name": "Müllbeutel", "amount": 4.40}, {"name": "Schwämme", "amount": 9.50}]),
                int(time.time())))
    db.execute("DELETE FROM usage")
db.execute("VACUUM")
print("seeded; floors:", [(r["id"], r["pin"] != "") for r in db.execute("SELECT id, pin FROM floors")])
