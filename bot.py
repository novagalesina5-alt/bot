import asyncio
import logging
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

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("Не задана переменная окружения BOT_TOKEN")

ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip()
}

GROUP_ID_RAW = os.getenv("GROUP_ID", "").strip()
GROUP_ID = int(GROUP_ID_RAW) if GROUP_ID_RAW else None

REF_REWARD = Decimal(os.getenv("REF_REWARD", "2"))
MIN_WITHDRAW = Decimal(os.getenv("MIN_WITHDRAW", "30"))
DB_PATH = os.getenv("DB_PATH", "bot.db")

if REF_REWARD < 0 or MIN_WITHDRAW <= 0:
    raise RuntimeError("REF_REWARD должен быть >= 0, MIN_WITHDRAW должен быть > 0")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("video-payout-bot")

router = Router()

# SQLite: WAL и busy_timeout уменьшают проблемы при кратковременной блокировке БД.
db = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA busy_timeout=30000")
db.execute("PRAGMA foreign_keys=ON")


# ================= БАЗА ДАННЫХ =================

db.executescript(
    """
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
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL DEFAULT ''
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
    """
)
db.commit()


# ================= СТАВКИ И КАТЕГОРИИ =================

RATES = {
    "vpn": {
        "TikTok": Decimal("5"),
        "YouTube Shorts": Decimal("2.5"),
    },
    "ai": {
        "TikTok": Decimal("3"),
        "YouTube Shorts": Decimal("1.5"),
    },
    "clips": {
        "TikTok": Decimal("2"),
        "YouTube Shorts": Decimal("1"),
    },
}

CATEGORIES = {
    "vpn": "🔐 VPN",
    "ai": "🤖 ИИ-контент",
    "clips": "♻️ Перезаливы и нарезки",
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


# ================= ПОЛЬЗОВАТЕЛИ И БАЛАНС =================

def get_user(tg_id: int):
    return db.execute(
        "SELECT * FROM users WHERE tg_id = ?", (tg_id,)
    ).fetchone()


def ensure_user(tg_id: int, username: str | None):
    row = get_user(tg_id)
    if row is None:
        db.execute(
            "INSERT INTO users (tg_id, username, ref_code) VALUES (?, ?, ?)",
            (tg_id, username, secrets.token_urlsafe(8)),
        )
    else:
        db.execute(
            "UPDATE users SET username = ? WHERE tg_id = ?",
            (username, tg_id),
        )
    db.commit()


def credit(tg_id: int, amount: Decimal):
    if amount <= 0:
        raise ValueError("Сумма начисления должна быть положительной")
    ensure_user(tg_id, None)
    current = Decimal(get_user(tg_id)["balance"])
    db.execute(
        "UPDATE users SET balance = ? WHERE tg_id = ?",
        (str(current + amount), tg_id),
    )
    db.commit()


def change_balance(tg_id: int, delta: Decimal):
    """Атомарно меняет баланс и запрещает уход ниже нуля."""
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT balance FROM users WHERE tg_id = ?", (tg_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Пользователь не найден")
        new_balance = Decimal(row["balance"]) + delta
        if new_balance < 0:
            raise ValueError("Недостаточно средств")
        db.execute(
            "UPDATE users SET balance = ? WHERE tg_id = ?",
            (str(new_balance), tg_id),
        )
        db.commit()
        return new_balance
    except Exception:
        db.rollback()
        raise


# ================= КЛАВИАТУРЫ =================

def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="🎬 Сдать ролик на выплату", callback_data="submit_video")
    kb.button(text="💰 Мой баланс", callback_data="balance")
    kb.button(text="🔗 Моя реферальная ссылка", callback_data="ref")
    kb.button(text="💸 Вывести средства", callback_data="withdraw")
    kb.adjust(1)
    return kb.as_markup()


def cancel_keyboard():
    kb = InlineKeyboardBuilder()
    kb.button(text="❌ Отмена", callback_data="global:cancel")
    return kb.as_markup()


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


def admin_video_keyboard(video_id: int, rate: Decimal):
    kb = InlineKeyboardBuilder()
    kb.button(
        text=f"✅ Принять ({rate} USDT / 10k)",
        callback_data=f"video:accept:{video_id}",
    )
    kb.button(
        text="❌ Отклонить",
        callback_data=f"video:reject:{video_id}",
    )
    kb.adjust(1)
    return kb.as_markup()


def final_check_keyboard(video_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(
        text="✅ Всё ок, начислить",
        callback_data=f"video:pay:{video_id}",
    )
    kb.button(
        text="❌ Удалён, не платить",
        callback_data=f"video:expire:{video_id}",
    )
    kb.adjust(1)
    return kb.as_markup()


def withdrawal_admin_keyboard(withdrawal_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(
        text="✅ Отметить выплаченным",
        callback_data=f"withdraw:paid:{withdrawal_id}",
    )
    kb.button(
        text="↩️ Отклонить и вернуть баланс",
        callback_data=f"withdraw:refund:{withdrawal_id}",
    )
    kb.adjust(1)
    return kb.as_markup()


# ================= ОТМЕНА FSM =================

@router.callback_query(F.data == "global:cancel")
async def global_cancel(cb: CallbackQuery, state: FSMContext):
    current_state = await state.get_state()
    if current_state is None:
        await cb.answer("Нет активного действия", show_alert=True)
        return

    await state.clear()
    if cb.message:
        await cb.message.answer(
            "❌ Действие отменено.",
            reply_markup=main_menu(),
        )
    await cb.answer("Отменено")


# ================= СТАРТ И РЕФЕРАЛЫ =================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    user_id = message.from_user.id
    ensure_user(user_id, message.from_user.username)

    # Поддержка deep-link: /start REFERRAL_CODE
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) == 2:
        ref_code = parts[1].strip()
        referrer = db.execute(
            "SELECT tg_id FROM users WHERE ref_code = ?", (ref_code,)
        ).fetchone()
        if referrer and referrer["tg_id"] != user_id:
            existing = db.execute(
                "SELECT referrer_id FROM users WHERE tg_id = ?", (user_id,)
            ).fetchone()
            if existing and existing["referrer_id"] is None:
                db.execute(
                    "UPDATE users SET referrer_id = ? WHERE tg_id = ?",
                    (referrer["tg_id"], user_id),
                )
                db.commit()

    await message.answer(
        "🐣 Добро пожаловать! Здесь можно подавать ролики на проверку, "
        "получать бонусы за приглашённых и отправлять заявки на вывод.",
        reply_markup=main_menu(),
    )


@router.chat_member()
async def track_group_join(event: ChatMemberUpdated, bot: Bot):
    """Начисляет реферальный бонус только за реальное вступление в указанную группу."""
    if GROUP_ID is None or event.chat.id != GROUP_ID:
        return

    old_status = event.old_chat_member.status
    new_status = event.new_chat_member.status
    was_member = old_status in ("member", "administrator", "creator")
    is_member = new_status in ("member", "administrator", "creator")

    if was_member or not is_member:
        return

    invite_link = event.invite_link.invite_link if event.invite_link else None
    if not invite_link:
        return

    invite = db.execute(
        "SELECT referrer_id FROM invites WHERE link = ?", (invite_link,)
    ).fetchone()
    if not invite:
        return

    invited_id = event.new_chat_member.user.id
    referrer_id = invite["referrer_id"]
    if invited_id == referrer_id:
        return

    ensure_user(invited_id, event.new_chat_member.user.username)

    db.execute("BEGIN IMMEDIATE")
    try:
        already = db.execute(
            "SELECT user_id FROM joins WHERE user_id = ?", (invited_id,)
        ).fetchone()
        if already:
            db.rollback()
            return

        db.execute(
            "INSERT INTO joins (user_id, referrer_id) VALUES (?, ?)",
            (invited_id, referrer_id),
        )
        if REF_REWARD > 0:
            row = db.execute(
                "SELECT balance FROM users WHERE tg_id = ?", (referrer_id,)
            ).fetchone()
            if row:
                new_balance = Decimal(row["balance"]) + REF_REWARD
                db.execute(
                    "UPDATE users SET balance = ? WHERE tg_id = ?",
                    (str(new_balance), referrer_id),
                )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Ошибка обработки реферального вступления")


@router.message(F.sticker)
async def sticker_reply(message: Message):
    if message.from_user.id in ADMIN_IDS:
        await message.answer(f"file_id: {message.sticker.file_id}")
    else:
        await message.answer_sticker(message.sticker.file_id)


# ================= БАЛАНС =================

@router.callback_query(F.data == "balance")
async def show_balance(cb: CallbackQuery):
    ensure_user(cb.from_user.id, cb.from_user.username)
    balance = get_user(cb.from_user.id)["balance"]
    await cb.message.answer(f"💰 Ваш баланс: {balance} USDT")
    await cb.answer()


# ================= РЕФЕРАЛЬНАЯ СИСТЕМА =================

@router.callback_query(F.data == "ref")
async def show_ref(cb: CallbackQuery, bot: Bot):
    if GROUP_ID is None:
        await cb.answer("Администратор не настроил GROUP_ID", show_alert=True)
        return

    ensure_user(cb.from_user.id, cb.from_user.username)
    row = db.execute(
        "SELECT link FROM invites WHERE referrer_id = ?",
        (cb.from_user.id,),
    ).fetchone()

    if row:
        link = row["link"]
    else:
        try:
            obj = await bot.create_chat_invite_link(
                GROUP_ID,
                name=str(cb.from_user.id),
            )
        except Exception:
            logger.exception("Не удалось создать пригласительную ссылку")
            await cb.answer(
                "Не удалось создать ссылку. Проверьте GROUP_ID и права бота в группе.",
                show_alert=True,
            )
            return

        link = obj.invite_link
        db.execute(
            "INSERT INTO invites (link, referrer_id) VALUES (?, ?)",
            (link, cb.from_user.id),
        )
        db.commit()

    invited = db.execute(
        "SELECT COUNT(*) FROM joins WHERE referrer_id = ?",
        (cb.from_user.id,),
    ).fetchone()[0]
    balance = get_user(cb.from_user.id)["balance"]

    await cb.message.answer(
        f"Ваша ссылка в группу:\n{link}\n\n"
        f"Приглашено: {invited} 👥\n"
        f"Бонус за приглашение: {REF_REWARD} USDT\n"
        f"Баланс: {balance} USDT",
    )
    await cb.answer()


# ================= ПОДАЧА ВИДЕО =================

@router.callback_query(F.data == "submit_video")
async def submit_start(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(SubmitVideo.category)
    await cb.message.answer(
        "🎬 Выберите категорию:\n\nСтавка указана за 10 000 просмотров:",
        reply_markup=category_keyboard(),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("video:cat:"))
async def choose_category(cb: CallbackQuery, state: FSMContext):
    category = cb.data.split(":")[2]
    if category not in CATEGORIES:
        await cb.answer("Ошибка категории", show_alert=True)
        return

    await state.update_data(category=category)
    await state.set_state(SubmitVideo.platform)
    await cb.message.answer(
        f"Категория: {CATEGORIES[category]}\n\nВыберите платформу:",
        reply_markup=platform_keyboard(),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("video:platform:"))
async def choose_platform(cb: CallbackQuery, state: FSMContext):
    platform_code = cb.data.split(":")[2]
    platform = {
        "tiktok": "TikTok",
        "shorts": "YouTube Shorts",
    }.get(platform_code)

    if platform is None:
        await cb.answer("Ошибка платформы", show_alert=True)
        return

    data = await state.get_data()
    category = data.get("category")
    if category not in RATES:
        await state.clear()
        await cb.answer("Начните подачу заново", show_alert=True)
        return

    rate = RATES[category][platform]
    await state.update_data(platform=platform, rate=str(rate))
    await state.set_state(SubmitVideo.video)

    rules = (
        f"Категория: {CATEGORIES[category]}\n"
        f"Платформа: {platform}\n"
        f"Ставка: {rate} USDT за 10 000 просмотров.\n\n"
        "📋 Общие критерии:\n"
        "• Ролик опубликован публично и открывается по ссылке "
        "(или отправлен сюда видеофайлом).\n"
        "• Длительность от 15 секунд.\n"
        "• Ролик не удалён и не скрыт минимум 7 дней после принятия.\n"
        "• Без чужих водяных знаков.\n"
        "• Один и тот же ролик не принимается дважды.\n"
    )
    if category == "vpn":
        rules += (
            "\n🔐 Для VPN:\n"
            "• В ролике или описании показано или названо приложение.\n"
            "• Есть ссылка или реферальный код в описании.\n"
            "• Нельзя использовать ложные обещания о безопасности или анонимности.\n"
        )
    rules += "\nПришлите ссылку или видеофайл:"
    await cb.message.answer(rules, reply_markup=cancel_keyboard())
    await cb.answer()


@router.message(SubmitVideo.video, F.text)
async def receive_video_link(message: Message, state: FSMContext, bot: Bot):
    url = (message.text or "").strip()
    if not url.startswith(("https://", "http://")):
        await message.answer(
            "Отправьте ссылку, начинающуюся с https:// или http://",
            reply_markup=cancel_keyboard(),
        )
        return

    data = await state.get_data()
    duplicate = db.execute(
        "SELECT id FROM videos WHERE video_url = ?", (url,)
    ).fetchone()
    if duplicate:
        await message.answer(
            "❌ Этот ролик уже отправлялся на проверку.",
            reply_markup=cancel_keyboard(),
        )
        return

    await save_video(message, state, bot, data, video_url=url)


@router.message(SubmitVideo.video, F.video | F.document)
async def receive_video_file(message: Message, state: FSMContext, bot: Bot):
    if message.video:
        file_id = message.video.file_id
        media_type = "video"
        if message.video.duration < 15:
            await message.answer(
                "❌ Длительность видео должна быть не менее 15 секунд.",
                reply_markup=cancel_keyboard(),
            )
            return
    elif message.document:
        if not (message.document.mime_type or "").startswith("video/"):
            await message.answer(
                "Отправьте именно видеофайл.",
                reply_markup=cancel_keyboard(),
            )
            return
        file_id = message.document.file_id
        media_type = "document"
    else:
        return

    duplicate = db.execute(
        "SELECT id FROM videos WHERE file_id = ?", (file_id,)
    ).fetchone()
    if duplicate:
        await message.answer(
            "❌ Этот ролик уже отправлялся на проверку.",
            reply_markup=cancel_keyboard(),
        )
        return

    data = await state.get_data()
    await save_video(
        message, state, bot, data,
        file_id=file_id, media_type=media_type,
    )


async def save_video(
    message: Message,
    state: FSMContext,
    bot: Bot,
    data: dict,
    video_url=None,
    file_id=None,
    media_type=None,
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
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    db.commit()
    video_id = cur.lastrowid

    await state.clear()
    await message.answer(
        f"🎬 Ролик #{video_id} отправлен на проверку ✅",
        reply_markup=main_menu(),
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
    admin_text += "\nПроверьте соответствие критериям и отсутствие повторной отправки."

    for admin_id in ADMIN_IDS:
        try:
            if file_id and media_type == "video":
                await bot.send_video(
                    admin_id, file_id, caption=admin_text,
                    reply_markup=admin_video_keyboard(video_id, rate),
                )
            elif file_id:
                await bot.send_document(
                    admin_id, file_id, caption=admin_text,
         
