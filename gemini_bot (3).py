# -*- coding: utf-8 -*-
"""
ربات همه‌کاره‌ی تلگرام - فقط با یک کلید Gemini

نصب پیش‌نیازها:
    pip install python-telegram-bot google-generativeai yt-dlp requests

اجرا:
    python gemini_bot.py

قابلیت‌ها (همه با یک کلید Gemini):
- چت متنی هوشمند با حافظه‌ی گفتگو
- انتخاب شخصیت (پرسونا) برای ربات - آماده یا سفارشی
- تحلیل و توضیح تصویر (Vision)
- تولید تصویر با /image (اگه Gemini جواب نده، خودکار میره سراغ Pollinations رایگان)
- خلاصه‌سازی و تحلیل فایل PDF
- تحلیل پیام صوتی / فایل صوتی (رونویسی، خلاصه، پاسخ)
- تحلیل فایل ویدیویی که کاربر می‌فرسته
- ترجمه با /translate
- حل مسئله با /solve
- کمک شعر/آکورد با /music (فقط متنی، فایل صوتی نمی‌سازه)
- دانلود ویدیو از لینک، با تقسیم خودکار به چند بخش اگه حجم بیشتر از سقف تلگرام باشه

توجه: برای دانلود ویدیو فقط از لینک‌هایی استفاده کن که حق استفاده ازشون رو داری
(محتوای خودت، محتوای آزاد/Creative Commons و ...).
"""

import os
import io
import re
import glob
import logging
import tempfile
import subprocess
import requests
from urllib.parse import quote

import google.generativeai as genai
import yt_dlp

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ============ کلید ============
# روی Railway این‌ها رو از تنظیمات "Variables" می‌خونه.
# روی لپ‌تاپ خودت هم اگه این Variableها رو تنظیم نکرده باشی،
# مقدار پیش‌فرض (بین کوتیشن‌ها) استفاده می‌شه.
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8842421153:AAHiEi_PJDi1L8rxuikV-k6XsC1KMfOoDQg")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "AQ.Ab8RN6LUtQs5FjRFb25uT635uLvuR1p3eU_Va62mlKz5NlItUQ"
")

GEMINI_TEXT_MODEL = "gemini-3.6-flash"
GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"

# محدودیت حجم ارسال فایل توسط ربات تلگرام (استاندارد ۵۰ مگابایت)
MAX_VIDEO_SIZE_MB = 50

# ============ راه‌اندازی ============
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

genai.configure(api_key=GEMINI_API_KEY)
gemini_text_model = genai.GenerativeModel(GEMINI_TEXT_MODEL)

user_chats = {}      # حافظه‌ی گفتگو per user
user_personas = {}   # شخصیت انتخابی هر کاربر
user_pending_action = {}  # وقتی کاربر روی یه دکمه‌ی منو می‌زنه و باید متن بعدیش رو بفرسته

PRESET_PERSONAS = {
    "teacher": "تو یک استاد دانشگاه صبور و دقیق هستی. مفاهیم رو ساده و قدم‌به‌قدم توضیح می‌دی و مثال می‌زنی.",
    "friend": "تو یک دوست صمیمی و باحال هستی. راحت و خودمونی حرف می‌زنی، شوخی می‌کنی و خیلی رسمی نیستی.",
    "comedian": "تو یک کمدین شوخ‌طبع هستی. توی جواب‌هات همیشه یه شوخی یا طنز می‌ذاری ولی بازم مفید جواب می‌دی.",
    "tech_expert": "تو یک مهندس نرم‌افزار باتجربه و متخصص فنی هستی. دقیق، فنی و مستقیم جواب می‌دی و کد تمیز می‌نویسی.",
    "coach": "تو یک مربی انگیزشی پرانرژی هستی. همیشه کاربر رو تشویق می‌کنی و با روحیه جواب می‌دی.",
    "default": "تو یک دستیار هوشمند و مفید هستی. رک، دقیق و بدون حاشیه جواب می‌ده.",
}

PERSONA_LABELS = {
    "teacher": "🎓 استاد",
    "friend": "😄 دوست صمیمی",
    "comedian": "🤣 کمدین",
    "tech_expert": "💻 متخصص فنی",
    "coach": "🔥 مربی انگیزشی",
    "default": "🤖 دستیار عادی",
}

# دکمه‌های ثابت پایین صفحه (منوی اصلی)
MAIN_MENU_BUTTONS = [
    ["🎭 انتخاب شخصیت", "🖼 ساخت عکس"],
    ["📝 خلاصه‌سازی", "🌐 ترجمه"],
    ["🔄 پاک کردن حافظه"],
]
MAIN_MENU_KEYBOARD = ReplyKeyboardMarkup(MAIN_MENU_BUTTONS, resize_keyboard=True)

# برای تشخیص اینکه پیام کاربر یک لینک هست یا نه
URL_PATTERN = re.compile(r"https?://\S+")


def get_persona_prompt(user_id: int) -> str:
    return user_personas.get(user_id, PRESET_PERSONAS["default"])


def get_gemini_chat(user_id: int):
    if user_id not in user_chats:
        user_chats[user_id] = gemini_text_model.start_chat(
            history=[
                {"role": "user", "parts": [f"از این به بعد این‌طوری رفتار کن: {get_persona_prompt(user_id)}"]},
                {"role": "model", "parts": ["باشه، همینطوری رفتار می‌کنم."]},
            ]
        )
    return user_chats[user_id]


def ask_gemini(user_id: int, text: str) -> str:
    try:
        chat = get_gemini_chat(user_id)
        resp = chat.send_message(text)
        return resp.text
    except Exception as e:
        logger.error(f"خطای Gemini: {e}")
        return "یه مشکلی توی ارتباط با Gemini پیش اومد، دوباره امتحان کن."


def generate_image(prompt: str) -> bytes:
    """اول با Gemini امتحان می‌کنه؛ چون سهمیه‌ی رایگان این مدل معمولاً صفره،
    خودکار میره سراغ Pollinations (کاملاً رایگان و بدون کلید)."""
    try:
        model = genai.GenerativeModel(GEMINI_IMAGE_MODEL)
        resp = model.generate_content(prompt)
        for part in resp.candidates[0].content.parts:
            if hasattr(part, "inline_data") and part.inline_data:
                return part.inline_data.data
        raise ValueError("Gemini عکسی برنگردوند")
    except Exception as e:
        logger.warning(f"تولید عکس با Gemini شکست خورد، رفتیم سراغ Pollinations: {e}")
        url = f"https://image.pollinations.ai/prompt/{quote(prompt)}"
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        return r.content


def get_video_duration(path: str) -> float:
    """مدت زمان ویدیو رو با ffprobe (همراه ffmpeg نصب می‌شه) به ثانیه برمی‌گردونه."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def split_video_by_size(input_path: str, max_size_bytes: int, out_dir: str) -> list:
    """ویدیو رو با ffmpeg به چند بخش تقسیم می‌کنه که هر کدوم زیر max_size_bytes باشه."""
    duration = get_video_duration(input_path)
    total_size = os.path.getsize(input_path)
    bitrate = total_size / duration  # بایت بر ثانیه

    # کمی حاشیه‌ی امن (۹۰٪ سقف) تا مطمئن شیم بخش‌ها واقعاً زیر سقف بمونن
    segment_seconds = max(1, int((max_size_bytes * 0.9) / bitrate))

    out_pattern = os.path.join(out_dir, "part_%03d.mp4")
    cmd = [
        "ffmpeg", "-i", input_path,
        "-c", "copy", "-map", "0",
        "-f", "segment", "-segment_time", str(segment_seconds),
        "-reset_timestamps", "1",
        out_pattern,
    ]
    subprocess.run(cmd, check=True, capture_output=True)

    parts = sorted(glob.glob(os.path.join(out_dir, "part_*.mp4")))
    return parts


# ============ دستورات پایه ============
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "سلام! من ربات همه‌کاره‌ی توام 🤖\n\n"
        "کارهایی که بلدم:\n"
        "• چت عادی - هر سوالی بپرسی جواب می‌دم\n"
        "• عکس بفرست تا توضیحش بدم یا حلش کنم\n"
        "• لینک ویدیو بفرست تا دانلودش کنم\n"
        "/persona - انتخاب شخصیت ربات\n"
        "/setpersona <توضیح> - ساخت شخصیت دلخواه خودت\n"
        "/image <توضیح> - ساخت عکس\n"
        "/summarize - خلاصه‌سازی (متن یا PDF بفرست)\n"
        "/translate <زبان> <متن> - ترجمه\n"
        "/solve <مسئله> - حل ریاضی یا کد\n"
        "/music <توضیح> - کمک شعر/آکورد\n"
        "• پیام صوتی، ویدیو یا PDF هم می‌تونی مستقیم بفرستی\n"
        "/reset - پاک کردن حافظه‌ی گفتگو",
        reply_markup=MAIN_MENU_KEYBOARD,
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id in user_chats:
        del user_chats[user_id]
    await update.message.reply_text("حافظه‌ی گفتگو پاک شد.")


async def persona_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    buttons = [
        [InlineKeyboardButton(label, callback_data=f"persona:{key}")]
        for key, label in PERSONA_LABELS.items()
    ]
    buttons.append([InlineKeyboardButton("✏️ ساخت شخصیت سفارشی", callback_data="persona:custom")])
    await update.message.reply_text(
        "شخصیت ربات رو انتخاب کن:", reply_markup=InlineKeyboardMarkup(buttons)
    )


async def persona_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    key = query.data.split(":", 1)[1]

    if key == "custom":
        await query.edit_message_text(
            "شخصیت دلخواهت رو با این دستور بنویس:\n"
            "/setpersona <توضیح شخصیت>"
        )
        return

    user_personas[user_id] = PRESET_PERSONAS[key]
    if user_id in user_chats:
        del user_chats[user_id]
    await query.edit_message_text(f"شخصیت ربات تغییر کرد به: {PERSONA_LABELS[key]}")


async def setpersona_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    description = " ".join(context.args)
    if not description:
        await update.message.reply_text("بعد از دستور، توضیح شخصیت رو بنویس.")
        return
    user_id = update.effective_user.id
    user_personas[user_id] = description
    if user_id in user_chats:
        del user_chats[user_id]
    await update.message.reply_text(f"شخصیت سفارشی ثبت شد:\n«{description}»")


async def image_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text("بعد از /image توضیح عکس رو بنویس.")
        return
    await update.message.reply_chat_action("upload_photo")
    try:
        img_bytes = generate_image(prompt)
        await update.message.reply_photo(photo=io.BytesIO(img_bytes))
    except Exception as e:
        logger.error(f"خطا در تولید عکس: {e}")
        await update.message.reply_text("نتونستم عکس بسازم، دوباره امتحان کن.")


async def summarize_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text_to_sum = " ".join(context.args)
    if update.message.reply_to_message and update.message.reply_to_message.text:
        text_to_sum = update.message.reply_to_message.text
    if not text_to_sum:
        await update.message.reply_text("متنی بعد از /summarize بنویس یا ریپلای کن.")
        return
    result = ask_gemini(update.effective_user.id, f"این متن رو خلاصه کن:\n\n{text_to_sum}")
    await update.message.reply_text(result)


async def translate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("مثال: /translate انگلیسی سلام دنیا")
        return
    target_lang = context.args[0]
    text_to_translate = " ".join(context.args[1:])
    if not text_to_translate and update.message.reply_to_message:
        text_to_translate = update.message.reply_to_message.text or ""
    if not text_to_translate:
        await update.message.reply_text("متنی برای ترجمه پیدا نکردم.")
        return
    prompt = f"این متن رو به {target_lang} ترجمه کن، فقط ترجمه رو بنویس:\n\n{text_to_translate}"
    result = ask_gemini(update.effective_user.id, prompt)
    await update.message.reply_text(result)


async def solve_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    problem = " ".join(context.args)
    if not problem:
        await update.message.reply_text("مسئله رو بعد از /solve بنویس.")
        return
    prompt = f"این مسئله رو مرحله به مرحله حل کن:\n\n{problem}"
    result = ask_gemini(update.effective_user.id, prompt)
    await update.message.reply_text(result)


async def music_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    req = " ".join(context.args)
    if not req:
        await update.message.reply_text("مثال: /music یه شعر عاشقانه با آکورد گیتار بنویس")
        return
    result = ask_gemini(update.effective_user.id, f"درخواست موسیقی/شعر/آکورد: {req}")
    await update.message.reply_text(result)




# ============ دانلود ویدیو از لینک ============
async def download_video(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    status_msg = await update.message.reply_text("در حال دانلود ویدیو... ⏳")
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="upload_video")

    with tempfile.TemporaryDirectory() as tmpdir:
        out_template = os.path.join(tmpdir, "%(title).80s.%(ext)s")
        ydl_opts = {
            "outtmpl": out_template,
            "format": "mp4/best",
            "quiet": True,
            "noplaylist": True,
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                filepath = ydl.prepare_filename(info)

            if not os.path.exists(filepath):
                await status_msg.edit_text(
                    f"ویدیو دانلود نشد؛ احتمالاً حجمش بیشتر از {MAX_VIDEO_SIZE_MB} مگابایته یا لینک پشتیبانی نمی‌شه."
                )
                return

            size_mb = os.path.getsize(filepath) / (1024 * 1024)

            if size_mb <= MAX_VIDEO_SIZE_MB:
                await status_msg.edit_text("در حال ارسال ویدیو... 📤")
                with open(filepath, "rb") as f:
                    await update.message.reply_video(video=f, caption=info.get("title", ""))
                await status_msg.delete()
                return

            # حجم بیشتر از سقفه، پس تقسیمش می‌کنیم
            await status_msg.edit_text(
                f"حجم ویدیو {size_mb:.1f} مگابایته. در حال تقسیم به چند بخش... ✂️"
            )
            try:
                parts = split_video_by_size(filepath, MAX_VIDEO_SIZE_MB * 1024 * 1024, tmpdir)
            except FileNotFoundError:
                await status_msg.edit_text(
                    "برای تقسیم فایل به ffmpeg نیاز دارم و روی سیستمت پیدا نکردم.\n"
                    "نصبش کن (ffmpeg.org یا 'winget install ffmpeg') و دوباره امتحان کن."
                )
                return
            except subprocess.CalledProcessError as e:
                logger.error(f"خطای ffmpeg: {e}")
                await status_msg.edit_text("نتونستم فایل رو تقسیم کنم.")
                return

            if not parts:
                await status_msg.edit_text("تقسیم فایل نتیجه‌ای نداد.")
                return

            await status_msg.edit_text(f"ویدیو به {len(parts)} بخش تقسیم شد. در حال ارسال... 📤")
            title = info.get("title", "ویدیو")
            for idx, part_path in enumerate(parts, start=1):
                with open(part_path, "rb") as f:
                    await update.message.reply_video(
                        video=f, caption=f"{title} - بخش {idx}/{len(parts)}"
                    )
            await status_msg.delete()

        except Exception as e:
            logger.error(f"خطا در دانلود ویدیو: {e}")
            await status_msg.edit_text("نتونستم این لینک رو دانلود کنم. لینک درسته و عمومیه؟")


# ============ پیام‌های معمولی ============
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.effective_user.id

    # ۱) اگه روی یکی از دکمه‌های منو زده
    if text == "🎭 انتخاب شخصیت":
        await persona_cmd(update, context)
        return
    if text == "🔄 پاک کردن حافظه":
        await reset(update, context)
        return
    if text == "🖼 ساخت عکس":
        user_pending_action[user_id] = "image"
        await update.message.reply_text("توضیح عکسی که می‌خوای بسازم رو بنویس:")
        return
    if text == "📝 خلاصه‌سازی":
        user_pending_action[user_id] = "summarize"
        await update.message.reply_text("متنی که می‌خوای خلاصه کنم رو بفرست:")
        return
    if text == "🌐 ترجمه":
        user_pending_action[user_id] = "translate"
        await update.message.reply_text(
            "به این شکل بنویس: <زبان مقصد> <متن>\nمثال: انگلیسی سلام دنیا"
        )
        return

    # ۲) اگه منتظر ادامه‌ی یکی از دکمه‌های بالاست
    pending = user_pending_action.pop(user_id, None)
    if pending == "image":
        context.args = text.split()
        await image_cmd(update, context)
        return
    if pending == "summarize":
        context.args = text.split()
        await summarize_cmd(update, context)
        return
    if pending == "translate":
        context.args = text.split()
        await translate_cmd(update, context)
        return

    # ۳) اگه لینک ویدیو فرستاده
    match = URL_PATTERN.search(text)
    if match:
        await download_video(update, context, match.group(0))
        return

    # ۴) در غیر این صورت، چت عادی
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
    reply_text = ask_gemini(user_id, text)
    for i in range(0, len(reply_text), 4000):
        await update.message.reply_text(reply_text[i : i + 4000])


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    caption = update.message.caption or "این عکس رو توضیح بده. اگه مسئله یا سوالیه، حلش کن."
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    photo_file = await update.message.photo[-1].get_file()
    photo_bytes = await photo_file.download_as_bytearray()

    try:
        vision_model = genai.GenerativeModel(GEMINI_TEXT_MODEL)
        resp = vision_model.generate_content(
            [caption, {"mime_type": "image/jpeg", "data": bytes(photo_bytes)}]
        )
        await update.message.reply_text(resp.text)
    except Exception as e:
        logger.error(f"خطا در تحلیل عکس: {e}")
        await update.message.reply_text("نتونستم عکس رو تحلیل کنم، دوباره امتحان کن.")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    if not doc.file_name.lower().endswith(".pdf"):
        await update.message.reply_text("فعلاً فقط فایل PDF رو پشتیبانی می‌کنم.")
        return

    caption = update.message.caption or "این فایل رو خلاصه کن."
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    file = await doc.get_file()
    file_bytes = await file.download_as_bytearray()

    try:
        uploaded = genai.upload_file(io.BytesIO(bytes(file_bytes)), mime_type="application/pdf")
        resp = gemini_text_model.generate_content([caption, uploaded])
        await update.message.reply_text(resp.text)
    except Exception as e:
        logger.error(f"خطا در پردازش PDF: {e}")
        await update.message.reply_text("نتونستم فایل رو پردازش کنم، دوباره امتحان کن.")


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """پیام صوتی کاربر رو می‌شنوه، رونویسی/تحلیل می‌کنه و جواب می‌ده."""
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
    voice = update.message.voice or update.message.audio
    voice_file = await voice.get_file()
    voice_bytes = await voice_file.download_as_bytearray()

    try:
        uploaded = genai.upload_file(io.BytesIO(bytes(voice_bytes)), mime_type="audio/ogg")
        prompt = "این پیام صوتی رو گوش کن. اول رونویسیش کن، بعد به محتواش جواب بده."
        resp = gemini_text_model.generate_content([prompt, uploaded])
        await update.message.reply_text(resp.text)
    except Exception as e:
        logger.error(f"خطا در پردازش صدا: {e}")
        await update.message.reply_text("نتونستم صدا رو پردازش کنم، دوباره امتحان کن.")


async def handle_video_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فایل ویدیویی که کاربر مستقیم می‌فرسته رو تحلیل می‌کنه (نه لینک، خودِ فایل)."""
    caption = update.message.caption or "این ویدیو رو توضیح بده، چی توش می‌گذره؟"
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    video = update.message.video
    video_file = await video.get_file()
    video_bytes = await video_file.download_as_bytearray()

    try:
        uploaded = genai.upload_file(io.BytesIO(bytes(video_bytes)), mime_type="video/mp4")
        resp = gemini_text_model.generate_content([caption, uploaded])
        await update.message.reply_text(resp.text)
    except Exception as e:
        logger.error(f"خطا در پردازش ویدیو: {e}")
        await update.message.reply_text("نتونستم ویدیو رو تحلیل کنم، دوباره امتحان کن.")


# ============ اجرا ============
def main():
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(CommandHandler("persona", persona_cmd))
    app.add_handler(CommandHandler("setpersona", setpersona_cmd))
    app.add_handler(CallbackQueryHandler(persona_button_handler, pattern="^persona:"))
    app.add_handler(CommandHandler("image", image_cmd))
    app.add_handler(CommandHandler("summarize", summarize_cmd))
    app.add_handler(CommandHandler("translate", translate_cmd))
    app.add_handler(CommandHandler("solve", solve_cmd))
    app.add_handler(CommandHandler("music", music_cmd))

    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.Document.PDF, handle_document))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
    app.add_handler(MessageHandler(filters.VIDEO, handle_video_file))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("ربات در حال اجراست...")
    app.run_polling()


if __name__ == "__main__":
    main()
