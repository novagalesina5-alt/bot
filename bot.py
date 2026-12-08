
import asyncio
import os
import sqlite3
import html
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage


# ================= НАСТРОЙКИ =================

TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")

ADMIN_ID = 9191856085

BOT_USERNAME = "lollypopvpn"

DB_NAME = "bot.db"

MIN_WITHDRAW = Decimal("30.00")

RATES = {
    "vpn": Decimal("5.00"),
    "ai": Decimal("3.00"),
    "clips": Decimal("2.00")
}

RATE_VIEWS = 10000

bot = Bot(
    token=TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher(storage=MemoryStorage())


# ================= БАЗА ДАННЫХ =================

def db():
    conn = sqlite3.connect(DB_NAME)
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
        views INTEGER,
        link TEXT,
        status TEXT DEFAULT 'pending',
        amount TEXT DEFAULT '0.00',
        created_at TEXT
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
        created_at TEXT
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

    conn.commit()
    conn.close()


# ================= ПОЛЬЗОВАТЕЛИ =================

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


def money(value):
    return f"${Decimal(str(value)):.2f}"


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


def add_balance(uid, amount, description):
    amount = Decimal(str(amount))

    get_user(uid)

    new_balance = balance(uid) + amount

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "UPDATE users SET balance = ? WHERE user_id = ?",
        (str(new_balance), uid)
    )

    conn.commit()
    conn.close()

    add_transaction(uid, amount, description)

    return new_balance


def subtract_balance(uid, amount, description):
    amount = Decimal(str(amount))

    current = balance(uid)

    if current < amount:
        return False

    conn = db()
    cur = conn.cursor()

    new_balance = current - amount

    cur.execute(
        "UPDATE users SET balance = ? WHERE user_id = ?",
        (str(new_balance), uid)
    )

    conn.commit()
    conn.close()

    add_transaction(uid, -amount, description)

    return True


# ================= КОЛИЧЕСТВО ЗАЯВОК =================

def application_stats(user_id):
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT
        COUNT(*) AS total,
        SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending,
        SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) AS rejected,
        SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END) AS approved
    FROM applications
    WHERE user_id = ?
    """, (user_id,))

    row = cur.fetchone()
    conn.close()

    return (
        row["total"] or 0,
        row["pending"] or 0,
        row["rejected"] or 0,
        row["approved"] or 0
    )


# ================= КЛАВИАТУРЫ =================

def main_keyboard(user_id):
    buttons = [
        [
            InlineKeyboardButton(
                text="📤 Подать заявку",
                callback_data="apply"
            )
        ],
        [
            InlineKeyboardButton(
                text="💰 Мой баланс",
                callback_data="balance"
            ),
            InlineKeyboardButton(
                text="💸 Вывод средств",
                callback_data="withdraw"
            )
        ],
        [
            InlineKeyboardButton(
                text="🔗 Реферальная ссылка",
                callback_data="referral"
            )
        ]
    ]

    if user_id == ADMIN_ID:
        buttons.append([
            InlineKeyboardButton(
                text="⚙️ Администрация",
                callback_data="admin"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def back_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="back_main"
                )
            ]
        ]
    )


# ================= ПРОВЕРКА АДМИНА =================

def is_admin(user_id):
    return user_id == ADMIN_ID


def admin_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Все заявки",
                    callback_data="admin_apps"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🕓 На рассмотрении",
                    callback_data="admin_pending"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💸 Заявки на вывод",
                    callback_data="admin_withdrawals"
                )
            ],
            [
                InlineKeyboardButton(
                    text="👥 Пользователи",
                    callback_data="admin_users"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💰 Изменить баланс",
                    callback_data="admin_balance"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📊 Статистика",
                    callback_data="admin_stats"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📢 Рассылка",
                    callback_data="admin_broadcast"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Главное меню",
                    callback_data="back_main"
                )
            ]
        ]
    )


# ================= СОСТОЯНИЯ =================

class ApplicationState(StatesGroup):
    category = State()
    views = State()
    link = State()


class WithdrawState(StatesGroup):
    amount = State()
    payment = State()


class AdminState(StatesGroup):
    user_id = State()
    amount = State()
    broadcast = State()

# ================= ГЛАВНОЕ МЕНЮ =================

def main_text(user_id):
    total, pending, rejected, approved = application_stats(user_id)

    return (
        "👋 Добро пожаловать в Lollypop VPN!\n\n"
        f"💰 Баланс: {money(balance(user_id))}\n"
        f"💸 Выплачено: {money(paid_total(user_id))}\n\n"
        f"📊 Всего заявок: {total}\n\n"
        f"🕓 На рассмотрении: {pending}\n\n"
        f"❌ Отклонено: {rejected}\n\n"
        f"✅ Одобрено: {approved}\n\n"
        "Выбери нужный раздел:"
    )


async def show_main(message, user_id):
    await message.answer(
        main_text(user_id),
        reply_markup=main_keyboard(user_id)
    )


# ================= START =================

@dp.message(CommandStart())
async def start(message: Message):
    user = get_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name
    )

    args = message.text.split(maxsplit=1)

    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            referrer_id = int(args[1].replace("ref_", ""))

            if (
                referrer_id != message.from_user.id
                and not user["referred_by"]
            ):
                conn = db()
                cur = conn.cursor()

                cur.execute(
                    "SELECT user_id FROM users WHERE user_id = ?",
                    (referrer_id,)
                )

                if cur.fetchone():
                    cur.execute("""
                    UPDATE users
                    SET referred_by = ?
                    WHERE user_id = ?
                    """, (referrer_id, message.from_user.id))

                    cur.execute("""
                    INSERT OR IGNORE INTO referrals
                    (referrer_id, referred_id, created_at)
                    VALUES (?, ?, ?)
                    """, (
                        referrer_id,
                        message.from_user.id,
                        datetime.now(timezone.utc).isoformat()
                    ))

                conn.commit()
                conn.close()

        except ValueError:
            pass

    await show_main(message, message.from_user.id)


# ================= ВОЗВРАТ В МЕНЮ =================

@dp.callback_query(F.data == "back_main")
async def back_main(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.edit_text(
        main_text(call.from_user.id),
        reply_markup=main_keyboard(call.from_user.id)
    )

    await call.answer()


# ================= ПОДАЧА ЗАЯВКИ =================

@dp.callback_query(F.data == "apply")
async def apply_start(call: CallbackQuery, state: FSMContext):
    await state.set_state(ApplicationState.category)

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🌐 VPN",
                    callback_data="cat_vpn"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🤖 ИИ-контент",
                    callback_data="cat_ai"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎬 Нарезки",
                    callback_data="cat_clips"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="back_main"
                )
            ]
        ]
    )

    await call.message.edit_text(
        "📤 <b>Подача заявки</b>\n\n"
        "Выбери категорию своего контента:",
        reply_markup=keyboard
    )

    await call.answer()


@dp.callback_query(
    F.data.in_({"cat_vpn", "cat_ai", "cat_clips"}),
    ApplicationState.category
)
async def choose_category(
    call: CallbackQuery,
    state: FSMContext
):
    category = call.data.replace("cat_", "")

    await state.update_data(category=category)
    await state.set_state(ApplicationState.views)

    await call.message.edit_text(
        "👁 Введи количество просмотров.\n\n"
        "Минимум — 10 000 просмотров.",
        reply_markup=back_keyboard()
    )

    await call.answer()


@dp.message(ApplicationState.views)
async def application_views(
    message: Message,
    state: FSMContext
):
    try:
        views = int(message.text.replace(" ", ""))

        if views < RATE_VIEWS:
            await message.answer(
                "❌ Минимум 10 000 просмотров."
            )
            return

        if views > 1000000000:
            await message.answer(
                "❌ Слишком большое количество просмотров."
            )
            return

    except (ValueError, AttributeError):
        await message.answer(
            "❌ Введи количество просмотров числом."
        )
        return

    await state.update_data(views=views)
    await state.set_state(ApplicationState.link)

    await message.answer(
        "🔗 Отправь ссылку на видео или канал:"
    )


@dp.message(ApplicationState.link)
async def application_link(
    message: Message,
    state: FSMContext
):
    link = (message.text or "").strip()

    if not link.startswith(("https://", "http://", "t.me/")):
        await message.answer(
            "❌ Отправь корректную ссылку."
        )
        return

    data = await state.get_data()

    category = data["category"]
    views = data["views"]

    amount = (
        Decimal(views) / Decimal(RATE_VIEWS)
    ) * RATES[category]

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    INSERT INTO applications (
        user_id, category, views, link,
        status, amount, created_at
    )
    VALUES (?, ?, ?, ?, 'pending', ?, ?)
    """, (
        message.from_user.id,
        category,
        views,
        link,
        str(amount),
        datetime.now(timezone.utc).isoformat()
    ))

    application_id = cur.lastrowid

    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ <b>Заявка успешно отправлена!</b>\n\n"
        f"📋 Номер заявки: #{application_id}\n"
        f"👁 Просмотры: {views:,}\n"
        f"💰 Предварительная сумма: {money(amount)}\n\n"
        "🕓 В течение 7 дней администратор проверит "
        "твою заявку."
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            "📥 <b>Новая заявка!</b>\n\n"
            f"📋 Заявка: #{application_id}\n"
            f"👤 Пользователь: {message.from_user.id}\n"
            f"📂 Категория: {category}\n"
            f"👁 Просмотры: {views:,}\n"
            f"💰 Сумма: {money(amount)}\n"
            f"🔗 Ссылка: {html.escape(link)}"
        )
    except Exception:
        pass


# ================= БАЛАНС =================

@dp.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):
    uid = call.from_user.id

    await call.message.edit_text(
        "💰 <b>Мой баланс</b>\n\n"
        f"Доступно: {money(balance(uid))}\n"
        f"Выплачено: {money(paid_total(uid))}",
        reply_markup=back_keyboard()
    )

    await call.answer()


# ================= РЕФЕРАЛЬНАЯ СИСТЕМА =================

@dp.callback_query(F.data == "referral")
async def referral(call: CallbackQuery):
    uid = call.from_user.id

    link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT COUNT(*) AS total FROM referrals WHERE referrer_id = ?",
        (uid,)
    )

    total = cur.fetchone()["total"]
    conn.close()

    await call.message.edit_text(
        "🔗 <b>Твоя реферальная ссылка</b>\n\n"
        f"{link}\n\n"
        f"👥 Приглашено пользователей: {total}\n"
        f"💰 Твой баланс: {money(balance(uid))}\n\n"
        "Поделись ссылкой с друзьями!",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⬅️ Назад",
                        callback_data="back_main"
                    )
                ]
            ]
        )
    )

    await call.answer()


# ================= ВЫВОД СРЕДСТВ =================

@dp.callback_query(F.data == "withdraw")
async def withdraw_start(
    call: CallbackQuery,
    state: FSMContext
):
    current = balance(call.from_user.id)

    if current < MIN_WITHDRAW:
        await call.answer(
            f"Минимальный вывод {money(MIN_WITHDRAW)}",
            show_alert=True
        )
        return

    await state.set_state(WithdrawState.amount)

    await call.message.edit_text(
        "💸 <b>Вывод средств</b>\n\n"
        f"💰 Твой баланс: {money(current)}\n"
        f"Минимальный вывод: {money(MIN_WITHDRAW)}\n\n"
        "Введи сумму вывода:"
    )

    await call.answer()


@dp.message(WithdrawState.amount)
async def withdraw_amount(
    message: Message,
    state: FSMContext
):
    try:
        amount = Decimal(
            message.text.replace(",", ".").replace("$", "").strip()
        )

        if not amount.is_finite():
            raise InvalidOperation

    except (InvalidOperation, ValueError, AttributeError):
        await message.answer("❌ Введи корректную сумму.")
        return

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"❌ Минимальный вывод {money(MIN_WITHDRAW)}."
        )
        return

    if amount > balance(message.from_user.id):
        await message.answer(
            "❌ Недостаточно средств."
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawState.payment)

    await message.answer(
        "💳 Введи реквизиты для выплаты:"
    )


@dp.message(WithdrawState.payment)
async def withdraw_payment(
    message: Message,
    state: FSMContext
):
    payment = (message.text or "").strip()

    if len(payment) < 4:
        await message.answer(
            "❌ Проверь реквизиты и отправь ещё раз."
        )
        return

    data = await state.get_data()

    amount = Decimal(data["amount"])
    uid = message.from_user.id

    if not subtract_balance(
        uid,
        amount,
        "Резервирование средств для вывода"
    ):
        await state.clear()
        await message.answer(
            "❌ Недостаточно средств. Начни заявку заново."
        )
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    INSERT INTO withdrawals (
        user_id, amount, payment,
        status, created_at
    )
    VALUES (?, ?, ?, 'pending', ?)
    """, (
        uid,
        str(amount),
        payment,
        datetime.now(timezone.utc).isoformat()
    ))

    withdrawal_id = cur.lastrowid

    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ <b>Заявка на вывод отправлена!</b>\n\n"
        f"📋 Номер: #{withdrawal_id}\n"
        f"💰 Сумма: {money(amount)}\n\n"
        "🕓 Администратор рассмотрит заявку."
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            "💸 <b>Новая заявка на вывод!</b>\n\n"
            f"📋 Номер: #{withdrawal_id}\n"
            f"👤 Пользователь: {uid}\n"
            f"💰 Сумма: {money(amount)}\n"
            f"💳 Реквизиты: {html.escape(payment)}"
        )
    except Exception:
        pass
        
# ================= АДМИНИСТРАЦИЯ =================

@dp.callback_query(F.data == "admin")
async def admin_panel(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    await call.message.edit_text(
        "⚙️ <b>Панель администрации Lollypop VPN</b>\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_keyboard()
    )
    await call.answer()


@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ <b>Панель администрации</b>",
        reply_markup=admin_keyboard()
    )


# ================= СПИСОК ЗАЯВОК =================

async def show_applications(call, status=None):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    conn = db()
    cur = conn.cursor()

    if status:
        cur.execute("""
        SELECT * FROM applications
        WHERE status = ?
        ORDER BY id DESC LIMIT 15
        """, (status,))
    else:
        cur.execute("""
        SELECT * FROM applications
        ORDER BY id DESC LIMIT 15
        """)

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await call.message.edit_text(
            "📋 Заявок пока нет.",
            reply_markup=admin_keyboard()
        )
        await call.answer()
        return

    buttons = []

    for row in rows:
        buttons.append([
            InlineKeyboardButton(
                text=f"#{row['id']} | {row['status']} | {money(row['amount'])}",
                callback_data=f"admin_app_{row['id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Администрация",
            callback_data="admin"
        )
    ])

    await call.message.edit_text(
        "📋 <b>Список заявок</b>\n\n"
        f"Показано заявок: {len(rows)}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=buttons
        )
    )

    await call.answer()


@dp.callback_query(F.data == "admin_apps")
async def admin_apps(call: CallbackQuery):
    await show_applications(call)


@dp.callback_query(F.data == "admin_pending")
async def admin_pending(call: CallbackQuery):
    await show_applications(call, "pending")


# ================= ПРОСМОТР ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("admin_app_"))
async def admin_app_view(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    app_id = int(call.data.replace("admin_app_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    row = cur.fetchone()
    conn.close()

    if not row:
        await call.answer("Заявка не найдена.", show_alert=True)
        return

    buttons = []

    if row["status"] == "pending":
        buttons.extend([
            [
                InlineKeyboardButton(
                    text="✅ Одобрить",
                    callback_data=f"admin_approve_app_{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"admin_reject_app_{app_id}"
                )
            ]
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ К заявкам",
            callback_data="admin_pending"
        )
    ])

    await call.message.edit_text(
        "📋 <b>Информация о заявке</b>\n\n"
        f"Номер: #{row['id']}\n"
        f"Пользователь: {row['user_id']}\n"
        f"Категория: {row['category']}\n"
        f"Просмотры: {row['views']:,}\n"
        f"Сумма: {money(row['amount'])}\n"
        f"Статус: {row['status']}\n"
        f"Ссылка: {html.escape(row['link'])}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=buttons
        )
    )

    await call.answer()


# ================= ОДОБРЕНИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("admin_approve_app_"))
async def approve_application(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    app_id = int(call.data.replace("admin_approve_app_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    row = cur.fetchone()

    if not row or row["status"] != "pending":
        conn.close()
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    cur.execute("""
    UPDATE applications
    SET status = 'approved'
    WHERE id = ? AND status = 'pending'
    """, (app_id,))

    conn.commit()
    conn.close()

    add_balance(
        row["user_id"],
        Decimal(row["amount"]),
        f"Одобрена заявка #{app_id}"
    )

    try:
        await bot.send_message(
            row["user_id"],
            "🎉 <b>Твоя заявка одобрена!</b>\n\n"
            f"📋 Заявка: #{app_id}\n"
            f"💰 Начислено: {money(row['amount'])}\n"
            f"💳 Текущий баланс: {money(balance(row['user_id']))}"
        )
    except Exception:
        pass

    await call.message.edit_text(
        f"✅ Заявка #{app_id} одобрена.\n\n"
        f"Начислено: {money(row['amount'])}",
        reply_markup=admin_keyboard()
    )

    await call.answer("Заявка одобрена!")


# ================= ОТКЛОНЕНИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("admin_reject_app_"))
async def reject_application(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    app_id = int(call.data.replace("admin_reject_app_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM applications WHERE id = ?",
        (app_id,)
    )

    row = cur.fetchone()

    if not row or row["status"] != "pending":
        conn.close()
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    cur.execute("""
    UPDATE applications
    SET status = 'rejected'
    WHERE id = ? AND status = 'pending'
    """, (app_id,))

    conn.commit()
    conn.close()

    try:
        await bot.send_message(
            row["user_id"],
            "❌ <b>Твоя заявка отклонена.</b>\n\n"
            f"📋 Номер заявки: #{app_id}\n"
            "Если у тебя есть вопросы, обратись к администрации."
        )
    except Exception:
        pass

    await call.message.edit_text(
        f"❌ Заявка #{app_id} отклонена.",
        reply_markup=admin_keyboard()
    )

    await call.answer("Заявка отклонена.")


# ================= ЗАЯВКИ НА ВЫВОД =================

@dp.callback_query(F.data == "admin_withdrawals")
async def admin_withdrawals(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT * FROM withdrawals
    WHERE status = 'pending'
    ORDER BY id DESC LIMIT 15
    """)

    rows = cur.fetchall()
    conn.close()

    if not rows:
        await call.message.edit_text(
            "💸 Нет заявок на вывод.",
            reply_markup=admin_keyboard()
        )
        await call.answer()
        return

    buttons = []

    for row in rows:
        buttons.append([
            InlineKeyboardButton(
                text=f"#{row['id']} | {money(row['amount'])}",
                callback_data=f"admin_wd_{row['id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Администрация",
            callback_data="admin"
        )
    ])

    await call.message.edit_text(
        "💸 <b>Заявки на вывод</b>",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=buttons
        )
    )

    await call.answer()


@dp.callback_query(F.data.startswith("admin_wd_"))
async def admin_withdrawal_view(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    wd_id = int(call.data.replace("admin_wd_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM withdrawals WHERE id = ?",
        (wd_id,)
    )

    row = cur.fetchone()
    conn.close()

    if not row:
        await call.answer("Заявка не найдена.", show_alert=True)
        return

    buttons = []

    if row["status"] == "pending":
        buttons.extend([
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить выплату",
                    callback_data=f"admin_wd_approve_{wd_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отклонить и вернуть деньги",
                    callback_data=f"admin_wd_reject_{wd_id}"
                )
            ]
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ К заявкам",
            callback_data="admin_withdrawals"
        )
    ])

    await call.message.edit_text(
        "💸 <b>Заявка на вывод</b>\n\n"
        f"Номер: #{wd_id}\n"
        f"Пользователь: {row['user_id']}\n"
        f"Сумма: {money(row['amount'])}\n"
        f"Реквизиты: {html.escape(row['payment'])}\n"
        f"Статус: {row['status']}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=buttons
        )
    )

    await call.answer()


# ================= ПОДТВЕРЖДЕНИЕ ВЫПЛАТЫ =================

@dp.callback_query(F.data.startswith("admin_wd_approve_"))
async def approve_withdrawal(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    wd_id = int(call.data.replace("admin_wd_approve_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM withdrawals WHERE id = ?",
        (wd_id,)
    )

    row = cur.fetchone()

    if not row or row["status"] != "pending":
        conn.close()
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    cur.execute("""
    UPDATE withdrawals
    SET status = 'approved'
    WHERE id = ? AND status = 'pending'
    """, (wd_id,))

    cur.execute("""
    UPDATE users
    SET paid = CAST(paid AS REAL) + ?
    WHERE user_id = ?
    """, (float(row["amount"]), row["user_id"]))

    conn.commit()
    conn.close()

    try:
        await bot.send_message(
            row["user_id"],
            "✅ <b>Выплата подтверждена!</b>\n\n"
            f"💰 Выплачено: {money(row['amount'])}"
        )
    except Exception:
        pass

    await call.message.edit_text(
        f"✅ Выплата #{wd_id} подтверждена.",
        reply_markup=admin_keyboard()
    )

    await call.answer("Выплата подтверждена!")


# ================= ОТКЛОНЕНИЕ ВЫПЛАТЫ =================

@dp.callback_query(F.data.startswith("admin_wd_reject_"))
async def reject_withdrawal(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    wd_id = int(call.data.replace("admin_wd_reject_", ""))

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT * FROM withdrawals WHERE id = ?",
        (wd_id,)
    )

    row = cur.fetchone()

    if not row or row["status"] != "pending":
        conn.close()
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    cur.execute("""
    UPDATE withdrawals
    SET status = 'rejected'
    WHERE id = ? AND status = 'pending'
    """, (wd_id,))

    conn.commit()
    conn.close()

    add_balance(
        row["user_id"],
        Decimal(row["amount"]),
        f"Возврат отклонённого вывода #{wd_id}"
    )

    try:
        await bot.send_message(
            row["user_id"],
            "❌ <b>Заявка на вывод отклонена.</b>\n\n"
            f"💰 Возвращено на баланс: {money(row['amount'])}"
        )
    except Exception:
        pass

    await call.message.edit_text(
        f"❌ Вывод #{wd_id} отклонён.\n"
        "Деньги возвращены пользователю.",
        reply_markup=admin_keyboard()
    )

    await call.answer("Вывод отклонён.")


# ================= СПИСОК ПОЛЬЗОВАТЕЛЕЙ =================

@dp.callback_query(F.data == "admin_users")
async def admin_users(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("""
    SELECT user_id, username, first_name, balance
    FROM users
    ORDER BY user_id DESC LIMIT 20
    """)

    rows = cur.fetchall()

    cur.execute("SELECT COUNT(*) AS total FROM users")
    total = cur.fetchone()["total"]

    conn.close()

    lines = []

    for row in rows:
        name = row["first_name"] or "Без имени"
        username = (
            "@" + row["username"]
            if row["username"] else "без username"
        )

        lines.append(
            f"👤 {html.escape(name)} ({username})\n"
            f"ID: <code>{row['user_id']}</code>\n"
            f"Баланс: {money(row['balance'])}"
        )

    text = (
        "👥 <b>Пользователи</b>\n\n"
        f"Всего пользователей: {total}\n\n"
        + "\n\n".join(lines)
    )

    await call.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )

    await call.answer()


# ================= СТАТИСТИКА =================

@dp.callback_query(F.data == "admin_stats")
async def admin_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS total FROM users")
    users = cur.fetchone()["total"]

    cur.execute("""
    SELECT
        COUNT(*) AS total,
        SUM(status = 'pending') AS pending,
        SUM(status = 'approved') AS approved,
        SUM(status = 'rejected') AS rejected
    FROM applications
    """)

    apps = cur.fetchone()

    cur.execute("""
    SELECT
        COUNT(*) AS total,
        SUM(status = 'pending') AS pending
    FROM withdrawals
    """)

    withdrawals = cur.fetchone()

    conn.close()

    await call.message.edit_text(
        "📊 <b>Статистика Lollypop VPN</b>\n\n"
        f"👥 Пользователей: {users}\n\n"
        f"📋 Всего заявок: {apps['total'] or 0}\n"
        f"🕓 На рассмотрении: {apps['pending'] or 0}\n"
        f"✅ Одобрено: {apps['approved'] or 0}\n"
        f"❌ Отклонено: {apps['rejected'] or 0}\n\n"
        f"💸 Всего выводов: {withdrawals['total'] or 0}\n"
        f"🕓 Выводов ожидает: {withdrawals['pending'] or 0}",
        reply_markup=back_keyboard()
    )

    await call.answer()


# ================= ИЗМЕНЕНИЕ БАЛАНСА =================

@dp.callback_query(F.data == "admin_balance")
async def admin_balance_start(
    call: CallbackQuery,
    state: FSMContext
):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    await state.set_state(AdminState.user_id)

    await call.message.edit_text(
        "💰 <b>Изменение баланса</b>\n\n"
        "Отправь Telegram ID пользователя:"
    )

    await call.answer()


@dp.message(AdminState.user_id)
async def admin_balance_user(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        uid = int(message.text.strip())
    except (ValueError, AttributeError):
        await message.answer("❌ Введи правильный ID.")
        return

    conn = db()
    cur = conn.cursor()

    cur.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (uid,)
    )

    exists = cur.fetchone()
    conn.close()

    if not exists:
        await message.answer("❌ Пользователь не найден.")
        return

    await state.update_data(target_uid=uid)
    await state.set_state(AdminState.amount)

    await message.answer(
        "Введи сумму изменения баланса.\n\n"
        "Например:\n"
        "10 — добавить $10\n"
        "-5 — снять $5"
    )


@dp.message(AdminState.amount)
async def admin_balance_amount(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        amount = Decimal(
            message.text.replace(",", ".").replace("$", "").strip()
        )

        if not amount.is_finite():
            raise InvalidOperation

    except (InvalidOperation, ValueError, AttributeError):
        await message.answer("❌ Введи правильную сумму.")
        return

    if amount == 0:
        await message.answer("❌ Сумма не должна быть нулевой.")
        return

    data = await state.get_data()
    uid = data["target_uid"]

    if amount > 0:
        add_balance(uid, amount, "Изменение баланса администратором")
    else:
        if not subtract_balance(
            uid,
            abs(amount),
            "Списание администратором"
        ):
            await message.answer("❌ Недостаточно средств.")
            return

    await state.clear()

    await message.answer(
        "✅ <b>Баланс изменён!</b>\n\n"
        f"👤 Пользователь: {uid}\n"
        f"💰 Новый баланс: {money(balance(uid))}",
        reply_markup=admin_keyboard()
    )

    try:
        await bot.send_message(
            uid,
            "💰 <b>Администратор изменил твой баланс.</b>\n\n"
            f"Текущий баланс: {money(balance(uid))}"
        )
    except Exception:
        pass


# ================= РАССЫЛКА =================

@dp.callback_query(F.data == "admin_broadcast")
async def admin_broadcast_start(
    call: CallbackQuery,
    state: FSMContext
):
    if not is_admin(call.from_user.id):
        await call.answer("⛔ Нет доступа.", show_alert=True)
        return

    await state.set_state(AdminState.broadcast)

    await call.message.edit_text(
        "📢 <b>Рассылка</b>\n\n"
        "Отправь сообщение, которое получат пользователи."
    )

    await call.answer()


@dp.message(AdminState.broadcast)
async def admin_broadcast_send(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not message.text:
        await message.answer(
            "❌ Отправь текстовое сообщение."
        )
        return

    conn = db()
    cur = conn.cursor()

    cur.execute("SELECT user_id FROM users")
    users = cur.fetchall()

    conn.close()

    sent = 0
    failed = 0

    for user in users:
        try:
            await bot.send_message(
                user["user_id"],
                message.text
            )
            sent += 1
        except Exception:
            failed += 1

    await state.clear()

    await message.answer(
        "📢 <b>Рассылка завершена!</b>\n\n"
        f"✅ Отправлено: {sent}\n"
        f"❌ Не доставлено: {failed}",
        reply_markup=admin_keyboard()
    )


# ================= КОМАНДЫ БАЛАНСА =================

@dp.message(Command("addmoney"))
async def command_addmoney(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = message.text.split()

    if len(args) != 3:
        await message.answer(
            "Использование:\n/addmoney USER_ID AMOUNT"
        )
        return

    try:
        uid = int(args[1])
        amount = Decimal(args[2])
        if not amount.is_finite() or amount <= 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        await message.answer("❌ Проверь ID и сумму.")
        return

    conn = db()
    cur = conn.cursor()
    cur.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (uid,)
    )
    exists = cur.fetchone()
    conn.close()

    if not exists:
        await message.answer("❌ Пользователь не найден.")
        return

    add_balance(uid, amount, "Пополнение администратором")

    await message.answer(
        f"✅ Добавлено {money(amount)}.\n"
        f"Новый баланс: {money(balance(uid))}"
    )

    try:
        await bot.send_message(
            uid,
            f"💰 Твой баланс пополнен на {money(amount)}."
        )
        except Exception:
        pass


@dp.message(Command("takemoney"))
async def command_takemoney(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = message.text.split()

    if len(args) != 3:
        await message.answer(
            "Использование:\n/takemoney USER_ID AMOUNT"
        )
        return

    try:
        uid = int(args[1])
        amount = Decimal(args[2])
        if not amount.is_finite() or amount <= 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        await message.answer("❌ Проверь ID и сумму.")
        return

    if not subtract_balance(
        uid,
        amount,
        "Списание администратором"
    ):
        await message.answer(
            "❌ Пользователь не найден или недостаточно средств."
        )
        return

    await message.answer(
        f"✅ Списано {money(amount)}.\n"
        f"Новый баланс: {money(balance(uid))}"
    )

    try:
        await bot.send_message(
            uid,
            f"💰 С баланса списано {money(amount)}."
        )
    except Exception:
        pass


# ================= ЗАПУСК БОТА =================

async def main():
    if TOKEN == "YOUR_BOT_TOKEN":
        raise RuntimeError(
            "Вставь новый токен бота в переменную TOKEN."
        )

    init_db()

    print("Lollypop VPN запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
    
