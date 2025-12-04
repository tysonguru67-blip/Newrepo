import os
import json
import random
import uuid
from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler

# ---------------------------
# CONFIGURATION
# ---------------------------
BOT_TOKEN = "5679149466:AAE4_FIsr7zlBoWhMsxT34TCcOcpavmA9ds"
STORAGE_CHANNEL_ID = "-1001234567890"  # 🔴 REPLACE WITH YOUR CHANNEL ID (e.g., -1001234567890)
DB_FILE = "gamified_db.json"
upload_state = {}
batch_upload_state = {}

# ---------------------------
# 💾 DATABASE
# ---------------------------
def load_db():
    if not os.path.exists(DB_FILE):
        return {"users": {}, "notes": {}}
    try:
        with open(DB_FILE, "r") as f:
            return json.load(f)
    except:
        return {"users": {}, "notes": {}}

def save_db(data):
    with open(DB_FILE, "w") as f:
        json.dump(data, f, indent=4)

# ---------------------------
# 🎮 GAMIFICATION
# ---------------------------
def calculate_xp_reward(subject_code, db):
    """Simple XP calculation based on contribution"""
    count = sum(1 for n in db["notes"].values() if n["subject"] == subject_code)
    if count == 0:
        return 100  # First contribution to this subject
    elif count < 5:
        return 75
    elif count < 15:
        return 50
    else:
        return 30

def update_user_stats(user_id, xp, db):
    uid = str(user_id)
    if uid not in db["users"]:
        db["users"][uid] = {
            "xp": 0,
            "level": 1,
            "uploads": 0,
            "name": None,
            "college": None,
            "semester": None
        }
    u = db["users"][uid]

    # Ensure all fields exist (for old users)
    if "xp" not in u:
        u["xp"] = 0
    if "uploads" not in u:
        u["uploads"] = 0
    if "level" not in u:
        u["level"] = 1

    u["xp"] += xp
    u["uploads"] += 1
    u["level"] = int(u["xp"] / 500) + 1  # Level up every 500 XP
    return u

# ---------------------------
# 🔍 FILE VALIDATION
# ---------------------------
def is_pdf(file_obj):
    """Check if the file is a PDF"""
    if hasattr(file_obj, 'file_name') and file_obj.file_name:
        return file_obj.file_name.lower().endswith('.pdf')
    if hasattr(file_obj, 'mime_type'):
        return file_obj.mime_type == 'application/pdf'
    return False

# ---------------------------
# 📥 UPLOAD WITH CANCEL BUTTON
# ---------------------------
async def upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    upload_state[user_id] = {"step": 1, "files": []}

    # Create cancel button
    keyboard = [[InlineKeyboardButton("❌ Cancel Upload", callback_data="cancel_upload")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        "📤 **Phase 1:** Send PDF file(s).\n\n"
        "💡 You can send multiple PDFs one by one or forward a group of PDFs.\n"
        "When done, type 'done' or click the button below to cancel.",
        reply_markup=reply_markup
    )

async def handle_uploads(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in upload_state:
        return

    state = upload_state[user_id]
    db = load_db()

    # Handle text commands
    if update.message.text:
        text = update.message.text.lower().strip()

        if text in ["/cancel", "cancel"]:
            del upload_state[user_id]
            await update.message.reply_text("🚫 Upload cancelled.", reply_markup=ReplyKeyboardRemove())
            return

        if text == "done" and state["step"] == 1 and state["files"]:
            state["step"] = 2
            await update.message.reply_text("✅ Files received! Now type the **Subject Code** (e.g., CST309).")
            return

    # --- STEP 1: RECEIVE FILE(S) ---
    if state["step"] == 1:
        doc = update.message.document

        if not doc:
            if update.message.text and state["files"]:
                # User might be trying to proceed
                pass
            else:
                await update.message.reply_text("⚠️ Please send a PDF file.")
            return

        # Validate PDF
        if not is_pdf(doc):
            await update.message.reply_text(
                f"❌ **Invalid File Type!**\n"
                f"File: {doc.file_name if hasattr(doc, 'file_name') else 'Unknown'}\n"
                f"Please send PDF files only."
            )
            return

        # Add to batch
        file_info = {
            "file_id": doc.file_id,
            "file_name": doc.file_name if hasattr(doc, 'file_name') else f"Document_{len(state['files'])+1}.pdf"
        }
        state["files"].append(file_info)

        keyboard = [[InlineKeyboardButton("❌ Cancel Upload", callback_data="cancel_upload")]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await update.message.reply_text(
            f"✅ PDF {len(state['files'])} received: {file_info['file_name']}\n\n"
            f"Send more PDFs or type **'done'** when finished.",
            reply_markup=reply_markup
        )
        return

    # --- STEP 2: SUBJECT ---
    if state["step"] == 2:
        if not update.message.text:
            await update.message.reply_text("Please type the subject code.")
            return

        state["subject"] = update.message.text.upper().replace(" ", "")
        state["step"] = 3

        kb = [["Notes", "PYQ"], ["Solved", "Other"], ["❌ Cancel"]]
        await update.message.reply_text(
            "📂 **Select Category:**",
            reply_markup=ReplyKeyboardMarkup(kb, one_time_keyboard=True, resize_keyboard=True)
        )
        return

    # --- STEP 3: TYPE & SAVE ALL FILES ---
    if state["step"] == 3:
        if not update.message.text:
            return

        text = update.message.text.lower()

        if text == "❌ cancel":
            del upload_state[user_id]
            await update.message.reply_text("🚫 Upload cancelled.", reply_markup=ReplyKeyboardRemove())
            return

        cat = text
        if cat not in ["notes", "pyq", "solved", "other"]:
            await update.message.reply_text("Please click a button.")
            return

        # Save all files
        total_xp = 0
        saved_count = 0

        await update.message.reply_text("⏳ Saving files to storage...", reply_markup=ReplyKeyboardRemove())

        for file_info in state["files"]:
            try:
                # 🔥 FORWARD TO CHANNEL FOR PERMANENT STORAGE
                forwarded_msg = await context.bot.send_document(
                    chat_id=STORAGE_CHANNEL_ID,
                    document=file_info["file_id"],
                    caption=f"📄 {file_info['file_name']}\n📖 {state['subject']} | {cat.upper()}"
                )

                # Use the PERMANENT file_id from channel
                permanent_file_id = forwarded_msg.document.file_id

                xp = calculate_xp_reward(state["subject"], db)
                total_xp += xp

                db["notes"][str(uuid.uuid4())] = {
                    "file_id": permanent_file_id,  # 🔥 Permanent file ID
                    "subject": state["subject"],
                    "type": cat,
                    "title": file_info["file_name"],
                    "uploader": user_id,
                    "channel_message_id": forwarded_msg.message_id  # Store message ID for reference
                }
                saved_count += 1

            except Exception as e:
                print(f"Error forwarding file: {e}")
                # If forwarding fails, show error but don't crash
                await update.message.reply_text(
                    f"⚠️ Error saving {file_info['file_name']}. "
                    f"Make sure bot is admin in channel: {STORAGE_CHANNEL_ID}"
                )

        if saved_count > 0:
            update_user_stats(user_id, total_xp, db)
            save_db(db)

            await update.message.reply_text(
                f"🎉 **Upload Complete!**\n\n"
                f"📚 Files saved: {saved_count}\n"
                f"📖 Subject: {state['subject']}\n"
                f"📂 Category: {cat.upper()}\n"
                f"⭐ Total XP earned: +{total_xp}\n\n"
                f"Use /profile to check your stats!"
            )

        del upload_state[user_id]

# ---------------------------
# ❌ CALLBACK FOR CANCEL BUTTON
# ---------------------------
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "cancel_upload":
        user_id = query.from_user.id
        if user_id in upload_state:
            del upload_state[user_id]
        await query.edit_message_text("🚫 Upload cancelled.")

# ---------------------------
# 🔍 SMART SEARCH
# ---------------------------
async def find_notes(update, context):
    if not context.args:
        await update.message.reply_text(
            "⚠️ **Usage:**\n"
            "`/get cst309`\n"
            "`/get previous cst309`\n"
            "`/get cst309 notes`"
        )
        return

    args = [a.lower() for a in context.args]
    subject_code = None
    type_filter = None

    for word in args:
        if word in ["previous", "pyq", "question", "papers"]:
            type_filter = "pyq"
        elif word in ["note", "notes", "material"]:
            type_filter = "notes"
        elif word in ["solved", "solution", "answer"]:
            type_filter = "solved"
        elif word in ["other", "lab", "record"]:
            type_filter = "other"
        else:
            subject_code = word.upper()

    if not subject_code:
        await update.message.reply_text("❌ Please provide a subject code (e.g., CST309)")
        return

    db = load_db()
    results = []
    for note in db["notes"].values():
        if note["subject"] == subject_code:
            if type_filter and note["type"] != type_filter:
                continue
            results.append(note)

    if not results:
        msg = f"❌ No files found for **{subject_code}**"
        if type_filter:
            msg += f" ({type_filter.upper()})"
        await update.message.reply_text(msg)
        return

    await update.message.reply_text(f"📚 Found **{len(results)}** file(s) for **{subject_code}**:")

    for n in results:
        try:
            await context.bot.send_document(
                chat_id=update.effective_chat.id,
                document=n["file_id"],
                caption=f"📄 {n['title']}\n📂 Type: {n['type'].upper()}"
            )
        except:
            pass

# ---------------------------
# 👤 PROFILE WITH NAME/COLLEGE
# ---------------------------
async def profile(update, context):
    user_id = str(update.effective_user.id)
    db = load_db()

    if user_id not in db["users"]:
        db["users"][user_id] = {
            "xp": 0, "level": 1, "uploads": 0,
            "name": None, "college": None, "semester": None
        }
        save_db(db)

    u = db["users"][user_id]

    # Build profile message
    msg = "👤 **Your Profile**\n\n"

    if u.get("name"):
        msg += f"📛 Name: {u['name']}\n"
    if u.get("college"):
        msg += f"🏫 College: {u['college']}\n"
    if u.get("semester"):
        msg += f"📚 Semester: {u['semester']}\n"

    msg += f"\n⭐ Level: {u.get('level', 1)}\n"
    msg += f"🎯 XP: {u.get('xp', 0)}\n"
    msg += f"📤 Uploads: {u.get('uploads', 0)}\n"

    if not u.get("name"):
        msg += f"\n💡 Set your profile using:\n`/setprofile YourName | College | Semester`"

    await update.message.reply_text(msg)

async def set_profile(update, context):
    if not context.args:
        await update.message.reply_text(
            "📝 **Set Your Profile**\n\n"
            "Usage: `/setprofile Name | College | Semester`\n"
            "Example: `/setprofile John | MIT | 5`\n\n"
            "Semester is optional!"
        )
        return

    user_id = str(update.effective_user.id)
    db = load_db()

    # Parse input
    text = " ".join(context.args)
    parts = [p.strip() for p in text.split("|")]

    if len(parts) < 2:
        await update.message.reply_text("⚠️ Please use format: `Name | College | Semester`")
        return

    if user_id not in db["users"]:
        db["users"][user_id] = {"xp": 0, "level": 1, "uploads": 0}

    db["users"][user_id]["name"] = parts[0]
    db["users"][user_id]["college"] = parts[1]
    db["users"][user_id]["semester"] = parts[2] if len(parts) > 2 else None

    save_db(db)
    await update.message.reply_text("✅ Profile updated! Use /profile to view.")

# ---------------------------
# 🏆 LEADERBOARD
# ---------------------------
async def leaderboard(update, context):
    db = load_db()
    users = db["users"]

    if not users:
        await update.message.reply_text("📊 No users yet!")
        return

    # Sort by XP
    sorted_users = sorted(users.items(), key=lambda x: x[1].get("xp", 0), reverse=True)

    msg = "🏆 **TOP CONTRIBUTORS**\n\n"

    medals = ["🥇", "🥈", "🥉"]

    for i, (uid, data) in enumerate(sorted_users[:10]):
        rank = medals[i] if i < 3 else f"{i+1}."
        name = data.get("name", f"User {uid[:8]}")
        xp = data.get("xp", 0)
        level = data.get("level", 1)
        uploads = data.get("uploads", 0)

        msg += f"{rank} **{name}**\n"
        msg += f"   Level {level} | {xp} XP | {uploads} uploads\n\n"

    await update.message.reply_text(msg)

# ---------------------------
# 🚀 START COMMAND
# ---------------------------
async def start(update, context):
    await update.message.reply_text(
        "👋 **Welcome to StudyShare Bot!**\n\n"
        "📤 `/upload` - Upload PDF notes\n"
        "🔍 `/get cst309` - Find notes\n"
        "👤 `/profile` - Your stats\n"
        "📝 `/setprofile` - Set name & college\n"
        "🏆 `/leaderboard` - Top contributors\n\n"
        "Let's build the best study resource together! 🚀"
    )

# ---------------------------
# ⚠️ ERROR HANDLER
# ---------------------------
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Log errors and notify user"""
    print(f"❌ Error: {context.error}")

    if update and isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ Something went wrong. Please try again.\n"
                "If the problem persists, contact support."
            )
        except:
            pass

# ---------------------------
# 🚀 RUNNER
# ---------------------------
if __name__ == '__main__':
    # Build app with better timeout settings
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .build()
    )

    # Add error handler
    app.add_error_handler(error_handler)

    # Add command handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("upload", upload))
    app.add_handler(CommandHandler("get", find_notes))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("setprofile", set_profile))
    app.add_handler(CommandHandler("leaderboard", leaderboard))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_uploads))

    print("🤖 Bot Running...")
    print("📝 Press Ctrl+C to stop")

    try:
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True  # Ignore old messages
        )
    except KeyboardInterrupt:
        print("\n✅ Bot stopped gracefully")
