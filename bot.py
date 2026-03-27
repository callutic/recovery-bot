#!/usr/bin/env python3
"""
Recovery Bot — Telegram бот для борьбы с зависимостью
Типы: алкоголь, курение, наркотики, игровая зависимость
Функции: счётчик дней трезвости, дневник записей
"""

import logging
import asyncio
import random
from datetime import datetime, date
import secrets
import string

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove,
)
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

import aiomysql

from config import BOT_TOKEN, DB_CONFIG, SITE_URL

# ─── Logging ─────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
)
log = logging.getLogger(__name__)

# ─── Bot & Dispatcher ─────────────────────────────────────────────────────────
bot = Bot(token=BOT_TOKEN)
dp  = Dispatcher(storage=MemoryStorage())

# ─── FSM States ───────────────────────────────────────────────────────────────
class Registration(StatesGroup):
    name           = State()
    addiction_type = State()
    sobriety_date  = State()

class DiaryEntry(StatesGroup):
    writing = State()

# ─── Database ─────────────────────────────────────────────────────────────────
_pool = None

async def get_pool():
    global _pool
    if _pool is None:
        _pool = await aiomysql.create_pool(
            host=DB_CONFIG["host"],
            port=DB_CONFIG["port"],
            user=DB_CONFIG["user"],
            password=DB_CONFIG["password"],
            db=DB_CONFIG["database"],
            charset="utf8mb4",
            autocommit=True,
            minsize=1,
            maxsize=5,
        )
    return _pool

async def db_fetch(sql, args=None):
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(sql, args or ())
            return await cur.fetchall()

async def db_exec(sql, args=None):
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute(sql, args or ())
            return cur.lastrowid

async def init_db():
    ddl = [
        """CREATE TABLE IF NOT EXISTS users (
            id             BIGINT       PRIMARY KEY,
            username       VARCHAR(255),
            full_name      VARCHAR(255) NOT NULL,
            addiction_type VARCHAR(50)  NOT NULL,
            sobriety_date  DATE         NOT NULL,
            registered_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
            web_token      VARCHAR(64)  UNIQUE NOT NULL,
            total_entries  INT          DEFAULT 0
        ) CHARACTER SET utf8mb4""",

        """CREATE TABLE IF NOT EXISTS diary (
            id         INT      AUTO_INCREMENT PRIMARY KEY,
            user_id    BIGINT   NOT NULL,
            content    TEXT     NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        ) CHARACTER SET utf8mb4""",

        """CREATE TABLE IF NOT EXISTS relapses (
            id         INT    AUTO_INCREMENT PRIMARY KEY,
            user_id    BIGINT NOT NULL,
            old_date   DATE   NOT NULL,
            new_date   DATE   NOT NULL,
            saved_days INT    NOT NULL DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        ) CHARACTER SET utf8mb4""",
    ]
    for q in ddl:
        await db_exec(q)
    log.info("Database ready.")

# ─── Constants ────────────────────────────────────────────────────────────────
ADDICTION_TYPES = {
    "alcohol":  "🍺 Алкоголь",
    "smoking":  "🚬 Курение",
    "drugs":    "💊 Наркотики",
    "gambling": "🎰 Игровая зависимость",
}

MOTIVATIONAL = [
    "Каждый день трезвости — победа над собой. Ты справляешься! 💪",
    "Путь в тысячу миль начинается с одного шага. Ты уже сделал много. 🌟",
    "Ты сильнее, чем думаешь. Продолжай! 🦁",
    "Вчерашние победы питают сегодняшнюю силу. 🔥",
    "Каждое утро — новый шанс. Ты выбрал правильный путь. ☀️",
    "Твой прогресс реален, даже если не всегда заметен. 📈",
    "Гордись собой — не каждый находит в себе силы бороться. 🏆",
    "Один день — одна победа. Сегодня ты уже выиграл. ✨",
    "Настоящая сила — в том, чтобы встать и продолжить. 🌄",
]

MILESTONES = [
    (1,   "🥉", "1 день"),
    (7,   "🥈", "1 неделя"),
    (30,  "🥇", "1 месяц"),
    (90,  "🏆", "3 месяца"),
    (180, "🎖️", "Полгода"),
    (365, "👑", "1 год"),
]

PAGE_SIZE = 3

# ─── Helpers ──────────────────────────────────────────────────────────────────
def gen_token(n=40):
    return ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))

def days_sober(d):
    return max((date.today() - d).days, 0)

def streak_emoji(days):
    if days < 7:   return "🌱"
    if days < 30:  return "🌿"
    if days < 90:  return "🌳"
    if days < 365: return "🏆"
    return "👑"

def progress_bar(current, total, width=10):
    if total <= 0:
        return "█" * width
    filled = min(int(current / total * width), width)
    return "█" * filled + "░" * (width - filled)

async def get_user(tg_id):
    rows = await db_fetch("SELECT * FROM users WHERE id=%s", (tg_id,))
    return rows[0] if rows else None

# ─── Keyboards ────────────────────────────────────────────────────────────────
def kb_main():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📊 Мой прогресс"),   KeyboardButton(text="📖 Дневник")],
            [KeyboardButton(text="🌐 Личный кабинет"),  KeyboardButton(text="⚠️ Срыв")],
        ],
        resize_keyboard=True,
    )

def kb_unreg():
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📝 Зарегистрироваться")]],
        resize_keyboard=True,
    )

def kb_addiction():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"addict:{key}")]
        for key, label in ADDICTION_TYPES.items()
    ])

def kb_diary():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Новая запись",  callback_data="diary:new")],
        [InlineKeyboardButton(text="📋 Мои записи",    callback_data="diary:list:0")],
    ])

def kb_relapse():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Да, сбросить счётчик", callback_data="relapse:yes")],
        [InlineKeyboardButton(text="❌ Нет, я держусь!",      callback_data="relapse:no")],
    ])

# ─── /start ───────────────────────────────────────────────────────────────────
@dp.message(CommandStart())
async def cmd_start(msg: Message, state: FSMContext):
    await state.clear()
    user = await get_user(msg.from_user.id)

    if user:
        d   = days_sober(user["sobriety_date"])
        em  = streak_emoji(d)
        add = ADDICTION_TYPES.get(user["addiction_type"], user["addiction_type"])
        await msg.answer(
            f"С возвращением, *{user['full_name']}*! {em}\n\n"
            f"{add}\n"
            f"📅 Ты уже *{d} {'день' if d == 1 else 'дней'}* держишься — так держать!",
            parse_mode="Markdown",
            reply_markup=kb_main(),
        )
    else:
        await msg.answer(
            "👋 Привет! Я твой помощник в борьбе с зависимостью.\n\n"
            "Что я умею:\n"
            "📊 *Считаю дни трезвости* — каждый день на счету\n"
            "📖 *Веду дневник* — записывай мысли и чувства\n"
            "🌐 *Личный кабинет* — следи за прогрессом на сайте\n\n"
            "Давай начнём — нажми кнопку ниже!",
            parse_mode="Markdown",
            reply_markup=kb_unreg(),
        )

# ─── Registration ─────────────────────────────────────────────────────────────
@dp.message(F.text == "📝 Зарегистрироваться")
async def reg_start(msg: Message, state: FSMContext):
    await state.set_state(Registration.name)
    await msg.answer(
        "Давай познакомимся!\n\n*Как тебя зовут?*",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )

@dp.message(Registration.name)
async def reg_name(msg: Message, state: FSMContext):
    name = msg.text.strip()
    if len(name) < 2 or len(name) > 50:
        await msg.answer("Имя должно быть от 2 до 50 символов. Попробуй снова:")
        return
    await state.update_data(name=name)
    await state.set_state(Registration.addiction_type)
    await msg.answer(
        f"Приятно познакомиться, *{name}*!\n\n"
        "С какой зависимостью ты борешься?",
        parse_mode="Markdown",
        reply_markup=kb_addiction(),
    )

@dp.callback_query(F.data.startswith("addict:"), Registration.addiction_type)
async def reg_addiction(cb: CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[1]
    if key not in ADDICTION_TYPES:
        await cb.answer("Неверный выбор")
        return
    await state.update_data(addiction=key)
    await state.set_state(Registration.sobriety_date)
    await cb.message.edit_text(
        f"Выбрано: *{ADDICTION_TYPES[key]}*\n\n"
        "📅 Введи дату, когда начал(а) бороться с зависимостью:\n"
        "Формат: *ДД.ММ.ГГГГ*\n\n"
        "Или напиши *сегодня* — если начинаешь прямо сейчас 🌱",
        parse_mode="Markdown",
    )

@dp.message(Registration.sobriety_date)
async def reg_date(msg: Message, state: FSMContext):
    raw = msg.text.strip().lower()
    if raw in ("сегодня", "today"):
        sob = date.today()
    else:
        try:
            sob = datetime.strptime(raw, "%d.%m.%Y").date()
        except ValueError:
            await msg.answer(
                "❌ Не могу разобрать дату. Попробуй в формате *ДД.ММ.ГГГГ*\n"
                "Например: `15.03.2024`\n\nИли напиши *сегодня*.",
                parse_mode="Markdown",
            )
            return
        if sob > date.today():
            await msg.answer("❌ Дата не может быть в будущем. Попробуй снова:")
            return

    data  = await state.get_data()
    token = gen_token()

    await db_exec(
        """INSERT INTO users (id, username, full_name, addiction_type, sobriety_date, web_token)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON DUPLICATE KEY UPDATE
             full_name=%s, addiction_type=%s, sobriety_date=%s""",
        (
            msg.from_user.id,
            msg.from_user.username or "",
            data["name"], data["addiction"], sob, token,
            data["name"], data["addiction"], sob,
        ),
    )
    await state.clear()

    d   = days_sober(sob)
    em  = streak_emoji(d)
    add = ADDICTION_TYPES[data["addiction"]]

    await msg.answer(
        f"🎉 *Регистрация завершена, {data['name']}!*\n\n"
        f"{add}\n"
        f"📅 Старт: {sob.strftime('%d.%m.%Y')}\n"
        f"🔥 Дней трезвости: *{d}* {em}\n\n"
        f"🌐 Твой личный кабинет:\n{SITE_URL}/profile/{token}\n\n"
        f"_{random.choice(MOTIVATIONAL)}_",
        parse_mode="Markdown",
        reply_markup=kb_main(),
    )

# ─── Progress ─────────────────────────────────────────────────────────────────
@dp.message(F.text == "📊 Мой прогресс")
async def show_progress(msg: Message):
    user = await get_user(msg.from_user.id)
    if not user:
        await msg.answer("Сначала зарегистрируйся! 👇", reply_markup=kb_unreg())
        return

    d   = days_sober(user["sobriety_date"])
    em  = streak_emoji(d)
    add = ADDICTION_TYPES.get(user["addiction_type"], user["addiction_type"])

    # Next milestone
    nxt = next((m for m, _, _ in MILESTONES if m > d), MILESTONES[-1][0])
    prv = max((m for m, _, _ in MILESTONES if m <= d), default=0)
    bar = progress_bar(d - prv, max(nxt - prv, 1))

    # Earned badges
    badges = " ".join(icon for thr, icon, _ in MILESTONES if d >= thr) or "—"

    # Diary count
    cnt = await db_fetch(
        "SELECT COUNT(*) as cnt FROM diary WHERE user_id=%s", (msg.from_user.id,)
    )
    diary_cnt = cnt[0]["cnt"] if cnt else 0

    text = (
        f"*{user['full_name']}* {em}\n"
        f"{add}\n"
        f"{'─' * 28}\n"
        f"📅 Дней трезвости: *{d}*\n"
        f"📆 Начало: {user['sobriety_date'].strftime('%d.%m.%Y')}\n\n"
        f"До {nxt} дней:\n"
        f"`[{bar}]` {min(d - prv, nxt - prv)}/{nxt - prv}\n\n"
        f"🏅 Достижения: {badges}\n"
        f"📖 Записей в дневнике: {diary_cnt}\n\n"
        f"🌐 [Личный кабинет]({SITE_URL}/profile/{user['web_token']})"
    )
    await msg.answer(text, parse_mode="Markdown", disable_web_page_preview=True)

# ─── Diary ────────────────────────────────────────────────────────────────────
@dp.message(F.text == "📖 Дневник")
async def diary_menu(msg: Message, state: FSMContext):
    user = await get_user(msg.from_user.id)
    if not user:
        await msg.answer("Сначала зарегистрируйся! 👇", reply_markup=kb_unreg())
        return
    await state.clear()
    await msg.answer(
        "📖 *Дневник*\n\n"
        "Записывай свои мысли, переживания, победы — "
        "это помогает лучше понять себя и держаться. 💙",
        parse_mode="Markdown",
        reply_markup=kb_diary(),
    )

@dp.callback_query(F.data == "diary:new")
async def diary_new(cb: CallbackQuery, state: FSMContext):
    await state.set_state(DiaryEntry.writing)
    await cb.message.edit_text(
        "✍️ *Новая запись*\n\n"
        "Напиши всё, что у тебя на душе прямо сейчас.\n"
        "Только ты видишь свои записи.\n\n"
        "_Отправь сообщение или напиши_ /cancel _для отмены._",
        parse_mode="Markdown",
    )

@dp.message(DiaryEntry.writing)
async def diary_save(msg: Message, state: FSMContext):
    content = (msg.text or "").strip()
    if not content:
        await msg.answer("Пустое сообщение не сохранено. Напиши что-нибудь или /cancel.")
        return

    await db_exec(
        "INSERT INTO diary (user_id, content) VALUES (%s, %s)",
        (msg.from_user.id, content),
    )
    await db_exec(
        "UPDATE users SET total_entries = total_entries + 1 WHERE id=%s",
        (msg.from_user.id,),
    )
    await state.clear()
    await msg.answer(
        "📝 *Запись сохранена!*\n\n"
        f"_{random.choice(MOTIVATIONAL)}_",
        parse_mode="Markdown",
        reply_markup=kb_main(),
    )

@dp.callback_query(F.data.startswith("diary:list:"))
async def diary_list(cb: CallbackQuery):
    page   = int(cb.data.split(":")[2])
    offset = page * PAGE_SIZE

    rows = await db_fetch(
        "SELECT content, created_at FROM diary WHERE user_id=%s "
        "ORDER BY created_at DESC LIMIT %s OFFSET %s",
        (cb.from_user.id, PAGE_SIZE + 1, offset),
    )

    if not rows and page == 0:
        await cb.message.edit_text(
            "📭 Дневник пуст. Напиши свою первую запись!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✍️ Написать", callback_data="diary:new")]
            ]),
        )
        return

    has_next = len(rows) > PAGE_SIZE
    entries  = rows[:PAGE_SIZE]

    text = f"📋 *Записи дневника* (стр. {page + 1})\n\n"
    for r in entries:
        d_str   = r["created_at"].strftime("%d.%m.%Y %H:%M")
        preview = r["content"][:150].replace("*","\\*").replace("_","\\_")
        if len(r["content"]) > 150:
            preview += "…"
        text += f"🗓 _{d_str}_\n{preview}\n\n"

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"diary:list:{page-1}"))
    if has_next:
        nav.append(InlineKeyboardButton(text="▶️ Далее", callback_data=f"diary:list:{page+1}"))

    ikb = []
    if nav:
        ikb.append(nav)
    ikb.append([InlineKeyboardButton(text="✍️ Новая запись", callback_data="diary:new")])

    await cb.message.edit_text(
        text,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=ikb),
    )

# ─── Web cabinet ──────────────────────────────────────────────────────────────
@dp.message(F.text == "🌐 Личный кабинет")
async def web_cabinet(msg: Message):
    user = await get_user(msg.from_user.id)
    if not user:
        await msg.answer("Сначала зарегистрируйся! 👇", reply_markup=kb_unreg())
        return

    d = days_sober(user["sobriety_date"])
    await msg.answer(
        f"🌐 *Личный кабинет*\n\n"
        f"{SITE_URL}/profile/{user['web_token']}\n\n"
        f"Здесь отображаются:\n"
        f"• Счётчик трезвости ({d} дн.)\n"
        f"• Все достижения и прогресс\n"
        f"• Записи дневника\n\n"
        f"_Ссылка уникальная — не делись ею с чужими._",
        parse_mode="Markdown",
        disable_web_page_preview=True,
    )

# ─── Relapse ──────────────────────────────────────────────────────────────────
@dp.message(F.text == "⚠️ Срыв")
async def relapse_warn(msg: Message):
    await msg.answer(
        "⚠️ *Сообщить о срыве?*\n\n"
        "Срыв — это не конец. Это часть пути для многих людей.\n"
        "Ты можешь начать заново прямо сейчас.\n\n"
        "Сбросить счётчик трезвости на сегодня?",
        parse_mode="Markdown",
        reply_markup=kb_relapse(),
    )

@dp.callback_query(F.data == "relapse:no")
async def relapse_no(cb: CallbackQuery):
    await cb.message.edit_text(
        f"💪 *Молодец, что устоял!*\n\n_{random.choice(MOTIVATIONAL)}_",
        parse_mode="Markdown",
    )

@dp.callback_query(F.data == "relapse:yes")
async def relapse_yes(cb: CallbackQuery):
    user = await get_user(cb.from_user.id)
    if not user:
        await cb.answer("Пользователь не найден")
        return

    old_date = user["sobriety_date"]
    old_days = days_sober(old_date)
    new_date = date.today()

    await db_exec(
        "INSERT INTO relapses (user_id, old_date, new_date, saved_days) VALUES (%s,%s,%s,%s)",
        (cb.from_user.id, old_date, new_date, old_days),
    )
    await db_exec(
        "UPDATE users SET sobriety_date=%s WHERE id=%s",
        (new_date, cb.from_user.id),
    )

    await cb.message.edit_text(
        f"🔄 *Счётчик сброшен.*\n\n"
        f"Ты прошёл *{old_days} {'день' if old_days == 1 else 'дней'}* — "
        f"этот опыт остаётся с тобой.\n\n"
        f"Начинаем снова с *{new_date.strftime('%d.%m.%Y')}*.\n"
        f"Каждая попытка — это шаг вперёд. 💙",
        parse_mode="Markdown",
    )

# ─── /cancel ──────────────────────────────────────────────────────────────────
@dp.message(F.text.in_({"/cancel", "отмена", "Отмена"}))
async def cancel_cmd(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Отменено.", reply_markup=kb_main())

# ─── Fallback ─────────────────────────────────────────────────────────────────
@dp.message()
async def fallback(msg: Message, state: FSMContext):
    cur = await state.get_state()
    if cur:
        return  # FSM ждёт ввода — молчим
    user = await get_user(msg.from_user.id)
    if user:
        await msg.answer("Используй кнопки меню 👇", reply_markup=kb_main())
    else:
        await msg.answer("Нажми кнопку, чтобы начать 👇", reply_markup=kb_unreg())

# ─── Entry point ──────────────────────────────────────────────────────────────
async def main():
    await init_db()
    log.info("Bot polling started.")
    await dp.start_polling(bot, allowed_updates=["message", "callback_query"])

if __name__ == "__main__":
    asyncio.run(main())
