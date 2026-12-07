
import asyncio
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder


# ================= НАСТРОЙКИ =================

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()
}
GROUP_ID = int(os.environ["GROUP_ID"])

REF_REWARD = Decimal(os.getenv("REF_REWARD", "2"))
MIN_WITHDRAW = Decimal(os.getenv("MIN_WITHDRAW", "30"))
DB_PATH = os.getenv("DB_PATH", "bot.db")

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row

router = Router()


# ================= БАЗА ДАННЫХ =================

db.executescript("""
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT,
    ref_code TEXT UNIQUE NOT NULL,
    referrer_id INTEGER,
    balance TEXT NOT NULL DEFAULT '0'
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    amount TEXT NOT NULL,
    address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS invites (
    link TEXT PRIMARY KEY,
    referrer_id INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS joins (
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
    video_url TEXT,
    file_id TEXT,
    media_type TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    submitted_at TEXT NOT NULL,
    accepted_at TEXT,
    reminder_sent INTEGER NOT NULL DEFAULT 0,
    rejection_reason TEXT
);
""")
db.commit()


# ================= СТАВКИ =================

RATES = {
    "vpn": {
        "TikTok": Decimal("5"),
        "YouTube Shorts": Decimal("2.5")
    },
    "ai": {
        "TikTok": Decimal("3"),
        "YouTube Shorts": Decimal("1.5")
    },
    "clips": {
        "TikTok": Decimal("2"),
        "YouTube Shorts": Decimal("1")
    }
}

CATEGORIES = {
    "vpn": "🔐 VPN",
    "ai": "🤖 ИИ-контент",
    "clips": "♻️ Перезаливы и нарезки"
}


# ================= СОСТОЯНИЯ =================

class Withdraw(StatesGroup):
    amount = State()
    address = State()


class SubmitVideo(StatesGroup):
    category = State()
    platform = State()
    video = State()


class RejectVideo(StatesGroup):
    reason = State()

# ================= УНИВЕРСАЛЬНАЯ ОТМЕНА =================

def cancel_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(
        text="❌ Отмена",
        callback_data="global:cancel"
    )
    return kb.as_markup()


@router.callback_query(F.data == "global:cancel")
async def global_cancel(
    cb: CallbackQuery,
    state: FSMContext
):
    current_state = await state.get_state()

    if not current_state:
        return await cb.answer(
            "Нет активного действия",
            show_alert=True
        )

    await state.clear()

    await cb.message.answer(
        "❌ Действие отменено.",
        reply_markup=main_menu()
    )

    await cb.answer("Отменено")


# ================= КЛАВИАТУРЫ С ОТМЕНОЙ =================

def category_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔐 VPN", callback_data="video:cat:vpn")
    kb.button(text="🤖 ИИ-контент", callback_data="video:cat:ai")
    kb.button(text="♻️ Перезаливы и нарезки", callback_data="video:cat:clips")
    kb.button(text="❌ Отмена", callback_data="global:cancel")
    kb.adjust(1)
    return kb.as_markup()


def platform_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎵 TikTok", callback_data="video:platform:tiktok")
    kb.button(text="▶️ YouTube Shorts", callback_data="video:platform:shorts")
    kb.button(text="❌ Отмена", callback_data="global:cancel")
    kb.adjust(1)
    return kb.as_markup()


# ================= ПРИМЕРЫ СООБЩЕНИЙ С ОТМЕНОЙ =================

# При запросе ссылки или видео:
#
# await cb.message.answer(
#     "Пришлите ссылку или видеофайл:",
#     reply_markup=cancel_keyboard()
# )
#
# При запросе суммы:
#
# await message.answer(
#     "Введите сумму вывода:",
#     reply_markup=cancel_keyboard()
# )
#
# При запросе адреса:
#
# await message.answer(
#     "Введите USDT-адрес:",
#     reply_markup=cancel_keyboard()
# )
#
# При запросе причины отклонения:
#
# await cb.message.answer(
#     "Укажите причину отклонения:",
#     reply_markup=cancel_keyboard()
# )


# ================= ПОЛЬЗОВАТЕЛИ =================

def get_user(tg_id: int):
    return db.execute(
        "SELECT * FROM users WHERE tg_id = ?", (tg_id,)
    ).fetchone()


def ensure_user(tg_id: int, username: str | None):
    if not get_user(tg_id):
        db.execute(
            "INSERT INTO users (tg_id, username, ref_code) VALUES (?, ?, ?)",
            (tg_id, username, secrets.token_urlsafe(6))
        )
        db.commit()
    else:
        db.execute(
            "UPDATE users SET username = ? WHERE tg_id = ?",
            (username, tg_id)
        )
        db.commit()


def credit(tg_id: int, amount: Decimal):
    ensure_user(tg_id, None)
    current = Decimal(get_user(tg_id)["balance"])

    db.execute(
        "UPDATE users SET balance = ? WHERE tg_id = ?",
        (str(current + amount), tg_id)
    )
    db.commit()


# ================= КЛАВИАТУРЫ =================

def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎬 Сдать ролик на выплату", callback_data="submit_video")
    kb.button(text="💰 Мой баланс", callback_data="balance")
    kb.button(text="🔗 Моя реферальная ссылка", callback_data="ref")
    kb.button(text="💸 Вывести средства", callback_data="withdraw")
    kb.adjust(1)
    return kb.as_markup()


def category_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔐 VPN", callback_data="video:cat:vpn")
    kb.button(text="🤖 ИИ-контент", callback_data="video:cat:ai")
    kb.button(text="♻️ Перезаливы и нарезки", callback_data="video:cat:clips")
    kb.button(text="✖️ Отмена", callback_data="video:cancel")
    kb.adjust(1)
    return kb.as_markup()


def platform_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎵 TikTok", callback_data="video:platform:tiktok")
    kb.button(text="▶️ YouTube Shorts", callback_data="video:platform:shorts")
    kb.button(text="✖️ Отмена", callback_data="video:cancel")
    kb.adjust(1)
    return kb.as_markup()


def admin_video_keyboard(video_id: int, rate: Decimal):
    kb = InlineKeyboardBuilder()
    kb.button(
        text=f"✅ Принять (+{rate})",
        callback_data=f"video:accept:{video_id}"
    )
    kb.button(
        text="❌ Отклонить",
        callback_data=f"video:reject:{video_id}"
    )
    kb.adjust(2)
    return kb.as_markup()


def final_check_keyboard(video_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(
        text="✅ Всё ок, начислить",
        callback_data=f"video:pay:{video_id}"
    )
    kb.button(
        text="❌ Удалён, не платить",
        callback_data=f"video:expire:{video_id}"
    )
    kb.adjust(1)
    return kb.as_markup()


# ================= СТАРТ =================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    ensure_user(message.from_user.id, message.from_user.username)

    await message.answer(
        "🐣 Добро пожаловать! Здесь можно подавать видео на выплату, "
        "получать бонусы за приглашённых, выводить их в USDT 💸",
        reply_markup=main_menu()
    )


@router.message(F.sticker)
async def sticker_reply(message: Message):
    if message.from_user.id in ADMIN_IDS:
        return await message.answer(
            f"file_id: {message.sticker.file_id}"
        )
    await message.answer_sticker(message.sticker.file_id)


# ================= БАЛАНС =================

@router.callback_query(F.data == "balance")
async def show_balance(cb: CallbackQuery):
    ensure_user(cb.from_user.id, cb.from_user.username)
    balance = get_user(cb.from_user.id)["balance"]

    await cb.message.answer(
        f"💰 Ваш баланс: {balance} USDT"
    )
    await cb.answer()


# ================= РЕФЕРАЛЬНАЯ СИСТЕМА =================

@router.callback_query(F.data == "ref")
async def show_ref(cb: CallbackQuery, bot: Bot):
    ensure_user(cb.from_user.id, cb.from_user.username)

    row = db.execute(
        "SELECT link FROM invites WHERE referrer_id = ?",
        (cb.from_user.id,)
    ).fetchone()

    if row:
        link = row["link"]
    else:
        obj = await bot.create_chat_invite_link(
            GROUP_ID,
            name=str(cb.from_user.id)
        )
        link = obj.invite_link

        db.execute(
            "INSERT INTO invites (link, referrer_id) VALUES (?, ?)",
            (link, cb.from_user.id)
        )
        db.commit()

    invited = db.execute(
        "SELECT COUNT(*) FROM joins WHERE referrer_id = ?",
        (cb.from_user.id,)
    ).fetchone()[0]

    balance = get_user(cb.from_user.id)["balance"]

    await cb.message.answer(
        f"Ваша ссылка в группу:\n{link}\n\n"
        f"Приглашено: {invited} 👥\n"
        f"Баланс: {balance} USDT 💸"
    )
    await cb.answer()


# ================= ПОДАЧА ВИДЕО =================

@router.callback_query(F.data == "submit_video")
async def submit_start(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(SubmitVideo.category)

    await cb.message.answer(
        "🎬 Выберите категорию:\n\n"
        "Ставка за 10 000 просмотров:",
        reply_markup=category_keyboard()
    )
    await cb.answer()


@router.callback_query(F.data == "video:cancel")
async def video_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.answer(
        "Подача ролика отменена.",
        reply_markup=main_menu()
    )
    await cb.answer()


@router.callback_query(F.data.startswith("video:cat:"))
async def choose_category(cb: CallbackQuery, state: FSMContext):
    category = cb.data.split(":")[2]

    if category not in CATEGORIES:
        return await cb.answer("Ошибка категории", show_alert=True)

    await state.update_data(category=category)
    await state.set_state(SubmitVideo.platform)

    await cb.message.answer(
        f"Категория: {CATEGORIES[category]}\n\n"
        "📱 Выберите платформу:",
        reply_markup=platform_keyboard()
    )
    await cb.answer()


@router.callback_query(F.data.startswith("video:platform:"))
async def choose_platform(cb: CallbackQuery, state: FSMContext):
    platform_code = cb.data.split(":")[2]

    if platform_code == "tiktok":
        platform = "TikTok"
    elif platform_code == "shorts":
        platform = "YouTube Shorts"
    else:
        return await cb.answer("Ошибка платформы", show_alert=True)

    data = await state.get_data()
    category = data.get("category")

    if category not in RATES:
        await state.clear()
        return await cb.answer("Начните подачу заново", show_alert=True)

    rate = RATES[category][platform]

    await state.update_data(
        platform=platform,
        rate=str(rate)
    )
    await state.set_state(SubmitVideo.video)

    rules = (
        f"Категория: {CATEGORIES[category]}\n"
        f"Платформа: {platform}\n"
        f"Ставка: {rate} USDT за 10 000 просмотров.\n\n"
        "📋 Общие критерии:\n"
        "• Ролик опубликован публично и открывается по ссылке "
        "(или загружен файлом сюда).\n"
        "• Длительность от 15 секунд.\n"
        "• Ролик не удалён и не скрыт минимум 7 дней после публикации.\n"
        "• Без чужих водяных знаков.\n"
        "• Один и тот же ролик не принимается дважды.\n"
    )

    if category == "vpn":
        rules += (
            "\n🔐 Для VPN:\n"
            "• В ролике или описании названо или показано наше VPN-приложение.\n"
            "• Есть ссылка или реферальный код в описании.\n"
            "• Без ложных обещаний вроде «обходит всё» или "
            "«100% анонимность».\n"
        )

    rules += "\nПришлите ролик видеофайлом или ссылкой:"

    await cb.message.answer(rules)
    await cb.answer()


# ================= ПОЛУЧЕНИЕ ССЫЛКИ =================

@router.message(SubmitVideo.video, F.text)
async def receive_video_link(message: Message, state: FSMContext, bot: Bot):
    url = (message.text or "").strip()

    if not url.startswith(("https://", "http://")):
        return await message.answer(
            "Отправьте корректную ссылку, начинающуюся с https://"
        )

    data = await state.get_data()

    duplicate = db.execute(
        "SELECT id FROM videos WHERE video_url = ?",
        (url,)
    ).fetchone()

    if duplicate:
        return await message.answer(
            "❌ Этот ролик уже отправлялся на проверку."
        )

    await save_video(
        message,
        state,
        bot,
        data,
        video_url=url
    )


# ================= ПОЛУЧЕНИЕ ВИДЕОФАЙЛА =================

@router.message(SubmitVideo.video, F.video | F.document)
async def receive_video_file(message: Message, state: FSMContext, bot: Bot):
    if message.video:
        file_id = message.video.file_id
        media_type = "video"

        if message.video.duration < 15:
            return await message.answer(
                "❌ Длительность видео должна быть не менее 15 секунд."
            )

    elif message.document:
        if not (message.document.mime_type or "").startswith("video/"):
            return await message.answer(
                "Отправьте именно видеофайл."
            )

        file_id = message.document.file_id
        media_type = "document"

    else:
        return

    duplicate = db.execute(
        "SELECT id FROM videos WHERE file_id = ?",
        (file_id,)
    ).fetchone()

    if duplicate:
        return await message.answer(
            "❌ Этот ролик уже отправлялся на проверку."
        )

    data = await state.get_data()

    await save_video(
        message,
        state,
        bot,
        data,
        file_id=file_id,
        media_type=media_type
    )


# ================= СОХРАНЕНИЕ ЗАЯВКИ =================

async def save_video(
    message: Message,
    state: FSMContext,
    bot: Bot,
    data: dict,
    video_url=None,
    file_id=None,
    media_type=None
):
    category = data["category"]
    platform = data["platform"]
    rate = Decimal(data["rate"])

    cur = db.execute(
        """
        INSERT INTO videos (
            user_id, username, category, platform, rate,
            video_url, file_id, media_type, status, submitted_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            message.from_user.id,
            message.from_user.username,
            category,
            platform,
            str(rate),
            video_url,
            file_id,
            media_type,
            datetime.now(timezone.utc).isoformat()
        )
    )
    db.commit()

    video_id = cur.lastrowid

    await state.clear()

    await message.answer(
        f"🎬 Ролик #{video_id} отправлен на проверку ✅",
        reply_markup=main_menu()
    )

    username = message.from_user.username or "Без username"

    admin_text = (
        f"🎬 Ролик #{video_id}\n"
        f"Категория: {CATEGORIES[category]}\n"
        f"Платформа: {platform}\n"
        f"Ставка: {rate} USDT за 10 000 просмотров.\n"
        f"От: @{username} (ID {message.from_user.id})\n"
    )

    if video_url:
        admin_text += f"Ссылка: {video_url}\n"

    admin_text += (
        "\nПроверьте соответствие критериям, "
        "длительность и отсутствие повторной отправки."
    )

    for admin_id in ADMIN_IDS:
        try:
            if file_id:
                if media_type == "video":
                    await bot.send_video(
                        admin_id,
                        file_id,
                        caption=admin_text,
                        reply_markup=admin_video_keyboard(video_id, rate)
                    )
                else:
                    await bot.send_document(
                        admin_id,
                        file_id,
                        caption=admin_text,
                        reply_markup=admin_video_keyboard(video_id, rate)
                    )
            else:
                await bot.send_message(
                    admin_id,
                    admin_text,
                    reply_markup=admin_video_keyboard(video_id, rate)
                )
        except Exception as e:
            print(f"Ошибка отправки админу {admin_id}: {e}")


# ================= РЕШЕНИЕ АДМИНИСТРАТОРА =================

@router.callback_query(F.data.startswith("video:accept:"))
async def accept_video(cb: CallbackQuery, bot: Bot):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)

    video_id = int(cb.data.split(":")[2])

    row = db.execute(
        "SELECT * FROM videos WHERE id = ?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        return await cb.answer(
            "Заявка уже обработана",
            show_alert=True
        )

    accepted_at = datetime.now(timezone.utc).isoformat()

    db.execute(
        """
        UPDATE videos
        SET status = 'waiting_7_days', accepted_at = ?
        WHERE id = ? AND status = 'pending'
        """,
        (accepted_at, video_id)
    )
    db.commit()

    rate = Decimal(row["rate"])

    await bot.send_message(
        row["user_id"],
        f"Ролик #{video_id} принят ✅\n\n"
        f"💰 Ставка: {rate} USDT за 10 000 просмотров.\n\n"
        "Средства будут начислены через 7 дней, "
        "если ролик останется опубликованным."
    )

    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.answer("Ролик принят")


@router.callback_query(F.data.startswith("video:reject:"))
async def reject_video(cb: CallbackQuery, state: FSMContext):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)

    video_id = int(cb.data.split(":")[2])

    row = db.execute(
        "SELECT * FROM videos WHERE id = ?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        return await cb.answer(
            "Заявка уже обработана",
            show_alert=True
        )

    await state.clear()
    await state.update_data(video_id=video_id)
    await state.set_state(RejectVideo.reason)

    await cb.message.answer(
        f"Укажите причину отклонения ролика #{video_id}:"
    )
    await cb.answer()


@router.message(RejectVideo.reason, F.text)
async def reject_reason(message: Message, state: FSMContext, bot: Bot):
    if message.from_user.id not in ADMIN_IDS:
        return

    reason = message.text.strip()

    if not reason:
        return await message.answer("Укажите причину.")

    data = await state.get_data()
    video_id = data["video_id"]

    row = db.execute(
        "SELECT * FROM videos WHERE id = ?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await state.clear()
        return await message.answer("Заявка уже обработана.")

    db.execute(
        """
        UPDATE videos
        SET status = 'rejected', rejection_reason = ?
        WHERE id = ? AND status = 'pending'
        """,
        (reason, video_id)
    )
    db.commit()

    await state.clear()

    try:
        await bot.send_message(
            row["user_id"],
            f"Ролик #{video_id} не прошёл проверку ❌\n\n"
            f"Причина: {reason}\n\n"
            "Исправьте и сдайте снова."
        )
    except Exception:
        pass

    await message.answer(
        f"Ролик #{video_id} отклонён ❌"
    )


# ================= НАПОМИНАНИЕ ЧЕРЕЗ 7 ДНЕЙ =================

async def reminder_worker(bot: Bot):
    while True:
        try:
            now = datetime.now(timezone.utc)

            rows = db.execute(
                """
                SELECT * FROM videos
                WHERE status = 'waiting_7_days'
                AND reminder_sent = 0
                """
            ).fetchall()

            for row in rows:
                accepted_at = datetime.fromisoformat(row["accepted_at"])

                if now - accepted_at < timedelta(days=7):
                    continue

                rate = Decimal(row["rate"])

                keyboard = final_check_keyboard(row["id"])

                sent = False

                for admin_id in ADMIN_IDS:
                    try:
                        await bot.send_message(
                            admin_id,
                            f"⏰ Ролик #{row['id']}\n\n"
                            "Прошло 7 дней после принятия.\n"
                            "Проверьте, что ролик не удалён и "
                            "остаётся публичным.\n\n"
                            f"Категория: {CATEGORIES[row['category']]}\n"
                            f"Платформа: {row['platform']}\n"
                            f"Ставка: {rate} USDT.",
                            reply_markup=keyboard
                        )
                        sent = True
                    except Exception as e:
                        print(f"Ошибка напоминания: {e}")

                if sent:
                    db.execute(
                        "UPDATE videos SET reminder_sent = 1 WHERE id = ?",
                        (row["id"],)
                    )
                    db.commit()

        except Exception as e:
            print(f"Ошибка reminder_worker: {e}")

        await asyncio.sleep(60)



# ================= НАЧИСЛЕНИЕ ДЕНЕГ =================

@router.callback_query(F.data.startswith("video:pay:"))
async def pay_video(cb: CallbackQuery, bot: Bot):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)

    video_id = int(cb.data.split(":")[2])

    row = db.execute(
        "SELECT * FROM videos WHERE id = ?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "waiting_7_days":
        return await cb.answer(
            "Заявка уже обработана",
            show_alert=True
        )

    rate = Decimal(row["rate"])

    cur = db.execute(
        """
        UPDATE videos SET status = 'paid'
        WHERE id = ? AND status = 'waiting_7_days'
        """,
        (video_id,)
    )

    if cur.rowcount != 1:
        db.rollback()
        return await cb.answer("Заявка уже обработана", show_alert=True)

    current = Decimal(
        get_user(row["user_id"])["balance"]
    )

    db.execute(
        "UPDATE users SET balance = ? WHERE tg_id = ?",
        (str(current + rate), row["user_id"])
    )
    db.commit()

    await bot.send_message(
        row["user_id"],
        f"✅ Ролик #{video_id} проверен!\n\n"
        f"Начислено: {rate} USDT."
    )

    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.answer("Средства начислены")


# ================= ОТКАЗ В ВЫПЛАТЕ =================

@router.callback_query(F.data.startswith("video:expire:"))
async def expire_video(cb: CallbackQuery, bot: Bot):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)

    video_id = int(cb.data.split(":")[2])

    row = db.execute(
        "SELECT * FROM videos WHERE id = ?",
        (video_id,)
    ).fetchone()

    if not row or row["status"] != "waiting_7_days":
        return await cb.answer(
            "Заявка уже обработана",
            show_alert=True
        )

    cur = db.execute(
        """
        UPDATE videos SET status = 'expired'
        WHERE id = ? AND status = 'waiting_7_days'
        """,
        (video_id,)
    )

    if cur.rowcount != 1:
        db.rollback()
        return await cb.answer("Заявка уже обработана", show_alert=True)

    db.commit()

    await bot.send_message(
        row["user_id"],
        f"❌ Ролик #{video_id} не прошёл повторную проверку.\n"
        "Выплата не начислена."
    )

    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.answer("Выплата отменена")


# ================= ЗАПУСК БОТА =================

async def main():
    bot = Bot(token=BOT_TOKEN)

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    reminder_task = asyncio.create_task(
        reminder_worker(bot)
    )

    print("Бот запускается...")

    try:
        await dp.start_polling(bot)
    finally:
        reminder_task.cancel()

        try:
            await reminder_task
        except asyncio.CancelledError:
            pass

        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
    
