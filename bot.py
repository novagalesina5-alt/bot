# ================= ЧАСТЬ 1 ИЗ 3 =================

import asyncio
import os
import sqlite3
import html
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardRemove
)

# ================= НАСТРОЙКИ =================

BOT_TOKEN = os.getenv("BOT_TOKEN", "ВСТАВЬ_ТОКЕН_БОТА")

ADMIN_ID = 9191856085
BOT_USERNAME = "lollypopvpn"

MIN_VIEWS = 10000
MIN_WITHDRAW = Decimal("30.00")

RATES = {
    "vpn": Decimal("5.00"),
    "ai": Decimal("3.00"),
    "clips": Decimal("2.00")
}

CATEGORIES = {
    "vpn": "📱 VPN",
    "ai": "🤖 ИИ-контент",
    "clips": "🎬 Нарезки"
}

DB_NAME = "bot.db"

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())

# ================= СОСТОЯНИЯ =================

class ApplicationState(StatesGroup):
    link = State()
    views = State()


class AdminState(StatesGroup):
    edit_amount = State()
    comment = State()


class WithdrawState(StatesGroup):
    details = State()


# ================= БАЗА ДАННЫХ =================

db = sqlite3.connect(DB_NAME)
db.row_factory = sqlite3.Row

db.execute("PRAGMA foreign_keys = ON")

def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        balance TEXT DEFAULT '0.00',
        paid TEXT DEFAULT '0.00',
        invited_by INTEGER DEFAULT 0,
        joined TEXT
    );

    CREATE TABLE IF NOT EXISTS applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        category TEXT,
        link TEXT,
        views INTEGER,
        amount TEXT,
        comment TEXT DEFAULT '',
        status TEXT DEFAULT 'pending',
        created TEXT
    );

    CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount TEXT,
        details TEXT,
        status TEXT DEFAULT 'pending',
        created TEXT
    );

    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount TEXT,
        description TEXT,
        created TEXT
    );
    """)
    db.commit()


def now():
    return datetime.now().strftime("%d.%m.%Y %H:%M")


def money(value):
    return f"${Decimal(str(value)).quantize(Decimal('0.01')):.2f}"


def get_user(user_id):
    user = db.execute(
        "SELECT * FROM users WHERE user_id = ?",
        (user_id,)
    ).fetchone()

    if not user:
        db.execute("""
            INSERT INTO users
            (user_id, username, balance, paid, joined)
            VALUES (?, '', '0.00', '0.00', ?)
        """, (user_id, now()))
        db.commit()

        user = db.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (user_id,)
        ).fetchone()

    return user


def update_username(user):
    db.execute(
        "UPDATE users SET username = ? WHERE user_id = ?",
        (user.username or "", user.id)
    )
    db.commit()


def balance(user_id):
    user = get_user(user_id)
    return Decimal(user["balance"])


def add_balance(user_id, amount, description):
    amount = Decimal(str(amount)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )

    user = get_user(user_id)
    new_balance = Decimal(user["balance"]) + amount

    db.execute(
        "UPDATE users SET balance = ? WHERE user_id = ?",
        (str(new_balance), user_id)
    )

    db.execute("""
        INSERT INTO transactions
        (user_id, amount, description, created)
        VALUES (?, ?, ?, ?)
    """, (user_id, str(amount), description, now()))

    db.commit()


def take_balance(user_id, amount, description):
    amount = Decimal(str(amount)).quantize(Decimal("0.01"))

    current = balance(user_id)

    if current < amount:
        return False

    db.execute(
        "UPDATE users SET balance = ? WHERE user_id = ?",
        (str(current - amount), user_id)
    )

    db.execute("""
        INSERT INTO transactions
        (user_id, amount, description, created)
        VALUES (?, ?, ?, ?)
    """, (user_id, str(-amount), description, now()))

    db.commit()
    return True


def is_admin(user_id):
    return user_id == ADMIN_ID


def remove_keyboard():
    return ReplyKeyboardRemove()


# ================= КНОПКИ =================

def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📤 Подать заявку",
                callback_data="apply"
            )
        ],
        [
            InlineKeyboardButton(
                text="👤 Профиль",
                callback_data="profile"
            ),
            InlineKeyboardButton(
                text="💰 Баланс",
                callback_data="balance"
            )
        ],
        [
            InlineKeyboardButton(
                text="🔗 Реферальная ссылка",
                callback_data="referral"
            )
        ],
        [
            InlineKeyboardButton(
                text="📊 Статистика",
                callback_data="statistics"
            ),
            InlineKeyboardButton(
                text="💸 Вывод",
                callback_data="withdraw"
            )
        ],
        [
            InlineKeyboardButton(
                text="📜 История",
                callback_data="history"
            )
        ]
    ])


def admin_application_keyboard(app_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="💵 Изменить выплату",
                callback_data=f"edit_amount:{app_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="📝 Комментарий",
                callback_data=f"comment:{app_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="✅ Одобрить",
                callback_data=f"approve:{app_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"reject:{app_id}"
            )
        ]
    ])


def admin_withdraw_keyboard(withdraw_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Выплачено",
                callback_data=f"withdraw_paid:{withdraw_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"withdraw_reject:{withdraw_id}"
            )
        ]
    ])


# ================= СТАТИСТИКА =================

def application_counts(user_id):
    rows = db.execute("""
        SELECT status, COUNT(*) AS total
        FROM applications
        WHERE user_id = ?
        GROUP BY status
    """, (user_id,)).fetchall()

    result = {
        "pending": 0,
        "approved": 0,
        "rejected": 0
    }

    for row in rows:
        result[row["status"]] = row["total"]

    return result


def global_counts():
    total = db.execute(
        "SELECT COUNT(*) FROM applications"
    ).fetchone()[0]

    pending = db.execute(
        "SELECT COUNT(*) FROM applications WHERE status='pending'"
    ).fetchone()[0]

    approved = db.execute(
        "SELECT COUNT(*) FROM applications WHERE status='approved'"
    ).fetchone()[0]

    rejected = db.execute(
        "SELECT COUNT(*) FROM applications WHERE status='rejected'"
    ).fetchone()[0]

    users = db.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    return total, pending, approved, rejected, users


# ================= /START =================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    user = get_user(message.from_user.id)
    update_username(message.from_user)

    args = message.text.split(maxsplit=1)

    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].replace("ref_", ""))

            if ref_id != message.from_user.id:
                if not user["invited_by"]:
                    inviter = db.execute(
                        "SELECT user_id FROM users WHERE user_id=?",
                        (ref_id,)
                    ).fetchone()

                    if inviter:
                        db.execute(
                            "UPDATE users SET invited_by=? WHERE user_id=?",
                            (ref_id, message.from_user.id)
                        )
                        db.commit()
        except ValueError:
            pass

    user = get_user(message.from_user.id)
    counts = application_counts(message.from_user.id)

    total, pending, approved, rejected, users = global_counts()

    text = (
        "👋 <b>Добро пожаловать в Lollypop VPN!</b>\n\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n\n"
        f"📊 Всего заявок: <b>{counts['pending'] + counts['approved'] + counts['rejected']}</b>\n"
        f"🕓 На рассмотрении: <b>{counts['pending']}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected']}</b>\n"
        f"✅ Одобрено: <b>{counts['approved']}</b>\n\n"
        "Выбери нужный раздел:"
    )

    await message.answer(
        text,
        reply_markup=main_keyboard()
    )


# ================= ГЛАВНОЕ МЕНЮ =================

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):
    await state.clear()

    user = get_user(call.from_user.id)
    counts = application_counts(call.from_user.id)

    text = (
        "👋 <b>Lollypop VPN</b>\n\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n\n"
        f"📊 Всего заявок: <b>{sum(counts.values())}</b>\n"
        f"🕓 На рассмотрении: <b>{counts['pending']}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected']}</b>\n"
        f"✅ Одобрено: <b>{counts['approved']}</b>\n\n"
        "Выбери нужный раздел:"
    )

    await call.message.edit_text(
        text,
        reply_markup=main_keyboard()
    )
    await call.answer()


# ================= ПРОФИЛЬ =================

@dp.callback_query(F.data == "profile")
async def profile(call: CallbackQuery):
    user = get_user(call.from_user.id)
    counts = application_counts(call.from_user.id)

    invited = db.execute(
        "SELECT COUNT(*) FROM users WHERE invited_by=?",
        (call.from_user.id,)
    ).fetchone()[0]

    text = (
        "👤 <b>ТВОЙ ПРОФИЛЬ</b>\n\n"
        f"🆔 ID: <code>{call.from_user.id}</code>\n"
        f"👤 Имя: {html.escape(call.from_user.full_name)}\n"
        f"📅 Регистрация: {user['joined']}\n\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n\n"
        f"📊 Всего заявок: <b>{sum(counts.values())}</b>\n"
        f"🕓 На рассмотрении: <b>{counts['pending']}</b>\n"
        f"✅ Одобрено: <b>{counts['approved']}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected']}</b>\n\n"
        f"👥 Приглашено: <b>{invited}</b>"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


# ================= БАЛАНС =================

@dp.callback_query(F.data == "balance")
async def balance_page(call: CallbackQuery):
    user = get_user(call.from_user.id)

    text = (
        "💰 <b>ТВОЙ БАЛАНС</b>\n\n"
        f"Доступно: <b>{money(user['balance'])}</b>\n"
        f"Всего выплачено: <b>{money(user['paid'])}</b>\n\n"
        f"Минимальная сумма вывода: <b>{money(MIN_WITHDRAW)}</b>"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💸 Вывести деньги", callback_data="withdraw")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


# ================= РЕФЕРАЛЬНАЯ ССЫЛКА =================

@dp.callback_query(F.data == "referral")
async def referral(call: CallbackQuery):
    user_id = call.from_user.id
    user = get_user(user_id)

    link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"

    invited = db.execute(
        "SELECT COUNT(*) FROM users WHERE invited_by=?",
        (user_id,)
    ).fetchone()[0]

    text = (
        "🔗 <b>ТВОЯ РЕФЕРАЛЬНАЯ ССЫЛКА</b>\n\n"
        f"<code>{link}</code>\n\n"
        f"👥 Приглашено: <b>{invited}</b>\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n\n"
        "Отправляй ссылку друзьям!"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


# ================= ОБЩАЯ СТАТИСТИКА =================

@dp.callback_query(F.data == "statistics")
async def statistics(call: CallbackQuery):
    total, pending, approved, rejected, users = global_counts()

    text = (
        "📊 <b>СТАТИСТИКА БОТА</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📨 Всего заявок: <b>{total}</b>\n"
        f"🕓 На рассмотрении: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>"
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


# ================= ИСТОРИЯ ОПЕРАЦИЙ =================

@dp.callback_query(F.data == "history")
async def history(call: CallbackQuery):
    rows = db.execute("""
        SELECT amount, description, created
        FROM transactions
        WHERE user_id=?
        ORDER BY id DESC
        LIMIT 10
    """, (call.from_user.id,)).fetchall()

    text = "📜 <b>ИСТОРИЯ ОПЕРАЦИЙ</b>\n\n"

    if not rows:
        text += "Пока операций нет."
    else:
        for row in rows:
            text += (
                f"💰 {money(row['amount'])}\n"
                f"📝 {html.escape(row['description'])}\n"
                f"🕓 {row['created']}\n\n"
            )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


# ================= ПОДАЧА ЗАЯВКИ =================

@dp.callback_query(F.data == "apply")
async def apply_start(call: CallbackQuery, state: FSMContext):
    await state.clear()

    user = get_user(call.from_user.id)

    text = (
        "📤 <b>ПОДАТЬ ЗАЯВКУ</b>\n\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n\n"
        "Выбери категорию контента:\n\n"
        f"📱 VPN : <b>{money(RATES['vpn'])}</b>\n"
        f"🤖 ИИ-контент : <b>{money(RATES['ai'])}</b>\n"
        f"🎬 Нарезки : <b>{money(RATES['clips'])}</b>\n\n"
        f"Минимум для заявки — <b>{MIN_VIEWS:,}</b> просмотров."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📱 VPN — $5", callback_data="category:vpn")],
        [InlineKeyboardButton(text="🤖 ИИ-контент — $3", callback_data="category:ai")],
        [InlineKeyboardButton(text="🎬 Нарезки — $2", callback_data="category:clips")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


@dp.callback_query(F.data.startswith("category:"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.split(":")[1]

    if category not in CATEGORIES:
        await call.answer("Неизвестная категория.", show_alert=True)
        return

    await state.update_data(category=category)
    await state.set_state(ApplicationState.link)

    await call.message.edit_text(
        f"📤 <b>ЗАЯВКА — {CATEGORIES[category]}</b>\n\n"
        "🔗 Отправь ссылку на видео или публикацию, "
        "за которую хочешь получить выплату.\n\n"
        "Отправь ссылку одним сообщением.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
        ])
    )

    await call.answer()


@dp.message(ApplicationState.link)
async def application_link(message: Message, state: FSMContext):
    link = message.text.strip() if message.text else ""

    if not link.startswith(("https://", "http://")):
        await message.answer(
            "❌ Отправь корректную ссылку, начинающуюся с http:// или https://."
        )
        return

    await state.update_data(link=link)
    await state.set_state(ApplicationState.views)

    await message.answer(
        "👁 <b>УКАЖИ КОЛИЧЕСТВО ПРОСМОТРОВ</b>\n\n"
        f"Минимум: <b>{MIN_VIEWS:,}</b>\n\n"
        "Отправь количество просмотров числом."
    )

# ================= КОНЕЦ ЧАСТИ 1 =================
# ================= ЧАСТЬ 2 ИЗ 3 =================

# ================= ПОЛУЧЕНИЕ КОЛИЧЕСТВА ПРОСМОТРОВ =================

@dp.message(ApplicationState.views)
async def application_views(message: Message, state: FSMContext):
    try:
        views = int(message.text.replace(" ", "").replace(",", ""))
    except (ValueError, AttributeError):
        await message.answer("❌ Отправь количество просмотров целым числом.")
        return

    if views < MIN_VIEWS:
        await message.answer(
            f"❌ Минимум для заявки — {MIN_VIEWS:,} просмотров."
        )
        return

    if views > 10_000_000_000:
        await message.answer("❌ Слишком большое количество просмотров.")
        return

    data = await state.get_data()

    category = data["category"]
    link = data["link"]

    amount = (
        RATES[category] * Decimal(views) / Decimal(10000)
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    cursor = db.execute("""
        INSERT INTO applications
        (user_id, category, link, views, amount, status, created)
        VALUES (?, ?, ?, ?, ?, 'pending', ?)
    """, (
        message.from_user.id,
        category,
        link,
        views,
        str(amount),
        now()
    ))

    app_id = cursor.lastrowid
    db.commit()

    await state.clear()

    await message.answer(
        "✅ <b>ЗАЯВКА УСПЕШНО ОТПРАВЛЕНА!</b>\n\n"
        f"📋 Номер заявки: <b>#{app_id}</b>\n"
        f"📱 Категория: <b>{CATEGORIES[category]}</b>\n"
        f"👁 Просмотры: <b>{views:,}</b>\n"
        f"💰 Предварительная выплата: <b>{money(amount)}</b>\n\n"
        "🕓 В течение 7 дней администратор проверит твою заявку.\n\n"
        "После проверки ты получишь уведомление."
    )

    user = get_user(message.from_user.id)
    username = (
        f"@{html.escape(message.from_user.username)}"
        if message.from_user.username
        else html.escape(message.from_user.full_name)
    )

    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА #{app_id}</b>\n\n"
        f"👤 Пользователь: {username}\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n\n"
        f"📱 Категория: <b>{CATEGORIES[category]}</b>\n"
        f"👁 Просмотры: <b>{views:,}</b>\n"
        f"🔗 Ссылка: {html.escape(link)}\n\n"
        f"💰 Расчётная выплата: <b>{money(amount)}</b>\n"
        f"💳 Баланс пользователя: <b>{money(user['balance'])}</b>\n\n"
        f"🕓 Дата: {now()}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            admin_text,
            reply_markup=admin_application_keyboard(app_id)
        )
    except Exception:
        await message.answer(
            "⚠️ Заявка сохранена, но уведомление администратору "
            "не удалось отправить. Администратор сможет найти её через /pending."
        )


# ================= ОТМЕНА =================

@dp.callback_query(F.data == "cancel")
async def cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.edit_text(
        "❌ Действие отменено.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="home")]
        ])
    )
    await call.answer()


# ================= ПРОВЕРКА АДМИНИСТРАТОРА =================

async def admin_only(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return False
    return True


def get_application(app_id):
    return db.execute(
        "SELECT * FROM applications WHERE id=?",
        (app_id,)
    ).fetchone()


def admin_application_text(app):
    user = get_user(app["user_id"])

    username = user["username"]
    user_name = f"@{html.escape(username)}" if username else "Без username"

    return (
        f"📥 <b>ЗАЯВКА #{app['id']}</b>\n\n"
        f"👤 Пользователь: {user_name}\n"
        f"🆔 ID: <code>{app['user_id']}</code>\n\n"
        f"📱 Категория: <b>{CATEGORIES.get(app['category'], app['category'])}</b>\n"
        f"👁 Просмотры: <b>{app['views']:,}</b>\n"
        f"🔗 Ссылка: {html.escape(app['link'])}\n\n"
        f"💰 Выплата: <b>{money(app['amount'])}</b>\n"
        f"📝 Комментарий: {html.escape(app['comment'] or 'Нет')}\n"
        f"📌 Статус: <b>{app['status']}</b>\n"
        f"🕓 Дата: {app['created']}"
    )


async def show_admin_application(call, app_id):
    app = get_application(app_id)

    if not app:
        await call.answer("Заявка не найдена.", show_alert=True)
        return

    if app["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await call.message.answer(
        admin_application_text(app),
        reply_markup=admin_application_keyboard(app_id)
    )


# ================= ИЗМЕНИТЬ ВЫПЛАТУ =================

@dp.callback_query(F.data.startswith("edit_amount:"))
async def edit_amount_start(call: CallbackQuery, state: FSMContext):
    if not await admin_only(call):
        return

    app_id = int(call.data.split(":")[1])
    app = get_application(app_id)

    if not app or app["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.update_data(app_id=app_id)
    await state.set_state(AdminState.edit_amount)

    await call.message.answer(
        f"💵 <b>ИЗМЕНЕНИЕ ВЫПЛАТЫ #{app_id}</b>\n\n"
        f"Текущая сумма: <b>{money(app['amount'])}</b>\n\n"
        "Отправь новую сумму числом.\n"
        "Например: <code>40</code> или <code>40.50</code>"
    )

    await call.answer()


@dp.message(AdminState.edit_amount)
async def edit_amount_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        amount = Decimal(message.text.replace(",", ".").strip())
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000"):
            raise ValueError

    except Exception:
        await message.answer("❌ Введи корректную сумму больше нуля.")
        return

    data = await state.get_data()
    app_id = data["app_id"]

    app = get_application(app_id)

    if not app or app["status"] != "pending":
        await state.clear()
        await message.answer("❌ Заявка уже обработана или не найдена.")
        return

    db.execute(
        "UPDATE applications SET amount=? WHERE id=? AND status='pending'",
        (str(amount), app_id)
    )
    db.commit()

    await state.clear()

    app = get_application(app_id)

    await message.answer(
        f"✅ Выплата заявки #{app_id} изменена на <b>{money(amount)}</b>."
    )

    await message.answer(
        admin_application_text(app),
        reply_markup=admin_application_keyboard(app_id)
    )


# ================= КОММЕНТАРИЙ АДМИНИСТРАТОРА =================

@dp.callback_query(F.data.startswith("comment:"))
async def comment_start(call: CallbackQuery, state: FSMContext):
    if not await admin_only(call):
        return

    app_id = int(call.data.split(":")[1])
    app = get_application(app_id)

    if not app or app["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.update_data(app_id=app_id)
    await state.set_state(AdminState.comment)

    await call.message.answer(
        f"📝 <b>КОММЕНТАРИЙ К ЗАЯВКЕ #{app_id}</b>\n\n"
        "Напиши комментарий, который будет сохранён "
        "и отправлен пользователю после решения.\n\n"
        "Можно написать причину отказа, уточнение или сообщение."
    )

    await call.answer()


@dp.message(AdminState.comment)
async def comment_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    comment = message.text.strip() if message.text else ""

    if not comment or len(comment) > 1000:
        await message.answer("❌ Комментарий должен содержать от 1 до 1000 символов.")
        return

    data = await state.get_data()
    app_id = data["app_id"]

    app = get_application(app_id)

    if not app or app["status"] != "pending":
        await state.clear()
        await message.answer("❌ Заявка уже обработана.")
        return

    db.execute(
        "UPDATE applications SET comment=? WHERE id=?",
        (comment, app_id)
    )
    db.commit()

    await state.clear()

    app = get_application(app_id)

    await message.answer(
        f"✅ Комментарий к заявке #{app_id} сохранён."
    )

    await message.answer(
        admin_application_text(app),
        reply_markup=admin_application_keyboard(app_id)
    )


# ================= ОДОБРЕНИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("approve:"))
async def approve_application(call: CallbackQuery):
    if not await admin_only(call):
        return

    app_id = int(call.data.split(":")[1])

    try:
        db.execute("BEGIN IMMEDIATE")

        app = get_application(app_id)

        if not app or app["status"] != "pending":
            db.rollback()
            await call.answer("Заявка уже обработана.", show_alert=True)
            return

        amount = Decimal(app["amount"])
        user_id = app["user_id"]

        user = get_user(user_id)
        new_balance = Decimal(user["balance"]) + amount

        db.execute("""
            UPDATE users
            SET balance=?
            WHERE user_id=?
        """, (str(new_balance), user_id))

        db.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            str(amount),
            f"Выплата за заявку #{app_id}",
            now()
        ))

        db.execute("""
            UPDATE applications
            SET status='approved'
            WHERE id=? AND status='pending'
        """, (app_id,))

        db.commit()

    except Exception:
        db.rollback()
        await call.answer("Ошибка обработки заявки.", show_alert=True)
        return

    app = get_application(app_id)

    await call.message.edit_reply_markup(reply_markup=None)

    await call.message.answer(
        f"✅ Заявка #{app_id} одобрена.\n"
        f"Начислено: <b>{money(amount)}</b>"
    )

    user_text = (
        "🎉 <b>ТВОЯ ЗАЯВКА ОДОБРЕНА!</b>\n\n"
        f"📋 Заявка: <b>#{app_id}</b>\n"
        f"📱 Категория: <b>{CATEGORIES[app['category']]}</b>\n"
        f"💰 Начислено на баланс: <b>{money(amount)}</b>\n"
        f"💳 Текущий баланс: <b>{money(new_balance)}</b>\n\n"
    )

    if app["comment"]:
        user_text += (
            "📝 <b>Комментарий администратора:</b>\n"
            f"{html.escape(app['comment'])}\n\n"
        )

    user_text += "Спасибо за участие в Lollypop VPN! ❤️"

    try:
        await bot.send_message(
            user_id,
            user_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💰 Мой баланс", callback_data="balance")],
                [InlineKeyboardButton(text="🏠 Главное меню", callback_data="home")]
            ])
        )
    except Exception:
        await call.message.answer(
            "⚠️ Не удалось отправить пользователю уведомление. "
            "Начисление сохранено."
        )

    await call.answer("Заявка одобрена!")


# ================= ОТКЛОНЕНИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("reject:"))
async def reject_application(call: CallbackQuery):
    if not await admin_only(call):
        return

    app_id = int(call.data.split(":")[1])

    app = get_application(app_id)

    if not app or app["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    db.execute("""
        UPDATE applications
        SET status='rejected'
        WHERE id=? AND status='pending'
    """, (app_id,))
    db.commit()

    app = get_application(app_id)

    await call.message.edit_reply_markup(reply_markup=None)

    await call.message.answer(
        f"❌ Заявка #{app_id} отклонена."
    )

    user_text = (
        "❌ <b>ТВОЯ ЗАЯВКА ОТКЛОНЕНА</b>\n\n"
        f"📋 Номер заявки: <b>#{app_id}</b>\n"
        f"📱 Категория: <b>{CATEGORIES[app['category']]}</b>\n\n"
    )

    if app["comment"]:
        user_text += (
            "📝 <b>Комментарий администратора:</b>\n"
            f"{html.escape(app['comment'])}\n\n"
        )
    else:
        user_text += "Администратор не оставил комментарий.\n\n"

    user_text += "Если возникли вопросы, обратись к администратору."

    try:
        await bot.send_message(
            app["user_id"],
            user_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏠 Главное меню", callback_data="home")]
            ])
        )
    except Exception:
        await call.message.answer(
            "⚠️ Не удалось отправить уведомление пользователю."
        )

    await call.answer("Заявка отклонена!")


# ================= КОНЕЦ ЧАСТИ 2 =================
# ================= ЧАСТЬ 3 ИЗ 3 =================

# ================= ВЫВОД ДЕНЕГ =================

@dp.callback_query(F.data == "withdraw")
async def withdraw_start(call: CallbackQuery, state: FSMContext):
    await state.clear()

    current = balance(call.from_user.id)

    if current < MIN_WITHDRAW:
        await call.answer(
            f"Минимальная сумма вывода {money(MIN_WITHDRAW)}",
            show_alert=True
        )
        return

    text = (
        "💸 <b>ВЫВОД СРЕДСТВ</b>\n\n"
        f"💰 Доступно: <b>{money(current)}</b>\n"
        f"📌 Минимум: <b>{money(MIN_WITHDRAW)}</b>\n\n"
        "Отправь реквизиты для получения выплаты.\n\n"
        "Например:\n"
        "<code>PayPal: example@email.com</code>\n\n"
        "Или укажи другой удобный способ получения."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
    ])

    await state.set_state(WithdrawState.details)

    await call.message.edit_text(text, reply_markup=keyboard)
    await call.answer()


@dp.message(WithdrawState.details)
async def withdraw_details(message: Message, state: FSMContext):
    details = message.text.strip() if message.text else ""

    if len(details) < 3 or len(details) > 500:
        await message.answer("❌ Проверь реквизиты и отправь их ещё раз.")
        return

    user_id = message.from_user.id
    current = balance(user_id)

    if current < MIN_WITHDRAW:
        await state.clear()
        await message.answer("❌ Недостаточно средств для вывода.")
        return

    amount = current

    # Сразу резервируем всю сумму вывода.
    if not take_balance(user_id, amount, "Резервирование выплаты"):
        await state.clear()
        await message.answer("❌ Не удалось зарезервировать средства.")
        return

    cursor = db.execute("""
        INSERT INTO withdrawals
        (user_id, amount, details, status, created)
        VALUES (?, ?, ?, 'pending', ?)
    """, (user_id, str(amount), details, now()))

    withdraw_id = cursor.lastrowid
    db.commit()

    await state.clear()

    await message.answer(
        "✅ <b>ЗАЯВКА НА ВЫВОД ОТПРАВЛЕНА!</b>\n\n"
        f"📋 Номер: <b>#{withdraw_id}</b>\n"
        f"💰 Сумма: <b>{money(amount)}</b>\n\n"
        "Администратор проверит заявку и обработает выплату."
    )

    username = (
        f"@{html.escape(message.from_user.username)}"
        if message.from_user.username
        else html.escape(message.from_user.full_name)
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            (
                f"💸 <b>НОВАЯ ЗАЯВКА НА ВЫВОД #{withdraw_id}</b>\n\n"
                f"👤 Пользователь: {username}\n"
                f"🆔 ID: <code>{user_id}</code>\n"
                f"💰 Сумма: <b>{money(amount)}</b>\n"
                f"💳 Реквизиты: <code>{html.escape(details)}</code>\n"
                f"🕓 Дата: {now()}"
            ),
            reply_markup=admin_withdraw_keyboard(withdraw_id)
        )
    except Exception:
        await message.answer(
            "⚠️ Не удалось отправить уведомление администратору. "
            "Заявка сохранена."
        )


# ================= ПОДТВЕРЖДЕНИЕ ВЫПЛАТЫ =================

@dp.callback_query(F.data.startswith("withdraw_paid:"))
async def withdraw_paid(call: CallbackQuery):
    if not await admin_only(call):
        return

    withdraw_id = int(call.data.split(":")[1])

    try:
        db.execute("BEGIN IMMEDIATE")

        request = db.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdraw_id,)
        ).fetchone()

        if not request or request["status"] != "pending":
            db.rollback()
            await call.answer("Заявка уже обработана.", show_alert=True)
            return

        user = get_user(request["user_id"])
        amount = Decimal(request["amount"])

        db.execute("""
            UPDATE withdrawals
            SET status='paid'
            WHERE id=? AND status='pending'
        """, (withdraw_id,))

        db.execute("""
            UPDATE users
            SET paid=?
            WHERE user_id=?
        """, (str(Decimal(user["paid"]) + amount), request["user_id"]))

        db.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created)
            VALUES (?, '0.00', ?, ?)
        """, (
            request["user_id"],
            f"Выплата подтверждена #{withdraw_id}",
            now()
        ))

        db.commit()

    except Exception:
        db.rollback()
        await call.answer("Ошибка обработки выплаты.", show_alert=True)
        return

    await call.message.edit_reply_markup(reply_markup=None)

    await call.message.answer(
        f"✅ Выплата #{withdraw_id} отмечена как выполненная."
    )

    try:
        await bot.send_message(
            request["user_id"],
            (
                "🎉 <b>ВЫПЛАТА ВЫПОЛНЕНА!</b>\n\n"
                f"📋 Заявка: <b>#{withdraw_id}</b>\n"
                f"💰 Выплачено: <b>{money(amount)}</b>\n\n"
                "Спасибо, что работаешь с Lollypop VPN!"
            )
        )
    except Exception:
        await call.message.answer(
            "⚠️ Не удалось уведомить пользователя."
        )

    await call.answer("Выплата подтверждена!")


# ================= ОТКЛОНЕНИЕ ВЫВОДА =================

@dp.callback_query(F.data.startswith("withdraw_reject:"))
async def withdraw_reject(call: CallbackQuery):
    if not await admin_only(call):
        return

    withdraw_id = int(call.data.split(":")[1])

    try:
        db.execute("BEGIN IMMEDIATE")

        request = db.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdraw_id,)
        ).fetchone()

        if not request or request["status"] != "pending":
            db.rollback()
            await call.answer("Заявка уже обработана.", show_alert=True)
            return

        amount = Decimal(request["amount"])
        user_id = request["user_id"]

        user = get_user(user_id)
        new_balance = Decimal(user["balance"]) + amount

        db.execute(
            "UPDATE users SET balance=? WHERE user_id=?",
            (str(new_balance), user_id)
        )

        db.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            str(amount),
            f"Возврат отклонённого вывода #{withdraw_id}",
            now()
        ))

        db.execute("""
            UPDATE withdrawals
            SET status='rejected'
            WHERE id=? AND status='pending'
        """, (withdraw_id,))

        db.commit()

    except Exception:
        db.rollback()
        await call.answer("Ошибка обработки.", show_alert=True)
        return

    await call.message.edit_reply_markup(reply_markup=None)

    await call.message.answer(
        f"❌ Заявка на вывод #{withdraw_id} отклонена. Средства возвращены."
    )

    try:
        await bot.send_message(
            user_id,
            (
                "❌ <b>ЗАЯВКА НА ВЫВОД ОТКЛОНЕНА</b>\n\n"
                f"📋 Номер: <b>#{withdraw_id}</b>\n"
                f"💰 Возвращено на баланс: <b>{money(amount)}</b>\n"
                f"💳 Новый баланс: <b>{money(new_balance)}</b>"
            )
        )
    except Exception:
        await call.message.answer("⚠️ Не удалось уведомить пользователя.")

    await call.answer("Средства возвращены!")


# ================= АДМИН-ПАНЕЛЬ =================

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        return

    total, pending, approved, rejected, users = global_counts()

    text = (
        "🛠 <b>АДМИН-ПАНЕЛЬ LOLLYPOP VPN</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📨 Всего заявок: <b>{total}</b>\n"
        f"🕓 На проверке: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>\n\n"
        "<b>Команды администратора:</b>\n\n"
        "/pending — заявки на проверке\n"
        "/stats — статистика\n"
        "/users — последние пользователи\n"
        "/addmoney ID СУММА — начислить деньги\n"
        "/takemoney ID СУММА — списать деньги\n"
        "/user ID — профиль пользователя\n"
        "/withdrawals — заявки на вывод"
    )

    await message.answer(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📥 Заявки", callback_data="admin_pending")],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")]
        ])
    )


# ================= ЗАЯВКИ НА ПРОВЕРКЕ =================

@dp.message(Command("pending"))
async def pending_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    rows = db.execute("""
        SELECT * FROM applications
        WHERE status='pending'
        ORDER BY id DESC
        LIMIT 20
    """).fetchall()

    if not rows:
        await message.answer("📭 Заявок на проверке нет.")
        return

    await message.answer(f"📥 <b>ЗАЯВКИ НА ПРОВЕРКЕ: {len(rows)}</b>")

    for app in rows:
        await message.answer(
            admin_application_text(app),
            reply_markup=admin_application_keyboard(app["id"])
        )


@dp.callback_query(F.data == "admin_pending")
async def admin_pending_callback(call: CallbackQuery):
    if not await admin_only(call):
        return

    rows = db.execute("""
        SELECT * FROM applications
        WHERE status='pending'
        ORDER BY id DESC
        LIMIT 20
    """).fetchall()

    if not rows:
        await call.answer("Заявок нет.", show_alert=True)
        return

    await call.answer()

    for app in rows:
        await call.message.answer(
            admin_application_text(app),
            reply_markup=admin_application_keyboard(app["id"])
        )


# ================= СТАТИСТИКА АДМИНИСТРАТОРА =================

@dp.message(Command("stats"))
async def admin_stats(message: Message):
    if not is_admin(message.from_user.id):
        return

    total, pending, approved, rejected, users = global_counts()

    total_balance = db.execute(
        "SELECT balance FROM users"
    ).fetchall()

    balance_sum = sum(
        (Decimal(row["balance"]) for row in total_balance),
        Decimal("0.00")
    )

    paid_sum = db.execute(
        "SELECT paid FROM users"
    ).fetchall()

    paid_total = sum(
        (Decimal(row["paid"]) for row in paid_sum),
        Decimal("0.00")
    )

    await message.answer(
        "📊 <b>СТАТИСТИКА LOLLYPOP VPN</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📨 Всего заявок: <b>{total}</b>\n"
        f"🕓 На проверке: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>\n\n"
        f"💰 Балансы пользователей: <b>{money(balance_sum)}</b>\n"
        f"💸 Выплачено: <b>{money(paid_total)}</b>"
    )


@dp.callback_query(F.data == "admin_stats")
async def admin_stats_callback(call: CallbackQuery):
    if not await admin_only(call):
        return

    total, pending, approved, rejected, users = global_counts()

    await call.message.answer(
        "📊 <b>СТАТИСТИКА</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📨 Заявок: <b>{total}</b>\n"
        f"🕓 На проверке: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>"
    )

    await call.answer()


# ================= НАЧИСЛЕНИЕ ДЕНЕГ =================

@dp.message(Command("addmoney"))
async def addmoney_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = message.text.split()

    if len(args) != 3:
        await message.answer(
            "Использование:\n<code>/addmoney ID СУММА</code>\n\n"
            "Пример:\n<code>/addmoney 123456789 10</code>"
        )
        return

    try:
        user_id = int(args[1])
        amount = Decimal(args[2].replace(",", "."))
        amount = amount.quantize(Decimal("0.01"))

        if not amount.is_finite() or amount <= 0:
            raise ValueError

    except Exception:
        await message.answer("❌ Неверный ID или сумма.")
        return

    get_user(user_id)

    add_balance(
        user_id,
        amount,
        "Ручное начисление администратором"
    )

    await message.answer(
        f"✅ Начислено пользователю <code>{user_id}</code>: "
        f"<b>{money(amount)}</b>\n"
        f"Новый баланс: <b>{money(balance(user_id))}</b>"
    )

    try:
        await bot.send_message(
            user_id,
            (
                "💰 <b>ПОПОЛНЕНИЕ БАЛАНСА</b>\n\n"
                f"Начислено: <b>{money(amount)}</b>\n"
                f"Текущий баланс: <b>{money(balance(user_id))}</b>"
            )
        )
    except Exception:
        pass


# ================= СПИСАНИЕ ДЕНЕГ =================

@dp.message(Command("takemoney"))
async def takemoney_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = message.text.split()

    if len(args) != 3:
        await message.answer(
            "Использование:\n<code>/takemoney ID СУММА</code>"
        )
        return

    try:
        user_id = int(args[1])
        amount = Decimal(args[2].replace(",", "."))
        amount = amount.quantize(Decimal("0.01"))

        if not amount.is_finite() or amount <= 0:
            raise ValueError

    except Exception:
        await message.answer("❌ Неверные данные.")
        return

    if not take_balance(
        user_id,
        amount,
        "Списание администратором"
    ):
        await message.answer("❌ Недостаточно средств на балансе.")
        return

    await message.answer(
        f"✅ Списано: <b>{money(amount)}</b>\n"
        f"Новый баланс: <b>{money(balance(user_id))}</b>"
    )

    try:
        await bot.send_message(
            user_id,
            (
                "➖ <b>ИЗМЕНЕНИЕ БАЛАНСА</b>\n\n"
                f"Списано: <b>{money(amount)}</b>\n"
                f"Текущий баланс: <b>{money(balance(user_id))}</b>"
            )
        )
    except Exception:
        pass


# ================= ПРОФИЛЬ ПОЛЬЗОВАТЕЛЯ ДЛЯ АДМИНА =================

@dp.message(Command("user"))
async def admin_user(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = message.text.split()

    if len(args) != 2:
        await message.answer("Использование: <code>/user ID</code>")
        return

    try:
        user_id = int(args[1])
    except ValueError:
        await message.answer("❌ Неверный ID.")
        return

    user = db.execute(
        "SELECT * FROM users WHERE user_id=?",
        (user_id,)
    ).fetchone()

    if not user:
        await message.answer("❌ Пользователь не найден.")
        return

    counts = application_counts(user_id)

    invited = db.execute(
        "SELECT COUNT(*) FROM users WHERE invited_by=?",
        (user_id,)
    ).fetchone()[0]

    await message.answer(
        "👤 <b>ПОЛЬЗОВАТЕЛЬ</b>\n\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"👤 Username: @{html.escape(user['username']) if user['username'] else 'нет'}\n"
        f"💰 Баланс: <b>{money(user['balance'])}</b>\n"
        f"💸 Выплачено: <b>{money(user['paid'])}</b>\n"
        f"👥 Приглашено: <b>{invited}</b>\n\n"
        f"📨 Заявок: <b>{sum(counts.values())}</b>\n"
        f"🕓 На проверке: <b>{counts['pending']}</b>\n"
        f"✅ Одобрено: <b>{counts['approved']}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected']}</b>"
    )


# ================= ПОСЛЕДНИЕ ПОЛЬЗОВАТЕЛИ =================

@dp.message(Command("users"))
async def admin_users(message: Message):
    if not is_admin(message.from_user.id):
        return

    rows = db.execute("""
        SELECT * FROM users
        ORDER BY rowid DESC
        LIMIT 20
    """).fetchall()

    text = "👥 <b>ПОСЛЕДНИЕ ПОЛЬЗОВАТЕЛИ</b>\n\n"

    for user in rows:
        username = (
            f"@{html.escape(user['username'])}"
            if user["username"]
            else "Без username"
        )

        text += (
            f"👤 {username}\n"
            f"🆔 <code>{user['user_id']}</code>\n"
            f"💰 {money(user['balance'])}\n\n"
        )

    await message.answer(text)


# ================= ЗАЯВКИ НА ВЫВОД =================

@dp.message(Command("withdrawals"))
async def admin_withdrawals(message: Message):
    if not is_admin(message.from_user.id):
        return

    rows = db.execute("""
        SELECT * FROM withdrawals
        WHERE status='pending'
        ORDER BY id DESC
        LIMIT 20
    """).fetchall()

    if not rows:
        await message.answer("📭 Заявок на вывод нет.")
        return

    await message.answer(
        f"💸 <b>ЗАЯВКИ НА ВЫВОД: {len(rows)}</b>"
    )

    for request in rows:
        await message.answer(
            f"💸 <b>ЗАЯВКА #{request['id']}</b>\n\n"
            f"🆔 Пользователь: <code>{request['user_id']}</code>\n"
            f"💰 Сумма: <b>{money(request['amount'])}</b>\n"
            f"💳 Реквизиты: <code>{html.escape(request['details'])}</code>\n"
            f"🕓 Дата: {request['created']}",
            reply_markup=admin_withdraw_keyboard(request["id"])
        )


# ================= СКРЫТИЕ СТАРОЙ КЛАВИАТУРЫ =================

# При первом /start удаляем старую нижнюю клавиатуру.
# Вставь следующие две строки в начало функции start()
# после await state.clear():

# await message.answer(" ", reply_markup=ReplyKeyboardRemove())


# ================= ЗАПУСК БОТА =================

async def main():
    init_db()

    print("Lollypop VPN Bot запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

# ================= КОНЕЦ БОТА =================
