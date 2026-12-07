import asyncio
import os
import secrets
import sqlite3
from decimal import Decimal, InvalidOperation

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
GROUP_ID = int(os.environ["GROUP_ID"])
REF_REWARD = Decimal(os.getenv("REF_REWARD", "2"))
MIN_WITHDRAW = Decimal(os.getenv("MIN_WITHDRAW", "30"))
DB_PATH = os.getenv("DB_PATH", "bot.db")

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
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
CREATE TABLE IF NOT EXISTS invites (link TEXT PRIMARY KEY, referrer_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS joins (user_id INTEGER PRIMARY KEY, referrer_id INTEGER NOT NULL);
""")

router = Router()


class Withdraw(StatesGroup):
    amount = State()
    address = State()


def get_user(tg_id: int):
    return db.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,)).fetchone()


def ensure_user(tg_id: int, username: str | None):
    if not get_user(tg_id):
        db.execute(
            "INSERT INTO users (tg_id, username, ref_code) VALUES (?, ?, ?)",
            (tg_id, username, secrets.token_urlsafe(6)),
        )
        db.commit()


def credit(tg_id: int, amount: Decimal) -> None:
    ensure_user(tg_id, None)
    current = Decimal(get_user(tg_id)["balance"])
    db.execute("UPDATE users SET balance = ? WHERE tg_id = ?", (str(current + amount), tg_id))
    db.commit()


def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔗 Моя реферальная ссылка", callback_data="ref")
    kb.button(text="💰 Вывести", callback_data="withdraw")
    kb.adjust(1)
    return kb.as_markup()


@router.message(CommandStart())
async def start(message: Message, command: CommandObject):
    ensure_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "🐣 Добро пожаловать! Здесь можно получать бонусы за приглашённых и выводить их в USDT 💸",
        reply_markup=main_menu(),
    )


@router.message(F.sticker)
async def sticker_reply(message: Message):
    if message.from_user.id in ADMIN_IDS:
        return await message.answer(f"file_id: {message.sticker.file_id}")
    await message.answer_sticker(message.sticker.file_id)


@router.callback_query(F.data == "ref")
async def show_ref(cb: CallbackQuery, bot: Bot):
    ensure_user(cb.from_user.id, cb.from_user.username)
    row = db.execute("SELECT link FROM invites WHERE referrer_id = ?", (cb.from_user.id,)).fetchone()
    if row:
        link = row["link"]
    else:
        obj = await bot.create_chat_invite_link(GROUP_ID, name=str(cb.from_user.id))
        link = obj.invite_link
        db.execute("INSERT INTO invites (link, referrer_id) VALUES (?, ?)", (link, cb.from_user.id))
        db.commit()
    invited = db.execute("SELECT COUNT(*) FROM joins WHERE referrer_id = ?", (cb.from_user.id,)).fetchone()[0]
    balance = get_user(cb.from_user.id)["balance"]
    await cb.message.answer(
        f"Ваша ссылка в группу:\n\"{link}\"\n\nПриглашено: {invited} 👥\nБаланс: {balance} USDT 💸"
    )
    await cb.answer()


@router.callback_query(F.data == "withdraw")
async def withdraw_start(cb: CallbackQuery, state: FSMContext):
    ensure_user(cb.from_user.id, cb.from_user.username)
    balance = Decimal(get_user(cb.from_user.id)["balance"])
    if balance < MIN_WITHDRAW:
        await cb.message.answer(f"🐣 Минимальная сумма вывода: {MIN_WITHDRAW} USDT. Ваш баланс: {balance} USDT. 💸")
        return await cb.answer()
    await state.set_state(Withdraw.amount)
    await cb.message.answer(f"Укажите сумму в USDT (от {MIN_WITHDRAW} до {balance}):")
    await cb.answer()


@router.message(Withdraw.amount)
async def withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = Decimal(message.text.replace(",", "."))
    except (InvalidOperation, AttributeError):
        return await message.answer("Введите число, например 30")

    balance = Decimal(get_user(message.from_user.id)["balance"])
    if amount < MIN_WITHDRAW or amount > balance:
        return await message.answer(f"Сумма должна быть от {MIN_WITHDRAW} до {balance} USDT. Попробуйте ещё раз.")
    await state.update_data(amount=str(amount))
    await state.set_state(Withdraw.address)
    await message.answer("Укажите адрес кошелька USDT в сети TRC20:")


@router.message(Withdraw.address)
async def withdraw_address(message: Message, state: FSMContext, bot: Bot):
    address = (message.text or "").strip()
    if not (address.startswith("T") and len(address) == 34):
        return await message.answer("Адрес TRC20 начинается с буквы T и содержит 34 символа. Попробуйте ещё раз.")

    data = await state.get_data()
    await state.clear()
    amount = Decimal(data["amount"])

    credit(message.from_user.id, -amount)
    cur = db.execute(
        "INSERT INTO withdrawals (user_id, amount, address) VALUES (?, ?, ?)",
        (message.from_user.id, str(amount), address),
    )
    db.commit()
    wid = cur.lastrowid

    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Выплачено", callback_data=f"wd:ok:{wid}")
    kb.button(text="❌ Отклонить", callback_data=f"wd:no:{wid}")
    kb.adjust(2)
    username = message.from_user.username or str(message.from_user.id)
    for admin_id in ADMIN_IDS:
        await bot.send_message(
            admin_id,
            f"Заявка на вывод #{wid}\nПользователь: @{username} ({message.from_user.id})\n"
            f"Сумма: {amount} USDT\nАдрес TRC20: {address}",
            reply_markup=kb.as_markup(),
        )
    await message.answer("Заявка отправлена. Ожидайте решения администратора.")


@router.callback_query(F.data.startswith("wd:"))
async def withdraw_decide(cb: CallbackQuery, bot: Bot):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)

    _, action, wid = cb.data.split(":")
    row = db.execute("SELECT * FROM withdrawals WHERE id = ?", (wid,)).fetchone()
    if not row or row["status"] != "pending":
        return await cb.answer("Заявка уже обработана", show_alert=True)

    if action == "ok":
        status, user_text, admin_text = "paid", "Выплата отправлена ✅", "✅ Выплачено"
    else:
        status = "rejected"
        user_text, admin_text = "Заявка отклонена, сумма возвращена на баланс ❌", "❌ Отклонено"
        credit(row["user_id"], Decimal(row["amount"]))

    db.execute("UPDATE withdrawals SET status = ? WHERE id = ?", (status, wid))
    db.commit()

    await cb.message.edit_text(f"{cb.message.text}\n\nРешение: {admin_text}")
    try:
        await bot.send_message(row["user_id"], f"Заявка #{wid} на {row['amount']} USDT: {user_text}")
    except Exception:
        pass
    await cb.answer()


@router.chat_member()
async def on_join(event: ChatMemberUpdated, bot: Bot):
    if event.chat.id != GROUP_ID:
        return
    user_id = event.new_chat_member.user.id
    old_s, new_s = event.old_chat_member.status, event.new_chat_member.status

    if old_s in ("left", "kicked") and new_s == "member" and event.invite_link:
        row = db.execute("SELECT referrer_id FROM invites WHERE link = ?", (event.invite_link.invite_link,)).fetchone()
        if not row or row["referrer_id"] == user_id:
            return
        if db.execute("SELECT 1 FROM joins WHERE user_id = ?", (user_id,)).fetchone():
            return
        db.execute("INSERT INTO joins (user_id, referrer_id) VALUES (?, ?)", (user_id, row["referrer_id"]))
        db.commit()
        credit(row["referrer_id"], REF_REWARD)
        target = row["referrer_id"]
        text = f"🎉 По вашей ссылке вступил новый участник! Начислено {REF_REWARD} USDT."

    elif old_s == "member" and new_s in ("left", "kicked"):
        row = db.execute("SELECT referrer_id FROM joins WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            return
        db.execute("DELETE FROM joins WHERE user_id = ?", (user_id,))
        db.commit()
        credit(row["referrer_id"], -REF_REWARD)
        target = row["referrer_id"]
        text = f"⚠️ Участник вышел из группы. Списано {REF_REWARD} USDT."

    else:
        return

    try:
        await bot.send_message(target, text)
    except Exception:
        pass


async def main():
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await dp.start_polling(bot, allowed_updates=["message", "callback_query", "chat_member"])


if __name__ == "__main__":
    asyncio.run(main())
