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
        ensure_user(row["referrer_id"], None)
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
