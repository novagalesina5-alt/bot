import asyncio
import os
import sqlite3
import html
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, BotCommand,
    InlineKeyboardMarkup, InlineKeyboardButton
)

# ================= НАСТРОЙКИ =================

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
DB_PATH = os.getenv("DB_PATH", "bot.db")

REF_REWARD = Decimal("2")
MIN_WITHDRAW = Decimal("30")

RATES = {
    "VPN": {"TikTok": Decimal("5"), "YouTube Shorts": Decimal("2.5")},
    "AI-контент": {"TikTok": Decimal("3"), "YouTube Shorts": Decimal("1.5")},
    "Нарезки": {"TikTok": Decimal("2"), "YouTube Shorts": Decimal("1")}
}

if not TOKEN or not ADMIN_IDS:
    raise RuntimeError("Укажи BOT_TOKEN и ADMIN_IDS в Railway Variables")

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

# ================= БАЗА ДАННЫХ =================

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    balance TEXT NOT NULL DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS referrals (
    user_id INTEGER PRIMARY KEY,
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
db.commit()


# ================= ВСПОМОГАТЕЛЬНОЕ =================

def now():
    return datetime.now(timezone.utc).isoformat()


def money(value):
    return f"${Decimal(str(value)):,.2f}"


def get_user(uid, username=None):
    db.execute(
        "INSERT OR IGNORE INTO users(tg_id, username) VALUES(?, ?)",
        (uid, username)
    )
    if username:
        db.execute(
            "UPDATE users SET username=? WHERE tg_id=?",
            (username, uid)
        )
    db.commit()
    return db.execute(
        "SELECT * FROM users WHERE tg_id=?", (uid,)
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
    amount = Decimal(str(amount))
    get_user(uid)
    new_balance = balance(uid) + amount

    db.execute(
        "UPDATE users SET balance=? WHERE tg_id=?",
        (str(new_balance), uid)
    )
    db.commit()
    add_transaction(uid, amount, description)


async def notify_user(uid, text):
    try:
        await bot.send_message(uid, text)
        print(f"Уведомление доставлено: {uid}")
        return True
    except Exception as e:
        print(f"Ошибка уведомления {uid}: {repr(e)}")
        return False


async def notify_admins(text, keyboard=None):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=keyboard)
        except Exception as e:
            print(f"Ошибка отправки админу {admin}: {repr(e)}")


def is_admin(uid):
    return uid in ADMIN_IDS


# ================= КЛАВИАТУРЫ =================

def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📤 Подать ролик", callback_data="submit")],
        [
            InlineKeyboardButton(text="💰 Баланс", callback_data="balance"),
            InlineKeyboardButton(text="👥 Рефералы", callback_data="ref")
        ],
        [
            InlineKeyboardButton(text="📋 Мои заявки", callback_data="videos"),
            InlineKeyboardButton(text="📜 История", callback_data="history")
        ],
        [InlineKeyboardButton(text="💳 Запросить вывод", callback_data="withdraw")]
    ])


def cancel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]
    ])


def category_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"cat:{x}")]
        for x in RATES
    ] + [[InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]])


def platform_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x, callback_data=f"platform:{x}")]
        for x in ("TikTok", "YouTube Shorts")
    ] + [[InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]])


def video_admin_keyboard(vid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"accept:{vid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject:{vid}")
    ]])


def final_keyboard(vid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💵 Начислить", callback_data=f"final:{vid}"),
        InlineKeyboardButton(text="Закрыть без оплаты", callback_data=f"expire:{vid}")
    ]])


def withdrawal_keyboard(wid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Выплачено", callback_data=f"wdapprove:{wid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wdreject:{wid}")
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


# ================= СТАРТ =================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    get_user(uid, message.from_user.username)

    args = message.text.split(maxsplit=1)

    if len(args) > 1 and args[1].isdigit():
        referrer = int(args[1])

        if referrer != uid:
            exists = db.execute(
                "SELECT 1 FROM referrals WHERE user_id=?", (uid,)
            ).fetchone()

            if not exists and db.execute(
                "SELECT 1 FROM users WHERE tg_id=?", (referrer,)
            ).fetchone():
                db.execute(
                    "INSERT INTO referrals(user_id,referrer_id) VALUES(?,?)",
                    (uid, referrer)
                )
                db.commit()
                add_balance(
                    referrer, REF_REWARD,
                    f"Реферальный бонус за пользователя {uid}"
                )
                await notify_user(
                    referrer,
                    f"🎉 Новый реферал! Начислено {money(REF_REWARD)}."
                )

    await message.answer(
        "👋 Добро пожаловать!\n\n" + await dashboard(uid),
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
        "Действие отменено.\n\n" + await dashboard(call.from_user.id),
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
        await message.answer("Ссылка должна начинаться с https://")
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
        "📩 После проверки ты получишь уведомление от бота.\n\n"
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
        await call.answer("Заявка уже обработана.", show_alert=True)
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
        "Ролик принят на проверку. Через 7 дней администратору "
        "будет отправлено напоминание о проверке просмотров."
    )

    await call.message.answer(
        "✅ Заявка принята.\n"
        + ("Пользователь уведомлён." if delivered
           else "Не удалось отправить уведомление пользователю.")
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
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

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
        """UPDATE videos
        SET status='rejected', rejection_reason=?
        WHERE id=? AND status='pending'""",
        (reason, video_id)
    )
    db.commit()

    delivered = await notify_user(
        video["user_id"],
        f"❌ Твоя заявка №{video_id} отклонена.\n\n"
        f"Причина: {html.escape(reason)}"
    )

    await message.answer(
        "Заявка отклонена. "
        + ("Пользователь уведомлён." if delivered
           else "Уведомление пользователю не доставлено.")
    )
    await state.clear()


# ================= НАПОМИНАНИЕ ЧЕРЕЗ 7 ДНЕЙ =================

async def reminder_worker():
    while True:
        try:
            limit = datetime.now(timezone.utc) - timedelta(days=7)

            videos = db.execute(
                """SELECT id, user_id, video_url, accepted_at
                FROM videos
                WHERE status='waiting' AND reminder_sent=0
                """
            ).fetchall()

            for video in videos:
                if not video["accepted_at"]:
                    continue

                try:
                    accepted_at = datetime.fromisoformat(video["accepted_at"])
                    if accepted_at.tzinfo is None:
                        accepted_at = accepted_at.replace(tzinfo=timezone.utc)
                except Exception:
                    continue

                if accepted_at <= limit:
                    await notify_admins(
                        f"⏰ <b>ПОРА ПРОВЕРИТЬ РОЛИК №{video['id']}</b>\n\n"
                        f"Пользователь ID: <code>{video['user_id']}</code>\n"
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
    video_id = data["check_video_id"]

    video = db.execute(
        """SELECT user_id, rate, status
        FROM videos WHERE id=?""",
        (video_id,)
    ).fetchone()

    if not video or video["status"] != "waiting":
        await message.answer("Заявка уже обработана.")
        await state.clear()
        return

    amount = (
        Decimal(video["rate"]) * Decimal(views) / Decimal(10000)
    ).quantize(Decimal("0.01"))

    db.execute(
        """UPDATE videos
        SET status='paid', views=?, reward=?
        WHERE id=? AND status='waiting'""",
        (views, str(amount), video_id)
    )
    db.commit()

    add_balance(
        video["user_id"], amount,
        f"Оплата за ролик №{video_id}"
    )

    delivered = await notify_user(
        video["user_id"],
        f"💰 Ролик №{video_id} проверен!\n\n"
        f"Просмотры: {views:,}\n"
        f"Начислено: {money(amount)}"
    )

    await message.answer(
        f"✅ Проверка завершена.\n"
        f"Просмотры: {views:,}\n"
        f"Начислено: {money(amount)}\n"
        f"Уведомление: {'доставлено' if delivered else 'не доставлено'}"
    )
    await state.clear()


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
        await call.message.answer("Заявка закрыта без оплаты.")
    else:
        await call.answer("Заявка уже обработана.", show_alert=True)
        return

    await call.answer("Готово")

# ================= БАЛАНС =================

@dp.callback_query(F.data == "balance")
async def balance_button(call: CallbackQuery):
    await call.message.answer(
        f"💰 Твой баланс: <b>{money(balance(call.from_user.id))}</b>",
        reply_markup=main_menu()
    )
    await call.answer()


@dp.message(Command("balance"))
async def balance_command(message: Message):
    await message.answer(
        f"💰 Твой баланс: <b>{money(balance(message.from_user.id))}</b>",
        reply_markup=main_menu()
    )


# ================= РЕФЕРАЛЫ =================

async def referral_info(uid):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start={uid}"

    count = db.execute(
        "SELECT COUNT(*) FROM referrals WHERE referrer_id=?",
        (uid,)
    ).fetchone()[0]

    earned = db.execute(
        """SELECT COALESCE(SUM(CAST(amount AS REAL)), 0)
        FROM transactions
        WHERE user_id=? AND description LIKE 'Реферальный бонус%'""",
        (uid,)
    ).fetchone()[0]

    return (
        f"👥 Твои рефералы: <b>{count}</b>\n"
        f"💰 Заработано с рефералов: <b>{money(earned)}</b>\n\n"
        f"Твоя ссылка:\n<code>{link}</code>\n\n"
        f"За каждого приглашённого пользователя начисляется "
        f"{money(REF_REWARD)}."
    )


@dp.callback_query(F.data == "ref")
async def ref_button(call: CallbackQuery):
    await call.message.answer(await referral_info(call.from_user.id))
    await call.answer()


@dp.message(Command("ref"))
async def ref_command(message: Message):
    await message.answer(await referral_info(message.from_user.id))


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
        ORDER BY id DESC LIMIT 10""",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer("История пока пустая.")
    else:
        text = "📜 <b>Последние операции:</b>\n\n"
        for row in rows:
            text += (
                f"{money(row['amount'])} — "
                f"{html.escape(row['description'])}\n"
                f"<i>{html.escape(row['created_at'][:16])}</i>\n\n"
            )
        await call.message.answer(text)

    await call.answer()


# ================= ВЫВОД СРЕДСТВ =================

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

    await state.set_state(Withdraw.amount)
    await call.message.answer(
        f"💳 Доступно: {money(current)}\n"
        f"Минимальный вывод: {money(MIN_WITHDRAW)}\n\n"
        "Введи сумму вывода в долларах:",
        reply_markup=cancel_keyboard()
    )
    await call.answer()


@dp.message(Withdraw.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(message.text.replace(",", ".").replace("$", "").strip())
        if not amount.is_finite() or amount < MIN_WITHDRAW:
            raise ValueError
    except (InvalidOperation, ValueError, AttributeError):
        await message.answer(
            f"Введи корректную сумму. Минимум {money(MIN_WITHDRAW)}."
        )
        return

    if amount > balance(message.from_user.id):
        await message.answer("Недостаточно средств на балансе.")
        return

    await state.update_data(withdraw_amount=str(amount))
    await state.set_state(Withdraw.address)
    await message.answer(
        "Отправь реквизиты для получения выплаты:",
        reply_markup=cancel_keyboard()
    )


@dp.message(Withdraw.address)
async def withdraw_address(message: Message, state: FSMContext):
    if not message.text or len(message.text.strip()) < 3:
        await message.answer("Отправь корректные реквизиты текстом.")
        return

    data = await state.get_data()
    amount = Decimal(data["withdraw_amount"])
    address = message.text.strip()
    uid = message.from_user.id

    if amount > balance(uid):
        await message.answer("Недостаточно средств на балансе.")
        await state.clear()
        return

    # Резервируем сумму, чтобы нельзя было запросить её повторно.
    add_balance(uid, -amount, "Резерв средств для вывода")

    cursor = db.execute(
        """INSERT INTO withdrawals
        (user_id, amount, address, status, created_at)
        VALUES (?, ?, ?, 'pending', ?)""",
        (uid, str(amount), address, now())
    )
    db.commit()
    wid = cursor.lastrowid

    await message.answer(
        f"✅ Запрос на вывод №{wid} создан.\n"
        f"Сумма: {money(amount)}\n"
        "Ожидай решения администратора.",
        reply_markup=main_menu()
    )

    await notify_admins(
        f"💳 <b>НОВЫЙ ЗАПРОС НА ВЫВОД №{wid}</b>\n\n"
        f"Пользователь: <code>{uid}</code>\n"
        f"Сумма: {money(amount)}\n"
        f"Реквизиты: {html.escape(address)}",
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
        "UPDATE withdrawals SET status='approved' WHERE id=? AND status='pending'",
        (wid,)
    )
    db.commit()

    await notify_user(
        row["user_id"],
        f"✅ Выплата №{wid} подтверждена.\n"
        f"Сумма: {money(row['amount'])}"
    )

    await call.message.answer(f"✅ Выплата №{wid} отмечена как выполненная.")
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
        "UPDATE withdrawals SET status='rejected' WHERE id=? AND status='pending'",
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
        f"Запрос №{wid} отклонён. Средства возвращены пользователю."
    )
    await call.answer("Готово")


# ================= АДМИН-ПАНЕЛЬ =================

@dp.message(Command("admin"))
async def admin_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    users = db.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    videos = db.execute(
        "SELECT COUNT(*) FROM videos"
    ).fetchone()[0]

    pending = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='pending'"
    ).fetchone()[0]

    waiting = db.execute(
        "SELECT COUNT(*) FROM videos WHERE status='waiting'"
    ).fetchone()[0]

    withdrawals = db.execute(
        "SELECT COUNT(*) FROM withdrawals WHERE status='pending'"
    ).fetchone()[0]

    await message.answer(
        "🛠 <b>АДМИН-ПАНЕЛЬ</b>\n\n"
        f"Пользователей: {users}\n"
        f"Всего роликов: {videos}\n"
        f"Новых заявок: {pending}\n"
        f"Ждут проверки: {waiting}\n"
        f"Запросов на вывод: {withdrawals}\n\n"
        "Команды:\n"
        "/addmoney ID СУММА — начислить деньги\n"
        "/user ID — информация о пользователе"
    )


# ================= НАЧИСЛЕНИЕ ДЕНЕГ =================

@dp.message(Command("addmoney"))
async def addmoney_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split()

    if len(parts) != 3:
        await message.answer("Формат: /addmoney ID СУММА")
        return

    try:
        uid = int(parts[1])
        amount = Decimal(parts[2].replace(",", "."))
        if not amount.is_finite() or amount <= 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        await message.answer("Неверный ID или сумма.")
        return

    exists = db.execute(
        "SELECT 1 FROM users WHERE tg_id=?",
        (uid,)
    ).fetchone()

    if not exists:
        await message.answer("Пользователь не найден.")
        return

    add_balance(uid, amount, "Ручное начисление администратора")

    await message.answer(
        f"✅ Начислено {money(amount)} пользователю {uid}."
    )
    await notify_user(
        uid,
        f"💰 Администратор начислил тебе {money(amount)}."
    )


# ================= ИНФОРМАЦИЯ О ПОЛЬЗОВАТЕЛЕ =================

@dp.message(Command("user"))
async def user_command(message: Message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: /user ID")
        return

    uid = int(parts[1])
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

    await message.answer(
        f"👤 Пользователь: <code>{uid}</code>\n"
        f"Username: @{html.escape(user['username'] or 'нет')}\n"
        f"Баланс: {money(user['balance'])}\n"
        f"Заявок: {videos}"
    )


# ================= ЗАПУСК =================

async def main():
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

    print("Бот запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        db.close()
