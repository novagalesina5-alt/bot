
import asyncio
import logging
import os
import sqlite3
import html
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder


# ============== НАСТРОЙКИ ==============

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

DB_PATH = os.getenv("DB_PATH", "bot.db")
MIN_WITHDRAW = Decimal("30")

RATES = {
    "vpn": {"TikTok": Decimal("5"), "YouTube Shorts": Decimal("2.5")},
    "ai": {"TikTok": Decimal("3"), "YouTube Shorts": Decimal("1.5")},
    "clips": {"TikTok": Decimal("2"), "YouTube Shorts": Decimal("1")}
}

CATEGORIES = {
    "vpn": "🔐 VPN",
    "ai": "🤖 AI-контент",
    "clips": "🎬 Нарезки"
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("LollyPopVPN")

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

if not ADMIN_IDS:
    raise RuntimeError("Не задан ADMIN_IDS")


# ============== БОТ ==============

bot = Bot(
    BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)


# ============== БАЗА ДАННЫХ ==============

db = sqlite3.connect(DB_PATH, timeout=30)
db.row_factory = sqlite3.Row

db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA busy_timeout=30000")

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    balance TEXT DEFAULT '0'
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
    media_type TEXT,
    status TEXT DEFAULT 'pending',
    submitted_at TEXT,
    accepted_at TEXT,
    reminder_sent INTEGER DEFAULT 0,
    rejection_reason TEXT,
    views INTEGER DEFAULT 0,
    reward TEXT DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    amount TEXT,
    address TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    amount TEXT,
    description TEXT,
    created_at TEXT
);
""")

db.commit()


# ============== МИГРАЦИЯ СТАРОЙ БАЗЫ ==============

def columns(table):
    return {
        row["name"]
        for row in db.execute(f"PRAGMA table_info({table})")
    }


def add_column(table, name, definition):
    if name not in columns(table):
        db.execute(
            f"ALTER TABLE {table} ADD COLUMN {name} {definition}"
        )


# Сохраняем старые данные.
add_column("users", "balance", "TEXT DEFAULT '0'")
add_column("users", "username", "TEXT")

add_column("videos", "views", "INTEGER DEFAULT 0")
add_column("videos", "reward", "TEXT DEFAULT '0'")
add_column("videos", "rejection_reason", "TEXT")
add_column("videos", "accepted_at", "TEXT")
add_column("videos", "reminder_sent", "INTEGER DEFAULT 0")
add_column("videos", "file_id", "TEXT")
add_column("videos", "media_type", "TEXT")

db.commit()


# ============== СОСТОЯНИЯ ==============

class SubmitVideo(StatesGroup):
    category = State()
    platform = State()
    video = State()


class Withdraw(StatesGroup):
    amount = State()
    address = State()


class RejectVideo(StatesGroup):
    reason = State()


class FinalReview(StatesGroup):
    views = State()
    amount = State()
    comment = State()


class AdminBalance(StatesGroup):
    user_id = State()
    amount = State()


# ============== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ==============

def now():
    return datetime.now(timezone.utc).isoformat()


def money(value):
    value = Decimal(str(value))
    return f"${value:.2f}"


def get_user(user_id):
    return db.execute(
        "SELECT * FROM users WHERE tg_id = ?",
        (user_id,)
    ).fetchone()


def ensure_user(user_id, username=None):
    user = get_user(user_id)

    if user is None:
        user_columns = columns("users")

        data = {
            "tg_id": user_id,
            "username": username,
            "balance": "0"
        }

        # Совместимость со старой таблицей с ref_code.
        if "ref_code" in user_columns:
            data["ref_code"] = "disabled_" + str(user_id)

        names = list(data.keys())
        placeholders = ", ".join("?" for _ in names)

        db.execute(
            f"INSERT OR IGNORE INTO users "
            f"({', '.join(names)}) VALUES ({placeholders})",
            tuple(data[n] for n in names)
        )
    else:
        db.execute(
            "UPDATE users SET username = ? WHERE tg_id = ?",
            (username, user_id)
        )

    db.commit()


def balance(user_id):
    user = get_user(user_id)
    if not user:
        return Decimal("0")
    return Decimal(user["balance"] or "0")


def transaction(user_id, amount, description):
    db.execute("""
        INSERT INTO transactions
        (user_id, amount, description, created_at)
        VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(amount),
        description,
        now()
    ))


def is_admin(user_id):
    return user_id in ADMIN_IDS


def main_text(user_id):
    ensure_user(user_id)

    total = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id = ?",
        (user_id,)
    ).fetchone()[0]

    pending = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id = ? AND status = 'pending'",
        (user_id,)
    ).fetchone()[0]

    waiting = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id = ? AND status = 'waiting_7_days'",
        (user_id,)
    ).fetchone()[0]

    rejected = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id = ? AND status = 'rejected'",
        (user_id,)
    ).fetchone()[0]

    paid = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id = ? AND status = 'paid'",
        (user_id,)
    ).fetchone()[0]

    withdrawn = db.execute(
        "SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) "
        "FROM withdrawals WHERE user_id = ? AND status = 'paid'",
        (user_id,)
    ).fetchone()[0]

    return (
        "👋 <b>Добро пожаловать в LollyPop VPN!</b>\n\n"
        f"💰 Баланс: {money(balance(user_id))}\n"
        f"💸 Выплачено: {money(withdrawn)}\n\n"
        f"📊 Всего заявок: {total}\n"
        f"🕓 На рассмотрении: {pending}\n"
        f"⏳ Ожидают проверки: {waiting}\n"
        f"❌ Отклонено: {rejected}\n"
        f"✅ Оплачено: {paid}\n\n"
        "Выбери нужный раздел:"
    )


# ============== ГЛАВНОЕ МЕНЮ ==============

def main_keyboard():
    kb = InlineKeyboardBuilder()

    kb.button(text="📤 ПОДАТЬ ЗАЯВКУ", callback_data="submit")
    kb.button(text="💰 МОЙ БАЛАНС", callback_data="balance")
    kb.button(text="📹 МОИ ВИДЕО", callback_data="my_videos")
    kb.button(text="📜 ИСТОРИЯ ОПЕРАЦИЙ", callback_data="history")
    kb.button(text="💸 ВЫВЕСТИ ДЕНЬГИ", callback_data="withdraw")

    kb.adjust(1)
    return kb.as_markup()


def back_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Главное меню", callback_data="back_main")
    return kb.as_markup()


def cancel_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="❌ Отмена", callback_data="cancel")
    return kb.as_markup()


def category_keyboard():
    kb = InlineKeyboardBuilder()

    kb.button(text="🔐 VPN", callback_data="cat_vpn")
    kb.button(text="🤖 AI-контент", callback_data="cat_ai")
    kb.button(text="🎬 Нарезки", callback_data="cat_clips")
    kb.button(text="⬅️ Назад", callback_data="back_main")

    kb.adjust(1)
    return kb.as_markup()


def platform_keyboard():
    kb = InlineKeyboardBuilder()

    kb.button(text="🎵 TikTok", callback_data="platform_tiktok")
    kb.button(text="▶️ YouTube Shorts", callback_data="platform_youtube")
    kb.button(text="⬅️ Назад", callback_data="back_main")

    kb.adjust(1)
    return kb.as_markup()


# ============== START ==============

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    ensure_user(
        message.from_user.id,
        message.from_user.username
    )

    await message.answer(
        main_text(message.from_user.id),
        reply_markup=main_keyboard()
    )


@router.message(Command("menu"))
async def menu(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user.id, message.from_user.username)

    await message.answer(
        main_text(message.from_user.id),
        reply_markup=main_keyboard()
    )


@router.callback_query(F.data == "back_main")
async def back_main(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.edit_text(
        main_text(call.from_user.id),
        reply_markup=main_keyboard()
    )

    await call.answer()


@router.callback_query(F.data == "cancel")
async def cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.answer(
        "❌ Действие отменено.",
        reply_markup=main_keyboard()
    )

    await call.answer("Отменено")


# ============== БАЛАНС ==============

@router.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):
    uid = call.from_user.id
    ensure_user(uid, call.from_user.username)

    await call.message.answer(
        f"💰 <b>Ваш баланс:</b> {money(balance(uid))}",
        reply_markup=back_keyboard()
    )

    await call.answer()


# ============== ПОДАЧА ЗАЯВКИ ==============

@router.callback_query(F.data == "submit")
async def submit_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(SubmitVideo.category)

    await call.message.answer(
        "📤 <b>Подача заявки</b>\n\nВыбери категорию:",
        reply_markup=category_keyboard()
    )

    await call.answer()


@router.callback_query(
    F.data.in_({"cat_vpn", "cat_ai", "cat_clips"}),
    SubmitVideo.category
)
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.replace("cat_", "")

    await state.update_data(category=category)
    await state.set_state(SubmitVideo.platform)

    await call.message.answer(
        f"Выбрано: {CATEGORIES[category]}\n\nВыбери платформу:",
        reply_markup=platform_keyboard()
    )

    await call.answer()


@router.callback_query(
    F.data.in_({"platform_tiktok", "platform_youtube"}),
    SubmitVideo.platform
)
async def choose_platform(call: CallbackQuery, state: FSMContext):
    platform = (
        "TikTok"
        if call.data == "platform_tiktok"
        else "YouTube Shorts"
    )

    data = await state.get_data()
    category = data.get("category")

    if category not in RATES:
        await state.clear()
        await call.answer("Начни заново", show_alert=True)
        return

    rate = RATES[category][platform]

    await state.update_data(
        platform=platform,
        rate=str(rate)
    )

    await state.set_state(SubmitVideo.video)

    await call.message.answer(
        f"📹 Категория: {CATEGORIES[category]}\n"
        f"Платформа: {platform}\n"
        f"Ставка: {money(rate)} за 10 000 просмотров.\n\n"
        "📋 Правила:\n"
        "• Видео должно быть публичным.\n"
        "• Длительность не менее 15 секунд.\n"
        "• Видео должно оставаться доступным 7 дней.\n"
        "• Один ролик нельзя отправлять повторно.\n\n"
        "Отправь ссылку на видео:",
        reply_markup=cancel_keyboard()
    )

    await call.answer()


@router.message(SubmitVideo.video, F.text)
async def receive_video(message: Message, state: FSMContext, bot: Bot):
    url = (message.text or "").strip()

    if not url.startswith(("https://", "http://")):
        await message.answer(
            "❌ Отправь корректную ссылку.",
            reply_markup=cancel_keyboard()
        )
        return

    duplicate = db.execute(
        "SELECT id FROM videos WHERE video_url = ?",
        (url,)
    ).fetchone()

    if duplicate:
        await message.answer("❌ Эта ссылка уже отправлялась.")
        return

    data = await state.get_data()

    category = data["category"]
    platform = data["platform"]
    rate = Decimal(data["rate"])

    cur = db.execute("""
        INSERT INTO videos (
            user_id, username, category, platform,
            rate, video_url, status, submitted_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
    """, (
        message.from_user.id,
        message.from_user.username,
        category,
        platform,
        str(rate),
        url,
        now()
    ))

    db.commit()
    video_id = cur.lastrowid

    await state.clear()

    await message.answer(
        f"✅ Заявка #{video_id} успешно отправлена!",
        reply_markup=main_keyboard()
    )

    username = html.escape(message.from_user.username or "Без username")

    admin_text = (
        f"📥 <b>Новая заявка #{video_id}</b>\n\n"
        f"Пользователь: @{username}\n"
        f"ID: <code>{message.from_user.id}</code>\n"
        f"Категория: {CATEGORIES[category]}\n"
        f"Платформа: {platform}\n"
        f"Ставка: {money(rate)} за 10 000 просмотров.\n"
        f"Ссылка: {html.escape(url)}"
    )

    for admin_id in ADMIN_IDS:
        try:
            kb = InlineKeyboardBuilder()
            kb.button(
                text="✅ Принять",
                callback_data=f"accept:{video_id}"
            )
            kb.button(
                text="❌ Отклонить",
                callback_data=f"reject:{video_id}"
            )
            kb.adjust(1)

            await bot.send_message(
                admin_id,
                admin_text,
                reply_markup=kb.as_markup()
            )
        except Exception:
            logger.exception("Ошибка отправки заявки администратору")
    
# ============== АДМИН-ПАНЕЛЬ ==============

def admin_keyboard():
    kb = InlineKeyboardBuilder()

    kb.button(text="📊 Статистика", callback_data="admin_stats")
    kb.button(text="📥 Новые заявки", callback_data="admin_pending")
    kb.button(text="⏳ Ожидают проверки", callback_data="admin_waiting")
    kb.button(text="❌ Отклонённые", callback_data="admin_rejected")
    kb.button(text="✅ Оплаченные", callback_data="admin_paid")
    kb.button(text="💸 Заявки на вывод", callback_data="admin_withdrawals")
    kb.button(text="👥 Пользователи", callback_data="admin_users")
    kb.button(text="💰 Изменить баланс", callback_data="admin_balance")

    kb.adjust(1)
    return kb.as_markup()


@router.message(Command("admin"))
async def admin_panel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.clear()

    await message.answer(
        "🛠 <b>АДМИНИСТРАТИВНАЯ ПАНЕЛЬ</b>\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_keyboard()
    )


@router.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    users = db.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    total = db.execute(
        "SELECT COUNT(*) FROM videos"
    ).fetchone()[0]

    pending = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='pending'"
    ).fetchone()[0]

    waiting = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='waiting_7_days'"
    ).fetchone()[0]

    rejected = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='rejected'"
    ).fetchone()[0]

    paid = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='paid'"
    ).fetchone()[0]

    withdrawals = db.execute(
        "SELECT COUNT(*) FROM withdrawals WHERE status='pending'"
    ).fetchone()[0]

    await call.message.answer(
        "📊 <b>СТАТИСТИКА</b>\n\n"
        f"👥 Пользователей: {users}\n"
        f"📹 Всего заявок: {total}\n"
        f"📥 Новых: {pending}\n"
        f"⏳ Ожидают проверки: {waiting}\n"
        f"❌ Отклонено: {rejected}\n"
        f"✅ Оплачено: {paid}\n"
        f"💸 Заявок на вывод: {withdrawals}",
        reply_markup=admin_keyboard()
    )

    await call.answer()


# ============== СПИСКИ ЗАЯВОК ==============

async def show_video_list(call, status, title):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    rows = db.execute(
        "SELECT * FROM videos WHERE status = ? ORDER BY id DESC LIMIT 30",
        (status,)
    ).fetchall()

    if not rows:
        await call.message.answer(
            f"{title}\n\nЗаявок нет.",
            reply_markup=admin_keyboard()
        )
        await call.answer()
        return

    await call.message.answer(
        f"<b>{title}</b>\nНайдено: {len(rows)}"
    )

    for row in rows:
        text = (
            f"📹 <b>Заявка #{row['id']}</b>\n"
            f"Пользователь: <code>{row['user_id']}</code>\n"
            f"Категория: {CATEGORIES.get(row['category'], row['category'])}\n"
            f"Платформа: {row['platform']}\n"
            f"Ставка: {money(row['rate'])}\n"
            f"Ссылка: {html.escape(row['video_url'] or 'Нет ссылки')}\n"
            f"Статус: {row['status']}"
        )

        kb = InlineKeyboardBuilder()

        if status == "pending":
            kb.button(
                text="✅ Принять",
                callback_data=f"accept:{row['id']}"
            )
            kb.button(
                text="❌ Отклонить",
                callback_data=f"reject:{row['id']}"
            )

        elif status == "waiting_7_days":
            kb.button(
                text="🔍 Проверить и выплатить",
                callback_data=f"final:{row['id']}"
            )

        kb.adjust(1)

        await call.message.answer(
            text,
            reply_markup=kb.as_markup() if kb.buttons else None
        )

    await call.answer()


@router.callback_query(F.data == "admin_pending")
async def admin_pending(call: CallbackQuery):
    await show_video_list(call, "pending", "📥 НОВЫЕ ЗАЯВКИ")


@router.callback_query(F.data == "admin_waiting")
async def admin_waiting(call: CallbackQuery):
    await show_video_list(call, "waiting_7_days", "⏳ ОЖИДАЮТ ПРОВЕРКИ")


@router.callback_query(F.data == "admin_rejected")
async def admin_rejected(call: CallbackQuery):
    await show_video_list(call, "rejected", "❌ ОТКЛОНЁННЫЕ ЗАЯВКИ")


@router.callback_query(F.data == "admin_paid")
async def admin_paid(call: CallbackQuery):
    await show_video_list(call, "paid", "✅ ОПЛАЧЕННЫЕ ЗАЯВКИ")


# ============== ПРИНЯТИЕ ЗАЯВКИ ==============

@router.callback_query(F.data.startswith("accept:"))
async def accept_video(call: CallbackQuery, bot: Bot):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    cur = db.execute("""
        UPDATE videos
        SET status='waiting_7_days',
            accepted_at=?,
            reminder_sent=0
        WHERE id=? AND status='pending'
    """, (now(), video_id))

    db.commit()

    if cur.rowcount != 1:
        await call.answer("Заявка уже обработана", show_alert=True)
        return

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    try:
        await bot.send_message(
            row["user_id"],
            f"✅ <b>Заявка #{video_id} принята!</b>\n\n"
            f"Ставка: {money(row['rate'])} за 10 000 просмотров.\n"
            "Через 7 дней администратор проведёт финальную проверку."
        )
    except Exception:
        logger.exception("Не удалось уведомить пользователя")

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Заявка принята")


# ============== ОТКЛОНЕНИЕ ЗАЯВКИ ==============

@router.callback_query(F.data.startswith("reject:"))
async def reject_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    row = db.execute(
        "SELECT id FROM videos WHERE id=? AND status='pending'",
        (video_id,)
    ).fetchone()

    if not row:
        await call.answer("Заявка уже обработана", show_alert=True)
        return

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(RejectVideo.reason)

    await call.message.answer(
        f"❌ <b>Отклонение заявки #{video_id}</b>\n\n"
        "Напиши причину отказа.\n"
        "Этот комментарий получит пользователь.",
        reply_markup=cancel_keyboard()
    )

    await call.answer()


@router.message(RejectVideo.reason, F.text)
async def reject_finish(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Напиши причину отказа.")
        return

    data = await state.get_data()
    video_id = data["video_id"]

    cur = db.execute("""
        UPDATE videos
        SET status='rejected', rejection_reason=?
        WHERE id=? AND status='pending'
    """, (reason, video_id))

    db.commit()
    await state.clear()

    if cur.rowcount != 1:
        await message.answer("Заявка уже была обработана.")
        return

    row = db.execute(
        "SELECT user_id FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ <b>Заявка #{video_id} отклонена.</b>\n\n"
            f"Комментарий администратора:\n{html.escape(reason)}"
        )
    except Exception:
        logger.exception("Не удалось отправить отказ пользователю")

    await message.answer(
        f"Заявка #{video_id} отклонена.",
        reply_markup=admin_keyboard()
    )


# ============== НАПОМИНАНИЕ ЧЕРЕЗ 7 ДНЕЙ ==============

async def reminder_worker(bot: Bot):
    while True:
        try:
            rows = db.execute("""
                SELECT * FROM videos
                WHERE status='waiting_7_days'
                AND reminder_sent=0
            """).fetchall()

            for row in rows:
                if not row["accepted_at"]:
                    continue

                accepted = datetime.fromisoformat(row["accepted_at"])

                if datetime.now(timezone.utc) - accepted < timedelta(days=7):
                    continue

                kb = InlineKeyboardBuilder()

                kb.button(
                    text="🔍 Проверить и выплатить",
                    callback_data=f"final:{row['id']}"
                )

                kb.button(
                    text="❌ Отклонить",
                    callback_data=f"final_reject:{row['id']}"
                )

                kb.adjust(1)

                sent = False

                for admin_id in ADMIN_IDS:
                    try:
                        await bot.send_message(
                            admin_id,
                            f"⏰ <b>Финальная проверка #{row['id']}</b>\n\n"
                            f"Пользователь: {row['user_id']}\n"
                            f"Категория: {CATEGORIES.get(row['category'], row['category'])}\n"
                            f"Платформа: {row['platform']}\n"
                            f"Ссылка: {html.escape(row['video_url'] or '')}\n\n"
                            "Проверьте просмотры и доступность видео.",
                            reply_markup=kb.as_markup()
                        )
                        sent = True
                    except Exception:
                        logger.exception("Ошибка отправки напоминания")

                if sent:
                    db.execute(
                        "UPDATE videos SET reminder_sent=1 WHERE id=?",
                        (row["id"],)
                    )
                    db.commit()

        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Ошибка reminder_worker")

        await asyncio.sleep(60)


# ============== ФИНАЛЬНАЯ ПРОВЕРКА ==============

@router.callback_query(F.data.startswith("final:"))
async def final_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM videos WHERE id=? AND status='waiting_7_days'",
        (video_id,)
    ).fetchone()

    if not row:
        await call.answer("Заявка уже обработана", show_alert=True)
        return

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(FinalReview.views)

    await call.message.answer(
        f"🔍 <b>Финальная проверка #{video_id}</b>\n\n"
        "Введи количество просмотров видео:"
    )

    await call.answer()


@router.callback_query(F.data.startswith("final_reject:"))
async def final_reject_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    row = db.execute(
        "SELECT id FROM videos WHERE id=? AND status='waiting_7_days'",
        (video_id,)
    ).fetchone()

    if not row:
        await call.answer("Заявка уже обработана", show_alert=True)
        return

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(RejectVideo.reason)

    await call.message.answer(
        f"Напиши причину отклонения финальной проверки #{video_id}:",
        reply_markup=cancel_keyboard()
    )

    await call.answer()


@router.message(FinalReview.views, F.text)
async def final_views(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        views = int((message.text or "").replace(" ", "").replace(",", ""))
        if views < 0:
            raise ValueError
    except ValueError:
        await message.answer("Введи корректное количество просмотров.")
        return

    data = await state.get_data()
    video_id = data["video_id"]

    row = db.execute(
        "SELECT rate FROM videos WHERE id=? AND status='waiting_7_days'",
        (video_id,)
    ).fetchone()

    if not row:
        await state.clear()
        await message.answer("Заявка уже обработана.")
        return

    rate = Decimal(row["rate"])
    calculated = rate * Decimal(views) / Decimal(10000)

    await state.update_data(
        views=views,
        calculated=str(calculated)
    )

    await state.set_state(FinalReview.amount)

    await message.answer(
        f"👁 Просмотры: {views}\n"
        f"💰 Расчётная выплата: {money(calculated)}\n\n"
        "Введи окончательную сумму выплаты.\n"
        "Можно изменить её вручную.\n\n"
        "Чтобы оставить расчётную сумму, отправь 0."
    )


@router.message(FinalReview.amount, F.text)
async def final_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    try:
        amount = Decimal((message.text or "").strip().replace(",", "."))
    except InvalidOperation:
        await message.answer("Введи корректную сумму.")
        return

    if not amount.is_finite() or amount < 0:
        await message.answer("Сумма не может быть отрицательной.")
        return

    if amount == 0:
        amount = Decimal(data["calculated"])

    await state.update_data(final_amount=str(amount))
    await state.set_state(FinalReview.comment)

    await message.answer(
        f"💰 Итоговая выплата: {money(amount)}\n\n"
        "Теперь напиши комментарий пользователю.\n"
        "Если комментарий не нужен, отправь дефис: -"
)

# ============== ОКОНЧАТЕЛЬНАЯ ВЫПЛАТА ==============

@router.message(FinalReview.comment, F.text)
async def final_comment(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    video_id = data["video_id"]
    views = data["views"]
    amount = Decimal(data["final_amount"])

    comment = (message.text or "").strip()

    if comment == "-":
        comment = "Без комментария."
    if len(comment) > 1000:
        await message.answer("Комментарий слишком длинный. Максимум 1000 символов.")
        return

    db.execute("BEGIN IMMEDIATE")

    try:
        row = db.execute("""
            SELECT * FROM videos
            WHERE id=? AND status='waiting_7_days'
        """, (video_id,)).fetchone()

        if not row:
            db.rollback()
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        user = db.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (row["user_id"],)
        ).fetchone()

        if not user:
            db.rollback()
            await message.answer("Пользователь не найден.")
            return

        new_balance = Decimal(user["balance"]) + amount

        db.execute("""
            UPDATE users SET balance=?
            WHERE tg_id=?
        """, (str(new_balance), row["user_id"]))

        db.execute("""
            UPDATE videos
            SET status='paid',
                views=?,
                reward=?,
                rejection_reason=?
            WHERE id=? AND status='waiting_7_days'
        """, (
            views,
            str(amount),
            comment,
            video_id
        ))

        transaction(
            row["user_id"],
            amount,
            f"Выплата за видео #{video_id}"
        )

        db.commit()

    except Exception:
        db.rollback()
        logger.exception("Ошибка начисления")
        await message.answer("Ошибка начисления. Проверь логи Railway.")
        return

    await state.clear()

    try:
        await bot.send_message(
            row["user_id"],
            f"✅ <b>Видео #{video_id} прошло проверку!</b>\n\n"
            f"👁 Просмотры: {views}\n"
            f"💰 Начислено: {money(amount)}\n"
            f"💳 Новый баланс: {money(new_balance)}\n\n"
            f"💬 Комментарий администратора:\n"
            f"{html.escape(comment)}"
        )
    except Exception:
        logger.exception("Не удалось уведомить пользователя о выплате")

    await message.answer(
        f"✅ Заявка #{video_id} оплачена.\n\n"
        f"Просмотры: {views}\n"
        f"Начислено: {money(amount)}\n"
        f"Комментарий: {html.escape(comment)}",
        reply_markup=admin_keyboard()
    )


# ============== МОИ ВИДЕО ==============

@router.callback_query(F.data == "my_videos")
async def my_videos(call: CallbackQuery):
    rows = db.execute("""
        SELECT * FROM videos
        WHERE user_id=?
        ORDER BY id DESC LIMIT 20
    """, (call.from_user.id,)).fetchall()

    if not rows:
        await call.message.answer(
            "📹 У тебя пока нет заявок.",
            reply_markup=back_keyboard()
        )
        await call.answer()
        return

    await call.message.answer("📹 <b>МОИ ВИДЕО</b>")

    statuses = {
        "pending": "🕓 На рассмотрении",
        "waiting_7_days": "⏳ Ожидает проверки",
        "rejected": "❌ Отклонено",
        "paid": "✅ Оплачено",
        "expired": "❌ Проверка не пройдена"
    }

    for row in rows:
        text = (
            f"🎬 <b>Заявка #{row['id']}</b>\n"
            f"Категория: {CATEGORIES.get(row['category'], row['category'])}\n"
            f"Платформа: {row['platform']}\n"
            f"Статус: {statuses.get(row['status'], row['status'])}"
        )

        if row["status"] == "paid":
            text += f"\nНачислено: {money(row['reward'])}"

        if row["status"] == "rejected" and row["rejection_reason"]:
            text += (
                "\nКомментарий: "
                + html.escape(row["rejection_reason"])
            )

        await call.message.answer(text)

    await call.message.answer(
        "Главное меню:",
        reply_markup=main_keyboard()
    )

    await call.answer()


# ============== ИСТОРИЯ ОПЕРАЦИЙ ==============

@router.callback_query(F.data == "history")
async def history(call: CallbackQuery):
    rows = db.execute("""
        SELECT * FROM transactions
        WHERE user_id=?
        ORDER BY id DESC LIMIT 30
    """, (call.from_user.id,)).fetchall()

    if not rows:
        await call.message.answer(
            "📜 История операций пока пуста.",
            reply_markup=back_keyboard()
        )
        await call.answer()
        return

    text = "📜 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>\n\n"

    for row in rows:
        amount = Decimal(row["amount"])
        sign = "+" if amount >= 0 else ""

        text += (
            f"{sign}{money(amount)}\n"
            f"{html.escape(row['description'])}\n"
            f"{html.escape(row['created_at'][:16])}\n\n"
        )

    await call.message.answer(
        text[:4000],
        reply_markup=back_keyboard()
    )

    await call.answer()


# ============== ВЫВОД ДЕНЕГ ==============

@router.callback_query(F.data == "withdraw")
async def withdraw_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    ensure_user(uid, call.from_user.username)

    current = balance(uid)

    if current < MIN_WITHDRAW:
        await call.message.answer(
            f"💰 Баланс: {money(current)}\n"
            f"Минимальная сумма вывода: {money(MIN_WITHDRAW)}",
            reply_markup=back_keyboard()
        )
        await call.answer()
        return

    await state.clear()
    await state.set_state(Withdraw.amount)

    await call.message.answer(
        f"💸 <b>Вывод средств</b>\n\n"
        f"Доступно: {money(current)}\n"
        f"Минимум: {money(MIN_WITHDRAW)}\n\n"
        "Введи сумму вывода:",
        reply_markup=cancel_keyboard()
    )

    await call.answer()


@router.message(Withdraw.amount, F.text)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(
            (message.text or "").strip().replace(",", ".")
        )
    except InvalidOperation:
        await message.answer("Введи корректную сумму.")
        return

    if not amount.is_finite() or amount < MIN_WITHDRAW:
        await message.answer(
            f"Минимальный вывод: {money(MIN_WITHDRAW)}"
        )
        return

    if amount > balance(message.from_user.id):
        await message.answer("❌ Недостаточно денег на балансе.")
        return

    await state.update_data(amount=str(amount))
    await state.set_state(Withdraw.address)

    await message.answer(
        "Укажи платёжные реквизиты и способ получения денег:",
        reply_markup=cancel_keyboard()
    )


@router.message(Withdraw.address, F.text)
async def withdraw_address(message: Message, state: FSMContext, bot: Bot):
    address = (message.text or "").strip()

    if len(address) < 5 or len(address) > 300:
        await message.answer("Проверь реквизиты и отправь ещё раз.")
        return

    data = await state.get_data()
    amount = Decimal(data["amount"])
    uid = message.from_user.id

    db.execute("BEGIN IMMEDIATE")

    try:
        user = db.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (uid,)
        ).fetchone()

        if not user or Decimal(user["balance"]) < amount:
            db.rollback()
            await state.clear()
            await message.answer("Недостаточно средств.")
            return

        new_balance = Decimal(user["balance"]) - amount

        db.execute(
            "UPDATE users SET balance=? WHERE tg_id=?",
            (str(new_balance), uid)
        )

        cur = db.execute("""
            INSERT INTO withdrawals
            (user_id, amount, address, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
        """, (uid, str(amount), address, now()))

        withdrawal_id = cur.lastrowid

        transaction(
            uid,
            -amount,
            f"Резервирование средств для вывода #{withdrawal_id}"
        )

        db.commit()

    except Exception:
        db.rollback()
        logger.exception("Ошибка создания вывода")
        await message.answer("Не удалось создать заявку.")
        return

    await state.clear()

    await message.answer(
        f"✅ Заявка на вывод #{withdrawal_id} создана.\n"
        f"Сумма: {money(amount)}\n"
        "Деньги зарезервированы до решения администратора.",
        reply_markup=main_keyboard()
    )

    kb = InlineKeyboardBuilder()

    kb.button(
        text="✅ Подтвердить выплату",
        callback_data=f"wd_paid:{withdrawal_id}"
    )
    kb.button(
        text="❌ Отклонить и вернуть деньги",
        callback_data=f"wd_reject:{withdrawal_id}"
    )
    kb.adjust(1)

    admin_text = (
        f"💸 <b>НОВАЯ ЗАЯВКА НА ВЫВОД #{withdrawal_id}</b>\n\n"
        f"Пользователь: <code>{uid}</code>\n"
        f"Сумма: {money(amount)}\n"
        f"Реквизиты: {html.escape(address)}"
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                admin_text,
                reply_markup=kb.as_markup()
            )
        except Exception:
            logger.exception("Ошибка уведомления администратора")


# ============== ПОДТВЕРЖДЕНИЕ ВЫПЛАТЫ ==============

@router.callback_query(F.data.startswith("wd_paid:"))
async def wd_paid(call: CallbackQuery, bot: Bot):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    wid = int(call.data.split(":")[1])

    cur = db.execute("""
        UPDATE withdrawals SET status='paid'
        WHERE id=? AND status='pending'
    """, (wid,))

    db.commit()

    if cur.rowcount != 1:
        await call.answer("Уже обработано", show_alert=True)
        return

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
        (wid,)
    ).fetchone()

    try:
        await bot.send_message(
            row["user_id"],
            f"✅ <b>Выплата #{wid} подтверждена!</b>\n"
            f"Сумма: {money(row['amount'])}"
        )
    except Exception:
        logger.exception("Ошибка уведомления о выплате")

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Отмечено выплаченным")


# ============== ОТКЛОНЕНИЕ ВЫВОДА ==============

@router.callback_query(F.data.startswith("wd_reject:"))
async def wd_reject(call: CallbackQuery, bot: Bot):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    wid = int(call.data.split(":")[1])

    db.execute("BEGIN IMMEDIATE")

    try:
        row = db.execute("""
            SELECT * FROM withdrawals
            WHERE id=? AND status='pending'
        """, (wid,)).fetchone()

        if not row:
            db.rollback()
            await call.answer("Уже обработано", show_alert=True)
            return

        user = db.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (row["user_id"],)
        ).fetchone()

        if not user:
            db.rollback()
            await call.answer("Пользователь не найден", show_alert=True)
            return

        amount = Decimal(row["amount"])
        new_balance = Decimal(user["balance"]) + amount

        db.execute(
            "UPDATE users SET balance=? WHERE tg_id=?",
            (str(new_balance), row["user_id"])
        )

        db.execute(
            "UPDATE withdrawals SET status='rejected' WHERE id=?",
            (wid,)
        )

        transaction(
            row["user_id"],
            amount,
            f"Возврат средств по заявке #{wid}"
        )

        db.commit()

    except Exception:
        db.rollback()
        logger.exception("Ошибка возврата денег")
        await call.answer("Ошибка", show_alert=True)
        return

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ Заявка на вывод #{wid} отклонена.\n\n"
            f"{money(amount)} возвращены на баланс."
        )
    except Exception:
        logger.exception("Ошибка уведомления об отказе")

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Баланс возвращён")


# ============== СПИСОК ВЫВОДОВ ==============

@router.callback_query(F.data == "admin_withdrawals")
async def admin_withdrawals(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    rows = db.execute("""
        SELECT * FROM withdrawals
        WHERE status='pending'
        ORDER BY id DESC LIMIT 30
    """).fetchall()

    if not rows:
        await call.message.answer(
            "💸 Нет ожидающих заявок на вывод.",
            reply_markup=admin_keyboard()
        )
        await call.answer()
        return

    for row in rows:
        kb = InlineKeyboardBuilder()

        kb.button(
            text="✅ Подтвердить",
            callback_data=f"wd_paid:{row['id']}"
        )
        kb.button(
            text="❌ Отклонить",
            callback_data=f"wd_reject:{row['id']}"
        )

        kb.adjust(1)

        await call.message.answer(
            f"💸 <b>Вывод #{row['id']}</b>\n"
            f"Пользователь: {row['user_id']}\n"
            f"Сумма: {money(row['amount'])}\n"
            f"Реквизиты: {html.escape(row['address'])}",
            reply_markup=kb.as_markup()
        )

    await call.answer()


# ============== ПОЛЬЗОВАТЕЛИ ==============

@router.callback_query(F.data == "admin_users")
async def admin_users(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    rows = db.execute("""
        SELECT * FROM users ORDER BY tg_id DESC LIMIT 30
    """).fetchall()

    if not rows:
        await call.message.answer("Пользователей пока нет.")
        await call.answer()
        return

    for row in rows:
        await call.message.answer(
            f"👤 Пользователь\n"
            f"ID: <code>{row['tg_id']}</code>\n"
            f"Username: @{html.escape(row['username'] or 'нет')}\n"
            f"Баланс: {money(row['balance'])}"
        )

    await call.answer()


# ============== РУЧНОЕ ИЗМЕНЕНИЕ БАЛАНСА ==============

@router.callback_query(F.data == "admin_balance")
async def admin_balance_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminBalance.user_id)

    await call.message.answer(
        "💰 <b>Изменение баланса</b>\n\n"
        "Отправь Telegram ID пользователя:",
        reply_markup=cancel_keyboard()
    )

    await call.answer()


@router.message(AdminBalance.user_id, F.text)
async def admin_balance_user(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        uid = int(message.text.strip())
    except ValueError:
        await message.answer("ID должен быть числом.")
        return

    if not get_user(uid):
        await message.answer("Пользователь не найден.")
        return

    await state.update_data(target_id=uid)
    await state.set_state(AdminBalance.amount)

    await message.answer(
        "Введи сумму изменения.\n\n"
        "Например:\n"
        "10 — начислить $10\n"
        "-5 — списать $5"
    )


@router.message(AdminBalance.amount, F.text)
async def admin_balance_amount(message: Message, state: FSMContext, bot: Bot):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = Decimal(message.text.strip().replace(",", "."))
    except InvalidOperation:
        await message.answer("Введи корректную сумму.")
        return

    if not amount.is_finite() or amount == 0:
        await message.answer("Сумма должна быть ненулевой.")
        return

    data = await state.get_data()
    uid = data["target_id"]

    db.execute("BEGIN IMMEDIATE")

    try:
        user = db.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (uid,)
        ).fetchone()

        new_balance = Decimal(user["balance"]) + amount

        if new_balance < 0:
            db.rollback()
            await message.answer("Недостаточно средств для списания.")
            return

        db.execute(
            "UPDATE users SET balance=? WHERE tg_id=?",
            (str(new_balance), uid)
        )

        transaction(
            uid,
            amount,
            "Ручное изменение баланса администратором"
        )

        db.commit()

    except Exception:
        db.rollback()
        logger.exception("Ошибка изменения баланса")
        await message.answer("Не удалось изменить баланс.")
        return

    await state.clear()

    await message.answer(
        f"✅ Баланс пользователя {uid} изменён.\n"
        f"Изменение: {money(amount)}\n"
        f"Новый баланс: {money(new_balance)}",
        reply_markup=admin_keyboard()
    )

    try:
        await bot.send_message(
            uid,
            f"💰 <b>Изменение баланса</b>\n\n"
            f"Изменение: {money(amount)}\n"
            f"Текущий баланс: {money(new_balance)}"
        )
    except Exception:
        logger.exception("Не удалось уведомить пользователя")


# ============== ЗАПУСК ==============

async def main():
    logger.info("LollyPop VPN запускается")

    reminder_task = asyncio.create_task(
        reminder_worker(bot)
    )

    try:
        await dp.start_polling(bot)
    finally:
        reminder_task.cancel()

        try:
            await reminder_task
        except asyncio.CancelledError:
            pass

        await bot.session.close()
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
        
