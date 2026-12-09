# main.py
# Eslat Bot - Telegram uchun to'liq eslatma boti
# Python 3.10+, python-telegram-bot v20+, SQLite, Asia/Tashkent

import asyncio
import logging
import sqlite3
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
import aiohttp
import aiosqlite
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application, ApplicationBuilder, CommandHandler, MessageHandler,
    filters, ContextTypes, ConversationHandler, CallbackQueryHandler
)

# ---------- SOZLAMALAR ----------
TOKEN = "YOUR_BOT_TOKEN_HERE"  # @BotFather dan olingan tokenni qo'ying
DB_PATH = "eslat_bot.db"
TZ = ZoneInfo("Asia/Tashkent")
AZAN_VOICE_URL = "https://www.islamcan.com/audio/adhan/azan1.ogg"  # OGG Opus formatidagi azon URL

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ---------- MA'LUMOTLAR BAZASI ----------
async def init_db():
    """Jadvallarni yaratish."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS daily_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                task_time TEXT NOT NULL,
                task_text TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS medicines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                med_time TEXT NOT NULL,
                med_name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS birthdays (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                bday_day INTEGER NOT NULL,
                bday_month INTEGER NOT NULL,
                bday_person TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS important_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                task_datetime TEXT NOT NULL,  -- ISO format: YYYY-MM-DD HH:MM
                task_text TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS prayer_settings (
                user_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0
            );
        """)
        await db.commit()

async def get_user_setting(user_id: int, key: str) -> str | None:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            f"SELECT {key} FROM prayer_settings WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else None

async def set_user_setting(user_id: int, key: str, value):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"INSERT INTO prayer_settings (user_id, {key}) VALUES (?, ?) "
            f"ON CONFLICT(user_id) DO UPDATE SET {key} = excluded.{key}",
            (user_id, value)
        )
        await db.commit()

# ---------- YORDAMCHI FUNKSIYALAR ----------
def parse_time(text: str) -> time | None:
    """'8:00' yoki '08:00' formatidagi vaqtni time obyektiga aylantirish."""
    text = text.strip()
    for fmt in ("%H:%M", "%H.%M"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None

def format_time(t: time) -> str:
    return t.strftime("%H:%M")

# ---------- ESLATMA YUBORISH FUNKSIYALARI ----------
async def send_reminder(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str):
    """Matnli eslatma yuborish."""
    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except Exception as e:
        logger.error(f"Xabar yuborishda xatolik: {e}")

async def send_azan(context: ContextTypes.DEFAULT_TYPE, chat_id: int, prayer_name: str):
    """Azon ovozi bilan birga namoz vaqti xabarini yuborish."""
    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"🕌 {prayer_name} namozi vaqti bo'ldi"
        )
        await context.bot.send_voice(chat_id=chat_id, voice=AZAN_VOICE_URL)
    except Exception as e:
        logger.error(f"Azon yuborishda xatolik: {e}")

# ---------- KUNDALIK ISHLAR ----------
async def daily_task_reminder(context: ContextTypes.DEFAULT_TYPE):
    """Kundalik ish vaqti kelganda 2 marta eslatma yuborish."""
    job = context.job
    user_id = job.chat_id
    task_text = job.data["task_text"]
    task_time = job.data["task_time"]

    # Birinchi eslatma
    await send_reminder(context, user_id, f"⏰ {format_time(task_time)} bo'ldi, {task_text}!")
    # Ikkinchi eslatma 5 daqiqadan keyin
    context.job_queue.run_once(
        send_reminder, when=timedelta(minutes=5), chat_id=user_id,
        data=f"⏰ Eslatma: {task_text}!"
    )

# ---------- DORI ----------
async def medicine_reminder(context: ContextTypes.DEFAULT_TYPE):
    """Dori vaqti uchun 2 ta muloyim eslatma."""
    job = context.job
    user_id = job.chat_id
    med_name = job.data["med_name"]
    med_time = job.data["med_time"]

    await send_reminder(
        context, user_id,
        f"Eslatma: 5 daqiqadan so'ng {med_name} ichishingiz kerak"
    )
    context.job_queue.run_once(
        send_medicine_final, when=timedelta(minutes=5), chat_id=user_id,
        data={"med_name": med_name, "med_time": med_time}
    )

async def send_medicine_final(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    user_id = job.chat_id
    med_name = job.data["med_name"]
    med_time = job.data["med_time"]
    await send_reminder(
        context, user_id,
        f"💊 {format_time(med_time)} bo'ldi, {med_name} ichishingiz zarur. "
        f"Sog'lig'ingizga e'tiborli bo'ling!"
    )

# ---------- TUG'ILGAN KUN ----------
async def birthday_reminder(context: ContextTypes.DEFAULT_TYPE):
    """Har kuni tekshirib, tug'ilgan kun bo'lsa tabrik yuborish."""
    job = context.job
    user_id = job.chat_id
    today = datetime.now(TZ).date()

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT bday_day, bday_month, bday_person FROM birthdays "
            "WHERE user_id = ? AND bday_day = ? AND bday_month = ?",
            (user_id, today.day, today.month)
        ) as cur:
            rows = await cur.fetchall()

    for day, month, person in rows:
        await send_reminder(
            context, user_id,
            f"🎂 Bugun {day}-{month} va {person}ning tug'ilgan kuni! "
            f"Uni tabriklashni unutmang! Sizga eng chiroyli tabrik tilayman: "
            f"baxt, sog'lik va omad yor bo'lsin!"
        )

# ---------- MUHIM ISHLAR ----------
async def important_reminder_2h(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    user_id = job.chat_id
    task_text = job.data["task_text"]
    await send_reminder(
        context, user_id,
        f"Eslatma: 2 soatdan so'ng {task_text}ga borishingiz kerak"
    )

async def important_reminder_now(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    user_id = job.chat_id
    task_text = job.data["task_text"]
    await send_reminder(context, user_id, f"⭐ {task_text}ga borishingiz zarur!")

# ---------- NAMOZ VAQTLARI ----------
async def fetch_prayer_times(city: str = "Tashkent", country: str = "UZ") -> dict | None:
    """Aladhan API dan namoz vaqtlarini olish."""
    url = f"https://api.aladhan.com/v1/timingsByCity?city={city}&country={country}&method=3"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=10) as resp:
                data = await resp.json()
                timings = data["data"]["timings"]
                return {
                    "Bomdod": timings["Fajr"],
                    "Peshin": timings["Dhuhr"],
                    "Asr": timings["Asr"],
                    "Shom": timings["Maghrib"],
                    "Xufton": timings["Isha"],
                }
    except Exception as e:
        logger.error(f"Namoz vaqtlarini olishda xatolik: {e}")
        return None

async def prayer_reminder_before(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    user_id = job.chat_id
    prayer_name = job.data["prayer_name"]
    await send_reminder(
        context, user_id,
        f"{prayer_name} namoziga 10 daqiqa qoldi, tayyorgarlik ko'ring"
    )

async def prayer_reminder_now(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    user_id = job.chat_id
    prayer_name = job.data["prayer_name"]
    await send_azan(context, user_id, prayer_name)

async def schedule_prayer_jobs(app: Application, user_id: int):
    """Foydalanuvchi uchun 5 mahal namoz eslatmalarini rejalashtirish."""
    timings = await fetch_prayer_times()
    if not timings:
        return

    for prayer_name, time_str in timings.items():
        try:
            t = datetime.strptime(time_str, "%H:%M").time()
            # 10 daqiqa oldin
            before = (datetime.combine(datetime.now(TZ).date(), t) - timedelta(minutes=10)).time()
            app.job_queue.run_daily(
                prayer_reminder_before, time=before, chat_id=user_id,
                data={"prayer_name": prayer_name},
                name=f"prayer_before_{user_id}_{prayer_name}"
            )
            # Namoz vaqti
            app.job_queue.run_daily(
                prayer_reminder_now, time=t, chat_id=user_id,
                data={"prayer_name": prayer_name},
                name=f"prayer_now_{user_id}_{prayer_name}"
            )
        except Exception as e:
            logger.error(f"Namoz jobini rejalashtirishda xatolik: {e}")

# ---------- BARCHA ESLATMALARNI TIKLASH ----------
async def restore_jobs(app: Application):
    """Bot qayta ishga tushganda bazadagi barcha eslatmalarni job_queue ga yuklash."""
    async with aiosqlite.connect(DB_PATH) as db:
        # Kundalik ishlar
        async with db.execute("SELECT user_id, task_time, task_text FROM daily_tasks") as cur:
            async for user_id, task_time_str, task_text in cur:
                t = parse_time(task_time_str)
                if t:
                    app.job_queue.run_daily(
                        daily_task_reminder, time=t, chat_id=user_id,
                        data={"task_text": task_text, "task_time": t},
                        name=f"daily_{user_id}_{task_text[:10]}"
                    )
        # Dorilar
        async with db.execute("SELECT user_id, med_time, med_name FROM medicines") as cur:
            async for user_id, med_time_str, med_name in cur:
                t = parse_time(med_time_str)
                if t:
                    before = (datetime.combine(datetime.now(TZ).date(), t) - timedelta(minutes=5)).time()
                    app.job_queue.run_daily(
                        medicine_reminder, time=before, chat_id=user_id,
                        data={"med_name": med_name, "med_time": t},
                        name=f"med_before_{user_id}_{med_name[:10]}"
                    )
        # Tug'ilgan kunlar (har kuni tekshirish)
        async with db.execute("SELECT DISTINCT user_id FROM birthdays") as cur:
            async for (user_id,) in cur:
                app.job_queue.run_daily(
                    birthday_reminder, time=time(0, 0), chat_id=user_id,
                    name=f"bday_{user_id}"
                )
        # Muhim ishlar (aniq sana/vaqt)
        async with db.execute(
            "SELECT user_id, task_datetime, task_text FROM important_tasks "
            "WHERE task_datetime > ?", (datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),)
        ) as cur:
            async for user_id, dt_str, task_text in cur:
                dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
                if dt > datetime.now(TZ):
                    app.job_queue.run_once(
                        important_reminder_2h, when=dt - timedelta(hours=2),
                        chat_id=user_id, data={"task_text": task_text},
                        name=f"imp2h_{user_id}_{dt_str}"
                    )
                    app.job_queue.run_once(
                        important_reminder_now, when=dt,
                        chat_id=user_id, data={"task_text": task_text},
                        name=f"impnow_{user_id}_{dt_str}"
                    )
        # Namoz sozlamalari
        async with db.execute(
            "SELECT user_id FROM prayer_settings WHERE enabled = 1"
        ) as cur:
            async for (user_id,) in cur:
                await schedule_prayer_jobs(app, user_id)

# ---------- START VA MENYU ----------
MAIN_MENU = ReplyKeyboardMarkup([
    [KeyboardButton("📋 Kundalik ishlarni belgilash")],
    [KeyboardButton("🕌 Namoz vaqtini yoqish")],
    [KeyboardButton("💊 Dori vaqtini eslatish")],
    [KeyboardButton("🎂 Tug'ilgan kun belgilash")],
    [KeyboardButton("⭐ Muhim ishlar belgilash")],
], resize_keyboard=True)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Assalomu alaykum! Men Eslat Botman. Men sizga kunlik ishlaringizni, "
        "namoz vaqtlarini, dori ichishni, tug'ilgan kunlarni va muhim ishlarni "
        "eslatib turaman.",
        reply_markup=MAIN_MENU
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Buyruqlar:\n"
        "/start - Asosiy menyu\n"
        "/help - Yordam\n"
        "/my_list - Barcha eslatmalar ro'yxati\n\n"
        "Menyudan kerakli bo'limni tanlang."
    )

# ---------- /MY_LIST ----------
async def my_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    lines = ["📋 Sizning eslatmalaringiz:\n"]

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT task_time, task_text FROM daily_tasks WHERE user_id = ?", (user_id,)
        ) as cur:
            rows = await cur.fetchall()
            if rows:
                lines.append("\nKundalik ishlar:")
                for t, txt in rows:
                    lines.append(f"• {t} - {txt}")

        async with db.execute(
            "SELECT med_time, med_name FROM medicines WHERE user_id = ?", (user_id,)
        ) as cur:
            rows = await cur.fetchall()
            if rows:
                lines.append("\nDorilar:")
                for t, name in rows:
                    lines.append(f"• {t} - {name}")

        async with db.execute(
            "SELECT bday_day, bday_month, bday_person FROM birthdays WHERE user_id = ?",
            (user_id,)
        ) as cur:
            rows = await cur.fetchall()
            if rows:
                lines.append("\nTug'ilgan kunlar:")
                for d, m, p in rows:
                    lines.append(f"• {d}-{m} - {p}")

        async with db.execute(
            "SELECT task_datetime, task_text FROM important_tasks WHERE user_id = ? "
            "ORDER BY task_datetime", (user_id,)
        ) as cur:
            rows = await cur.fetchall()
            if rows:
                lines.append("\nMuhim ishlar:")
                for dt, txt in rows:
                    lines.append(f"• {dt} - {txt}")

    if len(lines) == 1:
        lines.append("Hozircha hech qanday eslatma saqlanmagan.")

    text = "\n".join(lines)
    # Telegram xabar uzunligi chegarasi (4096) uchun bo'lish
    for i in range(0, len(text), 4000):
        await update.message.reply_text(text[i:i+4000], parse_mode="Markdown")
        # ---------- KUNDALIK ISHLAR CONVERSATION ----------
DAILY_INPUT = 1

async def daily_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namuna:\n"
        "6:00 - Uyqudan turaman\n"
        "8:00 - Maktabga boraman\n"
        "14:00 - Trenirovkaga boraman\n"
        "18:00 - Noutbukda ish qilaman\n"
        "22:00 - Uxlayman\n\n"
        "Shu formatda o'z kun tartibingizni yuboring. "
        "Har bir ish yangi qatordan yozilsin.\n\n"
        "Bekor qilish uchun /bekor yuboring.",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton("⬅️ Orqaga")]], resize_keyboard=True)
    )
    return DAILY_INPUT

async def daily_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == "⬅️ Orqaga" or text == "/bekor":
        await update.message.reply_text("Asosiy menyu", reply_markup=MAIN_MENU)
        return ConversationHandler.END

    user_id = update.effective_user.id
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    added = 0
    async with aiosqlite.connect(DB_PATH) as db:
        for line in lines:
            if " - " not in line:
                continue
            time_part, task_text = line.split(" - ", 1)
            t = parse_time(time_part.strip())
            if not t:
                continue
            await db.execute(
                "INSERT INTO daily_tasks (user_id, task_time, task_text) VALUES (?, ?, ?)",
                (user_id, format_time(t), task_text.strip())
            )
            # Job rejalashtirish
            context.application.job_queue.run_daily(
                daily_task_reminder, time=t, chat_id=user_id,
                data={"task_text": task_text.strip(), "task_time": t},
                name=f"daily_{user_id}_{task_text[:10]}"
            )
            added += 1
        await db.commit()

    await update.message.reply_text(
        f"Saqlab olindi ✅ ({added} ta ish qo'shildi)",
        reply_markup=MAIN_MENU
    )
    return ConversationHandler.END

# ---------- DORI CONVERSATION ----------
MED_INPUT = 1

async def medicine_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namuna:\n"
        "8:00 - Paracetamol\n"
        "9:00 - Vitamin D\n"
        "18:00 - Omega 3\n\n"
        "Shu formatda dori va vaqtini yuboring: SOAT - DORI NOMI\n\n"
        "Bekor qilish uchun /bekor yuboring.",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton("⬅️ Orqaga")]], resize_keyboard=True)
    )
    return MED_INPUT

async def medicine_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == "⬅️ Orqaga" or text == "/bekor":
        await update.message.reply_text("Asosiy menyu", reply_markup=MAIN_MENU)
        return ConversationHandler.END

    user_id = update.effective_user.id
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    added = 0
    async with aiosqlite.connect(DB_PATH) as db:
        for line in lines:
            if " - " not in line:
                continue
            time_part, med_name = line.split(" - ", 1)
            t = parse_time(time_part.strip())
            if not t:
                continue
            await db.execute(
                "INSERT INTO medicines (user_id, med_time, med_name) VALUES (?, ?, ?)",
                (user_id, format_time(t), med_name.strip())
            )
            before = (datetime.combine(datetime.now(TZ).date(), t) - timedelta(minutes=5)).time()
            context.application.job_queue.run_daily(
                medicine_reminder, time=before, chat_id=user_id,
                data={"med_name": med_name.strip(), "med_time": t},
                name=f"med_{user_id}_{med_name[:10]}"
            )
            added += 1
        await db.commit()

    await update.message.reply_text(
        f"Saqlab olindi ✅ ({added} ta dori qo'shildi)",
        reply_markup=MAIN_MENU
    )
    return ConversationHandler.END

BDAY_INPUT = 1

async def birthday_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namuna:\n"
        "7-dekabr - Mening tug'ilgan kunim\n"
        "7-dekabr - Akamning tug'ilgan kuni\n\n"
        "Shu formatda yuboring: KUN-OY - KIMNING\n\n"
        "Bekor qilish uchun /bekor yuboring.",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton("⬅️ Orqaga")]], resize_keyboard=True)
    )
    return BDAY_INPUT

async def birthday_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if text == "⬅️ Orqaga" or text == "/bekor":
        await update.message.reply_text("Asosiy menyu", reply_markup=MAIN_MENU)
        return ConversationHandler.END

    user_id = update.effective_user.id
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    months = {
        "yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6,
        "iyul": 7, "avgust": 8, "sentabr": 9, "oktabr": 10, "noyabr": 11, "dekabr": 12
    }
    added = 0
    async with aiosqlite.connect(DB_PATH) as db:
        for line in lines:
            if " - " not in line:
                continue
            date_part, person = line.split(" - ", 1)
            date_part = date_part.strip().lower()
            try:
                day_str, month_name_ = date_part.split("-")
                day = int(day_str.strip())
                month = months.get(month_name.strip())
                if not month:
                    continue
                await db.execute(
                    "INSERT INTO birthdays (user_id, bday_day, bday_month, bday_person) "
                    "VALUES (?, ?, ?, ?)",
                    (user_id, day, month, person.strip())
                )
                added += 1
            except Exception as e:
                logger.error(f"Tug'ilgan kunni tahlil qilishda xatolik: {e}")
        await db.commit()

    if added:
        context.application.job_queue.run_daily(
            birthday_reminder, time=time(0, 0), chat_id=user_id,
            name=f"bday_{user_id}"
        )
        await update.message.reply_text(
            f"Saqlab olindi ✅ ({added} ta tug'ilgan kun qo'shildi)",
            reply_markup=MAIN_MENU
        )
    else:
        await update.message.reply_text(
            "❌ Format noto'g'ri. Iltimos, namuna bo'yicha yuboring.",
            reply_markup=MAIN_MENU
        )
    return ConversationHandler.END

# ---------- MUHIM ISHLAR CONVERSATION ----------
IMP_INPUT = 1

async def important_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namuna:\n"
        "23-dekabr 2026 yil, soat 18:00 da - Uchrashuv\n\n"
        "Shu formatda yuboring: KUN-OY YIL, SOAT - ISH\n\n"
        "Bekor qilish uchun /bekor yuboring.",
        reply_markup=ReplyKeyboardMarkup([[KeyboardButton("⬅️ Orqaga")]], resize_keyboard=True)
    )
    return IMP_INPUT

async def important_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import re
    text = update.message.text.strip()
    if text == "⬅️ Orqaga" or text == "/bekor":
        await update.message.reply_text("Asosiy menyu", reply_markup=MAIN_MENU)
        return ConversationHandler.END

    user_id = update.effective_user.id
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    months = {
        "yanvar": 1, "fevral": 2, "mart": 3, "aprel": 4, "may": 5, "iyun": 6,
        "iyul": 7, "avgust": 8, "sentabr": 9, "oktabr": 10, "noyabr": 11, "dekabr": 12
    }
    added = 0
    errors = []
    async with aiosqlite.connect(DB_PATH) as db:
        for line in lines:
            if " - " not in line:
                errors.append(f"❌ '{line}' — format noto'g'ri")
                continue
            datetime_part, task_text = line.split(" - ", 1)
            try:
                m = re.search(
                    r"(\d+)-(\w+)\s+(\d{4})\s+yil,\s*soat\s*(\d{1,2}):(\d{2})",
                    datetime_part.strip(), re.IGNORECASE
                )
                if not m:
                    errors.append(f"❌ '{line}' — sana formati noto'g'ri")
                    continue
                day, month_name, year, hour, minute = m.groups()
                month = months.get(month_name.lower())
                if not month:
                    errors.append(f"❌ '{line}' — oy nomi noto'g'ri")
                    continue
                dt = datetime(int(year), month, int(day), int(hour), int(minute), tzinfo=TZ)
            except Exception as e:
                logger.error(f"Muhim ishni tahlil qilishda xatolik: {e}")
                errors.append(f"❌ '{line}' — tahlil qilib bo'lmadi")
                continue

            # O'tib ketgan sanani tekshirish
            if dt < datetime.now(TZ):
                errors.append(
                    f"❌ Bu sana o'tib ketgan ({dt.strftime('%d-%m-%Y %H:%M')}), "
                    f"iltimos kelajakdagi sanani kiriting"
                )
                continue

            await db.execute(
                "INSERT INTO important_tasks (user_id, task_datetime, task_text) "
                "VALUES (?, ?, ?)",
                (user_id, dt.strftime("%Y-%m-%d %H:%M"), task_text.strip())
            )
            # 2 soat oldin va aniq vaqtda job
            context.application.job_queue.run_once(
                important_reminder_2h, when=dt - timedelta(hours=2),
                chat_id=user_id, data={"task_text": task_text.strip()},
                name=f"imp2h_{user_id}_{dt.strftime('%Y%m%d%H%M')}"
            )
            context.application.job_queue.run_once(
                important_reminder_now, when=dt,
                chat_id=user_id, data={"task_text": task_text.strip()},
                name=f"impnow_{user_id}_{dt.strftime('%Y%m%d%H%M')}"
            )
            added += 1
        await db.commit()

    result = []
    if added:
        result.append(f"Saqlab olindi ✅ ({added} ta muhim ish qo'shildi)")
    if errors:
        result.extend(errors)
    await update.message.reply_text(
        "\n".join(result) if result else "❌ Hech narsa qo'shilmadi",
        reply_markup=MAIN_MENU
    )
    return ConversationHandler.END

# ---------- NAMOZ TOGGLE ----------
async def toggle_prayer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    msg = update.message
    enabled = await get_user_setting(user_id, "enabled")

    if enabled:
        # O'chirish
        await set_user_setting(user_id, "enabled", 0)
        # Faqat shu foydalanuvchining namoz joblarini o'chirish
        for job in context.application.job_queue.jobs():
            if job.name and job.name.startswith(f"prayer_") and job.chat_id == user_id:
                job.schedule_removal()
        reply = "Namozni eslatish o'chirildi"
        btn_text = "🕌 Namoz vaqtini yoqish"
    else:
        # Yoqish
        await set_user_setting(user_id, "enabled", 1)
        await schedule_prayer_jobs(context.application, user_id)
        reply = "🕌 Namozni eslatish yoqildi"
        btn_text = "🕌 Namoz vaqtini o'chirish"

    keyboard = [
        [KeyboardButton("📋 Kundalik ishlarni belgilash")],
        [KeyboardButton(btn_text)],
        [KeyboardButton("💊 Dori vaqtini eslatish")],
        [KeyboardButton("🎂 Tug'ilgan kun belgilash")],
        [KeyboardButton("⭐ Muhim ishlar belgilash")],
    ]
    await msg.reply_text(reply, reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True))

# ---------- BEKOR QILISH / ORQAGA ----------
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Asosiy menyu", reply_markup=MAIN_MENU)
    return ConversationHandler.END
    # ---------- XATOLIKLARNI BOSHQARISH ----------
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Xatolik: {context.error}", exc_info=context.error)

# ---------- POST INIT (JOBLARNI TIKLASH) ----------
async def post_init(app: Application):
    await init_db()
    await restore_jobs(app)
    logger.info("✅ Baza va joblar tayyor")

async def main():
    
    async def main():
    # ... (sizdagi mavjud soxta veb-serverni ishga tushirish kodi) ...
    
    # Render bizni o'chirmasligi uchun soxta veb-serverni ishga tushiramiz
    from aiohttp import web
    import os
    # ... (aiohttp bilan bog'liq mavjud kod) ...

    # ===== YANGI QO'SHILGAN QISM: O'Z-O'ZINI TURTIB TURISH =====
    async def keep_alive():
        url = os.environ.get("RENDER_EXTERNAL_URL")
        if not url:
            logger.warning("RENDER_EXTERNAL_URL topilmadi. Render'ni uyg'oq tutish ishlamaydi.")
            return
        
        logger.info(f"Keep-alive ishga tushdi: {url}")
        while True:
            await asyncio.sleep(600)  # Har 10 daqiqada (600 soniya) ishlaydi
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(url) as response:
                        logger.info(f"Keep-alive ping yuborildi: {response.status}")
            except Exception as e:
                logger.error(f"Keep-alive ping xatosi: {e}")
                
    # Ushbu vazifani fonda ishga tushiramiz
    asyncio.create_task(keep_alive())
    # ===========================================================
    
    # Botni yaratish va ishga tushirish kodi (sizda mavjud)
    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .post_init(post_init)
        .build()
    )
    # ... qolgan handlerlar ...
    
    # Render Web Service talab qiladigan soxta veb-serverni ishga tushirish
    from aiohttp import web
    import os
    
    async def handle(request):
        return web.Response(text="Bot ishlayapti!")
    
    web_app = web.Application()
    web_app.router.add_get('/', handle)
    runner = web.AppRunner(web_app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Web server {port}-portda ishga tushdi")

    # Botni yaratish
    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .post_init(post_init)
        .build()
    )

    # Conversation handlerlar (o'zgarishsiz qoladi)
    daily_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^📋 Kundalik ishlarni belgilash$"), daily_start)],
        states={DAILY_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, daily_receive)]},
        fallbacks=[CommandHandler("bekor", cancel)]
    )
    med_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^💊 Dori vaqtini eslatish$"), medicine_start)],
        states={MED_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, medicine_receive)]},
        fallbacks=[CommandHandler("bekor", cancel)]
    )
    bday_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^🎂 Tug'ilgan kun belgilash$"), birthday_start)],
        states={BDAY_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, birthday_receive)]},
        fallbacks=[CommandHandler("bekor", cancel)]
    )
    imp_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^⭐ Muhim ishlar belgilash$"), important_start)],
        states={IMP_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, important_receive)]},
        fallbacks=[CommandHandler("bekor", cancel)]
    )

    # Handlerlarni qo'shish
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("my_list", my_list))
    app.add_handler(daily_conv)
    app.add_handler(med_conv)
    app.add_handler(bday_conv)
    app.add_handler(imp_conv)
    app.add_handler(MessageHandler(
        filters.Regex("^🕌 Namoz vaqtini (yoqish|o'chirish)$"), toggle_prayer
    ))
    app.add_handler(MessageHandler(filters.Regex("^⬅️ Orqaga$"), cancel))
    app.add_error_handler(error_handler)

    # Botni qo'lda ishga tushirish (run_polling o'rniga)
    await app.initialize()
    await app.start()
    await app.updater.start_polling()
    
    logger.info("🚀 Bot muvaffaqiyatli ishga tushdi va xabarlarni kutmoqda...")
    
    # Dastur yopilib qolmasligi uchun cheksiz kutish (asyncio.Event)
    await asyncio.Event().wait()


if __name__ == "__main_":
    import asyncio
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass