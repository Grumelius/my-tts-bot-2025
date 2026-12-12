import os
import json
import tempfile
import requests
import telebot
from gtts import gTTS


BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env_file(file_name=".env"):
    """Подхватывает ключи из файла рядом со скриптом, если переменные не заданы панелью."""
    path = os.path.join(BASE_DIR, file_name)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file()

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
SITE_URL = os.getenv("SITE_URL", "http://localhost")
SITE_NAME = os.getenv("SITE_NAME", "Telegram TTS AI Bot")

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")
if not OPENROUTER_API_KEY:
    raise RuntimeError("OPENROUTER_API_KEY is not set")

bot = telebot.TeleBot(BOT_TOKEN)

MODEL = "deepseek/deepseek-chat-v3-0324:free"


@bot.message_handler(func=lambda message: True)
def handle_message(message):
    if not message.text:
        bot.reply_to(message, "Пришлите, пожалуйста, текстовое сообщение.")
        return

    generating_message = bot.reply_to(message, "Генерирую ответ ...")

    try:
        response = requests.post(
            url="https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                "HTTP-Referer": SITE_URL,
                "X-Title": SITE_NAME,
            },
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": message.text}],
            },
            timeout=60,
        )
    except requests.RequestException:
        bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
        bot.reply_to(message, "Сервис генерации недоступен, попробуйте позже.")
        return

    if response.status_code != 200:
        bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
        bot.reply_to(message, "Произошла ошибка при генерации ответа.")
        return

    try:
        ai_reply = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError):
        bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
        bot.reply_to(message, "Не удалось разобрать ответ сервиса генерации.")
        return

    bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
    bot.reply_to(message, ai_reply)

    audio_file_path = os.path.join(
        tempfile.gettempdir(), f"response_{message.chat.id}_{message.message_id}.mp3"
    )

    try:
        gTTS(ai_reply, lang="ru").save(audio_file_path)
        with open(audio_file_path, "rb") as audio_file:
            bot.send_voice(chat_id=message.chat.id, voice=audio_file)
    except Exception:
        bot.reply_to(message, "Текст отправлен, но озвучить ответ не удалось.")
    finally:
        if os.path.exists(audio_file_path):
            os.remove(audio_file_path)


if __name__ == "__main__":
    bot.infinity_polling()
