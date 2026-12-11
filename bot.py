
import asyncio
import os
import sqlite3
import html
import logging

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage


# ==========================================
# 🐣 LOLLYPOP VPN — НАСТРОЙКИ
# ==========================================

BOT_TOKEN = os.getenv("BOT_TOKEN")

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "9191856085").split(",")
    if x.strip().isdigit()
}

DB_PATH = os.getenv("DB_PATH", "bot.db")

BOT_USERNAME = "lollypopvpnbot"
GROUP_USERNAME = "lollypopvpn"

MIN_WITHDRAW = Decimal("30.00")
REF_REWARD = Decimal("1.00")

RATE_VIEWS = 10000

RATES = {
    "vpn": Decimal("10.00"),
    "ai": Decimal("5.00"),
    "clips": Decimal("3.00")
}

CATEGORY_NAMES = {
    "vpn": "🌐 VPN",
    "ai": "🤖 ИИ-контент",
    "clips": "🎬 Нарезки"
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ==========================================
# 🤖 ПОДКЛЮЧЕНИЕ TELEGRAM
# ==========================================

if not BOT_TOKEN:
    raise RuntimeError("❌ Не задан BOT_TOKEN!")

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher(storage=MemoryStorage())


# ==========================================
# 🗄 БАЗА ДАННЫХ
# ==========================================

def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        balance TEXT DEFAULT '0.00',
        paid TEXT DEFAULT '0.00',
        referred_by INTEGER,
        created_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        category TEXT,
        views INTEGER DEFAULT 0,
        link TEXT,
        status TEXT DEFAULT 'pending',
        amount TEXT DEFAULT '0.00',
        comment TEXT DEFAULT '',
        created_at TEXT,
        processed_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount TEXT,
        payment TEXT,
        status TEXT DEFAULT 'pending',
        created_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS referrals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        referrer_id INTEGER,
        referred_id INTEGER UNIQUE,
        status TEXT DEFAULT 'pending',
        reward TEXT DEFAULT '1.00',
        created_at TEXT,
        rewarded_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount TEXT,
        description TEXT,
        created_at TEXT
    )
    """)

    columns = {
        row["name"]
        for row in cur.execute("PRAGMA table_info(applications)").fetchall()
    }

    if "screenshot_id" not in columns:
        cur.execute(
            "ALTER TABLE applications ADD COLUMN screenshot_id TEXT"
        )

    conn.commit()
    conn.close()


# ==========================================
# 👤 ПОЛЬЗОВАТЕЛИ
# ==========================================

def get_user(user_id, username=None, first_name=None):
    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM users WHERE user_id = ?",
        (user_id,)
    )

    user = cur.fetchone()

    if user is None:
        cur.execute("""
        INSERT INTO users (
            user_id, username, first_name,
            balance, paid, created_at
        )
        VALUES (?, ?, ?, '0.00', '0.00', ?)
        """, (
            user_id,
            username,
            first_name,
            datetime.now(timezone.utc).isoformat()
        ))
    else:
        cur.execute("""
        UPDATE users
        SET username = ?, first_name = ?
        WHERE user_id = ?
        """, (username, first_name, user_id))

    conn.commit()

    cur.execute(
        "SELECT * FROM users WHERE user_id = ?",
        (user_id,)
    )

    user = cur.fetchone()
    conn.close()

    return user


# ==========================================
# 💰 ДЕНЬГИ И БАЛАНС
# ==========================================

def money(value):
    value = Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )
    return f"{value:.2f} $"


def balance(user_id):
    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT balance FROM users WHERE user_id = ?",
        (user_id,)
    )

    row = cur.fetchone()
    conn.close()

    return Decimal(row["balance"]) if row else Decimal("0.00")


def paid_total(user_id):
    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT paid FROM users WHERE user_id = ?",
        (user_id,)
    )

    row = cur.fetchone()
    conn.close()

    return Decimal(row["paid"]) if row else Decimal("0.00")


def add_transaction(user_id, amount, description):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(amount),
        description,
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()


def add_balance(user_id, amount, description):
    amount = Decimal(str(amount))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT balance FROM users WHERE user_id = ?",
        (user_id,)
    )

    row = cur.fetchone()

    if not row:
        conn.close()
        return False

    new_balance = Decimal(row["balance"]) + amount

    cur.execute("""
    UPDATE users
    SET balance = ?
    WHERE user_id = ?
    """, (str(new_balance), user_id))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(amount),
        description,
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    return new_balance


def subtract_balance(user_id, amount, description):
    amount = Decimal(str(amount))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT balance FROM users WHERE user_id = ?",
        (user_id,)
    )

    row = cur.fetchone()

    if not row:
        conn.close()
        return False

    current = Decimal(row["balance"])

    if current < amount:
        conn.close()
        return False

    new_balance = current - amount

    cur.execute("""
    UPDATE users
    SET balance = ?
    WHERE user_id = ?
    """, (str(new_balance), user_id))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(-amount),
        description,
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    return True


# ==========================================
# 🎁 РЕФЕРАЛЬНАЯ СИСТЕМА
# ==========================================

def register_referral(referrer_id, referred_id):
    if referrer_id == referred_id:
        return False

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT user_id, referred_by FROM users WHERE user_id = ?",
        (referred_id,)
    )

    referred = cur.fetchone()

    cur.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (referrer_id,)
    )

    referrer = cur.fetchone()

    if not referred or not referrer:
        conn.close()
        return False

    if referred["referred_by"]:
        conn.close()
        return False

    cur.execute("""
    UPDATE users
    SET referred_by = ?
    WHERE user_id = ?
    """, (referrer_id, referred_id))

    cur.execute("""
    INSERT OR IGNORE INTO referrals (
        referrer_id, referred_id,
        status, reward, created_at
    )
    VALUES (?, ?, 'pending', ?, ?)
    """, (
        referrer_id,
        referred_id,
        str(REF_REWARD),
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    return True


def referral_stats(user_id):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT
        COUNT(*) AS total,
        SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) AS paid
    FROM referrals
    WHERE referrer_id = ?
    """, (user_id,))

    row = cur.fetchone()
    conn.close()

    return (
        row["total"] or 0,
        row["paid"] or 0
    )


def calculate_payment(category, views):
    rate = RATES[category]

    amount = (
        Decimal(views) / Decimal(RATE_VIEWS)
    ) * rate

    return amount.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


# ==========================================
# 🔐 ПРОВЕРКА АДМИНИСТРАТОРА
# ==========================================

def is_admin(user_id):
    return user_id in ADMIN_IDS


# ==========================================
# 🧾 СОСТОЯНИЯ БОТА
# ==========================================

class ApplicationState(StatesGroup):
    category = State()
    link = State()
    screenshot = State()
    views = State()


class WithdrawState(StatesGroup):
    amount = State()
    payment = State()


class AdminState(StatesGroup):
    user_id = State()
    amount = State()
    broadcast = State()
    views = State()
    comment = State()


# ==========================================
# 🐣 КОНЕЦ ЧАСТИ 1
# ==========================================

# ==========================================
# 🎨 СТИКЕРЫ И ОФОРМЛЕНИЕ
# ==========================================

STICKERS = {
    "welcome": os.getenv("WELCOME_STICKER_ID", ""),
    "application": os.getenv("APPLICATION_STICKER_ID", ""),
    "approved": os.getenv("APPROVED_STICKER_ID", ""),
    "rejected": os.getenv("REJECTED_STICKER_ID", ""),
    "withdraw": os.getenv("WITHDRAW_STICKER_ID", ""),
    "referral": os.getenv("REFERRAL_STICKER_ID", "")
}


async def send_sticker(chat_id, name):
    file_id = STICKERS.get(name)

    if not file_id:
        return

    try:
        await bot.send_sticker(chat_id, file_id)
    except Exception as error:
        logger.warning("Не удалось отправить стикер: %s", error)


# ==========================================
# ⌨️ ГЛАВНОЕ МЕНЮ
# ==========================================

def main_menu():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🎬 Отправить видео",
                    callback_data="submit"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💰 Мой баланс",
                    callback_data="balance"
                ),
                InlineKeyboardButton(
                    text="🎁 Рефералы",
                    callback_data="referral"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📋 Мои заявки",
                    callback_data="my_apps"
                ),
                InlineKeyboardButton(
                    text="📖 История",
                    callback_data="history"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💳 Вывести деньги",
                    callback_data="withdraw"
                )
            ],
            [
                InlineKeyboardButton(
                    text="ℹ️ Помощь",
                    callback_data="help"
                )
            ]
        ]
    )


def back_menu():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏠 Главное меню",
                    callback_data="menu"
                )
            ]
        ]
    )


# ==========================================
# 📊 СТАТИСТИКА ПОЛЬЗОВАТЕЛЯ
# ==========================================

def user_statistics(user_id):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT COUNT(*) AS total
    FROM applications
    WHERE user_id = ?
    """, (user_id,))
    total = cur.fetchone()["total"]

    cur.execute("""
    SELECT COUNT(*) AS pending
    FROM applications
    WHERE user_id = ? AND status = 'pending'
    """, (user_id,))
    pending = cur.fetchone()["pending"]

    cur.execute("""
    SELECT COUNT(*) AS approved
    FROM applications
    WHERE user_id = ? AND status = 'paid'
    """, (user_id,))
    approved = cur.fetchone()["approved"]

    cur.execute("""
    SELECT COUNT(*) AS rejected
    FROM applications
    WHERE user_id = ? AND status = 'rejected'
    """, (user_id,))
    rejected = cur.fetchone()["rejected"]

    conn.close()

    return total, pending, approved, rejected


def welcome_text(user_id, first_name):
    current_balance = balance(user_id)
    total, pending, approved, rejected = user_statistics(user_id)

    return (
        f"🐣 <b>Добро пожаловать в LOLLYPOP VPN!</b>\n\n"
        f"Привет, {html.escape(first_name or 'друг')}! 👋\n"
        f"Рады видеть тебя в нашей команде.\n\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 <b>ТВОЯ СТАТИСТИКА</b>\n\n"
        f"💰 Баланс: <b>{money(current_balance)}</b>\n"
        f"📤 Всего заявок: <b>{total}</b>\n"
        f"⏳ На рассмотрении: <b>{pending}</b>\n"
        f"✅ Оплачено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"🎬 Отправляй видео, набирай просмотры "
        f"и получай вознаграждение!\n\n"
        f"👇 <b>Выбери нужный раздел:</b>"
    )


# ==========================================
# 🎁 НАЧИСЛЕНИЕ РЕФЕРАЛЬНОГО БОНУСА
# ==========================================

def reward_referral(referred_id):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT referrer_id, reward, status
    FROM referrals
    WHERE referred_id = ?
    """, (referred_id,))

    referral = cur.fetchone()

    if not referral or referral["status"] == "paid":
        conn.close()
        return False

    referrer_id = referral["referrer_id"]
    reward = Decimal(referral["reward"])

    cur.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (referrer_id,)
    )

    if not cur.fetchone():
        conn.close()
        return False

    cur.execute("""
    UPDATE users
    SET balance = CAST(balance AS REAL) + ?
    WHERE user_id = ?
    """, (float(reward), referrer_id))

    cur.execute("""
    UPDATE referrals
    SET status = 'paid',
        rewarded_at = ?
    WHERE referred_id = ?
    """, (
        datetime.now(timezone.utc).isoformat(),
        referred_id
    ))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        referrer_id,
        str(reward),
        f"Реферальный бонус за пользователя {referred_id}",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    return referrer_id, reward


async def check_group_membership(user_id):
    try:
        member = await bot.get_chat_member(
            f"@{GROUP_USERNAME}",
            user_id
        )

        if member.status in ("member", "administrator", "creator"):
            result = reward_referral(user_id)

            if result:
                referrer_id, reward = result

                await bot.send_message(
                    referrer_id,
                    "🎉 <b>Новый реферал!</b>\n\n"
                    f"👤 Пользователь вступил в группу.\n"
                    f"💰 Тебе начислено: <b>{money(reward)}</b>\n\n"
                    "Спасибо за приглашение! 🐣"
                )

            return True

    except Exception as error:
        logger.warning(
            "Не удалось проверить вступление %s: %s",
            user_id,
            error
        )

    return False


# ==========================================
# 🚀 КОМАНДА /START
# ==========================================

@dp.message(CommandStart())
async def start_command(message: Message, state: FSMContext):
    await state.clear()

    user = get_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name
    )

    parts = message.text.split(maxsplit=1)

    if len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            referrer_id = int(parts[1].replace("ref_", ""))

            register_referral(
                referrer_id,
                message.from_user.id
            )

        except ValueError:
            pass

    await check_group_membership(message.from_user.id)

    await send_sticker(message.chat.id, "welcome")

    await message.answer(
        welcome_text(
            message.from_user.id,
            message.from_user.first_name
        ),
        reply_markup=main_menu()
    )


# ==========================================
# 🏠 КОМАНДА /MENU
# ==========================================

@dp.message(Command("menu"))
async def menu_command(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        welcome_text(
            message.from_user.id,
            message.from_user.first_name
        ),
        reply_markup=main_menu()
    )


@dp.callback_query(F.data == "menu")
async def menu_callback(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        welcome_text(
            callback.from_user.id,
            callback.from_user.first_name
        ),
        reply_markup=main_menu()
    )

    await callback.answer()


# ==========================================
# 💰 БАЛАНС
# ==========================================

async def show_balance(message: Message, user_id: int):
    current = balance(user_id)
    paid = paid_total(user_id)

    await message.answer(
        "💰 <b>ТВОЙ БАЛАНС</b>\n\n"
        f"💵 Доступно: <b>{money(current)}</b>\n"
        f"✅ Всего выплачено: <b>{money(paid)}</b>\n\n"
        f"📌 Минимальная сумма вывода: "
        f"<b>{money(MIN_WITHDRAW)}</b>\n\n"
        "Продолжай отправлять видео и зарабатывать! 🚀",
        reply_markup=back_menu()
    )


@dp.message(Command("balance"))
async def balance_command(message: Message):
    get_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name
    )

    await show_balance(message, message.from_user.id)


@dp.callback_query(F.data == "balance")
async def balance_callback(callback: CallbackQuery):
    await show_balance(
        callback.message,
        callback.from_user.id
    )

    await callback.answer()


# ==========================================
# 🎁 РЕФЕРАЛЬНАЯ ССЫЛКА
# ==========================================

@dp.message(Command("ref"))
async def referral_command(message: Message):
    user_id = message.from_user.id

    link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"

    total, paid = referral_stats(user_id)

    await send_sticker(message.chat.id, "referral")

    await message.answer(
        "🎁 <b>ТВОЯ РЕФЕРАЛЬНАЯ ПРОГРАММА</b>\n\n"
        "Приглашай друзей в LOLLYPOP VPN!\n\n"
        f"💰 За вступившего по твоей ссылке: "
        f"<b>{money(REF_REWARD)}</b>\n\n"
        f"👥 Всего приглашено: <b>{total}</b>\n"
        f"✅ Бонусов начислено: <b>{paid}</b>\n\n"
        "🔗 <b>ТВОЯ ССЫЛКА:</b>\n"
        f"<code>{link}</code>\n\n"
        "📌 Бонус начисляется после подтверждения "
        "вступления приглашённого в группу.",
        reply_markup=back_menu()
    )


@dp.callback_query(F.data == "referral")
async def referral_callback(callback: CallbackQuery):
    user_id = callback.from_user.id

    link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"

    total, paid = referral_stats(user_id)

    await send_sticker(callback.message.chat.id, "referral")

    await callback.message.answer(
        "🎁 <b>ТВОЯ РЕФЕРАЛЬНАЯ ПРОГРАММА</b>\n\n"
        f"💰 Бонус за приглашение: <b>{money(REF_REWARD)}</b>\n"
        f"👥 Всего приглашено: <b>{total}</b>\n"
        f"✅ Начислено бонусов: <b>{paid}</b>\n\n"
        "🔗 <b>ТВОЯ ССЫЛКА:</b>\n"
        f"<code>{link}</code>\n\n"
        "Поделись ссылкой с друзьями! 🐣",
        reply_markup=back_menu()
    )

    await callback.answer()


# ==========================================
# 👥 ОТСЛЕЖИВАНИЕ ВСТУПЛЕНИЯ В ГРУППУ
# ==========================================

from aiogram.types import ChatMemberUpdated


@dp.chat_member()
async def group_member_updated(event: ChatMemberUpdated):
    if event.chat.username != GROUP_USERNAME:
        return

    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    joined_statuses = ("member", "administrator", "creator")

    if (
        old_status not in joined_statuses
        and new_status in joined_statuses
    ):
        result = reward_referral(event.new_chat_member.user.id)

        if result:
            referrer_id, reward = result

            try:
                await bot.send_message(
                    referrer_id,
                    "🎉 <b>Реферальный бонус начислен!</b>\n\n"
                    f"💰 Начислено: <b>{money(reward)}</b>\n"
                    "👥 Твой приглашённый вступил в группу.\n\n"
                    "Спасибо, что развиваешь LOLLYPOP VPN! 🐣"
                )
            except Exception:
                pass


# ==========================================
# 🎬 ОТПРАВКА ВИДЕО
# ==========================================

def category_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🌐 VPN",
                    callback_data="category_vpn"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🤖 ИИ-контент",
                    callback_data="category_ai"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎬 Нарезки",
                    callback_data="category_clips"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data="menu"
                )
            ]
        ]
    )


# ==========================================
# 📤 НАЧАЛО ПОДАЧИ ЗАЯВКИ
# ==========================================

@dp.message(Command("submit"))
async def submit_command(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(ApplicationState.category)

    await message.answer(
        "🎬 <b>ПОДАЧА ВИДЕО</b>\n\n"
        "Здесь ты можешь отправить своё видео "
        "на проверку и получить вознаграждение.\n\n"
        "📌 Минимальное количество просмотров "
        "для заявки: <b>10 000</b>\n\n"
        "👇 Выбери категорию своего видео:",
        reply_markup=category_keyboard()
    )


@dp.callback_query(F.data == "submit")
async def submit_callback(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(ApplicationState.category)

    await callback.message.answer(
        "🎬 <b>НОВАЯ ЗАЯВКА</b>\n\n"
        "Выбери категорию видео:\n\n"
        "🌐 VPN — рекламные видео VPN.\n"
        "🤖 ИИ-контент — видео, созданные с помощью ИИ.\n"
        "🎬 Нарезки — видеонарезки.",
        reply_markup=category_keyboard()
    )

    await callback.answer()


# ==========================================
# 🗂 ВЫБОР КАТЕГОРИИ
# ==========================================

@dp.callback_query(
    ApplicationState.category,
    F.data.startswith("category_")
)
async def choose_category(
    callback: CallbackQuery,
    state: FSMContext
):
    category = callback.data.replace("category_", "")

    if category not in RATES:
        await callback.answer(
            "Неизвестная категория.",
            show_alert=True
        )
        return

    await state.update_data(category=category)
    await state.set_state(ApplicationState.link)

    await callback.message.answer(
        f"✅ Категория: <b>{CATEGORY_NAMES[category]}</b>\n\n"
        "🔗 Теперь отправь ссылку на своё видео.\n\n"
        "📌 Подойдут ссылки на TikTok, YouTube Shorts "
        "и другие поддерживаемые площадки.\n\n"
        "⚠️ Отправляй именно ссылку на опубликованное видео.",
        reply_markup=back_menu()
    )

    await callback.answer()


# ==========================================
# 🔍 ПРОВЕРКА ССЫЛКИ
# ==========================================

def valid_video_link(link):
    link = link.strip().lower()

    allowed_domains = (
        "tiktok.com",
        "youtube.com",
        "youtu.be",
        "instagram.com"
    )

    if not link.startswith(("https://", "http://")):
        return False

    return any(domain in link for domain in allowed_domains)


def duplicate_application(link):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT id
    FROM applications
    WHERE link = ?
    """, (link.strip(),))

    result = cur.fetchone()
    conn.close()

    return result is not None



# ==========================================
# 🔗 ПОЛУЧЕНИЕ ССЫЛКИ
# ==========================================

@dp.message(ApplicationState.link)
async def receive_video_link(message: Message, state: FSMContext):
    link = message.text.strip() if message.text else ""

    if not valid_video_link(link):
        await message.answer(
            "❌ Некорректная ссылка!\n\n"
            "Отправь полную ссылку на опубликованное видео."
        )
        return

    if duplicate_application(link):
        await message.answer(
            "⚠️ Это видео уже отправляли!"
        )
        return

    await state.update_data(link=link)
    await state.set_state(ApplicationState.screenshot)

    await message.answer(
        "✅ Ссылка принята!\n\n"
        "📸 Теперь отправь СКРИНШОТ статистики "
        "этого видео.\n\n"
        "На скриншоте должны быть видны просмотры."
    )


# ==========================================
# 📸 ПОЛУЧЕНИЕ СКРИНШОТА
# ==========================================

@dp.message(ApplicationState.screenshot)
async def receive_screenshot(message: Message, state: FSMContext):

    if not message.photo:
        await message.answer(
            "❌ Нужно отправить именно фотографию "
            "со статистикой видео."
        )
        return

    screenshot_id = message.photo[-1].file_id

    await state.update_data(screenshot_id=screenshot_id)
    await state.set_state(ApplicationState.views)

    await message.answer(
        "✅ Скриншот получен!\n\n"
        "📊 Теперь напиши количество просмотров "
        "на видео.\n\n"
        "Например: 25000\n\n"
        "Минимум: 10 000 просмотров."
    )


# ==========================================
# 📊 ПОЛУЧЕНИЕ КОЛИЧЕСТВА ПРОСМОТРОВ
# ==========================================

@dp.message(ApplicationState.views)
async def receive_views(message: Message, state: FSMContext):

    try:
        views = int(message.text.strip().replace(" ", ""))
    except (ValueError, AttributeError):
        await message.answer(
            "❌ Отправь количество просмотров числом.\n"
            "Например: 25000"
        )
        return

    if views < 10000:
        await message.answer(
            "⚠️ Минимум для подачи заявки — 10 000 просмотров."
        )
        return

    if views > 1000000000:
        await message.answer("❌ Слишком большое количество просмотров.")
        return

    data = await state.get_data()

    category = data.get("category")
    link = data.get("link")
    screenshot_id = data.get("screenshot_id")

    if category not in RATES or not link or not screenshot_id:
        await state.clear()
        await message.answer(
            "❌ Ошибка данных. Начни заявку заново.",
            reply_markup=main_menu()
        )
        return

    user_id = message.from_user.id

    get_user(
        user_id,
        message.from_user.username,
        message.from_user.first_name
    )

    amount = calculate_payment(category, views)

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    INSERT INTO applications (
        user_id,
        category,
        views,
        link,
        status,
        amount,
        comment,
        created_at,
        screenshot_id
    )
    VALUES (?, ?, ?, ?, 'pending', ?, '', ?, ?)
    """, (
        user_id,
        category,
        views,
        link,
        str(amount),
        datetime.now(timezone.utc).isoformat(),
        screenshot_id
    ))

    application_id = cur.lastrowid

    conn.commit()
    conn.close()

    await state.clear()

    await send_sticker(message.chat.id, "application")

    await message.answer(
        "🎉 <b>ЗАЯВКА ОТПРАВЛЕНА!</b>\n\n"
        f"🆔 Номер: <code>#{application_id}</code>\n"
        f"📂 Категория: <b>{CATEGORY_NAMES[category]}</b>\n"
        f"🔗 Ссылка: {html.escape(link)}\n"
        f"📊 Просмотры: <b>{views:,}</b>\n"
        f"💰 Предварительная выплата: <b>{money(amount)}</b>\n\n"
        "⏳ Заявка отправлена администратору.\n"
        "После проверки ты получишь уведомление.",
        reply_markup=main_menu()
    )

    admin_text = (
        "📥 <b>НОВАЯ ЗАЯВКА!</b>\n\n"
        f"🆔 Номер: <code>#{application_id}</code>\n"
        f"👤 Пользователь: {html.escape(message.from_user.full_name)}\n"
        f"🆔 Telegram ID: <code>{user_id}</code>\n"
        f"📂 Категория: <b>{CATEGORY_NAMES[category]}</b>\n"
        f"🔗 Видео: {html.escape(link)}\n"
        f"📊 Просмотры от пользователя: <b>{views:,}</b>\n"
        f"💰 Предварительная сумма: <b>{money(amount)}</b>\n\n"
        "📸 Скриншот статистики прикреплён выше."
    )

    admin_keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔎 Проверить заявку",
                    callback_data=f"review_{application_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"reject_{application_id}"
                )
            ]
        ]
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_photo(
                chat_id=admin_id,
                photo=screenshot_id,
                caption=admin_text,
                reply_markup=admin_keyboard
            )
        except Exception as error:
            logger.warning(
                "Не удалось отправить заявку админу %s: %s",
                admin_id,
                error
            )
            


    


# ==========================================
# 📋 МОИ ЗАЯВКИ
# ==========================================

@dp.message(Command("applications"))
async def applications_command(message: Message):
    user_id = message.from_user.id

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT id, category, status, amount, created_at
    FROM applications
    WHERE user_id = ?
    ORDER BY id DESC
    LIMIT 15
    """, (user_id,))

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await message.answer(
            "📭 <b>У тебя пока нет заявок.</b>\n\n"
            "Отправь первое видео и начни зарабатывать!",
            reply_markup=main_menu()
        )
        return

    text = "📋 <b>ТВОИ ПОСЛЕДНИЕ ЗАЯВКИ</b>\n\n"

    status_names = {
        "pending": "⏳ На рассмотрении",
        "waiting": "🔎 Проверяется",
        "paid": "✅ Оплачено",
        "rejected": "❌ Отклонено"
    }

    for row in rows:
        category_name = CATEGORY_NAMES.get(
            row["category"],
            row["category"]
        )

        status_name = status_names.get(
            row["status"],
            row["status"]
        )

        text += (
            f"🆔 <b>#{row['id']}</b>\n"
            f"📂 {category_name}\n"
            f"📌 {status_name}\n"
            f"💰 {money(row['amount'])}\n"
            "━━━━━━━━━━━━━━━━━━\n"
        )

    await message.answer(
        text,
        reply_markup=main_menu()
    )


@dp.callback_query(F.data == "my_apps")
async def my_apps_callback(callback: CallbackQuery):
    user_id = callback.from_user.id

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT id, category, status, amount
    FROM applications
    WHERE user_id = ?
    ORDER BY id DESC
    LIMIT 15
    """, (user_id,))

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await callback.message.answer(
            "📭 У тебя пока нет заявок.",
            reply_markup=main_menu()
        )
        await callback.answer()
        return

    status_names = {
        "pending": "⏳ На рассмотрении",
        "waiting": "🔎 Проверяется",
        "paid": "✅ Оплачено",
        "rejected": "❌ Отклонено"
    }

    text = "📋 <b>ТВОИ ЗАЯВКИ</b>\n\n"

    for row in rows:
        text += (
            f"🆔 <b>#{row['id']}</b>\n"
            f"📂 {CATEGORY_NAMES.get(row['category'], row['category'])}\n"
            f"📌 {status_names.get(row['status'], row['status'])}\n"
            f"💰 {money(row['amount'])}\n"
            "━━━━━━━━━━━━━━━━━━\n"
        )

    await callback.message.answer(
        text,
        reply_markup=main_menu()
    )

    await callback.answer()


# ==========================================
# 🐣 КОНЕЦ ЧАСТИ 3
# ==========================================

# ==========================================
# 🔐 АДМИН-ПАНЕЛЬ — ПРОВЕРКА ЗАЯВОК
# ==========================================

def admin_review_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить расчёт",
                    callback_data=f"auto_pay_{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✏️ Изменить сумму",
                    callback_data=f"edit_pay_{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"reject_{app_id}"
                )
            ]
        ]
    )


def final_review_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💰 Начислить деньги",
                    callback_data=f"confirm_pay_{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data=f"cancel_pay_{app_id}"
                )
            ]
        ]
    )


# ==========================================
# 🔎 АДМИН НАЖИМАЕТ «ПРОВЕРИТЬ ЗАЯВКУ»
# ==========================================


@dp.callback_query(F.data.startswith("review_"))
async def review_application(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("review_", ""))

        
    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    application = cur.fetchone()
    conn.close()


    if not application or application["status"] != "pending":
        await callback.answer(
            "Заявка уже обработана или не найдена.",
            show_alert=True
        )
        return

    views = int(application["views"])
    category = application["category"]
    amount = calculate_payment(category, views)

    await state.clear()

    await state.update_data(
        app_id=app_id,
        views=views,
        calculated_amount=str(amount),
        action="approve"
    )

    await callback.message.answer(
        "🔎 <b>ПРОВЕРКА ЗАЯВКИ</b>\n\n"
        f"🆔 Заявка: <b>#{app_id}</b>\n"
        f"👤 Пользователь: <code>{application['user_id']}</code>\n"
        f"📂 Категория: <b>{CATEGORY_NAMES[category]}</b>\n"
        f"🔗 Видео: {html.escape(application['link'])}\n"
        f"📊 Просмотры от пользователя: <b>{views:,}</b>\n\n"
        f"💰 Автоматический расчёт: <b>{money(amount)}</b>\n\n"
        "📸 Проверь скриншот статистики в сообщении с заявкой.\n\n"
        "Подтверди сумму или измени её.",
        reply_markup=admin_review_keyboard(app_id)
    )

    await callback.answer()
    

    

    
    

# ==========================================
# 📊 АДМИН ВВОДИТ ПРОСМОТРЫ
# ==========================================

@dp.message(AdminState.views)
async def admin_enter_views(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    try:
        views = int(message.text.strip().replace(" ", ""))
    except (ValueError, AttributeError):
        await message.answer(
            "❌ Введи число просмотров.\n"
            "Например: <code>25000</code>"
        )
        return

    if views < 10000:
        await message.answer(
            "⚠️ Для этой заявки нужно минимум "
            "<b>10 000 просмотров</b>.\n\n"
            "Введи правильное число."
        )
        return

    if views > 1000000000:
        await message.answer(
            "❌ Слишком большое число просмотров."
        )
        return

    data = await state.get_data()
    app_id = data.get("app_id")

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    application = cur.fetchone()
    conn.close()

    if not application or application["status"] != "pending":
        await state.clear()
        await message.answer(
            "⚠️ Заявка уже обработана или не найдена."
        )
        return

    category = application["category"]
    rate = RATES[category]

    amount = calculate_payment(category, views)

    await state.update_data(
        views=views,
        calculated_amount=str(amount)
    )

    await message.answer(
        "🧮 <b>РАСЧЁТ ВОЗНАГРАЖДЕНИЯ</b>\n\n"
        f"📂 Категория: <b>{CATEGORY_NAMES[category]}</b>\n"
        f"📊 Просмотры: <b>{views:,}</b>\n"
        f"💵 Ставка: <b>{money(rate)}</b> за 10 000 просмотров\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "📐 <b>ФОРМУЛА:</b>\n\n"
        f"{views} ÷ 10 000 × {money(rate)}\n\n"
        f"💰 <b>ИТОГО: {money(amount)}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Подтверди расчёт или измени сумму.",
        reply_markup=admin_review_keyboard(app_id)
    )


# ==========================================
# ✏️ АДМИН МЕНЯЕТ СУММУ ВРУЧНУЮ
# ==========================================

@dp.callback_query(F.data.startswith("edit_pay_"))
async def edit_payment(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("edit_pay_", ""))

    data = await state.get_data()

    if data.get("app_id") != app_id or data.get("views") is None:
        await callback.answer(
            "Сначала введи просмотры через проверку заявки.",
            show_alert=True
        )
        return

    await state.set_state(AdminState.amount)

    await callback.message.answer(
        "✏️ <b>ИЗМЕНЕНИЕ СУММЫ</b>\n\n"
        f"Автоматический расчёт: "
        f"<b>{money(data['calculated_amount'])}</b>\n\n"
        "Отправь новую сумму в долларах.\n"
        "Например: <code>25.50</code>"
    )

    await callback.answer()


@dp.message(AdminState.amount)
async def admin_enter_amount(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = Decimal(
            message.text.strip().replace(",", ".").replace("$", "")
        )
    except (InvalidOperation, AttributeError):
        await message.answer(
            "❌ Неверная сумма. Например: <code>25.50</code>"
        )
        return

    if amount < 0 or amount > Decimal("100000"):
        await message.answer("❌ Недопустимая сумма.")
        return

    data = await state.get_data()

    await state.update_data(
        final_amount=str(amount)
    )

    await state.set_state(AdminState.comment)

    await state.update_data(
        action="approve"
    )

    await message.answer(
        "💬 <b>КОММЕНТАРИЙ К ЗАЯВКЕ</b>\n\n"
        f"💰 Новая сумма: <b>{money(amount)}</b>\n\n"
        "Напиши комментарий для пользователя.\n"
        "Если комментарий не нужен, отправь символ <code>-</code>."
    )


# ==========================================
# ✅ ПОДТВЕРЖДЕНИЕ АВТОМАТИЧЕСКОЙ СУММЫ
# ==========================================

@dp.callback_query(F.data.startswith("auto_pay_"))
async def auto_payment(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("auto_pay_", ""))

    data = await state.get_data()

    if data.get("app_id") != app_id or data.get("views") is None:
        await callback.answer(
            "Данные проверки не найдены.",
            show_alert=True
        )
        return

    amount = Decimal(data["calculated_amount"])

    await state.update_data(
        final_amount=str(amount),
        action="approve"
    )

    await state.set_state(AdminState.comment)

    await callback.message.answer(
        "💬 <b>КОММЕНТАРИЙ К ЗАЯВКЕ</b>\n\n"
        f"📊 Просмотры: <b>{data['views']:,}</b>\n"
        f"💰 Сумма: <b>{money(amount)}</b>\n\n"
        "Напиши комментарий пользователю.\n"
        "Если комментарий не нужен, отправь <code>-</code>."
    )

    await callback.answer()


# ==========================================
# 💬 СОХРАНЕНИЕ КОММЕНТАРИЯ И ПРОВЕРКА
# ==========================================

@dp.message(AdminState.comment)
async def admin_enter_comment(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    app_id = data.get("app_id")
    action = data.get("action")

    comment = message.text.strip() if message.text else "-"

    if comment == "-":
        comment = ""

    await state.update_data(comment=comment)

    if action == "reject":
        await state.update_data(
            rejection_comment=comment
        )

        await message.answer(
            "❌ <b>ПОДТВЕРЖДЕНИЕ ОТКЛОНЕНИЯ</b>\n\n"
            f"🆔 Заявка: <b>#{app_id}</b>\n"
            f"💬 Причина: {html.escape(comment or 'Не указана')}\n\n"
            "Подтверди отклонение:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="❌ Отклонить заявку",
                            callback_data=f"confirm_reject_{app_id}"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="↩️ Отмена",
                            callback_data=f"cancel_pay_{app_id}"
                        )
                    ]
                ]
            )
        )
        return

    amount = Decimal(data["final_amount"])
    views = data["views"]

    await message.answer(
        "📋 <b>ПРОВЕРЬ ДАННЫЕ ПЕРЕД НАЧИСЛЕНИЕМ</b>\n\n"
        f"🆔 Заявка: <b>#{app_id}</b>\n"
        f"📊 Просмотры: <b>{views:,}</b>\n"
        f"💰 Начисление: <b>{money(amount)}</b>\n"
        f"💬 Комментарий: {html.escape(comment or 'Без комментария')}\n\n"
        "После подтверждения деньги поступят пользователю на баланс.",
        reply_markup=final_review_keyboard(app_id)
    )


# ==========================================
# 💰 НАЧИСЛЕНИЕ ДЕНЕГ ПОЛЬЗОВАТЕЛЮ
# ==========================================

@dp.callback_query(F.data.startswith("confirm_pay_"))
async def confirm_payment(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("confirm_pay_", ""))

    data = await state.get_data()

    if data.get("app_id") != app_id:
        await callback.answer(
            "Данные заявки не найдены. Начни проверку заново.",
            show_alert=True
        )
        return

    amount = Decimal(data["final_amount"])
    views = int(data["views"])
    comment = data.get("comment", "")

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    application = cur.fetchone()

    if not application or application["status"] != "pending":
        conn.close()
        await state.clear()
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    user_id = application["user_id"]

    cur.execute("""
    UPDATE applications
    SET status = 'paid',
        views = ?,
        amount = ?,
        comment = ?,
        processed_at = ?
    WHERE id = ? AND status = 'pending'
    """, (
        views,
        str(amount),
        comment,
        datetime.now(timezone.utc).isoformat(),
        app_id
    ))

    if cur.rowcount != 1:
        conn.close()
        await state.clear()
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    cur.execute("""
    UPDATE users
    SET balance = CAST(balance AS REAL) + ?
    WHERE user_id = ?
    """, (float(amount), user_id))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(amount),
        f"Оплата заявки #{app_id}",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    await state.clear()

    await send_sticker(user_id, "approved")

    try:
        await bot.send_message(
            user_id,
            "🎉 <b>ТВОЯ ЗАЯВКА ОПЛАЧЕНА!</b>\n\n"
            f"🆔 Заявка: <b>#{app_id}</b>\n"
            f"📊 Проверенные просмотры: <b>{views:,}</b>\n"
            f"💰 Начислено: <b>{money(amount)}</b>\n\n"
            f"💬 Комментарий администратора:\n"
            f"{html.escape(comment or 'Без комментария')}\n\n"
            f"💵 Текущий баланс: <b>{money(balance(user_id))}</b>\n\n"
            "Деньги уже на твоём балансе! 🐣"
        )
    except Exception as error:
        logger.warning(
            "Не удалось уведомить пользователя %s: %s",
            user_id,
            error
        )

    await callback.message.answer(
        "✅ <b>ЗАЯВКА УСПЕШНО ОПЛАЧЕНА</b>\n\n"
        f"🆔 Заявка: <b>#{app_id}</b>\n"
        f"👤 Пользователь: <code>{user_id}</code>\n"
        f"📊 Просмотры: <b>{views:,}</b>\n"
        f"💰 Начислено: <b>{money(amount)}</b>\n\n"
        "Баланс пользователя обновлён."
    )

    await callback.answer("Оплата выполнена!")


# ==========================================
# ❌ ОТКЛОНЕНИЕ ЗАЯВКИ
# ==========================================

@dp.callback_query(F.data.startswith("reject_"))
async def reject_application(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("reject_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    application = cur.fetchone()
    conn.close()

    if not application or application["status"] != "pending":
        await callback.answer(
            "Заявка уже обработана или не найдена.",
            show_alert=True
        )
        return

    await state.clear()
    await state.update_data(
        app_id=app_id,
        action="reject"
    )
    await state.set_state(AdminState.comment)

    await callback.message.answer(
        "❌ <b>ОТКЛОНЕНИЕ ЗАЯВКИ</b>\n\n"
        f"🆔 Заявка: <b>#{app_id}</b>\n"
        f"👤 Пользователь: <code>{application['user_id']}</code>\n\n"
        "Напиши причину отказа.\n"
        "Если причина не нужна, отправь <code>-</code>."
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("confirm_reject_"))
async def confirm_reject(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    app_id = int(callback.data.replace("confirm_reject_", ""))

    data = await state.get_data()

    if data.get("app_id") != app_id or data.get("action") != "reject":
        await callback.answer(
            "Данные отклонения не найдены.",
            show_alert=True
        )
        return

    comment = data.get("rejection_comment", "")

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT user_id, status FROM applications WHERE id = ?",
        (app_id,)
    )

    application = cur.fetchone()

    if not application or application["status"] != "pending":
        conn.close()
        await state.clear()
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    cur.execute("""
    UPDATE applications
    SET status = 'rejected',
        comment = ?,
        processed_at = ?
    WHERE id = ? AND status = 'pending'
    """, (
        comment,
        datetime.now(timezone.utc).isoformat(),
        app_id
    ))

    conn.commit()
    conn.close()

    await state.clear()

    user_id = application["user_id"]

    await send_sticker(user_id, "rejected")

    try:
        await bot.send_message(
            user_id,
            "❌ <b>ТВОЯ ЗАЯВКА ОТКЛОНЕНА</b>\n\n"
            f"🆔 Номер заявки: <b>#{app_id}</b>\n\n"
            f"💬 Причина от администратора:\n"
            f"{html.escape(comment or 'Причина не указана')}\n\n"
            "Если считаешь, что произошла ошибка, "
            "обратись к администрации."
        )
    except Exception as error:
        logger.warning(
            "Не удалось уведомить пользователя %s: %s",
            user_id,
            error
        )

    await callback.message.answer(
        f"❌ Заявка <b>#{app_id}</b> отклонена.\n"
        f"👤 Пользователь: <code>{user_id}</code>"
    )

    await callback.answer("Заявка отклонена!")


# ==========================================
# ↩️ ОТМЕНА ПРОВЕРКИ
# ==========================================

@dp.callback_query(F.data.startswith("cancel_pay_"))
async def cancel_payment(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    await state.clear()

    await callback.message.answer(
        "↩️ Действие отменено.\n"
        "Заявка не изменена."
    )

    await callback.answer("Отменено!")


# ==========================================
# 🐣 КОНЕЦ ЧАСТИ 4
# ==========================================

# ==========================================
# 💳 ВЫВОД ДЕНЕГ
# ==========================================

def withdrawal_keyboard(withdrawal_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Одобрить выплату",
                    callback_data=f"wdapprove_{withdrawal_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить выплату",
                    callback_data=f"wdreject_{withdrawal_id}"
                )
            ]
        ]
    )


@dp.message(Command("withdraw"))
async def withdraw_command(
    message: Message,
    state: FSMContext
):
    await state.clear()
    await state.set_state(WithdrawState.amount)

    await message.answer(
        "💳 <b>ВЫВОД ДЕНЕГ</b>\n\n"
        f"💰 Твой баланс: <b>{money(balance(message.from_user.id))}</b>\n"
        f"📌 Минимальный вывод: <b>{money(MIN_WITHDRAW)}</b>\n\n"
        "Введи сумму, которую хочешь вывести.\n"
        "Например: <code>30</code>"
    )


@dp.callback_query(F.data == "withdraw")
async def withdraw_callback(
    callback: CallbackQuery,
    state: FSMContext
):
    await state.clear()
    await state.set_state(WithdrawState.amount)

    await callback.message.answer(
        "💳 <b>ЗАЯВКА НА ВЫВОД</b>\n\n"
        f"💰 Доступно: <b>{money(balance(callback.from_user.id))}</b>\n"
        f"📌 Минимальная сумма: <b>{money(MIN_WITHDRAW)}</b>\n\n"
        "Введи сумму вывода."
    )

    await callback.answer()


@dp.message(WithdrawState.amount)
async def withdraw_amount(
    message: Message,
    state: FSMContext
):
    try:
        amount = Decimal(
            message.text.strip().replace(",", ".").replace("$", "")
        )
    except (InvalidOperation, AttributeError):
        await message.answer(
            "❌ Введи правильную сумму.\n"
            "Например: <code>30</code>"
        )
        return

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"❌ Минимальный вывод — <b>{money(MIN_WITHDRAW)}</b>."
        )
        return

    if amount > balance(message.from_user.id):
        await message.answer(
            "❌ Недостаточно денег на балансе."
        )
        return

    await state.update_data(
        withdrawal_amount=str(amount)
    )

    await state.set_state(WithdrawState.payment)

    await message.answer(
        f"💰 Сумма вывода: <b>{money(amount)}</b>\n\n"
        "💳 Теперь отправь реквизиты для выплаты.\n\n"
        "Например: номер карты или другой согласованный способ оплаты."
    )


@dp.message(WithdrawState.payment)
async def withdraw_payment(
    message: Message,
    state: FSMContext
):
    payment = message.text.strip() if message.text else ""

    if len(payment) < 4 or len(payment) > 300:
        await message.answer(
            "❌ Проверь реквизиты и отправь их ещё раз."
        )
        return

    data = await state.get_data()
    amount = Decimal(data["withdrawal_amount"])
    user_id = message.from_user.id

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT balance FROM users WHERE user_id = ?",
        (user_id,)
    )

    user = cur.fetchone()

    if not user or Decimal(user["balance"]) < amount:
        conn.close()
        await state.clear()

        await message.answer(
            "❌ Недостаточно средств. Заявка не создана."
        )
        return

    # Резервируем деньги до решения администратора.
    new_balance = Decimal(user["balance"]) - amount

    cur.execute("""
    UPDATE users
    SET balance = ?
    WHERE user_id = ?
    """, (str(new_balance), user_id))

    cur.execute("""
    INSERT INTO withdrawals (
        user_id, amount, payment, status, created_at
    )
    VALUES (?, ?, ?, 'pending', ?)
    """, (
        user_id,
        str(amount),
        payment,
        datetime.now(timezone.utc).isoformat()
    ))

    withdrawal_id = cur.lastrowid

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(-amount),
        f"Резервирование вывода #{withdrawal_id}",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    await state.clear()

    await send_sticker(message.chat.id, "withdraw")

    await message.answer(
        "📨 <b>ЗАЯВКА НА ВЫВОД СОЗДАНА!</b>\n\n"
        f"🆔 Номер: <b>#{withdrawal_id}</b>\n"
        f"💰 Сумма: <b>{money(amount)}</b>\n"
        "⏳ Статус: ожидает проверки.\n\n"
        "Деньги временно зарезервированы.\n"
        "После одобрения администратора выплата будет отмечена как выполненная.",
        reply_markup=main_menu()
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                "💳 <b>НОВАЯ ЗАЯВКА НА ВЫВОД</b>\n\n"
                f"🆔 Заявка: <b>#{withdrawal_id}</b>\n"
                f"👤 Пользователь: <code>{user_id}</code>\n"
                f"💰 Сумма: <b>{money(amount)}</b>\n"
                f"💳 Реквизиты: <code>{html.escape(payment)}</code>\n\n"
                "Выбери действие:",
                reply_markup=withdrawal_keyboard(withdrawal_id)
            )
        except Exception as error:
            logger.warning("Ошибка отправки админу: %s", error)


# ==========================================
# ✅ ОДОБРЕНИЕ ВЫВОДА АДМИНОМ
# ==========================================

@dp.callback_query(F.data.startswith("wdapprove_"))
async def approve_withdrawal(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    withdrawal_id = int(
        callback.data.replace("wdapprove_", "")
    )

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM withdrawals WHERE id = ?",
        (withdrawal_id,)
    )

    withdrawal = cur.fetchone()

    if not withdrawal or withdrawal["status"] != "pending":
        conn.close()
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    user_id = withdrawal["user_id"]
    amount = Decimal(withdrawal["amount"])

    cur.execute("""
    UPDATE withdrawals
    SET status = 'approved'
    WHERE id = ? AND status = 'pending'
    """, (withdrawal_id,))

    if cur.rowcount != 1:
        conn.close()
        await callback.answer("Уже обработано.", show_alert=True)
        return

    cur.execute("""
    UPDATE users
    SET paid = CAST(paid AS REAL) + ?
    WHERE user_id = ?
    """, (float(amount), user_id))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        "0.00",
        f"Вывод #{withdrawal_id} одобрен",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    try:
        await bot.send_message(
            user_id,
            "🎉 <b>ВЫВОД ОДОБРЕН!</b>\n\n"
            f"🆔 Заявка: <b>#{withdrawal_id}</b>\n"
            f"💰 Сумма: <b>{money(amount)}</b>\n\n"
            "Администратор подтвердил выплату.\n"
            "Спасибо, что работаешь с LOLLYPOP VPN! 🐣"
        )
    except Exception as error:
        logger.warning("Не удалось уведомить пользователя: %s", error)

    await callback.message.answer(
        "✅ <b>ВЫВОД ОДОБРЕН</b>\n\n"
        f"🆔 Заявка: #{withdrawal_id}\n"
        f"💰 Сумма: {money(amount)}"
    )

    await callback.answer("Одобрено!")


# ==========================================
# ❌ ОТКЛОНЕНИЕ ВЫВОДА И ВОЗВРАТ ДЕНЕГ
# ==========================================

@dp.callback_query(F.data.startswith("wdreject_"))
async def reject_withdrawal(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("⛔ Нет доступа!", show_alert=True)
        return

    withdrawal_id = int(
        callback.data.replace("wdreject_", "")
    )

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM withdrawals WHERE id = ?",
        (withdrawal_id,)
    )

    withdrawal = cur.fetchone()

    if not withdrawal or withdrawal["status"] != "pending":
        conn.close()
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    user_id = withdrawal["user_id"]
    amount = Decimal(withdrawal["amount"])

    cur.execute("""
    UPDATE withdrawals
    SET status = 'rejected'
    WHERE id = ? AND status = 'pending'
    """, (withdrawal_id,))

    if cur.rowcount != 1:
        conn.close()
        await callback.answer("Уже обработано.", show_alert=True)
        return

    cur.execute("""
    UPDATE users
    SET balance = CAST(balance AS REAL) + ?
    WHERE user_id = ?
    """, (float(amount), user_id))

    cur.execute("""
    INSERT INTO transactions (
        user_id, amount, description, created_at
    )
    VALUES (?, ?, ?, ?)
    """, (
        user_id,
        str(amount),
        f"Возврат отклонённого вывода #{withdrawal_id}",
        datetime.now(timezone.utc).isoformat()
    ))

    conn.commit()
    conn.close()

    try:
        await bot.send_message(
            user_id,
            "❌ <b>ЗАЯВКА НА ВЫВОД ОТКЛОНЕНА</b>\n\n"
            f"🆔 Номер: <b>#{withdrawal_id}</b>\n"
            f"💰 Возвращено на баланс: <b>{money(amount)}</b>\n\n"
            "Деньги снова доступны на твоём балансе."
        )
    except Exception as error:
        logger.warning("Ошибка уведомления: %s", error)

    await callback.message.answer(
        "❌ Вывод отклонён.\n"
        f"💰 {money(amount)} возвращено пользователю."
    )

    await callback.answer("Отклонено!")


# ==========================================
# 📖 ИСТОРИЯ ОПЕРАЦИЙ
# ==========================================

@dp.message(Command("history"))
async def history_command(message: Message):
    user_id = message.from_user.id

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT amount, description, created_at
    FROM transactions
    WHERE user_id = ?
    ORDER BY id DESC
    LIMIT 20
    """, (user_id,))

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await message.answer(
            "📭 История операций пока пустая.",
            reply_markup=main_menu()
        )
        return

    text = "📖 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>\n\n"

    for row in rows:
        text += (
            f"💵 Сумма: <b>{money(row['amount'])}</b>\n"
            f"📝 {html.escape(row['description'])}\n"
            f"🕒 {html.escape(row['created_at'][:16])}\n"
            "━━━━━━━━━━━━━━━━━━\n"
        )

    await message.answer(text, reply_markup=main_menu())


@dp.callback_query(F.data == "history")
async def history_callback(callback: CallbackQuery):
    user_id = callback.from_user.id

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT amount, description, created_at
    FROM transactions
    WHERE user_id = ?
    ORDER BY id DESC
    LIMIT 20
    """, (user_id,))

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await callback.message.answer(
            "📭 История операций пока пустая.",
            reply_markup=main_menu()
        )
        await callback.answer()
        return

    text = "📖 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>\n\n"

    for row in rows:
        text += (
            f"💵 Сумма: <b>{money(row['amount'])}</b>\n"
            f"📝 {html.escape(row['description'])}\n"
            f"🕒 {html.escape(row['created_at'][:16])}\n"
            "━━━━━━━━━━━━━━━━━━\n"
        )

    await callback.message.answer(
        text,
        reply_markup=main_menu()
    )

    await callback.answer()


# ==========================================
# 📊 АДМИН-ПАНЕЛЬ
# ==========================================

def admin_statistics():
    conn = db()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS total FROM users")
    users = cur.fetchone()["total"]

    cur.execute("SELECT COUNT(*) AS total FROM applications")
    applications = cur.fetchone()["total"]

    cur.execute("""
    SELECT COUNT(*) AS total
    FROM applications
    WHERE status = 'pending'
    """)
    pending = cur.fetchone()["total"]

    cur.execute("""
    SELECT COUNT(*) AS total
    FROM applications
    WHERE status = 'paid'
    """)
    paid_apps = cur.fetchone()["total"]

    cur.execute("""
    SELECT COUNT(*) AS total
    FROM applications
    WHERE status = 'rejected'
    """)
    rejected = cur.fetchone()["total"]

    cur.execute("""
    SELECT COUNT(*) AS total
    FROM withdrawals
    WHERE status = 'pending'
    """)
    pending_withdrawals = cur.fetchone()["total"]

    cur.execute("""
    SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) AS total
    FROM applications
    WHERE status = 'paid'
    """)
    paid_amount = cur.fetchone()["total"]

    conn.close()

    return (
        users,
        applications,
        pending,
        paid_apps,
        rejected,
        pending_withdrawals,
        paid_amount
    )


@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У тебя нет доступа к админ-панели.")
        return

    (
        users,
        applications,
        pending,
        paid_apps,
        rejected,
        pending_withdrawals,
        paid_amount
    ) = admin_statistics()

    await message.answer(
        "🛠 <b>АДМИН-ПАНЕЛЬ LOLLYPOP VPN</b>\n\n"
        "📊 <b>ОБЩАЯ СТАТИСТИКА</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📥 Всего заявок: <b>{applications}</b>\n"
        f"⏳ Ожидают проверки: <b>{pending}</b>\n"
        f"✅ Оплачено заявок: <b>{paid_apps}</b>\n"
        f"❌ Отклонено заявок: <b>{rejected}</b>\n"
        f"💳 Ожидают вывода: <b>{pending_withdrawals}</b>\n"
        f"💰 Всего начислено: <b>{money(paid_amount)}</b>\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⚙️ <b>КОМАНДЫ АДМИНИСТРАТОРА</b>\n\n"
        "/admin — статистика\n"
        "/addbalance ID СУММА — добавить баланс\n"
        "/delbalance ID СУММА — снять баланс\n"
        "/broadcast — рассылка сообщения\n"
        "/cancel — отменить действие"
    )


# ==========================================
# ➕ ДОБАВЛЕНИЕ БАЛАНСА АДМИНОМ
# ==========================================

@dp.message(Command("addbalance"))
async def admin_add_balance(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/addbalance ID СУММА</code>\n\n"
            "Например:\n"
            "<code>/addbalance 123456789 10</code>"
        )
        return

    try:
        user_id = int(parts[1])
        amount = Decimal(parts[2].replace(",", "."))
    except (ValueError, InvalidOperation):
        await message.answer("❌ Неверный ID или сумма.")
        return

    if amount <= 0 or amount > Decimal("100000"):
        await message.answer("❌ Недопустимая сумма.")
        return

    result = add_balance(
        user_id,
        amount,
        "Ручное начисление администратором"
    )

    if result is False:
        await message.answer("❌ Пользователь не найден.")
        return

    await message.answer(
        "✅ <b>БАЛАНС ПОПОЛНЕН</b>\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"💰 Добавлено: <b>{money(amount)}</b>\n"
        f"💵 Новый баланс: <b>{money(result)}</b>"
    )

    try:
        await bot.send_message(
            user_id,
            "🎁 <b>ТЕБЕ НАЧИСЛЕНЫ ДЕНЬГИ!</b>\n\n"
            f"💰 Начислено: <b>{money(amount)}</b>\n"
            f"💵 Текущий баланс: <b>{money(balance(user_id))}</b>"
        )
    except Exception:
        pass


# ==========================================
# ➖ СНЯТИЕ БАЛАНСА АДМИНОМ
# ==========================================

@dp.message(Command("delbalance"))
async def admin_del_balance(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/delbalance ID СУММА</code>"
        )
        return

    try:
        user_id = int(parts[1])
        amount = Decimal(parts[2].replace(",", "."))
    except (ValueError, InvalidOperation):
        await message.answer("❌ Неверный ID или сумма.")
        return

    if amount <= 0:
        await message.answer("❌ Сумма должна быть больше нуля.")
        return

    result = subtract_balance(
        user_id,
        amount,
        "Списание администратором"
    )

    if not result:
        await message.answer(
            "❌ Пользователь не найден или недостаточно средств."
        )
        return

    await message.answer(
        "✅ Деньги списаны.\n\n"
        f"👤 ID: <code>{user_id}</code>\n"
        f"💰 Списано: <b>{money(amount)}</b>"
    )


# ==========================================
# 📢 РАССЫЛКА СООБЩЕНИЙ
# ==========================================

@dp.message(Command("broadcast"))
async def broadcast_start(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    await state.clear()
    await state.set_state(AdminState.broadcast)

    await message.answer(
        "📢 <b>РАССЫЛКА</b>\n\n"
        "Отправь сообщение, которое нужно разослать пользователям.\n\n"
        "Для отмены напиши /cancel."
    )


@dp.message(AdminState.broadcast)
async def broadcast_send(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    if not message.text:
        await message.answer(
            "❌ Пока поддерживается только текстовая рассылка."
        )
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("SELECT user_id FROM users")
    users = cur.fetchall()

    conn.close()

    success = 0
    failed = 0

    for row in users:
        try:
            await bot.send_message(
                row["user_id"],
                "📢 <b>СООБЩЕНИЕ LOLLYPOP VPN</b>\n\n"
                f"{html.escape(message.text)}"
            )
            success += 1
        except Exception:
            failed += 1

        await asyncio.sleep(0.05)

    await state.clear()

    await message.answer(
        "✅ <b>РАССЫЛКА ЗАВЕРШЕНА</b>\n\n"
        f"📨 Успешно отправлено: <b>{success}</b>\n"
        f"❌ Не доставлено: <b>{failed}</b>"
    )


# ==========================================
# ℹ️ ПОМОЩЬ
# ==========================================

@dp.callback_query(F.data == "help")
async def help_callback(callback: CallbackQuery):
    await callback.message.answer(
        "ℹ️ <b>ПОМОЩЬ LOLLYPOP VPN</b>\n\n"
        "🎬 <b>Отправка видео</b>\n"
        "Выбирай категорию и отправляй ссылку.\n\n"
        "💰 <b>Баланс</b>\n"
        "Здесь отображаются начисления и выплаты.\n\n"
        "🎁 <b>Рефералы</b>\n"
        "Приглашай пользователей и получай бонусы "
        "за подтверждённое вступление в группу.\n\n"
        "💳 <b>Вывод</b>\n"
        "Создавай заявку, когда накопишь минимальную сумму.\n\n"
        "📖 <b>История</b>\n"
        "Смотри все операции по своему балансу.",
        reply_markup=back_menu()
    )

    await callback.answer()


# ==========================================
# ❌ ОТМЕНА ДЕЙСТВИЯ
# ==========================================

@dp.message(Command("cancel"))
async def cancel_command(
    message: Message,
    state: FSMContext
):
    await state.clear()

    await message.answer(
        "↩️ Действие отменено.",
        reply_markup=main_menu()
    )


# ==========================================
# 🚀 ЗАПУСК БОТА
# ==========================================

async def main():
    init_db()

    logger.info("🐣 LOLLYPOP VPN запускается...")

    await bot.delete_webhook(drop_pending_updates=True)

    await dp.start_polling(
        bot,
        allowed_updates=dp.resolve_used_update_types()
    )


if __name__ == "__main__":
    asyncio.run(main())


# ==========================================
# 🐣 КОНЕЦ ЧАСТИ 5
# ==========================================
