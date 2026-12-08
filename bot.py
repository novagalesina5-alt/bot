
import asyncio
import os
import sqlite3
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, ChatMemberUpdated,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton
)

# ============== НАСТРОЙКИ ==============

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = 9191856085

GROUP_ID = "@lollypopvpn"
DB_PATH = os.getenv("DB_PATH", "bot.db")

MIN_VIEWS = 10000
MIN_WITHDRAW = Decimal("30")

RATES = {
    "vpn": Decimal("5"),
    "ai": Decimal("3"),
    "clips": Decimal("2")
}

NAMES = {
    "vpn": "VPN",
    "ai": "ИИ-контент",
    "clips": "Нарезки"
}

if not TOKEN:
    raise ValueError("Не задан BOT_TOKEN в Railway Variables")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher()


# ============== БАЗА ДАННЫХ ==============

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:

        con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            balance TEXT DEFAULT '0',
            paid TEXT DEFAULT '0',
            referrer INTEGER
        )
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            url TEXT NOT NULL,
            views INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            reward TEXT DEFAULT '0',
            comment TEXT,
            created_at TEXT
        )
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS withdrawals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount TEXT NOT NULL,
            details TEXT NOT NULL,
            status TEXT DEFAULT 'pending'
        )
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount TEXT NOT NULL,
            description TEXT,
            created_at TEXT
        )
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS referral_links (
            link TEXT PRIMARY KEY,
            owner_id INTEGER NOT NULL
        )
        """)

        con.execute("""
        CREATE TABLE IF NOT EXISTS referral_joins (
            joined_user_id INTEGER PRIMARY KEY,
            referrer_id INTEGER NOT NULL
        )
        """)


# ============== ПОЛЬЗОВАТЕЛИ ==============

def register_user(user):
    with db() as con:
        con.execute("""
        INSERT OR IGNORE INTO users(user_id, username)
        VALUES (?, ?)
        """, (user.id, user.username))

        con.execute("""
        UPDATE users SET username=?
        WHERE user_id=?
        """, (user.username, user.id))


def get_user(user_id):
    with db() as con:
        return con.execute(
            "SELECT * FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()


def get_balance(user_id):
    user = get_user(user_id)

    if not user:
        return Decimal("0")

    return Decimal(user["balance"])


def fmt(value):
    return f"${Decimal(str(value)):.2f}"


# ============== НАЧИСЛЕНИЕ ДЕНЕГ ==============

def add_money(user_id, amount, description):
    amount = Decimal(str(amount))

    if amount <= 0:
        raise ValueError("Сумма должна быть больше нуля")

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not user:
            return None

        new_balance = Decimal(user["balance"]) + amount

        con.execute(
            "UPDATE users SET balance=? WHERE user_id=?",
            (str(new_balance), user_id)
        )

        con.execute("""
        INSERT INTO transactions
        (user_id, amount, description, created_at)
        VALUES (?, ?, ?, ?)
        """, (
            user_id,
            str(amount),
            description,
            datetime.now().isoformat()
        ))

    return new_balance


# ============== СОСТОЯНИЯ ==============

class ApplicationState(StatesGroup):
    url = State()
    views = State()


class ReviewState(StatesGroup):
    comment = State()


class WithdrawState(StatesGroup):
    amount = State()
    details = State()


# ============== ГЛАВНОЕ МЕНЮ ==============

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📤 Подать заявку"),
                KeyboardButton(text="💰 Баланс")
            ],
            [
                KeyboardButton(text="🔗 Реферальная ссылка"),
                KeyboardButton(text="💸 Вывод средств")
            ]
        ],
        resize_keyboard=True
    )


# ============== КАТЕГОРИИ ==============

def categories_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="VPN — $5 / 10 000",
                    callback_data="category_vpn"
                )
            ],
            [
                InlineKeyboardButton(
                    text="ИИ-контент — $3 / 10 000",
                    callback_data="category_ai"
                )
            ],
            [
                InlineKeyboardButton(
                    text="Нарезки — $2 / 10 000",
                    callback_data="category_clips"
                )
            ]
        ]
    )


# ============== КНОПКИ ПРОВЕРКИ ==============

def application_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Принять",
                    callback_data=f"accept_{app_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"reject_{app_id}"
                )
            ]
        ]
    )


# ============== РЕФЕРАЛЬНЫЕ ССЫЛКИ ==============

async def get_ref_link(user_id):
    with db() as con:
        row = con.execute(
            "SELECT link FROM referral_links WHERE owner_id=?",
            (user_id,)
        ).fetchone()

    if row:
        return row["link"]

    invite = await bot.create_chat_invite_link(
        chat_id=GROUP_ID,
        name=f"ref-{user_id}",
        creates_join_request=False
    )

    with db() as con:
        con.execute(
            "INSERT INTO referral_links(link, owner_id) VALUES (?, ?)",
            (invite.invite_link, user_id)
        )

    return invite.invite_link


@dp.message(Command("ref"))
@dp.message(F.text == "🔗 Реферальная ссылка")
async def referral(message: Message):
    register_user(message.from_user)

    try:
        link = await get_ref_link(message.from_user.id)
    except Exception as e:
        await message.answer(
            "Не удалось создать ссылку. Проверь права бота в группе.\n"
            f"Ошибка: {str(e)[:200]}"
        )
        return

    with db() as con:
        count = con.execute(
            "SELECT COUNT(*) FROM referral_joins WHERE referrer_id=?",
            (message.from_user.id,)
        ).fetchone()[0]

    await message.answer(
        f"🔗 Твоя персональная ссылка на группу:\n"
        f"<code>{link}</code>\n\n"
        f"👥 Приглашено: {count}"
    )


# ============== УЧЁТ ВСТУПЛЕНИЙ ==============

@dp.chat_member()
async def track_referral(event: ChatMemberUpdated):
    if event.chat.id != (await bot.get_chat(GROUP_ID)).id:
        return

    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    joined = (
        old_status in ("left", "kicked")
        and new_status in ("member", "administrator", "creator")
    )

    if not joined:
        return

    member = event.new_chat_member.user

    if member.is_bot or not event.invite_link:
        return

    with db() as con:
        ref = con.execute(
            "SELECT owner_id FROM referral_links WHERE link=?",
            (event.invite_link.invite_link,)
        ).fetchone()

        if not ref:
            return

        referrer_id = ref["owner_id"]

        if referrer_id == member.id:
            return

        con.execute("""
            INSERT OR IGNORE INTO users(user_id, username)
            VALUES (?, ?)
        """, (member.id, member.username))

        con.execute("""
            INSERT OR IGNORE INTO referral_joins
            (joined_user_id, referrer_id)
            VALUES (?, ?)
        """, (member.id, referrer_id))


# ============== СТАРТ ==============

@dp.message(CommandStart())
async def start(message: Message):
    register_user(message.from_user)

    await message.answer(
        "👋 Добро пожаловать!\n\n"
        "<b>Наши тарифы:</b>\n"
        "VPN — $5 за 10 000 просмотров\n"
        "ИИ-контент — $3 за 10 000 просмотров\n"
        "Нарезки — $2 за 10 000 просмотров\n\n"
        "Минимум заявки — 10 000 просмотров.\n"
        "Минимум вывода — $30.",
        reply_markup=main_keyboard()
    )


# ============== ПОДАЧА ЗАЯВКИ ==============

@dp.message(Command("submit"))
@dp.message(F.text == "📤 Подать заявку")
async def submit_start(message: Message, state: FSMContext):
    register_user(message.from_user)
    await state.clear()

    await message.answer(
        "Выбери категорию ролика:",
        reply_markup=categories_keyboard()
    )


@dp.callback_query(F.data.startswith("category_"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.replace("category_", "")

    if category not in RATES:
        await call.answer("Ошибка")
        return

    await state.update_data(category=category)
    await state.set_state(ApplicationState.url)

    await call.message.answer(
        f"Выбрана категория: {NAMES[category]}.\n\n"
        "Отправь ссылку на ролик."
    )

    await call.answer()


@dp.message(ApplicationState.url)
async def application_url(message: Message, state: FSMContext):
    url = (message.text or "").strip()

    if not re.match(r"^https?://\S+$", url):
        await message.answer("Отправь корректную ссылку на ролик.")
        return

    await state.update_data(url=url)
    await state.set_state(ApplicationState.views)

    await message.answer(
        "Укажи количество просмотров.\n"
        "Минимум — 10 000."
    )


@dp.message(ApplicationState.views)
async def application_views(message: Message, state: FSMContext):
    raw = (message.text or "").replace(" ", "").replace(",", "")

    if not raw.isdigit():
        await message.answer("Введи количество просмотров цифрами.")
        return

    views = int(raw)

    if views < MIN_VIEWS:
        await message.answer(
            "❌ Минимум для заявки — 10 000 просмотров."
        )
        return

    data = await state.get_data()
    category = data["category"]

    with db() as con:
        cur = con.execute("""
            INSERT INTO applications
            (user_id, category, url, views, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            message.from_user.id,
            category,
            data["url"],
            views,
            datetime.now().isoformat()
        ))

        app_id = cur.lastrowid

    await state.clear()

    await message.answer(
        f"✅ Заявка №{app_id} отправлена!\n\n"
        "Администратор проверит её в течение 7 дней.\n"
        "После проверки ты получишь уведомление."
    )

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username
        else "Нет username"
    )

    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА №{app_id}</b>\n\n"
        f"👤 {message.from_user.full_name}\n"
        f"Username: {username}\n"
        f"🆔 ID: <code>{message.from_user.id}</code>\n"
        f"📂 Категория: {NAMES[category]}\n"
        f"👁 Просмотры: {views}\n"
        f"🔗 Ссылка: {data['url']}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            admin_text,
            reply_markup=application_keyboard(app_id)
        )
    except Exception as e:
        print("Ошибка отправки админу:", e)


# ============== ПРОВЕРКА ЗАЯВОК ==============

@dp.callback_query(
    F.data.startswith("accept_") | F.data.startswith("reject_")
)
async def review_application(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа!", show_alert=True)
        return

    accepted = call.data.startswith("accept_")
    app_id = int(call.data.split("_")[1])

    with db() as con:
        app = con.execute(
            "SELECT * FROM applications WHERE id=?",
            (app_id,)
        ).fetchone()

    if not app:
        await call.answer("Заявка не найдена", show_alert=True)
        return

    if app["status"] != "pending":
        await call.answer("Заявка уже проверена", show_alert=True)
        return

    await state.clear()
    await state.update_data(
        app_id=app_id,
        accepted=accepted
    )

    await state.set_state(ReviewState.comment)

    await call.message.answer(
        f"Заявка №{app_id}\n"
        f"Решение: {'ПРИНЯТЬ' if accepted else 'ОТКЛОНИТЬ'}.\n\n"
        "Напиши комментарий пользователю.\n"
        "Если комментарий не нужен, отправь дефис: -"
    )

    await call.answer("Ожидаю комментарий")


@dp.message(ReviewState.comment)
async def finish_review(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return

    data = await state.get_data()
    app_id = data["app_id"]
    accepted = data["accepted"]

    comment = (message.text or "").strip()

    if comment == "-":
        comment = ""

    with db() as con:
        app = con.execute(
            "SELECT * FROM applications WHERE id=?",
            (app_id,)
        ).fetchone()

        if not app or app["status"] != "pending":
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        if accepted:
            reward = (
                RATES[app["category"]]
                * Decimal(app["views"])
                / Decimal(MIN_VIEWS)
            ).quantize(Decimal("0.01"))

            con.execute("""
                UPDATE applications
                SET status='approved', reward=?, comment=?
                WHERE id=? AND status='pending'
            """, (str(reward), comment, app_id))

            user = con.execute(
                "SELECT balance FROM users WHERE user_id=?",
                (app["user_id"],)
            ).fetchone()

            if not user:
                new_balance = reward
                con.execute(
                    "INSERT INTO users(user_id, balance) VALUES (?, ?)",
                    (app["user_id"], str(reward))
                )
            else:
                new_balance = Decimal(user["balance"]) + reward
                con.execute(
                    "UPDATE users SET balance=? WHERE user_id=?",
                    (str(new_balance), app["user_id"])
                )

            con.execute("""
                INSERT INTO transactions
                (user_id, amount, description, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                app["user_id"],
                str(reward),
                f"Заявка №{app_id}",
                datetime.now().isoformat()
            ))

        else:
            reward = Decimal("0")

            con.execute("""
                UPDATE applications
                SET status='rejected', comment=?
                WHERE id=? AND status='pending'
            """, (comment, app_id))

    await state.clear()

    if accepted:
        user_text = (
            f"✅ Твоя заявка №{app_id} одобрена!\n\n"
            f"Начислено: {fmt(reward)}\n"
            f"Новый баланс: {fmt(new_balance)}"
        )
    else:
        user_text = f"❌ Твоя заявка №{app_id} отклонена."

    if comment:
        user_text += (
            f"\n\n💬 Комментарий администратора:\n{comment}"
        )

    try:
        await bot.send_message(app["user_id"], user_text)
        await message.answer(
            f"✅ Заявка №{app_id} обработана. Уведомление отправлено."
        )
    except Exception as e:
        await message.answer(
            f"Заявка №{app_id} обработана, но сообщение не доставлено.\n"
            "Пользователь должен открыть бота и нажать /start.\n"
            f"Ошибка: {str(e)[:200]}"
        )
        
# ============== БАЛАНС ==============

@dp.message(Command("balance"))
@dp.message(F.text == "💰 Баланс")
async def balance_command(message: Message):
    register_user(message.from_user)

    parts = (message.text or "").split()

    # Администратор может посмотреть баланс любого пользователя:
    # /balance ID
    if message.from_user.id == ADMIN_ID and len(parts) == 2:
        try:
            uid = int(parts[1])
        except ValueError:
            await message.answer("Используй: /balance ID")
            return

        with db() as con:
            user = con.execute(
                "SELECT * FROM users WHERE user_id=?",
                (uid,)
            ).fetchone()

        if not user:
            await message.answer("Пользователь не найден.")
            return

        await message.answer(
            f"👤 Пользователь: <code>{uid}</code>\n"
            f"💰 Баланс: {fmt(Decimal(user['balance'] or '0'))}\n"
            f"💸 Выплачено: {fmt(Decimal(user['paid'] or '0'))}"
        )
        return

    with db() as con:
        user = con.execute(
            "SELECT * FROM users WHERE user_id=?",
            (message.from_user.id,)
        ).fetchone()

    if not user:
        await message.answer("Пользователь не найден.")
        return

    balance_value = Decimal(user["balance"] or "0")
    paid_value = Decimal(user["paid"] or "0")

    await message.answer(
        f"💰 Твой баланс: {fmt(balance_value)}\n"
        f"💸 Всего выплачено: {fmt(paid_value)}"
    )


# ============== РУЧНОЕ НАЧИСЛЕНИЕ ==============

@dp.message(Command("addmoney"))
async def admin_add_money(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("Нет доступа.")
        return

    parts = (message.text or "").split()

    if len(parts) != 3:
        await message.answer(
            "Используй команду:\n"
            "<code>/addmoney ID СУММА</code>\n\n"
            "Например: <code>/addmoney 123456789 10</code>"
        )
        return

    try:
        uid = int(parts[1])
        amount = Decimal(parts[2].replace(",", "."))
    except (ValueError, InvalidOperation):
        await message.answer("Неверный ID или сумма.")
        return

    if not amount.is_finite() or amount <= 0:
        await message.answer("Сумма должна быть больше нуля.")
        return

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

        if not user:
            await message.answer(
                "Пользователь не найден. Он должен хотя бы раз запустить бота."
            )
            return

        new_balance = Decimal(user["balance"] or "0") + amount

        con.execute(
            "UPDATE users SET balance=? WHERE user_id=?",
            (str(new_balance), uid)
        )

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            uid,
            str(amount),
            "Ручное начисление администратора",
            datetime.now().isoformat()
        ))

    await message.answer(
        f"✅ Начислено {fmt(amount)} пользователю {uid}.\n"
        f"Новый баланс: {fmt(new_balance)}"
    )

    try:
        await bot.send_message(
            uid,
            f"💰 Администратор начислил тебе {fmt(amount)}.\n"
            f"Твой новый баланс: {fmt(new_balance)}"
        )
    except Exception as e:
        print("Не удалось уведомить пользователя:", e)


# ============== ВЫВОД ДЕНЕГ ==============

@dp.message(Command("withdraw"))
@dp.message(F.text == "💸 Вывести деньги")
async def withdraw_start(message: Message, state: FSMContext):
    register_user(message.from_user)
    await state.clear()

    current = get_balance(message.from_user.id)

    if current < MIN_WITHDRAW:
        await message.answer(
            f"Минимальная сумма вывода — {fmt(MIN_WITHDRAW)}.\n"
            f"Твой баланс: {fmt(current)}"
        )
        return

    await state.set_state(WithdrawState.amount)

    await message.answer(
        f"💸 Доступно: {fmt(current)}\n"
        f"Минимальный вывод: {fmt(MIN_WITHDRAW)}\n\n"
        "Напиши сумму, которую хочешь вывести."
    )


@dp.message(WithdrawState.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").strip()
        )
    except InvalidOperation:
        await message.answer("Введи сумму цифрами.")
        return

    if not amount.is_finite():
        await message.answer("Некорректная сумма.")
        return

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"Минимальный вывод — {fmt(MIN_WITHDRAW)}."
        )
        return

    current = get_balance(message.from_user.id)

    if amount > current:
        await message.answer(
            f"Недостаточно средств.\n"
            f"Твой баланс: {fmt(current)}"
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawState.details)

    await message.answer(
        "Напиши реквизиты для получения выплаты.\n\n"
        "Например: номер карты или другой согласованный способ оплаты."
    )


@dp.message(WithdrawState.details)
async def withdraw_details(message: Message, state: FSMContext):
    details = (message.text or "").strip()

    if len(details) < 3:
        await message.answer("Укажи корректные реквизиты.")
        return

    data = await state.get_data()
    amount = Decimal(data["amount"])
    uid = message.from_user.id

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

        if not user:
            await state.clear()
            await message.answer("Пользователь не найден.")
            return

        current = Decimal(user["balance"] or "0")

        if current < amount:
            await state.clear()
            await message.answer(
                "Недостаточно средств. Обнови баланс и попробуй снова."
            )
            return

        new_balance = current - amount

        con.execute(
            "UPDATE users SET balance=? WHERE user_id=?",
            (str(new_balance), uid)
        )

        cur = con.execute("""
            INSERT INTO withdrawals
            (user_id, amount, details, status)
            VALUES (?, ?, ?, 'pending')
        """, (uid, str(amount), details))

        withdrawal_id = cur.lastrowid

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            uid,
            str(-amount),
            f"Заявка на вывод №{withdrawal_id}",
            datetime.now().isoformat()
        ))

    await state.clear()

    await message.answer(
        f"✅ Заявка на вывод №{withdrawal_id} отправлена!\n\n"
        f"Сумма: {fmt(amount)}\n"
        f"Остаток баланса: {fmt(new_balance)}\n\n"
        "Администратор проверит заявку."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Выплачено",
                callback_data=f"withdraw_paid_{withdrawal_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"withdraw_reject_{withdrawal_id}"
            )
        ]
    ])

    try:
        await bot.send_message(
            ADMIN_ID,
            f"💸 <b>НОВАЯ ЗАЯВКА НА ВЫВОД №{withdrawal_id}</b>\n\n"
            f"👤 Пользователь: {message.from_user.full_name}\n"
            f"🆔 ID: <code>{uid}</code>\n"
            f"💰 Сумма: {fmt(amount)}\n"
            f"💳 Реквизиты: <code>{html.escape(details)}</code>",
            reply_markup=keyboard
        )
    except Exception as e:
        print("Ошибка отправки заявки админу:", e)


# ============== ОБРАБОТКА ВЫПЛАТ ==============

@dp.callback_query(
    F.data.startswith("withdraw_paid_") |
    F.data.startswith("withdraw_reject_")
)
async def process_withdrawal(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа!", show_alert=True)
        return

    parts = call.data.split("_")
    withdrawal_id = int(parts[2])
    paid = parts[1] == "paid"

    with db() as con:
        withdrawal = con.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdrawal_id,)
        ).fetchone()

        if not withdrawal:
            await call.answer("Заявка не найдена", show_alert=True)
            return

        if withdrawal["status"] != "pending":
            await call.answer("Заявка уже обработана", show_alert=True)
            return

        uid = withdrawal["user_id"]
        amount = Decimal(withdrawal["amount"])

        if paid:
            con.execute("""
                UPDATE withdrawals
                SET status='paid'
                WHERE id=? AND status='pending'
            """, (withdrawal_id,))

            con.execute(
                "UPDATE users SET paid=paid+? WHERE user_id=?",
                (str(amount), uid)
            )

            description = f"Выплата по заявке №{withdrawal_id}"

        else:
            con.execute("""
                UPDATE withdrawals
                SET status='rejected'
                WHERE id=? AND status='pending'
            """, (withdrawal_id,))

            user = con.execute(
                "SELECT balance FROM users WHERE user_id=?",
                (uid,)
            ).fetchone()

            old_balance = Decimal(user["balance"] or "0")
            new_balance = old_balance + amount

            con.execute(
                "UPDATE users SET balance=? WHERE user_id=?",
                (str(new_balance), uid)
            )

            con.execute("""
                INSERT INTO transactions
                (user_id, amount, description, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                uid,
                str(amount),
                f"Возврат отклонённой заявки №{withdrawal_id}",
                datetime.now().isoformat()
            ))

            description = "Заявка на вывод отклонена, деньги возвращены"

    if paid:
        await call.message.edit_text(
            call.message.text + "\n\n✅ <b>ВЫПЛАЧЕНО</b>"
        )

        user_text = (
            f"✅ Выплата по заявке №{withdrawal_id} выполнена.\n"
            f"Сумма: {fmt(amount)}"
        )
    else:
        await call.message.edit_text(
            call.message.text + "\n\n❌ <b>ОТКЛОНЕНО</b>"
        )

        user_text = (
            f"❌ Заявка на вывод №{withdrawal_id} отклонена.\n"
            f"Возвращено на баланс: {fmt(amount)}\n"
            f"Новый баланс: {fmt(new_balance)}"
        )

    try:
        await bot.send_message(uid, user_text)
    except Exception as e:
        print("Не удалось уведомить пользователя:", e)

    await call.answer("Готово")


# ============== ОТМЕНА ДЕЙСТВИЙ ==============

@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.")


# ============== КОМАНДЫ БОТА ==============

from aiogram.types import BotCommand


# ============== ЗАПУСК ==============

async def main():
    init_db()

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="submit", description="Подать заявку"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Реферальная ссылка"),
        BotCommand(command="withdraw", description="Вывести деньги"),
        BotCommand(command="cancel", description="Отменить действие"),
        BotCommand(command="addmoney", description="Начислить деньги (админ)")
    ])

    print("Бот запущен!")

    await dp.start_polling(
        bot,
        allowed_updates=["message", "callback_query", "chat_member"]
    )


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN в переменных окружения")

    asyncio.run(main())
    
