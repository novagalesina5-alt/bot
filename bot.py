
import asyncio
import os
import sqlite3
import re
import html

from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    BotCommand, ChatMemberUpdated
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


# ============== БОТ ==============

bot = Bot(
    token=TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())


# ============== СОСТОЯНИЯ ==============

class ApplicationState(StatesGroup):
    url = State()
    views = State()


class ReviewState(StatesGroup):
    comment = State()


class WithdrawState(StatesGroup):
    amount = State()
    details = State()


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
                paid TEXT DEFAULT '0'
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
                comment TEXT DEFAULT '',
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


# ============== ПОЛЬЗОВАТЕЛИ И БАЛАНС ==============

def register_user(user):
    with db() as con:
        con.execute("""
            INSERT OR IGNORE INTO users
            (user_id, username, balance, paid)
            VALUES (?, ?, '0', '0')
        """, (user.id, user.username))

        con.execute(
            "UPDATE users SET username=? WHERE user_id=?",
            (user.username, user.id)
        )


def get_balance(user_id):
    with db() as con:
        row = con.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

    if not row:
        return Decimal("0")

    return Decimal(row["balance"] or "0")


def get_paid(user_id):
    with db() as con:
        row = con.execute(
            "SELECT paid FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

    if not row:
        return Decimal("0")

    return Decimal(row["paid"] or "0")


def fmt(amount):
    return f"${Decimal(str(amount)):.2f}"


def add_money(user_id, amount, description):
    amount = Decimal(str(amount))

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (user_id,)
        ).fetchone()

        if not user:
            return None

        new_balance = Decimal(user["balance"] or "0") + amount

        con.execute(
            "UPDATE users SET balance=? WHERE user_id=?",
            (str(new_balance), user_id)
        )

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            user_id, str(amount), description,
            datetime.now().isoformat()
        ))

    return new_balance


def user_money_text(user_id):
    return (
        f"💰 Баланс: {fmt(get_balance(user_id))}\n"
        f"💸 Выплачено: {fmt(get_paid(user_id))}"
    )


# ============== КЛАВИАТУРЫ ==============

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📤 Подать заявку"),
                KeyboardButton(text="💰 Баланс")
            ],
            [
                KeyboardButton(text="💸 Вывести деньги"),
                KeyboardButton(text="🔗 Реферальная ссылка")
            ]
        ],
        resize_keyboard=True
    )


def main_inline_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📤 Подать заявку",
                callback_data="menu_submit"
            ),
            InlineKeyboardButton(
                text="💰 Баланс",
                callback_data="menu_balance"
            )
        ],
        [
            InlineKeyboardButton(
                text="💸 Вывести деньги",
                callback_data="menu_withdraw"
            ),
            InlineKeyboardButton(
                text="🔗 Рефералы",
                callback_data="menu_ref"
            )
        ]
    ])


def categories_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="VPN",
                callback_data="category_vpn"
            )
        ],
        [
            InlineKeyboardButton(
                text="ИИ-контент",
                callback_data="category_ai"
            )
        ],
        [
            InlineKeyboardButton(
                text="Нарезки",
                callback_data="category_clips"
            )
        ]
    ])


def application_keyboard(app_id):
    return InlineKeyboardMarkup(inline_keyboard=[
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
    ])


def withdrawal_keyboard(withdrawal_id):
    return InlineKeyboardMarkup(inline_keyboard=[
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

    
# ============== ГЛАВНОЕ МЕНЮ ==============

@dp.message(CommandStart())
async def start(message: Message):
    register_user(message.from_user)
    uid = message.from_user.id

    with db() as con:
        total = con.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id=?",
            (uid,)
        ).fetchone()[0]

        pending = con.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id=? AND status='pending'",
            (uid,)
        ).fetchone()[0]

        reviewing = con.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id=? AND status='reviewing'",
            (uid,)
        ).fetchone()[0]

        rejected = con.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id=? AND status='rejected'",
            (uid,)
        ).fetchone()[0]

        approved = con.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id=? AND status='approved'",
            (uid,)
        ).fetchone()[0]

    text = (
        "👋 Добро пожаловать в Lollypop VPN!\n\n"
        f"{user_money_text(uid)}\n\n"
        f"📊 Всего заявок: {total}\n"
        f"🕓 На рассмотрении: {reviewing}\n"
        f"⏳ Ждут проверки: {pending}\n"
        f"❌ Отклонено: {rejected}\n"
        f"✅ Оплачено: {approved}"
    )

    await message.answer(
        text,
        reply_markup=main_inline_keyboard()
    )

    # Показываем обычную клавиатуру без пояснительной надписи
    await message.answer(
        "🍭",
        reply_markup=main_keyboard()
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


async def send_referral_info(message, user_id):
    try:
        link = await get_ref_link(user_id)
    except Exception as e:
        await message.answer(
            "Не удалось создать ссылку.\n"
            "Проверь, что бот является администратором группы "
            "и имеет право приглашать участников.\n"
            f"Ошибка: {html.escape(str(e)[:200])}"
        )
        return

    with db() as con:
        count = con.execute(
            "SELECT COUNT(*) FROM referral_joins WHERE referrer_id=?",
            (user_id,)
        ).fetchone()[0]

    await message.answer(
        "🔗 <b>Твоя персональная ссылка:</b>\n\n"
        f"<code>{html.escape(link)}</code>\n\n"
        f"👥 Приглашено: {count}\n\n"
        f"{user_money_text(user_id)}"
    )


@dp.message(Command("ref"))
@dp.message(F.text == "🔗 Реферальная ссылка")
async def referral(message: Message):
    register_user(message.from_user)
    await send_referral_info(message, message.from_user.id)


@dp.callback_query(F.data == "menu_ref")
async def inline_ref(call: CallbackQuery):
    register_user(call.from_user)
    await send_referral_info(call.message, call.from_user.id)
    await call.answer()


# ============== УЧЁТ ВСТУПЛЕНИЙ ПО ССЫЛКЕ ==============

@dp.chat_member()
async def track_referral(event: ChatMemberUpdated):
    if event.chat.username != GROUP_ID.lstrip("@"):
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
            INSERT OR IGNORE INTO users
            (user_id, username, balance, paid)
            VALUES (?, ?, '0', '0')
        """, (member.id, member.username))

        con.execute("""
            INSERT OR IGNORE INTO referral_joins
            (joined_user_id, referrer_id)
            VALUES (?, ?)
        """, (member.id, referrer_id))


# ============== БАЛАНС ==============

async def send_balance(message, user_id):
    await message.answer(
        "💰 <b>Твой баланс</b>\n\n"
        f"{user_money_text(user_id)}"
    )


@dp.message(Command("balance"))
@dp.message(F.text == "💰 Баланс")
async def balance_command(message: Message):
    register_user(message.from_user)

    parts = (message.text or "").split()

    if message.from_user.id == ADMIN_ID and len(parts) == 2:
        try:
            uid = int(parts[1])
        except ValueError:
            await message.answer("Используй: /balance ID")
            return

        with db() as con:
            user = con.execute(
                "SELECT balance, paid FROM users WHERE user_id=?",
                (uid,)
            ).fetchone()

        if not user:
            await message.answer("Пользователь не найден.")
            return

        await message.answer(
            f"👤 ID: <code>{uid}</code>\n"
            f"💰 Баланс: {fmt(Decimal(user['balance'] or '0'))}\n"
            f"💸 Выплачено: {fmt(Decimal(user['paid'] or '0'))}"
        )
        return

    await send_balance(message, message.from_user.id)


@dp.callback_query(F.data == "menu_balance")
async def inline_balance(call: CallbackQuery):
    register_user(call.from_user)
    await send_balance(call.message, call.from_user.id)
    await call.answer()


# ============== ПОДАЧА ЗАЯВКИ ==============

async def begin_application(message, state):
    await state.clear()
    await message.answer(
        "📤 Выбери категорию ролика:",
        reply_markup=categories_keyboard()
    )


@dp.message(Command("submit"))
@dp.message(F.text == "📤 Подать заявку")
async def submit_start(message: Message, state: FSMContext):
    register_user(message.from_user)
    await begin_application(message, state)


@dp.callback_query(F.data == "menu_submit")
async def inline_submit(call: CallbackQuery, state: FSMContext):
    await begin_application(call.message, state)
    await call.answer()


@dp.callback_query(F.data.startswith("category_"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.replace("category_", "")

    if category not in RATES:
        await call.answer("Неизвестная категория.", show_alert=True)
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
        await message.answer(
            "Отправь корректную ссылку, начинающуюся с http:// или https://."
        )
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
    uid = message.from_user.id

    with db() as con:
        cur = con.execute("""
            INSERT INTO applications
            (user_id, category, url, views, status, reward, comment, created_at)
            VALUES (?, ?, ?, ?, 'pending', '0', '', ?)
        """, (
            uid,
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
        "После проверки ты получишь уведомление.\n\n"
        f"{user_money_text(uid)}"
    )

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username else "Нет username"
    )

    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА №{app_id}</b>\n\n"
        f"👤 {html.escape(message.from_user.full_name)}\n"
        f"Username: {html.escape(username)}\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"📂 Категория: {NAMES[category]}\n"
        f"👁 Просмотры: {views}\n"
        f"🔗 Ссылка: {html.escape(data['url'])}\n\n"
        f"{user_money_text(uid)}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            admin_text,
            reply_markup=application_keyboard(app_id)
        )
    except Exception as e:
        print("Ошибка отправки заявки администратору:", e)


# ============== ПРОВЕРКА ЗАЯВОК ==============

@dp.callback_query(
    F.data.startswith("accept_") | F.data.startswith("reject_")
)
async def review_application(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа!", show_alert=True)
        return

    accepted = call.data.startswith("accept_")

    try:
        app_id = int(call.data.split("_")[1])
    except (ValueError, IndexError):
        await call.answer("Неверный номер заявки.", show_alert=True)
        return

    with db() as con:
        cur = con.execute("""
            UPDATE applications
            SET status='reviewing'
            WHERE id=? AND status='pending'
        """, (app_id,))

        if cur.rowcount != 1:
            await call.answer(
                "Заявка уже проверяется или обработана.",
                show_alert=True
            )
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
        return

    data = await state.get_data()
    app_id = data.get("app_id")
    accepted = data.get("accepted")

    if not app_id or accepted is None:
        await state.clear()
        await message.answer("Не удалось найти заявку. Начни проверку заново.")
        return

    comment = (message.text or "").strip()

    if comment == "-":
        comment = ""

    with db() as con:
        app = con.execute(
            "SELECT * FROM applications WHERE id=?",
            (app_id,)
        ).fetchone()

        if not app or app["status"] != "reviewing":
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        uid = app["user_id"]

        if accepted:
            reward = (
                RATES[app["category"]]
                * Decimal(app["views"])
                / Decimal(MIN_VIEWS)
            ).quantize(Decimal("0.01"))

            cur = con.execute("""
                UPDATE applications
                SET status='approved', reward=?, comment=?
                WHERE id=? AND status='reviewing'
            """, (str(reward), comment, app_id))

            if cur.rowcount != 1:
                await state.clear()
                await message.answer("Заявка уже обработана.")
                return

            user = con.execute(
                "SELECT balance FROM users WHERE user_id=?",
                (uid,)
            ).fetchone()

            if not user:
                await state.clear()
                await message.answer("Пользователь не найден в базе.")
                return

            new_balance = Decimal(user["balance"] or "0") + reward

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
                str(reward),
                f"Заявка №{app_id}",
                datetime.now().isoformat()
            ))

        else:
            cur = con.execute("""
                UPDATE applications
                SET status='rejected', comment=?
                WHERE id=? AND status='reviewing'
            """, (comment, app_id))

            if cur.rowcount != 1:
                await state.clear()
                await message.answer("Заявка уже обработана.")
                return

            reward = Decimal("0")

    await state.clear()

    if accepted:
        user_text = (
            f"🎉 Твоя заявка №{app_id} одобрена!\n\n"
            f"Начислено: {fmt(reward)}\n"
            f"{user_money_text(uid)}"
        )
    else:
        user_text = (
            f"❌ Твоя заявка №{app_id} отклонена.\n\n"
            f"{user_money_text(uid)}"
        )

    if comment:
        user_text += (
            f"\n\n💬 Комментарий администратора:\n"
            f"{html.escape(comment)}"
        )

    try:
        await bot.send_message(uid, user_text)
        await message.answer(
            f"✅ Заявка №{app_id} обработана. Пользователь уведомлён."
        )
    except Exception as e:
        await message.answer(
            f"Заявка №{app_id} обработана, но уведомление не доставлено.\n"
            "Пользователь должен открыть бота и нажать /start.\n"
            f"Ошибка: {html.escape(str(e)[:200])}"
            )

# ============== ВЫВОД ДЕНЕГ ==============

async def begin_withdraw(message, user_id, state):
    await state.clear()

    current = get_balance(user_id)

    if current < MIN_WITHDRAW:
        await message.answer(
            f"❌ Минимальный вывод — {fmt(MIN_WITHDRAW)}.\n\n"
            f"{user_money_text(user_id)}"
        )
        return

    await state.set_state(WithdrawState.amount)

    await message.answer(
        "💸 <b>Заявка на вывод</b>\n\n"
        f"Доступно: {fmt(current)}\n"
        f"Минимум: {fmt(MIN_WITHDRAW)}\n\n"
        "Напиши сумму, которую хочешь вывести."
    )


@dp.message(Command("withdraw"))
@dp.message(F.text == "💸 Вывести деньги")
async def withdraw_start(message: Message, state: FSMContext):
    register_user(message.from_user)
    await begin_withdraw(message, message.from_user.id, state)


@dp.callback_query(F.data == "menu_withdraw")
async def inline_withdraw(call: CallbackQuery, state: FSMContext):
    register_user(call.from_user)
    await begin_withdraw(call.message, call.from_user.id, state)
    await call.answer()


@dp.message(WithdrawState.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").strip()
        )
    except InvalidOperation:
        await message.answer("Введи сумму цифрами.")
        return

    if not amount.is_finite() or amount <= 0:
        await message.answer("Укажи корректную сумму.")
        return

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"Минимальная сумма вывода — {fmt(MIN_WITHDRAW)}."
        )
        return

    current = get_balance(message.from_user.id)

    if amount > current:
        await message.answer(
            "❌ Недостаточно средств.\n\n"
            f"{user_money_text(message.from_user.id)}"
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawState.details)

    await message.answer(
        "💳 Напиши реквизиты для получения выплаты."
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
                "Недостаточно средств. Проверь баланс и начни заново."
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
        f"{user_money_text(uid)}\n\n"
        "Администратор проверит заявку."
    )

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username else "Нет username"
    )

    admin_text = (
        f"💸 <b>ЗАЯВКА НА ВЫВОД №{withdrawal_id}</b>\n\n"
        f"👤 {html.escape(message.from_user.full_name)}\n"
        f"Username: {html.escape(username)}\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"💰 Сумма: {fmt(amount)}\n"
        f"💳 Реквизиты: <code>{html.escape(details)}</code>\n\n"
        f"{user_money_text(uid)}"
    )

    try:
        await bot.send_message(
            ADMIN_ID,
            admin_text,
            reply_markup=withdrawal_keyboard(withdrawal_id)
        )
    except Exception as e:
        print("Ошибка отправки заявки на вывод:", e)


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

    try:
        withdrawal_id = int(parts[2])
    except (ValueError, IndexError):
        await call.answer("Неверный номер заявки.", show_alert=True)
        return

    paid = parts[1] == "paid"

    with db() as con:
        withdrawal = con.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdrawal_id,)
        ).fetchone()

        if not withdrawal:
            await call.answer("Заявка не найдена.", show_alert=True)
            return

        if withdrawal["status"] != "pending":
            await call.answer(
                "Заявка уже обработана.",
                show_alert=True
            )
            return

        uid = withdrawal["user_id"]
        amount = Decimal(withdrawal["amount"])

        if paid:
            cur = con.execute("""
                UPDATE withdrawals
                SET status='paid'
                WHERE id=? AND status='pending'
            """, (withdrawal_id,))

            if cur.rowcount != 1:
                await call.answer("Заявка уже обработана.", show_alert=True)
                return

            user = con.execute(
                "SELECT paid FROM users WHERE user_id=?",
                (uid,)
            ).fetchone()

            old_paid = Decimal(user["paid"] or "0")
            new_paid = old_paid + amount

            con.execute(
                "UPDATE users SET paid=? WHERE user_id=?",
                (str(new_paid), uid)
            )

            status_text = "✅ ВЫПЛАЧЕНО"

            user_text = (
                f"🎉 Выплата по заявке №{withdrawal_id} выполнена!\n\n"
                f"Получено: {fmt(amount)}\n"
                f"{user_money_text(uid)}"
            )

        else:
            cur = con.execute("""
                UPDATE withdrawals
                SET status='rejected'
                WHERE id=? AND status='pending'
            """, (withdrawal_id,))

            if cur.rowcount != 1:
                await call.answer("Заявка уже обработана.", show_alert=True)
                return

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
                f"Возврат заявки на вывод №{withdrawal_id}",
                datetime.now().isoformat()
            ))

            status_text = "❌ ОТКЛОНЕНО"

            user_text = (
                f"❌ Заявка на вывод №{withdrawal_id} отклонена.\n\n"
                f"Возвращено: {fmt(amount)}\n"
                f"{user_money_text(uid)}"
            )

    try:
        await call.message.edit_text(
            call.message.text + f"\n\n<b>{status_text}</b>",
            reply_markup=None
        )
    except Exception as e:
        print("Не удалось обновить сообщение администратору:", e)

    try:
        await bot.send_message(uid, user_text)
    except Exception as e:
        print("Не удалось уведомить пользователя:", e)

    await call.answer("Готово!")


# ============== РУЧНОЕ НАЧИСЛЕНИЕ ==============

@dp.message(Command("addmoney"))
async def admin_add_money(message: Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("Нет доступа.")
        return

    parts = (message.text or "").split()

    if len(parts) != 3:
        await message.answer(
            "Используй:\n"
            "<code>/addmoney ID СУММА</code>\n\n"
            "Пример:\n"
            "<code>/addmoney 123456789 10</code>"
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

    new_balance = add_money(
        uid,
        amount,
        "Ручное начисление администратора"
    )

    if new_balance is None:
        await message.answer(
            "Пользователь не найден. Он должен хотя бы раз запустить бота."
        )
        return

    await message.answer(
        f"✅ Начислено: {fmt(amount)}\n"
        f"Пользователь: <code>{uid}</code>\n"
        f"Новый баланс: {fmt(new_balance)}"
    )

    try:
        await bot.send_message(
            uid,
            "💰 Администратор начислил тебе деньги!\n\n"
            f"Начислено: {fmt(amount)}\n"
            f"{user_money_text(uid)}"
        )
    except Exception as e:
        print("Ошибка уведомления пользователя:", e)


# ============== ОТМЕНА ДЕЙСТВИЙ ==============

@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    data = await state.get_data()

    # Если администратор отменил проверку,
    # возвращаем заявку в очередь ожидания.
    if message.from_user.id == ADMIN_ID and data.get("app_id"):
        app_id = data["app_id"]

        with db() as con:
            con.execute("""
                UPDATE applications
                SET status='pending'
                WHERE id=? AND status='reviewing'
            """, (app_id,))

    await state.clear()
    await message.answer("Действие отменено.")


# ============== КОМАНДЫ БОТА ==============

async def main():
    init_db()

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="submit", description="Подать заявку"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Реферальная ссылка"),
        BotCommand(command="withdraw", description="Вывести деньги"),
        BotCommand(command="cancel", description="Отменить действие"),
        BotCommand(command="addmoney", description="Начисление (админ)")
    ])

    print("Lollypop VPN запущен!")

    await dp.start_polling(
        bot,
        allowed_updates=[
            "message",
            "callback_query",
            "chat_member"
        ]
    )


# ============== ЗАПУСК ==============

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN в переменных окружения Railway!"
        )

    asyncio.run(main())
    
