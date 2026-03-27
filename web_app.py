"""
web_app.py — Flask сайт с личным кабинетом
Запуск: python web_app.py
Продакшн: gunicorn -w 2 -b 0.0.0.0:5000 web_app:app
"""

from flask import Flask, render_template, abort
import aiomysql
import asyncio
from datetime import date
from config import DB_CONFIG

app = Flask(__name__)

ADDICTION_LABELS = {
    "alcohol":  "🍺 Алкоголь",
    "smoking":  "🚬 Курение",
    "drugs":    "💊 Наркотики",
    "gambling": "🎰 Игровая зависимость",
}

MILESTONES = [
    (1,   "🥉", "1 день"),
    (7,   "🥈", "1 неделя"),
    (30,  "🥇", "1 месяц"),
    (90,  "🏆", "3 месяца"),
    (180, "🎖️", "Полгода"),
    (365, "👑", "1 год"),
]

def run_query(sql, args=None):
    async def _inner():
        conn = await aiomysql.connect(
            host=DB_CONFIG["host"],
            port=DB_CONFIG["port"],
            user=DB_CONFIG["user"],
            password=DB_CONFIG["password"],
            db=DB_CONFIG["database"],
            charset="utf8mb4",
        )
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(sql, args or ())
            result = await cur.fetchall()
        conn.close()
        return result

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_inner())
    finally:
        loop.close()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/profile/<token>")
def profile(token):
    rows = run_query("SELECT * FROM users WHERE web_token=%s", (token,))
    if not rows:
        abort(404)
    user = rows[0]

    days = (date.today() - user["sobriety_date"]).days

    diary = run_query(
        "SELECT content, created_at FROM diary WHERE user_id=%s ORDER BY created_at DESC LIMIT 20",
        (user["id"],),
    )

    relapses = run_query(
        "SELECT old_date, new_date, saved_days, created_at FROM relapses WHERE user_id=%s ORDER BY created_at DESC",
        (user["id"],),
    )

    milestones = [
        {"days": d, "icon": icon, "label": label, "achieved": days >= d}
        for d, icon, label in MILESTONES
    ]

    # Next milestone progress
    nxt = next((d for d, _, _ in MILESTONES if d > days), MILESTONES[-1][0])
    prv = max((d for d, _, _ in MILESTONES if d <= days), default=0)
    pct = min((days - prv) / max(nxt - prv, 1) * 100, 100)

    addiction_label = ADDICTION_LABELS.get(user["addiction_type"], user["addiction_type"])

    return render_template(
        "profile.html",
        user=user,
        days=days,
        diary=diary,
        relapses=relapses,
        milestones=milestones,
        addiction_label=addiction_label,
        next_milestone=nxt,
        prev_milestone=prv,
        progress_pct=round(pct, 1),
    )

@app.errorhandler(404)
def not_found(e):
    return render_template("404.html"), 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
