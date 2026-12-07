
import asyncio
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, BotCommand,
    InlineKeyboardMarkup, InlineKeyboardButton
)

# ================= НАСТРОЙКИ =================

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
DB_PATH = os.getenv("DB_PATH", "bot.db")

REF_REWARD = Decimal("2")
MIN_WITHDRAW = Decimal("30")

RATES = {
    "VPN": {"TikTok": Decimal("5"), "YouTube Shorts": Decimal("2.5")},
    "AI-контент": {"TikTok": Decimal("3"), "YouTube Shorts": Decimal("1.5")},
    "Нарезки": {"TikTok": Decimal("2"), "YouTube Shorts": Decimal("1")}
}

if not TOKEN or not ADMIN_IDS:
    raise RuntimeError("Укажи BOT_TOKEN и ADMIN_IDS в Railway Variables")

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

# ================= БАЗА ДАННЫХ =================

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    balance TEXT NOT NULL DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS referrals (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    username TEXT,
    category TEXT NOT NULL,
    platform TEXT NOT NULL,
    rate TEXT NOT NULL,
    video_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    submitted_at TEXT NOT NULL,
    accepted_at TEXT,
    reminder_sent INTEGER DEFAULT 0,
    rejection_reason TEXT,
    views INTEGER DEFAULT 0,
    reward TEXT DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount TEXT NOT NULL,
    address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);
""")
db.commit()


# ================= ВСПОМОГАТЕЛЬНОЕ =================

def now():
    return datetime.now(timezone.utc).isoformat()


def money(value):
    return f"${Decimal(str(value)):,.2f}"


def get_user(uid, username=None):
    db.execute(
        "INSERT OR IGNORE INTO users(tg_id, username) VALUES(?, ?)",
        (uid, username)
    )
    if username:
        db.execute("UPDATE users SET username=? WHERE tg_id=?", (username, uid))
    db.commit()
    return db.execute("SELECT * FROM users WHERE tg_id=?", (uid,)).fetchone()


def balance(uid):
    user = get_user(uid)
    return Decimal(user["balance"])


def add_transaction(uid, amount, description):
    db.execute(
        "INSERT INTO transactions(user_id, amount, description, created_at) VALUES(?,?,?,?)",
        (uid, str(amount), description, now())
    )
    db.commit()


def add_balance(uid, amount, description):
    get_user(uid)
    current = balance(uid)
    new = current + Decimal(str(amount))
    db.execute("UPDATE users SET balance=? WHERE tg_id=?", (str(new), uid))
    add_transaction(uid, amount, description)


async def notify_user(uid, text):
    try:
        await bot.send_message(uid, text)
    except Exception:
        pass


async def notify_admins(text, keyboard=None):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=keyboard)
        except Exception:
            pass


def is_admin(uid):
    return uid in ADMIN_IDS


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Подать ролик", callback_data="submit")],
        [
            InlineKeyboardButton(text="💰 Баланс", callback_data="balance"),
            InlineKeyboardButton(text="👥 Рефералы", callback_data="ref")
        ],
        [
            InlineKeyboardButton(text="📋 Мои заявки", callback_data="videos"),
            InlineKeyboardButton(text="📜 История", callback_data="history")
        ],
        [InlineKeyboardButton(text="💳 Запросить вывод", callback_data="withdraw")]
    ])


def cancel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
    ])


def category_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"cat:{x}")]
        for x in RATES
    ] + [[InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]])


def platform_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"platform:{x}")]
        for x in ("TikTok", "YouTube Shorts")
    ] + [[InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]])


def video_admin_keyboard(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Принять", callback_data=f"accept:{video_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject:{video_id}")
        ]
    ])


def final_keyboard(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💵 Начислить", callback_data=f"final:{video_id}"),
            InlineKeyboardButton(text="Закрыть без оплаты", callback_data=f"expire:{video_id}")
        ]
    ])


# ================= СОСТОЯНИЯ =================

class Submit(StatesGroup):
    category = State()
    platform = State()
    link = State()


class Reject(StatesGroup):
    reason = State()


class FinalCheck(StatesGroup):
    views = State()


class Withdraw(StatesGroup):
    amount = State()
    address = State()


# ================= СТАТИСТИКА И МЕНЮ =================

async def dashboard(uid):
    get_user(uid)
    counts = db.execute("""
        SELECT
        COUNT(*) AS total,
        SUM(status='pending') AS pending,
        SUM(status='waiting') AS waiting,
        SUM(status='rejected') AS rejected,
        SUM(status='paid') AS paid
        FROM videos WHERE user_id=?
    """, (uid,)).fetchone()

    paid = db.execute("""
        SELECT COALESCE(SUM(CAST(amount AS REAL)),0)
        FROM withdrawals WHERE user_id=? AND status='approved'
    """, (uid,)).fetchone()[0]

    return (
        f"💰 Баланс: <b>{money(balance(uid))}</b>\n"
        f"💸 Выплачено: <b>{money(paid)}</b>\n\n"
        f"📊 Всего заявок: <b>{counts['total'] or 0}</b>\n"
        f"🕓 На рассмотрении: <b>{counts['pending'] or 0}</b>\n"
        f"⏳ Принято, ждут проверки: <b>{counts['waiting'] or 0}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected'] or 0}</b>\n"
        f"✅ Оплачено за ролики: <b>{counts['paid'] or 0}</b>"
    )


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    get_user(uid, message.from_user.username)

    args = message.text.split(maxsplit=1)
    if len(args) > 1 and args[1].isdigit():
        referrer = int(args[1])
        if referrer != uid:
            exists = db.execute(
                "SELECT 1 FROM referrals WHERE user_id=?", (uid,)
            ).fetchone()
            if not exists and get_user(referrer):
                db.execute(
                    "INSERT INTO referrals(user_id, referrer_id) VALUES(?,?)",
                    (uid, referrer)
                )
                db.commit()

    await message.answer(
        "👋 Добро пожаловать!\n\n" + await dashboard(uid),
        reply_markup=main_menu()
    )


@dp.message(Command("menu"))
async def menu_command(message: Message):
    await message.answer(
        await dashboard(message.from_user.id),
        reply_markup=main_menu()
    )


@dp.callback_query(F.data == "cancel")
async def cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "Действие отменено.\n\n" + await dashboard(call.from_user.id),
        reply_markup=main_menu()
    )
    await call.answer()


# ================= ПОДАЧА РОЛИКА =================

@dp.callback_query(F.data == "submit")
async def submit_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(Submit.category)
    await call.message.answer("Выбери категорию:", reply_markup=category_keyboard())
    await call.answer()


@dp.callback_query(F.data.startswith("cat:"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.split(":", 1)[1]
    if category not in RATES:
        await call.answer("Неизвестная категория", show_alert=True)
        return
    await state.update_data(category=category)
    await state.set_state(Submit.platform)
    await call.message.answer("Выбери платформу:", reply_markup=platform_keyboard())
    await call.answer()


@dp.callback_query(F.data.startswith("platform:"))
async def choose_platform(call: CallbackQuery, state: FSMContext):
    platform = call.data.split(":", 1)[1]
    if platform not in ("TikTok", "YouTube Shorts"):
        await call.answer("Неизвестная платформа", show_alert=True)
        return
    await state.update_data(platform=platform)
    await state.set_state(Submit.link)
    await call.message.answer(
        "Отправь ссылку на ролик. Можно отправить URL текстом.",
        reply_markup=cancel_keyboard()
    )
    await call.answer()


@dp.message(Submit.link)
async def receive_link(message: Message, state: FSMContext):
    link = (message.text or "").strip()
    if not link.startswith(("https://", "http://")):
        await message.answer("Отправь корректную ссылку, начинающуюся с https://")
        return

    data = await state.get_data()
    uid = message.from_user.id
    duplicate = db.execute(
        "SELECT id FROM videos WHERE user_id=? AND video_url=?",
        (uid, link)
    ).fetchone()

    if duplicate:
        await message.answer("Эта ссылка уже была отправлена.")
        await state.clear()
        return

    rate = RATES[data["category"]][data["platform"]]
    cursor = db.execute("""
        INSERT INTO videos(
            user_id, username, category, platform, rate,
            video_url, status, submitted_at
        ) VALUES(?,?,?,?,?,?,?,?)
    """, (
        uid, message.from_user.username or str(uid),
        data["category"], data["platform"], str(rate),
        link, "pending", now()
    ))
    db.commit()
    video_id = cursor.lastrowid

    keyboard = video_admin_keyboard(video_id)
    text = (
        f"📥 <b>Новая заявка #{video_id}</b>\n"
        f"Пользователь: {uid}\n"
        f"Категория: {data['category']}\n"
        f"Платформа: {data['platform']}\n"
        f"Ставка: {money(rate)} за 10 000 просмотров\n"
        f"Ссылка: {link}"
    )
    await notify_admins(text, keyboard)
    await state.clear()
    await message.answer(
        f"✅ Заявка #{video_id} отправлена администраторам.",
        reply_markup=main_menu()
    )


# ================= ПРИНЯТИЕ / ОТКЛОНЕНИЕ =================

@dp.callback_query(F.data.startswith("accept:"))
async def accept_video(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    vid = int(call.data.split(":")[1])
    cursor = db.execute("""
        UPDATE videos SET status='waiting', accepted_at=?
        WHERE id=? AND status='pending'
    """, (now(), vid))
    db.commit()

    if cursor.rowcount == 0:
        await call.answer("Заявка уже обработана", show_alert=True)
        return

    video = db.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    await notify_user(
        video["user_id"],
        f"✅ Заявка #{vid} принята!\n"
        "Через 7 дней администратор проверит просмотры."
    )
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Заявка принята")


@dp.callback_query(F.data.startswith("reject:"))
async def reject_video(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    vid = int(call.data.split(":")[1])
    await state.update_data(video_id=vid)
    await state.set_state(Reject.reason)
    await call.message.answer(f"Напиши причину отклонения заявки #{vid}:")
    await call.answer()


@dp.message(Reject.reason)
async def reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    vid = data["video_id"]
    reason = (message.text or "").strip()[:500]

    cursor = db.execute("""
        UPDATE videos SET status='rejected', rejection_reason=?
        WHERE id=? AND status='pending'
    """, (reason, vid))
    db.commit()

    if cursor.rowcount:
        video = db.execute("SELECT user_id FROM videos WHERE id=?", (vid,)).fetchone()
        await notify_user(
            video["user_id"],
            f"❌ Заявка #{vid} отклонена.\nПричина: {reason}"
        )
        await message.answer("Заявка отклонена.")
    else:
        await message.answer("Заявка уже обработана.")
    await state.clear()


# ================= НАПОМИНАНИЕ ЧЕРЕЗ 7 ДНЕЙ =================

async def reminder_worker():
    while True:
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
            rows = db.execute("""
                SELECT * FROM videos
                WHERE status='waiting'
                AND accepted_at<=?
                AND reminder_sent=0
            """, (cutoff,)).fetchall()

            for video in rows:
                keyboard = final_keyboard(video["id"])
                await notify_admins(
                    f"⏰ <b>Пора проверить ролик #{video['id']}</b>\n"
                    f"Пользователь: {video['user_id']}\n"
                    f"Категория: {video['category']}\n"
                    f"Платформа: {video['platform']}\n"
                    f"Ставка: {money(video['rate'])} за 10 000\n"
                    f"Ссылка: {video['video_url']}",
                    keyboard
                )
                db.execute(
                    "UPDATE videos SET reminder_sent=1 WHERE id=?",
                    (video["id"],)
                )
                db.commit()
        except Exception as e:
            print("Ошибка напоминаний:", e)
        await asyncio.sleep(60)


# ================= ФИНАЛЬНАЯ ПРОВЕРКА =================

@dp.callback_query(F.data.startswith("final:"))
async def final_check(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    vid = int(call.data.split(":")[1])
    await state.update_data(video_id=vid)
    await state.set_state(FinalCheck.views)
    await call.message.answer(f"Введи количество просмотров для заявки #{vid}:")
    await call.answer()


@dp.message(FinalCheck.views)
async def receive_views(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    try:
        views = int((message.text or "").strip())
        if views < 0:
            raise ValueError
    except ValueError:
        await message.answer("Введи целое неотрицательное число просмотров.")
        return

    data = await state.get_data()
    vid = data["video_id"]
    video = db.execute(
        "SELECT * FROM videos WHERE id=? AND status='waiting'", (vid,)
    ).fetchone()

    if not video:
        await message.answer("Заявка не найдена или уже обработана.")
        await state.clear()
        return

    reward = (
        Decimal(video["rate"]) * Decimal(views) / Decimal(10000)
    ).quantize(Decimal("0.01"))

    cursor = db.execute("""
        UPDATE videos SET status='paid', views=?, reward=?
        WHERE id=? AND status='waiting'
    """, (views, str(reward), vid))
    db.commit()

    if cursor.rowcount == 0:
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    add_balance(video["user_id"], reward, f"Оплата ролика #{vid}")
    await notify_user(
        video["user_id"],
        f"✅ Ролик #{vid} проверен!\n"
        f"Просмотры: {views:,}\n"
        f"Начислено: {money(reward)}\n"
        f"Баланс: {money(balance(video['user_id']))}"
    )
    await message.answer(f"Начислено {money(reward)} пользователю {video['user_id']}.")
    await state.clear()


@dp.callback_query(F.data.startswith("expire:"))
async def expire_video(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    vid = int(call.data.split(":")[1])
    cursor = db.execute("""
        UPDATE videos SET status='expired'
        WHERE id=? AND status='waiting'
    """, (vid,))
    db.commit()
    if cursor.rowcount:
        video = db.execute("SELECT user_id FROM videos WHERE id=?", (vid,)).fetchone()
        await notify_user(video["user_id"], f"Заявка #{vid} закрыта без начисления.")
        await call.answer("Закрыто")
    else:
        await call.answer("Заявка уже обработана", show_alert=True)


# ================= БАЛАНС И РЕФЕРАЛЫ =================

@dp.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):
    await call.message.answer(
        f"💰 Твой баланс: <b>{money(balance(call.from_user.id))}</b>"
    )
    await call.answer()


@dp.callback_query(F.data == "ref")
async def show_ref(call: CallbackQuery):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={call.from_user.id}"
    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (call.from_user.id,)
    ).fetchone()[0]
    await call.message.answer(
        f"👥 Твоя реферальная ссылка:\n{link}\n\n"
        f"Приглашено: {count}\n"
        f"Вознаграждение за приглашение: {money(REF_REWARD)}"
    )
    await call.answer()


# ================= МОИ ЗАЯВКИ =================

@dp.callback_query(F.data == "videos")
async def my_videos(call: CallbackQuery):
    rows = db.execute("""
        SELECT * FROM videos WHERE user_id=?
        ORDER BY id DESC LIMIT 15
    """, (call.from_user.id,)).fetchall()

    if not rows:
        await call.message.answer("У тебя пока нет заявок.")
    else:
        lines = ["📋 <b>Последние заявки:</b>"]
        for v in rows:
            lines.append(
                f"\n#{v['id']} — {v['category']} / {v['platform']}\n"
                f"Статус: {v['status']}\n"
                f"Начислено: {money(v['reward'])}"
            )
        await call.message.answer("\n".join(lines))
    await call.answer()


# ================= ИСТОРИЯ =================

@dp.callback_query(F.data == "history")
async def history(call: CallbackQuery):
    rows = db.execute("""
        SELECT * FROM transactions WHERE user_id=?
        ORDER BY id DESC LIMIT 15
    """, (call.from_user.id,)).fetchall()

    if not rows:
        await call.message.answer("История пока пуста.")
    else:
        lines = ["📜 <b>История операций:</b>"]
        for r in rows:
            lines.append(
                f"\n{money(r['amount'])} — {r['description']}"
            )
        await call.message.answer("\n".join(lines))
    await call.answer()


# ================= ЗАПРОС ВЫВОДА =================

@dp.callback_query(F.data == "withdraw")
async def withdraw_start(call: CallbackQuery, state: FSMContext):
    current = balance(call.from_user.id)
    if current < MIN_WITHDRAW:
        await call.answer(
            f"Минимальная сумма вывода {money(MIN_WITHDRAW)}",
            show_alert=True
        )
        return
    await state.set_state(Withdraw.amount)
    await call.message.answer(
        f"Доступно: {money(current)}\n"
        f"Минимальный вывод: {money(MIN_WITHDRAW)}\n"
        "Введи сумму в USD:"
    )
    await call.answer()


@dp.message(Withdraw.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal((message.text or "").replace(",", "."))
        if amount <= 0 or amount < MIN_WITHDRAW:
            raise ValueError
        if amount > balance(message.from_user.id):
            await message.answer("Недостаточно средств на балансе.")
            return
    except (ValueError, InvalidOperation):
        await message.answer("Введи корректную сумму не меньше минимальной.")
        return

    await state.update_data(amount=str(amount))
    await state.set_state(Withdraw.address)
    await message.answer(
        "Укажи способ получения или реквизиты для связи с администратором.\n"
        "Не отправляй пароли, коды подтверждения или данные для входа."
    )


@dp.message(Withdraw.address)
async def withdraw_address(message: Message, state: FSMContext):
    address = (message.text or "").strip()
    if len(address) < 3:
        await message.answer("Укажи корректные данные.")

        return

    data = await state.get_data()
    amount = Decimal(data["amount"])
    uid = message.from_user.id

    current = balance(uid)
    if amount > current:
        await message.answer("Недостаточно средств.")
        await state.clear()
        return

    db.execute(
        "UPDATE users SET balance=? WHERE tg_id=?",
        (str(current - amount), uid)
    )
    cursor = db.execute("""
        INSERT INTO withdrawals(user_id, amount, address, status, created_at)
        VALUES(?,?,?,?,?)
    """, (uid, str(amount), address, "pending", now()))
    wid = cursor.lastrowid
    add_transaction(uid, -amount, f"Резерв вывода #{wid}")
    db.commit()

    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"wapprove:{wid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wreject:{wid}")
    ]])
    await notify_admins(
        f"💳 <b>Запрос вывода #{wid}</b>\n"
        f"Пользователь: {uid}\n"
        f"Сумма: {money(amount)}\n"
        f"Данные: {address}",
        keyboard
    )
    await message.answer(
        f"Запрос #{wid} отправлен администраторам.\n"
        f"Зарезервировано: {money(amount)}",
        reply_markup=main_menu()
    )
    await state.clear()


@dp.callback_query(F.data.startswith("wapprove:"))
async def withdraw_approve(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    wid = int(call.data.split(":")[1])
    cursor = db.execute("""
        UPDATE withdrawals SET status='approved'
        WHERE id=? AND status='pending'
    """, (wid,))
    db.commit()
    if not cursor.rowcount:
        await call.answer("Уже обработано", show_alert=True)
        return

    w = db.execute("SELECT * FROM withdrawals WHERE id=?",
    (wid,)).fetchone()
    add_transaction(w["user_id"], 0, f"Вывод #{wid} подтверждён администратором")
    await notify_user(
        w["user_id"],
        f"✅ Запрос вывода #{wid} на {money(w['amount'])} подтверждён."
    )
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Подтверждено")


@dp.callback_query(F.data.startswith("wreject:"))
async def withdraw_reject(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return
    wid = int(call.data.split(":")[1])
    w = db.execute(
        "SELECT * FROM withdrawals WHERE id=? AND status='pending'",
        (wid,)
    ).fetchone()
    if not w:
        await call.answer("Уже обработано", show_alert=True)
        return

    cursor = db.execute("""
        UPDATE withdrawals SET status='rejected'
        WHERE id=? AND status='pending'
    """, (wid,))
    db.commit()
    if cursor.rowcount:
        add_balance(w["user_id"], Decimal(w["amount"]), f"Возврат отклонённого вывода #{wid}")
        await notify_user(
            w["user_id"],
            f"❌ Запрос вывода #{wid} отклонён.\n"
            f"{money(w['amount'])} возвращено на баланс."
        )
        await call.message.edit_reply_markup(reply_markup=None)
        await call.answer("Отклонено")


# ================= АДМИН КОМАНДЫ =================

@dp.message(Command("admin"))
async def admin_stats(message: Message):
    if not is_admin(message.from_user.id):
        return
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    videos = db.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    pending = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='pending'"
    ).fetchone()[0]
    waiting = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='waiting'"
    ).fetchone()[0]
    withdrawals = db.execute(
        "SELECT COUNT(*) FROM withdrawals WHERE status='pending'"
    ).fetchone()[0]
    paid = db.execute("""
           SELECT COALESCE(SUM(CAST(amount AS REAL)),0)
        FROM withdrawals WHERE status='approved'
    """).fetchone()[0]

    await message.answer(
        "🛠 <b>Статистика администратора</b>\n\n"
        f"Пользователей: {users}\n"
        f"Всего заявок: {videos}\n"
        f"На рассмотрении: {pending}\n"
        f"Ожидают проверки: {waiting}\n"
        f"Запросы вывода: {withdrawals}\n"
        f"Подтверждено выводов: {money(paid)}"
    )


@dp.message(Command("addmoney"))
async def add_money_command(message: Message):
    if not is_admin(message.from_user.id):
        return
    args = (message.text or "").split()
    if len(args) != 3:
        await message.answer("Формат: /addmoney USER_ID AMOUNT")
        return
    try:
        uid = int(args[1])
        amount = Decimal(args[2].replace(",", "."))
        if amount <= 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        await
        message.answer("Некорректные данные.")
        return

    add_balance(uid, amount, "Ручное начисление администратора")
    await message.answer(f"Начислено {money(amount)} пользователю {uid}.")
    await notify_user(uid, f"Администратор начислил тебе {money(amount)}.")


@dp.message(Command("user"))
async def user_info(message: Message):
    if not is_admin(message.from_user.id):
        return
    args = (message.text or "").split()
    if len(args) != 2 or not args[1].isdigit():
        await message.answer("Формат: /user USER_ID")
        return
    uid = int(args[1])
    user = db.execute("SELECT * FROM users WHERE tg_id=?", (uid,)).fetchone()
    if not user:
        await message.answer("Пользователь не найден.")
        return
    await message.answer(
        f"Пользователь: {uid}\n"
        f"Username: @{user['username'] or 'нет'}\n"
        f"Баланс: {money(user['balance'])}"
    )


# ================= КОМАНДЫ
================

@dp.message(Command("balance"))
async def balance_command(message: Message):
    await message.answer(
        f"💰 Баланс: <b>{money(balance(message.from_user.id))}</b>"
    )


@dp.message(Command("ref"))
async def ref_command(message: Message):
    me = await bot.get_me()
    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (message.from_user.id,)
    ).fetchone()[0]
    await message.answer(
        f"Твоя ссылка:\nhttps://t.me/{me.username}?start={message.from_user.id}\n"
        f"Приглашено: {count}"
    )


@dp.message(Command("submit"))
async def submit_command(message: Message, state: FSMContext):
    await state.set_state(Submit.category)
    await message.answer("Выбери категорию:", reply_markup=category_keyboard())
    @dp.message(Command("withdraw"))
async def withdraw_command(message: Message, state: FSMContext):
    current = balance(message.from_user.id)
    if current < MIN_WITHDRAW:
        await message.answer(f"Минимальный вывод: {money(MIN_WITHDRAW)}")
        return
    await state.set_state(Withdraw.amount)
    await message.answer(f"Доступно: {money(current)}. Введи сумму:")


@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Отменено.", reply_markup=main_menu())


# ================= ЗАПУСК =================

async def main():
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="submit", description="Подать ролик"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Реферальная ссылка"),
        BotCommand(command="withdraw", description="Запросить вывод"),
        BotCommand(command="cancel", description="Отмена"),
        BotCommand(command="admin", description="Статистика администратора")
    ])

    worker = asyncio.create_task(reminder_worker())
    print("Бот запущен!")

    try:
        await dp.start_polling(bot)
    finally:
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
                   
