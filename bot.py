
import os
import sqlite3
import asyncio
from decimal import Decimal, InvalidOperation
from datetime import datetime
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, ReplyKeyboardMarkup,
    KeyboardButton, BotCommand
)
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.exceptions import TelegramBadRequest


# =====================================================
# CONFIGURATION
# =====================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "@lollypopvpn").strip()
DB_PATH = os.getenv("DB_PATH", "bot.db")

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing in Railway Variables")

REF_REWARD = Decimal("1.00")
MIN_WITHDRAW = Decimal("5.00")

RATES = {
    "vpn": Decimal("10"),
    "ai": Decimal("5"),
    "clips": Decimal("3")
}

CATEGORY_NAMES = {
    "vpn": "🛡️ Контент, связанный напрямую с VPN",
    "ai": "🤖 Контент об ИИ",
    "clips": "✂️ Перезаливы и нарезки"
}

bot = Bot(
    BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())


# =====================================================
# FSM STATES
# =====================================================

class VideoForm(StatesGroup):
    category = State()
    link = State()
    views = State()
    proof = State()


class WithdrawForm(StatesGroup):
    amount = State()
    address = State()


class AdminForm(StatesGroup):
    target_id = State()
    balance_amount = State()
    video_amount = State()
    video_comment = State()
    video_reject_comment = State()
    wd_amount = State()
    wd_comment = State()
    wd_reject_comment = State()


# =====================================================
# DATABASE
# =====================================================

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA foreign_keys=ON")


def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        tg_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        balance TEXT DEFAULT '0.00',
        total_earned TEXT DEFAULT '0.00',
        total_paid TEXT DEFAULT '0.00',
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS referral_links (
        referrer_id INTEGER PRIMARY KEY,
        invite_link TEXT UNIQUE
    );

    CREATE TABLE IF NOT EXISTS referrals (
        referred_id INTEGER PRIMARY KEY,
        referrer_id INTEGER NOT NULL,
        active INTEGER DEFAULT 1,
        created_at TEXT,
        updated_at TEXT
    );

    CREATE TABLE IF NOT EXISTS videos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        username TEXT,
        category TEXT,
        video_url TEXT,
        views INTEGER,
        proof_file_id TEXT,
        proof_type TEXT,
        rate TEXT,
        reward TEXT DEFAULT '0.00',
        status TEXT DEFAULT 'pending',
        admin_comment TEXT DEFAULT '',
        submitted_at TEXT,
        reviewed_at TEXT
    );

    CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        amount TEXT,
        address TEXT,
        status TEXT DEFAULT 'pending',
        admin_comment TEXT DEFAULT '',
        created_at TEXT,
        reviewed_at TEXT
    );

    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        amount TEXT,
        operation TEXT,
        description TEXT,
        created_at TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_videos_status
    ON videos(status);

    CREATE INDEX IF NOT EXISTS idx_withdrawals_status
    ON withdrawals(status);

    CREATE INDEX IF NOT EXISTS idx_transactions_user
    ON transactions(user_id);
    """)
    db.commit()


def now():
    return datetime.now().strftime("%d.%m.%Y %H:%M")


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def money_text(value):
    return f"${money(value):.2f}"


def get_user(user_id):
    return db.execute(
        "SELECT * FROM users WHERE tg_id=?",
        (user_id,)
    ).fetchone()


def register_user(user):
    db.execute("""
        INSERT OR IGNORE INTO users
        (tg_id, username, first_name, balance, total_earned,
         total_paid, created_at)
        VALUES (?, ?, ?, '0.00', '0.00', '0.00', ?)
    """, (
        user.id,
        user.username,
        user.first_name,
        now()
    ))

    db.execute("""
        UPDATE users SET username=?, first_name=?
        WHERE tg_id=?
    """, (user.username, user.first_name, user.id))

    db.commit()


def add_transaction(user_id, amount, operation, description):
    db.execute("""
        INSERT INTO transactions
        (user_id, amount, operation, description, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (
        user_id,
        str(money(amount)),
        operation,
        description,
        now()
    ))


def change_balance(user_id, amount, description,
                   operation="credit"):
    user = get_user(user_id)

    if not user:
        return False

    amount = money(amount)
    current = money(user["balance"])

    if operation == "debit":
        new_balance = current - amount
        earned_change = Decimal("0")
    else:
        new_balance = current + amount
        earned_change = amount

    db.execute("""
        UPDATE users
        SET balance=?,
            total_earned=CAST(total_earned AS REAL)+?
        WHERE tg_id=?
    """, (
        str(new_balance),
        float(earned_change),
        user_id
    ))

    add_transaction(
        user_id,
        -amount if operation == "debit" else amount,
        operation,
        description
    )

    db.commit()
    return True


def get_available_balance(user_id):
    user = get_user(user_id)

    if not user:
        return Decimal("0")

    balance = money(user["balance"])

    pending = db.execute("""
        SELECT amount FROM withdrawals
        WHERE user_id=? AND status='pending'
    """, (user_id,)).fetchall()

    reserved = sum(
        (money(row["amount"]) for row in pending),
        Decimal("0")
    )

    return balance - reserved


def is_admin(user_id):
    return user_id in ADMIN_IDS


def format_user(user_id):
    user = get_user(user_id)

    if not user:
        return f"ID: <code>{user_id}</code>"

    username = (
        f"@{escape(user['username'])}"
        if user["username"] else "без username"
    )

    return (
        f"👤 {escape(user['first_name'] or 'Пользователь')}\n"
        f"🔹 {username}\n"
        f"🆔 <code>{user_id}</code>"
    )


# =====================================================
# KEYBOARDS
# =====================================================

def main_menu():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📤 Подать видео"),
                KeyboardButton(text="💰 Мой баланс")
            ],
            [
                KeyboardButton(text="👥 Рефералы"),
                KeyboardButton(text="💸 Вывести деньги")
            ],
            [
                KeyboardButton(text="📋 История"),
                KeyboardButton(text="ℹ️ Помощь")
            ]
        ],
        resize_keyboard=True
    )


def category_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛡️ VPN — $10 / 10 000",
            callback_data="cat:vpn"
        )],
        [InlineKeyboardButton(
            text="🤖 ИИ — $5 / 10 000",
            callback_data="cat:ai"
        )],
        [InlineKeyboardButton(
            text="✂️ Нарезки — $3 / 10 000",
            callback_data="cat:clips"
        )],
        [InlineKeyboardButton(
            text="❌ Отмена",
            callback_data="cancel_user"
        )]
    ])


def admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📊 Статистика",
                callback_data="adm:stats"
            ),
            InlineKeyboardButton(
                text="👥 Пользователи",
                callback_data="adm:users"
            )
        ],
        [
            InlineKeyboardButton(
                text="🎬 Заявки на видео",
                callback_data="adm:videos"
            )
        ],
        [
            InlineKeyboardButton(
                text="💸 Заявки на вывод",
                callback_data="adm:withdrawals"
            )
        ],
        [
            InlineKeyboardButton(
                text="➕ Начислить баланс",
                callback_data="adm:add"
            ),
            InlineKeyboardButton(
                text="➖ Списать баланс",
                callback_data="adm:subtract"
            )
        ]
    ])


def video_admin_keyboard(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Принять",
                callback_data=f"video_accept:{video_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"video_reject:{video_id}"
            )
        ]
    ])


def withdrawal_admin_keyboard(withdrawal_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Одобрить",
                callback_data=f"wd_accept:{withdrawal_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"wd_reject:{withdrawal_id}"
            )
        ]
    ])


# =====================================================
# REFERRAL LINK
# =====================================================

async def get_referral_link(user_id):
    row = db.execute("""
        SELECT invite_link FROM referral_links
        WHERE referrer_id=?
    """, (user_id,)).fetchone()

    if row:
        return row["invite_link"]

    invite = await bot.create_chat_invite_link(
        chat_id=CHANNEL_ID,
        name=f"Referral {user_id}"
    )

    db.execute("""
        INSERT INTO referral_links
        (referrer_id, invite_link)
        VALUES (?, ?)
    """, (user_id, invite.invite_link))

    db.commit()

    return invite.invite_link


# =====================================================
# REFERRAL STATISTICS
# =====================================================

def referral_stats(user_id):
    rows = db.execute("""
        SELECT active FROM referrals
        WHERE referrer_id=?
    """, (user_id,)).fetchall()

    total = len(rows)
    active = sum(1 for row in rows if row["active"] == 1)
    left = total - active

    return total, active, left

# =====================================================
# START AND MAIN MENU
# =====================================================

@dp.message(CommandStart())
async def start_handler(message: Message, state: FSMContext):
    await state.clear()
    register_user(message.from_user)

    user_id = message.from_user.id

    text = (
        "🐣 <b>Добро пожаловать в LollyPop VPN!</b>\n\n"
        "💰 Здесь ты можешь зарабатывать на видео "
        "и приглашении новых подписчиков.\n\n"
        "📤 Подавай видео на проверку.\n"
        "👥 Приглашай людей и получай $1 за подписчика.\n"
        "💸 Следи за балансом и выводи заработанное."
    )

    await message.answer(text, reply_markup=main_menu())


@dp.message(Command("menu"))
@dp.message(F.text == "🏠 Главное меню")
async def menu_handler(message: Message, state: FSMContext):
    await state.clear()
    register_user(message.from_user)

    user = get_user(message.from_user.id)

    await message.answer(
        f"🐣 <b>LollyPop VPN</b>\n\n"
        f"💰 Баланс: <b>{money_text(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money_text(user['total_paid'])}</b>\n\n"
        f"Выбери нужный раздел:",
        reply_markup=main_menu()
    )


# =====================================================
# CANCEL
# =====================================================

@dp.callback_query(F.data == "cancel_user")
async def cancel_callback(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer("Действие отменено")

    await callback.message.answer(
        "❌ Действие отменено.",
        reply_markup=main_menu()
    )


@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_menu()
    )


# =====================================================
# BALANCE
# =====================================================

@dp.message(Command("balance"))
@dp.message(F.text == "💰 Мой баланс")
async def balance_handler(message: Message):
    register_user(message.from_user)

    user_id = message.from_user.id
    user = get_user(user_id)

    available = get_available_balance(user_id)

    videos_count = db.execute("""
        SELECT COUNT(*) AS total FROM videos
        WHERE user_id=?
    """, (user_id,)).fetchone()["total"]

    pending_count = db.execute("""
        SELECT COUNT(*) AS total FROM videos
        WHERE user_id=? AND status='pending'
    """, (user_id,)).fetchone()["total"]

    text = (
        "💰 <b>ТВОЙ БАЛАНС</b>\n\n"
        f"💵 Баланс: <b>{money_text(user['balance'])}</b>\n"
        f"💸 Всего заработано: <b>{money_text(user['total_earned'])}</b>\n"
        f"🏦 Выплачено: <b>{money_text(user['total_paid'])}</b>\n"
        f"🔒 Доступно для вывода: <b>{money_text(max(available, Decimal('0')))}</b>\n\n"
        f"🎬 Всего заявок: <b>{videos_count}</b>\n"
        f"🕓 На проверке: <b>{pending_count}</b>\n\n"
        "🐣 Продолжай зарабатывать вместе с LollyPop VPN!"
    )

    await message.answer(text)


# =====================================================
# REFERRALS
# =====================================================

@dp.message(Command("ref"))
@dp.message(F.text == "👥 Рефералы")
async def referral_handler(message: Message):
    register_user(message.from_user)

    user_id = message.from_user.id

    try:
        link = await get_referral_link(user_id)
    except Exception:
        await message.answer(
            "⚠️ Не удалось создать реферальную ссылку.\n\n"
            "Проверь, что бот является администратором канала."
        )
        return

    total, active, left = referral_stats(user_id)

    earned = money(
        db.execute("""
            SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) AS total
            FROM transactions
            WHERE user_id=? AND description LIKE 'Реферал:%'
            AND operation='credit'
        """, (user_id,)).fetchone()["total"]
    )

    await message.answer(
        "👥 <b>ТВОЯ РЕФЕРАЛЬНАЯ СИСТЕМА</b>\n\n"
        "🔗 Твоя персональная ссылка:\n"
        f"<code>{escape(link)}</code>\n\n"
        "💵 Награда за одного подписчика: <b>$1.00</b>\n\n"
        f"👤 Всего приглашено: <b>{total}</b>\n"
        f"🟢 Сейчас подписаны: <b>{active}</b>\n"
        f"🔴 Отписались: <b>{left}</b>\n"
        f"💰 Заработано по рефералам: <b>{money_text(earned)}</b>\n\n"
        "ℹ️ Если приглашённый человек отпишется, "
        "награда будет списана с твоего баланса."
    )


# =====================================================
# CHANNEL JOIN / LEAVE TRACKING
# =====================================================

@dp.chat_member()
async def referral_member_handler(event):
    if str(event.chat.id) != str(CHANNEL_ID) and (
        not event.chat.username
        or event.chat.username.lower() != CHANNEL_ID.lstrip("@").lower()
    ):
        return

    user_id = event.new_chat_member.user.id

    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    was_member = old_status in ("member", "administrator", "creator")
    is_member = new_status in ("member", "administrator", "creator")

    if was_member == is_member:
        return

    existing = db.execute("""
        SELECT * FROM referrals WHERE referred_id=?
    """, (user_id,)).fetchone()

    # New subscriber
    if is_member:
        invite = event.invite_link

        if existing:
            if existing["active"] == 0:
                referrer_id = existing["referrer_id"]

                db.execute("""
                    UPDATE referrals
                    SET active=1, updated_at=?
                    WHERE referred_id=?
                """, (now(), user_id))

                change_balance(
                    referrer_id,
                    REF_REWARD,
                    f"Реферал: повторная подписка пользователя {user_id}",
                    "credit"
                )

                db.commit()

                try:
                    await bot.send_message(
                        referrer_id,
                        "🟢 <b>Твой реферал вернулся!</b>\n\n"
                        "💰 На баланс снова начислен $1.00."
                    )
                except Exception:
                    pass

            return

        if not invite:
            return

        ref_row = db.execute("""
            SELECT referrer_id FROM referral_links
            WHERE invite_link=?
        """, (invite.invite_link,)).fetchone()

        if not ref_row:
            return

        referrer_id = ref_row["referrer_id"]

        if referrer_id == user_id:
            return

        register_user(event.new_chat_member.user)

        db.execute("""
            INSERT INTO referrals
            (referred_id, referrer_id, active, created_at, updated_at)
            VALUES (?, ?, 1, ?, ?)
        """, (user_id, referrer_id, now(), now()))

        change_balance(
            referrer_id,
            REF_REWARD,
            f"Реферал: новый подписчик {user_id}",
            "credit"
        )

        try:
            await bot.send_message(
                referrer_id,
                "🎉 <b>Новый реферал!</b>\n\n"
                "👤 По твоей ссылке подписался новый человек.\n"
                "💰 Начислено: <b>$1.00</b>\n"
                "🐣 Спасибо за приглашение!"
            )
        except Exception:
            pass

    # Subscriber left
    else:
        if not existing or existing["active"] == 0:
            return

        referrer_id = existing["referrer_id"]

        db.execute("""
            UPDATE referrals
            SET active=0, updated_at=?
            WHERE referred_id=?
        """, (now(), user_id))

        change_balance(
            referrer_id,
            REF_REWARD,
            f"Реферал: отписка пользователя {user_id}",
            "debit"
        )

        try:
            await bot.send_message(
                referrer_id,
                "🔴 <b>Реферал отписался от канала.</b>\n\n"
                "💸 С баланса списано $1.00."
            )
        except Exception:
            pass


# =====================================================
# VIDEO APPLICATION
# =====================================================

@dp.message(Command("submit"))
@dp.message(F.text == "📤 Подать видео")
async def submit_video(message: Message, state: FSMContext):
    register_user(message.from_user)

    await state.clear()
    await state.set_state(VideoForm.category)

    await message.answer(
        "🎬 <b>ПОДАЧА ВИДЕО</b>\n\n"
        "Выбери категорию своего контента:\n\n"
        "💵 Оплата рассчитывается за каждые 10 000 просмотров.",
        reply_markup=category_keyboard()
    )


@dp.callback_query(F.data.startswith("cat:"))
async def choose_category(callback: CallbackQuery, state: FSMContext):
    category = callback.data.split(":", 1)[1]

    if category not in RATES:
        await callback.answer("Неизвестная категория", show_alert=True)
        return

    await state.update_data(category=category)
    await state.set_state(VideoForm.link)

    await callback.answer()

    await callback.message.answer(
        f"✅ Выбрана категория: <b>{CATEGORY_NAMES[category]}</b>\n\n"
        "🔗 Теперь отправь ссылку на своё видео."
    )


@dp.message(VideoForm.link)
async def video_link_handler(message: Message, state: FSMContext):
    link = (message.text or "").strip()

    if not (
        link.startswith("https://")
        or link.startswith("http://")
    ):
        await message.answer(
            "⚠️ Отправь действительную ссылку, начинающуюся с https://"
        )
        return

    await state.update_data(video_url=link)
    await state.set_state(VideoForm.views)

    await message.answer(
        "👁️ <b>СКОЛЬКО ПРОСМОТРОВ НА ВИДЕО?</b>\n\n"
        "Введи точное количество просмотров числом.\n\n"
        "📊 Правила шагов:\n"
        "• До 50 000 — шаг 5 000.\n"
        "• От 50 000 до 100 000 — шаг 25 000.\n"
        "• От 100 000 до 1 000 000 — шаг 50 000.\n\n"
        "Например: <code>25000</code>"
    )


@dp.message(VideoForm.views)
async def video_views_handler(message: Message, state: FSMContext):
    try:
        views = int((message.text or "").replace(" ", "").replace(",", ""))
    except ValueError:
        await message.answer("⚠️ Введи количество просмотров целым числом.")
        return

    if views <= 0 or views > 1_000_000:
        await message.answer(
            "⚠️ Минимум — 1 просмотр, максимум — 1 000 000."
        )
        return

    if views < 50_000:
        step = 5_000
    elif views <= 100_000:
        step = 25_000
    else:
        step = 50_000

    if views % step != 0:
        await message.answer(
            f"⚠️ Неправильный шаг.\n"
            f"Для указанного диапазона используй шаг {step:,} просмотров."
        )
        return

    data = await state.get_data()
    category = data["category"]

    rate = RATES[category]
    reward = (rate * Decimal(views) / Decimal(10_000)).quantize(
        Decimal("0.01")
    )

    await state.update_data(
        views=views,
        calculated_reward=str(reward)
    )

    await state.set_state(VideoForm.proof)

    await message.answer(
        "📱 <b>ОСТАЛСЯ ПОСЛЕДНИЙ ШАГ!</b>\n\n"
        f"👁️ Просмотры: <b>{views:,}</b>\n"
        f"💵 Предварительная выплата: <b>{money_text(reward)}</b>\n\n"
        "📹 Теперь отправь запись экрана со статистикой видео.\n\n"
        "⚠️ Запись должна подтверждать количество просмотров."
    )


@dp.message(VideoForm.proof)
async def video_proof_handler(message: Message, state: FSMContext):
    proof_file_id = None
    proof_type = None

    if message.video:
        proof_file_id = message.video.file_id
        proof_type = "video"

    elif message.document:
        proof_file_id = message.document.file_id
        proof_type = "document"

    else:
        await message.answer(
            "⚠️ Отправь запись экрана как видео или файл."
        )
        return

    data = await state.get_data()

    user_id = message.from_user.id
    category = data["category"]

    cursor = db.execute("""
        INSERT INTO videos
        (user_id, username, category, video_url, views,
         proof_file_id, proof_type, rate, reward,
         status, submitted_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
    """, (
        user_id,
        message.from_user.username,
        category,
        data["video_url"],
        data["views"],
        proof_file_id,
        proof_type,
        str(RATES[category]),
        data["calculated_reward"],
        now()
    ))

    video_id = cursor.lastrowid
    db.commit()

    await state.clear()

    await message.answer(
        "✅ <b>ЗАЯВКА ОТПРАВЛЕНА!</b>\n\n"
        f"🆔 Номер заявки: <b>#{video_id}</b>\n"
        f"📂 Категория: {CATEGORY_NAMES[category]}\n"
        f"👁️ Просмотры: <b>{data['views']:,}</b>\n"
        f"💰 Предварительная сумма: <b>{money_text(data['calculated_reward'])}</b>\n\n"
        "🕓 Администратор проверит твою заявку.\n"
        "После проверки ты получишь уведомление."
    )

    admin_text = (
        f"🎬 <b>НОВАЯ ЗАЯВКА НА ВИДЕО #{video_id}</b>\n\n"
        f"{format_user(user_id)}\n\n"
        f"📂 Категория: {CATEGORY_NAMES[category]}\n"
        f"🔗 Видео: {escape(data['video_url'])}\n"
        f"👁️ Просмотры: <b>{data['views']:,}</b>\n"
        f"💵 Предварительная сумма: <b>{money_text(data['calculated_reward'])}</b>\n"
        f"📅 Дата: {now()}\n\n"
        "📱 Запись экрана прикреплена к заявке."
    )

    for admin_id in ADMIN_IDS:
        try:
            if proof_type == "video":
                await bot.send_video(
                    admin_id,
                    proof_file_id,
                    caption=admin_text,
                    reply_markup=video_admin_keyboard(video_id)
                )
            else:
                await bot.send_document(
                    admin_id,
                    proof_file_id,
                    caption=admin_text,
                    reply_markup=video_admin_keyboard(video_id)
                )
        except Exception:
            try:
                await bot.send_message(
                    admin_id,
                    admin_text,
                    reply_markup=video_admin_keyboard(video_id)
                )
            except Exception:
                pass


# =====================================================
# WITHDRAWAL APPLICATION
# =====================================================

@dp.message(Command("withdraw"))
@dp.message(F.text == "💸 Вывести деньги")
async def withdraw_start(message: Message, state: FSMContext):
    register_user(message.from_user)

    available = get_available_balance(message.from_user.id)

    if available < MIN_WITHDRAW:
        await message.answer(
            "💸 <b>ВЫВОД СРЕДСТВ</b>\n\n"
            f"💰 Доступно: {money_text(max(available, Decimal('0')))}\n"
            f"📌 Минимальная сумма: {money_text(MIN_WITHDRAW)}\n\n"
            "⚠️ Пока недостаточно средств для вывода."
        )
        return

    await state.clear()
    await state.set_state(WithdrawForm.amount)

    await message.answer(
        "💸 <b>ЗАЯВКА НА ВЫВОД</b>\n\n"
        f"💰 Доступно: <b>{money_text(available)}</b>\n"
        f"📌 Минимальный вывод: <b>{money_text(MIN_WITHDRAW)}</b>\n\n"
        "Введи сумму, которую хочешь вывести."
    )


@dp.message(WithdrawForm.amount)
async def withdraw_amount_handler(message: Message, state: FSMContext):
    try:
        amount = money((message.text or "").replace(",", "."))
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Введи корректную сумму. Например: 30")
        return

    available = get_available_balance(message.from_user.id)

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"⚠️ Минимальный вывод — {money_text(MIN_WITHDRAW)}."
        )
        return

    if amount > available:
        await message.answer(
            f"⚠️ Недостаточно средств.\n"
            f"Доступно: {money_text(max(available, Decimal('0')))}"
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawForm.address)

    await message.answer(
        "💳 Теперь отправь реквизиты для получения выплаты.\n\n"
        "Например: номер карты или другой поддерживаемый способ получения."
    )


@dp.message(WithdrawForm.address)
async def withdraw_address_handler(message: Message, state: FSMContext):
    address = (message.text or "").strip()

    if len(address) < 5 or len(address) > 200:
        await message.answer("⚠️ Проверь реквизиты и отправь их ещё раз.")
        return

    data = await state.get_data()
    user_id = message.from_user.id
    amount = money(data["amount"])

    if amount > get_available_balance(user_id):
        await state.clear()
        await message.answer(
            "⚠️ Недостаточно доступных средств. Начни заявку заново."
        )
        return

    cursor = db.execute("""
        INSERT INTO withdrawals
        (user_id, amount, address, status, created_at)
        VALUES (?, ?, ?, 'pending', ?)
    """, (user_id, str(amount), address, now()))

    withdrawal_id = cursor.lastrowid
    db.commit()

    await state.clear()

    await message.answer(
        "✅ <b>ЗАЯВКА НА ВЫВОД ОТПРАВЛЕНА!</b>\n\n"
        f"🆔 Заявка: <b>#{withdrawal_id}</b>\n"
        f"💰 Сумма: <b>{money_text(amount)}</b>\n"
        "🕓 Ожидай проверки администратора."
    )

    text = (
        f"💸 <b>НОВАЯ ЗАЯВКА НА ВЫВОД #{withdrawal_id}</b>\n\n"
        f"{format_user(user_id)}\n\n"
        f"💰 Сумма: <b>{money_text(amount)}</b>\n"
        f"💳 Реквизиты: <code>{escape(address)}</code>\n"
        f"📅 Дата: {now()}"
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                text,
                reply_markup=withdrawal_admin_keyboard(withdrawal_id)
            )
        except Exception:
            pass


# =====================================================
# USER HISTORY
# =====================================================

@dp.message(Command("history"))
@dp.message(F.text == "📋 История")
async def history_handler(message: Message):
    user_id = message.from_user.id

    transactions = db.execute("""
        SELECT * FROM transactions
        WHERE user_id=?
        ORDER BY id DESC LIMIT 10
    """, (user_id,)).fetchall()

    videos = db.execute("""
        SELECT * FROM videos
        WHERE user_id=?
        ORDER BY id DESC LIMIT 5
    """, (user_id,)).fetchall()

    withdrawals = db.execute("""
        SELECT * FROM withdrawals
        WHERE user_id=?
        ORDER BY id DESC LIMIT 5
    """, (user_id,)).fetchall()

    text = "📋 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>\n\n"

    text += "💰 <b>Последние начисления и списания:</b>\n"

    if transactions:
        for row in transactions:
            sign = "+" if money(row["amount"]) >= 0 else ""
            text += (
                f"• {sign}{money_text(row['amount'])} — "
                f"{escape(row['description'])}\n"
            )
    else:
        text += "Пока операций нет.\n"

    text += "\n🎬 <b>Последние заявки на видео:</b>\n"

    if videos:
        for row in videos:
            text += (
                f"• #{row['id']} — {escape(row['status'])} — "
                f"{money_text(row['reward'])}\n"
            )
    else:
        text += "Заявок пока нет.\n"

    text += "\n💸 <b>Последние выводы:</b>\n"

    if withdrawals:
        for row in withdrawals:
            text += (
                f"• #{row['id']} — {escape(row['status'])} — "
                f"{money_text(row['amount'])}\n"
            )
    else:
        text += "Выводов пока нет.\n"

    await message.answer(text)


# =====================================================
# HELP
# =====================================================

@dp.message(Command("help"))
@dp.message(F.text == "ℹ️ Помощь")
async def help_handler(message: Message):
    await message.answer(
        "ℹ️ <b>ПОМОЩЬ LollyPop VPN</b>\n\n"
        "📤 Подать видео — отправить видео на проверку.\n"
        "💰 Мой баланс — посмотреть заработок.\n"
        "👥 Рефералы — получить личную ссылку.\n"
        "💸 Вывести деньги — создать заявку на выплату.\n"
        "📋 История — посмотреть операции.\n\n"
        "💵 Реферальная награда: $1 за подписчика.\n"
        "🎬 Оплата видео рассчитывается за 10 000 просмотров.\n\n"
        "🐣 Спасибо, что выбираешь LollyPop VPN!"
    )
            
# =====================================================
# ADMIN PANEL
# =====================================================

@dp.message(Command("admin"))
async def admin_handler(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.clear()

    await message.answer(
        "👑 <b>АДМИНИСТРАТИВНАЯ ПАНЕЛЬ</b>\n\n"
        "🐣 LollyPop VPN\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_menu()
    )


# =====================================================
# ADMIN STATISTICS
# =====================================================

@dp.callback_query(F.data == "adm:stats")
async def admin_stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    users = db.execute(
        "SELECT COUNT(*) AS n FROM users"
    ).fetchone()["n"]

    videos = db.execute(
        "SELECT COUNT(*) AS n FROM videos"
    ).fetchone()["n"]

    pending_videos = db.execute(
        "SELECT COUNT(*) AS n FROM videos WHERE status='pending'"
    ).fetchone()["n"]

    approved_videos = db.execute(
        "SELECT COUNT(*) AS n FROM videos WHERE status='approved'"
    ).fetchone()["n"]

    rejected_videos = db.execute(
        "SELECT COUNT(*) AS n FROM videos WHERE status='rejected'"
    ).fetchone()["n"]

    withdrawals = db.execute(
        "SELECT COUNT(*) AS n FROM withdrawals"
    ).fetchone()["n"]

    pending_withdrawals = db.execute(
        "SELECT COUNT(*) AS n FROM withdrawals WHERE status='pending'"
    ).fetchone()["n"]

    paid = db.execute("""
        SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) AS n
        FROM withdrawals WHERE status='paid'
    """).fetchone()["n"]

    balance = db.execute("""
        SELECT COALESCE(SUM(CAST(balance AS REAL)), 0) AS n
        FROM users
    """).fetchone()["n"]

    referrals = db.execute("""
        SELECT COUNT(*) AS n FROM referrals WHERE active=1
    """).fetchone()["n"]

    text = (
        "📊 <b>СТАТИСТИКА БОТА</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"🟢 Активных рефералов: <b>{referrals}</b>\n"
        f"💰 Балансы пользователей: <b>{money_text(balance)}</b>\n\n"
        f"🎬 Всего заявок: <b>{videos}</b>\n"
        f"🕓 Ожидают проверки: <b>{pending_videos}</b>\n"
        f"✅ Принято: <b>{approved_videos}</b>\n"
        f"❌ Отклонено: <b>{rejected_videos}</b>\n\n"
        f"💸 Всего заявок на вывод: <b>{withdrawals}</b>\n"
        f"🕓 Ожидают вывода: <b>{pending_withdrawals}</b>\n"
        f"🏦 Выплачено: <b>{money_text(paid)}</b>"
    )

    await callback.message.answer(text)
    await callback.answer()


# =====================================================
# ADMIN USER LIST
# =====================================================

@dp.callback_query(F.data == "adm:users")
async def admin_users(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    users = db.execute("""
        SELECT * FROM users ORDER BY created_at DESC LIMIT 30
    """).fetchall()

    await callback.message.answer(
        f"👥 <b>ПОСЛЕДНИЕ ПОЛЬЗОВАТЕЛИ</b>\n"
        f"Всего: {db.execute('SELECT COUNT(*) FROM users').fetchone()[0]}\n"
    )

    for user in users:
        await callback.message.answer(
            f"{format_user(user['tg_id'])}\n"
            f"💰 Баланс: <b>{money_text(user['balance'])}</b>\n"
            f"💸 Выплачено: <b>{money_text(user['total_paid'])}</b>"
        )

    await callback.answer()


# =====================================================
# ADMIN BALANCE MANAGEMENT
# =====================================================

@dp.callback_query(F.data.in_({"adm:add", "adm:subtract"}))
async def admin_balance_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    await state.clear()

    operation = "credit" if callback.data == "adm:add" else "debit"

    await state.update_data(balance_operation=operation)
    await state.set_state(AdminForm.target_id)

    await callback.message.answer(
        "👤 <b>УПРАВЛЕНИЕ БАЛАНСОМ</b>\n\n"
        "Отправь Telegram ID пользователя."
    )

    await callback.answer()


@dp.message(AdminForm.target_id)
async def admin_balance_target(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        target_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("⚠️ Отправь числовой Telegram ID.")
        return

    user = get_user(target_id)

    if not user:
        await message.answer("❌ Пользователь не найден в базе бота.")
        return

    await state.update_data(target_id=target_id)
    await state.set_state(AdminForm.balance_amount)

    await message.answer(
        f"{format_user(target_id)}\n"
        f"💰 Текущий баланс: <b>{money_text(user['balance'])}</b>\n\n"
        "Введи сумму операции в долларах.\n"
        "Например: <code>10</code>"
    )


@dp.message(AdminForm.balance_amount)
async def admin_balance_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = money((message.text or "").replace(",", "."))
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Неправильная сумма.")
        return

    if amount <= 0 or amount > Decimal("1000000"):
        await message.answer("⚠️ Сумма должна быть больше нуля.")
        return

    data = await state.get_data()

    target_id = data["target_id"]
    operation = data["balance_operation"]

    if not change_balance(
        target_id,
        amount,
        "Ручная операция администратора",
        operation
    ):
        await message.answer("❌ Не удалось изменить баланс.")
        await state.clear()
        return

    new_user = get_user(target_id)

    if operation == "credit":
        action = "начислено"
        signed = "+"
    else:
        action = "списано"
        signed = "-"

    await message.answer(
        "✅ <b>БАЛАНС ИЗМЕНЁН</b>\n\n"
        f"👤 ID: <code>{target_id}</code>\n"
        f"💵 {action}: <b>{money_text(amount)}</b>\n"
        f"💰 Новый баланс: <b>{money_text(new_user['balance'])}</b>"
    )

    try:
        await bot.send_message(
            target_id,
            "💰 <b>ИЗМЕНЕНИЕ БАЛАНСА</b>\n\n"
            f"Операция: {signed}{money_text(amount)}\n"
            f"Текущий баланс: {money_text(new_user['balance'])}\n\n"
            "🐣 LollyPop VPN"
        )
    except Exception:
        pass

    await state.clear()


# =====================================================
# ADMIN PENDING VIDEO LIST
# =====================================================

@dp.callback_query(F.data == "adm:videos")
async def admin_video_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    rows = db.execute("""
        SELECT * FROM videos
        WHERE status='pending'
        ORDER BY id DESC LIMIT 20
    """).fetchall()

    if not rows:
        await callback.message.answer(
            "🎬 Сейчас нет заявок на проверку."
        )
        await callback.answer()
        return

    await callback.message.answer(
        f"🎬 <b>ОЖИДАЮТ ПРОВЕРКИ: {len(rows)}</b>"
    )

    for row in rows:
        text = (
            f"🎬 <b>Заявка #{row['id']}</b>\n\n"
            f"{format_user(row['user_id'])}\n"
            f"📂 {CATEGORY_NAMES.get(row['category'], 'Неизвестно')}\n"
            f"🔗 {escape(row['video_url'])}\n"
            f"👁️ Просмотры: {row['views']:,}\n"
            f"💰 Расчёт: {money_text(row['reward'])}"
        )

        await callback.message.answer(
            text,
            reply_markup=video_admin_keyboard(row["id"])
        )

    await callback.answer()


# =====================================================
# ADMIN ACCEPT VIDEO
# =====================================================

@dp.callback_query(F.data.startswith("video_accept:"))
async def admin_accept_video(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    video_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(AdminForm.video_amount)

    await callback.message.answer(
        f"✅ <b>ПРИНЯТИЕ ЗАЯВКИ #{video_id}</b>\n\n"
        f"👁️ Просмотры: {row['views']:,}\n"
        f"💰 Автоматический расчёт: {money_text(row['reward'])}\n\n"
        "Введи окончательную сумму выплаты.\n\n"
        "Отправь <code>0</code>, если оставить автоматический расчёт."
    )

    await callback.answer()


@dp.message(AdminForm.video_amount)
async def admin_video_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = money((message.text or "").replace(",", "."))
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Введи правильную сумму.")
        return

    data = await state.get_data()

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (data["video_id"],)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Эта заявка уже обработана.")
        return

    if amount == 0:
        amount = money(row["reward"])

    if amount < 0 or amount > Decimal("1000000"):
        await message.answer("⚠️ Неправильная сумма.")
        return

    await state.update_data(final_amount=str(amount))
    await state.set_state(AdminForm.video_comment)

    await message.answer(
        f"💰 Сумма выплаты: <b>{money_text(amount)}</b>\n\n"
        "💬 Теперь отправь комментарий пользователю.\n\n"
        "Если комментарий не нужен, отправь дефис: <code>-</code>"
    )


@dp.message(AdminForm.video_comment)
async def admin_video_comment(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    video_id = data["video_id"]
    amount = money(data["final_amount"])

    comment = (message.text or "").strip()

    if len(comment) > 1000:
        await message.answer("⚠️ Комментарий слишком длинный.")
        return

    if comment == "-":
        comment = ""

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Заявка уже обработана.")
        return

    db.execute("""
        UPDATE videos
        SET status='approved',
            reward=?,
            admin_comment=?,
            reviewed_at=?
        WHERE id=? AND status='pending'
    """, (str(amount), comment, now(), video_id))

    change_balance(
        row["user_id"],
        amount,
        f"Выплата за видео #{video_id}",
        "credit"
    )

    db.commit()

    user = get_user(row["user_id"])

    text = (
        "🎉 <b>ТВОЯ ЗАЯВКА ПРИНЯТА!</b>\n\n"
        f"🆔 Заявка: #{video_id}\n"
        f"💰 Начислено: <b>{money_text(amount)}</b>\n"
        f"💵 Новый баланс: <b>{money_text(user['balance'])}</b>\n\n"
    )

    if comment:
        text += f"💬 <b>Комментарий администратора:</b>\n{escape(comment)}\n\n"

    text += "🐣 Спасибо за работу с LollyPop VPN!"

    try:
        await bot.send_message(row["user_id"], text)
    except Exception:
        await message.answer(
            "⚠️ Деньги начислены, но не удалось отправить уведомление пользователю."
        )

    await message.answer(
        f"✅ Заявка #{video_id} принята.\n"
        f"Начислено: {money_text(amount)}"
    )

    await state.clear()


# =====================================================
# ADMIN REJECT VIDEO
# =====================================================

@dp.callback_query(F.data.startswith("video_reject:"))
async def admin_reject_video(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    video_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(AdminForm.video_reject_comment)

    await callback.message.answer(
        f"❌ <b>ОТКЛОНЕНИЕ ЗАЯВКИ #{video_id}</b>\n\n"
        "Напиши причину отказа или комментарий пользователю."
    )

    await callback.answer()


@dp.message(AdminForm.video_reject_comment)
async def admin_video_reject_comment(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    video_id = data["video_id"]

    comment = (message.text or "").strip()

    if not comment or len(comment) > 1000:
        await message.answer("⚠️ Напиши комментарий до 1000 символов.")
        return

    row = db.execute(
        "SELECT * FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Заявка уже обработана.")
        return

    db.execute("""
        UPDATE videos
        SET status='rejected',
            admin_comment=?,
            reviewed_at=?
        WHERE id=? AND status='pending'
    """, (comment, now(), video_id))

    db.commit()

    try:
        await bot.send_message(
            row["user_id"],
            "❌ <b>ТВОЯ ЗАЯВКА ОТКЛОНЕНА</b>\n\n"
            f"🆔 Заявка: #{video_id}\n\n"
            f"💬 <b>Комментарий администратора:</b>\n"
            f"{escape(comment)}\n\n"
            "Если считаешь, что произошла ошибка, "
            "обратись к администрации."
        )
    except Exception:
        pass

    await message.answer(
        f"❌ Заявка #{video_id} отклонена.\n"
        "Пользователю отправлено уведомление."
    )

    await state.clear()


# =====================================================
# ADMIN PENDING WITHDRAWALS
# =====================================================

@dp.callback_query(F.data == "adm:withdrawals")
async def admin_withdrawal_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    rows = db.execute("""
        SELECT * FROM withdrawals
        WHERE status='pending'
        ORDER BY id DESC LIMIT 20
    """).fetchall()

    if not rows:
        await callback.message.answer(
            "💸 Нет заявок на вывод."
        )
        await callback.answer()
        return

    await callback.message.answer(
        f"💸 <b>ЗАЯВКИ НА ВЫВОД: {len(rows)}</b>"
    )

    for row in rows:
        await callback.message.answer(
            f"💸 <b>Заявка #{row['id']}</b>\n\n"
            f"{format_user(row['user_id'])}\n"
            f"💰 Сумма: <b>{money_text(row['amount'])}</b>\n"
            f"💳 Реквизиты: <code>{escape(row['address'])}</code>\n"
            f"📅 {row['created_at']}",
            reply_markup=withdrawal_admin_keyboard(row["id"])
        )

    await callback.answer()


# =====================================================
# ADMIN ACCEPT WITHDRAWAL
# =====================================================

@dp.callback_query(F.data.startswith("wd_accept:"))
async def admin_accept_withdrawal(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
        (withdrawal_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(withdrawal_id=withdrawal_id)
    await state.set_state(AdminForm.wd_amount)

    await callback.message.answer(
        f"💸 <b>ОБРАБОТКА ВЫВОДА #{withdrawal_id}</b>\n\n"
        f"Запрошено: <b>{money_text(row['amount'])}</b>\n\n"
        "Введи окончательную сумму выплаты.\n"
        "Отправь <code>0</code>, чтобы оставить исходную сумму."
    )

    await callback.answer()


@dp.message(AdminForm.wd_amount)
async def admin_wd_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = money((message.text or "").replace(",", "."))
    except (InvalidOperation, ValueError):
        await message.answer("⚠️ Введи правильную сумму.")
        return

    data = await state.get_data()

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
        (data["withdrawal_id"],)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Заявка уже обработана.")
        return

    if amount == 0:
        amount = money(row["amount"])

    available_for_this_request = (
        get_available_balance(row["user_id"]) + money(row["amount"])
    )

    if amount <= 0 or amount > available_for_this_request:
        await message.answer(
            "⚠️ Сумма превышает доступный баланс пользователя.\n"
            f"Максимально доступно: {money_text(available_for_this_request)}"
        )
        return

    await state.update_data(final_wd_amount=str(amount))
    await state.set_state(AdminForm.wd_comment)

    await message.answer(
        f"💰 Итоговая выплата: <b>{money_text(amount)}</b>\n\n"
        "💬 Напиши комментарий пользователю.\n"
        "Если комментарий не нужен, отправь <code>-</code>.\n\n"
        "⚠️ Перед подтверждением самостоятельно выполни перевод."
    )


@dp.message(AdminForm.wd_comment)
async def admin_wd_comment(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()

    withdrawal_id = data["withdrawal_id"]
    amount = money(data["final_wd_amount"])

    comment = (message.text or "").strip()

    if len(comment) > 1000:
        await message.answer("⚠️ Комментарий слишком длинный.")
        return

    if comment == "-":
        comment = ""

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
        (withdrawal_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Заявка уже обработана.")
        return

    available_for_this_request = (
        get_available_balance(row["user_id"]) + money(row["amount"])
    )

    if amount > available_for_this_request:
        await state.clear()
        await message.answer(
            "⚠️ Баланс изменился. Начни обработку заявки заново."
        )
        return

    db.execute("""
        UPDATE withdrawals
        SET status='paid',
            amount=?,
            admin_comment=?,
            reviewed_at=?
        WHERE id=? AND status='pending'
    """, (str(amount), comment, now(), withdrawal_id))

    change_balance(
        row["user_id"],
        amount,
        f"Вывод средств #{withdrawal_id}",
        "debit"
    )

    db.execute("""
        UPDATE users
        SET total_paid=CAST(total_paid AS REAL)+?
        WHERE tg_id=?
    """, (float(amount), row["user_id"]))

    db.commit()

    user = get_user(row["user_id"])

    text = (
        "🎉 <b>ВЫПЛАТА ОДОБРЕНА!</b>\n\n"
        f"🆔 Заявка: #{withdrawal_id}\n"
        f"💰 Выплачено: <b>{money_text(amount)}</b>\n"
        f"💵 Остаток баланса: <b>{money_text(user['balance'])}</b>\n\n"
    )

    if comment:
        text += f"💬 <b>Комментарий:</b>\n{escape(comment)}\n\n"

    text += "🐣 Спасибо, что работаешь с LollyPop VPN!"

    try:
        await bot.send_message(row["user_id"], text)
    except Exception:
        await message.answer(
            "⚠️ Выплата обработана, но уведомление не отправлено."
        )

    await message.answer(
        f"✅ Вывод #{withdrawal_id} одобрен.\n"
    f"Сумма: {money_text(amount)}"
    )

    await state.clear()


# =====================================================
# ADMIN REJECT WITHDRAWAL
# =====================================================

@dp.callback_query(F.data.startswith("wd_reject:"))
async def admin_reject_withdrawal(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
        (withdrawal_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return
        await state.clear()
    await state.update_data(withdrawal_id=withdrawal_id)
    await state.set_state(AdminForm.wd_reject_comment)

    await callback.message.answer(
        f"❌ <b>ОТКЛОНЕНИЕ ВЫВОДА #{withdrawal_id}</b>\n\n"
        "Напиши причину отказа."
    )

    await callback.answer()


@dp.message(AdminForm.wd_reject_comment)
async def admin_wd_reject_comment(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        return

    comment = (message.text or "").strip()

    if not comment or len(comment) > 1000:
        await message.answer("⚠️ Напиши комментарий до 1000 символов.")
        return

    data = await state.get_data()
    withdrawal_id = data["withdrawal_id"]

    row = db.execute(
        "SELECT * FROM withdrawals WHERE id=?",
     (withdrawal_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        await message.answer("⚠️ Заявка уже обработана.")
        return

    db.execute("""
        UPDATE withdrawals
        SET status='rejected',
            admin_comment=?,
            reviewed_at=?
        WHERE id=? AND status='pending'
    """, (comment, now(), withdrawal_id))

    db.commit()

    try:
        await bot.send_message(
            row["user_id"],
            "❌ <b>ЗАЯВКА НА ВЫВОД ОТКЛОНЕНА</b>\n\n"
            f"🆔 Заявка: #{withdrawal_id}\n"
            f"💰 Сумма: {money_text(row['amount'])}\n\n"
            f"💬 <b>Комментарий администратора:</b>\n"
            f"{escape(comment)}\n\n"
            "Деньги остались на твоём балансе."
            )
    except Exception:
        pass

    await message.answer(
        f"❌ Вывод #{withdrawal_id} отклонён."
    )

    await state.clear()


# =====================================================
# ADMIN UNKNOWN COMMANDS
# =====================================================

@dp.message(Command("addbalance"))
async def add_balance_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = (message.text or "").split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/addbalance TELEGRAM_ID SUM</code>"
        )
        return

try:
        user_id = int(parts[1])
        amount = money(parts[2])
    except (ValueError, InvalidOperation):
        await message.answer("⚠️ Неправильные данные.")
        return

    if amount <= 0 or amount > Decimal("1000000"):
        await message.answer("⚠️ Неправильная сумма.")
        return

    if not change_balance(
        user_id, amount,
        "Ручное начисление администратора",
        "credit"
    ):
        await message.answer("❌ Пользователь не найден.")
        return

    user = get_user(user_id)

    await message.answer(
        f"✅ Начислено {money_text(amount)}.\n"
        f"Новый баланс: {money_text(user['balance'])}"
    )

    try:
        await bot.send_message(
            user_id,
            f"💰 Тебе начислено {money_text(amount)}!\n"
            f"Текущий баланс: {money_text(user['balance'])}"
        )
    except Exception:
        pass


@dp.message(Command("subbalance"))
async def subtract_balance_command(message: Message):
    if not is_admin(message.from_user.id):
        return
        parts = (message.text or "").split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/subbalance TELEGRAM_ID SUM</code>"
        )
        return

    try:
        user_id = int(parts[1])
        amount = money(parts[2])
    except (ValueError, InvalidOperation):
        await message.answer("⚠️ Неправильные данные.")
        return

    if amount <= 0 or amount > Decimal("1000000"):
        await message.answer("⚠️ Неправильная сумма.")
        return

    if not change_balance(
        user_id, amount,
        "Ручное списание администратора",
        "debit"
    ):
        await message.answer("❌ Пользователь не найден.")
        return

    user = get_user(user_id)

    await message.answer(
        f"✅ Списано {money_text(amount)}.\n"
        f"Новый баланс: {money_text(user['balance'])}"
    )

    try:
        await bot.send_message(
            user_id,
            f"💸 С баланса списано {money_text(amount)}.\n"
            f"Текущий баланс: {money_text(user['balance'])}"
        )
    except Exception:
        pass


# =====================================================
# UNKNOWN MESSAGE FALLBACK
# =====================================================

@dp.message()
async def unknown_message(message: Message):
    if message.text:
        await message.answer(
            "🐣 Не совсем понял тебя.\n\n"
            "Используй кнопки главного меню.",
            reply_markup=main_menu()
        )


# =====================================================
# STARTUP
# =====================================================


async def main():
    init_db()

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="menu", description="Открыть меню"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Мои рефералы"),
        BotCommand(command="submit", description="Подать видео"),
        BotCommand(command="withdraw", description="Вывести деньги"),
        BotCommand(command="history", description="История операций"),
        BotCommand(command="admin", description="Админ-панель"),
        BotCommand(command="cancel", description="Отменить действие")
    ])

    me = await bot.get_me()

    print(f"Bot started: @{me.username}")
    print(f"Admins: {len(ADMIN_IDS)}")
    print(f"Channel: {CHANNEL_ID}")

    try:
        member = await bot.get_chat_member(
            CHANNEL_ID,
            me.id
        )

        if member.status not in ("administrator", "creator"):
            print("WARNING: Bot is not an administrator of the channel!")
        else:
            print("Channel administrator status: OK")
            except Exception as error:
        print(f"Channel check error: {error}")

    await dp.start_polling(
        bot,
        allowed_updates=[
            "message",
            "callback_query",
            "chat_member"
        ]
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        db.close()
