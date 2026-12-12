import os
import time
import json
import tempfile
import requests
import telebot
from gtts import gTTS


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_FILE_NAMES = (".env", "env.txt", "secrets.txt")


def load_env_file(file_name):
    """Подхватывает ключи из файла рядом со скриптом, если переменные не заданы панелью."""
    path = os.path.join(BASE_DIR, file_name)
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8-sig") as env_file:
        for line in env_file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return True


ENV_FILES_FOUND = [name for name in ENV_FILE_NAMES if load_env_file(name)]

BOT_TOKEN = os.getenv("BOT_TOKEN")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
SITE_URL = os.getenv("SITE_URL", "http://localhost")
SITE_NAME = os.getenv("SITE_NAME", "Telegram TTS AI Bot")

print(f"Env files found: {', '.join(ENV_FILES_FOUND) if ENV_FILES_FOUND else 'none'}", flush=True)
print(f"BOT_TOKEN: {'set' if BOT_TOKEN else 'missing'}", flush=True)
print(f"OPENROUTER_API_KEY: {'set' if OPENROUTER_API_KEY else 'missing'}", flush=True)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

if not OPENROUTER_API_KEY:
    print(
        "ВНИМАНИЕ: нет OPENROUTER_API_KEY. Создайте рядом с main.py файл .env "
        "с одной строкой: OPENROUTER_API_KEY=sk-or-v1-...",
        flush=True,
    )

bot = telebot.TeleBot(BOT_TOKEN)

try:
    bot.remove_webhook()
    me = bot.get_me()
    print(f"Telegram bot: @{me.username} ({me.id})", flush=True)
except Exception as error:
    print("Telegram start check failed:", error, flush=True)

MODEL = os.getenv("OPENROUTER_MODEL", "deepseek/deepseek-chat-v3-0324:free")
print(f"Bot started. Model: {MODEL}", flush=True)

PREFERRED_FREE_MODELS = [
    "deepseek/deepseek-chat-v3-0324:free",
    "deepseek/deepseek-r1-0528:free",
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "mistralai/mistral-small-3.2-24b-instruct:free",
]

ERROR_HINTS = {
    401: "ключ OpenRouter не принят",
    402: "на ключе закончились средства",
    403: "запрос отклонён по региону или правам ключа",
    404: "модель недоступна",
    429: "исчерпан лимит запросов",
}


SYSTEM_PROMPT = (
    "Ты дружелюбный помощник в Telegram. Отвечай на языке собеседника: "
    "вопрос по-русски — ответ по-русски, по-английски — по-английски и так далее. "
    "Отвечай кратко и по делу. Не описывай эмодзи, смайлики и стикеры и не комментируй их."
)


def detect_language(text):
    """Простое определение языка ответа: кириллица — русский, иначе английский."""
    if any("\u0400" <= char <= "\u04ff" for char in text):
        return "ru"
    return "en"


def ask_openrouter(text, model):
    return requests.post(
        url="https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "HTTP-Referer": SITE_URL,
            "X-Title": SITE_NAME,
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
        },
        timeout=60,
    )


def fetch_free_model():
    """Спрашивает у OpenRouter список бесплатных моделей и выбирает подходящую."""
    try:
        response = requests.get("https://openrouter.ai/api/v1/models", timeout=30)
        response.raise_for_status()
        models = response.json().get("data", [])
    except (requests.RequestException, ValueError) as error:
        print("OpenRouter models request failed:", error, flush=True)
        return None

    free_ids = []
    for item in models:
        pricing = item.get("pricing") or {}
        try:
            is_free = (
                float(pricing.get("prompt", 1)) == 0
                and float(pricing.get("completion", 1)) == 0
            )
        except (TypeError, ValueError):
            is_free = False
        if is_free and item.get("id"):
            free_ids.append(item["id"])

    for preferred in PREFERRED_FREE_MODELS:
        if preferred in free_ids:
            return preferred
    return free_ids[0] if free_ids else None


def ask_ai(text):
    """Запрос к модели с автоподбором, если модель из настроек больше недоступна."""
    global MODEL
    response = ask_openrouter(text, MODEL)
    if response.status_code in (400, 404):
        replacement = fetch_free_model()
        if replacement and replacement != MODEL:
            print(f"Model {MODEL} unavailable, switching to {replacement}", flush=True)
            MODEL = replacement
            response = ask_openrouter(text, MODEL)
    return response


@bot.message_handler(commands=["start", "help"])
def handle_start(message):
    print(f"Message from {message.from_user.username}: {message.text}", flush=True)
    bot.reply_to(
        message,
        "Привет! Напишите любой вопрос — я отвечу текстом и озвучу ответ голосом.",
    )


@bot.message_handler(func=lambda message: True)
def handle_message(message):
    print(f"Message from {message.from_user.username}: {message.text}", flush=True)

    if not message.text:
        bot.reply_to(message, "Пришлите, пожалуйста, текстовое сообщение.")
        return

    if not any(char.isalnum() for char in message.text):
        print("Skipped message without words", flush=True)
        return

    if not OPENROUTER_API_KEY:
        bot.reply_to(
            message,
            "Бот работает, но на сервере не задан ключ OpenRouter — "
            "ответить пока не могу. Администратору: создайте файл .env "
            "рядом с main.py со строкой OPENROUTER_API_KEY=sk-or-v1-...",
        )
        return

    generating_message = bot.reply_to(message, "Генерирую ответ ...")

    try:
        response = ask_ai(message.text)
    except requests.RequestException as error:
        print("OpenRouter connection error:", error, flush=True)
        bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
        bot.reply_to(message, "Сервис генерации недоступен, попробуйте позже.")
        return

    if response.status_code != 200:
        print(
            f"OpenRouter error {response.status_code}: {response.text[:300]}",
            flush=True,
        )
        bot.delete_message(chat_id=message.chat.id, message_id=generating_message.message_id)
        hint = ERROR_HINTS.get(response.status_code, "подробности в логах")
        bot.reply_to(message, f"Ошибка генерации ({response.status_code}): {hint}.")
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
        gTTS(ai_reply, lang=detect_language(ai_reply)).save(audio_file_path)
        with open(audio_file_path, "rb") as audio_file:
            bot.send_voice(chat_id=message.chat.id, voice=audio_file)
    except Exception as error:
        print("TTS error:", error, flush=True)
        bot.reply_to(message, "Текст отправлен, но озвучить ответ не удалось.")
    finally:
        if os.path.exists(audio_file_path):
            os.remove(audio_file_path)


if __name__ == "__main__":
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=30)
        except Exception as error:
            print("Polling error:", error, flush=True)
            time.sleep(5)
