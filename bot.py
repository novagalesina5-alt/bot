
import asyncio
import os
import sqlite3
import html
import re

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State


# ================= НАСТРОЙКИ =================

TOKEN = os.getenv("BOT_TOKEN", "").strip()

ADMIN_ID = 9191856085
GROUP_ID = "@lollypopvpn"

DB_PATH = os.getenv("DB_PATH", "bot.db")

MIN_VIEWS = 10000
MIN_WITHDRAW = Decimal("30.00")

RATES = {
    "vpn": Decimal("5.00"),
    "ai": Decimal("3.00"),
    "clips": Decimal("2.00"),
}

CATEGORY_NAMES = {
    "vpn": "VPN",
    "ai": "ИИ-контент",
    "clips": "Нарезки",
}

bot = Bot(
    token=TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher()


# ================= СОСТОЯНИЯ =================

class ApplicationState(StatesGroup):
    url = State()
    views = State()
    proof = State()


class ReviewState(StatesGroup):
    comment = State()


class WithdrawState(StatesGroup):
    amount = State()
    details = State()


# ================= БАЗА ДАННЫХ =================

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                full_name TEXT DEFAULT '',
                balance TEXT DEFAULT '0',
                paid TEXT DEFAULT '0',
                referrer INTEGER DEFAULT NULL,
                created_at TEXT DEFAULT ''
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
                proof_file_id TEXT DEFAULT '',
                proof_type TEXT DEFAULT '',
                created_at TEXT DEFAULT ''
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount TEXT NOT NULL,
                details TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT ''
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at TEXT DEFAULT ''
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


# ================= ПОЛЬЗОВАТЕЛИ =================

def register_user(user, referrer=None):
    uid = user.id

    with db() as con:
        existing = con.execute(
            "SELECT user_id FROM users WHERE user_id = ?",
            (uid,)
        ).fetchone()

        if existing:
            con.execute("""
                UPDATE users
                SET username = ?, full_name = ?
                WHERE user_id = ?
            """, (
                user.username or "",
                user.full_name or "",
                uid
            ))
            return

        if referrer == uid:
            referrer = None

        con.execute("""
            INSERT INTO users (
                user_id, username, full_name,
                balance, paid, referrer, created_at
            )
            VALUES (?, ?, ?, '0', '0', ?, ?)
        """, (
            uid,
            user.username or "",
            user.full_name or "",
            referrer,
            datetime.now(timezone.utc).isoformat()
        ))

        if referrer:
            con.execute("""
                INSERT OR IGNORE INTO referral_joins
                (joined_user_id, referrer_id)
                VALUES (?, ?)
            """, (uid, referrer))


def get_user(uid):
    with db() as con:
        return con.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (uid,)
        ).fetchone()


def get_balance(uid):
    user = get_user(uid)
    if not user:
        return Decimal("0")
    return Decimal(user["balance"])


def get_paid(uid):
    user = get_user(uid)
    if not user:
        return Decimal("0")
    return Decimal(user["paid"])


def money(value):
    return f"${Decimal(str(value)):,.2f}"


def user_money_text(uid):
    return (
        f"💰 Баланс: <b>{money(get_balance(uid))}</b>\n"
        f"💸 Выплачено: <b>{money(get_paid(uid))}</b>"
    )


def add_money(uid, amount, description):
    amount = Decimal(str(amount))

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id = ?",
            (uid,)
        ).fetchone()

        if not user:
            return None

        new_balance = Decimal(user["balance"]) + amount

        con.execute(
            "UPDATE users SET balance = ? WHERE user_id = ?",
            (str(new_balance), uid)
        )

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            uid,
            str(amount),
            description,
            datetime.now(timezone.utc).isoformat()
        ))

        return new_balance


# ================= СТАТИСТИКА =================

def application_stats(uid):
    with db() as con:
        rows = con.execute("""
            SELECT status, COUNT(*) AS total
            FROM applications
            WHERE user_id = ?
            GROUP BY status
        """, (uid,)).fetchall()

    stats = {row["status"]: row["total"] for row in rows}

    return {
        "total": sum(stats.values()),
        "pending": stats.get("pending", 0),
        "reviewing": stats.get("reviewing", 0),
        "rejected": stats.get("rejected", 0),
        "approved": stats.get("approved", 0),
    }


# ================= КЛАВИАТУРЫ =================

def main_inline_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="💰 Мой баланс",
                callback_data="menu_balance"
            )
        ],
        [
            InlineKeyboardButton(
                text="📤 Подать заявку",
                callback_data="menu_submit"
            )
        ],
        [
            InlineKeyboardButton(
                text="📊 Мои заявки",
                callback_data="menu_applications"
            )
        ],
        [
            InlineKeyboardButton(
                text="🔗 Реферальная ссылка",
                callback_data="menu_ref"
            )
        ],
        [
            InlineKeyboardButton(
                text="💸 Вывод средств",
                callback_data="menu_withdraw"
            )
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="menu_home"
            )
        ]
    ])


def categories_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📱 VPN — $5 / 10 000",
                callback_data="category_vpn"
            )
        ],
        [
            InlineKeyboardButton(
                text="🤖 ИИ — $3 / 10 000",
                callback_data="category_ai"
            )
        ],
        [
            InlineKeyboardButton(
                text="🎬 Нарезки — $2 / 10 000",
                callback_data="category_clips"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="menu_home"
            )
        ]
    ])


def application_keyboard(app_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Одобрить",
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


def admin_only(uid):
    return uid == ADMIN_ID


# ================= ВСПОМОГАТЕЛЬНОЕ =================

def valid_url(value):
    return bool(re.match(r"^https?://\S+$", value.strip(), re.I))


def format_date(value):
    return value.replace("T", " ")[:16] if value else "—"
        
# ================= ГЛАВНОЕ МЕНЮ =================

def dashboard_text(uid):
    stats = application_stats(uid)

    return (
        "👋 Добро пожаловать в Lollypop VPN!\n\n"
        f"{user_money_text(uid)}\n\n"
        f"📊 Всего заявок: {stats['total']}\n"
        f"🕓 На рассмотрении: {stats['reviewing']}\n"
        f"⏳ Ждут проверки: {stats['pending']}\n"
        f"❌ Отклонено: {stats['rejected']}\n"
        f"✅ Оплачено: {stats['approved']}"
    )


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    referrer = None
    args = (message.text or "").split(maxsplit=1)

    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            referrer = int(args[1][4:])
        except ValueError:
            referrer = None

    register_user(message.from_user, referrer)

    await message.answer(
        dashboard_text(message.from_user.id),
        reply_markup=main_inline_keyboard()
    )


@dp.callback_query(F.data == "menu_home")
async def menu_home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    register_user(call.from_user)

    await call.message.edit_text(
        dashboard_text(call.from_user.id),
        reply_markup=main_inline_keyboard()
    )
    await call.answer()


# ================= БАЛАНС =================

@dp.callback_query(F.data == "menu_balance")
async def menu_balance(call: CallbackQuery):
    uid = call.from_user.id
    register_user(call.from_user)

    with db() as con:
        transactions = con.execute("""
            SELECT amount, description, created_at
            FROM transactions
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 10
        """, (uid,)).fetchall()

    text = (
        "💰 <b>МОЙ БАЛАНС</b>\n\n"
        f"{user_money_text(uid)}\n\n"
        "📜 <b>Последние операции:</b>\n"
    )

    if transactions:
        for item in transactions:
            amount = Decimal(item["amount"])
            sign = "+" if amount >= 0 else ""
            text += (
                f"\n{sign}{money(amount)} — "
                f"{html.escape(item['description'])}\n"
                f"<i>{format_date(item['created_at'])}</i>\n"
            )
    else:
        text += "\nПока операций нет."

    await call.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )
    await call.answer()


# ================= МОИ ЗАЯВКИ =================

@dp.callback_query(F.data == "menu_applications")
async def menu_applications(call: CallbackQuery):
    uid = call.from_user.id
    register_user(call.from_user)

    with db() as con:
        applications = con.execute("""
            SELECT *
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 15
        """, (uid,)).fetchall()

    stats = application_stats(uid)

    text = (
        "📊 <b>МОИ ЗАЯВКИ</b>\n\n"
        f"{user_money_text(uid)}\n\n"
        f"Всего: {stats['total']}\n"
        f"🕓 На рассмотрении: {stats['reviewing']}\n"
        f"⏳ Ждут проверки: {stats['pending']}\n"
        f"❌ Отклонено: {stats['rejected']}\n"
        f"✅ Оплачено: {stats['approved']}\n\n"
        "<b>Последние заявки:</b>\n"
    )

    status_names = {
        "pending": "⏳ Ждёт проверки",
        "reviewing": "🕓 На рассмотрении",
        "approved": "✅ Оплачена",
        "rejected": "❌ Отклонена"
    }

    if applications:
        for app in applications:
            text += (
                f"\n<b>Заявка #{app['id']}</b>\n"
                f"Категория: {CATEGORY_NAMES.get(app['category'], app['category'])}\n"
                f"Просмотры: {app['views']:,}\n"
                f"Статус: {status_names.get(app['status'], app['status'])}\n"
                f"Начисление: {money(app['reward'])}\n"
            )

            if app["comment"]:
                text += f"Комментарий: {html.escape(app['comment'])}\n"
    else:
        text += "\nУ тебя пока нет заявок."

    await call.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )
    await call.answer()


# ================= РЕФЕРАЛЬНАЯ СИСТЕМА =================

async def get_ref_link(user_id):
    with db() as con:
        old = con.execute("""
            SELECT link FROM referral_links
            WHERE owner_id = ?
        """, (user_id,)).fetchone()

    if old:
        return old["link"]

    invite = await bot.create_chat_invite_link(
        chat_id=GROUP_ID,
        name=f"ref-{user_id}",
        creates_join_request=False
    )

    with db() as con:
        con.execute("""
            INSERT OR REPLACE INTO referral_links
            (link, owner_id)
            VALUES (?, ?)
        """, (invite.invite_link, user_id))

    return invite.invite_link


async def referral_text(user_id):
    link = await get_ref_link(user_id)

    with db() as con:
        count = con.execute("""
            SELECT COUNT(*) AS total
            FROM referral_joins
            WHERE referrer_id = ?
        """, (user_id,)).fetchone()["total"]

    return (
        "🔗 <b>РЕФЕРАЛЬНАЯ ССЫЛКА</b>\n\n"
        f"{user_money_text(user_id)}\n\n"
        f"👥 Приглашено участников: <b>{count}</b>\n\n"
        "Твоя личная ссылка:\n"
        f"<code>{html.escape(link)}</code>\n\n"
        "Отправляй ссылку друзьям. Когда они вступят в группу по ней, "
        "они появятся в твоей статистике."
    )


@dp.callback_query(F.data == "menu_ref")
async def menu_ref(call: CallbackQuery):
    register_user(call.from_user)

    try:
        text = await referral_text(call.from_user.id)
    except Exception:
        text = (
            "🔗 <b>РЕФЕРАЛЬНАЯ СИСТЕМА</b>\n\n"
            f"{user_money_text(call.from_user.id)}\n\n"
            "Не удалось создать ссылку. Проверь, что бот является "
            "администратором группы @lollypopvpn."
        )

    await call.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )
    await call.answer()


@dp.chat_member()
async def track_referral(event):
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

    user = event.new_chat_member.user

    if user.is_bot or not event.invite_link:
        return

    link = event.invite_link.invite_link

    with db() as con:
        ref = con.execute("""
            SELECT owner_id FROM referral_links
            WHERE link = ?
        """, (link,)).fetchone()

        if not ref:
            return

        referrer_id = ref["owner_id"]

        if referrer_id == user.id:
            return

        con.execute("""
            INSERT OR IGNORE INTO users
            (user_id, username, full_name, balance, paid, created_at)
            VALUES (?, ?, ?, '0', '0', ?)
        """, (
            user.id,
            user.username or "",
            user.full_name or "",
            datetime.now(timezone.utc).isoformat()
        ))

        con.execute("""
            INSERT OR IGNORE INTO referral_joins
            (joined_user_id, referrer_id)
            VALUES (?, ?)
        """, (user.id, referrer_id))


# ================= ПОДАЧА ЗАЯВКИ =================

@dp.callback_query(F.data == "menu_submit")
async def menu_submit(call: CallbackQuery, state: FSMContext):
    await state.clear()
    register_user(call.from_user)

    text = (
        "📤 <b>ПОДАТЬ ЗАЯВКУ</b>\n\n"
        f"{user_money_text(call.from_user.id)}\n\n"
        "Выбери категорию контента:\n\n"
        "📱 VPN — $5 за 10 000 просмотров\n"
        "🤖 ИИ-контент — $3 за 10 000 просмотров\n"
        "🎬 Нарезки — $2 за 10 000 просмотров\n\n"
        "Минимум для заявки — 10 000 просмотров."
    )

    await call.message.edit_text(
        text,
        reply_markup=categories_keyboard()
    )
    await call.answer()


@dp.callback_query(F.data.startswith("category_"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.replace("category_", "")

    if category not in RATES:
        await call.answer("Неизвестная категория", show_alert=True)
        return

    await state.clear()
    await state.update_data(category=category)
    await state.set_state(ApplicationState.url)

    await call.message.edit_text(
        f"📤 <b>ЗАЯВКА: {CATEGORY_NAMES[category]}</b>\n\n"
        f"{user_money_text(call.from_user.id)}\n\n"
        "Отправь ссылку на публикацию.\n"
        "Ссылка должна начинаться с http:// или https://",
        reply_markup=back_keyboard()
    )
    await call.answer()


@dp.message(ApplicationState.url)
async def application_url(message: Message, state: FSMContext):
    url = (message.text or "").strip()

    if not valid_url(url):
        await message.answer(
            "❌ Отправь корректную ссылку, начинающуюся с http:// или https://."
        )
        return

    await state.update_data(url=url)
    await state.set_state(ApplicationState.views)

    await message.answer(
        "🔢 Теперь отправь количество просмотров.\n\n"
        "Минимум — 10 000."
    )


@dp.message(ApplicationState.views)
async def application_views(message: Message, state: FSMContext):
    value = (message.text or "").replace(" ", "").replace(",", "")

    if not value.isdigit():
        await message.answer("❌ Отправь количество просмотров числом.")
        return

    views = int(value)

    if views < MIN_VIEWS:
        await message.answer(
            f"❌ Минимум для заявки — {MIN_VIEWS:,} просмотров."
        )
        return

    await state.update_data(views=views)
    await state.set_state(ApplicationState.proof)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Пропустить",
                callback_data="proof_skip"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Отмена",
                callback_data="cancel_application"
            )
        ]
    ])

    await message.answer(
        "📎 Пришли подтверждение просмотров: скриншот, видео или документ.\n\n"
        "Если подтверждения нет, можешь пропустить этот шаг.",
        reply_markup=keyboard
    )


async def save_application(message: Message, state: FSMContext):
    data = await state.get_data()

    category = data["category"]
    url = data["url"]
    views = data["views"]
    proof_file_id = data.get("proof_file_id", "")
    proof_type = data.get("proof_type", "")

    with db() as con:
        cur = con.execute("""
            INSERT INTO applications (
                user_id, category, url, views,
                status, reward, comment,
                proof_file_id, proof_type, created_at
            )
            VALUES (?, ?, ?, ?, 'pending', '0', '', ?, ?, ?)
        """, (
            message.from_user.id,
            category,
            url,
            views,
            proof_file_id,
            proof_type,
            datetime.now(timezone.utc).isoformat()
        ))

        app_id = cur.lastrowid

    await state.clear()

    await message.answer(
        "✅ <b>Заявка отправлена!</b>\n\n"
        f"Номер: #{app_id}\n"
        f"Категория: {CATEGORY_NAMES[category]}\n"
        f"Просмотры: {views:,}\n\n"
        "Администратор проверит заявку в течение 7 дней.\n\n"
        f"{user_money_text(message.from_user.id)}"
    )

    user = message.from_user
    username = f"@{user.username}" if user.username else "Нет username"

    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА #{app_id}</b>\n\n"
        f"👤 Пользователь: {html.escape(user.full_name)}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"Username: {html.escape(username)}\n"
        f"Категория: {CATEGORY_NAMES[category]}\n"
        f"Просмотры: {views:,}\n"
        f"Ссылка: {html.escape(url)}\n"
        f"Расчётная сумма: {money(RATES[category] * views / MIN_VIEWS)}\n\n"
        f"{user_money_text(user.id)}"
    )

    await bot.send_message(
        ADMIN_ID,
        admin_text,
        reply_markup=application_keyboard(app_id)
    )

    if proof_file_id:
        try:
            if proof_type == "photo":
                await bot.send_photo(ADMIN_ID, proof_file_id)
            elif proof_type == "video":
                await bot.send_video(ADMIN_ID, proof_file_id)
            elif proof_type == "document":
                await bot.send_document(ADMIN_ID, proof_file_id)
        except Exception:
            pass


@dp.callback_query(F.data == "proof_skip")
async def proof_skip(call: CallbackQuery, state: FSMContext):
    if await state.get_state() != ApplicationState.proof.state:
        await call.answer("Нет активной заявки.", show_alert=True)
        return

    await call.answer()
    await call.message.edit_reply_markup(reply_markup=None)

    data = await state.get_data()
    category = data["category"]
    url = data["url"]
    views = data["views"]

    with db() as con:
        cur = con.execute("""
            INSERT INTO applications (
                user_id, category, url, views,
                status, reward, comment, created_at
            )
            VALUES (?, ?, ?, ?, 'pending', '0', '', ?)
        """, (
            call.from_user.id,
            category,
            url,
            views,
            datetime.now(timezone.utc).isoformat()
        ))
        app_id = cur.lastrowid

    await state.clear()

    await call.message.answer(
        "✅ <b>Заявка отправлена!</b>\n\n"
        f"Номер: #{app_id}\n"
        f"Категория: {CATEGORY_NAMES[category]}\n"
        f"Просмотры: {views:,}\n\n"
        "Администратор проверит заявку в течение 7 дней.\n\n"
        f"{user_money_text(call.from_user.id)}"
    )

    user = call.from_user
    username = f"@{user.username}" if user.username else "Нет username"

    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА #{app_id}</b>\n\n"
        f"👤 Пользователь: {html.escape(user.full_name)}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"Username: {html.escape(username)}\n"
        f"Категория: {CATEGORY_NAMES[category]}\n"
        f"Просмотры: {views:,}\n"
        f"Ссылка: {html.escape(url)}\n"
        f"Расчётная сумма: {money(RATES[category] * views / MIN_VIEWS)}\n\n"
        f"{user_money_text(user.id)}"
    )

    await bot.send_message(
        ADMIN_ID,
        admin_text,
        reply_markup=application_keyboard(app_id)
    )


@dp.message(ApplicationState.proof, F.photo)
async def application_proof_photo(message: Message, state: FSMContext):
    await state.update_data(
        proof_file_id=message.photo[-1].file_id,
        proof_type="photo"
    )
    await save_application(message, state)


@dp.message(ApplicationState.proof, F.video)
async def application_proof_video(message: Message, state: FSMContext):
    await state.update_data(
        proof_file_id=message.video.file_id,
        proof_type="video"
    )
    await save_application(message, state)


@dp.message(ApplicationState.proof, F.document)
async def application_proof_document(message: Message, state: FSMContext):
    await state.update_data(
        proof_file_id=message.document.file_id,
        proof_type="document"
    )
    await save_application(message, state)


@dp.callback_query(F.data == "cancel_application")
async def cancel_application(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(
        "❌ Подача заявки отменена.",
        reply_markup=back_keyboard()
    )
    await call.answer()


# ================= ПРОВЕРКА ЗАЯВОК АДМИНИСТРАТОРОМ =================

@dp.callback_query(F.data.startswith("accept_"))
@dp.callback_query(F.data.startswith("reject_"))
async def review_application_start(call: CallbackQuery, state: FSMContext):
    if not admin_only(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    action, app_id_text = call.data.split("_", 1)

    try:
        app_id = int(app_id_text)
    except ValueError:
        await call.answer("Некорректная заявка.", show_alert=True)
        return

    with db() as con:
        cur = con.execute("""
            UPDATE applications
            SET status = 'reviewing'
            WHERE id = ? AND status = 'pending'
        """, (app_id,))

        if cur.rowcount == 0:
            await call.answer(
                "Заявка уже обработана или не найдена.",
                show_alert=True
            )
            return

    await state.clear()
    await state.update_data(
        app_id=app_id,
        decision=action
    )
    await state.set_state(ReviewState.comment)

    await call.message.answer(
        f"📝 Заявка #{app_id} взята на проверку.\n\n"
        "Отправь комментарий пользователю.\n"
        "Если комментарий не нужен, отправь символ -."
    )
    await call.answer()


@dp.message(ReviewState.comment)
async def finish_review(message: Message, state: FSMContext):
    if not admin_only(message.from_user.id):
        return

    data = await state.get_data()
    app_id = data["app_id"]
    decision = data["decision"]

    comment = (message.text or "").strip()
    if comment == "-":
        comment = ""

    with db() as con:
        app = con.execute("""
            SELECT * FROM applications
            WHERE id = ? AND status = 'reviewing'
        """, (app_id,)).fetchone()

        if not app:
            await state.clear()
            await message.answer("Заявка не найдена или уже обработана.")
            return

        uid = app["user_id"]

        if decision == "accept":
            reward = (
                RATES[app["category"]]
                * Decimal(app["views"])
                / Decimal(MIN_VIEWS)
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            user = con.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (uid,)
            ).fetchone()

            if not user:
                await state.clear()
                await message.answer("Пользователь не найден.")
                return

            new_balance = Decimal(user["balance"]) + reward

            con.execute("""
                UPDATE applications
                SET status = 'approved', reward = ?, comment = ?
                WHERE id = ? AND status = 'reviewing'
            """, (str(reward), comment, app_id))

            con.execute("""
                UPDATE users SET balance = ?
                WHERE user_id = ?
            """, (str(new_balance), uid))

            con.execute("""
                INSERT INTO transactions
                (user_id, amount, description, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                uid,
                str(reward),
                f"Оплата заявки #{app_id}",
                datetime.now(timezone.utc).isoformat()
            ))

            result = (
                "✅ <b>Заявка одобрена!</b>\n\n"
                f"Начислено: <b>{money(reward)}</b>"
            )

        else:
            con.execute("""
                UPDATE applications
                SET status = 'rejected', comment = ?
                WHERE id = ? AND status = 'reviewing'
            """, (comment, app_id))

            result = "❌ <b>Заявка отклонена.</b>"

    await state.clear()

    notification = (
        f"{result}\n\n"
        f"Заявка: #{app_id}\n"
    )

    if comment:
        notification += f"Комментарий: {html.escape(comment)}\n"

    notification += f"\n{user_money_text(uid)}"

    try:
        await bot.send_message(uid, notification)
    except Exception:
        await message.answer(
            "Решение сохранено, но уведомление пользователю отправить не удалось."
        )
    else:
        await message.answer(
            f"Готово. Заявка #{app_id} обработана, уведомление отправлено."
    )

# ================= ВЫВОД СРЕДСТВ =================

async def show_withdraw_info(message, uid):
    text = (
        "💸 <b>ВЫВОД СРЕДСТВ</b>\n\n"
        f"{user_money_text(uid)}\n\n"
        f"Минимальная сумма вывода: <b>{money(MIN_WITHDRAW)}</b>\n\n"
        "Нажми кнопку ниже, чтобы создать заявку на вывод."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="💸 Создать заявку на вывод",
                callback_data="start_withdraw"
            )
        ],
        [
            InlineKeyboardButton(
                text="📜 История выводов",
                callback_data="withdraw_history"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="menu_home"
            )
        ]
    ])

    await message.edit_text(text, reply_markup=keyboard)


@dp.callback_query(F.data == "menu_withdraw")
async def menu_withdraw(call: CallbackQuery):
    register_user(call.from_user)
    await show_withdraw_info(call.message, call.from_user.id)
    await call.answer()


@dp.callback_query(F.data == "start_withdraw")
async def start_withdraw(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    current = get_balance(uid)

    if current < MIN_WITHDRAW:
        await call.answer(
            f"Минимальный вывод — {money(MIN_WITHDRAW)}. "
            f"Твой баланс — {money(current)}.",
            show_alert=True
        )
        return

    await state.clear()
    await state.set_state(WithdrawState.amount)

    await call.message.answer(
        "💸 <b>Создание заявки на вывод</b>\n\n"
        f"{user_money_text(uid)}\n\n"
        f"Минимальная сумма: {money(MIN_WITHDRAW)}\n\n"
        "Отправь сумму, которую хочешь вывести."
    )
    await call.answer()


@dp.message(Command("withdraw"))
async def withdraw_command(message: Message, state: FSMContext):
    register_user(message.from_user)
    current = get_balance(message.from_user.id)

    if current < MIN_WITHDRAW:
        await message.answer(
            f"Минимальная сумма вывода — {money(MIN_WITHDRAW)}.\n\n"
            f"{user_money_text(message.from_user.id)}"
        )
        return

    await state.clear()
    await state.set_state(WithdrawState.amount)

    await message.answer(
        "💸 <b>Создание заявки на вывод</b>\n\n"
        f"{user_money_text(message.from_user.id)}\n\n"
        f"Минимальная сумма: {money(MIN_WITHDRAW)}\n\n"
        "Отправь сумму, которую хочешь вывести."
    )


@dp.message(WithdrawState.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").replace("$", "").strip()
        )
    except InvalidOperation:
        await message.answer("❌ Введи корректную сумму, например 30 или 35.50.")
        return

    if not amount.is_finite() or amount <= 0:
        await message.answer("❌ Сумма должна быть больше нуля.")
        return

    if amount < MIN_WITHDRAW:
        await message.answer(
            f"❌ Минимальная сумма вывода — {money(MIN_WITHDRAW)}."
        )
        return

    if amount > get_balance(message.from_user.id):
        await message.answer(
            "❌ На балансе недостаточно средств.\n\n"
            f"{user_money_text(message.from_user.id)}"
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(WithdrawState.details)

    await message.answer(
        f"Сумма вывода: <b>{money(amount)}</b>\n\n"
        "Теперь отправь реквизиты для получения выплаты.\n"
        "Например: номер карты или данные платёжного кошелька."
    )


@dp.message(WithdrawState.details)
async def withdraw_details(message: Message, state: FSMContext):
    details = (message.text or "").strip()

    if len(details) < 4:
        await message.answer("❌ Отправь корректные платёжные реквизиты.")
        return

    data = await state.get_data()
    amount = Decimal(data["amount"])
    uid = message.from_user.id

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE user_id = ?",
            (uid,)
        ).fetchone()

        if not user or Decimal(user["balance"]) < amount:
            await state.clear()
            await message.answer(
                "❌ Недостаточно средств для создания заявки."
            )
            return

        new_balance = Decimal(user["balance"]) - amount

        con.execute("""
            UPDATE users SET balance = ?
            WHERE user_id = ?
        """, (str(new_balance), uid))

        cur = con.execute("""
            INSERT INTO withdrawals
            (user_id, amount, details, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
        """, (
            uid,
            str(amount),
            details,
            datetime.now(timezone.utc).isoformat()
        ))

        withdrawal_id = cur.lastrowid

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            uid,
            str(-amount),
            f"Заявка на вывод #{withdrawal_id}",
            datetime.now(timezone.utc).isoformat()
        ))

    await state.clear()

    await message.answer(
        "✅ <b>Заявка на вывод создана!</b>\n\n"
        f"Номер: #{withdrawal_id}\n"
        f"Сумма: {money(amount)}\n"
        "Статус: ⏳ На рассмотрении\n\n"
        f"{user_money_text(uid)}"
    )

    user = message.from_user
    username = f"@{user.username}" if user.username else "Нет username"

    await bot.send_message(
        ADMIN_ID,
        (
            f"💸 <b>НОВАЯ ЗАЯВКА НА ВЫВОД #{withdrawal_id}</b>\n\n"
            f"Пользователь: {html.escape(user.full_name)}\n"
            f"ID: <code>{uid}</code>\n"
            f"Username: {html.escape(username)}\n"
            f"Сумма: <b>{money(amount)}</b>\n"
            f"Реквизиты: <code>{html.escape(details)}</code>\n\n"
            f"{user_money_text(uid)}"
        ),
        reply_markup=withdrawal_keyboard(withdrawal_id)
    )


# ================= ИСТОРИЯ ВЫВОДОВ =================

@dp.callback_query(F.data == "withdraw_history")
async def withdraw_history(call: CallbackQuery):
    uid = call.from_user.id

    with db() as con:
        rows = con.execute("""
            SELECT * FROM withdrawals
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 15
        """, (uid,)).fetchall()

    names = {
        "pending": "⏳ На рассмотрении",
        "paid": "✅ Выплачено",
        "rejected": "❌ Отклонено"
    }

    text = (
        "📜 <b>ИСТОРИЯ ВЫВОДОВ</b>\n\n"
        f"{user_money_text(uid)}\n\n"
    )

    if rows:
        for item in rows:
            text += (
                f"<b>Заявка #{item['id']}</b>\n"
                f"Сумма: {money(item['amount'])}\n"
                f"Статус: {names.get(item['status'], item['status'])}\n"
                f"Дата: {format_date(item['created_at'])}\n\n"
            )
    else:
        text += "Заявок на вывод пока нет."

    await call.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="menu_withdraw"
                )
            ]
        ])
    )
    await call.answer()


# ================= ОБРАБОТКА ВЫПЛАТ АДМИНОМ =================

@dp.callback_query(F.data.startswith("withdraw_paid_"))
@dp.callback_query(F.data.startswith("withdraw_reject_"))
async def process_withdrawal(call: CallbackQuery):
    if not admin_only(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    parts = call.data.split("_")
    action = parts[1]
    try:
        withdrawal_id = int(parts[2])
    except (ValueError, IndexError):
        await call.answer("Некорректная заявка.", show_alert=True)
        return

    with db() as con:
        withdrawal = con.execute("""
            SELECT * FROM withdrawals
            WHERE id = ? AND status = 'pending'
        """, (withdrawal_id,)).fetchone()

        if not withdrawal:
            await call.answer(
                "Заявка уже обработана или не найдена.",
                show_alert=True
            )
            return

        uid = withdrawal["user_id"]
        amount = Decimal(withdrawal["amount"])

        if action == "paid":
            cur = con.execute("""
                UPDATE withdrawals
                SET status = 'paid'
                WHERE id = ? AND status = 'pending'
            """, (withdrawal_id,))

            if cur.rowcount == 0:
                await call.answer("Заявка уже обработана.", show_alert=True)
                return

            user = con.execute(
                "SELECT paid FROM users WHERE user_id = ?",
                (uid,)
            ).fetchone()

            if user:
                new_paid = Decimal(user["paid"]) + amount
                con.execute("""
                    UPDATE users SET paid = ?
                    WHERE user_id = ?
                """, (str(new_paid), uid))

            result = (
                "✅ <b>Выплата подтверждена!</b>\n\n"
                f"Сумма: {money(amount)}"
            )

            admin_result = f"Заявка #{withdrawal_id} отмечена как выплаченная."

        elif action == "reject":
            cur = con.execute("""
                UPDATE withdrawals
                SET status = 'rejected'
                WHERE id = ? AND status = 'pending'
            """, (withdrawal_id,))

            if cur.rowcount == 0:
                await call.answer("Заявка уже обработана.", show_alert=True)
                return

            user = con.execute(
                "SELECT balance FROM users WHERE user_id = ?",
                (uid,)
            ).fetchone()

            if user:
                new_balance = Decimal(user["balance"]) + amount

                con.execute("""
                    UPDATE users SET balance = ?
                    WHERE user_id = ?
                """, (str(new_balance), uid))

                con.execute("""
                    INSERT INTO transactions
                    (user_id, amount, description, created_at)
                    VALUES (?, ?, ?, ?)
                """, (
                    uid,
                    str(amount),
                    f"Возврат по отклонённой заявке #{withdrawal_id}",
                    datetime.now(timezone.utc).isoformat()
                ))

            result = (
                "❌ <b>Заявка на вывод отклонена.</b>\n\n"
                f"Сумма {money(amount)} возвращена на баланс."
            )

            admin_result = f"Заявка #{withdrawal_id} отклонена."

        else:
            await call.answer("Неизвестное действие.", show_alert=True)
            return

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer(admin_result)

    try:
        await bot.send_message(
            uid,
            f"{result}\n\n{user_money_text(uid)}"
        )
    except Exception:
        await call.message.answer(
            "Статус выплаты сохранён, но уведомление пользователю не отправлено."
        )


# ================= КОМАНДЫ АДМИНИСТРАТОРА =================

@dp.message(Command("addmoney"))
async def admin_add_money(message: Message):
    if not admin_only(message.from_user.id):
        return

    parts = (message.text or "").split()

    if len(parts) != 3:
        await message.answer(
            "Использование:\n"
            "<code>/addmoney USER_ID SUM</code>\n\n"
            "Пример: <code>/addmoney 123456789 10</code>"
        )
        return

    try:
        uid = int(parts[1])
        amount = Decimal(parts[2].replace(",", "."))
    except (ValueError, InvalidOperation):
        await message.answer("❌ Проверь ID и сумму.")
        return

    if not amount.is_finite() or amount <= 0:
        await message.answer("❌ Сумма должна быть больше нуля.")
        return

    new_balance = add_money(
        uid,
        amount,
        "Ручное начисление администратора"
    )

    if new_balance is None:
        await message.answer("❌ Пользователь не найден.")
        return

    await message.answer(
        "✅ Деньги начислены.\n\n"
        f"Пользователь: <code>{uid}</code>\n"
        f"Начислено: {money(amount)}\n"
        f"Новый баланс: {money(new_balance)}"
    )

    try:
        await bot.send_message(
            uid,
            "💰 <b>Тебе начислены средства!</b>\n\n"
            f"Начислено: {money(amount)}\n\n"
            f"{user_money_text(uid)}"
        )
    except Exception:
        await message.answer(
            "Не удалось отправить уведомление пользователю."
        )


@dp.message(Command("balance"))
async def balance_command(message: Message):
    uid = message.from_user.id

    if admin_only(uid):
        parts = (message.text or "").split()

        if len(parts) == 2:
            try:
                target = int(parts[1])
            except ValueError:
                await message.answer("Неверный ID пользователя.")
                return
        else:
            target = uid
    else:
        target = uid

    user = get_user(target)

    if not user:
        await message.answer("Пользователь не найден.")
        return

    stats = application_stats(target)

    await message.answer(
        "💰 <b>ИНФОРМАЦИЯ О БАЛАНСЕ</b>\n\n"
        f"ID: <code>{target}</code>\n"
        f"{user_money_text(target)}\n\n"
        f"Всего заявок: {stats['total']}\n"
        f"На рассмотрении: {stats['reviewing']}\n"
        f"Ждут проверки: {stats['pending']}\n"
        f"Отклонено: {stats['rejected']}\n"
        f"Оплачено: {stats['approved']}"
    )


@dp.message(Command("ref"))
async def ref_command(message: Message):
    register_user(message.from_user)

    try:
        text = await referral_text(message.from_user.id)
    except Exception:
        await message.answer(
            "Не удалось создать ссылку. Проверь права бота в группе."
        )
        return

    await message.answer(text)


# ================= ОТМЕНА ДЕЙСТВИЯ =================

@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    data = await state.get_data()

    if admin_only(message.from_user.id) and data.get("app_id"):
        with db() as con:
            con.execute("""
                UPDATE applications
                SET status = 'pending'
                WHERE id = ? AND status = 'reviewing'
            """, (data["app_id"],))

    await state.clear()

    await message.answer(
        "Действие отменено.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏠 Главное меню",
                    callback_data="menu_home"
                )
            ]
        ])
    )


# ================= ЗАПУСК БОТА =================

async def main():
    if not TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавь токен бота в переменные Railway."
        )

    init_db()

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Реферальная ссылка"),
        BotCommand(command="withdraw", description="Вывод средств"),
        BotCommand(command="cancel", description="Отменить действие"),
    ])

    print("Lollypop VPN bot started")

    await dp.start_polling(
        bot,
        allowed_updates=dp.resolve_used_update_types()
    )


if __name__ == "__main__":
    asyncio.run(main())
    
