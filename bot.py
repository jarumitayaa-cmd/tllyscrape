import os
import sys
import asyncio

from dotenv import load_dotenv

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

from scraper import process_url

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

USERS = set()
BANNED = set()


def is_admin(user_id):
    return user_id == ADMIN_ID


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    USERS.add(update.effective_user.id)

    await update.message.reply_text(
        "👋 Send a URL to process."
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "/start\n"
        "/help\n"
        "/ping\n"
        "/users\n"
        "/ban <id>\n"
        "/unban <id>\n"
        "/restart"
    )


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🏓 Pong")


async def users_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not USERS:
        await update.message.reply_text("No users.")
        return

    txt = f"Users: {len(USERS)}\n\n"
    txt += "\n".join(map(str, USERS))

    await update.message.reply_text(txt[:4000])


async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text("Usage: /ban USER_ID")
        return

    try:
        uid = int(context.args[0])
        BANNED.add(uid)

        await update.message.reply_text(
            f"✅ Banned {uid}"
        )

    except:
        await update.message.reply_text("Invalid ID")


async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /unban USER_ID"
        )
        return

    try:
        uid = int(context.args[0])

        if uid in BANNED:
            BANNED.remove(uid)

        await update.message.reply_text(
            f"✅ Unbanned {uid}"
        )

    except:
        await update.message.reply_text("Invalid ID")


async def restart(update: Update, context: ContextTypes.DEFAULT_TYPE):

    if not is_admin(update.effective_user.id):
        return

    await update.message.reply_text(
        "🔄 Restarting..."
    )

    python = sys.executable
    os.execl(python, python, *sys.argv)


async def handle_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):

    user_id = update.effective_user.id

    USERS.add(user_id)

    if user_id in BANNED:
        return

    text = update.message.text.strip()

    if not (
        text.startswith("http://")
        or text.startswith("https://")
    ):
        await update.message.reply_text(
            "❌ Send a valid URL."
        )
        return

    msg = await update.message.reply_text(
        "🔍 Processing..."
    )

    try:
        result = await asyncio.to_thread(
            process_url,
            text
        )

        await msg.edit_text(
            result[:4000]
        )

    except Exception as e:
        await msg.edit_text(
            f"❌ Error:\n{e}"
        )


def main():

    app = Application.builder() \
        .token(BOT_TOKEN) \
        .build()

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("help", help_cmd)
    )

    app.add_handler(
        CommandHandler("ping", ping)
    )

    app.add_handler(
        CommandHandler("users", users_cmd)
    )

    app.add_handler(
        CommandHandler("ban", ban_cmd)
    )

    app.add_handler(
        CommandHandler("unban", unban_cmd)
    )

    app.add_handler(
        CommandHandler("restart", restart)
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message
        )
    )

    print("Bot started...")

    app.run_polling()


if __name__ == "__main__":
    main()
