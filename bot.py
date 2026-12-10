# =========================
# ЧАСТЬ 1 ИЗ 5 — ОСНОВА
# =========================

import asyncio
import os
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, ReplyKeyboardRemove
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "9191856085").split(",")
    if x.strip().isdigit()
}
CHANNEL_ID = os.getenv("CHANNEL_ID", "@lollypopvpn")
DB_PATH = os.getenv("DB_PATH", "bot.db")

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в переменных Railway")

RATES = {
    "vpn": Decimal("10"),
    "ai": Decimal("5"),
    "clips": Decimal("3"),
}

CATEGORY_NAMES = {
    "vpn": "🔐 VPN",
    "ai": "🤖 Контент об ИИ",
    "clips": "🎬 Нарезки",
}

PLATFORMS = {
    "tiktok": "TikTok",
    "youtube": "YouTube Shorts",
}

REF_REWARD = Decimal("1.00")
MIN_WITHDRAW = Decimal("30.00")

bot = Bot(
    BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()
router = Router()
dp.include_router(router)


# ---------- СОСТОЯНИЯ ----------

class UserStates(StatesGroup):
    category = State()
    platform = State()
    video_url = State()
    views = State()
    proof = State()
    withdraw_amount = State()
    withdraw_address = State()


class AdminStates(StatesGroup):
    accept_amount = State()
    accept_comment = State()
    reject_reason = State()
    withdraw_reject = State()
    balance_user = State()
    balance_amount = State()


# ---------- БАЗА ДАННЫХ ----------

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            username TEXT,
            balance REAL DEFAULT 0,
            paid REAL DEFAULT 0,
            joined TEXT
        );

        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            category TEXT,
            platform TEXT,
            video_url TEXT,
            views INTEGER,
            proof_file_id TEXT,
            proof_type TEXT,
            status TEXT DEFAULT 'pending',
            reward REAL DEFAULT 0,
            admin_comment TEXT DEFAULT '',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS withdrawals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount REAL,
            address TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount REAL,
            description TEXT,
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS referrals (
            user_id INTEGER PRIMARY KEY,
            referrer_id INTEGER,
            invite_link TEXT,
            rewarded INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        );
        """)


def money(value):
    return f"{Decimal(str(value)):.2f}".rstrip("0").rstrip(".")


def get_user(user_id):
    with db() as con:
        return con.execute(
            "SELECT * FROM users WHERE tg_id=?",
            (user_id,)
        ).fetchone()


def ensure_user(user):
    with db() as con:
        con.execute("""
            INSERT OR IGNORE INTO users
            (tg_id, username, balance, paid, joined)
            VALUES (?, ?, 0, 0, ?)
        """, (
            user.id,
            user.username or "",
            datetime.now().isoformat()
        ))
        con.execute(
            "UPDATE users SET username=? WHERE tg_id=?",
            (user.username or "", user.id)
        )


def add_transaction(user_id, amount, description):
    with db() as con:
        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            float(amount),
            description,
            datetime.now().isoformat()
        ))


def is_admin(user_id):
    return user_id in ADMIN_IDS


# ---------- КЛАВИАТУРЫ ----------

def inline(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_keyboard():
    return inline([
        [InlineKeyboardButton(text="📤 Отправить заявку", callback_data="submit")],
        [
            InlineKeyboardButton(text="💰 Баланс", callback_data="balance"),
            InlineKeyboardButton(text="📊 История", callback_data="history")
        ],
        [
            InlineKeyboardButton(text="👥 Рефералы", callback_data="ref"),
            InlineKeyboardButton(text="💳 Вывод", callback_data="withdraw")
        ],
        [InlineKeyboardButton(text="ℹ️ Помощь", callback_data="help")]
    ])


def back_menu():
    return inline([
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")]
    ])


def admin_keyboard():
    async def show_main_menu(user_id, message):
    user = get_user(user_id)

    with db() as con:
        total = con.execute(
            "SELECT COUNT(*) FROM videos WHERE user_id=?",
            (user_id,)
        ).fetchone()[0]

        pending = con.execute(
            "SELECT COUNT(*) FROM videos WHERE user_id=? AND status='pending'",
            (user_id,)
        ).fetchone()[0]

        approved = con.execute(
            "SELECT COUNT(*) FROM videos WHERE user_id=? AND status='approved'",
            (user_id,)
        ).fetchone()[0]

        rejected = con.execute(
            "SELECT COUNT(*) FROM videos WHERE user_id=? AND status='rejected'",
            (user_id,)
        ).fetchone()[0]

        referrals = con.execute(
            "SELECT COUNT(*) FROM referrals WHERE referrer_id=? AND active=1",
            (user_id,)
        ).fetchone()[0]

    text = (
        "🐣 <b>Добро пожаловать в lollypopvpn!</b>\n\n"
        "💰 Баланс: <b>" + money(user["balance"]) + " $</b>\n"
        "💸 Выплачено: <b>" + money(user["paid"]) + " $</b>\n\n"
        "📊 <b>Твоя статистика:</b>\n"
        f"📥 Всего заявок: <b>{total}</b>\n"
        f"⏳ На проверке: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>\n"
        f"👥 Рефералов: <b>{referrals}</b>\n\n"
        "👇 <b>Выбери нужный раздел:</b>"
    )

    await message.answer(text, reply_markup=main_keyboard())
    return inline([
        [
            InlineKeyboardButton(text="📊 Статистика", callback_data="adm_stats"),
            InlineKeyboardButton(text="👥 Пользователи", callback_data="adm_users")
        ],
        [InlineKeyboardButton(text="📥 Заявки", callback_data="adm_requests")],
        [InlineKeyboardButton(text="💳 Выводы", callback_data="adm_withdrawals")],
        [InlineKeyboardButton(text="➕ Изменить баланс", callback_data="adm_balance")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="menu")]
    ])


# ---------- ОБЩИЕ ФУНКЦИИ ----------

async def show_menu(target):
    text = (
        "🎬 <b>LollyPop VPN — заработок на видео</b>\n\n"
        "Отправляй ссылки на свои видео, прикладывай запись экрана "
        "со статистикой и получай вознаграждение после проверки.\n\n"
        "Выбери нужный раздел:"
    )
    if isinstance(target, CallbackQuery):
        await target.message.answer(text, reply_markup=main_keyboard())
        await target.answer()
    else:
        await target.answer(
            text,
            reply_markup=ReplyKeyboardRemove()
        )
        await target.answer(text, reply_markup=main_keyboard())


async def notify_admins(text, reply_markup=None):
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                text,
                reply_markup=reply_markup
            )
        except Exception:
            pass


def valid_views(value):
    try:
        n = int(value.strip().replace(" ", "").replace(",", ""))
    except (ValueError, AttributeError):
        return False

    if n < 10000 or n > 1000000:
        return False

    if n <= 50000:
        return n % 5000 == 0

    if n <= 100000:
        return n % 25000 == 0

    return n % 50000 == 0
    # =========================
# ЧАСТЬ 2 ИЗ 5 — ПОЛЬЗОВАТЕЛИ
# =========================

@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user)
    await show_main_menu(message.from_user.id, message)
    await state.clear()
    ensure_user(message.from_user)

    # Обработка приглашения по ссылке бота: /start ref123
    args = message.text.split(maxsplit=1)
    if len(args) > 1 and args[1].startswith("ref"):
        try:
            referrer_id = int(args[1][3:])
            if referrer_id != message.from_user.id:
                with db() as con:
                    exists = con.execute(
                        "SELECT 1 FROM referrals WHERE user_id=?",
                        (message.from_user.id,)
                    ).fetchone()
                    if not exists and get_user(referrer_id):
                        con.execute("""
                            INSERT INTO referrals
                            (user_id, referrer_id, rewarded, active)
                            VALUES (?, ?, 0, 1)
                        """, (message.from_user.id, referrer_id))
        except ValueError:
            pass

    await message.answer(
        "🐣 <b>Добро пожаловать в lollypopvpn !</b>\n\n"
        "Здесь ты можешь отправлять видео на проверку. "
        "и получать деньги за рефералы",
        reply_markup=main_keyboard()
    )


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user)
    await message.answer(
        "🏠 <b>Главное меню</b>",
        reply_markup=main_keyboard()
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_keyboard()
    )


@router.callback_query(F.data == "menu")
async def cb_menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(
        "🏠 <b>Главное меню</b>",
        reply_markup=main_keyboard()
    )
    await call.answer()


@router.callback_query(F.data == "help")
async def cb_help(call: CallbackQuery):
    await call.message.answer(
        "ℹ️ <b>Как это работает</b>\n\n"
        "1. Выбери категорию и платформу.\n"
        "2. Отправь ссылку на опубликованное видео.\n"
        "3. Напиши количество просмотров.\n"
        "4. Прикрепи запись экрана со статистикой видео.\n"
        "5. Дождись проверки администратором.\n\n"
        "После одобрения вознаграждение поступит на баланс.",
        reply_markup=back_menu()
    )
    await call.answer()


# ---------- НАЧАЛО ЗАЯВКИ ----------

@router.callback_query(F.data == "submit")
async def cb_submit(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(UserStates.category)

    await call.message.answer(
        "📂 <b>Выбери категорию видео:</b>",
        reply_markup=inline([
            [InlineKeyboardButton(
                text="🔐 VPN — 10 $",
                callback_data="cat_vpn"
            )],
            [InlineKeyboardButton(
                text="🤖 Контент об ИИ — 5 $",
                callback_data="cat_ai"
            )],
            [InlineKeyboardButton(
                text="🎬 Нарезки — 3 $",
                callback_data="cat_clips"
            )],
            [InlineKeyboardButton(
                text="❌ Отмена",
                callback_data="cancel_form"
            )]
        ])
    )
    await call.answer()


@router.callback_query(
    UserStates.category,
    F.data.startswith("cat_")
)
async def cb_category(call: CallbackQuery, state: FSMContext):
    category = call.data.replace("cat_", "")

    if category not in RATES:
        await call.answer("Неизвестная категория", show_alert=True)
        return

    await state.update_data(category=category)
    await state.set_state(UserStates.platform)

    await call.message.answer(
        "📱 <b>Выбери платформу:</b>",
        reply_markup=inline([
            [InlineKeyboardButton(
                text="TikTok",
                callback_data="platform_tiktok"
            )],
            [InlineKeyboardButton(
                text="YouTube Shorts",
                callback_data="platform_youtube"
            )],
            [InlineKeyboardButton(
                text="❌ Отмена",
                callback_data="cancel_form"
            )]
        ])
    )
    await call.answer()


@router.callback_query(
    UserStates.platform,
    F.data.startswith("platform_")
)
async def cb_platform(call: CallbackQuery, state: FSMContext):
    platform = call.data.replace("platform_", "")

    if platform not in PLATFORMS:
        await call.answer("Неизвестная платформа", show_alert=True)
        return

    await state.update_data(platform=platform)
    await state.set_state(UserStates.video_url)

    await call.message.answer(
        "🔗 <b>Отправь ссылку на опубликованное видео.</b>\n\n"
        "Отправь именно ссылку, а не название аккаунта.",
        reply_markup=inline([[
            InlineKeyboardButton(
                text="❌ Отмена",
                callback_data="cancel_form"
            )
        ]])
    )
    await call.answer()


@router.message(UserStates.video_url)
async def get_video_url(message: Message, state: FSMContext):
    url = (message.text or "").strip()

    if not (
        url.startswith("https://") or url.startswith("http://")
    ):
        await message.answer(
            "❌ Это не похоже на ссылку. Отправь ссылку, "
            "которая начинается с https://"
        )
        return

    await state.update_data(video_url=url)
    await state.set_state(UserStates.views)

    await message.answer(
        "👁 <b>Напиши количество просмотров цифрами.</b>\n\n"
        "Минимум — 10 000.\n"
        "От 10 000 до 50 000 — шаг 5 000.\n"
        "От 50 000 до 100 000 — шаг 25 000.\n"
        "От 100 000 до 1 000 000 — шаг 50 000.\n\n"
        "Например: <code>25000</code>"
    )


@router.message(UserStates.views)
async def get_views(message: Message, state: FSMContext):
    raw = (message.text or "").strip()

    if not valid_views(raw):
        await message.answer(
            "❌ Неверное количество просмотров.\n\n"
            "Минимум 10 000, максимум 1 000 000. "
            "Введи число с допустимым шагом."
        )
        return

    views = int(raw.replace(" ", "").replace(",", ""))
    await state.update_data(views=views)
    await state.set_state(UserStates.proof)

    await message.answer(
        "📹 <b>Теперь прикрепи запись экрана со статистикой видео.</b>\n\n"
        "Запись обязательна. На ней должна быть видна статистика "
        "именно этого видео.\n\n"
        "Отправь запись как видео или как файл."
    )


@router.message(UserStates.proof)
async def get_proof(message: Message, state: FSMContext):
    proof_file_id = None
    proof_type = None

    if message.video:
        proof_file_id = message.video.file_id
        proof_type = "video"
    elif message.document:
        proof_file_id = message.document.file_id
        proof_type = "document"

    if not proof_file_id:
        await message.answer(
            "❌ Нужно прикрепить запись экрана как видео "
            "или файл. Без неё заявка не отправляется."
        )
        return

    data = await state.get_data()
    user = message.from_user

    with db() as con:
        cur = con.execute("""
            INSERT INTO videos
            (user_id, username, category, platform, video_url,
             views, proof_file_id, proof_type, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """, (
            user.id,
            user.username or "",
            data["category"],
            data["platform"],
            data["video_url"],
            data["views"],
            proof_file_id,
            proof_type,
            datetime.now().isoformat()
        ))
        application_id = cur.lastrowid

    await state.clear()

    await message.answer(
        f"✅ <b>Заявка №{application_id} отправлена!</b>\n\n"
        f"Категория: {CATEGORY_NAMES[data['category']]}\n"
        f"Платформа: {PLATFORMS[data['platform']]}\n"
        f"Просмотры: {data['views']:,}\n\n"
        "Ожидай проверки администратора.",
        reply_markup=main_keyboard()
    )

    username = f"@{user.username}" if user.username else "нет username"
    admin_text = (
        f"📥 <b>НОВАЯ ЗАЯВКА №{application_id}</b>\n\n"
        f"👤 Пользователь: {username}\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"📂 Категория: {CATEGORY_NAMES[data['category']]}\n"
        f"📱 Платформа: {PLATFORMS[data['platform']]}\n"
        f"🔗 Ссылка: {data['video_url']}\n"
        f"👁 Просмотры: {data['views']:,}\n\n"
        "📹 Запись экрана со статистикой приложена следующим сообщением."
    )

    admin_buttons = inline([
        [
            InlineKeyboardButton(
                text="✅ Принять",
                callback_data=f"accept_{application_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"reject_{application_id}"
            )
        ]
    ])

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                admin_text,
                reply_markup=admin_buttons
            )
            if proof_type == "video":
                await bot.send_video(admin_id, proof_file_id)
            else:
                await bot.send_document(admin_id, proof_file_id)
        except Exception:
            pass


@router.callback_query(F.data == "cancel_form")
async def cancel_form(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(
        "❌ Заявка отменена.",
        reply_markup=main_keyboard()
    )
    await call.answer()
    # =========================
# ЧАСТЬ 3 ИЗ 5 — БАЛАНС И ВЫВОД
# =========================

@router.callback_query(F.data == "balance")
async def cb_balance(call: CallbackQuery):
    user = get_user(call.from_user.id)

    if not user:
        ensure_user(call.from_user)
        user = get_user(call.from_user.id)

    await call.message.answer(
        "💰 <b>Твой баланс</b>\n\n"
        f"Доступно: <b>{money(user['balance'])} $</b>\n"
        f"Уже выплачено: <b>{money(user['paid'])} $</b>\n\n"
        f"Минимальная сумма вывода: {money(MIN_WITHDRAW)} $",
        reply_markup=inline([
            [InlineKeyboardButton(
                text="💳 Вывести средства",
                callback_data="withdraw"
            )],
            [InlineKeyboardButton(
                text="📊 История операций",
                callback_data="history"
            )],
            [InlineKeyboardButton(
                text="🏠 Главное меню",
                callback_data="menu"
            )]
        ])
    )
    await call.answer()


@router.callback_query(F.data == "history")
async def cb_history(call: CallbackQuery):
    with db() as con:
        rows = con.execute("""
            SELECT amount, description, created_at
            FROM transactions
            WHERE user_id=?
            ORDER BY id DESC LIMIT 15
        """, (call.from_user.id,)).fetchall()

    if not rows:
        text = "📊 <b>История операций</b>\n\nПока операций нет."
    else:
        text = "📊 <b>Последние операции</b>\n\n"
        for row in rows:
            sign = "+" if row["amount"] >= 0 else ""
            date = row["created_at"][:10]
            text += (
                f"{date} — {sign}{money(row['amount'])} $\n"
                f"📝 {row['description']}\n\n"
            )

    await call.message.answer(text, reply_markup=back_menu())
    await call.answer()


# ---------- РЕФЕРАЛЫ ----------

@router.callback_query(F.data == "ref")
async def cb_ref(call: CallbackQuery):
    user_id = call.from_user.id

    try:
        invite = await bot.create_chat_invite_link(
            chat_id=CHANNEL_ID,
            name=f"ref_{user_id}"
        )
        link = invite.invite_link

        with db() as con:
            con.execute("""
                UPDATE referrals
                SET invite_link=?
                WHERE referrer_id=?
            """, (link, user_id))

        with db() as con:
            count = con.execute("""
                SELECT COUNT(*) FROM referrals
                WHERE referrer_id=? AND active=1
            """, (user_id,)).fetchone()[0]

        await call.message.answer(
            "👥 <b>Твоя реферальная ссылка на канал</b>\n\n"
            f"{link}\n\n"
            f"Активных приглашённых: <b>{count}</b>\n"
            f"Награда за вступление: <b>{money(REF_REWARD)} $</b>\n\n"
            "Ссылка работает для приглашения людей в канал.",
            reply_markup=inline([
                [InlineKeyboardButton(
                    text="🏠 Главное меню",
                    callback_data="menu"
                )]
            ])
        )
    except Exception:
        await call.message.answer(
            "❌ Не удалось создать ссылку.\n\n"
            "Проверь, что бот добавлен администратором канала "
            "и имеет право приглашать пользователей.",
            reply_markup=back_menu()
        )

    await call.answer()


# Обработка вступления по персональной ссылке
@router.chat_member()
async def referral_member_update(event):
    invite = event.invite_link
    if not invite:
        return

    link = invite.invite_link
    user_id = event.new_chat_member.user.id
    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status

    with db() as con:
        referral = con.execute("""
            SELECT referrer_id, rewarded, active
            FROM referrals
            WHERE invite_link=?
        """, (link,)).fetchone()

        if not referral:
            # Ищем ссылку среди сохранённых ссылок пригласителей.
            referral = con.execute("""
                SELECT referrer_id, rewarded, active
                FROM referrals
                WHERE invite_link=?
            """, (link,)).fetchone()

        if not referral:
            return

        referrer_id = referral["referrer_id"]
        joined = new_status in ("member", "administrator", "creator")
        left = new_status in ("left", "kicked")
        was_member = old_status in ("member", "administrator", "creator")

        if joined and not was_member and not referral["rewarded"]:
            con.execute("""
                UPDATE referrals
                SET rewarded=1, active=1
                WHERE invite_link=?
            """, (link,))
            con.execute("""
                UPDATE users SET balance=balance+?
                WHERE tg_id=?
            """, (float(REF_REWARD), referrer_id))
            con.execute("""
                INSERT INTO transactions
                (user_id, amount, description, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                referrer_id,
                float(REF_REWARD),
                f"Реферал вступил в канал: {user_id}",
                datetime.now().isoformat()
            ))

        elif left and was_member and referral["active"]:
            con.execute("""
                UPDATE referrals SET active=0
                WHERE invite_link=?
            """, (link,))
            con.execute("""
                UPDATE users SET balance=balance-?
                WHERE tg_id=?
            """, (float(REF_REWARD), referrer_id))
            con.execute("""
                INSERT INTO transactions
                (user_id, amount, description, created_at)
                VALUES (?, ?, ?, ?)
            """, (
                referrer_id,
                -float(REF_REWARD),
                f"Реферал покинул канал: {user_id}",
                datetime.now().isoformat()
            ))


# ---------- ВЫВОД СРЕДСТВ ----------

@router.callback_query(F.data == "withdraw")
async def cb_withdraw(call: CallbackQuery, state: FSMContext):
    user = get_user(call.from_user.id)

    if not user:
        ensure_user(call.from_user)
        user = get_user(call.from_user.id)

    balance = Decimal(str(user["balance"]))

    if balance < MIN_WITHDRAW:
        await call.message.answer(
            f"❌ Недостаточно средств для вывода.\n\n"
            f"Твой баланс: {money(balance)} $\n"
            f"Минимум: {money(MIN_WITHDRAW)} $",
            reply_markup=back_menu()
        )
        await call.answer()
        return

    await state.set_state(UserStates.withdraw_amount)
    await call.message.answer(
        f"💳 <b>Вывод средств</b>\n\n"
        f"Доступно: {money(balance)} $\n"
        f"Минимум: {money(MIN_WITHDRAW)} $\n\n"
        "Напиши сумму, которую хочешь вывести:"
    )
    await call.answer()


@router.message(UserStates.withdraw_amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").replace(" ", "")
        )
    except InvalidOperation:
        await message.answer("❌ Введи сумму цифрами.")
        return

    user = get_user(message.from_user.id)
    balance = Decimal(str(user["balance"]))

    if amount < MIN_WITHDRAW or amount > balance:
        await message.answer(
            f"❌ Сумма должна быть от {money(MIN_WITHDRAW)} "
            f"до {money(balance)} $."
        )
        return

    await state.update_data(withdraw_amount=float(amount))
    await state.set_state(UserStates.withdraw_address)

    await message.answer(
        "📨 Отправь реквизиты для получения выплаты.\n\n"
        "Например, номер карты или другой способ получения."
    )


@router.message(UserStates.withdraw_address)
async def withdraw_address(message: Message, state: FSMContext):
    address = (message.text or "").strip()

    if len(address) < 4:
        await message.answer("❌ Проверь реквизиты и отправь ещё раз.")
        return

    data = await state.get_data()
    amount = Decimal(str(data["withdraw_amount"]))
    user_id = message.from_user.id

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (user_id,)
        ).fetchone()

        if not user or Decimal(str(user["balance"])) < amount:
            await state.clear()
            await message.answer(
                "❌ Недостаточно средств. Обнови баланс.",
                reply_markup=main_keyboard()
            )
            return

        cur = con.execute("""
            INSERT INTO withdrawals
            (user_id, amount, address, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
        """, (
            user_id,
            float(amount),
            address,
            datetime.now().isoformat()
        ))
        withdrawal_id = cur.lastrowid

        con.execute(
            "UPDATE users SET balance=balance-? WHERE tg_id=?",
            (float(amount), user_id)
        )

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            -float(amount),
            f"Средства зарезервированы для вывода №{withdrawal_id}",
            datetime.now().isoformat()
        ))

    await state.clear()

    await message.answer(
        f"✅ <b>Заявка на вывод №{withdrawal_id} создана.</b>\n\n"
        f"Сумма: {money(amount)} $\n"
        "Ожидай решения администратора.",
        reply_markup=main_keyboard()
    )

    buttons = inline([
        [
            InlineKeyboardButton(
                text="✅ Выплачено",
                callback_data=f"wdpaid_{withdrawal_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отклонить",
                callback_data=f"wdreject_{withdrawal_id}"
            )
        ]
    ])

    await notify_admins(
        f"💳 <b>НОВЫЙ ВЫВОД №{withdrawal_id}</b>\n\n"
        f"Пользователь: <code>{user_id}</code>\n"
        f"Сумма: <b>{money(amount)} $</b>\n"
        f"Реквизиты: <code>{address}</code>",
        buttons
    )
    # =========================
# ЧАСТЬ 4 ИЗ 5 — АДМИНИСТРАТОР
# =========================

@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "🛠 <b>Панель администратора</b>",
        reply_markup=admin_keyboard()
    )


@router.callback_query(F.data.startswith("accept_"))
async def admin_accept_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    application_id = int(call.data.split("_")[1])

    with db() as con:
        app = con.execute(
            "SELECT * FROM videos WHERE id=?",
            (application_id,)
        ).fetchone()

    if not app or app["status"] != "pending":
        await call.answer("Заявка уже обработана или не найдена.", show_alert=True)
        return

    await state.clear()
    await state.update_data(application_id=application_id)
    await state.set_state(AdminStates.accept_amount)

    await call.message.answer(
        f"✅ <b>Заявка №{application_id}</b>\n\n"
        f"Укажи итоговую сумму выплаты в долларах.\n"
        f"Расчётная ставка: {money(RATES[app['category']])} $ "
        "за 10 000 просмотров.\n\n"
        "Отправь только число, например: <code>12.50</code>"
    )
    await call.answer()


@router.message(AdminStates.accept_amount)
async def admin_enter_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").replace(" ", "")
        )
        if amount <= 0 or amount > Decimal("100000"):
            raise InvalidOperation
    except InvalidOperation:
        await message.answer(
            "❌ Введи корректную сумму больше нуля. "
            "Например: <code>15</code>"
        )
        return

    await state.update_data(final_amount=float(amount))
    await state.set_state(AdminStates.accept_comment)

    await message.answer(
        f"💵 Итоговая сумма: <b>{money(amount)} $</b>\n\n"
        "Теперь напиши комментарий пользователю.\n"
        "Он получит этот комментарий вместе с уведомлением "
        "об одобрении заявки."
    )


@router.message(AdminStates.accept_comment)
async def admin_enter_comment(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    comment = (message.text or "").strip()

    if not comment:
        await message.answer("❌ Комментарий не должен быть пустым.")
        return

    data = await state.get_data()
    application_id = data["application_id"]
    amount = Decimal(str(data["final_amount"]))

    # Начисление выполняется одной транзакцией.
    # Повторное нажатие не приведёт к повторной выплате.
    with db() as con:
        con.execute("BEGIN IMMEDIATE")

        app = con.execute(
            "SELECT * FROM videos WHERE id=?",
            (application_id,)
        ).fetchone()

        if not app or app["status"] != "pending":
            con.rollback()
            await state.clear()
            await message.answer("❌ Эта заявка уже обработана.")
            return

        con.execute("""
            UPDATE videos
            SET status='approved', reward=?, admin_comment=?
            WHERE id=? AND status='pending'
        """, (float(amount), comment, application_id))

        if con.total_changes == 0:
            con.rollback()
            await state.clear()
            await message.answer("❌ Не удалось обработать заявку.")
            return

        con.execute("""
            UPDATE users
            SET balance=balance+?
            WHERE tg_id=?
        """, (float(amount), app["user_id"]))

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            app["user_id"],
            float(amount),
            f"Одобрена заявка №{application_id}",
            datetime.now().isoformat()
        ))

    await state.clear()

    await message.answer(
        f"✅ <b>Заявка №{application_id} одобрена!</b>\n\n"
        f"Начислено: <b>{money(amount)} $</b>\n"
        f"Комментарий: {comment}"
    )

    try:
        await bot.send_message(
            app["user_id"],
            f"🎉 <b>Твоя заявка №{application_id} одобрена!</b>\n\n"
            f"💰 Начислено на баланс: <b>{money(amount)} $</b>\n\n"
            f"💬 Комментарий администратора:\n{comment}",
            reply_markup=main_keyboard()
        )
    except Exception:
        await message.answer(
            "⚠️ Деньги начислены, но сообщение пользователю "
            "не доставлено. Возможно, он заблокировал бота."
        )


# ---------- ОТКЛОНЕНИЕ ЗАЯВКИ ----------

@router.callback_query(F.data.startswith("reject_"))
async def admin_reject_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    application_id = int(call.data.split("_")[1])

    with db() as con:
        app = con.execute(
            "SELECT * FROM videos WHERE id=?",
            (application_id,)
        ).fetchone()

    if not app or app["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(application_id=application_id)
    await state.set_state(AdminStates.reject_reason)

    await call.message.answer(
        f"❌ Напиши причину отклонения заявки №{application_id}."
    )
    await call.answer()


@router.message(AdminStates.reject_reason)
async def admin_reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    reason = (message.text or "").strip()
    if not reason:
        await message.answer("Напиши причину текстом.")
        return

    data = await state.get_data()
    application_id = data["application_id"]

    with db() as con:
        app = con.execute(
            "SELECT * FROM videos WHERE id=?",
            (application_id,)
        ).fetchone()

        if not app or app["status"] != "pending":
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        con.execute("""
            UPDATE videos
            SET status='rejected', admin_comment=?
            WHERE id=? AND status='pending'
        """, (reason, application_id))

    await state.clear()

    await message.answer(
        f"❌ Заявка №{application_id} отклонена."
    )

    try:
        await bot.send_message(
            app["user_id"],
            f"❌ <b>Заявка №{application_id} отклонена.</b>\n\n"
            f"💬 Причина:\n{reason}",
            reply_markup=main_keyboard()
        )
    except Exception:
        await message.answer(
            "Не удалось доставить уведомление пользователю."
        )


# ---------- ЗАЯВКИ НА ВЫВОД ----------

@router.callback_query(F.data.startswith("wdpaid_"))
async def admin_withdraw_paid(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(call.data.split("_")[1])

    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdrawal_id,)
        ).fetchone()

        if not row or row["status"] != "pending":
            con.rollback()
            await call.answer("Заявка уже обработана.", show_alert=True)
            return

        con.execute("""
            UPDATE withdrawals SET status='paid'
            WHERE id=? AND status='pending'
        """, (withdrawal_id,))

        con.execute("""
            UPDATE users SET paid=paid+?
            WHERE tg_id=?
        """, (row["amount"], row["user_id"]))

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, 0, ?, ?)
        """, (
            row["user_id"],
            f"Выплата по заявке №{withdrawal_id} подтверждена",
            datetime.now().isoformat()
        ))

    await call.message.answer(
        f"✅ Вывод №{withdrawal_id} отмечен как выплаченный."
    )

    try:
        await bot.send_message(
            row["user_id"],
            f"💸 <b>Выплата №{withdrawal_id} подтверждена!</b>\n\n"
            f"Сумма: <b>{money(row['amount'])} $</b>"
        )
    except Exception:
        pass

    await call.answer()


@router.callback_query(F.data.startswith("wdreject_"))
async def admin_withdraw_reject_start(
    call: CallbackQuery,
    state: FSMContext
):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    withdrawal_id = int(call.data.split("_")[1])

    with db() as con:
        row = con.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdrawal_id,)
        ).fetchone()

    if not row or row["status"] != "pending":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(withdrawal_id=withdrawal_id)
    await state.set_state(AdminStates.withdraw_reject)

    await call.message.answer(
        f"Напиши причину отклонения вывода №{withdrawal_id}."
    )
    await call.answer()


@router.message(AdminStates.withdraw_reject)
async def admin_withdraw_reject(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    reason = (message.text or "").strip()
    if not reason:
        await message.answer("Укажи причину текстом.")
        return

    data = await state.get_data()
    withdrawal_id = data["withdrawal_id"]

    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT * FROM withdrawals WHERE id=?",
            (withdrawal_id,)
        ).fetchone()

        if not row or row["status"] != "pending":
            con.rollback()
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        con.execute("""
            UPDATE withdrawals SET status='rejected'
            WHERE id=? AND status='pending'
        """, (withdrawal_id,))

        con.execute("""
            UPDATE users SET balance=balance+?
            WHERE tg_id=?
        """, (row["amount"], row["user_id"]))

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            row["user_id"],
            row["amount"],
            f"Возврат отклонённого вывода №{withdrawal_id}",
            datetime.now().isoformat()
        ))

    await state.clear()
    await message.answer(f"❌ Вывод №{withdrawal_id} отклонён.")

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ <b>Вывод №{withdrawal_id} отклонён.</b>\n\n"
            f"Сумма возвращена на баланс: {money(row['amount'])} $\n"
            f"Причина: {reason}",
            reply_markup=main_keyboard()
        )
    except Exception:
        pass
        # =========================
# ЧАСТЬ 5 ИЗ 5 — ЗАВЕРШЕНИЕ
# =========================

@router.callback_query(F.data == "adm_stats")
async def admin_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    with db() as con:
        users = con.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

        total = con.execute(
            "SELECT COUNT(*) FROM videos"
        ).fetchone()[0]

        pending = con.execute(
            "SELECT COUNT(*) FROM videos WHERE status='pending'"
        ).fetchone()[0]

        approved = con.execute(
            "SELECT COUNT(*) FROM videos WHERE status='approved'"
        ).fetchone()[0]

        rejected = con.execute(
            "SELECT COUNT(*) FROM videos WHERE status='rejected'"
        ).fetchone()[0]

        waiting_withdrawals = con.execute(
            "SELECT COUNT(*) FROM withdrawals WHERE status='pending'"
        ).fetchone()[0]

        paid = con.execute(
            "SELECT COALESCE(SUM(paid), 0) FROM users"
        ).fetchone()[0]

    await call.message.answer(
        "📊 <b>Статистика бота</b>\n\n"
        f"👥 Пользователей: <b>{users}</b>\n"
        f"📥 Всего заявок: <b>{total}</b>\n"
        f"⏳ Ожидают проверки: <b>{pending}</b>\n"
        f"✅ Одобрено: <b>{approved}</b>\n"
        f"❌ Отклонено: <b>{rejected}</b>\n"
        f"💳 Ожидают вывода: <b>{waiting_withdrawals}</b>\n"
        f"💸 Выплачено всего: <b>{money(paid)} $</b>",
        reply_markup=admin_keyboard()
    )
    await call.answer()


@router.callback_query(F.data == "adm_requests")
async def admin_requests(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    with db() as con:
        rows = con.execute("""
            SELECT id, user_id, category, platform, views, status
            FROM videos
            ORDER BY id DESC LIMIT 15
        """).fetchall()

    if not rows:
        text = "📥 <b>Заявки</b>\n\nЗаявок пока нет."
    else:
        text = "📥 <b>Последние заявки</b>\n\n"
        for row in rows:
            text += (
                f"№{row['id']} | ID {row['user_id']}\n"
                f"{CATEGORY_NAMES.get(row['category'], row['category'])} | "
                f"{PLATFORMS.get(row['platform'], row['platform'])}\n"
                f"Просмотры: {row['views']:,}\n"
                f"Статус: {row['status']}\n\n"
            )

    await call.message.answer(text, reply_markup=admin_keyboard())
    await call.answer()


@router.callback_query(F.data == "adm_withdrawals")
async def admin_withdrawals(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    with db() as con:
        rows = con.execute("""
            SELECT * FROM withdrawals
            WHERE status='pending'
            ORDER BY id DESC LIMIT 15
        """).fetchall()

    if not rows:
        await call.message.answer(
            "💳 Нет ожидающих заявок на вывод.",
            reply_markup=admin_keyboard()
        )
        await call.answer()
        return

    for row in rows:
        await call.message.answer(
            f"💳 <b>Вывод №{row['id']}</b>\n\n"
            f"Пользователь: <code>{row['user_id']}</code>\n"
            f"Сумма: {money(row['amount'])} $\n"
            f"Реквизиты: <code>{row['address']}</code>",
            reply_markup=inline([[
                InlineKeyboardButton(
                    text="✅ Выплачено",
                    callback_data=f"wdpaid_{row['id']}"
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить",
                    callback_data=f"wdreject_{row['id']}"
                )
            ]])
        )

    await call.answer()


@router.callback_query(F.data == "adm_users")
async def admin_users(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    with db() as con:
        rows = con.execute("""
            SELECT tg_id, username, balance, paid
            FROM users
            ORDER BY tg_id DESC LIMIT 20
        """).fetchall()

    if not rows:
        text = "👥 Пользователей пока нет."
    else:
        text = "👥 <b>Последние пользователи</b>\n\n"
        for row in rows:
            username = (
                f"@{row['username']}" if row["username"] else "без username"
            )
            text += (
                f"🆔 <code>{row['tg_id']}</code>\n"
                f"{username}\n"
                f"Баланс: {money(row['balance'])} $\n"
                f"Выплачено: {money(row['paid'])} $\n\n"
            )

    await call.message.answer(text, reply_markup=admin_keyboard())
    await call.answer()


# ---------- РУЧНОЕ ИЗМЕНЕНИЕ БАЛАНСА ----------

@router.callback_query(F.data == "adm_balance")
async def admin_balance_start(
    call: CallbackQuery,
    state: FSMContext
):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminStates.balance_user)

    await call.message.answer(
        "➕ <b>Изменение баланса</b>\n\n"
        "Отправь Telegram ID пользователя:"
    )
    await call.answer()


@router.message(AdminStates.balance_user)
async def admin_balance_user(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await message.answer("Отправь числовой Telegram ID.")
        return

    user = get_user(user_id)
    if not user:
        await message.answer("Пользователь не найден в базе бота.")
        return

    await state.update_data(target_user_id=user_id)
    await state.set_state(AdminStates.balance_amount)

    await message.answer(
        f"Пользователь: <code>{user_id}</code>\n"
        f"Текущий баланс: {money(user['balance'])} $\n\n"
        "Введи сумму изменения.\n"
        "Положительное число — начислить.\n"
        "Отрицательное — списать.\n\n"
        "Например: <code>10</code> или <code>-5</code>"
    )


@router.message(AdminStates.balance_amount)
async def admin_balance_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    try:
        amount = Decimal(
            (message.text or "").replace(",", ".").replace(" ", "")
        )
    except InvalidOperation:
        await message.answer("Введи корректное число.")
        return

    data = await state.get_data()
    user_id = data["target_user_id"]

    with db() as con:
        user = con.execute(
            "SELECT balance FROM users WHERE tg_id=?",
            (user_id,)
        ).fetchone()

        if not user:
            await state.clear()
            await message.answer("Пользователь не найден.")
            return

        new_balance = Decimal(str(user["balance"])) + amount

        if new_balance < 0:
            await message.answer(
                "❌ Нельзя сделать баланс отрицательным."
            )
            return

        con.execute(
            "UPDATE users SET balance=? WHERE tg_id=?",
            (float(new_balance), user_id)
        )

        con.execute("""
            INSERT INTO transactions
            (user_id, amount, description, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            float(amount),
            "Ручное изменение баланса администратором",
            datetime.now().isoformat()
        ))

    await state.clear()

    await message.answer(
        f"✅ Баланс пользователя <code>{user_id}</code> изменён.\n"
        f"Изменение: {money(amount)} $\n"
        f"Новый баланс: {money(new_balance)} $",
        reply_markup=admin_keyboard()
    )

    try:
        await bot.send_message(
            user_id,
            f"💰 Администратор изменил твой баланс.\n"
            f"Изменение: {money(amount)} $\n"
            f"Текущий баланс: {money(new_balance)} $"
        )
    except Exception:
        pass


# ---------- ЗАПУСК ----------

async def main():
    init_db()

    # Удаляем старый webhook, чтобы polling мог работать.
    await bot.delete_webhook(drop_pending_updates=True)

    print("Бот запущен.")
    await dp.start_polling(
        bot,
        allowed_updates=dp.resolve_used_update_types()
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        pass
    
