
import asyncio
import os
import sqlite3
import html
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, BotCommand,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ChatMemberUpdated
)

# ================= НАСТРОЙКИ =================

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
DB_PATH = os.getenv("DB_PATH", "bot.db")

GROUP_ID = "@lollypopvpn"
GROUP_LINK = "https://t.me/lollypopvpn"

REF_REWARD = Decimal("2")
MIN_WITHDRAW = Decimal("30")

RATES = {
    "VPN": {
        "TikTok": Decimal("5"),
        "YouTube Shorts": Decimal("2.5")
    },
    "AI-контент": {
        "TikTok": Decimal("3"),
        "YouTube Shorts": Decimal("1.5")
    },
    "Нарезки": {
        "TikTok": Decimal("2"),
        "YouTube Shorts": Decimal("1")
    }
}

if not TOKEN or not ADMIN_IDS:
    raise RuntimeError("Укажи BOT_TOKEN и ADMIN_IDS в Railway Variables")

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher(storage=MemoryStorage())

# ================= БАЗА ДАННЫХ =================

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    balance TEXT NOT NULL DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS referrals (
    user_id INTEGER PRIMARY KEY,
    referrer_id INTEGER NOT NULL,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS invite_links (
    invite_link TEXT PRIMARY KEY,
    referrer_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    username TEXT,
    category TEXT NOT NULL,
    platform TEXT NOT NULL,
    rate TEXT NOT NULL,
    video_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    submitted_at TEXT NOT NULL,
    accepted_at TEXT,
    reminder_sent INTEGER DEFAULT 0,
    rejection_reason TEXT,
    views INTEGER DEFAULT 0,
    reward TEXT DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount TEXT NOT NULL,
    address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);
""")

# Миграция для старой базы
columns = [
    row["name"]
    for row in db.execute("PRAGMA table_info(users)").fetchall()
]

if "first_name" not in columns:
    db.execute("ALTER TABLE users ADD COLUMN first_name TEXT")

db.commit()

# ================= ВСПОМОГАТЕЛЬНОЕ =================

def now():
    return datetime.now(timezone.utc).isoformat()


def money(value):
    return f"${Decimal(str(value)):,.2f}"


def get_user(uid, username=None, first_name=None):
    db.execute(
        """INSERT OR IGNORE INTO users
        (tg_id, username, first_name)
        VALUES (?, ?, ?)""",
        (uid, username, first_name)
    )

    if username is not None or first_name is not None:
        db.execute(
            """UPDATE users
            SET username=COALESCE(?, username),
                first_name=COALESCE(?, first_name)
            WHERE tg_id=?""",
            (username, first_name, uid)
        )

    db.commit()

    return db.execute(
        "SELECT * FROM users WHERE tg_id=?",
        (uid,)
    ).fetchone()


def balance(uid):
    return Decimal(get_user(uid)["balance"])


def add_transaction(uid, amount, description):
    db.execute(
        """INSERT INTO transactions
        (user_id, amount, description, created_at)
        VALUES (?, ?, ?, ?)""",
        (uid, str(amount), description, now())
    )
    db.commit()

    
    
    
    def add_balance(uid, amount, description):
    def add_balance(uid, amount, description):
    amount = Decimal(str(amount))
    get_user(uid)
    new_balance = balance(uid) + amount

    db.execute(
        "UPDATE users SET balance=? WHERE tg_id=?",
        (str(new_balance), uid)
    )

    add_transaction(uid, amount, description)
    db.commit()
    return new_balance


async def notify_user(uid, text):
    try:
        await bot.send_message(uid, text)
        print(f"УВЕДОМЛЕНИЕ ОТПРАВЛЕНО: {uid}")
        return True
    except Exception as e:
        print(
            f"ОШИБКА УВЕДОМЛЕНИЯ {uid}: "
            f"{type(e).__name__}: {e}"
        )
        return False

async def notify_user(uid, text):
    try:
        await bot.send_message(uid, text)
        print(f"УВЕДОМЛЕНИЕ ОТПРАВЛЕНО: {uid}")
        return True
    except Exception as e:
        print(
            f"ОШИБКА УВЕДОМЛЕНИЯ {uid}: "
            f"{type(e).__name__}: {e}"
        )
        return False


async def notify_admins(text, keyboard=None):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(
                admin, text, reply_markup=keyboard
            )
        except Exception as e:
            print(
                f"ОШИБКА ОТПРАВКИ АДМИНУ {admin}: "
                f"{type(e).__name__}: {e}"
            )


def is_admin(uid):
    return uid in ADMIN_IDS


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📤 Подать ролик", callback_data="submit"
        )],
        [
            InlineKeyboardButton(
                text="💰 Баланс", callback_data="balance"
            ),
            InlineKeyboardButton(
                text="👥 Рефералы", callback_data="ref"
            )
        ],
        [
            InlineKeyboardButton(
                text="📋 Мои заявки", callback_data="videos"
            ),
            InlineKeyboardButton(
                text="📜 История", callback_data="history"
            )
        ],
        [InlineKeyboardButton(
            text="💳 Запросить вывод", callback_data="withdraw"
        )]
    ])


def cancel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="❌ Отмена", callback_data="cancel"
        )]
    ])


def category_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"cat:{x}")]
        for x in RATES
    ] + [[InlineKeyboardButton(
        text="❌ Отмена", callback_data="cancel"
    )]])


def platform_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=x, callback_data=f"platform:{x}"
        )]
        for x in ("TikTok", "YouTube Shorts")
    ] + [[InlineKeyboardButton(
        text="❌ Отмена", callback_data="cancel"
    )]])


def video_admin_keyboard(vid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Принять", callback_data=f"accept:{vid}"
        ),
        InlineKeyboardButton(
            text="❌ Отклонить", callback_data=f"reject:{vid}"
        )
    ]])


def final_keyboard(vid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="💵 Начислить", callback_data=f"final:{vid}"
        ),
        InlineKeyboardButton(
            text="Закрыть без оплаты", callback_data=f"expire:{vid}"
        )
    ]])


def withdrawal_keyboard(wid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="✅ Выплачено", callback_data=f"wdapprove:{wid}"
        ),
        InlineKeyboardButton(
            text="❌ Отклонить", callback_data=f"wdreject:{wid}"
        )
    ]])

# ================= СОСТОЯНИЯ =================

class Submit(StatesGroup):
    category = State()
    platform = State()
    link = State()


class Reject(StatesGroup):
    reason = State()


class FinalCheck(StatesGroup):
    views = State()


class Withdraw(StatesGroup):
    amount = State()
    address = State()


# ================= СТАТИСТИКА =================

async def dashboard(uid):
    get_user(uid)

    counts = db.execute("""
        SELECT
        COUNT(*) AS total,
        SUM(status='pending') AS pending,
        SUM(status='waiting') AS waiting,
        SUM(status='rejected') AS rejected,
        SUM(status='paid') AS paid
        FROM videos WHERE user_id=?
    """, (uid,)).fetchone()

    paid = db.execute("""
        SELECT COALESCE(SUM(CAST(amount AS REAL)), 0)
        FROM withdrawals
        WHERE user_id=? AND status='approved'
    """, (uid,)).fetchone()[0]

    return (
        f"💰 Баланс: <b>{money(balance(uid))}</b>\n"
        f"💸 Выплачено: <b>{money(paid)}</b>\n\n"
        f"📊 Всего заявок: <b>{counts['total'] or 0}</b>\n"
        f"🕓 На рассмотрении: <b>{counts['pending'] or 0}</b>\n"
        f"⏳ Ждут проверки: <b>{counts['waiting'] or 0}</b>\n"
        f"❌ Отклонено: <b>{counts['rejected'] or 0}</b>\n"
        f"✅ Оплачено: <b>{counts['paid'] or 0}</b>"
    )

# ================= РЕФЕРАЛЬНЫЕ ССЫЛКИ =================

async def create_referral_link(uid):
    user = get_user(uid)

    name = user["username"]
    if name:
        label = "@" + name
    else:
        label = user["first_name"] or str(uid)

    # Создаём отдельную ссылку для каждого приглашающего
    invite = await bot.create_chat_invite_link(
        chat_id=GROUP_ID,
        name=label[:32],
        creates_join_request=False
    )

    db.execute(
        """INSERT OR REPLACE INTO invite_links
        (invite_link, referrer_id) VALUES (?, ?)""",
        (invite.invite_link, uid)
    )
    db.commit()

    return invite.invite_link, label


async def referral_info(uid):
    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (uid,)
    ).fetchone()[0]

    earned = db.execute("""
        SELECT COALESCE(SUM(CAST(amount AS REAL)), 0)
        FROM transactions
        WHERE user_id=?
        AND description LIKE 'Реферальный бонус%'
    """, (uid,)).fetchone()[0]

    link, label = await create_referral_link(uid)

    return (
        f"👥 <b>Твоя реферальная ссылка</b>\n\n"
        f"👤 Пригласил: <b>{html.escape(label)}</b>\n"
        f"🔗 Ссылка:\n<code>{html.escape(link)}</code>\n\n"
        f"👥 Приглашено: <b>{count}</b>\n"
        f"💰 Заработано: <b>{money(earned)}</b>\n\n"
        f"💵 За каждого нового участника: "
        f"<b>{money(REF_REWARD)}</b>\n\n"
        f"Начисление происходит после вступления в группу."
    )

# ================= ВСТУПЛЕНИЕ ПО ССЫЛКЕ =================

@dp.chat_member()
async def track_group_join(event: ChatMemberUpdated):
    if str(event.chat.username or "").lower() != "lollypopvpn":
        return

    old = event.old_chat_member.status
    new = event.new_chat_member.status

    was_member = old in ("member", "administrator", "creator")
    is_member = new in ("member", "administrator", "creator")

    if was_member or not is_member:
        return

    if not event.invite_link:
        return

    link = event.invite_link.invite_link

    row = db.execute(
        "SELECT referrer_id FROM invite_links WHERE invite_link=?",
        (link,)
    ).fetchone()

    if not row:
        return

    user = event.new_chat_member.user
    uid = user.id
    referrer = row["referrer_id"]

    if uid == referrer:
        return

    get_user(uid, user.username, user.first_name)

    # Один пользователь может принести бонус только один раз
    cursor = db.execute(
        """INSERT OR IGNORE INTO referrals
        (user_id, referrer_id, created_at)
        VALUES (?, ?, ?)""",
        (uid, referrer, now())
    )
    db.commit()

    if cursor.rowcount:
        add_balance(
            referrer,
            REF_REWARD,
            f"Реферальный бонус за пользователя {uid}"
        )

        await notify_user(
            referrer,
            f"🎉 Новый участник вступил в группу по твоей ссылке!\n"
            f"👤 Пользователь: "
            f"{html.escape(user.username or user.first_name or str(uid))}\n"
            f"💰 Начислено: {money(REF_REWARD)}"
        )

        await notify_user(
            uid,
            "👋 Добро пожаловать в Lollypop VPN!"
                  )

# ================= СТАРТ =================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    get_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name
    )

    await message.answer(
        "👋 Добро пожаловать в Lollypop VPN!\n\n"
        + await dashboard(message.from_user.id),
        reply_markup=main_menu()
    )


@dp.message(Command("menu"))
async def menu_command(message: Message):
    await message.answer(
        await dashboard(message.from_user.id),
        reply_markup=main_menu()
    )


@dp.callback_query(F.data == "cancel")
async def cancel(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(
        "Действие отменено.\n\n"
        + await dashboard(call.from_user.id),
        reply_markup=main_menu()
    )
    await call.answer()


@dp.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Действие отменено.",
        reply_markup=main_menu()
    )


# ================= РЕФЕРАЛЫ =================

@dp.callback_query(F.data == "ref")
async def ref_button(call: CallbackQuery):
    await call.message.answer(
        await referral_info(call.from_user.id)
    )
    await call.answer()


@dp.message(Command("ref"))
async def ref_command(message: Message):
    await message.answer(
        await referral_info(message.from_user.id)
    )


# ================= ПОДАЧА РОЛИКА =================

async def begin_submit(message, state):
    await state.clear()
    await state.set_state(Submit.category)

    await message.answer(
        "Выбери категорию ролика:",
        reply_markup=category_keyboard()
    )


@dp.callback_query(F.data == "submit")
async def submit_start(call: CallbackQuery, state: FSMContext):
    await begin_submit(call.message, state)
    await call.answer()


@dp.message(Command("submit"))
async def submit_command(message: Message, state: FSMContext):
    await begin_submit(message, state)


@dp.callback_query(Submit.category, F.data.startswith("cat:"))
async def choose_category(call: CallbackQuery, state: FSMContext):
    category = call.data.split(":", 1)[1]

    if category not in RATES:
        await call.answer("Неизвестная категория.", show_alert=True)
        return

    await state.update_data(category=category)
    await state.set_state(Submit.platform)

    await call.message.answer(
        "Выбери платформу:",
        reply_markup=platform_keyboard()
    )
    await call.answer()


@dp.callback_query(Submit.platform, F.data.startswith("platform:"))
async def choose_platform(call: CallbackQuery, state: FSMContext):
    platform = call.data.split(":", 1)[1]

    if platform not in ("TikTok", "YouTube Shorts"):
        await call.answer("Неизвестная платформа.", show_alert=True)
        return

    await state.update_data(platform=platform)
    await state.set_state(Submit.link)

    await call.message.answer(
        "Отправь ссылку на свой ролик:",
        reply_markup=cancel_keyboard()
    )
    await call.answer()


@dp.message(Submit.link)
async def receive_link(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Отправь ссылку текстом.")
        return

    link = message.text.strip()

    if not link.startswith(("https://", "http://")):
        await message.answer(
            "Ссылка должна начинаться с https://"
        )
        return

    data = await state.get_data()
    category = data["category"]
    platform = data["platform"]
    rate = RATES[category][platform]

    cursor = db.execute(
        """INSERT INTO videos
        (user_id, username, category, platform, rate,
         video_url, status, submitted_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
        (
            message.from_user.id,
            message.from_user.username,
            category,
            platform,
            str(rate),
            link,
            now()
        )
    )
    db.commit()

    video_id = cursor.lastrowid

    await message.answer(
        f"✅ Твоя заявка №{video_id} успешно отправлена!\n\n"
        "⏳ В течение 7 дней администратор рассмотрит твою заявку.\n"
        "📩 После проверки ты получишь уведомление.\n\n"
        f"💵 Ставка: {money(rate)} за 10 000 просмотров.",
        reply_markup=main_menu()
    )

    username = (
        f"@{html.escape(message.from_user.username)}"
        if message.from_user.username else "Нет username"
    )

    await notify_admins(
        f"📥 <b>НОВАЯ ЗАЯВКА №{video_id}</b>\n\n"
        f"Пользователь: {username}\n"
        f"ID: <code>{message.from_user.id}</code>\n"
        f"Категория: {html.escape(category)}\n"
        f"Платформа: {html.escape(platform)}\n"
        f"Ставка: {money(rate)} за 10 000 просмотров\n"
        f"Ссылка: {html.escape(link)}",
        video_admin_keyboard(video_id)
    )

    await state.clear()


# ================= ПРИНЯТИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("accept:"))
async def accept_video(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    video = db.execute(
        "SELECT user_id, status FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "pending":
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    db.execute(
        """UPDATE videos
        SET status='waiting', accepted_at=?, reminder_sent=0
        WHERE id=? AND status='pending'""",
        (now(), video_id)
    )
    db.commit()

    delivered = await notify_user(
        video["user_id"],
        f"✅ Твоя заявка №{video_id} принята!\n\n"
        "Ролик принят на проверку. Через 7 дней "
        "администратору будет отправлено напоминание."
    )

    await call.message.answer(
        "✅ Заявка принята.\n"
        + (
            "Пользователь уведомлён."
            if delivered else
            "Не удалось отправить уведомление."
        )
    )
    await call.answer("Готово")


# ================= ОТКЛОНЕНИЕ ЗАЯВКИ =================

@dp.callback_query(F.data.startswith("reject:"))
async def reject_video(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    video = db.execute(
        "SELECT status FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "pending":
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await state.clear()
    await state.update_data(reject_video_id=video_id)
    await state.set_state(Reject.reason)

    await call.message.answer(
        f"Напиши причину отклонения заявки №{video_id}:",
        reply_markup=cancel_keyboard()
    )
    await call.answer()


@dp.message(Reject.reason)
async def reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not message.text:
        await message.answer("Напиши причину текстом.")
        return

    data = await state.get_data()
    video_id = data["reject_video_id"]
    reason = message.text.strip()

    video = db.execute(
        "SELECT user_id, status FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "pending":
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    db.execute(
        """UPDATE videos SET status='rejected',
        rejection_reason=?
        WHERE id=? AND status='pending'""",
        (reason, video_id)
    )
    db.commit()

    await notify_user(
        video["user_id"],
        f"❌ Твоя заявка №{video_id} отклонена.\n\n"
        f"Причина: {html.escape(reason)}"
    )

    await message.answer("Заявка отклонена.")
    await state.clear()


# ================= НАПОМИНАНИЕ ЧЕРЕЗ 7 ДНЕЙ =================

async def reminder_worker():
    while True:
        try:
            limit = datetime.now(timezone.utc) - timedelta(days=7)

            videos = db.execute(
                """SELECT id, user_id, video_url, accepted_at
                FROM videos
                WHERE status='waiting' AND reminder_sent=0"""
            ).fetchall()

            for video in videos:
                if not video["accepted_at"]:
                    continue

                try:
                    accepted_at = datetime.fromisoformat(
                        video["accepted_at"]
                    )
                    if accepted_at.tzinfo is None:
                        accepted_at = accepted_at.replace(
                            tzinfo=timezone.utc
                        )
                except Exception:
                    continue

                if accepted_at <= limit:
                    await notify_admins(
                        f"⏰ <b>ПОРА ПРОВЕРИТЬ РОЛИК №{video['id']}</b>\n\n"
                        f"Пользователь ID: "
                        f"<code>{video['user_id']}</code>\n"
                        f"Ссылка: {html.escape(video['video_url'])}",
                        final_keyboard(video["id"])
                    )

                    db.execute(
                        "UPDATE videos SET reminder_sent=1 WHERE id=?",
                        (video["id"],)
                    )
                    db.commit()

        except Exception as e:
            print("Ошибка напоминаний:", repr(e))

        await asyncio.sleep(3600)


# ================= ПРОВЕРКА ПРОСМОТРОВ =================

@dp.callback_query(F.data.startswith("final:"))
async def final_check_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    video = db.execute(
        "SELECT status FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "waiting":
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(check_video_id=video_id)
    await state.set_state(FinalCheck.views)

    await call.message.answer(
        f"Введи количество просмотров ролика №{video_id}:",
        reply_markup=cancel_keyboard()
    )
    await call.answer()



@dp.message(FinalCheck.views)
async def final_check_views(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        views = int(message.text.strip())
        if views < 0:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Введи целое неотрицательное число.")
        return

    data = await state.get_data()
    video_id = data.get("check_video_id")

    video = db.execute(
        "SELECT user_id, rate, status FROM videos WHERE id=?",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "waiting":
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    uid = video["user_id"]

    amount = (
        Decimal(video["rate"]) * Decimal(views) / Decimal(10000)
    ).quantize(Decimal("0.01"))

    try:
        db.execute("BEGIN IMMEDIATE")

        cursor = db.execute(
            """UPDATE videos
            SET status='paid', views=?, reward=?
            WHERE id=? AND status='waiting'""",
            (views, str(amount), video_id)
        )

        if cursor.rowcount != 1:
            db.rollback()
            await message.answer("Заявка уже обработана.")
            await state.clear()
            return

        new_balance = balance(uid) + amount

        db.execute(
            "UPDATE users SET balance=? WHERE tg_id=?",
            (str(new_balance), uid)
        )

        add_transaction(
            uid, amount, f"Оплата за ролик №{video_id}"
        )

        db.commit()

    except Exception as e:
        db.rollback()
        print("ОШИБКА НАЧИСЛЕНИЯ:", repr(e))
        await message.answer(
            f"❌ Ошибка начисления: {type(e).__name__}: {e}"
        )
        await state.clear()
        return

    delivered = await notify_user(
        uid,
        f"🎉 Проверка ролика №{video_id} завершена!\n\n"
        f"Просмотры: {views:,}\n"
        f"Начислено: {money(amount)}\n"
        f"Твой новый баланс: {money(new_balance)}"
    )

    if delivered:
        await message.answer(
            f"✅ Ролик №{video_id} оплачен.\n"
            f"Начислено: {money(amount)}\n"
            f"Баланс: {money(new_balance)}\n"
            "Уведомление отправлено."
        )
    else:
        await message.answer(
            f"⚠️ Деньги начислены: {money(amount)}\n"
            f"Баланс: {money(new_balance)}\n"
            "Сообщение не доставлено. Проверь логи Railway."
        )

    await state.clear()
    
    
        
# ================= ЗАКРЫТИЕ БЕЗ ОПЛАТЫ =================

@dp.callback_query(F.data.startswith("expire:"))
async def expire_video(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    video_id = int(call.data.split(":")[1])

    cursor = db.execute(
        """UPDATE videos SET status='expired'
        WHERE id=? AND status='waiting'""",
        (video_id,)
    )
    db.commit()

    if cursor.rowcount:
        video = db.execute(
            "SELECT user_id FROM videos WHERE id=?",
            (video_id,)
        ).fetchone()

        await notify_user(
            video["user_id"],
            f"ℹ️ Проверка ролика №{video_id} завершена без начисления."
        )
        await call.message.answer(
            "Заявка закрыта без оплаты."
        )
    else:
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await call.answer("Готово")


# ================= БАЛАНС =================

@dp.callback_query(F.data == "balance")
async def balance_button(call: CallbackQuery):
    await call.message.answer(
        f"💰 Твой баланс: "
        f"<b>{money(balance(call.from_user.id))}</b>",
        reply_markup=main_menu()
    )
    await call.answer()


@dp.message(Command("balance"))
async def balance_command(message: Message):
    await message.answer(
        f"💰 Твой баланс: "
        f"<b>{money(balance(message.from_user.id))}</b>",
        reply_markup=main_menu()
    )


# ================= МОИ ЗАЯВКИ =================

@dp.callback_query(F.data == "videos")
async def my_videos(call: CallbackQuery):
    rows = db.execute(
        """SELECT id, category, platform, status, views, reward
        FROM videos WHERE user_id=?
        ORDER BY id DESC LIMIT 10""",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer("У тебя пока нет заявок.")
    else:
        text = "📋 <b>Твои последние заявки:</b>\n\n"

        for row in rows:
            text += (
                f"№{row['id']} — {html.escape(row['category'])}\n"
                f"Платформа: {html.escape(row['platform'])}\n"
                f"Статус: {html.escape(row['status'])}\n"
                f"Просмотры: {row['views']}\n"
                f"Начислено: {money(row['reward'])}\n\n"
            )

        await call.message.answer(text)

    await call.answer()


# ================= ИСТОРИЯ =================

@dp.callback_query(F.data == "history")
async def history_button(call: CallbackQuery):
    rows = db.execute(
        """SELECT amount, description, created_at
        FROM transactions WHERE user_id=?
        ORDER BY id DESC LIMIT 15""",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer("📜 История пока пустая.")
    else:
        text = "📜 <b>Последние операции:</b>\n\n"

        for row in rows:
            date = row["created_at"][:10]
            text += (
                f"💵 {money(row['amount'])}\n"
                f"📝 {html.escape(row['description'])}\n"
                f"📅 {date}\n\n"
            )

        await call.message.answer(text)

    await call.answer()


# ================= ВЫВОД СРЕДСТВ =================

@dp.callback_query(F.data == "withdraw")
async def withdraw_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    current = balance(uid)

    if current < MIN_WITHDRAW:
        await call.answer(
            f"Минимальная сумма вывода {money(MIN_WITHDRAW)}",
            show_alert=True
        )
        return

    await state.clear()
    await state.set_state(Withdraw.amount)

    await call.message.answer(
        f"💳 Твой баланс: {money(current)}\n"
        f"Минимальный вывод: {money(MIN_WITHDRAW)}\n\n"
        "Введи сумму вывода:",
        reply_markup=cancel_keyboard()
    )
    await call.answer()


@dp.message(Withdraw.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(message.text.replace(",", ".").strip())
        if amount < MIN_WITHDRAW or amount > balance(message.from_user.id):
            raise ValueError
    except Exception:
        await message.answer(
            f"Введи корректную сумму от {money(MIN_WITHDRAW)} "
            f"до {money(balance(message.from_user.id))}."
        )
        return

    await state.update_data(amount=str(amount))
    await state.set_state(Withdraw.address)

    await message.answer(
        "Отправь адрес кошелька для получения выплаты:",
        reply_markup=cancel_keyboard()
    )


@dp.message(Withdraw.address)
async def withdraw_address(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Отправь адрес текстом.")
        return

    address = message.text.strip()

    if len(address) < 10 or len(address) > 200:
        await message.answer("Проверь адрес и отправь ещё раз.")
        return

    data = await state.get_data()
    amount = Decimal(data["amount"])
    uid = message.from_user.id

    if balance(uid) < amount:
        await message.answer("Недостаточно средств на балансе.")
        await state.clear()
        return

    db.execute(
        "UPDATE users SET balance=? WHERE tg_id=?",
        (str(balance(uid) - amount), uid)
    )

    cursor = db.execute(
        """INSERT INTO withdrawals
        (user_id, amount, address, status, created_at)
        VALUES (?, ?, ?, 'pending', ?)""",
        (uid, str(amount), address, now())
    )
    db.commit()

    wid = cursor.lastrowid

    add_transaction(
        uid, -amount, f"Резервирование вывода №{wid}"
    )

    await message.answer(
        f"✅ Запрос на вывод №{wid} отправлен!\n"
        f"Сумма: {money(amount)}\n"
        "Ожидай проверки администратора.",
        reply_markup=main_menu()
    )

    await notify_admins(
        f"💳 <b>НОВЫЙ ЗАПРОС НА ВЫВОД №{wid}</b>\n\n"
        f"Пользователь: <code>{uid}</code>\n"
        f"Сумма: {money(amount)}\n"
        f"Адрес: <code>{html.escape(address)}</code>",
        withdrawal_keyboard(wid)
    )

    await state.clear()


# ================= ПОДТВЕРЖДЕНИЕ ВЫПЛАТЫ =================

@dp.callback_query(F.data.startswith("wdapprove:"))
async def approve_withdrawal(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    wid = int(call.data.split(":")[1])

    row = db.execute(
        "SELECT user_id, amount, status FROM withdrawals WHERE id=?",
        (wid,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await call.answer("Запрос уже обработан.", show_alert=True)
        return

    db.execute(
        """UPDATE withdrawals SET status='approved'
        WHERE id=? AND status='pending'""",
        (wid,)
    )
    db.commit()

    await notify_user(
        row["user_id"],
        f"✅ Выплата №{wid} подтверждена.\n"
        f"Сумма: {money(row['amount'])}"
    )

    await call.message.answer(
        f"✅ Выплата №{wid} отмечена как выполненная."
    )
    await call.answer("Готово")


# ================= ОТКЛОНЕНИЕ ВЫПЛАТЫ =================

@dp.callback_query(F.data.startswith("wdreject:"))
async def reject_withdrawal(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return

    wid = int(call.data.split(":")[1])

    row = db.execute(
        "SELECT user_id, amount, status FROM withdrawals WHERE id=?",
        (wid,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await call.answer("Запрос уже обработан.", show_alert=True)
        return

    db.execute(
        """UPDATE withdrawals SET status='rejected'
        WHERE id=? AND status='pending'""",
        (wid,)
    )
    db.commit()

    add_balance(
        row["user_id"],
        Decimal(row["amount"]),
        f"Возврат отклонённого вывода №{wid}"
    )

    await notify_user(
        row["user_id"],
        f"❌ Запрос на вывод №{wid} отклонён.\n"
        f"{money(row['amount'])} возвращены на баланс."
    )

    await call.message.answer(
        f"Запрос №{wid} отклонён. Средства возвращены."
    )
    await call.answer("Готово")


# ================= АДМИН-ПАНЕЛЬ =================

@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = (message.text or "").split()

    if len(parts) == 1:
        users = db.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

        videos = db.execute(
            "SELECT COUNT(*) FROM videos"
        ).fetchone()[0]

        refs = db.execute(
            "SELECT COUNT(*) FROM referrals"
        ).fetchone()[0]

        pending = db.execute(
            "SELECT COUNT(*) FROM withdrawals WHERE status='pending'"
        ).fetchone()[0]

        await message.answer(
            "🛠 <b>АДМИН-ПАНЕЛЬ</b>\n\n"
            f"👥 Пользователей: {users}\n"
            f"📹 Заявок: {videos}\n"
            f"🔗 Рефералов: {refs}\n"
            f"💳 Ожидают вывода: {pending}\n\n"
            "Для просмотра пользователя:\n"
            "<code>/admin ID</code>"
        )
        return

    try:
        uid = int(parts[1])
    except ValueError:
        await message.answer("Укажи правильный ID пользователя.")
        return

    user = db.execute(
        "SELECT * FROM users WHERE tg_id=?",
        (uid,)
    ).fetchone()

    if not user:
        await message.answer("Пользователь не найден.")
        return

    videos = db.execute(
        "SELECT COUNT(*) FROM videos WHERE user_id=?",
        (uid,)
    ).fetchone()[0]

    refs = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (uid,)
    ).fetchone()[0]

    await message.answer(
        f"👤 <b>Пользователь</b>\n\n"
        f"ID: <code>{uid}</code>\n"
        f"Username: @{html.escape(user['username'] or 'нет')}\n"
        f"Имя: {html.escape(user['first_name'] or 'нет')}\n"
        f"Баланс: {money(user['balance'])}\n"
        f"Заявок: {videos}\n"
        f"Рефералов: {refs}"
    )


# ================= ЗАПУСК =================

async def main():
    # Миграция старой таблицы referrals
    columns = [
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(referrals)"
        ).fetchall()
    ]

    if "created_at" not in columns:
        db.execute(
            "ALTER TABLE referrals ADD COLUMN created_at TEXT"
        )
        db.commit()

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="submit", description="Подать ролик"),
        BotCommand(command="balance", description="Мой баланс"),
        BotCommand(command="ref", description="Реферальная ссылка"),
        BotCommand(command="cancel", description="Отменить действие"),
        BotCommand(command="admin", description="Админ-панель")
    ])

    asyncio.create_task(reminder_worker())

    print("Lollypop VPN бот запущен!")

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
                                  
