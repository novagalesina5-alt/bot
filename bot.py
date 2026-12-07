import asyncio
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F, Router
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
    if x.strip()
}
DB_PATH = os.getenv("DB_PATH", "bot.db")
REF_REWARD = Decimal(os.getenv("REF_REWARD", "2"))
MIN_WITHDRAW = Decimal(os.getenv("MIN_WITHDRAW", "30"))

if not TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в Railway Variables")

if not ADMIN_IDS:
    raise RuntimeError("Укажи ADMIN_IDS в Railway Variables")

RATES = {
    "vpn": {"tiktok": Decimal("5"), "youtube": Decimal("2.5")},
    "ai": {"tiktok": Decimal("3"), "youtube": Decimal("1.5")},
    "clips": {"tiktok": Decimal("2"), "youtube": Decimal("1")}
}

CATEGORIES = {
    "vpn": "VPN",
    "ai": "AI-контент",
    "clips": "Нарезки"
}

PLATFORMS = {
    "tiktok": "TikTok",
    "youtube": "YouTube Shorts"
}

bot = Bot(TOKEN)
dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)

# ================= БАЗА ДАННЫХ =================

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    balance TEXT DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS referrals (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER
);

CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    category TEXT,
    platform TEXT,
    rate TEXT,
    video_url TEXT,
    file_id TEXT,
    status TEXT DEFAULT 'pending',
    submitted_at TEXT,
    accepted_at TEXT,
    reminder_sent INTEGER DEFAULT 0,
    rejection_reason TEXT
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    amount TEXT,
    address TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
);
""")
db.commit()

# ================= СОСТОЯНИЯ =================

class Submit(StatesGroup):
    category = State()
    platform = State()
    video = State()

class Withdraw(StatesGroup):
    amount = State()
    address = State()

class Reject(StatesGroup):
    reason = State()

class FinalCheck(StatesGroup):
    views = State()

# ================= КЛАВИАТУРЫ =================

def button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)

def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [button("🎬 Подать ролик", "submit")],
        [button("💰 Баланс", "balance"), button("👥 Рефералы", "ref")],
        [button("💸 Вывод USDT", "withdraw")]
    ])

def cancel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [button("❌ Отмена", "cancel")]
    ])

def category_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [button("VPN", "cat:vpn")],
        [button("AI-контент", "cat:ai")],
        [button("Нарезки", "cat:clips")],
        [button("❌ Отмена", "cancel")]
    ])

def platform_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [button("TikTok", "platform:tiktok")],
        [button("YouTube Shorts", "platform:youtube")],
        [button("❌ Отмена", "cancel")]
    ])

def video_admin_keyboard(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            button("✅ Принять", f"accept:{video_id}"),
            button("❌ Отклонить", f"reject:{video_id}")
        ]
    ])

def final_keyboard(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            button("💰 Оплатить", f"pay:{video_id}"),
            button("❌ Не оплачивать", f"expire:{video_id}")
        ]
    ])

def withdrawal_keyboard(withdrawal_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            button("✅ Выплачено", f"paid:{withdrawal_id}"),
            button("❌ Отклонить", f"wreject:{withdrawal_id}")
        ]
    ])

# ================= ФУНКЦИИ =================

def is_admin(user_id):
    return user_id in ADMIN_IDS

def get_user(user_id):
    return db.execute(
        "SELECT * FROM users WHERE tg_id=?",
        (user_id,)
    ).fetchone()

def ensure_user(user_id, username=None):
    db.execute(
        "INSERT OR IGNORE INTO users (tg_id, username) VALUES (?, ?)",
        (user_id, username)
    )
    db.execute(
        "UPDATE users SET username=? WHERE tg_id=?",
        (username, user_id)
    )
    db.commit()

def add_balance(user_id, amount):
    db.execute(
        "UPDATE users SET balance=? WHERE tg_id=?",
        (str(Decimal(get_user(user_id)["balance"]) + Decimal(amount)), user_id)
    )
    db.commit()

async def notify_admins(text, keyboard=None):
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, reply_markup=keyboard)
        except Exception as e:
            print("Ошибка отправки админу:", e)

# ================= КОМАНДЫ =================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user.id, message.from_user.username)

    args = message.text.split(maxsplit=1)
    if len(args) > 1 and args[1].isdigit():
        referrer = int(args[1])
        if referrer != message.from_user.id and not get_referral(message.from_user.id):
            if get_user(referrer):
                db.execute(
                    "INSERT INTO referrals VALUES (?, ?)",
                    (message.from_user.id, referrer)
                )
                db.commit()
                add_balance(referrer, REF_REWARD)

    await message.answer(
        "Привет! 👋\n\nВыбери действие:",
        reply_markup=main_menu()
    )

def get_referral(user_id):
    return db.execute(
        "SELECT * FROM referrals WHERE user_id=?",
        (user_id,)
    ).fetchone()

@router.message(Command("submit"))
async def cmd_submit(message: Message, state: FSMContext):
    ensure_user(message.from_user.id, message.from_user.username)
    await state.set_state(Submit.category)
    await message.answer("Выбери категорию:", reply_markup=category_keyboard())

@router.message(Command("balance"))
async def cmd_balance(message: Message):
    ensure_user(message.from_user.id, message.from_user.username)
    user = get_user(message.from_user.id)
    await message.answer(f"💰 Баланс: {user['balance']} USDT")

@router.message(Command("ref"))
async def cmd_ref(message: Message):
    ensure_user(message.from_user.id, message.from_user.username)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={message.from_user.id}"
    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (message.from_user.id,)
    ).fetchone()[0]
    await message.answer(
        f"👥 Твоя ссылка:\n{link}\n\nПриглашено: {count}\n"
        f"Награда: {REF_REWARD} USDT"
    )

@router.message(Command("withdraw"))
async def cmd_withdraw(message: Message, state: FSMContext):
    ensure_user(message.from_user.id, message.from_user.username)
    await state.set_state(Withdraw.amount)
    await message.answer(
        f"Минимальный вывод: {MIN_WITHDRAW} USDT.\nВведи сумму:",
        reply_markup=cancel_keyboard()
    )

@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=main_menu())

# ================= CALLBACK МЕНЮ =================

@router.callback_query(F.data == "cancel")
async def cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer("Отменено")
    await callback.message.answer("Главное меню:", reply_markup=main_menu())

@router.callback_query(F.data == "submit")
async def submit(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Submit.category)
    await callback.answer()
    await callback.message.answer("Выбери категорию:", reply_markup=category_keyboard())

@router.callback_query(F.data == "balance")
async def balance(callback: CallbackQuery):
    ensure_user(callback.from_user.id, callback.from_user.username)
    user = get_user(callback.from_user.id)
    await callback.answer()
    await callback.message.answer(f"💰 Баланс: {user['balance']} USDT")

@router.callback_query(F.data == "ref")
async def ref(callback: CallbackQuery):
    ensure_user(callback.from_user.id, callback.from_user.username)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={callback.from_user.id}"
    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (callback.from_user.id,)
    ).fetchone()[0]
    await callback.answer()
    await callback.message.answer(
        f"👥 Твоя ссылка:\n{link}\n\nПриглашено: {count}\n"
        f"Награда: {REF_REWARD} USDT"
    )

@router.callback_query(F.data == "withdraw")
async def withdraw(callback: CallbackQuery, state: FSMContext):
    ensure_user(callback.from_user.id, callback.from_user.username)
    await state.set_state(Withdraw.amount)
    await callback.answer()
    await callback.message.answer(
        f"Минимальный вывод: {MIN_WITHDRAW} USDT.\nВведи сумму:",
        reply_markup=cancel_keyboard()
    )

# ================= ВЫБОР КАТЕГОРИИ =================

@router.callback_query(F.data.startswith("cat:"))
async def choose_category(callback: CallbackQuery, state: FSMContext):
    category = callback.data.split(":")[1]
    if category not in RATES:
        await callback.answer("Ошибка категории", show_alert=True)
        return
    await state.update_data(category=category)
    await state.set_state(Submit.platform)
    await callback.answer()
    await callback.message.answer("Выбери платформу:", reply_markup=platform_keyboard())

@router.callback_query(F.data.startswith("platform:"))
async def choose_platform(callback: CallbackQuery, state: FSMContext):
    platform = callback.data.split(":")[1]
    if platform not in ("tiktok", "youtube"):
        await callback.answer("Ошибка платформы", show_alert=True)
        return
    await state.update_data(platform=platform)
    await state.set_state(Submit.video)
    await callback.answer()
    await callback.message.answer(
        "Отправь ссылку на ролик или видеофайл. Минимальная длина видео — 15 секунд.",
        reply_markup=cancel_keyboard()
    )

# ================= СОХРАНЕНИЕ РОЛИКА =================

async def save_video(user_id, username, data, link=None, file_id=None):
    rate = RATES[data["category"]][data["platform"]]
    cursor = db.execute(
        """
        INSERT INTO videos (
            user_id, username, category, platform, rate,
            video_url, file_id, submitted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id, username, data["category"], data["platform"],
            str(rate), link, file_id, datetime.now(timezone.utc).isoformat()
        )
    )
    db.commit()
    return cursor.lastrowid, rate

async def send_video_admins(video_id, message, data, rate, link=None):
    text = (
        f"🎬 ЗАЯВКА #{video_id}\n\n"
        f"Пользователь: @{message.from_user.username or 'нет'}\n"
        f"ID: {message.from_user.id}\n"
        f"Категория: {CATEGORIES[data['category']]}\n"
        f"Платформа: {PLATFORMS[data['platform']]}\n"
        f"Ставка: {rate} USDT за 10 000 просмотров\n"
        f"Ссылка: {link or 'Видео прикреплено'}"
    )
    await notify_admins(text, video_admin_keyboard(video_id))

@router.message(Submit.video, F.text)
async def receive_link(message: Message, state: FSMContext):
    link = message.text.strip()
    if not link.startswith(("https://", "http://")):
        await message.answer("Отправь корректную ссылку.")
        return

    if db.execute("SELECT id FROM videos WHERE video_url=?", (link,)).fetchone():
        await message.answer("Этот ролик уже отправляли.")
        await state.clear()
        return

    data = await state.get_data()
    video_id, rate = await save_video(
        message.from_user.id, message.from_user.username, data, link=link
    )
    await state.clear()
    await message.answer(f"✅ Ролик отправлен! Заявка #{video_id}.")
    await send_video_admins(video_id, message, data, rate, link)

@router.message(Submit.video, F.video)
async def receive_file(message: Message, state: FSMContext):
    video = message.video
    if video.duration < 15:
        await message.answer("Видео должно быть не короче 15 секунд.")
        return

    if db.execute("SELECT id FROM videos WHERE file_id=?", (video.file_id,)).fetchone():
        await message.answer("Это видео уже отправляли.")
        await state.clear()
        return

    data = await state.get_data()
    video_id, rate = await save_video(
        message.from_user.id, message.from_user.username,
        data, file_id=video.file_id
    )
    await state.clear()
    await message.answer(f"✅ Видео отправлено! Заявка #{video_id}.")

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_video(
                admin_id, video.file_id,
                caption=(
                    f"Заявка #{video_id}\n"
                    f"Пользователь: {message.from_user.id}\n"
                    f"Категория: {CATEGORIES[data['category']]}\n"
                    f"Платформа: {PLATFORMS[data['platform']]}\n"
                    f"Ставка: {rate} USDT за 10 000 просмотров"
                ),
                reply_markup=video_admin_keyboard(video_id)
            )
        except Exception as e:
            print(e)

# ================= ПРИНЯТИЕ И ОТКЛОНЕНИЕ =================

@router.callback_query(F.data.startswith("accept:"))
async def accept_video(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    video_id = int(callback.data.split(":")[1])
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return

    db.execute(
        """
        UPDATE videos SET status='waiting', accepted_at=?
        WHERE id=? AND status='pending'
        """,
        (datetime.now(timezone.utc).isoformat(), video_id)
    )
    db.commit()

    await callback.answer("Принято")
    await callback.message.edit_reply_markup(reply_markup=None)
    try:
        await bot.send_message(
            row["user_id"],
            f"✅ Ролик #{video_id} принят. Через 7 дней будет финальная проверка."
        )
    except Exception:
        pass

@router.callback_query(F.data.startswith("reject:"))
async def reject_video(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    video_id = int(callback.data.split(":")[1])
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return

    await state.set_state(Reject.reason)
    await state.update_data(video_id=video_id)
    await callback.answer()
    await callback.message.answer(
        f"Напиши причину отклонения заявки #{video_id}:",
        reply_markup=cancel_keyboard()
    )

@router.message(Reject.reason, F.text)
async def reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    video_id = data["video_id"]
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()

    if not row or row["status"] != "pending":
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    reason = message.text.strip()
    db.execute(
        """
        UPDATE videos SET status='rejected', rejection_reason=?
        WHERE id=? AND status='pending'
        """,
        (reason, video_id)
    )
    db.commit()
    await state.clear()
    await message.answer("Заявка отклонена.")

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ Ролик #{video_id} отклонён.\nПричина: {reason}"
        )
    except Exception:
        pass

# ================= ПРОВЕРКА ЧЕРЕЗ 7 ДНЕЙ =================

async def reminder_worker():
    while True:
        try:
            now = datetime.now(timezone.utc)
            rows = db.execute(
                "SELECT * FROM videos WHERE status='waiting' AND reminder_sent=0"
            ).fetchall()

            for row in rows:
                accepted = datetime.fromisoformat(row["accepted_at"])
                if now - accepted < timedelta(days=7):
                    continue

                await notify_admins(
                    f"⏰ ФИНАЛЬНАЯ ПРОВЕРКА #{row['id']}\n"
                    f"Пользователь: {row['user_id']}\n"
                    f"Ставка: {row['rate']} USDT за 10 000 просмотров\n"
                    "Нажми оплатить и введи просмотры.",
                    final_keyboard(row["id"])
                )
                db.execute(
                    "UPDATE videos SET reminder_sent=1 WHERE id=?",
                    (row["id"],)
                )
                db.commit()
        except Exception as e:
            print("Ошибка проверки:", e)

        await asyncio.sleep(60)

@router.callback_query(F.data.startswith("pay:"))
async def pay_video(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    video_id = int(callback.data.split(":")[1])
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()

    if not row or row["status"] != "waiting":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return

    await state.set_state(FinalCheck.views)
    await state.update_data(video_id=video_id)
    await callback.answer()
    await callback.message.answer(f"Введи количество просмотров для заявки #{video_id}:")

@router.message(FinalCheck.views, F.text)
async def finish_payment(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        views = int(message.text.strip())
        if views < 0:
            raise ValueError
    except ValueError:
        await message.answer("Введи целое число просмотров.")
        return

    data = await state.get_data()
    video_id = data["video_id"]
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()

    if not row or row["status"] != "waiting":
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    amount = Decimal(row["rate"]) * Decimal(views) / Decimal(10000)

    db.execute(
        "UPDATE videos SET status='paid' WHERE id=? AND status='waiting'",
        (video_id,)
    )
    db.commit()
    add_balance(row["user_id"], amount)
    await state.clear()

    await message.answer(
        f"Заявка #{video_id} обработана.\n"
        f"Просмотры: {views}\nНачислено: {amount} USDT"
    )
    try:
        await bot.send_message(
            row["user_id"],
            f"🎉 Ролик #{video_id} проверен!\n"
            f"Просмотры: {views}\nНачислено: {amount} USDT."
        )
    except Exception:
        pass

@router.callback_query(F.data.startswith("expire:"))
async def expire_video(callback: CallbackQuery):
    if not is
