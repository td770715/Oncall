"""On-call 開單 Telegram 機器人。"""
import logging
import os
import sys
from contextlib import suppress
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from guideline import GUIDELINE
from tickets import (
    CLOSED,
    CODE_RE,
    FIELDS,
    NEXT_STATUS,
    PENDING,
    PROCESSING,
    STATUS_ICON,
    STATUS_LABEL,
    TITLE,
    Store,
    code_in,
    parse,
    render,
)

HELP = (
    "輸入「我要開單」或 /new 開立新單。\n"
    "複製表單填寫後，回覆機器人的訊息送出即可更新，可分多次填寫。\n"
    "/show 單號：查詢單據並變更狀態。\n"
    "/guideline：查看群組用途與欄位說明。"
)
PROMPTS = {
    PENDING: "是否將狀態改為 Processing？",
    PROCESSING: "處理完畢後，請將狀態改為 Closed。",
    CLOSED: "此單已結案。",
}
# 顏色與 STATUS_ICON 一致：primary 藍、success 綠
BUTTON_STYLE = {PROCESSING: "primary", CLOSED: "success"}
MAX_REPORT_LENGTH = 3800  # Telegram 單則上限 4096，保留空間給提示文字


def ticket_message(ticket, intro=""):
    status = ticket["status"]
    text = f"{escape(intro)}\n\n" if intro else ""
    text += f"<pre>{escape(render(ticket))}</pre>\n{PROMPTS[status]}"
    target = NEXT_STATUS.get(status)
    markup = None
    if target:
        button = InlineKeyboardButton(
            f"改為 {target}",
            callback_data=f"{target}:{ticket['code']}",
            api_kwargs={"style": BUTTON_STYLE[target]},  # 套件尚未內建此參數
        )
        markup = InlineKeyboardMarkup([[button]])
    return {"text": text, "parse_mode": "HTML", "reply_markup": markup}


def store_of(context):
    return context.application.bot_data["store"]


async def help_command(update, context):
    await update.effective_message.reply_text(HELP)


async def guideline_command(update, context):
    await update.effective_message.reply_text(GUIDELINE, parse_mode="HTML")


async def open_ticket(update, context):
    message = update.effective_message
    ticket = store_of(context).create(
        update.effective_chat.id, update.effective_user.full_name
    )
    intro = (
        f"已開單，追蹤單號：{ticket['code']}\n"
        "請複製下方表單填寫，並「回覆」這則訊息送出。"
    )
    await message.reply_text(**ticket_message(ticket, intro))


async def show_ticket(update, context):
    message = update.effective_message
    match = CODE_RE.search(message.text)
    if not match:
        await message.reply_text("請提供單號，例如：/show INC-20260101-AB23")
        return
    code = match.group(0).upper()
    ticket = store_of(context).get(update.effective_chat.id, code)
    if ticket:
        await message.reply_text(**ticket_message(ticket))
    else:
        await message.reply_text(f"在這個聊天室找不到單號 {code}。")


async def receive_form(update, context):
    message = update.effective_message
    values = parse(message.text)
    fields = {name: values[name] for name in FIELDS if values.get(name)}
    is_form = TITLE in message.text
    replied = message.reply_to_message
    code = code_in(message.text) or (code_in(replied.text) if replied else None)

    if not code:
        if is_form:
            await message.reply_text("找不到單號，請保留表單中的「單號」，或回覆機器人的開單訊息。")
        return
    if not fields:
        if is_form:
            await message.reply_text("表單沒有填寫任何內容，未更新。")
        return  # 一般聊天，不回應

    store, chat_id = store_of(context), update.effective_chat.id
    ticket = store.get(chat_id, code)
    if not ticket:
        await message.reply_text(f"在這個聊天室找不到單號 {code}。")
        return

    ticket["fields"].update(fields)
    # Telegram 以 UTF-16 計算長度
    if len(render(ticket).encode("utf-16-le")) // 2 > MAX_REPORT_LENGTH:
        await message.reply_text("單據內容過長，未更新。請精簡後重新送出。")
        return
    store.update_fields(chat_id, code, fields)

    intro = f"{code} 已更新。"
    wanted = values.get(STATUS_LABEL)
    if wanted and ticket["status"].lower() not in wanted.lower():
        intro += "\n狀態不會隨表單變更，請使用下方按鈕。"
    await message.reply_text(**ticket_message(ticket, intro))


async def change_status(update, context):
    query = update.callback_query
    target, code = query.data.split(":", 1)
    store, chat_id = store_of(context), query.message.chat.id
    changed = store.advance(chat_id, code, target)
    ticket = store.get(chat_id, code)
    if not ticket:
        await query.answer("找不到這張單。", show_alert=True)
        return
    if changed:
        await query.answer(f"已改為 {target}")
    else:
        await query.answer(f"此單目前狀態已是 {ticket['status']}。", show_alert=True)

    # 訊息已被刪除或內容相同時會失敗，不影響已完成的狀態變更
    with suppress(BadRequest):
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=query.message.message_id,
            **ticket_message(ticket),
        )
    if changed:
        await context.bot.send_message(
            chat_id,
            f"{code} 狀態已由 {query.from_user.full_name} 改為 {STATUS_ICON[target]} {target}。",
            message_thread_id=getattr(query.message, "message_thread_id", None)
            if getattr(query.message, "is_topic_message", None)
            else None,
        )


async def chat_migrated(update, context):
    """群組升級為超級群組時 chat_id 會改變，單據要跟著搬。"""
    message = update.effective_message
    old = message.migrate_from_chat_id or message.chat.id
    new = message.migrate_to_chat_id or message.chat.id
    store_of(context).move_chat(old, new)


def register(app, store):
    app.bot_data["store"] = store
    new_message = filters.UpdateType.MESSAGE
    app.add_handler(CommandHandler(["start", "help"], help_command, new_message))
    app.add_handler(CommandHandler("guideline", guideline_command, new_message))
    app.add_handler(CommandHandler("new", open_ticket, new_message))
    app.add_handler(CommandHandler("show", show_ticket, new_message))
    app.add_handler(
        MessageHandler(new_message & filters.Regex(r"^\s*(@\w+\s+)?我要開單"), open_ticket)
    )
    # 編輯過的訊息也算，方便修正後直接更新
    app.add_handler(
        MessageHandler(
            filters.UpdateType.MESSAGES & filters.TEXT & ~filters.COMMAND, receive_form
        )
    )
    app.add_handler(
        CallbackQueryHandler(change_status, pattern=rf"^({PROCESSING}|{CLOSED}):")
    )
    app.add_handler(MessageHandler(filters.StatusUpdate.MIGRATE, chat_migrated))


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx 的 INFO 紀錄會印出含 token 的網址
    logging.getLogger("httpx").setLevel(logging.WARNING)

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        sys.exit("請先設定環境變數 TELEGRAM_BOT_TOKEN")
    app = Application.builder().token(token).build()
    register(app, Store(os.environ.get("DB_PATH") or "oncall.db"))
    app.run_polling(allowed_updates=[
        Update.MESSAGE, Update.EDITED_MESSAGE, Update.CALLBACK_QUERY
    ])


if __name__ == "__main__":
    main()
